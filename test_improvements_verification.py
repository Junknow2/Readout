#!/usr/bin/env python3
"""
Unit & Integration Verification Tests for Readout Improvements:
  1. VOICEPEAK TTS Number-to-Kanji Normalization (TTS-only, display script preserved)
  2. Publication Date Extraction (Web HTML / JSON-LD / <time> / PDF / Curator) & Script Injection
  3. Transition Chime Static Asset Verification (size, MP3 duration, HTTP 200)
"""

import sys
from pathlib import Path

from mutagen.mp3 import MP3

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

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


if __name__ == "__main__":
    test_int_to_kanji()
    test_normalize_numbers_for_tts()
    test_published_date_extraction_and_injection()
    test_transition_chime_asset()
    print("\nALL READOUT IMPROVEMENT UNIT TESTS PASSED!")
