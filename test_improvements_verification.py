#!/usr/bin/env python3
"""
Unit & Integration Verification Tests for Readout Improvements:
  1. VOICEPEAK TTS Number-to-Kanji Normalization (TTS-only, display script preserved)
  2. Publication Date Extraction (Web HTML / JSON-LD / <time> / PDF / Curator) & Script Injection
  3. Transition Chime Static Asset Verification (size, MP3 duration, HTTP 200)
  4. PDF Magic-Byte Pre-Validation Guard (validate_pdf_bytes & process_item_task zero-Gemini-call failure)
  5. Startup Auto-Recovery for Stuck 'processing' Items (Web / Existing PDF / Missing PDF Guard)
"""

import asyncio
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from mutagen.mp3 import MP3

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

import main
import poc_pipeline


def test_int_to_kanji():
    cases = {
        0: "零",
        1: "一",
        9: "九",
        10: "十",
        12: "十二",
        29: "二十九",
        100: "百",
        105: "百五",
        1000: "千",
        1500: "千五百",
        2024: "二千二十四",
        2026: "二千二十六",
        3000: "三千",
        10000: "一万",
        20000: "二万",
        100000000: "一億",
        1000000000000: "一兆",
    }
    for n, expected in cases.items():
        actual = poc_pipeline.int_to_kanji(n)
        assert actual == expected, f"int_to_kanji({n}): expected {expected!r}, got {actual!r}"
    print("[PASS] test_int_to_kanji")


def test_normalize_numbers_for_tts():
    cases = [
        ("2024年", "二千二十四年"),
        ("2026年11月29日", "二千二十六年十一月二十九日"),
        ("1,500億円", "千五百億円"),
        ("1,500万円", "千五百万円"),
        ("20,000円", "二万円"),
        ("30%", "三十パーセント"),
        ("30％", "三十パーセント"),
        ("12.5%", "十二てん五パーセント"),
        ("3.14", "三てん一四"),
        ("3.1415", "三てん一四一五"),
        ("0.5%", "ゼロてん五パーセント"),
        ("12.5倍", "十二てん五倍"),
        ("100社", "百社"),
        # Positional (non-place-valued) kanji numerals -> place-valued kanji
        ("二〇二四年", "二千二十四年"),
        ("二〇二七年", "二千二十七年"),
        ("一九九八年", "千九百九十八年"),
        ("一四九ページ", "百四十九ページ"),
        ("二〇二〇年代", "二千二十年代"),
        ("二〇年代", "二十年代"),
        # Fullwidth Arabic numerals, decimals, commas, percentages
        ("２０２４年", "二千二十四年"),
        ("１２．５％", "十二てん五パーセント"),
        ("１，５００億円", "千五百億円"),
        ("０．５％", "ゼロてん五パーセント"),
        # Guarded / preserved kanji expressions & already place-valued kanji numerals
        ("〇〇", "〇〇"),
        ("〇〇〇", "〇〇〇"),
        ("〇一二〇", "〇一二〇"),
        ("二三日", "二三日"),
        ("四五人", "四五人"),
        ("一二を争う", "一二を争う"),
        ("九九", "九九"),
        ("三三五五", "三三五五"),
        ("七五三", "七五三"),
        ("三三九度", "三三九度"),
        ("二千二十四年", "二千二十四年"),
        ("第二十八巻", "第二十八巻"),
        ("三十五", "三十五"),
        ("GPT-4o", "GPT-4o"),
        ("GPT-4", "GPT-4"),
        ("v15", "v15"),
        ("HTTP200", "HTTP200"),
        ("MP3", "MP3"),
        ("iOS18", "iOS18"),
        ("2024", "二千二十四"),
        ("3つの理由", "3つの理由"),
        ("バージョン1.2.3", "バージョン1.2.3"),
        ("詳細は https://example.com/2024/11/29 を参照", "詳細は https://example.com/2024/11/29 を参照"),
        (
            "2026年11月29日の記事です。100社調査で12.5%増加し、GPT-4oとv15を比較した。",
            "二千二十六年十一月二十九日の記事です。百社調査で十二てん五パーセント増加し、GPT-4oとv15を比較した。",
        ),
    ]
    for src, expected in cases:
        actual = poc_pipeline.normalize_numbers_for_tts(src)
        assert actual == expected, f"normalize_numbers_for_tts({src!r}): expected {expected!r}, got {actual!r}"

    # Verify original display string is never mutated
    display_script = "ハーバード、『AI戦略』。2026年11月29日の記事です。市場規模は1,500億円、成長率は12.5%です。"
    tts_input = poc_pipeline.normalize_numbers_for_tts(display_script)
    assert "1,500億円" in display_script and "12.5%" in display_script
    assert "千五百億円" in tts_input and "十二てん五パーセント" in tts_input
    assert "二千二十六年十一月二十九日の記事です。" in tts_input
    print("[PASS] test_normalize_numbers_for_tts")


def test_normalize_jubun_and_tenths_fraction_for_tts():
    # 1. Meaning of "十分 (enough)" & compounds
    enough_cases = [
        ("十分な", "じゅうぶんな"),
        ("十分に", "じゅうぶんに"),
        ("十分だ", "じゅうぶんだ"),
        ("十分である", "じゅうぶんである"),
        ("不十分", "ふじゅうぶん"),
        ("不十分な結果", "ふじゅうぶんな結果"),
        ("必要十分", "必要じゅうぶん"),
        ("十二分", "じゅうにぶん"),
        ("十二分に活用する", "じゅうにぶんに活用する"),
    ]
    for src, expected in enough_cases:
        actual = poc_pipeline.normalize_numbers_for_tts(src)
        assert actual == expected, f"[enough] normalize_numbers_for_tts({src!r}): expected {expected!r}, got {actual!r}"

    # 2. Tenths fractions (10分の〜 / 十分の〜 / x/10, including fullwidth)
    fraction_cases = [
        ("10分の1", "じゅうぶんの一"),
        ("10分の3", "じゅうぶんの三"),
        ("１０分の１", "じゅうぶんの一"),
        ("十分の一", "じゅうぶんの一"),
        ("十分の九", "じゅうぶんの九"),
        ("1/10", "じゅうぶんの一"),
        ("3/10", "じゅうぶんの三"),
        ("9/10", "じゅうぶんの九"),
        ("１／１０", "じゅうぶんの一"),
        ("３／１０", "じゅうぶんの三"),
        ("コストを1/10に削減した。", "コストをじゅうぶんの一に削減した。"),
    ]
    for src, expected in fraction_cases:
        actual = poc_pipeline.normalize_numbers_for_tts(src)
        assert actual == expected, f"[fraction] normalize_numbers_for_tts({src!r}): expected {expected!r}, got {actual!r}"

    # 3. Time expression guards (must NEVER become じゅうぶん)
    time_cases = [
        ("10分", "十分"),
        ("10分間", "十分間"),
        ("10分前", "十分前"),
        ("二十分", "二十分"),
        ("三十分", "三十分"),
        ("3時十分", "3時十分"),
        ("十分間", "十分間"),
        ("十分前", "十分前"),
        ("十分後", "十分後"),
        ("十分ほど", "十分ほど"),
        ("十分程度", "十分程度"),
        ("十分ぐらい", "十分ぐらい"),
        ("十分くらい", "十分くらい"),
        ("十分以内", "十分以内"),
        ("十分弱", "十分弱"),
        ("十分強", "十分強"),
    ]
    for src, expected in time_cases:
        actual = poc_pipeline.normalize_numbers_for_tts(src)
        assert actual == expected, f"[time] normalize_numbers_for_tts({src!r}): expected {expected!r}, got {actual!r}"
        assert "じゅうぶん" not in actual, f"[time] unexpectedly converted to じゅうぶん: {src!r} -> {actual!r}"

    # 4. Date & URL guards (must NEVER become じゅうぶん)
    date_url_cases = [
        ("2026/1/10", "二千二十六/1/十"),
        ("1/10(土)", "1/十(土)"),
        ("1/10（土）", "1/十（土）"),
        ("1/10日", "1/十日"),
        ("https://example.com/1/10", "https://example.com/1/10"),
        ("詳細は https://example.com/1/10 を参照", "詳細は https://example.com/1/10 を参照"),
        ("v1/10", "v1/十"),
    ]
    for src, expected in date_url_cases:
        actual = poc_pipeline.normalize_numbers_for_tts(src)
        assert actual == expected, f"[date/url] normalize_numbers_for_tts({src!r}): expected {expected!r}, got {actual!r}"
        assert "じゅうぶん" not in actual, f"[date/url] unexpectedly converted to じゅうぶん: {src!r} -> {actual!r}"

    # 5. Combined sentence & display-script immutability check
    display_text = (
        "十分な準備をして10分間走った。コストは1/10になり、10分の3が改善された。"
        "不十分な点も十二分に補い、2026/1/10と https://example.com/1/10 を確認した。"
    )
    tts_text = poc_pipeline.normalize_numbers_for_tts(display_text)
    assert "十分な準備" in display_text and "1/10" in display_text and "10分の3" in display_text
    assert tts_text == (
        "じゅうぶんな準備をして十分間走った。コストはじゅうぶんの一になり、じゅうぶんの三が改善された。"
        "ふじゅうぶんな点もじゅうにぶんに補い、二千二十六/1/十と https://example.com/1/10 を確認した。"
    ), f"Unexpected combined output: {tts_text!r}"
    print("[PASS] test_normalize_jubun_and_tenths_fraction_for_tts")


def test_published_date_extraction_and_injection():
    # 1. HTML <meta property="article:published_time">
    html_meta = '<html><head><meta property="article:published_time" content="2026-11-29T08:00:00+09:00"></head><body>Hi</body></html>'
    assert poc_pipeline.extract_published_date_from_html(html_meta) == "2026-11-29"

    # 2. HTML <meta name="pubdate">
    html_pubdate = '<html><head><meta name="pubdate" content="2025/05/03"></head><body>Hi</body></html>'
    assert poc_pipeline.extract_published_date_from_html(html_pubdate) == "2025-05-03"

    # 3. HTML JSON-LD datePublished
    html_jsonld = '''<html><head><script type="application/ld+json">
    {"@context":"https://schema.org","@type":"Article","datePublished":"2024-08-15T12:00:00Z"}
    </script></head><body>Hi</body></html>'''
    assert poc_pipeline.extract_published_date_from_html(html_jsonld) == "2024-08-15"

    # 4. HTML <time datetime="...">
    html_time = '<html><body><article><time datetime="2023-07-04">July 4, 2023</time></article></body></html>'
    assert poc_pipeline.extract_published_date_from_html(html_time) == "2023-07-04"

    # 5. Missing date -> None (never fabricated)
    html_none = "<html><head><title>No Date</title></head><body>Hello world</body></html>"
    assert poc_pipeline.extract_published_date_from_html(html_none) is None

    # 6. PDF CreationDate (Info dict & XMP)
    fake_pdf_info = b"%PDF-1.4\n1 0 obj << /CreationDate (D:20250314102030+09'00') >> endobj\n%%EOF"
    assert poc_pipeline.extract_pdf_creation_date(fake_pdf_info) == "2025-03-14"
    fake_pdf_xmp = b"%PDF-1.7\n<xmp:CreateDate>2024-12-01T09:00:00Z</xmp:CreateDate>\n%%EOF"
    assert poc_pipeline.extract_pdf_creation_date(fake_pdf_xmp) == "2024-12-01"
    fake_pdf_none = b"%PDF-1.4\n%%EOF"
    assert poc_pipeline.extract_pdf_creation_date(fake_pdf_none) is None

    # 7. Formatting & Script Injection
    assert poc_pipeline.format_published_date_ja("2026-11-29") == "2026年11月29日の記事です。"
    assert poc_pipeline.format_published_date_ja("2026-05") == "2026年5月の記事です。"
    assert poc_pipeline.format_published_date_ja("記載なし") is None
    assert poc_pipeline.format_published_date_ja(None) is None

    base_script = "ワークス・イン・プログレス、『都市の進化』。この記事では都市の構造を解説します。"
    injected = poc_pipeline.inject_published_date_into_script(base_script, "2026-11-29")
    assert injected == "ワークス・イン・プログレス、『都市の進化』。2026年11月29日の記事です。この記事では都市の構造を解説します。"

    # Idempotent (no duplicate insertion)
    assert poc_pipeline.inject_published_date_into_script(injected, "2026-11-29") == injected

    # Missing date leaves script unchanged
    assert poc_pipeline.inject_published_date_into_script(base_script, None) == base_script

    # TTS normalization on injected script speaks the date in kanji
    tts_injected = poc_pipeline.normalize_numbers_for_tts(injected)
    assert "二千二十六年十一月二十九日の記事です。" in tts_injected
    print("[PASS] test_published_date_extraction_and_injection")


def test_transition_chime_asset():
    chime_path = BASE_DIR / "static" / "audio" / "transition_chime.mp3"
    assert chime_path.exists(), f"Missing transition chime: {chime_path}"
    size = chime_path.stat().st_size
    assert 1000 < size < 30000, f"Unexpected chime size: {size} bytes"
    info = MP3(str(chime_path))
    dur = info.info.length
    assert 0.4 <= dur <= 0.9, f"Unexpected chime duration: {dur:.2f}s"
    print(f"[PASS] test_transition_chime_asset ({size} bytes, {dur:.2f}s)")


def test_validate_pdf_bytes():
    # 1. Valid PDF bytes (standard, leading whitespace, UTF-8 BOM)
    poc_pipeline.validate_pdf_bytes(b"%PDF-1.4\n1 0 obj <<>> endobj\n%%EOF", content_type="application/pdf")
    poc_pipeline.validate_pdf_bytes(b"  \r\n%PDF-1.7\n%%EOF")
    poc_pipeline.validate_pdf_bytes(b"\xef\xbb\xbf%PDF-1.5\n%%EOF")

    # 2. Empty bytes -> ValueError
    try:
        poc_pipeline.validate_pdf_bytes(b"")
        assert False, "Expected ValueError for empty bytes"
    except ValueError as e:
        assert "PDFデータが空のため処理できませんでした" in str(e)
        assert "PDFアップロード機能" in str(e)

    # 3. HTML response (anti-bot / login page with HTTP 200 & text/html)
    html_cases = [
        (b"<!DOCTYPE html><html><body>Just a moment...</body></html>", "text/html; charset=utf-8"),
        (b"  <html><head><title>Login</title></head></html>", ""),
        (b"Access denied page without tags", "text/html"),
    ]
    for payload, ct in html_cases:
        try:
            poc_pipeline.validate_pdf_bytes(payload, content_type=ct)
            assert False, f"Expected ValueError for HTML payload ({ct!r})"
        except ValueError as e:
            assert "サイト側がPDFではなくHTML（ボット対策・ログイン画面等）を返したため" in str(e)
            assert "PDFアップロード機能" in str(e)

    # 4. Non-PDF binary / arbitrary text -> ValueError
    non_pdf_cases = [
        (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", "image/png"),
        (b'{"error": "unauthorized"}', "application/json"),
        (b"Just some plain text", "text/plain"),
    ]
    for payload, ct in non_pdf_cases:
        try:
            poc_pipeline.validate_pdf_bytes(payload, content_type=ct)
            assert False, f"Expected ValueError for non-PDF payload ({ct!r})"
        except ValueError as e:
            assert "有効なPDFデータを取得できませんでした（PDF形式以外のレスポンス）" in str(e)
            assert "PDFアップロード機能" in str(e)

    print("[PASS] test_validate_pdf_bytes")


def test_pdf_guard_skips_gemini_and_marks_failed():
    # A. Direct rewrite_pdf_for_audio call must fail before instantiating Gemini client
    with patch.object(poc_pipeline.genai, "Client") as mock_client:
        try:
            poc_pipeline.rewrite_pdf_for_audio(b"<!DOCTYPE html><html>Bot check</html>", filename="paper.pdf")
            assert False, "Expected ValueError from rewrite_pdf_for_audio on HTML bytes"
        except ValueError as e:
            assert "HTML（ボット対策・ログイン画面等）" in str(e)
        assert mock_client.call_count == 0, f"Gemini Client should not be called, got {mock_client.call_count}"

    # B. process_item_task with URL returning HTTP 200 text/html must fail without calling rewrite_pdf_for_audio
    fake_item = {
        "id": "test-bot-pdf-001",
        "url": "https://link.springer.com/content/pdf/10.1007/s00000-000-00000-0.pdf",
        "item_type": "pdf",
        "title": "s00000-000-00000-0",
        "audio_filename": "test-bot-pdf-001.mp3",
    }
    fake_resp = MagicMock()
    fake_resp.content = b"<!DOCTYPE html><html><head><title>Verify</title></head><body>Bot check</body></html>"
    fake_resp.headers = {"content-type": "text/html; charset=utf-8"}
    fake_resp.raise_for_status = MagicMock()

    recorded_updates = []

    def fake_update(item_id, **kwargs):
        recorded_updates.append((item_id, kwargs))

    with (
        patch.object(main.queue_manager, "get_item", return_value=fake_item),
        patch.object(main.queue_manager, "update_item", side_effect=fake_update),
        patch.object(main.requests, "get", return_value=fake_resp),
        patch.object(poc_pipeline, "rewrite_pdf_for_audio") as mock_rewrite,
    ):
        asyncio.run(main.process_item_task("test-bot-pdf-001"))

    assert mock_rewrite.call_count == 0, f"rewrite_pdf_for_audio must not be called, got {mock_rewrite.call_count}"
    failed_updates = [u for _, u in recorded_updates if u.get("status") == "failed"]
    assert len(failed_updates) == 1, f"Expected exactly 1 failed status update, got {recorded_updates}"
    assert "サイト側がPDFではなくHTML（ボット対策・ログイン画面等）を返したため" in (failed_updates[0].get("error_message") or "")
    print("[PASS] test_pdf_guard_skips_gemini_and_marks_failed")


def test_startup_recovery_for_stuck_processing_items():
    async def _run():
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_pdf_dir = Path(tmpdir) / "pdfs"
            tmp_pdf_dir.mkdir(parents=True, exist_ok=True)
            # Create local PDF only for pdf-exists-01
            (tmp_pdf_dir / "pdf-exists-01.pdf").write_bytes(b"%PDF-1.4\n%%EOF")

            fake_queue = [
                {
                    "id": "ready-01",
                    "url": "https://example.com/ready",
                    "title": "Already Ready",
                    "item_type": "web",
                    "status": "ready",
                },
                {
                    "id": "listened-01",
                    "url": "https://example.com/listened",
                    "title": "Already Listened",
                    "item_type": "web",
                    "status": "listened",
                },
                {
                    "id": "web-stuck-01",
                    "url": "https://example.com/stuck-article",
                    "title": "Stuck Web Article",
                    "item_type": "web",
                    "status": "processing",
                },
                {
                    "id": "pdf-exists-01",
                    "url": "upload:existing_paper.pdf",
                    "title": "Existing Local PDF",
                    "item_type": "pdf",
                    "original_filename": "existing_paper.pdf",
                    "status": "processing",
                },
                {
                    "id": "pdf-missing-01",
                    "url": "upload:deleted_paper.pdf",
                    "title": "Missing Local PDF",
                    "item_type": "pdf",
                    "original_filename": "deleted_paper.pdf",
                    "status": "processing",
                },
            ]

            recorded_updates = []

            def fake_update(item_id, **kwargs):
                recorded_updates.append((item_id, kwargs))
                return {"id": item_id, **kwargs}

            mock_process = AsyncMock()

            with (
                patch.object(main.queue_manager, "PDF_DIR", tmp_pdf_dir),
                patch.object(main.queue_manager, "load_queue", return_value=fake_queue),
                patch.object(main.queue_manager, "update_item", side_effect=fake_update),
                patch.object(main, "process_item_task", mock_process),
            ):
                result = main.recover_stuck_processing_items(delay_sec=0.0)
                assert result["requeued"] == ["web-stuck-01", "pdf-exists-01"], f"Unexpected requeued: {result}"
                assert result["failed"] == ["pdf-missing-01"], f"Unexpected failed: {result}"

                # Wait for scheduled recovery background task to finish
                if main._recovery_tasks:
                    await asyncio.gather(*list(main._recovery_tasks))

            called_ids = [call.kwargs.get("item_id") for call in mock_process.await_args_list]
            assert called_ids == ["web-stuck-01", "pdf-exists-01"], f"Unexpected process_item_task calls: {called_ids}"

            # Missing local PDF must be marked failed with clear error message
            assert len(recorded_updates) == 1, f"Expected 1 failed update, got {recorded_updates}"
            upd_id, upd_kwargs = recorded_updates[0]
            assert upd_id == "pdf-missing-01"
            assert upd_kwargs.get("status") == "failed"
            assert "ローカル保存済みPDFファイルが見つからないため" in (upd_kwargs.get("error_message") or "")

            # Also verify direct process_item_task safety guard for missing uploaded PDF
            direct_updates = []
            missing_item = {
                "id": "pdf-missing-02",
                "url": "upload:gone.pdf",
                "item_type": "pdf",
                "title": "Gone PDF",
                "audio_filename": "pdf-missing-02.mp3",
            }
            with (
                patch.object(main.queue_manager, "PDF_DIR", tmp_pdf_dir),
                patch.object(main.queue_manager, "get_item", return_value=missing_item),
                patch.object(main.queue_manager, "update_item", side_effect=lambda i, **kw: direct_updates.append((i, kw))),
                patch.object(main.requests, "get") as mock_req_get,
                patch.object(poc_pipeline, "rewrite_pdf_for_audio") as mock_rewrite,
            ):
                await main.process_item_task("pdf-missing-02")
                assert mock_req_get.call_count == 0, "requests.get must not be called for upload: URL"
                assert mock_rewrite.call_count == 0, "rewrite_pdf_for_audio must not be called when PDF is missing"
                failed_direct = [kw for _, kw in direct_updates if kw.get("status") == "failed"]
                assert len(failed_direct) == 1
                assert "ローカル保存済みPDFファイルが見つからないため" in (failed_direct[0].get("error_message") or "")

            # Verify lifespan triggers recover_stuck_processing_items on startup
            with (
                patch.object(main.queue_manager, "ensure_dirs"),
                patch.object(main.curator_engine, "ensure_dirs"),
                patch.object(main.queue_manager, "cleanup_listened_audio"),
                patch.object(main, "recover_stuck_processing_items", return_value={"requeued": [], "failed": []}) as mock_recover,
            ):
                async with main.lifespan(main.app):
                    assert mock_recover.call_count == 1

    asyncio.run(_run())
    print("[PASS] test_startup_recovery_for_stuck_processing_items")


def test_rewrite_content_max_chars_80000():
    assert poc_pipeline.MAX_REWRITE_CONTENT_CHARS == 80000

    captured_prompts = []

    def fake_openai_chat(prompt, **kwargs):
        captured_prompts.append(prompt)
        return "テスト媒体、『テスト記事』。本文の要約です。"

    # 1. 50,000-char long article must pass through completely (not clipped at old 25,000 limit)
    end_50k = "[[END_OF_50K_ARTICLE]]"
    content_50k = ("W" * (50000 - len(end_50k))) + end_50k
    with patch.object(poc_pipeline, "call_openai_chat", side_effect=fake_openai_chat):
        poc_pipeline.rewrite_for_audio("Long Article", content_50k, site_name="TestSite")
    assert len(captured_prompts) == 1
    assert end_50k in captured_prompts[0], "50,000-char article was unexpectedly truncated in rewrite_for_audio"

    # 2. 95,000-char article must be clipped cleanly at 80,000 chars
    keep_80k = "[[KEEP_AT_80K]]"
    drop_95k = "[[DROP_AT_95K]]"
    content_95k = (
        ("K" * (80000 - len(keep_80k)))
        + keep_80k
        + ("D" * (15000 - len(drop_95k)))
        + drop_95k
    )
    with patch.object(poc_pipeline, "call_openai_chat", side_effect=fake_openai_chat):
        poc_pipeline.rewrite_for_audio("Huge Article", content_95k, site_name="TestSite")
    assert len(captured_prompts) == 2
    assert keep_80k in captured_prompts[1], "Content within 80,000 chars should be preserved"
    assert drop_95k not in captured_prompts[1], "Content beyond 80,000 chars should be clipped"
    print("[PASS] test_rewrite_content_max_chars_80000")


def test_concurrent_mark_listened_and_offline_queue_assets():
    from concurrent.futures import ThreadPoolExecutor

    # 1. Verify concurrent mark_listened() calls across threads never lose updates
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        tmp_queue_file = tmp_path / "queue.json"
        tmp_pdf_dir = tmp_path / "pdfs"
        tmp_out_dir = tmp_path / "output"
        with (
            patch.object(main.queue_manager, "DATA_DIR", tmp_path),
            patch.object(main.queue_manager, "QUEUE_FILE", tmp_queue_file),
            patch.object(main.queue_manager, "PDF_DIR", tmp_pdf_dir),
            patch.object(main.queue_manager, "OUTPUT_DIR", tmp_out_dir),
        ):
            ids = []
            for i in range(12):
                item = main.queue_manager.add_item(url=f"https://example.com/a-{i}", title=f"Article {i}")
                main.queue_manager.update_item(item["id"], status="ready")
                ids.append(item["id"])

            with ThreadPoolExecutor(max_workers=6) as ex:
                results = list(ex.map(main.queue_manager.mark_listened, ids))
            assert all(results), f"Expected all mark_listened calls to succeed, got {results}"
            active = main.queue_manager.get_active_queue()
            listened = main.queue_manager.get_listened_queue()
            assert len(active) == 0, f"Expected 0 unread items after concurrent mark_listened, got {len(active)}"
            assert len(listened) == 12, f"Expected 12 listened items, got {len(listened)}"

    # 2. Verify PWA v17 cache bump, persistent pending-listened queue, baked chime cleanup & background playback markers
    app_js = (BASE_DIR / "static" / "js" / "app.js").read_text(encoding="utf-8")
    sw_js = (BASE_DIR / "static" / "sw.js").read_text(encoding="utf-8")
    index_html = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")

    assert "readout_pending_listened_ids" in app_js
    assert "flushPendingListened" in app_js
    assert "keepalive: true" in app_js
    assert "credentials: 'same-origin'" in app_js
    assert "const CACHE_NAME = 'readout-v17';" in app_js
    assert "caches.open(CACHE_NAME)" in app_js
    assert "syncMediaSessionPlaybackState" in app_js
    assert "syncMediaSessionPositionState" in app_js
    assert "setMediaSessionActionHandlerSafe('seekto'" in app_js
    assert "precacheUpcomingAudio" in app_js
    assert "scheduleStallRecovery" in app_js
    assert "syncPlaybackUIWithAudio" in app_js
    assert "fromBackgroundTransition" in app_js
    assert "playTransitionChimeThenTrack" not in app_js
    assert "isPlayingTransitionChime" not in app_js
    assert "TRANSITION_CHIME_URL" not in app_js
    assert "const CACHE_NAME = 'readout-v17';" in sw_js
    assert "style.css?v=17" in index_html
    assert "app.js?v=17" in index_html
    print("[PASS] test_concurrent_mark_listened_and_offline_queue_assets")


def test_prepend_transition_chime_to_mp3():
    import json
    import shutil
    import subprocess

    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    ffprobe_bin = shutil.which("ffprobe") or "ffprobe"
    chime_path = poc_pipeline.TRANSITION_CHIME_PATH
    assert chime_path.exists(), f"Missing transition chime: {chime_path}"

    def _probe(path: Path) -> dict:
        res = subprocess.run(
            [
                ffprobe_bin,
                "-v", "error",
                "-show_entries", "format=duration,bit_rate:stream=codec_name,sample_rate,channels,channel_layout",
                "-of", "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(res.stdout)

    chime_info = _probe(chime_path)
    chime_dur = float(chime_info["format"]["duration"])
    gap_ms = poc_pipeline.TRANSITION_CHIME_GAP_MS
    gap_sec = gap_ms / 1000.0

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)

        # Case 1: Normal 44.1kHz mono 192k dummy narration (AivisSpeech format)
        body_44k = tmp_path / "body_44k.mp3"
        subprocess.run(
            [
                ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=2.0",
                "-ar", "44100", "-ac", "1", "-b:a", "192k",
                str(body_44k),
            ],
            check=True,
        )
        body_44k_dur = float(_probe(body_44k)["format"]["duration"])
        ok = poc_pipeline.prepend_transition_chime_to_mp3(body_44k, chime_path=chime_path, gap_ms=gap_ms)
        assert ok is True, "Expected prepend_transition_chime_to_mp3 to return True for 44.1kHz MP3"
        merged_info = _probe(body_44k)
        merged_dur = float(merged_info["format"]["duration"])
        expected_dur = chime_dur + gap_sec + body_44k_dur
        assert abs(merged_dur - expected_dur) < 0.15, f"Duration mismatch: got {merged_dur:.3f}s, expected {expected_dur:.3f}s"
        assert int(merged_info["streams"][0]["sample_rate"]) == 44100
        assert int(merged_info["streams"][0]["channels"]) == 1
        assert MP3(str(body_44k)).info.length > 2.5

        # Case 2: Different sample rate (24kHz mono 48k, Edge-TTS style)
        body_24k = tmp_path / "body_24k.mp3"
        subprocess.run(
            [
                ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "sine=frequency=523.25:duration=1.5",
                "-ar", "24000", "-ac", "1", "-b:a", "48k",
                str(body_24k),
            ],
            check=True,
        )
        body_24k_dur = float(_probe(body_24k)["format"]["duration"])
        ok24 = poc_pipeline.prepend_transition_chime_to_mp3(body_24k, chime_path=chime_path, gap_ms=gap_ms)
        assert ok24 is True, "Expected prepend_transition_chime_to_mp3 to return True for 24kHz MP3"
        merged_24k = _probe(body_24k)
        merged_24k_dur = float(merged_24k["format"]["duration"])
        expected_24k = chime_dur + gap_sec + body_24k_dur
        assert abs(merged_24k_dur - expected_24k) < 0.15, f"24kHz duration mismatch: got {merged_24k_dur:.3f}s, expected {expected_24k:.3f}s"
        assert int(merged_24k["streams"][0]["sample_rate"]) == 24000
        assert int(merged_24k["streams"][0]["channels"]) == 1

        # Case 3: Missing chime file -> safe fallback (returns False, original untouched)
        body_missing = tmp_path / "body_missing.mp3"
        subprocess.run(
            [
                ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "sine=frequency=330:duration=1.0",
                "-ar", "44100", "-ac", "1", "-b:a", "192k",
                str(body_missing),
            ],
            check=True,
        )
        orig_bytes = body_missing.read_bytes()
        ok_missing = poc_pipeline.prepend_transition_chime_to_mp3(
            body_missing, chime_path=tmp_path / "nonexistent_chime.mp3", gap_ms=gap_ms
        )
        assert ok_missing is False, "Expected False when chime file is missing"
        assert body_missing.read_bytes() == orig_bytes, "Original MP3 must remain intact on missing chime"

        # Case 4: Corrupted chime file -> safe fallback (returns False, original untouched, no leftover tmp)
        bad_chime = tmp_path / "bad_chime.mp3"
        bad_chime.write_bytes(b"not a valid mp3 file content")
        ok_bad = poc_pipeline.prepend_transition_chime_to_mp3(body_missing, chime_path=bad_chime, gap_ms=gap_ms)
        assert ok_bad is False, "Expected False when chime file is corrupted"
        assert body_missing.read_bytes() == orig_bytes, "Original MP3 must remain intact on corrupted chime"
        leftover_tmps = list(tmp_path.glob("*_chime_tmp_*"))
        assert not leftover_tmps, f"Temp files were not cleaned up: {leftover_tmps}"

    print(
        f"[PASS] test_prepend_transition_chime_to_mp3 "
        f"(chime={chime_dur:.3f}s, gap={gap_sec:.3f}s, 44.1k={merged_dur:.3f}s/{expected_dur:.3f}s, "
        f"24k={merged_24k_dur:.3f}s/{expected_24k:.3f}s)"
    )


if __name__ == "__main__":
    test_int_to_kanji()
    test_normalize_numbers_for_tts()
    test_normalize_jubun_and_tenths_fraction_for_tts()
    test_published_date_extraction_and_injection()
    test_transition_chime_asset()
    test_validate_pdf_bytes()
    test_pdf_guard_skips_gemini_and_marks_failed()
    test_startup_recovery_for_stuck_processing_items()
    test_rewrite_content_max_chars_80000()
    test_concurrent_mark_listened_and_offline_queue_assets()
    test_prepend_transition_chime_to_mp3()
    print("\nALL READOUT IMPROVEMENT UNIT TESTS PASSED!")
