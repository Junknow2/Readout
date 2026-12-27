#!/usr/bin/env python3
"""
Unit tests (fully mocked, zero billing API calls) for Readout LLM resilience:
- OpenAI gpt-6-luna retry with exponential backoff (503 / 429 / 5xx / timeout / empty content)
- Empty content recovery strategy (token headroom bump + reasoning_effort="none" on final retry)
- Diagnostic logging (finish_reason, prompt/completion/reasoning_tokens, refusal)
- Gemini fallback compatibility (gemini-3.5-flash-lite thinking_budget=0 -> 256, 400 retry without thinking_config)
- curator_engine._evaluate_track max_completion_tokens headroom (8192)
"""

from __future__ import annotations

import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import requests

import curator_engine
import poc_pipeline
import usage_tracker


def _mock_openai_resp(status_code: int, payload: dict | None = None, text: str = "", headers: dict | None = None):
    r = MagicMock()
    r.status_code = status_code
    r.text = text
    r.headers = headers or {}
    r.json.return_value = payload if payload is not None else {}
    return r


def _openai_ok_payload(content: str = "OK result", prompt_tokens: int = 100, completion_tokens: int = 40, reasoning_tokens: int = 5):
    return {
        "model": "gpt-6-luna",
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": content, "refusal": None},
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "completion_tokens_details": {"reasoning_tokens": reasoning_tokens},
        },
    }


def _openai_empty_payload(
    *,
    finish_reason: str = "length",
    prompt_tokens: int = 1000,
    completion_tokens: int = 4096,
    reasoning_tokens: int = 4096,
    refusal: str | None = None,
):
    return {
        "model": "gpt-6-luna",
        "choices": [
            {
                "finish_reason": finish_reason,
                "message": {"role": "assistant", "content": "", "refusal": refusal},
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "completion_tokens_details": {"reasoning_tokens": reasoning_tokens},
        },
    }


def _fake_gemini_resp(text: str = "Gemini OK"):
    return SimpleNamespace(
        text=text,
        candidates=[SimpleNamespace(finish_reason="STOP")],
        usage_metadata=SimpleNamespace(
            prompt_token_count=100,
            tool_use_prompt_token_count=0,
            cached_content_token_count=0,
            candidates_token_count=20,
            thoughts_token_count=0,
        ),
    )


class TestOpenAIRetryAndDiagnostics(unittest.TestCase):
    def test_503_then_success(self):
        responses = [
            _mock_openai_resp(503, text='{"error":{"code":"server_is_overloaded"}}'),
            _mock_openai_resp(200, _openai_ok_payload("recovered after 503")),
        ]
        with (
            patch.object(poc_pipeline, "OPENAI_API_KEY", "test-key"),
            patch.object(poc_pipeline.requests, "post", side_effect=responses) as mock_post,
            patch.object(poc_pipeline.time, "sleep") as mock_sleep,
            patch.object(usage_tracker, "log_openai_response"),
        ):
            out = poc_pipeline.call_openai_chat("hello", max_completion_tokens=4096, feature="curator_eval")
        self.assertEqual(out, "recovered after 503")
        self.assertEqual(mock_post.call_count, 2)
        mock_sleep.assert_called_once_with(poc_pipeline.OPENAI_RETRY_BACKOFFS[0])
        for call in mock_post.call_args_list:
            self.assertNotIn("temperature", call.kwargs["json"])

    def test_429_honors_retry_after_capped(self):
        responses = [
            _mock_openai_resp(429, text='{"error":{"message":"rate limit"}}', headers={"Retry-After": "99"}),
            _mock_openai_resp(200, _openai_ok_payload("after 429")),
        ]
        with (
            patch.object(poc_pipeline, "OPENAI_API_KEY", "test-key"),
            patch.object(poc_pipeline.requests, "post", side_effect=responses),
            patch.object(poc_pipeline.time, "sleep") as mock_sleep,
            patch.object(usage_tracker, "log_openai_response"),
        ):
            out = poc_pipeline.call_openai_chat("hello", feature="url_rewrite")
        self.assertEqual(out, "after 429")
        mock_sleep.assert_called_once_with(poc_pipeline.OPENAI_RETRY_AFTER_CAP_SEC)

    def test_timeout_then_success(self):
        with (
            patch.object(poc_pipeline, "OPENAI_API_KEY", "test-key"),
            patch.object(
                poc_pipeline.requests,
                "post",
                side_effect=[
                    requests.Timeout("read timed out"),
                    _mock_openai_resp(200, _openai_ok_payload("after timeout")),
                ],
            ) as mock_post,
            patch.object(poc_pipeline.time, "sleep") as mock_sleep,
            patch.object(usage_tracker, "log_openai_response"),
        ):
            out = poc_pipeline.call_openai_chat("hello", feature="curator_script")
        self.assertEqual(out, "after timeout")
        self.assertEqual(mock_post.call_count, 2)
        mock_sleep.assert_called_once_with(poc_pipeline.OPENAI_RETRY_BACKOFFS[0])

    def test_non_retryable_400_raises_immediately(self):
        with (
            patch.object(poc_pipeline, "OPENAI_API_KEY", "test-key"),
            patch.object(
                poc_pipeline.requests,
                "post",
                return_value=_mock_openai_resp(400, text='{"error":{"message":"bad request"}}'),
            ) as mock_post,
            patch.object(poc_pipeline.time, "sleep") as mock_sleep,
        ):
            with self.assertRaises(RuntimeError) as ctx:
                poc_pipeline.call_openai_chat("hello")
        self.assertIn("HTTP 400", str(ctx.exception))
        self.assertEqual(mock_post.call_count, 1)
        mock_sleep.assert_not_called()

    def test_empty_content_reasoning_exhaustion_bumps_tokens_and_succeeds(self):
        captured_payloads = []

        def fake_post(url, headers=None, json=None, timeout=None):
            captured_payloads.append(dict(json))
            if len(captured_payloads) == 1:
                return _mock_openai_resp(200, _openai_empty_payload(completion_tokens=4096, reasoning_tokens=4096))
            return _mock_openai_resp(200, _openai_ok_payload("recovered with headroom"))

        buf = io.StringIO()
        with (
            redirect_stdout(buf),
            patch.object(poc_pipeline, "OPENAI_API_KEY", "test-key"),
            patch.object(poc_pipeline.requests, "post", side_effect=fake_post),
            patch.object(poc_pipeline.time, "sleep") as mock_sleep,
            patch.object(usage_tracker, "log_openai_response"),
        ):
            out = poc_pipeline.call_openai_chat("eval prompt", max_completion_tokens=4096, reasoning_effort="low", feature="curator_eval")

        self.assertEqual(out, "recovered with headroom")
        self.assertEqual(len(captured_payloads), 2)
        self.assertEqual(captured_payloads[0]["max_completion_tokens"], 4096)
        self.assertEqual(captured_payloads[0]["reasoning_effort"], "low")
        self.assertEqual(captured_payloads[1]["max_completion_tokens"], 8192)
        self.assertEqual(captured_payloads[1]["reasoning_effort"], "low")
        mock_sleep.assert_called_once_with(poc_pipeline.OPENAI_RETRY_BACKOFFS[0])
        logged = buf.getvalue()
        self.assertIn("finish_reason=length", logged)
        self.assertIn("reasoning_tokens=4096", logged)
        self.assertIn("completion_tokens=4096", logged)

    def test_empty_content_final_retry_drops_reasoning_effort_to_none(self):
        captured_payloads = []

        def fake_post(url, headers=None, json=None, timeout=None):
            captured_payloads.append(dict(json))
            if len(captured_payloads) <= 2:
                return _mock_openai_resp(200, _openai_empty_payload(completion_tokens=8192, reasoning_tokens=8192))
            return _mock_openai_resp(200, _openai_ok_payload("recovered with effort=none"))

        with (
            patch.object(poc_pipeline, "OPENAI_API_KEY", "test-key"),
            patch.object(poc_pipeline.requests, "post", side_effect=fake_post),
            patch.object(poc_pipeline.time, "sleep") as mock_sleep,
            patch.object(usage_tracker, "log_openai_response"),
        ):
            out = poc_pipeline.call_openai_chat("eval prompt", max_completion_tokens=8192, reasoning_effort="low", feature="curator_eval")

        self.assertEqual(out, "recovered with effort=none")
        self.assertEqual(len(captured_payloads), 3)
        self.assertEqual(captured_payloads[0]["reasoning_effort"], "low")
        self.assertEqual(captured_payloads[1]["reasoning_effort"], "low")
        self.assertEqual(captured_payloads[1]["max_completion_tokens"], 16384)
        self.assertEqual(captured_payloads[2]["reasoning_effort"], "none")
        self.assertEqual(captured_payloads[2]["max_completion_tokens"], 16384)
        self.assertEqual([c.args[0] for c in mock_sleep.call_args_list], list(poc_pipeline.OPENAI_RETRY_BACKOFFS))

    def test_empty_content_all_retries_exhausted_reports_diagnostics(self):
        with (
            patch.object(poc_pipeline, "OPENAI_API_KEY", "test-key"),
            patch.object(
                poc_pipeline.requests,
                "post",
                return_value=_mock_openai_resp(200, _openai_empty_payload(finish_reason="length", completion_tokens=4096, reasoning_tokens=4096)),
            ),
            patch.object(poc_pipeline.time, "sleep"),
            patch.object(usage_tracker, "log_openai_response"),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                poc_pipeline.call_openai_chat("eval prompt", max_completion_tokens=4096, feature="curator_eval")
        msg = str(ctx.exception)
        self.assertIn("empty content", msg)
        self.assertIn("finish_reason=length", msg)
        self.assertIn("reasoning_tokens=", msg)
        self.assertIn("completion_tokens=", msg)
        self.assertIn("reasoning_effort='none'", msg)

    def test_refusal_raises_immediately_without_retry(self):
        with (
            patch.object(poc_pipeline, "OPENAI_API_KEY", "test-key"),
            patch.object(
                poc_pipeline.requests,
                "post",
                return_value=_mock_openai_resp(200, _openai_empty_payload(finish_reason="stop", completion_tokens=10, reasoning_tokens=0, refusal="Policy block")),
            ) as mock_post,
            patch.object(poc_pipeline.time, "sleep") as mock_sleep,
            patch.object(usage_tracker, "log_openai_response"),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                poc_pipeline.call_openai_chat("blocked prompt", feature="url_rewrite")
        self.assertIn("Policy block", str(ctx.exception))
        self.assertEqual(mock_post.call_count, 1)
        mock_sleep.assert_not_called()


class TestGeminiFallbackCompatibility(unittest.TestCase):
    def test_flash_lite_maps_thinking_budget_zero_to_256(self):
        captured = []

        def fake_gen(model, contents, config):
            captured.append((model, config))
            return _fake_gemini_resp("Flash-Lite OK")

        fake_client = MagicMock()
        fake_client.models.generate_content.side_effect = fake_gen

        with (
            patch.object(poc_pipeline, "GEMINI_API_KEY", "test-gemini-key"),
            patch.object(poc_pipeline.genai, "Client", return_value=fake_client),
            patch.object(usage_tracker, "log_gemini_response"),
        ):
            text, used_model = poc_pipeline.call_gemini_text_fallback(
                "test prompt",
                max_output_tokens=8192,
                thinking_budget=0,
                feature="curator_eval",
            )

        self.assertEqual(text, "Flash-Lite OK")
        self.assertEqual(used_model, "gemini-3.5-flash-lite")
        self.assertEqual(len(captured), 1)
        model_used, cfg = captured[0]
        self.assertEqual(model_used, "gemini-3.5-flash-lite")
        self.assertIsNotNone(cfg.thinking_config)
        self.assertEqual(cfg.thinking_config.thinking_budget, 256)

    def test_flash_preserves_thinking_budget_zero(self):
        captured = []

        def fake_gen(model, contents, config):
            captured.append((model, config))
            return _fake_gemini_resp("Flash OK")

        fake_client = MagicMock()
        fake_client.models.generate_content.side_effect = fake_gen

        with (
            patch.object(poc_pipeline, "GEMINI_API_KEY", "test-gemini-key"),
            patch.object(poc_pipeline.genai, "Client", return_value=fake_client),
            patch.object(usage_tracker, "log_gemini_response"),
        ):
            text, used_model = poc_pipeline.call_gemini_text_fallback(
                "test prompt",
                max_output_tokens=8192,
                thinking_budget=0,
                feature="curator_eval",
                models=["gemini-3.5-flash"],
            )

        self.assertEqual(text, "Flash OK")
        self.assertEqual(used_model, "gemini-3.5-flash")
        self.assertEqual(captured[0][1].thinking_config.thinking_budget, 0)

    def test_invalid_argument_retries_same_model_without_thinking_config(self):
        calls = []

        def fake_gen(model, contents, config):
            calls.append((model, config.thinking_config))
            if len(calls) == 1:
                raise RuntimeError("400 INVALID_ARGUMENT. {'error': {'code': 400, 'message': 'Request contains an invalid argument.'}}")
            return _fake_gemini_resp("Recovered without thinking_config")

        fake_client = MagicMock()
        fake_client.models.generate_content.side_effect = fake_gen

        with (
            patch.object(poc_pipeline, "GEMINI_API_KEY", "test-gemini-key"),
            patch.object(poc_pipeline.genai, "Client", return_value=fake_client),
            patch.object(usage_tracker, "log_gemini_response"),
        ):
            text, used_model = poc_pipeline.call_gemini_text_fallback(
                "test prompt",
                thinking_budget=0,
                feature="curator_eval",
            )

        self.assertEqual(text, "Recovered without thinking_config")
        self.assertEqual(used_model, "gemini-3.5-flash-lite")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], "gemini-3.5-flash-lite")
        self.assertIsNotNone(calls[0][1])
        self.assertEqual(calls[1][0], "gemini-3.5-flash-lite")
        self.assertIsNone(calls[1][1])

    def test_full_openai_failure_falls_back_to_flash_lite_with_valid_config(self):
        captured_gemini = []

        def fake_gen(model, contents, config):
            captured_gemini.append((model, config))
            return _fake_gemini_resp("Fallback script OK")

        fake_client = MagicMock()
        fake_client.models.generate_content.side_effect = fake_gen

        with (
            patch.object(poc_pipeline, "OPENAI_API_KEY", "test-key"),
            patch.object(poc_pipeline, "GEMINI_API_KEY", "test-gemini-key"),
            patch.object(
                poc_pipeline.requests,
                "post",
                return_value=_mock_openai_resp(503, text='{"error":{"code":"server_is_overloaded"}}'),
            ) as mock_post,
            patch.object(poc_pipeline.time, "sleep"),
            patch.object(poc_pipeline.genai, "Client", return_value=fake_client),
            patch.object(usage_tracker, "log_gemini_response"),
        ):
            out = curator_engine._call_llm_text("test prompt", max_completion_tokens=8192, feature="curator_eval")

        self.assertEqual(out, "Fallback script OK")
        self.assertEqual(mock_post.call_count, poc_pipeline.OPENAI_MAX_RETRIES)
        self.assertEqual(len(captured_gemini), 1)
        self.assertEqual(captured_gemini[0][0], "gemini-3.5-flash-lite")
        self.assertEqual(captured_gemini[0][1].thinking_config.thinking_budget, 256)

    def test_curator_evaluate_track_uses_8192_max_completion_tokens(self):
        sample_candidates = [
            {
                "title": "Test Article",
                "source_name": "TestSource",
                "author": "Author",
                "published_at": "2026-12-20",
                "access_type": "free_full_text",
                "url": "https://example.com/test",
                "content": "Some substantive content about organizational research.",
            }
        ]
        captured = {}

        def fake_llm(prompt, *, max_completion_tokens=0, feature="", response_format=None):
            captured["max_completion_tokens"] = max_completion_tokens
            captured["feature"] = feature
            return '[{"index":0,"scores":{"question_depth":4,"explanatory_power":4,"evidence_quality":4,"originality":4,"long_term_value":4,"curiosity":4,"audio_suitability":4},"interest_fit":4,"novelty":4,"reason_ja":"テスト"}]'

        with patch.object(curator_engine, "_call_llm_text", side_effect=fake_llm):
            res = curator_engine._evaluate_track(sample_candidates, "core", "pref")

        self.assertEqual(len(res), 1)
        self.assertEqual(captured["feature"], "curator_eval")
        self.assertEqual(captured["max_completion_tokens"], 8192)


if __name__ == "__main__":
    unittest.main(verbosity=2)
