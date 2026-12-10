#!/usr/bin/env python3
"""
Unit tests for AivisSpeech TTS integration in Readout (poc_pipeline.py).
Verifies:
  1. Default configuration & morioki (Normal) preset values
  2. sanitize_script_for_tts() is applied while VOICEPEAK-only normalize_numbers_for_tts() is NOT applied
  3. /audio_query -> preset scale overrides -> /synthesis -> ffmpeg WAV-to-MP3 flow
  4. Per-chunk retry on transient HTTP errors
  5. Fallback chain: aivisspeech -> voicepeak -> edge_tts
"""

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import poc_pipeline


def _make_dummy_wav_bytes() -> bytes:
    # Minimal valid-sized byte payload (> 44 bytes)
    return b"RIFF" + b"\x00" * 40 + b"\x01\x02\x03\x04" * 16


class TestAivisSpeechTTS(unittest.TestCase):
    def test_default_constants(self):
        self.assertEqual(poc_pipeline.DEFAULT_TTS_ENGINE, "aivisspeech")
        self.assertEqual(poc_pipeline.AIVISSPEECH_URL, "http://127.0.0.1:10101")
        self.assertEqual(poc_pipeline.AIVISSPEECH_SPEAKER_ID, 497929760)
        self.assertAlmostEqual(poc_pipeline.AIVISSPEECH_SPEED_SCALE, 1.08)
        self.assertAlmostEqual(poc_pipeline.AIVISSPEECH_INTONATION_SCALE, 1.0)
        self.assertAlmostEqual(poc_pipeline.AIVISSPEECH_TEMPO_DYNAMICS_SCALE, 0.69)
        self.assertAlmostEqual(poc_pipeline.AIVISSPEECH_PITCH_SCALE, -0.06)

    def test_aivisspeech_skips_number_normalization_and_overrides_preset(self):
        sample = "**4月1日**に1日やってみたところ、十分な成果が得られました。10分でAIの要点を整理できます。"
        recorded_queries = []
        recorded_synthesis_payloads = []

        def fake_post(url, params=None, json=None, timeout=None):
            resp = MagicMock()
            resp.raise_for_status.return_value = None
            if url.endswith("/audio_query"):
                recorded_queries.append((url, dict(params or {})))
                resp.json.return_value = {
                    "accent_phrases": [],
                    "speedScale": 1.0,
                    "pitchScale": 0.0,
                    "intonationScale": 1.0,
                    "tempoDynamicsScale": 1.0,
                    "volumeScale": 1.0,
                }
            elif url.endswith("/synthesis"):
                recorded_synthesis_payloads.append((url, dict(params or {}), dict(json or {})))
                resp.content = _make_dummy_wav_bytes()
            else:
                raise AssertionError(f"Unexpected URL: {url}")
            return resp

        def fake_convert(wav_files, output_mp3_path, work_dir):
            self.assertGreaterEqual(len(wav_files), 1)
            for wf in wav_files:
                self.assertTrue(wf.exists())
                self.assertGreater(wf.stat().st_size, 44)
            output_mp3_path.write_bytes(b"ID3" + b"\x00" * 128)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_mp3 = Path(tmpdir) / "out.mp3"
            with (
                patch.object(poc_pipeline.requests, "post", side_effect=fake_post),
                patch.object(poc_pipeline, "_convert_wavs_to_mp3", side_effect=fake_convert),
                patch.object(
                    poc_pipeline,
                    "normalize_numbers_for_tts",
                    side_effect=AssertionError("normalize_numbers_for_tts must NOT be called for AivisSpeech"),
                ),
            ):
                poc_pipeline._synthesize_aivisspeech_sync(sample, out_mp3)

            self.assertTrue(out_mp3.exists())
            self.assertEqual(len(recorded_queries), 1)
            q_url, q_params = recorded_queries[0]
            self.assertEqual(q_url, f"{poc_pipeline.AIVISSPEECH_URL}/audio_query")
            self.assertEqual(q_params["speaker"], poc_pipeline.AIVISSPEECH_SPEAKER_ID)

            sent_text = q_params["text"]
            # Markdown stripped & acronym converted by sanitize_script_for_tts
            self.assertNotIn("**", sent_text)
            self.assertIn("エーアイ", sent_text)
            # VOICEPEAK number/jubun normalization was NOT applied
            self.assertIn("4月1日", sent_text)
            self.assertIn("十分な成果", sent_text)
            self.assertIn("10分", sent_text)
            self.assertNotIn("じゅうぶん", sent_text)
            self.assertNotIn("十分" + "の", sent_text)

            # Synthesis preset overrides verified
            self.assertEqual(len(recorded_synthesis_payloads), 1)
            s_url, s_params, s_json = recorded_synthesis_payloads[0]
            self.assertEqual(s_url, f"{poc_pipeline.AIVISSPEECH_URL}/synthesis")
            self.assertEqual(s_params["speaker"], poc_pipeline.AIVISSPEECH_SPEAKER_ID)
            self.assertAlmostEqual(s_json["speedScale"], 1.08)
            self.assertAlmostEqual(s_json["intonationScale"], 1.0)
            self.assertAlmostEqual(s_json["tempoDynamicsScale"], 0.69)
            self.assertAlmostEqual(s_json["pitchScale"], -0.06)

    def test_aivisspeech_retries_transient_error(self):
        attempts = {"count": 0}

        def fake_post(url, params=None, json=None, timeout=None):
            if url.endswith("/audio_query"):
                attempts["count"] += 1
                if attempts["count"] == 1:
                    raise ConnectionError("transient error")
                resp = MagicMock()
                resp.raise_for_status.return_value = None
                resp.json.return_value = {"speedScale": 1.0}
                return resp
            resp = MagicMock()
            resp.raise_for_status.return_value = None
            resp.content = _make_dummy_wav_bytes()
            return resp

        def fake_convert(wav_files, output_mp3_path, work_dir):
            output_mp3_path.write_bytes(b"ID3" + b"\x00" * 64)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_mp3 = Path(tmpdir) / "retry.mp3"
            with (
                patch.object(poc_pipeline.requests, "post", side_effect=fake_post),
                patch.object(poc_pipeline, "_convert_wavs_to_mp3", side_effect=fake_convert),
                patch.object(poc_pipeline.time, "sleep", return_value=None),
            ):
                poc_pipeline._synthesize_aivisspeech_sync("リトライ確認のテストです。", out_mp3)

            self.assertEqual(attempts["count"], 2)
            self.assertTrue(out_mp3.exists())

    def test_fallback_chain_aivisspeech_success(self):
        with (
            patch.object(poc_pipeline, "generate_speech_aivisspeech", new_callable=AsyncMock) as m_aivis,
            patch.object(poc_pipeline, "generate_speech_voicepeak", new_callable=AsyncMock) as m_vp,
            patch.object(poc_pipeline, "generate_speech_edge_tts", new_callable=AsyncMock) as m_edge,
        ):
            used = asyncio.run(
                poc_pipeline.generate_speech_async("テスト", Path("dummy.mp3"), engine="aivisspeech")
            )
            self.assertEqual(used, "aivisspeech")
            m_aivis.assert_awaited_once()
            m_vp.assert_not_awaited()
            m_edge.assert_not_awaited()

    def test_fallback_chain_aivisspeech_to_voicepeak(self):
        with (
            patch.object(
                poc_pipeline,
                "generate_speech_aivisspeech",
                new_callable=AsyncMock,
                side_effect=RuntimeError("aivisspeech down"),
            ) as m_aivis,
            patch.object(poc_pipeline, "generate_speech_voicepeak", new_callable=AsyncMock) as m_vp,
            patch.object(poc_pipeline, "generate_speech_edge_tts", new_callable=AsyncMock) as m_edge,
        ):
            used = asyncio.run(
                poc_pipeline.generate_speech_async("テスト", Path("dummy.mp3"), engine="aivisspeech")
            )
            self.assertEqual(used, "voicepeak")
            m_aivis.assert_awaited_once()
            m_vp.assert_awaited_once()
            m_edge.assert_not_awaited()

    def test_fallback_chain_aivisspeech_to_voicepeak_to_edge_tts(self):
        with (
            patch.object(
                poc_pipeline,
                "generate_speech_aivisspeech",
                new_callable=AsyncMock,
                side_effect=RuntimeError("aivisspeech down"),
            ) as m_aivis,
            patch.object(
                poc_pipeline,
                "generate_speech_voicepeak",
                new_callable=AsyncMock,
                side_effect=RuntimeError("voicepeak down"),
            ) as m_vp,
            patch.object(poc_pipeline, "generate_speech_edge_tts", new_callable=AsyncMock) as m_edge,
        ):
            used = asyncio.run(
                poc_pipeline.generate_speech_async("テスト", Path("dummy.mp3"), engine="aivisspeech")
            )
            self.assertEqual(used, "edge_tts")
            m_aivis.assert_awaited_once()
            m_vp.assert_awaited_once()
            m_edge.assert_awaited_once()

    def test_explicit_edge_voice_bypasses_local_engines(self):
        with (
            patch.object(poc_pipeline, "generate_speech_aivisspeech", new_callable=AsyncMock) as m_aivis,
            patch.object(poc_pipeline, "generate_speech_voicepeak", new_callable=AsyncMock) as m_vp,
            patch.object(poc_pipeline, "generate_speech_edge_tts", new_callable=AsyncMock) as m_edge,
        ):
            used = asyncio.run(
                poc_pipeline.generate_speech_async(
                    "テスト",
                    Path("dummy.mp3"),
                    voice="ja-JP-NanamiNeural",
                    engine="aivisspeech",
                )
            )
            self.assertEqual(used, "edge_tts")
            m_aivis.assert_not_awaited()
            m_vp.assert_not_awaited()
            m_edge.assert_awaited_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
