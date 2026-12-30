#!/usr/bin/env python3
"""
Automated Verification Suite for Readout Personal Knowledge Curator.
Tests:
  1. 7-axis weighted score calculation
  2. 6-part slot-based selection (Core×2 / Discovery×2 / Wild Card×2, no duplicate URL/theme, no low-quality padding)
  3. Anti-overfitting guarantee (Wild Card prompt never receives preference profile)
  4. Mechanical paywall / 404 / short-body exclusion + academic abstract exception
  5. TTS sanitizer separation (natural English in default path vs VOICEPEAK-only katakanization) & script prompt rules
  6. VOICEPEAK per-chunk retry recovery (code 3221225477 / code 1) & tts_engine return
  7. 6-part curation structure + backward compatibility with legacy 3-part / part4_connections
  8. Zero-wait instant enqueue (with tts_engine propagation), 5-level feedback + memo, Matrix Note, and FastAPI endpoints
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

import curator_engine
import curator_sources
import main
import poc_pipeline
import queue_manager
import usage_tracker


def test_seven_axis_weighted_score():
    print("[Test 1] 7-axis weighted score calculation...")
    # Weights: 0.20, 0.20, 0.20, 0.15, 0.10, 0.10, 0.05
    scores = {
        "question_depth": 5.0,     # 1.00
        "explanatory_power": 4.0,  # 0.80
        "evidence_quality": 4.0,   # 0.80
        "originality": 3.0,        # 0.45
        "long_term_value": 5.0,    # 0.50
        "curiosity": 2.0,          # 0.20
        "audio_suitability": 4.0,  # 0.20
    }
    expected = 3.95
    actual = curator_engine.compute_weighted_score(scores)
    assert actual == expected, f"Expected {expected}, got {actual}"

    # Clamping out-of-range values
    clamped = curator_engine.compute_weighted_score(
        {k: 99.0 for k in curator_engine.SEVEN_AXIS_WEIGHTS}
    )
    assert clamped == 5.0, f"Expected clamped 5.0, got {clamped}"
    print("  PASS")


def test_slot_based_selection():
    print("[Test 2] 9-part slot-based selection (Core×3, Discovery×3, Wild Card×3, dedup & no padding)...")
    # Core pool:
    # - "Pricing Strategy Field Experiments in Retail": lower weighted_score (4.2) but max interest_fit (5.0) -> wins core_1
    # - "Retail Pricing Strategy Field Experiments Revisited": same topic as core_1 -> must be skipped
    # - "Organizational Incentive Design Across Multinationals": distinct topic & domain -> wins core_2
    # - "General High Score Operations": distinct topic & domain -> wins core_3
    core_pool = [
        {
            "title": "General High Score Operations",
            "url": "https://a.example.com/1",
            "domain": "a.example.com",
            "weighted_score": 4.5,
            "interest_fit": 1.0,
            "novelty": 2.0,
            "scores": {"curiosity": 2.0, "originality": 2.0},
        },
        {
            "title": "Pricing Strategy Field Experiments in Retail",
            "url": "https://b.example.com/2",
            "domain": "b.example.com",
            "weighted_score": 4.2,
            "interest_fit": 5.0,
            "novelty": 3.0,
            "scores": {"curiosity": 3.0, "originality": 3.0},
        },
        {
            "title": "Retail Pricing Strategy Field Experiments Revisited",
            "url": "https://b2.example.com/2-dup",
            "domain": "b2.example.com",
            "weighted_score": 4.1,
            "interest_fit": 4.9,
            "novelty": 3.0,
            "scores": {"curiosity": 3.0, "originality": 3.0},
        },
        {
            "title": "Organizational Incentive Design Across Multinationals",
            "url": "https://c.example.com/3",
            "domain": "c.example.com",
            "weighted_score": 4.3,
            "interest_fit": 4.5,
            "novelty": 3.5,
            "scores": {"curiosity": 3.5, "originality": 3.5},
        },
    ]
    disc_pool = [
        {
            "title": "Boring Familiar Survey",
            "url": "https://d1.example.com/4",
            "domain": "d1.example.com",
            "weighted_score": 4.4,
            "interest_fit": 4.0,
            "novelty": 1.0,
            "scores": {"curiosity": 2.0, "originality": 2.0},
        },
        {
            "title": "Collective Intelligence in Urban Transit Networks",
            "url": "https://d2.example.com/5",
            "domain": "d2.example.com",
            "weighted_score": 4.1,
            "interest_fit": 3.0,
            "novelty": 5.0,
            "scores": {"curiosity": 4.0, "originality": 4.0},
        },
        {
            "title": "Behavioral Economics of Preventive Healthcare",
            "url": "https://d3.example.com/6",
            "domain": "d3.example.com",
            "weighted_score": 4.0,
            "interest_fit": 3.5,
            "novelty": 4.6,
            "scores": {"curiosity": 4.0, "originality": 4.0},
        },
    ]
    wc_pool = [
        {
            "title": "Dry Academic Baseline",
            "url": "https://e1.example.com/7",
            "domain": "e1.example.com",
            "weighted_score": 4.3,
            "interest_fit": 0.0,
            "novelty": 2.0,
            "scores": {"curiosity": 1.5, "originality": 1.5},
        },
        {
            "title": "Why Ancient Polynesians Mapped Ocean Swells",
            "url": "https://e2.example.com/8",
            "domain": "e2.example.com",
            "weighted_score": 3.9,
            "interest_fit": 0.0,
            "novelty": 5.0,
            "scores": {"curiosity": 5.0, "originality": 5.0},
        },
        {
            "title": "How Mycelium Networks Balance Forest Nutrients",
            "url": "https://e3.example.com/9",
            "domain": "e3.example.com",
            "weighted_score": 4.0,
            "interest_fit": 0.0,
            "novelty": 4.8,
            "scores": {"curiosity": 4.8, "originality": 4.7},
        },
    ]

    selected = curator_engine.select_slots(core_pool, disc_pool, wc_pool)
    assert len(selected) == 9
    assert selected["core_1"]["title"] == "Pricing Strategy Field Experiments in Retail"
    # Duplicate-theme article must be skipped; distinct Core #2 and Core #3 win
    assert selected["core_2"]["title"] == "Organizational Incentive Design Across Multinationals"
    assert selected["core_3"]["title"] == "General High Score Operations"
    assert selected["discovery_1"]["title"] == "Collective Intelligence in Urban Transit Networks"
    assert selected["discovery_2"]["title"] == "Behavioral Economics of Preventive Healthcare"
    assert selected["discovery_3"]["title"] == "Boring Familiar Survey"
    assert selected["wildcard_1"]["title"] == "Why Ancient Polynesians Mapped Ocean Swells"
    assert selected["wildcard_2"]["title"] == "How Mycelium Networks Balance Forest Nutrients"
    assert selected["wildcard_3"]["title"] == "Dry Academic Baseline"

    # All 9 selected URLs must be strictly unique
    urls = [curator_sources.normalize_url(v["url"]) for v in selected.values() if v]
    assert len(urls) == 9 and len(set(urls)) == 9, f"Duplicate URLs found: {urls}"

    # Shortage & no artificial padding test: only 1 good Wild Card + 1 low-quality (<2.5) candidate
    short_wc_pool = [
        wc_pool[1],
        {
            "title": "Low Quality Clickbait",
            "url": "https://low.example.com/bad",
            "domain": "low.example.com",
            "weighted_score": 1.8,
            "interest_fit": 0.0,
            "novelty": 4.0,
            "scores": {"curiosity": 4.0, "originality": 4.0},
        },
    ]
    short_sel = curator_engine.select_slots(core_pool, disc_pool, short_wc_pool)
    assert short_sel["wildcard_1"]["title"] == "Why Ancient Polynesians Mapped Ocean Swells"
    assert short_sel["wildcard_2"] is None, "Low-quality candidate should not be padded into wildcard_2"
    assert short_sel["wildcard_3"] is None, "Shortage should not be padded into wildcard_3"
    print("  PASS")


def test_wildcard_anti_overfitting():
    print("[Test 3] Anti-overfitting: Wild Card prompt never receives user preference profile...")
    secret_pref = "SUPER_SECRET_USER_PREFERENCE_TOKEN_XYZ_999"
    sample_cands = [
        {
            "title": "Why Cities Grow Like Organisms",
            "url": "https://example.org/cities",
            "source_name": "Example Essay",
            "author": "Jane Doe",
            "published_at": "2026-11-01",
            "access_type": "free_full_text",
            "content": "A" * 1000,
        }
    ]
    core_prompt = curator_engine.build_core_evaluation_prompt(sample_cands, secret_pref)
    wc_prompt = curator_engine.build_wildcard_evaluation_prompt(sample_cands)
    assert secret_pref in core_prompt, "Core prompt must include preference summary"
    assert secret_pref not in wc_prompt, "Wild Card prompt MUST NOT include preference summary"

    # Also verify _evaluate_track(..., track='wildcard', core_preference_summary=secret_pref) ignores it
    captured_prompts = []

    def fake_gemini(prompt, **kwargs):
        captured_prompts.append(prompt)
        return json.dumps(
            [
                {
                    "index": 0,
                    "scores": {k: 4.0 for k in curator_engine.SEVEN_AXIS_WEIGHTS},
                    "interest_fit": 0.0,
                    "novelty": 4.5,
                    "reason_ja": "テスト評価",
                }
            ]
        )

    with patch.object(curator_engine, "_call_llm_text", side_effect=fake_gemini):
        curator_engine._evaluate_track(sample_cands, "wildcard", core_preference_summary=secret_pref)

    assert len(captured_prompts) == 1
    assert secret_pref not in captured_prompts[0], "Wild Card LLM call leaked preference profile!"
    print("  PASS")


def test_paywall_and_verification_filters():
    print("[Test 4] Paywall, 404, short-body exclusion & academic abstract exception...")
    # A. Known paywall domain
    res_pw_dom = curator_sources.verify_and_extract_candidate(
        {"title": "WSJ Piece", "url": "https://www.wsj.com/articles/test-123"}
    )
    assert not res_pw_dom["verified"] and "paywall_domain" in (res_pw_dom["rejection_reason"] or "")

    # B. HTTP 404
    mock_404 = MagicMock(status_code=404, url="https://open.example.com/404", headers={})
    with patch("curator_sources.requests.get", return_value=mock_404):
        res_404 = curator_sources.verify_and_extract_candidate(
            {"title": "Dead Link", "url": "https://open.example.com/404"}
        )
    assert not res_404["verified"] and res_404["rejection_reason"] == "http_404"

    # C. Paywall text in short body
    mock_pw_html = MagicMock(
        status_code=200,
        url="https://open.example.com/member",
        headers={"content-type": "text/html"},
        apparent_encoding="utf-8",
        encoding="utf-8",
        text="<html><body><article><p>Subscribe to continue reading this exclusive article.</p></article></body></html>",
    )
    with patch("curator_sources.requests.get", return_value=mock_pw_html):
        res_pw = curator_sources.verify_and_extract_candidate(
            {"title": "Locked", "url": "https://open.example.com/member"}
        )
    assert not res_pw["verified"] and "paywall" in (res_pw["rejection_reason"] or "")

    # D. Short body (< 800 chars) rejected for regular web article
    short_html = "<html><body><article><p>" + ("Short paragraph. " * 10) + "</p></article></body></html>"
    mock_short = MagicMock(
        status_code=200,
        url="https://open.example.com/short",
        headers={"content-type": "text/html"},
        apparent_encoding="utf-8",
        encoding="utf-8",
        text=short_html,
    )
    with patch("curator_sources.requests.get", return_value=mock_short):
        res_short = curator_sources.verify_and_extract_candidate(
            {"title": "Short", "url": "https://open.example.com/short"}
        )
    assert not res_short["verified"] and "content_too_short" in (res_short["rejection_reason"] or "")

    # E. Academic abstract exception (allow_abstract_only=True with >= 250 chars abstract)
    with patch("curator_sources.requests.get", return_value=mock_short):
        res_acad = curator_sources.verify_and_extract_candidate(
            {
                "title": "NBER Paper",
                "url": "https://www.nber.org/papers/w99999",
                "allow_abstract_only": True,
                "abstract": "This empirical study investigates organizational incentives across 500 firms. " * 6,
            }
        )
    assert res_acad["verified"] and res_acad["access_type"] == "open_abstract"
    print("  PASS")


def test_katakana_sanitizer_and_prompts():
    print("[Test 5] TTS sanitizer separation & natural-English script prompt rules...")
    sample = "**最新**のAIとLLM、API、GDP、SaaSがROIやKPIを改善し、MITやRIETI、P&G、PANAS、HBRの知見も活かされる。"
    sanitized = poc_pipeline.sanitize_script_for_tts(sample)
    assert "**" not in sanitized, f"Markdown markers should be stripped: {sanitized}"
    # Default sanitize_script_for_tts() keeps natural English acronyms (for AivisSpeech / Edge-TTS / display)
    for kept in ("AI", "LLM", "API", "GDP", "SaaS", "ROI", "KPI", "MIT", "RIETI", "P&G", "PANAS", "HBR"):
        assert kept in sanitized, f"Expected natural English '{kept}' to remain in sanitize_script_for_tts(): {sanitized}"
    for not_converted in ("エーアイ", "エルエルエム", "エーピーアイ", "ジーディーピー", "サース"):
        assert not_converted not in sanitized, f"Unexpected katakanization '{not_converted}' in sanitize_script_for_tts(): {sanitized}"

    # VOICEPEAK-only helper katakanize_english_for_voicepeak() still converts acronyms with word-boundary protection
    vp_katakana = poc_pipeline.katakanize_english_for_voicepeak(sanitized)
    for expected in ("エーアイ", "エルエルエム", "エーピーアイ", "ジーディーピー", "サース", "アールオーアイ", "ケーピーアイ", "エムアイティー", "リエティ", "ピーアンドジー", "パナス", "エイチビーアール"):
        assert expected in vp_katakana, f"Expected '{expected}' in VOICEPEAK katakana text: {vp_katakana}"
    for forbidden in ("AI", "LLM", "API", "GDP", "SaaS", "ROI", "KPI", "MIT", "RIETI", "P&G", "PANAS", "HBR"):
        assert forbidden not in vp_katakana, f"Unexpected raw acronym '{forbidden}' remained for VOICEPEAK: {vp_katakana}"

    # Ensure word boundary protection (do not corrupt substrings inside longer tokens)
    safe_word = poc_pipeline.katakanize_english_for_voicepeak("EMAIL と MAIN はそのまま")
    assert "EMAIL" in safe_word and "MAIN" in safe_word, f"Word boundary broken: {safe_word}"

    # Verify forced-katakana instructions are removed while faithful tone & no-exaggeration rules remain in Web/PDF rewrite prompts
    for prompt_text in (poc_pipeline.PODCAST_REWRITE_PROMPT, poc_pipeline.PDF_REWRITE_PROMPT):
        for removed in ("徹底カタカナ化", "アルファベット表記を本文に一切残さない", "AI → エーアイ", "英字はカタカナ"):
            assert removed not in prompt_text, f"Legacy VOICEPEAK forced-katakana instruction remained: {removed}"
        assert "無理にカタカナ化せず" in prompt_text
        assert "革新的な" in prompt_text and "画期的な" in prompt_text
        assert "追記しないでください" in prompt_text

    # Verify Curator script prompt: 7-step, inflated char target & forced-katakana removed, source-faithful & calm tone enforced
    sample_cand = {
        "title": "Why Organizations Misread Incentives",
        "source_name": "Knowledge at Wharton",
        "author": "Test Author",
        "published_at": "2026-11-25",
        "access_type": "free_full_text",
        "content": "Empirical study body text about organizational incentives." * 20,
    }
    script_prompt = curator_engine.build_part_script_prompt("core", sample_cand)
    for forbidden in (
        "7ステップ",
        "2,800〜4,200字",
        "さらに考えたい問い",
        "AIによる構造的分析",
        "徹底カタカナ化",
        "アルファベットを本文に一切残さない",
        "媒体名カタカナ",
        "AI → エーアイ",
        "音声合成（VOICEPEAK）向け",
    ):
        assert forbidden not in script_prompt, f"Legacy instruction remained: {forbidden}"
    for required in (
        "無理にカタカナ化せず",
        "媒体名",
        "日本語タイトル",
        "革新的な",
        "画期的な",
        "パラダイムシフト",
        "ゲームチェンジャー",
        "一切追記しないでください",
        "1,200〜2,800",
    ):
        assert required in script_prompt, f"Missing required faithful-script rule: {required}"

    # Verify Chapters 1-6 strict evaluation criteria in all 3 track prompts
    for eval_prompt in (
        curator_engine.build_core_evaluation_prompt([sample_cand], "test pref"),
        curator_engine.build_discovery_evaluation_prompt([sample_cand], "test pref"),
        curator_engine.build_wildcard_evaluation_prompt([sample_cand]),
    ):
        for kw in ("レイオフ", "四半期決算", "7つの習慣", "定説", "数年後", "question_depth", "evidence_quality"):
            assert kw in eval_prompt, f"Missing Ch1-6 evaluation criterion '{kw}'"

    # Verify Part 4 Connections generator is removed
    assert not hasattr(curator_engine, "_generate_connections_script"), "_generate_connections_script should be removed"
    print("  PASS")


def test_voicepeak_chunk_retry_and_engine_return():
    print("[Test 6] VOICEPEAK per-chunk retry (code 3221225477 / code 1) & tts_engine return...")
    tmp_dir = Path(tempfile.mkdtemp(prefix="readout_vp_retry_test_"))
    try:
        out_mp3 = tmp_dir / "out.mp3"
        fake_vp_exe = tmp_dir / "voicepeak.exe"
        fake_vp_exe.write_bytes(b"fake")

        vp_calls = []

        def fake_subprocess_run(cmd, capture_output=True, text=True, check=False):
            exe = str(cmd[0]).lower()
            if "voicepeak" in exe:
                vp_calls.append(cmd)
                attempt_no = len(vp_calls)
                out_wav = Path(cmd[cmd.index("-o") + 1])
                if attempt_no == 1:
                    return MagicMock(returncode=3221225477, stdout="", stderr="Access Violation")
                if attempt_no == 2:
                    return MagicMock(returncode=1, stdout="", stderr="Another instance is running")
                out_wav.write_bytes(b"RIFF" + b"\x00" * 256)
                return MagicMock(returncode=0, stdout="", stderr="")
            else:
                # ffmpeg conversion
                Path(cmd[-1]).write_bytes(b"ID3" + b"\x00" * 512)
                return MagicMock(returncode=0, stdout="", stderr="")

        with (
            patch.object(poc_pipeline, "VOICEPEAK_PATH", fake_vp_exe),
            patch.object(poc_pipeline, "VOICEPEAK_RETRY_BACKOFFS", (0.01, 0.01)),
            patch.object(poc_pipeline, "VOICEPEAK_CHUNK_COOLDOWN_SEC", 0.0),
            patch("poc_pipeline.subprocess.run", side_effect=fake_subprocess_run),
        ):
            used_engine = asyncio.run(
                poc_pipeline.generate_speech_async("これはリトライ検証用のテスト原稿です。", out_mp3, engine="voicepeak")
            )
            assert used_engine == "voicepeak", f"Expected 'voicepeak', got '{used_engine}'"
            assert len(vp_calls) == 3, f"Expected 3 attempts (2 failures + 1 success), got {len(vp_calls)}"
            assert out_mp3.exists() and out_mp3.stat().st_size > 0
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    print("  PASS")


def test_instant_enqueue_and_feedback_and_api():
    print("[Test 7 & 8] 9-part structure, legacy 3-part/part4 compat, instant 0s enqueue (tts_engine), feedback+memo, Matrix Note, FastAPI...")
    tmp_dir = Path(tempfile.mkdtemp(prefix="readout_curator_test_"))
    try:
        orig_c_dir = curator_engine.CURATOR_DIR
        orig_ca_dir = curator_engine.CURATOR_AUDIO_DIR
        orig_h_file = curator_engine.HISTORY_FILE
        orig_out_dir = curator_engine.OUTPUT_DIR
        orig_q_file = queue_manager.QUEUE_FILE
        orig_q_out = queue_manager.OUTPUT_DIR
        orig_main_out = main.OUTPUT_DIR

        curator_engine.CURATOR_DIR = tmp_dir / "curator"
        curator_engine.CURATOR_AUDIO_DIR = curator_engine.CURATOR_DIR / "audio"
        curator_engine.HISTORY_FILE = curator_engine.CURATOR_DIR / "history.json"
        curator_engine.OUTPUT_DIR = tmp_dir / "output"
        queue_manager.QUEUE_FILE = tmp_dir / "queue.json"
        queue_manager.OUTPUT_DIR = tmp_dir / "output"
        main.OUTPUT_DIR = tmp_dir / "output"
        curator_engine.ensure_dirs()

        # A. New 9-part daily JSON (2026-11-26)
        test_date = "2026-11-26"
        mp3_name = f"{test_date}_part1_core_1.mp3"
        (curator_engine.CURATOR_AUDIO_DIR / mp3_name).write_bytes(b"ID3" + b"\x00" * 1024)

        nine_part_doc = {
            "date": test_date,
            "generated_at": "2026-11-26T03:00:00+09:00",
            "shortfall_warning": None,
            "parts_total": 9,
            "parts_ready": 1,
            "parts": [
                {
                    "part_id": "part1_core_1",
                    "part_type": "core",
                    "part_label": "Core #1: Core Deep Dive",
                    "title": "組織の意思決定バイアスを測る新手法",
                    "why_selected": "実証データに基づく高い説明力",
                    "source": {
                        "original_title": "Measuring Decision Bias",
                        "source_name": "Knowledge at Wharton",
                        "author": "Test Author",
                        "published_at": "2026-11-20",
                        "url": "https://knowledge.wharton.upenn.edu/article/test-bias/",
                        "access_type": "free_full_text",
                        "lang": "en",
                    },
                    "scores": {k: 4.5 for k in curator_engine.SEVEN_AXIS_WEIGHTS},
                    "weighted_score": 4.5,
                    "interest_fit": 4.8,
                    "novelty": 4.0,
                    "estimated_minutes": 6,
                    "script_chars": 2100,
                    "script_text": "これはテスト用の音声解説原稿です。",
                    "audio_filename": mp3_name,
                    "audio_status": "ready",
                    "audio_duration_sec": 360.0,
                    "tts_engine": "voicepeak",
                    "enqueued": False,
                    "queue_item_id": None,
                    "feedback": None,
                },
                {
                    "part_id": "part1_core_2",
                    "part_type": "core",
                    "part_label": "Core #2: Core Deep Dive",
                    "title": "価格弾力性フィールド実験の最新知見",
                    "why_selected": "実務直結の定量エビデンス",
                    "source": {"source_name": "MIT SMR", "url": "https://sloanreview.mit.edu/test-2/", "access_type": "free_full_text"},
                    "scores": {k: 4.3 for k in curator_engine.SEVEN_AXIS_WEIGHTS},
                    "weighted_score": 4.3,
                    "interest_fit": 4.6,
                    "novelty": 3.8,
                    "estimated_minutes": 6,
                    "script_chars": 2000,
                    "script_text": "テスト原稿2。",
                    "audio_filename": f"{test_date}_part1_core_2.mp3",
                    "audio_status": "script_only",
                    "audio_duration_sec": 0.0,
                    "tts_engine": None,
                    "enqueued": False,
                    "queue_item_id": None,
                    "feedback": None,
                },
                {
                    "part_id": "part1_core_3",
                    "part_type": "core",
                    "part_label": "Core #3: Core Deep Dive",
                    "title": "組織内インセンティブ設計と長期成果の関係",
                    "why_selected": "長期パネルデータによる実証分析",
                    "source": {"source_name": "RIETI", "url": "https://www.rieti.go.jp/test-3/", "access_type": "free_full_text"},
                    "scores": {k: 4.2 for k in curator_engine.SEVEN_AXIS_WEIGHTS},
                    "weighted_score": 4.2,
                    "interest_fit": 4.4,
                    "novelty": 3.9,
                    "estimated_minutes": 5,
                    "script_chars": 1800,
                    "script_text": "テスト原稿3。",
                    "audio_filename": f"{test_date}_part1_core_3.mp3",
                    "audio_status": "script_only",
                    "audio_duration_sec": 0.0,
                    "tts_engine": None,
                    "enqueued": False,
                    "queue_item_id": None,
                    "feedback": None,
                },
                {
                    "part_id": "part2_discovery_1",
                    "part_type": "discovery",
                    "part_label": "Discovery #1: Discovery Deep Dive",
                    "title": "都市交通と集合知の創発メカニズム",
                    "why_selected": "隣接領域からの新鮮な視点",
                    "source": {"source_name": "Works in Progress", "url": "https://worksinprogress.co/test-4/", "access_type": "free_full_text"},
                    "scores": {k: 4.2 for k in curator_engine.SEVEN_AXIS_WEIGHTS},
                    "weighted_score": 4.2,
                    "interest_fit": 3.8,
                    "novelty": 4.8,
                    "estimated_minutes": 6,
                    "script_chars": 2000,
                    "script_text": "テスト原稿4。",
                    "audio_filename": f"{test_date}_part2_discovery_1.mp3",
                    "audio_status": "script_only",
                    "audio_duration_sec": 0.0,
                    "tts_engine": None,
                    "enqueued": False,
                    "queue_item_id": None,
                    "feedback": None,
                },
                {
                    "part_id": "part2_discovery_2",
                    "part_type": "discovery",
                    "part_label": "Discovery #2: Discovery Deep Dive",
                    "title": "行動経済学で解き明かす予防医療の設計",
                    "why_selected": "行動科学の応用事例",
                    "source": {"source_name": "Behavioral Scientist", "url": "https://behavioralscientist.org/test-5/", "access_type": "free_full_text"},
                    "scores": {k: 4.1 for k in curator_engine.SEVEN_AXIS_WEIGHTS},
                    "weighted_score": 4.1,
                    "interest_fit": 3.6,
                    "novelty": 4.5,
                    "estimated_minutes": 5,
                    "script_chars": 1700,
                    "script_text": "テスト原稿5。",
                    "audio_filename": f"{test_date}_part2_discovery_2.mp3",
                    "audio_status": "script_only",
                    "audio_duration_sec": 0.0,
                    "tts_engine": None,
                    "enqueued": False,
                    "queue_item_id": None,
                    "feedback": None,
                },
                {
                    "part_id": "part2_discovery_3",
                    "part_type": "discovery",
                    "part_label": "Discovery #3: Discovery Deep Dive",
                    "title": "社会制度の変化と長期生産性の実証検証",
                    "why_selected": "歴史的データに基づく構造比較",
                    "source": {"source_name": "Our World in Data", "url": "https://ourworldindata.org/test-6/", "access_type": "free_full_text"},
                    "scores": {k: 4.0 for k in curator_engine.SEVEN_AXIS_WEIGHTS},
                    "weighted_score": 4.0,
                    "interest_fit": 3.5,
                    "novelty": 4.4,
                    "estimated_minutes": 5,
                    "script_chars": 1650,
                    "script_text": "テスト原稿6。",
                    "audio_filename": f"{test_date}_part2_discovery_3.mp3",
                    "audio_status": "script_only",
                    "audio_duration_sec": 0.0,
                    "tts_engine": None,
                    "enqueued": False,
                    "queue_item_id": None,
                    "feedback": None,
                },
                {
                    "part_id": "part3_wildcard_1",
                    "part_type": "wildcard",
                    "part_label": "Wild Card #1: Wild Card",
                    "title": "古代ポリネシアの波浪航法と空間認知",
                    "why_selected": "意外性と知的好奇心",
                    "source": {"source_name": "The Conversation", "url": "https://theconversation.com/test-7/", "access_type": "free_full_text"},
                    "scores": {k: 4.2 for k in curator_engine.SEVEN_AXIS_WEIGHTS},
                    "weighted_score": 4.2,
                    "interest_fit": 0.0,
                    "novelty": 5.0,
                    "estimated_minutes": 5,
                    "script_chars": 1600,
                    "script_text": "テスト原稿7。",
                    "audio_filename": f"{test_date}_part3_wildcard_1.mp3",
                    "audio_status": "script_only",
                    "audio_duration_sec": 0.0,
                    "tts_engine": None,
                    "enqueued": False,
                    "queue_item_id": None,
                    "feedback": None,
                },
                {
                    "part_id": "part3_wildcard_2",
                    "part_type": "wildcard",
                    "part_label": "Wild Card #2: Wild Card",
                    "title": "菌根ネットワークが森の栄養循環を調整する仕組み",
                    "why_selected": "生態系の構造的メカニズム",
                    "source": {"source_name": "Our World in Data", "url": "https://ourworldindata.org/test-8/", "access_type": "free_full_text"},
                    "scores": {k: 4.1 for k in curator_engine.SEVEN_AXIS_WEIGHTS},
                    "weighted_score": 4.1,
                    "interest_fit": 0.0,
                    "novelty": 4.9,
                    "estimated_minutes": 5,
                    "script_chars": 1550,
                    "script_text": "テスト原稿8。",
                    "audio_filename": f"{test_date}_part3_wildcard_2.mp3",
                    "audio_status": "script_only",
                    "audio_duration_sec": 0.0,
                    "tts_engine": None,
                    "enqueued": False,
                    "queue_item_id": None,
                    "feedback": None,
                },
                {
                    "part_id": "part3_wildcard_3",
                    "part_type": "wildcard",
                    "part_label": "Wild Card #3: Wild Card",
                    "title": "中世の計量標準統一が商業圏を広げた過程",
                    "why_selected": "歴史的制度設計の知的好奇心",
                    "source": {"source_name": "Works in Progress", "url": "https://worksinprogress.co/test-9/", "access_type": "free_full_text"},
                    "scores": {k: 4.0 for k in curator_engine.SEVEN_AXIS_WEIGHTS},
                    "weighted_score": 4.0,
                    "interest_fit": 0.0,
                    "novelty": 4.8,
                    "estimated_minutes": 5,
                    "script_chars": 1500,
                    "script_text": "テスト原稿9。",
                    "audio_filename": f"{test_date}_part3_wildcard_3.mp3",
                    "audio_status": "script_only",
                    "audio_duration_sec": 0.0,
                    "tts_engine": None,
                    "enqueued": False,
                    "queue_item_id": None,
                    "feedback": None,
                },
            ],
        }
        (curator_engine.CURATOR_DIR / f"daily_{test_date}.json").write_text(
            json.dumps(nine_part_doc, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # B. Legacy 3-part + part4_connections JSON (2026-11-25) for backward compatibility
        legacy_date = "2026-11-25"
        legacy_mp3 = f"{legacy_date}_part1_core.mp3"
        (curator_engine.CURATOR_AUDIO_DIR / legacy_mp3).write_bytes(b"ID3" + b"\x00" * 1024)
        legacy_doc = {
            "date": legacy_date,
            "generated_at": "2026-11-25T03:00:00+09:00",
            "shortfall_warning": None,
            "parts_total": 2,
            "parts_ready": 1,
            "parts": [
                {
                    "part_id": "part1_core",
                    "part_type": "core",
                    "part_label": "Part 1: Core Deep Dive",
                    "title": "旧3パート互換テスト記事",
                    "why_selected": "旧フォーマットの互換確認",
                    "source": {
                        "original_title": "Legacy Compat Article",
                        "source_name": "Knowledge at Wharton",
                        "url": "https://knowledge.wharton.upenn.edu/article/legacy-compat/",
                        "access_type": "free_full_text",
                    },
                    "scores": {k: 4.2 for k in curator_engine.SEVEN_AXIS_WEIGHTS},
                    "weighted_score": 4.2,
                    "estimated_minutes": 10,
                    "script_chars": 3000,
                    "script_text": "旧フォーマットのテスト原稿。",
                    "audio_filename": legacy_mp3,
                    "audio_status": "ready",
                    "audio_duration_sec": 500.0,
                    "tts_engine": "voicepeak",
                    "enqueued": False,
                    "queue_item_id": None,
                    "feedback": None,
                },
                {
                    "part_id": "part4_connections",
                    "part_type": "connections",
                    "part_label": "Part 4: Connections",
                    "title": "過去ログ互換テスト",
                    "why_selected": "旧フォーマットの互換確認",
                    "source": {"source_name": "Legacy", "url": "", "access_type": "synthesis"},
                    "scores": {},
                    "weighted_score": None,
                    "estimated_minutes": 3,
                    "script_chars": 800,
                    "script_text": "過去ログのテスト。",
                    "audio_filename": f"{legacy_date}_part4_connections.mp3",
                    "audio_status": "script_only",
                    "audio_duration_sec": 0.0,
                    "enqueued": False,
                    "queue_item_id": None,
                    "feedback": None,
                },
            ],
        }
        (curator_engine.CURATOR_DIR / f"daily_{legacy_date}.json").write_text(
            json.dumps(legacy_doc, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # Test API with auth temporarily bypassed if configured
        orig_u, orig_p = main.READOUT_USERNAME, main.READOUT_PASSWORD
        main.READOUT_USERNAME, main.READOUT_PASSWORD = None, None
        try:
            client = TestClient(main.app)

            r_dates = client.get("/api/curator/dates")
            assert r_dates.status_code == 200
            assert test_date in r_dates.json()["dates"]
            assert legacy_date in r_dates.json()["dates"]

            # Verify 9-part daily response
            r_daily = client.get(f"/api/curator/daily?date={test_date}")
            assert r_daily.status_code == 200
            parts_resp = r_daily.json()["daily"]["parts"]
            assert len(parts_resp) == 9
            assert [p["part_id"] for p in parts_resp] == [
                "part1_core_1",
                "part1_core_2",
                "part1_core_3",
                "part2_discovery_1",
                "part2_discovery_2",
                "part2_discovery_3",
                "part3_wildcard_1",
                "part3_wildcard_2",
                "part3_wildcard_3",
            ]
            assert parts_resp[0]["tts_engine"] == "voicepeak"

            # Zero-wait instant enqueue on new 6-part ID (part1_core_1)
            r_enq = client.post(
                "/api/curator/enqueue",
                json={"date": test_date, "part_id": "part1_core_1"},
            )
            assert r_enq.status_code == 200
            enq_data = r_enq.json()
            assert enq_data["instant_ready"] is True
            assert enq_data["item"]["status"] == "ready"
            assert enq_data["item"]["tts_engine"] == "voicepeak"
            assert (curator_engine.OUTPUT_DIR / f"{enq_data['item']['id']}.mp3").exists()

            # 5-level feedback + reason chips + memo on new 6-part ID
            r_fb = client.post(
                "/api/curator/feedback",
                json={
                    "date": test_date,
                    "part_id": "part1_core_1",
                    "rating": "非常に面白かった",
                    "reasons": ["視点が新鮮", "根拠が強い"],
                    "memo": "意思決定の定量化が実務に効く",
                },
            )
            assert r_fb.status_code == 200
            fb_data = r_fb.json()
            assert fb_data["feedback"]["rating"] == 5
            assert "視点が新鮮" in fb_data["core_preference_summary"]
            assert "意思決定の定量化が実務に効く" in fb_data["core_preference_summary"]

            # Backward compatibility: legacy 3-part (part1_core) enqueue, feedback & Matrix Note
            r_leg_daily = client.get(f"/api/curator/daily?date={legacy_date}")
            assert r_leg_daily.status_code == 200
            assert r_leg_daily.json()["daily"]["parts"][0]["part_id"] == "part1_core"
            assert r_leg_daily.json()["daily"]["parts"][1]["part_id"] == "part4_connections"

            r_leg_enq = client.post(
                "/api/curator/enqueue",
                json={"date": legacy_date, "part_id": "part1_core"},
            )
            assert r_leg_enq.status_code == 200
            assert r_leg_enq.json()["instant_ready"] is True

            r_leg_fb = client.post(
                "/api/curator/feedback",
                json={
                    "date": legacy_date,
                    "part_id": "part1_core",
                    "rating": 4,
                    "reasons": ["実務に効く"],
                    "memo": "旧3パート互換OK",
                },
            )
            assert r_leg_fb.status_code == 200

            with patch.object(
                main,
                "_post_to_matrix_note",
                return_value={"note": {"id": "note-compat-1"}},
            ):
                r_mx_new = client.post(
                    "/api/curator/send-to-matrix-note",
                    json={"date": test_date, "part_id": "part1_core_1"},
                )
                assert r_mx_new.status_code == 200 and r_mx_new.json()["note_id"] == "note-compat-1"

                r_mx_leg = client.post(
                    "/api/curator/send-to-matrix-note",
                    json={"date": legacy_date, "part_id": "part1_core"},
                )
                assert r_mx_leg.status_code == 200 and r_mx_leg.json()["note_id"] == "note-compat-1"

            # Verify persisted in history.json
            hist = curator_engine.load_history()
            assert len(hist["feedback"]) == 2
            assert hist["feedback"][0]["rating_label"] == "非常に面白かった"
        finally:
            main.READOUT_USERNAME, main.READOUT_PASSWORD = orig_u, orig_p
            curator_engine.CURATOR_DIR = orig_c_dir
            curator_engine.CURATOR_AUDIO_DIR = orig_ca_dir
            curator_engine.HISTORY_FILE = orig_h_file
            curator_engine.OUTPUT_DIR = orig_out_dir
            queue_manager.QUEUE_FILE = orig_q_file
            queue_manager.OUTPUT_DIR = orig_q_out
            main.OUTPUT_DIR = orig_main_out
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    print("  PASS")


def test_append_set_manual_extra_run():
    print("[Test 9] Manual append_set (_set2/_set3), non-destructive preservation, dedup, API & cleanup...")
    tmp_dir = Path(tempfile.mkdtemp(prefix="readout_curator_set2_test_"))
    try:
        orig_c_dir = curator_engine.CURATOR_DIR
        orig_ca_dir = curator_engine.CURATOR_AUDIO_DIR
        orig_h_file = curator_engine.HISTORY_FILE
        orig_out_dir = curator_engine.OUTPUT_DIR
        orig_q_file = queue_manager.QUEUE_FILE
        orig_q_out = queue_manager.OUTPUT_DIR
        orig_main_out = main.OUTPUT_DIR
        orig_u, orig_p = main.READOUT_USERNAME, main.READOUT_PASSWORD

        curator_engine.CURATOR_DIR = tmp_dir / "curator"
        curator_engine.CURATOR_AUDIO_DIR = curator_engine.CURATOR_DIR / "audio"
        curator_engine.HISTORY_FILE = curator_engine.CURATOR_DIR / "history.json"
        curator_engine.OUTPUT_DIR = tmp_dir / "output"
        queue_manager.QUEUE_FILE = tmp_dir / "queue.json"
        queue_manager.OUTPUT_DIR = tmp_dir / "output"
        main.OUTPUT_DIR = tmp_dir / "output"
        main.READOUT_USERNAME, main.READOUT_PASSWORD = None, None
        curator_engine.ensure_dirs()

        try:
            day = "2026-11-28"
            # When no set exists yet, resolve_next_set_key(append_set=True) returns YYYY-MM-DD
            assert curator_engine.resolve_next_set_key(day, append_set=True) == day

            # Create existing Set 1 (daily_2026-11-28.json)
            set1_url = "https://set1.example.com/article-1"
            set1_doc = {
                "date": day,
                "generated_at": f"{day}T03:00:00+09:00",
                "shortfall_warning": None,
                "parts_total": 1,
                "parts_ready": 1,
                "parts": [
                    {
                        "part_id": "part1_core_1",
                        "part_type": "core",
                        "part_label": "Core #1: Core Deep Dive",
                        "title": "定期バッチSet1の元記事タイトル",
                        "why_selected": "Set1の推薦理由",
                        "source": {
                            "original_title": "Original Set One Pricing Strategy",
                            "source_name": "Knowledge at Wharton",
                            "url": set1_url,
                            "access_type": "free_full_text",
                        },
                        "scores": {k: 4.5 for k in curator_engine.SEVEN_AXIS_WEIGHTS},
                        "weighted_score": 4.5,
                        "estimated_minutes": 5,
                        "script_chars": 1500,
                        "script_text": "Set1の原稿。",
                        "audio_filename": f"{day}_part1_core_1.mp3",
                        "audio_status": "ready",
                        "audio_duration_sec": 300.0,
                        "tts_engine": "voicepeak",
                        "enqueued": False,
                        "queue_item_id": None,
                        "feedback": None,
                    }
                ],
            }
            set1_path = curator_engine.CURATOR_DIR / f"daily_{day}.json"
            set1_path.write_text(json.dumps(set1_doc, ensure_ascii=False, indent=2), encoding="utf-8")

            # Now resolve_next_set_key(append_set=True) MUST return YYYY-MM-DD_set2
            assert curator_engine.resolve_next_set_key(day, append_set=True) == f"{day}_set2"
            # While append_set=False keeps YYYY-MM-DD
            assert curator_engine.resolve_next_set_key(day, append_set=False) == day

            # Run append_set=True pipeline with mocked crawl/eval/script/tts
            captured_seen_urls = set()

            def fake_collect(seen_urls, seen_titles, core_pref, enable_grounding):
                captured_seen_urls.update(seen_urls)
                # Return Set1's URL (should be filtered out by select_slots safety net too) + 3 fresh candidates
                cands = [
                    {
                        "title": "Original Set One Pricing Strategy",
                        "url": set1_url,
                        "domain": "set1.example.com",
                        "source_name": "Knowledge at Wharton",
                        "access_type": "free_full_text",
                        "track_hint": "core",
                        "content": "Set 1 duplicate body " * 80,
                        "content_length": 1600,
                    },
                    {
                        "title": "Fresh Core Supply Chain Resilience Study",
                        "url": "https://fresh1.example.com/core",
                        "domain": "fresh1.example.com",
                        "source_name": "MIT SMR",
                        "access_type": "free_full_text",
                        "track_hint": "core",
                        "content": "Fresh core content " * 80,
                        "content_length": 1600,
                    },
                    {
                        "title": "Fresh Discovery Behavioral Nudge Experiment",
                        "url": "https://fresh2.example.com/disc",
                        "domain": "fresh2.example.com",
                        "source_name": "Behavioral Scientist",
                        "access_type": "free_full_text",
                        "track_hint": "discovery",
                        "content": "Fresh discovery content " * 80,
                        "content_length": 1600,
                    },
                    {
                        "title": "Fresh Wildcard Deep Sea Hydrothermal Ecology",
                        "url": "https://fresh3.example.com/wc",
                        "domain": "fresh3.example.com",
                        "source_name": "Works in Progress",
                        "access_type": "free_full_text",
                        "track_hint": "wildcard",
                        "content": "Fresh wildcard content " * 80,
                        "content_length": 1600,
                    },
                ]
                return {
                    "verified": cands,
                    "rejected": [],
                    "new_sources_discovered": [],
                    "stats": {"raw_collected": 4, "verified_count": 4, "rejected_count": 0},
                }

            def fake_eval(cands, track, pref=""):
                out = []
                for c in cands:
                    item = dict(c)
                    item["eval_track"] = track
                    item["scores"] = {k: 4.4 for k in curator_engine.SEVEN_AXIS_WEIGHTS}
                    item["weighted_score"] = 4.4
                    item["interest_fit"] = 4.5 if track != "wildcard" else 0.0
                    item["novelty"] = 4.5
                    item["eval_reason"] = "テスト評価"
                    out.append(item)
                return out

            def fake_script(part_type, cand):
                return {
                    "title_ja": f"日本語: {cand['title']}",
                    "why_selected": "追加セットの良記事",
                    "script_text": f"テスト原稿: {cand['title']}",
                    "estimated_minutes": 5,
                }

            async def fake_tts(text, out_mp3, voice=None, engine=None):
                Path(out_mp3).write_bytes(b"ID3" + b"\x00" * 1024)
                return engine or "aivisspeech"

            with (
                patch.object(curator_sources, "collect_and_verify_candidates", side_effect=fake_collect),
                patch.object(curator_engine, "_evaluate_track", side_effect=fake_eval),
                patch.object(curator_engine, "_generate_part_script", side_effect=fake_script),
                patch.object(poc_pipeline, "generate_speech_async", side_effect=fake_tts),
            ):
                set2_doc = asyncio.run(
                    curator_engine.run_daily_curation(
                        date_str=day,
                        synthesize_audio=True,
                        enable_grounding=False,
                        append_set=True,
                    )
                )

            set2_key = f"{day}_set2"
            assert set2_doc["date"] == set2_key, f"Expected {set2_key}, got {set2_doc['date']}"
            # Set 1 URL was passed in seen_urls AND excluded from Set 2 parts
            assert curator_sources.normalize_url(set1_url) in captured_seen_urls
            set2_urls = [p["source"]["url"] for p in set2_doc["parts"]]
            assert set1_url not in set2_urls, "Set 1 URL leaked into Set 2!"
            assert len(set2_doc["parts"]) == 3

            # Set 1 file must remain completely untouched
            reloaded_set1 = json.loads(set1_path.read_text(encoding="utf-8"))
            assert reloaded_set1["parts"][0]["title"] == "定期バッチSet1の元記事タイトル"

            # Set 2 files must all exist
            assert (curator_engine.CURATOR_DIR / f"daily_{set2_key}.json").exists()
            assert (curator_engine.CURATOR_DIR / f"scripts_{set2_key}.txt").exists()
            assert (curator_engine.CURATOR_DIR / f"research_log_{set2_key}.json").exists()
            assert (curator_engine.CURATOR_AUDIO_DIR / f"{set2_key}_part1_core_1.mp3").exists()

            # Next append_set resolves to _set3
            assert curator_engine.resolve_next_set_key(day, append_set=True) == f"{day}_set3"

            # list_available_dates / list_curated_dates ordering: _set2 before YYYY-MM-DD
            dates = curator_engine.list_available_dates()
            assert dates == [set2_key, day], f"Unexpected date ordering: {dates}"

            # load_daily & load_research_log work with _set2
            ld_key, ld_doc, ld_rlog = curator_engine.load_daily(set2_key)
            assert ld_key == set2_key and ld_doc is not None and ld_rlog is not None
            assert curator_engine.load_research_log(set2_key) is not None

            # Enqueue, feedback, Matrix Note on _set2 via FastAPI
            client = TestClient(main.app)
            r_enq = client.post(
                "/api/curator/enqueue",
                json={"date": set2_key, "part_id": "part1_core_1"},
            )
            assert r_enq.status_code == 200 and r_enq.json()["instant_ready"] is True

            r_fb = client.post(
                "/api/curator/feedback",
                json={
                    "date": set2_key,
                    "part_id": "part1_core_1",
                    "rating": 5,
                    "reasons": ["視点が新鮮"],
                    "memo": "追加セット2が良かった",
                },
            )
            assert r_fb.status_code == 200 and r_fb.json()["feedback"]["date"] == set2_key

            with patch.object(main, "_post_to_matrix_note", return_value={"note": {"id": "note-set2"}}):
                r_mx = client.post(
                    "/api/curator/send-to-matrix-note",
                    json={"date": set2_key, "part_id": "part1_core_1"},
                )
                assert r_mx.status_code == 200 and r_mx.json()["date"] == set2_key

            # POST /api/curator/run defaults to append_set=True and returns _set3
            with patch.object(main, "_run_curator_bg", return_value=None):
                r_run = client.post("/api/curator/run", json={"date": day, "synthesize_audio": True})
                assert r_run.status_code == 200
                run_json = r_run.json()
                assert run_json["started"] is True
                assert run_json["date"] == f"{day}_set3"

            # cleanup_old_unadopted_audio must clean up old _set2 unadopted MP3s too
            old_set2 = "2020-01-01_set2"
            old_mp3 = f"{old_set2}_part1_core_1.mp3"
            (curator_engine.CURATOR_AUDIO_DIR / old_mp3).write_bytes(b"ID3" + b"\x00" * 256)
            (curator_engine.CURATOR_DIR / f"daily_{old_set2}.json").write_text(
                json.dumps(
                    {
                        "date": old_set2,
                        "parts": [
                            {
                                "part_id": "part1_core_1",
                                "audio_filename": old_mp3,
                                "audio_status": "ready",
                                "enqueued": False,
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            deleted = curator_engine.cleanup_old_unadopted_audio(days=14)
            assert old_mp3 in deleted, f"Expected {old_mp3} to be cleaned up, got {deleted}"
            assert not (curator_engine.CURATOR_AUDIO_DIR / old_mp3).exists()
        finally:
            main.READOUT_USERNAME, main.READOUT_PASSWORD = orig_u, orig_p
            curator_engine.CURATOR_DIR = orig_c_dir
            curator_engine.CURATOR_AUDIO_DIR = orig_ca_dir
            curator_engine.HISTORY_FILE = orig_h_file
            curator_engine.OUTPUT_DIR = orig_out_dir
            queue_manager.QUEUE_FILE = orig_q_file
            queue_manager.OUTPUT_DIR = orig_q_out
            main.OUTPUT_DIR = orig_main_out
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    print("  PASS")


def test_gpt6_luna_and_usage_tracker_and_grounding_off():
    print("[Test 10] gpt-6-luna payload rules, Gemini fallback, Search Grounding default OFF, and SQLite usage_tracker...")
    import sqlite3

    # 1. Search Grounding MUST be disabled by default unless READOUT_ENABLE_SEARCH_GROUNDING=1
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("READOUT_ENABLE_SEARCH_GROUNDING", None)
        assert curator_sources.is_search_grounding_enabled() is False
        with (
            patch.object(curator_sources, "fetch_priority_rss_candidates", return_value=[]),
            patch.object(curator_sources, "fetch_openalex_candidates", return_value=[]),
            patch.object(curator_sources, "fetch_jstage_candidates", return_value=[]),
            patch.object(curator_sources, "fetch_gemini_grounding_candidates") as mock_grounding,
        ):
            curator_sources.collect_and_verify_candidates(set(), set(), "pref")
            assert mock_grounding.call_count == 0, "fetch_gemini_grounding_candidates must NOT run by default!"

    with patch.dict(os.environ, {"READOUT_ENABLE_SEARCH_GROUNDING": "1"}):
        assert curator_sources.is_search_grounding_enabled() is True

    # 2. Verify usage_tracker SQLite WAL logging and exact pricing math
    tmp_dir = Path(tempfile.mkdtemp(prefix="readout_usage_test_"))
    try:
        tmp_db = tmp_dir / "api_usage.db"
        row_oa = usage_tracker.log_openai_response(
            {
                "model": "gpt-6-luna",
                "usage": {
                    "prompt_tokens": 2000,
                    "prompt_tokens_details": {"cached_tokens": 500},
                    "completion_tokens": 1000,
                    "completion_tokens_details": {"reasoning_tokens": 200},
                },
            },
            model="gpt-6-luna",
            app="Readout",
            feature="curator_eval",
            db_path=tmp_db,
        )
        assert row_oa is not None
        # uncached=1500 * 0.10/1M = 0.00015; cached=500 * 0.01/1M = 0.000005; out=1000 * 0.50/1M = 0.0005 => 0.000655 USD
        assert abs(row_oa["cost_usd"] - 0.000655) < 1e-9, f"Unexpected OpenAI cost_usd: {row_oa['cost_usd']}"
        assert row_oa["cached_input_tokens"] == 500
        assert row_oa["thinking_tokens"] == 200

        fake_um = MagicMock(
            prompt_token_count=1000,
            tool_use_prompt_token_count=0,
            cached_content_token_count=0,
            candidates_token_count=400,
            thoughts_token_count=100,
        )
        fake_gem_resp = MagicMock(usage_metadata=fake_um)
        row_gm = usage_tracker.log_gemini_response(
            fake_gem_resp,
            model="gemini-3.8-flash",
            app="Readout",
            feature="pdf_rewrite",
            db_path=tmp_db,
        )
        assert row_gm is not None
        # in=1000 * 0.75/1M = 0.00075; (400+100)=500 * 3.75/1M = 0.001875 => 0.002625 USD
        assert abs(row_gm["cost_usd"] - 0.002625) < 1e-9, f"Unexpected Gemini cost_usd: {row_gm['cost_usd']}"

        conn = sqlite3.connect(str(tmp_db))
        try:
            mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            assert mode.lower() == "wal", f"Expected WAL mode, got {mode}"
            count = conn.execute("SELECT COUNT(*) FROM api_usage_logs").fetchone()[0]
            assert count == 2
        finally:
            conn.close()

        # 3. Verify call_openai_chat sends NO temperature, max_completion_tokens, reasoning_effort="low"
        captured_req = {}

        def fake_post(url, headers=None, json=None, timeout=None):
            captured_req["url"] = url
            captured_req["json"] = json
            mock_r = MagicMock(status_code=200)
            mock_r.json.return_value = {
                "model": "gpt-6-luna",
                "choices": [{"message": {"content": '{"title_ja":"テスト","why_selected":"理由","script_text":"原稿。"}'}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            }
            return mock_r

        with (
            patch("poc_pipeline.requests.post", side_effect=fake_post),
            patch.object(poc_pipeline, "OPENAI_API_KEY", "test-key"),
            patch.object(usage_tracker, "DB_PATH", tmp_db),
        ):
            out = curator_engine._call_llm_text(
                "テストプロンプト",
                max_completion_tokens=4096,
                feature="curator_eval",
                response_format={"type": "json_object"},
            )
            assert "テスト" in out
            sent_payload = captured_req["json"]
            assert sent_payload["model"] == "gpt-6-luna"
            assert sent_payload["max_completion_tokens"] == 4096
            assert sent_payload["reasoning_effort"] == "low"
            assert "temperature" not in sent_payload, "temperature MUST NOT be passed to gpt-6-luna!"
            assert "max_tokens" not in sent_payload, "max_tokens MUST NOT be used!"

        # 4. Verify fallback to Gemini when OpenAI fails
        with (
            patch.object(poc_pipeline, "call_openai_chat", side_effect=RuntimeError("simulated OpenAI outage")),
            patch.object(poc_pipeline, "call_gemini_text_fallback", return_value=("フォールバック成功原稿。", "gemini-3.5-flash-lite")) as mock_fb,
        ):
            fb_out = curator_engine._call_llm_text("テスト", max_completion_tokens=4096, feature="curator_eval")
            assert fb_out == "フォールバック成功原稿。"
            assert mock_fb.call_count == 1
            assert mock_fb.call_args.kwargs["thinking_budget"] == 0
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    print("  PASS")


def test_rss_scan_25_and_non_article_filter():
    print("[Test 11] RSS 25-entry scan, seen/skipped bypass, and non-article filtering...")
    assert len(curator_sources.PRIORITY_FEEDS) == 34, (
        f"Expected 34 priority feeds, got {len(curator_sources.PRIORITY_FEEDS)}"
    )
    assert curator_sources.RSS_SCAN_LIMIT == 25

    # Non-article filter checks
    assert curator_sources.is_non_article_rss_item("We're hiring a Senior Research Analyst", "https://example.com/post")
    assert curator_sources.is_non_article_rss_item("Upcoming Webinar: AI in 2027", "https://example.com/post")
    assert curator_sources.is_non_article_rss_item("シンポジウム開催のご案内", "https://example.com/post")
    assert curator_sources.is_non_article_rss_item("採用情報・スタッフ募集", "https://example.com/post")
    assert curator_sources.is_non_article_rss_item("Normal Title", "https://www.rieti.go.jp/jp/events/26121002/info.html")
    assert not curator_sources.is_non_article_rss_item(
        "Why Organizational Incentives Fail in Field Experiments",
        "https://sloanreview.mit.edu/article/incentives-field-experiments/",
    )

    # Build a synthetic 25-entry RSS feed:
    # - entries 0..9: already seen
    # - entries 10..14: non-articles (jobs/events)
    # - entries 15..20: fresh valid articles (should pick top 4: 15, 16, 17, 18)
    fake_entries = []
    seen_urls = set()
    for i in range(10):
        u = f"https://mockfeed.example.com/seen-{i}"
        seen_urls.add(u)
        fake_entries.append({"title": f"Seen Article {i}", "link": u, "summary": "old"})
    for i in range(5):
        fake_entries.append({
            "title": f"Upcoming Webinar #{i} - Register Now",
            "link": f"https://mockfeed.example.com/events/webinar-{i}",
            "summary": "event",
        })
    for i in range(6):
        fake_entries.append({
            "title": f"Fresh Deep Essay {i}",
            "link": f"https://mockfeed.example.com/fresh-{i}",
            "summary": "fresh body",
        })

    fake_feed = [
        {
            "name": "Mock Feed",
            "url": "https://mockfeed.example.com/rss.xml",
            "category": "management",
            "track_hint": "core",
            "lang": "en",
            "domain": "mockfeed.example.com",
        }
    ]
    mock_resp = MagicMock(status_code=200, content=b"<rss/>")
    mock_parsed = MagicMock(entries=fake_entries)
    with (
        patch.object(curator_sources, "PRIORITY_FEEDS", fake_feed),
        patch("curator_sources.requests.get", return_value=mock_resp),
        patch("curator_sources.feedparser.parse", return_value=mock_parsed),
    ):
        res = curator_sources.fetch_priority_rss_candidates(
            max_per_feed=4,
            scan_limit=25,
            excluded_urls=seen_urls,
        )
    assert len(res) == 4, f"Expected 4 fresh items from deep scan, got {len(res)}"
    assert [r["title"] for r in res] == [
        "Fresh Deep Essay 0",
        "Fresh Deep Essay 1",
        "Fresh Deep Essay 2",
        "Fresh Deep Essay 3",
    ]
    print("  PASS")


def test_openalex_jstage_rotation_and_filters():
    print("[Test 12] OpenAlex/J-STAGE daily rotation, pubyearfrom=2020, and J-STAGE non-paper filter...")
    assert 16 <= len(curator_sources.OPENALEX_QUERY_POOL) <= 20
    assert 12 <= len(curator_sources.JSTAGE_QUERY_POOL) <= 16

    # Daily rotation produces different queries on consecutive days
    oa_day1 = curator_sources.select_daily_queries(curator_sources.OPENALEX_QUERY_POOL, per_track=2, target_date="2026-12-01")
    oa_day2 = curator_sources.select_daily_queries(curator_sources.OPENALEX_QUERY_POOL, per_track=2, target_date="2026-12-02")
    assert len(oa_day1) == 6 and len(oa_day2) == 6
    assert set(oa_day1) != set(oa_day2), "OpenAlex queries did not rotate across days"

    js_day1 = curator_sources.select_daily_queries(curator_sources.JSTAGE_QUERY_POOL, per_track=2, target_date="2026-12-01")
    js_day2 = curator_sources.select_daily_queries(curator_sources.JSTAGE_QUERY_POOL, per_track=2, target_date="2026-12-02")
    assert len(js_day1) == 6 and len(js_day2) == 6
    assert set(js_day1) != set(js_day2), "J-STAGE queries did not rotate across days"

    # J-STAGE non-paper filter checks
    for bad in ("書評：新しい組織論", "第52回学会報告", "巻頭言：特集にあたって", "編集後記", "Book Review: Strategy", "追悼 〇〇先生"):
        assert curator_sources.is_non_paper_jstage_title(bad), f"Should reject non-paper title: {bad}"
    for good in ("日本企業における動的ケイパビリティの実証分析", "消費者行動と価格弾力性のフィールド実験"):
        assert not curator_sources.is_non_paper_jstage_title(good), f"Should accept paper title: {good}"

    # Verify fetch_jstage_candidates passes pubyearfrom=2020 and skips non-papers
    xml_body = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom" xmlns:prism="http://prismstandard.org/namespaces/basic/2.0/">
      <entry>
        <title>書評：経営戦略の新潮流</title>
        <link href="https://www.jstage.jst.go.jp/article/bad/1"/>
        <prism:publicationName>テスト学会誌</prism:publicationName>
        <prism:publicationDate>2025</prism:publicationDate>
      </entry>
      <entry>
        <title>巻頭言</title>
        <link href="https://www.jstage.jst.go.jp/article/bad/2"/>
        <prism:publicationName>テスト学会誌</prism:publicationName>
        <prism:publicationDate>2025</prism:publicationDate>
      </entry>
      <entry>
        <title>組織学習と意思決定メカニズムの計量分析</title>
        <link href="https://www.jstage.jst.go.jp/article/good/1"/>
        <prism:publicationName>組織科学</prism:publicationName>
        <prism:publicationDate>2025</prism:publicationDate>
      </entry>
    </feed>""".encode("utf-8")

    captured_params = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        captured_params.update(params or {})
        return MagicMock(status_code=200, content=xml_body)

    with patch("curator_sources.requests.get", side_effect=fake_get):
        js_items = curator_sources.fetch_jstage_candidates([("組織 意思決定", "core")], per_query=2, pubyearfrom=2020)

    assert captured_params.get("pubyearfrom") == "2020", f"Missing pubyearfrom=2020: {captured_params}"
    assert len(js_items) == 1
    assert js_items[0]["title"] == "組織学習と意思決定メカニズムの計量分析"
    print("  PASS")


def test_30_day_skip_list():
    print("[Test 13] 30-day skip list (rejected & score < 2.2 recorded, >= 2.2 kept eligible, >30d auto-pruned)...")
    history = {
        "seen_urls": [],
        "seen_titles": [],
        "skipped_urls": {
            "https://old.example.com/expired": {"skipped_at": "2026-10-01", "reason": "low_score:1.50"},
            "https://recent.example.com/still-skipped": {"skipped_at": "2026-11-20", "reason": "rejected:http_404"},
        },
        "feedback": [],
    }
    rejected = [
        {"url": "https://bad.example.com/paywall", "rejection_reason": "paywall_text_detected"},
        {"url": "https://seen.example.com/old", "rejection_reason": "already_seen"},
    ]
    evaluated_by_url = {
        "https://low.example.com/weak": {"url": "https://low.example.com/weak", "weighted_score": 2.15},
        "https://good.example.com/borderline": {"url": "https://good.example.com/borderline", "weighted_score": 2.20},
        "https://good.example.com/strong": {"url": "https://good.example.com/strong", "weighted_score": 3.85},
    }

    curator_engine.record_skipped_urls(history, rejected, evaluated_by_url, today_str="2026-12-02")
    sk = history["skipped_urls"]

    # Expired (>30 days) auto-pruned
    assert "https://old.example.com/expired" not in sk, "Expired >30d entry should be pruned"
    # Active (<30 days) preserved
    assert "https://recent.example.com/still-skipped" in sk
    # Verification-rejected recorded, already_seen NOT recorded
    assert "https://bad.example.com/paywall" in sk
    assert "https://seen.example.com/old" not in sk
    # Low score (< 2.2) recorded; >= 2.2 NOT recorded
    assert "https://low.example.com/weak" in sk
    assert "https://good.example.com/borderline" not in sk, "weighted_score == 2.2 must NOT be skipped"
    assert "https://good.example.com/strong" not in sk, "Good article (>= 2.2) must NOT be skipped"

    # After 30 days (2027-01-01), entries from 2026-12-02 expire
    active_later = curator_engine.get_active_skipped_urls(history, today="2027-01-01")
    assert "https://low.example.com/weak" not in active_later
    assert "https://bad.example.com/paywall" not in active_later
    print("  PASS")


def test_eval_excerpt_2200_and_verify_cap_60():
    print("[Test 14] 2,200-char eval excerpt (1300 head + 900 tail, no overlap) & verify cap 60...")
    # Short text (<= 2200) -> full text without duplication
    short_text = "A" * 1800
    ex_short = curator_engine.build_eval_excerpt(short_text)
    assert ex_short == short_text and "[中略]" not in ex_short

    exact_text = "B" * 2200
    ex_exact = curator_engine.build_eval_excerpt(exact_text)
    assert ex_exact == exact_text and "[中略]" not in ex_exact

    # Long text (> 2200) -> head 1300 + tail 900
    long_text = ("H" * 1300) + ("M" * 2000) + ("T" * 900)
    ex_long = curator_engine.build_eval_excerpt(long_text)
    assert "[中略]" in ex_long
    assert ex_long.startswith("H" * 1300)
    assert ex_long.endswith("T" * 900)
    assert "M" not in ex_long

    # Verify cap == 60
    assert curator_sources.MAX_VERIFY_CANDIDATES == 60
    many_rss = [
        {
            "title": f"Article {i}",
            "url": f"https://cap.example.com/{i}",
            "track_hint": ("core", "discovery", "wildcard")[i % 3],
            "source_name": "CapTest",
        }
        for i in range(90)
    ]

    def fake_verify(cand):
        c = dict(cand)
        c["verified"] = True
        c["status"] = "verified"
        c["content"] = "Valid body " * 100
        c["content_length"] = 1100
        c["access_type"] = "free_full_text"
        return c

    with (
        patch.object(curator_sources, "fetch_priority_rss_candidates", return_value=many_rss),
        patch.object(curator_sources, "fetch_openalex_candidates", return_value=[]),
        patch.object(curator_sources, "fetch_jstage_candidates", return_value=[]),
        patch.object(curator_sources, "verify_and_extract_candidate", side_effect=fake_verify),
    ):
        res = curator_sources.collect_and_verify_candidates(set(), set(), enable_grounding=False)
    assert res["stats"]["deduped_checked"] == 60, f"Expected cap 60, got {res['stats']['deduped_checked']}"
    assert res["stats"]["verified_count"] == 60
    print("  PASS")


def test_round_robin_source_interleaving():
    print("[Test 15] Source-level round-robin interleaving with date-based rotation...")
    # 1. Direct helper test: 15 sources x 4 items each -> top 16 must cover all 15 unique sources
    mock_15x4 = []
    for s_idx in range(15):
        for item_idx in range(4):
            mock_15x4.append(
                {
                    "title": f"Source{s_idx:02d} Item {item_idx}",
                    "url": f"https://src{s_idx:02d}.example.com/item-{item_idx}",
                    "source_name": f"Source {s_idx:02d}",
                    "track_hint": "core",
                    "discovery_channel": "priority_rss",
                }
            )

    day1 = curator_sources.interleave_candidates_round_robin(mock_15x4, target_date="2026-12-02")
    day2 = curator_sources.interleave_candidates_round_robin(mock_15x4, target_date="2026-12-03")

    assert len(day1) == 60 and len(day2) == 60
    top16_day1 = day1[:16]
    unique_sources_day1 = {c["source_name"] for c in top16_day1}
    assert len(unique_sources_day1) == 15, (
        f"Expected all 15 sources in top 16, got {len(unique_sources_day1)}: {unique_sources_day1}"
    )
    # First 15 items are depth-0 from each source; 16th item is depth-1 from the rotated starting source
    assert all(c["title"].endswith("Item 0") for c in day1[:15])
    assert day1[15]["title"].endswith("Item 1")
    assert day1[15]["source_name"] == day1[0]["source_name"]

    # Different dates must rotate starting source order
    assert day1[0]["source_name"] != day2[0]["source_name"], (
        f"Expected rotation across dates, both started with {day1[0]['source_name']}"
    )
    assert len({c["source_name"] for c in day2[:16]}) == 15

    # 2. End-to-end collect_and_verify_candidates test with 25 Core + 6 Discovery + 3 Wild Card + OpenAlex + J-STAGE
    rss_cands = []
    for feed in curator_sources.PRIORITY_FEEDS:
        for i in range(4):
            rss_cands.append(
                {
                    "title": f"{feed['name']} Article {i}",
                    "url": f"https://{feed['domain']}/rr-test-{i}",
                    "source_name": feed["name"],
                    "track_hint": feed["track_hint"],
                    "discovery_channel": "priority_rss",
                }
            )
    oa_cands = [
        {
            "title": f"OA {t} {i}",
            "url": f"https://openalex.org/{t}-{i}",
            "source_name": "Journal (OpenAlex)",
            "track_hint": t,
            "discovery_channel": "openalex_api",
        }
        for t in ("core", "discovery", "wildcard")
        for i in range(2)
    ]
    js_cands = [
        {
            "title": f"JS {t} {i}",
            "url": f"https://www.jstage.jst.go.jp/{t}-{i}",
            "source_name": "学会誌 (J-STAGE)",
            "track_hint": t,
            "discovery_channel": "jstage_api",
        }
        for t in ("core", "discovery", "wildcard")
        for i in range(2)
    ]

    def fake_verify(cand):
        c = dict(cand)
        c["verified"] = True
        c["status"] = "verified"
        c["content"] = "Valid round-robin body " * 80
        c["content_length"] = 1840
        c["access_type"] = "free_full_text"
        return c

    with (
        patch.object(curator_sources, "fetch_priority_rss_candidates", return_value=rss_cands),
        patch.object(curator_sources, "fetch_openalex_candidates", return_value=oa_cands),
        patch.object(curator_sources, "fetch_jstage_candidates", return_value=js_cands),
        patch.object(curator_sources, "verify_and_extract_candidate", side_effect=fake_verify),
    ):
        res = curator_sources.collect_and_verify_candidates(
            set(), set(), enable_grounding=False, rotation_date="2026-12-03"
        )

    assert res["stats"]["deduped_checked"] == 60
    assert res["stats"]["verified_count"] == 60
    core_rss_sources = {
        c["source_name"]
        for c in res["verified"]
        if c["track_hint"] == "core" and c["discovery_channel"] == "priority_rss"
    }
    disc_rss_sources = {
        c["source_name"]
        for c in res["verified"]
        if c["track_hint"] == "discovery" and c["discovery_channel"] == "priority_rss"
    }
    wc_rss_sources = {
        c["source_name"]
        for c in res["verified"]
        if c["track_hint"] == "wildcard" and c["discovery_channel"] == "priority_rss"
    }
    assert len(core_rss_sources) == 20, f"Expected 20 distinct Core RSS sources (16 quota + 4 overflow), got {len(core_rss_sources)}"
    assert len(disc_rss_sources) == 6, f"Expected all 6 Discovery RSS sources, got {len(disc_rss_sources)}"
    assert len(wc_rss_sources) == 3, f"Expected all 3 Wild Card RSS sources, got {len(wc_rss_sources)}"
    print("  PASS")


def test_script_body_max_chars_80000():
    print("[Test 16] Curator script body limit raised to 80,000 chars (SCRIPT_BODY_MAX_CHARS)...")
    assert curator_engine.SCRIPT_BODY_MAX_CHARS == 80000

    # 1. Long-form essay (50,000 chars) must be preserved completely without truncation
    mid_marker = "[[MID_50K_MARKER]]"
    end_marker = "[[END_50K_MARKER]]"
    body_50k = ("X" * 25000) + mid_marker + ("Y" * (25000 - len(mid_marker) - len(end_marker))) + end_marker
    assert len(body_50k) == 50000
    cand_50k = {
        "title": "Long-form Essay 50k",
        "source_name": "Works in Progress",
        "author": "Test Author",
        "published_at": "2026-12-03",
        "access_type": "free_full_text",
        "content": body_50k,
    }
    prompt_50k = curator_engine.build_part_script_prompt("wildcard", cand_50k)
    assert mid_marker in prompt_50k, "Mid marker was unexpectedly truncated at 50k chars"
    assert end_marker in prompt_50k, "End marker was unexpectedly truncated at 50k chars"

    # 2. Exact boundary (80,000 chars) must be preserved completely
    exact_marker = "[[EXACT_80K_END]]"
    body_80k = ("Z" * (80000 - len(exact_marker))) + exact_marker
    assert len(body_80k) == 80000
    prompt_80k = curator_engine.build_part_script_prompt(
        "core", {**cand_50k, "content": body_80k}
    )
    assert exact_marker in prompt_80k, "Exact 80,000-char boundary was truncated"

    # 3. Over-limit content (95,000 chars) must be clipped cleanly at 80,000 chars
    keep_marker = "[[KEEP_BEFORE_80K]]"
    drop_marker = "[[DROP_AFTER_80K]]"
    body_95k = (
        ("A" * (80000 - len(keep_marker)))
        + keep_marker
        + ("B" * (15000 - len(drop_marker)))
        + drop_marker
    )
    assert len(body_95k) == 95000
    prompt_95k = curator_engine.build_part_script_prompt(
        "discovery", {**cand_50k, "content": body_95k}
    )
    assert keep_marker in prompt_95k, "Content within 80,000 chars should be kept"
    assert drop_marker not in prompt_95k, "Content beyond 80,000 chars should be clipped"
    print("  PASS")


def test_priority_feeds_composition_and_relative_urljoin():
    print("[Test 17] Priority RSS 34-feed composition (5 removed, 10 added) & relative URL urljoin normalization...")
    feeds_by_name = {f["name"]: f for f in curator_sources.PRIORITY_FEEDS}
    assert len(curator_sources.PRIORITY_FEEDS) == 34
    assert len(feeds_by_name) == 34, "Duplicate feed names in PRIORITY_FEEDS"

    # Track distribution: 25 Core / 6 Discovery / 3 Wild Card
    track_counts = {"core": 0, "discovery": 0, "wildcard": 0}
    for f in curator_sources.PRIORITY_FEEDS:
        track_counts[f["track_hint"]] += 1
    assert track_counts == {"core": 25, "discovery": 6, "wildcard": 3}, f"Unexpected track counts: {track_counts}"

    # 5 removed feeds must be absent
    removed_names = {
        "Quanta Magazine",
        "Asimov Press",
        "Construction Physics",
        "Public Domain Review",
        "Works in Progress",
    }
    for name in removed_names:
        assert name not in feeds_by_name, f"Removed feed still present: {name}"

    # 3 kept Wild Card feeds must remain
    for kept_wc in ("Our World in Data", "Asterisk Magazine", "Pudding.cool"):
        assert kept_wc in feeds_by_name, f"Kept Wild Card feed missing: {kept_wc}"
        assert feeds_by_name[kept_wc]["track_hint"] == "wildcard"

    # 10 added feeds must exist with exact metadata
    expected_added = {
        "Kellogg Insight": ("https://insight.kellogg.northwestern.edu/feed/rss", "management", "core", "en", "insight.kellogg.northwestern.edu"),
        "First Round Review": ("https://review.firstround.com/articles/rss/", "management", "core", "en", "review.firstround.com"),
        "California Management Review (CMR Insights)": ("https://cmr.berkeley.edu/feed.xml", "management", "core", "en", "cmr.berkeley.edu"),
        "Commoncog": ("https://commoncog.com/rss/", "management", "core", "en", "commoncog.com"),
        "Charter (Charter Works)": ("https://www.charterworks.com/rss/", "organization_hr", "core", "en", "www.charterworks.com"),
        "Gallup Workplace": ("https://news.gallup.com/topic/workplace.rss", "marketing_research", "core", "en", "news.gallup.com"),
        "Gallup Business": ("https://news.gallup.com/topic/business.rss", "marketing_research", "core", "en", "news.gallup.com"),
        "Think with Google": ("https://www.thinkwithgoogle.com/rss.xml", "marketing_research", "core", "en", "www.thinkwithgoogle.com"),
        "Forrester Blogs": ("https://www.forrester.com/blogs/feed/", "marketing_research", "core", "en", "www.forrester.com"),
        "Nielsen Norman Group": ("https://www.nngroup.com/feed/rss/", "marketing_research", "core", "en", "www.nngroup.com"),
    }
    for name, (url, cat, track, lang, dom) in expected_added.items():
        assert name in feeds_by_name, f"Added feed missing: {name}"
        f = feeds_by_name[name]
        assert f["url"] == url, f"{name} url mismatch: {f['url']}"
        assert f["category"] == cat, f"{name} category mismatch: {f['category']}"
        assert f["track_hint"] == track, f"{name} track_hint mismatch: {f['track_hint']}"
        assert f["lang"] == lang, f"{name} lang mismatch: {f['lang']}"
        assert f["domain"] == dom, f"{name} domain mismatch: {f['domain']}"

    # Relative RSS link normalization via urllib.parse.urljoin (CMR Insights case)
    cmr_feed = [feeds_by_name["California Management Review (CMR Insights)"]]
    fake_cmr_entries = [
        {"title": "Relative Root Article", "link": "/2026/12/strategy-insights/", "summary": "body1"},
        {"title": "Relative Path Article", "link": "2026/12/org-design/", "summary": "body2"},
        {"title": "Relative Event Notice", "link": "/events/webinar-2026/", "summary": "event"},
        {"title": "Relative Seen Article", "link": "/2026/12/already-seen/", "summary": "seen"},
        {"title": "Absolute Article", "link": "https://cmr.berkeley.edu/2026/12/absolute-link/", "summary": "body3"},
    ]
    mock_resp = MagicMock(status_code=200, content=b"<rss/>")
    mock_parsed = MagicMock(entries=fake_cmr_entries)
    with (
        patch.object(curator_sources, "PRIORITY_FEEDS", cmr_feed),
        patch("curator_sources.requests.get", return_value=mock_resp),
        patch("curator_sources.feedparser.parse", return_value=mock_parsed),
    ):
        res = curator_sources.fetch_priority_rss_candidates(
            max_per_feed=4,
            scan_limit=25,
            excluded_urls={"https://cmr.berkeley.edu/2026/12/already-seen/"},
        )

    assert [r["url"] for r in res] == [
        "https://cmr.berkeley.edu/2026/12/strategy-insights/",
        "https://cmr.berkeley.edu/2026/12/org-design/",
        "https://cmr.berkeley.edu/2026/12/absolute-link/",
    ], f"Unexpected resolved RSS URLs: {[r['url'] for r in res]}"
    print("  PASS")


def test_scifi_backlog_and_wildcard3_slot():
    print("[Test] Sci-Fi Interfaces backlog priority, skip rules, wildcard_3 slot replacement, append_set non-consumption...")
    import asyncio
    import tempfile
    import scifi_backlog

    # Must NOT be in PRIORITY_FEEDS
    assert all("scifiinterfaces.com" not in (f.get("domain") or "") for f in curator_sources.PRIORITY_FEEDS), (
        "scifiinterfaces.com must NOT be added to PRIORITY_FEEDS"
    )

    long_html = "<p>" + ("This sci-fi interface uses volumetric projection and diegetic feedback. " * 25) + "</p>"
    short_html = "<p>Maintenance tweaking complete. Back soon.</p>"

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        state_path = tmp / "scifi_state.json"

        # Seed index: 2012 (short), 2013 (protected), 2014 (valid oldest), 2020 (seen), 2026-11 (latest at sync)
        initial_state = {
            "source": "scifiinterfaces.com",
            "archive_order": "oldest",
            "initial_sync_at": "2026-12-29T00:00:00+09:00",
            "initial_max_date_gmt": "2026-11-03T13:24:38",
            "last_checked_at": "2026-12-29T00:00:00+09:00",
            "posts_index": [
                {"id": 101, "date": "2012-07-18", "date_gmt": "2012-07-18T21:00:00", "url": "https://scifiinterfaces.com/2012/short/", "title": "Short Notice", "author": "Christopher Noessel"},
                {"id": 102, "date": "2013-01-10", "date_gmt": "2013-01-10T10:00:00", "url": "https://scifiinterfaces.com/2013/protected/", "title": "Protected Post", "author": "Christopher Noessel"},
                {"id": 103, "date": "2014-03-05", "date_gmt": "2014-03-05T10:00:00", "url": "https://scifiinterfaces.com/2014/valid-1/", "title": "Metropolis UI", "author": "Christopher Noessel"},
                {"id": 104, "date": "2020-05-01", "date_gmt": "2020-05-01T10:00:00", "url": "https://scifiinterfaces.com/2020/seen/", "title": "Already Seen", "author": "Christopher Noessel"},
                {"id": 105, "date": "2026-11-03", "date_gmt": "2026-11-03T13:24:38", "url": "https://scifiinterfaces.com/2026/latest/", "title": "Baseline Latest", "author": "Christopher Noessel"},
            ],
            "new_post_ids": [],
            "delivered_ids": [],
            "skipped_ids": {},
        }
        scifi_backlog.save_state(initial_state, state_path)

        detail_map = {
            101: ("ok", {"id": 101, "date": "2012-07-18T21:00:00", "link": "https://scifiinterfaces.com/2012/short/", "title": {"rendered": "Short Notice"}, "content": {"rendered": short_html, "protected": False}}, "ok"),
            102: ("skip", None, "protected_content"),
            103: ("ok", {"id": 103, "date": "2014-03-05T10:00:00", "link": "https://scifiinterfaces.com/2014/valid-1/", "title": {"rendered": "Metropolis UI &amp; Controls"}, "content": {"rendered": long_html, "protected": False}}, "ok"),
            105: ("ok", {"id": 105, "date": "2026-11-03T13:24:38", "link": "https://scifiinterfaces.com/2026/latest/", "title": {"rendered": "Baseline Latest"}, "content": {"rendered": long_html, "protected": False}}, "ok"),
            200: ("ok", {"id": 200, "date": "2026-12-30T09:00:00", "link": "https://scifiinterfaces.com/2026/brand-new/", "title": {"rendered": "Brand New Review"}, "content": {"rendered": long_html, "protected": False}}, "ok"),
        }

        def fake_detail(pid):
            return detail_map[pid]

        # 1) Oldest-first archive skips short (101) and protected (102), returns 103
        with patch.object(scifi_backlog, "fetch_post_detail", side_effect=fake_detail):
            cand = scifi_backlog.pick_next_candidate(
                seen_urls={"https://scifiinterfaces.com/2020/seen/"},
                state_path=state_path,
                check_new_posts=False,
                retry_sleep_sec=0,
            )
        assert cand is not None
        assert cand["scifi_post_id"] == 103
        assert cand["scifi_origin"] == "archive"
        assert cand["title"] == "Metropolis UI & Controls"
        st_after = scifi_backlog.load_state(state_path)
        assert "101" in st_after["skipped_ids"] and "102" in st_after["skipped_ids"]
        assert 103 not in st_after["delivered_ids"], "pick_next_candidate must not mark delivered yet"

        # 2) New post added after initial_max_date_gmt takes priority over archive!
        st_after["posts_index"].append({
            "id": 200,
            "date": "2026-12-30",
            "date_gmt": "2026-12-30T09:00:00",
            "url": "https://scifiinterfaces.com/2026/brand-new/",
            "title": "Brand New Review",
            "author": "Christopher Noessel",
        })
        st_after["new_post_ids"].append(200)
        scifi_backlog.save_state(st_after, state_path)

        with patch.object(scifi_backlog, "fetch_post_detail", side_effect=fake_detail):
            new_cand = scifi_backlog.pick_next_candidate(
                seen_urls={"https://scifiinterfaces.com/2020/seen/"},
                state_path=state_path,
                check_new_posts=False,
                retry_sleep_sec=0,
            )
        assert new_cand is not None
        assert new_cand["scifi_post_id"] == 200
        assert new_cand["scifi_origin"] == "new"

        # Mark 200, 103, 105 delivered -> exhausted -> returns None
        scifi_backlog.mark_delivered(200, state_path=state_path)
        scifi_backlog.mark_delivered(103, state_path=state_path)
        scifi_backlog.mark_delivered(105, state_path=state_path)
        exhausted = scifi_backlog.pick_next_candidate(
            seen_urls={"https://scifiinterfaces.com/2020/seen/"},
            state_path=state_path,
            check_new_posts=False,
            retry_sleep_sec=0,
        )
        assert exhausted is None, f"Expected None when exhausted, got {exhausted}"

    # 3) Integration test: curator_engine replaces wildcard_3, keeps 9 parts,
    #    excludes displaced wildcard_3 from history seen_urls, respects append_set=True and exhaustion
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        cur_dir = tmp / "curator"
        aud_dir = cur_dir / "audio"
        hist_file = cur_dir / "history.json"
        cur_dir.mkdir(parents=True, exist_ok=True)
        aud_dir.mkdir(parents=True, exist_ok=True)

        def make_eval_pool(track, prefix, count=3):
            return [
                {
                    "title": f"{track} article {i}",
                    "url": f"https://{prefix}{i}.example.com/post-{i}",
                    "source_name": f"{track} Source {i}",
                    "author": "Author",
                    "published_at": "2026-12-28",
                    "domain": f"{prefix}{i}.example.com",
                    "track_hint": track,
                    "access_type": "free_full_text",
                    "lang": "en",
                    "content": "Long verified body text " * 60,
                    "content_length": 1500,
                    "scores": {k: 4.0 for k in curator_engine.SEVEN_AXIS_WEIGHTS},
                    "weighted_score": round(4.5 - i * 0.2, 2),
                    "interest_fit": 4.0,
                    "novelty": 4.0,
                    "eval_track": track,
                    "eval_reason": "good",
                }
                for i in range(1, count + 1)
            ]

        core_p = make_eval_pool("core", "c", 3)
        disc_p = make_eval_pool("discovery", "d", 3)
        wc_p = make_eval_pool("wildcard", "w", 3)
        displaced_wc3_url = "https://w3.example.com/post-3"

        scifi_fake_cand = {
            "title": "Metropolis: Overview",
            "url": "https://scifiinterfaces.com/2012/07/18/metropolis-overview/",
            "source_name": "Sci-Fi Interfaces",
            "author": "Christopher Noessel",
            "published_at": "2012-07-18",
            "category": "scifi_interfaces",
            "track_hint": "scifi",
            "lang": "en",
            "domain": "scifiinterfaces.com",
            "content": "Sci-Fi body " * 100,
            "content_length": 1200,
            "access_type": "free_full_text",
            "scifi_post_id": 250,
            "scifi_origin": "archive",
        }

        def fake_eval(cands, track, pref=""):
            if track == "core":
                return list(core_p)
            if track == "discovery":
                return list(disc_p)
            return list(wc_p)

        def fake_script(part_type, cand):
            return {
                "title_ja": f"[{part_type}] {cand['title']}",
                "why_selected": "test",
                "script_text": f"Script for {cand['title']}",
                "estimated_minutes": 4,
            }

        mock_crawl = {
            "verified": core_p + disc_p + wc_p,
            "rejected": [],
            "new_sources_discovered": [],
            "stats": {"raw_collected": 9, "deduped_checked": 9, "verified_count": 9, "rejected_count": 0, "shortfall_warning": None},
        }

        with (
            patch.object(curator_engine, "CURATOR_DIR", cur_dir),
            patch.object(curator_engine, "CURATOR_AUDIO_DIR", aud_dir),
            patch.object(curator_engine, "HISTORY_FILE", hist_file),
            patch.object(curator_engine, "cleanup_old_unadopted_audio", return_value=[]),
            patch.object(curator_engine.queue_manager, "cleanup_listened_audio", return_value=[]),
            patch.object(curator_sources, "collect_and_verify_candidates", return_value=mock_crawl),
            patch.object(curator_engine, "_evaluate_track", side_effect=fake_eval),
            patch.object(curator_engine, "_generate_part_script", side_effect=fake_script),
        ):
            # Case A: Normal daily run with Sci-Fi candidate -> replaces wildcard_3
            with (
                patch.object(scifi_backlog, "pick_next_candidate", return_value=scifi_fake_cand) as mock_pick,
                patch.object(scifi_backlog, "mark_delivered") as mock_mark,
            ):
                doc = asyncio.run(
                    curator_engine.run_daily_curation(date_str="2099-01-01", synthesize_audio=False, append_set=False)
                )
            assert mock_pick.call_count == 1
            mock_mark.assert_called_once_with(250)
            assert doc["parts_total"] == 9
            assert [p["part_type"] for p in doc["parts"]].count("wildcard") == 2
            assert [p["part_type"] for p in doc["parts"]].count("scifi") == 1
            scifi_part = [p for p in doc["parts"] if p["part_type"] == "scifi"][0]
            assert scifi_part["part_id"] == "part3_scifi"
            assert scifi_part["part_label"] == "Sci-Fi Interfaces (アーカイブ)"
            hist = curator_engine.load_history()
            assert displaced_wc3_url not in hist["seen_urls"], "Displaced wildcard_3 URL must NOT be recorded in seen_urls!"
            assert curator_sources.normalize_url(scifi_fake_cand["url"]) in hist["seen_urls"]
            rlog = curator_engine._read_json(cur_dir / "research_log_2099-01-01.json")
            wc3_log = [c for c in rlog["candidates"] if c["url"] == displaced_wc3_url][0]
            assert wc3_log["status"] == "not_selected", f"Displaced wildcard_3 should be not_selected, got {wc3_log['status']}"
            scifi_log = [c for c in rlog["candidates"] if c["url"] == scifi_fake_cand["url"]][0]
            assert scifi_log["status"] == "selected:scifi_archive"

            # Case B: append_set=True -> must NOT call pick_next_candidate, keeps 3 Wild Card slots
            with (
                patch.object(scifi_backlog, "pick_next_candidate", return_value=scifi_fake_cand) as mock_pick2,
                patch.object(scifi_backlog, "mark_delivered") as mock_mark2,
            ):
                doc2 = asyncio.run(
                    curator_engine.run_daily_curation(date_str="2099-01-01", synthesize_audio=False, append_set=True)
                )
            assert mock_pick2.call_count == 0, "append_set=True must NOT consume Sci-Fi backlog"
            assert mock_mark2.call_count == 0
            assert doc2["date"] == "2099-01-01_set2"

            # Case C: Exhausted (pick returns None) -> reverts to normal 3 Wild Card slots
            hist_reset = curator_engine.load_history()
            hist_reset["seen_urls"] = []
            hist_reset["seen_titles"] = []
            curator_engine.save_history(hist_reset)
            with (
                patch.object(scifi_backlog, "pick_next_candidate", return_value=None) as mock_pick3,
                patch.object(scifi_backlog, "mark_delivered") as mock_mark3,
            ):
                doc3 = asyncio.run(
                    curator_engine.run_daily_curation(date_str="2099-01-02", synthesize_audio=False, append_set=False)
                )
            assert mock_pick3.call_count == 1
            assert mock_mark3.call_count == 0
            assert doc3["parts_total"] == 9
            assert [p["part_type"] for p in doc3["parts"]].count("wildcard") == 3
            assert [p["part_type"] for p in doc3["parts"]].count("scifi") == 0

    print("  PASS")


def test_scifi_individual_ui_filter():
    print("[Test] Sci-Fi Interfaces individual UI analysis filter (Overview/Report Card/Site meta/WP categories)...")
    import tempfile
    import scifi_backlog

    # Should be EXCLUDED
    should_skip = [
        ({"title": "Metropolis: Overview", "url": "https://scifiinterfaces.com/2012/07/18/metropolis-overview/"}, None, "title:overview"),
        ({"title": "Overview: Las Luchadoras vs el Robot Asesino", "url": "https://scifiinterfaces.com/2019/01/11/x/"}, None, "title:overview"),
        ({"title": "Blade Runner (1982) — Overview", "url": "https://scifiinterfaces.com/2019/12/02/x/"}, None, "title:overview"),
        ({"title": "Battlestar Galactica Overview", "url": "https://scifiinterfaces.com/2016/08/16/x/"}, None, "title:overview"),
        ({"title": "Soylent Green (1973)", "url": "https://scifiinterfaces.com/2022/08/09/soylent-green-1973/"}, None, "category:overview"),
        ({"title": "Black Mirror: White Christmas (2012)", "url": "https://scifiinterfaces.com/2017/10/23/black-mirror-white-christmas-2012/"}, None, "category:overview"),
        ({"title": "Unusual Future Film Title", "url": "https://scifiinterfaces.com/2027/01/01/film/"}, [35675647], "category:overview"),
        ({"title": "Report Card: Metropolis", "url": "https://scifiinterfaces.com/2012/08/13/report-card-metropolis/"}, None, "title:report_card"),
        ({"title": "Report Cards: What changed and why", "url": "https://scifiinterfaces.com/2026/11/03/x/"}, None, "title:report_card"),
        ({"title": "Fritzes 2026: Best Interfaces", "url": "https://scifiinterfaces.com/2026/05/15/x/"}, None, "title:fritzes_award"),
        ({"title": "2022 Audience Choice Ballot", "url": "https://scifiinterfaces.com/2022/03/27/x/"}, None, "title:fritzes_award"),
        ({"title": "Sci-fi Interface Readership Poll", "url": "https://scifiinterfaces.com/2017/07/10/x/"}, None, "title:poll_reader"),
        ({"title": "Reader wish: More diverse UI work", "url": "https://scifiinterfaces.com/2018/03/06/x/"}, None, "title:poll_reader"),
        ({"title": "An interview with Shaun Yue", "url": "https://scifiinterfaces.com/2013/02/14/x/"}, None, "title:interview_bio"),
        ({"title": "SciFi Interfaces Q&A with Territory Studio", "url": "https://scifiinterfaces.com/2020/06/23/x/"}, None, "title:interview_bio"),
        ({"title": "Introducing Clayton Beese", "url": "https://scifiinterfaces.com/2013/12/03/x/"}, None, "title:interview_bio"),
        ({"title": "Fifth Element tees", "url": "https://scifiinterfaces.com/2014/03/20/x/"}, None, "title:event_promo"),
        ({"title": "Scifiinterfaces and Netflix present: Galaxy Quest", "url": "https://scifiinterfaces.com/2014/11/17/x/"}, None, "title:event_promo"),
        ({"title": "Make It So on 99% Invisible podcast", "url": "https://scifiinterfaces.com/2013/11/21/x/"}, None, "title:event_promo"),
        ({"title": "Maintenance tweaking", "url": "https://scifiinterfaces.com/2026/10/27/maintenance-tweaking/"}, None, "title:site_meta"),
        ({"title": "Happy Halloween from Chris Noessel at scifiinterfaces.com", "url": "https://scifiinterfaces.com/2013/10/31/x/"}, None, "title:site_meta"),
        ({"title": "About the critical stance of this blog", "url": "https://scifiinterfaces.com/2019/12/13/x/"}, None, "title:site_meta"),
        ({"title": "Glossary: Dunsels, Nurnies, Greebles, Gundans, and Fuidgets", "url": "https://scifiinterfaces.com/2014/06/04/x/"}, None, "title:site_meta"),
        ({"title": "2nd Edition", "url": "https://scifiinterfaces.com/2014/01/29/2nd-edition/"}, None, "url:book_news"),
        ({"title": "Future Announcement", "url": "https://scifiinterfaces.com/2027/01/02/note/"}, [497], "category:site_news"),
        ({"title": "Future Book Promo", "url": "https://scifiinterfaces.com/2027/01/03/book/"}, [92238], "category:book_news"),
    ]
    for meta, cats, expected_reason in should_skip:
        got = scifi_backlog.classify_post_skip_reason(meta, categories=cats)
        assert got == expected_reason, f"Expected {expected_reason} for {meta['title']!r}, got {got!r}"

    # Should be KEPT (individual UI analyses & verified non-false-positives)
    should_keep = [
        ({"title": "Lower City oppression", "url": "https://scifiinterfaces.com/2012/07/19/tools-of-oppression/"}, [27725385]),
        ({"title": "Joh’s Videophone", "url": "https://scifiinterfaces.com/2012/07/21/johs-videophone/"}, [27725385]),
        ({"title": "FTL – A Quick Overview", "url": "https://scifiinterfaces.com/2016/08/30/ftl-a-quick-overview/"}, [526400924]),
        ({"title": "The Cloak of Levitation, Part 1: An overview", "url": "https://scifiinterfaces.com/2017/06/27/the-cloak-of-levitation-part-1/"}, [273909972]),
        ({"title": "Security Alert", "url": "https://scifiinterfaces.com/2015/07/27/security-alert/"}, [6171185]),
        ({"title": "Welcome aboard, ensign", "url": "https://scifiinterfaces.com/2014/05/15/welcome-aboard-ensign/"}, [5170576]),
        ({"title": "Avengers, assembly!", "url": "https://scifiinterfaces.com/2015/11/24/avengers-assembly/"}, [105341, 108640668]),
        ({"title": "The Design of Evil", "url": "https://scifiinterfaces.com/2019/11/22/the-design-of-evil/"}, [171]),  # ~ Meta MUST NOT be blindly excluded
        ({"title": "Deckard’s ESPER Photo Inspector", "url": "https://scifiinterfaces.com/2020/04/29/deckards-photo-inspector/"}, [10800434]),
        ({"title": "Four a day", "url": "https://scifiinterfaces.com/2013/03/27/four-a-day/"}, [6171189]),
    ]
    for meta, cats in should_keep:
        got = scifi_backlog.classify_post_skip_reason(meta, categories=cats)
        assert got is None, f"False positive! Expected KEEP for {meta['title']!r}, got {got!r}"

    # End-to-end: apply_filter_to_state skips Overview/Report Card and picks next UI analysis;
    # category-only skip during fetch_post_detail records skipped_ids and falls back to next post!
    long_html = "<p>" + ("Volumetric holographic display control panel analysis. " * 25) + "</p>"
    with tempfile.TemporaryDirectory() as tmpdir:
        state_path = Path(tmpdir) / "state.json"
        scifi_backlog.save_state({
            "source": "scifiinterfaces.com",
            "archive_order": "oldest",
            "initial_sync_at": "2026-12-29T00:00:00+09:00",
            "initial_max_date_gmt": "2026-11-03T13:24:38",
            "posts_index": [
                {"id": 1, "date": "2012-07-18", "date_gmt": "2012-07-18T10:00:00", "url": "https://scifiinterfaces.com/2012/07/18/a-overview/", "title": "Film A: Overview", "author": "Christopher Noessel"},
                {"id": 2, "date": "2012-07-19", "date_gmt": "2012-07-19T10:00:00", "url": "https://scifiinterfaces.com/2012/07/19/unusual-overview/", "title": "Film A (2012)", "author": "Christopher Noessel"},
                {"id": 3, "date": "2012-07-20", "date_gmt": "2012-07-20T10:00:00", "url": "https://scifiinterfaces.com/2012/07/20/dial-ui/", "title": "Control Dial", "author": "Christopher Noessel"},
                {"id": 4, "date": "2012-07-21", "date_gmt": "2012-07-21T10:00:00", "url": "https://scifiinterfaces.com/2012/07/21/report-card-a/", "title": "Report Card: Film A", "author": "Christopher Noessel"},
            ],
            "new_post_ids": [],
            "delivered_ids": [],
            "skipped_ids": {},
        }, state_path)

        rep_dry = scifi_backlog.apply_filter_to_state(state_path=state_path, dry_run=True)
        assert rep_dry["filter_matched_total"] == 2
        assert rep_dry["remaining_count"] == 2
        assert len(scifi_backlog.load_state(state_path)["skipped_ids"]) == 0, "dry_run must not mutate state"

        mock_posts = {
            2: MagicMock(status_code=200, json=lambda: {"id": 2, "status": "publish", "title": {"rendered": "Film A (2012)"}, "link": "https://scifiinterfaces.com/2012/07/19/unusual-overview/", "categories": [35675647], "content": {"rendered": long_html, "protected": False}}),
            3: MagicMock(status_code=200, json=lambda: {"id": 3, "status": "publish", "title": {"rendered": "Control Dial"}, "link": "https://scifiinterfaces.com/2012/07/20/dial-ui/", "date": "2012-07-20T10:00:00", "categories": [12345], "content": {"rendered": long_html, "protected": False}}),
        }
        with patch("scifi_backlog.requests.get", side_effect=lambda url, **kw: mock_posts[int(url.rstrip('/').split('/')[-1])]):
            cand = scifi_backlog.pick_next_candidate(state_path=state_path, check_new_posts=False, retry_sleep_sec=0)
        assert cand is not None and cand["scifi_post_id"] == 3
        st_after = scifi_backlog.load_state(state_path)
        assert st_after["skipped_ids"]["1"]["reason"] == "title:overview"
        assert st_after["skipped_ids"]["2"]["reason"] == "category:overview"
        assert st_after["skipped_ids"]["4"]["reason"] == "title:report_card"
        assert "3" not in st_after["skipped_ids"]

    print("  PASS")


if __name__ == "__main__":
    test_seven_axis_weighted_score()
    test_slot_based_selection()
    test_wildcard_anti_overfitting()
    test_paywall_and_verification_filters()
    test_katakana_sanitizer_and_prompts()
    test_voicepeak_chunk_retry_and_engine_return()
    test_instant_enqueue_and_feedback_and_api()
    test_append_set_manual_extra_run()
    test_gpt6_luna_and_usage_tracker_and_grounding_off()
    test_rss_scan_25_and_non_article_filter()
    test_openalex_jstage_rotation_and_filters()
    test_30_day_skip_list()
    test_eval_excerpt_2200_and_verify_cap_60()
    test_round_robin_source_interleaving()
    test_script_body_max_chars_80000()
    test_priority_feeds_composition_and_relative_urljoin()
    test_scifi_backlog_and_wildcard3_slot()
    test_scifi_individual_ui_filter()
    print("\n=== ALL CURATOR VERIFICATION TESTS PASSED ===")
