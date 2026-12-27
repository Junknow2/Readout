#!/usr/bin/env python3
"""
Readout - Minimal PoC Pipeline
Step 1: URL Content Extraction (trafilatura + multipage crawler)
Step 2: Ear-friendly Rewriting & Translation (OpenAI gpt-6-luna primary for text, Gemini 3.8 Flash for PDF)
Step 3: High-Quality Audio Synthesis (AivisSpeech primary, VOICEPEAK -> Edge-TTS Fallback)
"""

import os
import sys
import time
import json
import re
import argparse
import asyncio
import shutil
import subprocess
import tempfile
import threading
import warnings
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin, urlparse

warnings.filterwarnings("ignore", category=Warning)
from dotenv import load_dotenv
import trafilatura
from trafilatura.settings import use_config
import lxml.html
import requests
from google import genai
from google.genai import types
import edge_tts

import ssrf_guard
import usage_tracker

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Load environment variables:
# Priority: Readout/.env -> C:\Users\Jun\Documents\Dev\.env -> LifeLog/.env
BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
DEV_ENV_PATH = BASE_DIR.parent / ".env"
LIFELOG_ENV_PATH = BASE_DIR.parent / "LifeLog" / ".env"

for _env_file in (ENV_PATH, DEV_ENV_PATH, LIFELOG_ENV_PATH):
    if _env_file.exists():
        load_dotenv(_env_file, override=False)

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

OPENAI_CHAT_COMPLETIONS_URL = "https://api.openai.com/v1/chat/completions"
OPENAI_MAX_RETRIES = 3
OPENAI_RETRY_BACKOFFS = (1.5, 4.0)
OPENAI_RETRY_AFTER_CAP_SEC = 15.0
OPENAI_EMPTY_RETRY_MIN_TOKENS = 8192
OPENAI_EMPTY_RETRY_MAX_TOKENS = 16384
DEFAULT_TEXT_MODEL = "gpt-6-luna"
TEXT_FALLBACK_GEMINI_MODELS = ["gemini-3.5-flash-lite", "gemini-3.5-flash"]
GEMINI_FLASH_LITE_MIN_THINKING_BUDGET = 256
DEFAULT_PDF_MODEL = "gemini-3.8-flash"
DEFAULT_MODEL = DEFAULT_TEXT_MODEL
FALLBACK_MODELS = ["gemini-3.5-flash", "gemini-3.5-flash-lite"]
VOICEPEAK_PATH = Path(os.getenv("VOICEPEAK_PATH", r"C:\Program Files\VOICEPEAK\voicepeak.exe"))
DEFAULT_VOICE = "Japanese Female 2"  # VOICEPEAK narrator
DEFAULT_TTS_ENGINE = os.getenv("TTS_ENGINE", "aivisspeech").strip().lower() or "aivisspeech"  # "aivisspeech", "voicepeak", or "edge_tts"
AIVISSPEECH_URL = os.getenv("AIVISSPEECH_URL", "http://127.0.0.1:10101").rstrip("/")
AIVISSPEECH_SPEAKER_ID = int(os.getenv("AIVISSPEECH_SPEAKER_ID", "497929760"))  # morioki・ノーマル
AIVISSPEECH_SPEED_SCALE = float(os.getenv("AIVISSPEECH_SPEED_SCALE", "1.08"))
AIVISSPEECH_INTONATION_SCALE = float(os.getenv("AIVISSPEECH_INTONATION_SCALE", "1.0"))
AIVISSPEECH_TEMPO_DYNAMICS_SCALE = float(os.getenv("AIVISSPEECH_TEMPO_DYNAMICS_SCALE", "0.69"))
AIVISSPEECH_PITCH_SCALE = float(os.getenv("AIVISSPEECH_PITCH_SCALE", "-0.06"))
FALLBACK_EDGE_VOICE = "ja-JP-NanamiNeural"  # Fallback voice when using Edge-TTS
DEFAULT_TEST_URL = "https://github.blog/news-insights/product-news/github-copilot-enterprise-is-now-generally-available/"
MAX_REWRITE_CONTENT_CHARS = 80000

PODCAST_REWRITE_PROMPT = """\
あなたは歩行中や移動中に耳で聴いてインプットするための「音声ナレーション原稿」の専属プロライターです。

以下の記事コンテンツを、耳で聴くだけでスッと情景やロジックが頭に入ってくる「自然で無駄のない日本語ナレーション」にリライトしてください。

【重要なリライト要件】
1. **冒頭・結びの無駄な挨拶の完全排除**:
   - 「こんにちは」「〇〇の時間です」「今日も良い一日を」「良いランを」といったラジオ風・ポッドキャスト風の前置き挨拶や結びの掛け声は【一切出力しないでください】。
   - 冒頭は必ず「{site_name}、『{title}』。」というシンプルな宣言から始めて、即座に本文の解説へ入ってください。
   - 結びも応援や挨拶は入れず、記事のまとめ・結論で潔く終了してください。
2. **耳心地の良さとリズム感**:
   - 1文を短くし、テンポよく心地よい話し言葉（「です・ます」調）で執筆してください。
   - 移動中や環境音の中でも理解できるよう、複雑な複文や難解な漢語は避け、平易な表現に言い換えてください。
3. **翻訳・口語化と自然な日本語表記**:
   - 英語記事の場合は直訳を排し、自然な日本語のナレーションとして表現してください。
   - 専門用語が出るときは、簡単な補足や例えを交えて耳で理解できるようにしてください。
   - 一般的な英単語・英字略語・固有名詞（AI、API、GDP、SaaS、ROI、KPI、MIT など）や英語の媒体名・企業名・人名は、無理にカタカナ化せず、日本語の文章として自然な表記（そのままの英語・略語表記や一般的に定着した表記）で書いてください。
   - **年号・数値は `2024年`・`149ページ`・`30%` のように半角アラビア数字で表記し、`二〇二四年`・`一九九八年` のような漢数字表記は使わないでください**（音声合成時に自動で自然な読みへ変換されます）。
4. **ノイズの完全除去**:
   - URL、目次、参考文献、コードブロック、複雑な表、注釈番号などは完全に除外してください。
   - Markdownの見出し記号（# や ##）、箇条書き記号（* や - や ・）、アスタリスク、波線、絵文字は一切出力しないでください。音声合成エンジンが記号をそのまま読んでしまうのを防ぐため、句読点（「、」「。」）や疑問符・感嘆符のみを用いたプレーンテキストにしてください。
5. **複数ページ・連載記事の自然な統合**:
   - 元記事が「ページ2」「続き」や複数回に分割されている場合でも、1本の一貫したストーリー・解説としてスムーズに繋げてください。「次のページに移ります」「ページ2では」といった不自然なメタ言及は避け、「続いて、後半では」「さらに別の側面として」のように自然なナレーションの展開としてまとめてください。
6. **元記事への忠実性と落ち着いたトーン（厳守）**:
   - 元記事に書かれている内容（問い・主張・根拠・データ・具体例・結論）のみを忠実に伝え、元記事にない AI 独自の解釈・意見・反論・教訓・当たり前の補足は一切追記しないでください。
   - 「ここで革新的なことは」「画期的な」「パラダイムシフト」「驚くべきことに」「劇的な」「ゲームチェンジャー」「衝撃的な」などの大げさな誇張・煽り表現は禁止し、元記事の論調を尊重した落ち着いた語り口にしてください。
7. **構成**:
   - 冒頭: 「{site_name}、『{title}』。」から即座に本文の核心・背景へ導入。
   - 本文: 元記事の要点・根拠・具体例を分かりやすくロジカルに翻訳・口語化。
   - 結び: 元記事の要点・結論の要約でシンプルに終了。

【媒体名】
{site_name}

【元記事タイトル】
{title}

【元記事本文】
{content}
"""

PDF_REWRITE_PROMPT = """\
あなたは歩行中やランニング中、移動中に耳で聴いてインプットするための「音声ナレーション原稿」の専属プロライターです。

添付されたPDFドキュメント（学術論文、技術レポート、調査資料、スライド、白書など）を精読し、耳で聴くだけでスッと情景や論理展開が頭に入ってくる「自然で無駄のない日本語ナレーション原稿」を作成してください。

【重要なリライト要件】
1. **タイトルの特定と構成**:
   - ドキュメント全体から最も適切で簡潔なタイトル（原題、論文名、または日本語訳タイトル）を特定してください。
   - 出力の1行目は必ず「TITLE: {特定したタイトル}」としてください。
   - 2行目以降のナレーション原稿（本文）は、必ず「{特定したタイトル}についての解説。」というシンプルな宣言から始めて、即座に本文の解説に入ってください。
2. **冒頭・結びの無駄な挨拶の完全排除**:
   - 「こんにちは」「〇〇の時間です」「今日も良い一日を」「リスナーの皆さん」といったラジオ風・ポッドキャスト風の前置き挨拶や結びの掛け声は【一切出力しないでください】。
   - 結びも応援や挨拶は入れず、ドキュメントの核心・結論のまとめで潔く終了してください。
3. **ノイズの完全無視・除外**:
   - 脚注（Footnotes）、ヘッダー、フッター、ページ番号、図表番号や細かな注記、参考文献リスト（References / Bibliography）、謝辞（Acknowledgements）などは【完全に無視・除外】してください。
   - Markdownの見出し記号（# や ##）、箇条書き記号（* や - や ・）、アスタリスク、波線、絵文字は一切出力しないでください。音声合成エンジンが記号をそのまま読んでしまうのを防ぐため、句読点（「、」「。」）や疑問符・感嘆符のみを用いたプレーンテキストにしてください。
4. **構造・2段組のシームレス結合**:
   - 2段組（2-column layout）やページ跨ぎの文章を、文脈や論理の途切れがないようにシームレスに結合して読んでください。
   - 複雑な数式や図表の数値羅列は避け、その意味や導かれる結論を言葉で分かりやすく噛み砕いて説明してください。
5. **耳心地の良さ・翻訳・自然な日本語表記**:
   - 英文・和文問わず、耳で聴きやすい自然な日本語ナレーション（「です・ます」調）にリライトしてください（英語論文等の場合は自然な日本語翻訳）。
   - 1文を短くし、テンポよく心地よい話し言葉にしてください。難解な専門用語が出るときは平易な補足や言い換えを交えてください。
   - 一般的な英単語・英字略語・固有名詞（AI、API、GDP、SaaS、ROI、KPI、MIT など）や英語の媒体名・企業名・人名は、無理にカタカナ化せず、日本語の文章として自然な表記（そのままの英語・略語表記や一般的に定着した表記）で書いてください。
   - **年号・数値は `2024年`・`149ページ`・`30%` のように半角アラビア数字で表記し、`二〇二四年`・`一九九八年` のような漢数字表記は使わないでください**（音声合成時に自動で自然な読みへ変換されます）。
6. **元資料への忠実性と落ち着いたトーン（厳守）**:
   - ドキュメントに記載されている内容（問い・手法・主張・根拠・データ・結論）のみを忠実に伝え、資料にない AI 独自の解釈・意見・反論・教訓は一切追記しないでください。
   - 「ここで革新的なことは」「画期的な」「パラダイムシフト」「驚くべきことに」「劇的な」「ゲームチェンジャー」「衝撃的な」などの大げさな誇張・煽り表現は禁止し、資料の論調を尊重した落ち着いた語り口にしてください。

【出力形式】
TITLE: {特定したタイトル}
{特定したタイトル}についての解説。{ここから本文のナレーション原稿...}
"""

def sanitize_script_for_tts(text: str) -> str:
    """Strip markdown markers/symbols and normalize whitespace for clean TTS input (preserves English acronyms)."""
    text = re.sub(r'[*_#`~]', '', text or '')
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


# --- VOICEPEAK-only TTS Preprocessing (Acronym Katakanization & Number-to-Kanji; display script stays natural) ---

# Safety-net katakana pronunciation map for common English acronyms / terms (VOICEPEAK fallback only)
TTS_ACRONYM_KATAKANA_MAP: dict[str, str] = {
    "ESOMAR": "エソマー",
    "RIETI": "リエティ",
    "PANAS": "パナス",
    "NBER": "エヌビーイーアール",
    "OECD": "オーイーシーディー",
    "SDGs": "エスディージーズ",
    "SaaS": "サース",
    "P&G": "ピーアンドジー",
    "R&D": "アールアンドディー",
    "M&A": "エムアンドエー",
    "B2B": "ビートゥービー",
    "B2C": "ビートゥーシー",
    "IoT": "アイオーティー",
    "AI": "エーアイ",
    "ROI": "アールオーアイ",
    "KPI": "ケーピーアイ",
    "CEO": "シーイーオー",
    "CFO": "シーエフオー",
    "CTO": "シーティーオー",
    "CMO": "シーエムオー",
    "COO": "シーオーオー",
    "DX": "ディーエックス",
    "IT": "アイティー",
    "HR": "エイチアール",
    "PR": "ピーアール",
    "API": "エーピーアイ",
    "PDF": "ピーディーエフ",
    "URL": "ユーアールエル",
    "LLM": "エルエルエム",
    "MBA": "エムビーエー",
    "GDP": "ジーディーピー",
    "HBR": "エイチビーアール",
    "MIT": "エムアイティー",
    "ESG": "イーエスジー",
    "SNS": "エスエヌエス",
    "SEO": "エスイーオー",
    "OKR": "オーケーアール",
    "NPS": "エヌピーエス",
    "CRM": "シーアールエム",
    "ERP": "イーアールピー",
    "IPO": "アイピーオー",
    "UI": "ユーアイ",
    "UX": "ユーエックス",
    "EC": "イーシー",
    "VR": "ブイアール",
    "AR": "エーアール",
}

_TTS_ACRONYM_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])"), reading)
    for term, reading in sorted(TTS_ACRONYM_KATAKANA_MAP.items(), key=lambda kv: -len(kv[0]))
]


def katakanize_english_for_voicepeak(text: str) -> str:
    """Apply safety-net katakana conversion for common English acronyms (VOICEPEAK-only)."""
    result = text or ""
    for pattern, reading in _TTS_ACRONYM_PATTERNS:
        result = pattern.sub(reading, result)
    return result


# --- VOICEPEAK TTS Number-to-Kanji Normalization (TTS-only; display script stays Arabic) ---

_KANJI_DIGITS = ("", "一", "二", "三", "四", "五", "六", "七", "八", "九")
_KANJI_DECIMAL_DIGITS = ("ゼロ", "一", "二", "三", "四", "五", "六", "七", "八", "九")
_KANJI_SMALL_UNITS = ("", "十", "百", "千")
_KANJI_LARGE_UNITS = ("", "万", "億", "兆", "京")


def _four_digits_to_kanji(num: int) -> str:
    """Convert integer 1..9999 to Japanese kanji (e.g. 2024 -> 二千二十四, 1500 -> 千五百, 100 -> 百, 10 -> 十)."""
    parts: list[str] = []
    for pos in range(3, -1, -1):
        unit_val = 10 ** pos
        digit = (num // unit_val) % 10
        if digit == 0:
            continue
        if digit == 1 and pos > 0:
            parts.append(_KANJI_SMALL_UNITS[pos])
        else:
            parts.append(_KANJI_DIGITS[digit] + _KANJI_SMALL_UNITS[pos])
    return "".join(parts)


def int_to_kanji(n: int) -> str:
    """
    Convert a non-negative (or negative) integer up to 京 (10^16 - 1) into natural Japanese kanji.
    Examples:
      0 -> 零, 10 -> 十, 12 -> 十二, 29 -> 二十九, 100 -> 百,
      1500 -> 千五百, 2024 -> 二千二十四, 3000 -> 三千, 10000 -> 一万
    """
    if not isinstance(n, int) or isinstance(n, bool):
        raise TypeError("int_to_kanji expects an integer")
    if n < 0:
        return "マイナス" + int_to_kanji(-n)
    if n == 0:
        return "零"
    if n >= 10 ** 20:
        return str(n)

    groups: list[str] = []
    remaining = n
    group_idx = 0
    while remaining > 0:
        chunk = remaining % 10000
        if chunk > 0:
            chunk_str = _four_digits_to_kanji(chunk)
            groups.append(chunk_str + _KANJI_LARGE_UNITS[group_idx])
        remaining //= 10000
        group_idx += 1
    return "".join(reversed(groups))


_KANJI_DIGIT_TO_INT = {
    "〇": 0,
    "零": 0,
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

# Idioms / four-character compounds composed of kanji digits that must never be converted
_KANJI_POSITIONAL_EXCLUSIONS = frozenset({
    "三三五五",
    "七五三",
})

# Positional (non-place-valued) kanji numerals (e.g. 二〇二四年 -> 二千二十四年, 一四九ページ -> 百四十九ページ):
# - Leading digit must be 一-九 (guards placeholders like 〇〇/〇〇〇 and leading-zero codes like 〇一二〇)
# - 2-digit sequences match only when the second digit is 〇/零 (guards 二三日, 四五人, 一二を争う, 九九)
# - 3+ digit sequences match [一-九][〇零一-九]{2,}
# - Strict boundary guards prevent breaking already place-valued kanji numerals (二千二十四, 第二十八巻, 三十五)
_TTS_KANJI_POSITIONAL_RE = re.compile(
    r"(?<![十百千万億兆京〇零一二三四五六七八九])"
    r"(?P<knum>[一二三四五六七八九](?:[〇零]|[〇零一二三四五六七八九]{2,}))"
    r"(?![十百千万億兆京〇零一二三四五六七八九])"
)

_FULLWIDTH_NUM_TRANS = str.maketrans("０１２３４５６７８９，．", "0123456789,.")

# --- Step 0: TTS-only "十分 (じゅうぶん / じゅっぷん)" & "1/10 (じゅうぶんの〜)" disambiguation ---
# Runs BEFORE positional kanji & Arabic numeral conversion so Arabic "10分" is never misread as "じゅうぶん".

_TTS_JUBUN_PROTECT_RE = re.compile(
    r"(https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+"
    r"|[A-Za-z][A-Za-z0-9._-]*\d[A-Za-z0-9._-]*"
    r"|[0-9０-９]+[.．][0-9０-９]+[.．][0-9０-９]+(?:[.．][0-9０-９]+)*)"
)

_TTS_JUBUN_COMPOUND_RE = re.compile(
    r"(?P<fujubun>不十分)"
    r"|(?<![一二三四五六七八九〇零十百千万億兆時0-9０-９])"
    r"(?P<junibun>十二分)"
    r"(?!(?:間|前|後|ほど|程度|ぐらい|くらい|以内|弱|強))"
)

_TTS_JUBUN_FRACTION_NO_RE = re.compile(
    r"(?<![0-9０-９一二三四五六七八九〇零十百千万億兆])"
    r"(?:10|１０|十)分の"
    r"(?:(?P<digit>[1-9１-９])(?![0-9０-９.．%％]))?"
)

_TTS_JUBUN_SLASH_FRACTION_RE = re.compile(
    r"(?<![/／0-9０-９A-Za-zＡ-Ｚａ-ｚ])"
    r"(?P<num>[1-9１-９])[/／](?:10|１０)"
    r"(?![/／0-9０-９A-Za-zＡ-Ｚａ-ｚ日(（])"
)

_TTS_JUBUN_ENOUGH_RE = re.compile(
    r"(?<![一二三四五六七八九〇零時0-9０-９])"
    r"十分"
    r"(?!(?:間|前|後|ほど|程度|ぐらい|くらい|以内|弱|強))"
)


def _normalize_jubun_segment(seg: str) -> str:
    """Normalize 十分 / 10分の〜 / x/10 readings on a non-URL, non-alnum text segment."""
    if not seg:
        return seg

    # 1. Explicit compounds first (不十分 -> ふじゅうぶん, 十二分 -> じゅうにぶん)
    def _rep_compound(m: re.Match) -> str:
        if m.group("fujubun"):
            return "ふじゅうぶん"
        return "じゅうにぶん"

    seg = _TTS_JUBUN_COMPOUND_RE.sub(_rep_compound, seg)

    # 2. Fractions: 10分の〜 / １０分の〜 / 十分の〜 -> じゅうぶんの(一〜九)
    def _rep_fraction_no(m: re.Match) -> str:
        d = m.group("digit")
        if d:
            idx = int(d.translate(_FULLWIDTH_NUM_TRANS))
            return f"じゅうぶんの{_KANJI_DIGITS[idx]}"
        return "じゅうぶんの"

    seg = _TTS_JUBUN_FRACTION_NO_RE.sub(_rep_fraction_no, seg)

    # 3. Slash fractions: 1/10..9/10 (incl. fullwidth) -> じゅうぶんの一..九 (dates/URLs guarded)
    def _rep_slash_fraction(m: re.Match) -> str:
        idx = int(m.group("num").translate(_FULLWIDTH_NUM_TRANS))
        return f"じゅうぶんの{_KANJI_DIGITS[idx]}"

    seg = _TTS_JUBUN_SLASH_FRACTION_RE.sub(_rep_slash_fraction, seg)

    # 4. Remaining kanji 十分 meaning "enough" -> じゅうぶん (time expressions guarded)
    seg = _TTS_JUBUN_ENOUGH_RE.sub("じゅうぶん", seg)
    return seg


def normalize_jubun_for_tts(text: str) -> str:
    """
    TTS-only disambiguation for 「十分 (じゅうぶん vs じゅっぷん)」 and tenths fractions
    (「10分の1 / 十分の一 / 1/10」 -> 「じゅうぶんの一」), preserving URLs, alnum codes,
    semver strings, dates, and time expressions.
    """
    if not text:
        return text
    parts = _TTS_JUBUN_PROTECT_RE.split(text)
    for i in range(0, len(parts), 2):
        parts[i] = _normalize_jubun_segment(parts[i])
    return "".join(parts)

# Single-pass tokenizer that preserves URLs, Latin model/version identifiers (GPT-4o, v15, HTTP200, MP3, iOS18),
# and multi-dot semver strings (1.2.3), while matching ASCII & fullwidth comma-formatted numbers,
# decimals, percentages, and integers.
_TTS_NUMBER_TOKEN_RE = re.compile(
    r"(?P<url>https?://\S+)"
    r"|(?P<alnum>[A-Za-z][A-Za-z0-9._-]*\d[A-Za-z0-9._-]*)"
    r"|(?P<semver>[0-9０-９]+[.．][0-9０-９]+[.．][0-9０-９]+(?:[.．][0-9０-９]+)*)"
    r"|(?<![A-Za-z0-9０-９.,．，])"
    r"(?P<num>[0-9０-９]{1,3}(?:[,，][0-9０-９]{3})+|[0-9０-９]+)"
    r"(?:[.．](?P<dec>[0-9０-９]+))?"
    r"(?P<pct>[%％])?"
    r"(?![A-Za-z0-9０-９])"
    r"(?![.,．，][0-9０-９])"
)


def normalize_numbers_for_tts(text: str) -> str:
    """
    Normalize 「十分」/tenths-fraction readings, positional kanji numerals, and ASCII/fullwidth
    Arabic numerals into natural Japanese readings for VOICEPEAK TTS input.
    Intended for TTS synthesis ONLY — never mutate the stored display script.
    """
    if not text:
        return text

    # Step 0: Disambiguate 「十分 (enough)」 & tenths fractions (10分の〜 / 十分の〜 / x/10)
    # before numeral conversion so Arabic 「10分」 etc. are never misconverted to 「じゅうぶん」.
    pre_normalized = normalize_jubun_for_tts(text)

    # Step 1: Convert positional (non-place-valued) kanji numerals first so decimal digits
    # generated in Step 2 (e.g. 3.1415 -> 三てん一四一五) are never re-parsed as integers.
    def _replace_kanji(match: re.Match) -> str:
        token = match.group("knum")
        if token in _KANJI_POSITIONAL_EXCLUSIONS:
            return token
        if token == "三三九" and match.end() < len(pre_normalized) and pre_normalized[match.end()] == "度":
            return token
        val = 0
        for ch in token:
            val = val * 10 + _KANJI_DIGIT_TO_INT[ch]
        if val >= 10 ** 16:
            return token
        return int_to_kanji(val)

    normalized = _TTS_KANJI_POSITIONAL_RE.sub(_replace_kanji, pre_normalized)

    # Step 2: Convert ASCII and fullwidth Arabic numerals (integers, decimals, percentages)
    def _replace(match: re.Match) -> str:
        if match.group("url") or match.group("alnum") or match.group("semver"):
            return match.group(0)

        raw_num = match.group("num").translate(_FULLWIDTH_NUM_TRANS)
        raw_dec = match.group("dec")
        dec_part = raw_dec.translate(_FULLWIDTH_NUM_TRANS) if raw_dec is not None else None
        pct = match.group("pct")
        digits = raw_num.replace(",", "")

        # Preserve leading-zero numeric codes (e.g. 0120, 007) when not a decimal like 0.5
        if len(digits) > 1 and digits.startswith("0") and dec_part is None and pct is None:
            return match.group(0)

        val = int(digits)
        if val >= 10 ** 16:
            return match.group(0)

        # Decimal number (e.g. 3.14 -> 三てん一四, 12.5% -> 十二てん五パーセント, 0.5 -> ゼロてん五)
        if dec_part is not None:
            int_str = "ゼロ" if val == 0 else int_to_kanji(val)
            dec_str = "".join(_KANJI_DECIMAL_DIGITS[int(ch)] for ch in dec_part)
            suffix = "パーセント" if pct else ""
            return f"{int_str}てん{dec_str}{suffix}"

        # Percentage (e.g. 30% -> 三十パーセント, 5% -> 五パーセント, 0% -> ゼロパーセント)
        if pct:
            int_str = "ゼロ" if val == 0 else int_to_kanji(val)
            return f"{int_str}パーセント"

        # Standalone integer: convert 2+ digit integers (10..), leave single-digit numbers natural (e.g. 3年)
        if len(digits) >= 2:
            return int_to_kanji(val)

        return match.group(0)

    return _TTS_NUMBER_TOKEN_RE.sub(_replace, normalized)


# --- Publication Date Extraction, Normalization & Narration Script Integration ---

_VALID_PUB_YEAR_MIN = 1990
_VALID_PUB_YEAR_MAX = 2100


def _validate_ymd(year: int, month: int, day: Optional[int] = None) -> Optional[str]:
    if not (_VALID_PUB_YEAR_MIN <= year <= _VALID_PUB_YEAR_MAX):
        return None
    if not (1 <= month <= 12):
        return None
    if day is not None:
        try:
            datetime(year, month, day)
        except ValueError:
            return None
        return f"{year:04d}-{month:02d}-{day:02d}"
    return f"{year:04d}-{month:02d}"


def normalize_published_date(raw_date: Optional[str]) -> Optional[str]:
    """
    Normalize a raw publication date string into 'YYYY-MM-DD' or 'YYYY-MM'.
    Returns None if missing, unparseable, or unreliable (e.g. year-only or placeholder text).
    """
    if not raw_date:
        return None
    s = str(raw_date).strip()
    if not s or s in ("記載なし", "不明", "unknown", "None", "null"):
        return None

    # 1. PDF Date format: D:YYYYMMDDHHmmSS... or D:YYYYMM
    m_pdf = re.match(r"^D:(\d{4})(\d{2})(\d{2})?", s)
    if m_pdf:
        y, mo = int(m_pdf.group(1)), int(m_pdf.group(2))
        d = int(m_pdf.group(3)) if m_pdf.group(3) else None
        return _validate_ymd(y, mo, d)

    # 2. ISO / slash / dot full date: YYYY-MM-DD, YYYY/M/D, YYYY.M.D (with optional time)
    m_ymd = re.search(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", s)
    if m_ymd:
        res = _validate_ymd(int(m_ymd.group(1)), int(m_ymd.group(2)), int(m_ymd.group(3)))
        if res:
            return res

    # 3. Japanese date: YYYY年M月D日 or YYYY年M月
    m_ja = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月(?:\s*(\d{1,2})\s*日)?", s)
    if m_ja:
        d = int(m_ja.group(3)) if m_ja.group(3) else None
        res = _validate_ymd(int(m_ja.group(1)), int(m_ja.group(2)), d)
        if res:
            return res

    # 4. Year-Month only: YYYY-MM or YYYY/MM
    m_ym = re.fullmatch(r"(\d{4})[-/.](\d{1,2})", s)
    if m_ym:
        res = _validate_ymd(int(m_ym.group(1)), int(m_ym.group(2)), None)
        if res:
            return res

    # 5. RFC 2822 / HTTP date (e.g. "Fri, 29 Nov 2024 10:00:00 GMT")
    try:
        dt = parsedate_to_datetime(s)
        if dt:
            return _validate_ymd(dt.year, dt.month, dt.day)
    except Exception:
        pass

    # 6. Common English date formats ("November 29, 2024", "Nov 29, 2024", "29 Nov 2024", "November 2024")
    for fmt, has_day in (
        ("%B %d, %Y", True),
        ("%b %d, %Y", True),
        ("%d %B %Y", True),
        ("%d %b %Y", True),
        ("%B %Y", False),
        ("%b %Y", False),
    ):
        try:
            dt = datetime.strptime(s, fmt)
            return _validate_ymd(dt.year, dt.month, dt.day if has_day else None)
        except ValueError:
            continue

    return None


def format_published_date_ja(published_at: Optional[str]) -> Optional[str]:
    """
    Format a normalized published_at ('YYYY-MM-DD' or 'YYYY-MM') as a concise Japanese narration sentence:
      - '2026-11-29' -> '2026年11月29日の記事です。'
      - '2026-11'    -> '2026年11月の記事です。'
      - None/invalid -> None
    """
    norm = normalize_published_date(published_at)
    if not norm:
        return None
    parts = norm.split("-")
    year = int(parts[0])
    month = int(parts[1])
    if len(parts) == 3:
        day = int(parts[2])
        return f"{year}年{month}月{day}日の記事です。"
    return f"{year}年{month}月の記事です。"


def inject_published_date_into_script(script_text: str, published_at: Optional[str]) -> str:
    """
    Insert the formatted publication date sentence right after the opening title sentence.
    If published_at is missing/invalid, returns script_text unchanged (never fabricates a date).
    If the opening already mentions the date, avoids duplication.
    """
    if not script_text:
        return script_text
    date_sentence = format_published_date_ja(published_at)
    if not date_sentence:
        return script_text

    # Avoid duplicate date announcement if already present in the opening
    opening = script_text[:220]
    norm = normalize_published_date(published_at) or ""
    year_str = norm.split("-")[0] if norm else ""
    if date_sentence in opening or (year_str and re.search(rf"{year_str}年\d{{1,2}}月(?:\d{{1,2}}日)?の記事です", opening)):
        return script_text

    # Insert right after the first sentence boundary (。) in the opening title line
    first_period = script_text.find("。")
    if 0 <= first_period < 200:
        head = script_text[: first_period + 1]
        tail = script_text[first_period + 1 :]
        return f"{head}{date_sentence}{tail}"

    # Fallback: prepend if no opening sentence period found near start
    return f"{date_sentence}\n{script_text}"


def _extract_date_from_jsonld_obj(obj) -> Optional[str]:
    """Recursively look for datePublished / dateCreated in a parsed JSON-LD object."""
    if isinstance(obj, list):
        for item in obj:
            found = _extract_date_from_jsonld_obj(item)
            if found:
                return found
    elif isinstance(obj, dict):
        for key in ("datePublished", "dateCreated"):
            val = obj.get(key)
            if isinstance(val, str):
                norm = normalize_published_date(val)
                if norm:
                    return norm
        graph = obj.get("@graph")
        if graph:
            found = _extract_date_from_jsonld_obj(graph)
            if found:
                return found
    return None


def extract_published_date_from_html(html_content: str, metadata=None) -> Optional[str]:
    """
    Extract article publication date from HTML metadata in priority order:
      1. <meta> tags (article:published_time, pubdate, date, DC.date.issued, itemprop=datePublished, etc.)
      2. JSON-LD datePublished
      3. <time datetime="...">
      4. trafilatura metadata.date
    Returns normalized 'YYYY-MM-DD' or 'YYYY-MM', or None if not found.
    """
    if html_content:
        try:
            doc = lxml.html.fromstring(html_content)

            # 1. Explicit <meta> tags
            meta_xpaths = [
                '//meta[@property="article:published_time"]/@content',
                '//meta[@property="og:published_time"]/@content',
                '//meta[@name="pubdate"]/@content',
                '//meta[@name="publishdate"]/@content',
                '//meta[@name="publish_date"]/@content',
                '//meta[@name="publication_date"]/@content',
                '//meta[@name="date"]/@content',
                '//meta[@name="DC.date.issued"]/@content',
                '//meta[@name="dc.date.issued"]/@content',
                '//meta[@name="dc.date"]/@content',
                '//meta[@name="sailthru.date"]/@content',
                '//meta[@itemprop="datePublished"]/@content',
            ]
            for xp in meta_xpaths:
                vals = doc.xpath(xp)
                for v in vals:
                    norm = normalize_published_date(v)
                    if norm:
                        return norm

            # 2. JSON-LD <script type="application/ld+json">
            for script_el in doc.xpath('//script[@type="application/ld+json"]'):
                raw_json = (script_el.text or "").strip()
                if not raw_json:
                    continue
                try:
                    parsed = json.loads(raw_json)
                    found = _extract_date_from_jsonld_obj(parsed)
                    if found:
                        return found
                except Exception:
                    continue

            # 3. <time datetime="...">
            for dt_val in doc.xpath('//time[@datetime]/@datetime'):
                norm = normalize_published_date(dt_val)
                if norm:
                    return norm
        except Exception:
            pass

    # 4. Fallback to trafilatura metadata.date
    if metadata is not None and getattr(metadata, "date", None):
        norm = normalize_published_date(str(metadata.date))
        if norm:
            return norm

    return None


def extract_pdf_creation_date(pdf_bytes: bytes) -> Optional[str]:
    """
    Extract CreationDate from PDF metadata (Info dict /CreationDate or XMP <xmp:CreateDate>).
    Returns normalized 'YYYY-MM-DD' or 'YYYY-MM', or None if unavailable.
    """
    if not pdf_bytes:
        return None
    try:
        # Decode raw bytes with latin-1 so ASCII metadata keys remain intact without UnicodeDecodeError
        text = pdf_bytes.decode("latin-1", errors="ignore")

        # 1. PDF Info dictionary: /CreationDate (D:20241129123456+09'00')
        m_info = re.search(r"/CreationDate\s*\(([^)]{4,64})\)", text)
        if m_info:
            norm = normalize_published_date(m_info.group(1).strip())
            if norm:
                return norm

        # 2. XMP metadata: <xmp:CreateDate>2024-11-29T...</xmp:CreateDate> or <pdf:CreationDate>
        for tag in ("xmp:CreateDate", "pdf:CreationDate", "dc:date"):
            m_xmp = re.search(rf"<{tag}[^>]*>([^<]+)</{tag}>", text)
            if m_xmp:
                norm = normalize_published_date(m_xmp.group(1).strip())
                if norm:
                    return norm
    except Exception:
        pass
    return None


def clean_path_stem(path: str) -> str:
    """Strip extension like .html, .htm and trailing slashes."""
    p = path.rstrip('/')
    p = re.sub(r'\.(html?|php|aspx|jsp)$', '', p, flags=re.I)
    return p


def is_valid_next_url(base_url: str, next_url: str, allow_series: bool = True) -> bool:
    """Validate that next_url is a safe and plausible continuation of base_url."""
    if not next_url or base_url == next_url:
        return False

    b = urlparse(base_url)
    n = urlparse(next_url)

    # Must share the same hostname
    if b.netloc.lower() != n.netloc.lower():
        return False

    # Disallow protocols other than http/https
    if n.scheme not in ('http', 'https'):
        return False

    b_stem = clean_path_stem(b.path)
    n_stem = clean_path_stem(n.path)

    # Case 1: Same base path with query param change (e.g. ?P=2, ?page=2, ?p=2)
    if b_stem == n_stem and b.query != n.query:
        return True

    # Case 2: Numbered suffix in path: e.g. news005 -> news005_2, or /articles/123 -> /articles/123/2
    b_base = re.sub(r'[_/-](?:p(?:age)?)?\d+$', '', b_stem, flags=re.I)
    if n_stem.startswith(b_base) and (n_stem != b_stem):
        return True

    # Case 3: Series link under same parent path (e.g. Nikkei column /atcl/column/112600441/112600002/ -> /atcl/column/112600441/112600003/)
    if allow_series:
        b_parent = '/'.join(b.path.rstrip('/').split('/')[:-1])
        n_parent = '/'.join(n.path.rstrip('/').split('/')[:-1])
        if b_parent and b_parent == n_parent:
            return True

    return False


def find_next_page_url(current_url: str, html_content: str, current_page_num: int = 1) -> str | None:
    """Detect next page URL from HTML content using link rel, pager, or semantic hints."""
    try:
        doc = lxml.html.fromstring(html_content)
    except Exception:
        return None

    # Negative pattern: Avoid moving to previous pages or unrelated index/navigation links
    prev_or_index_pattern = re.compile(r'^(前へ|前のページ|前ページ|前の記事|Prev|Previous|戻る|最初|TOP|トップ|一覧|＜|<|«)$', re.I)

    # 1. Standard <link rel="next" href="...">
    link_next = doc.xpath('//link[contains(translate(@rel, "NEXT", "next"), "next")]/@href')
    if link_next:
        cand = urljoin(current_url, link_next[0].strip())
        if is_valid_next_url(current_url, cand):
            return cand

    # 2. Standard <a rel="next" href="...">
    a_next = doc.xpath('//a[contains(translate(@rel, "NEXT", "next"), "next")]/@href')
    if a_next:
        cand = urljoin(current_url, a_next[0].strip())
        if is_valid_next_url(current_url, cand):
            return cand

    # 3. Explicit data-content-type="nextArticle" (e.g. Nikkei BookPlus)
    next_art = doc.xpath('//*[@data-content-type="nextArticle"]//a[@href]/@href')
    if next_art:
        cand = urljoin(current_url, next_art[0].strip())
        if is_valid_next_url(current_url, cand, allow_series=True):
            return cand

    # 4. Pager / pagination containers
    pager_xpath = (
        '//*[contains(@class, "pager") or contains(@class, "pagination") or contains(@class, "paging") '
        'or contains(@class, "page-nav") or contains(@class, "pageNav") or contains(@class, "pageList") '
        'or contains(@class, "articlePrevNextLink") or contains(@class, "wp-pagenavi") '
        'or contains(@class, "page-numbers")]//a[@href]'
    )
    for a in doc.xpath(pager_xpath):
        href = a.get('href', '').strip()
        text = ''.join(a.xpath('.//text()')).strip()
        if not href or href.startswith('#') or href.startswith('javascript:'):
            continue
        if prev_or_index_pattern.search(text):
            continue

        cand = urljoin(current_url, href)
        if not is_valid_next_url(current_url, cand, allow_series=True):
            continue

        # Next page text
        if re.search(r'^(次のページ|次へ|次ページ|次の記事|Next|next|＞|>|»)$', text, re.I):
            return cand

        # Next page number: text is current_page_num + 1
        if text.isdigit() and int(text) == current_page_num + 1:
            return cand

    # 5. Fallback: Search any anchor that explicitly says "次のページ" or "次ページ"
    for a in doc.xpath('//a[@href]'):
        href = a.get('href', '').strip()
        text = ''.join(a.xpath('.//text()')).strip()
        if not href or href.startswith('#') or href.startswith('javascript:'):
            continue
        if prev_or_index_pattern.search(text):
            continue

        if re.search(r'^(次のページ|次ページ|次のページへ)$', text):
            cand = urljoin(current_url, href)
            if is_valid_next_url(current_url, cand):
                return cand

    return None


def fetch_page_html(url: str) -> str:
    """Fetch raw HTML for a URL with per-hop SSRF validation and proper encoding."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    resp = ssrf_guard.safe_fetch_url(
        url,
        method="GET",
        headers=headers,
        timeout=15,
        max_bytes=10 * 1024 * 1024,
    )
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or resp.encoding
    return resp.text


def extract_single_page(html_content: str, url: str) -> dict:
    """Extract metadata and clean main body text from raw HTML using trafilatura."""
    metadata = trafilatura.extract_metadata(html_content)
    title = metadata.title if metadata and metadata.title else ""
    site_name = ""
    if metadata and getattr(metadata, "sitename", None):
        site_name = metadata.sitename
    if not site_name:
        try:
            doc = lxml.html.fromstring(html_content)
            og_sites = doc.xpath('//meta[@property="og:site_name"]/@content')
            if og_sites and og_sites[0].strip():
                site_name = og_sites[0].strip()
        except Exception:
            pass
    if not site_name:
        parsed_netloc = urlparse(url).netloc
        site_name = parsed_netloc.replace("www.", "")

    published_at = extract_published_date_from_html(html_content, metadata=metadata)

    config = use_config()
    config.set("DEFAULT", "EXTRACTION_COVERAGE", "medium")
    text = trafilatura.extract(
        html_content,
        config=config,
        include_comments=False,
        include_tables=False,
        include_images=False,
        include_links=False,
        favor_recall=True
    )
    return {
        "title": title,
        "content": text or "",
        "site_name": site_name,
        "published_at": published_at,
        "url": url,
    }


def extract_multipage_content(start_url: str, max_pages: int = 10) -> dict:
    """
    Extract readable content across multiple paginated pages or column series,
    merging body text while stripping duplicate headers and footers.
    """
    print(f"[*] Step A: Fetching & Extracting content from: {start_url}")
    t0 = time.time()

    visited = set()
    pages = []
    current_url = start_url

    for page_idx in range(1, max_pages + 1):
        # Normalize URL to prevent loops
        norm_url = current_url.split('#')[0].rstrip('/')
        if norm_url in visited:
            print(f"  [-] Already visited {norm_url}, stopping pagination loop.")
            break
        visited.add(norm_url)

        print(f"  [+] Fetching page {page_idx}: {current_url}")
        html = fetch_page_html(current_url)
        if not html:
            print(f"  [-] Failed to fetch HTML for {current_url}")
            break

        page_data = extract_single_page(html, current_url)
        if not page_data["content"]:
            print(f"  [-] No readable text content extracted from page {page_idx}, stopping.")
            break

        # Check for duplicate content (e.g. server ignoring pagination query params like ?p=2)
        if pages and page_data["content"] == pages[-1]["content"]:
            print(f"  [-] Page {page_idx} content is identical to page {page_idx-1}, stopping.")
            break

        pages.append(page_data)

        # Look for next page
        next_url = find_next_page_url(current_url, html, current_page_num=page_idx)
        if not next_url:
            break

        print(f"  [>] Next page detected: {next_url}")
        current_url = next_url

    if not pages:
        raise ValueError(f"Failed to extract readable content from {start_url}")

    # Primary title from first page
    main_title = pages[0]["title"] if pages[0]["title"] else "無題の記事"

    # Merge content
    if len(pages) == 1:
        merged_text = pages[0]["content"]
    else:
        parts = [pages[0]["content"]]
        for idx, p in enumerate(pages[1:], start=2):
            p_content = p["content"].strip()
            # If the page begins with repeated title, strip it
            if p["title"] and p_content.startswith(p["title"]):
                p_content = p_content[len(p["title"]):].strip()
            elif main_title and p_content.startswith(main_title):
                p_content = p_content[len(main_title):].strip()

            header = f"\n\n--- 続き（ページ {idx}） ---\n"
            if p["title"] and p["title"] != main_title:
                header = f"\n\n--- 続き（ページ {idx}：{p['title']}） ---\n"
            parts.append(header + p_content)

        merged_text = "".join(parts)

    main_site_name = pages[0].get("site_name") or ""
    main_published_at = next((p.get("published_at") for p in pages if p.get("published_at")), None)
    elapsed = time.time() - t0
    print(f"  [+] Extracted {len(pages)} pages ({len(merged_text)} total chars) from {main_site_name} in {elapsed:.2f}s")
    return {
        "title": main_title,
        "site_name": main_site_name,
        "published_at": main_published_at,
        "content": merged_text,
        "url": start_url,
        "pages": [p["url"] for p in pages],
        "page_count": len(pages),
        "page_titles": [p["title"] for p in pages],
    }


def extract_content_from_url(url: str, max_pages: int = 10) -> dict:
    """Extract article title and clean main content, automatically following pagination."""
    return extract_multipage_content(url, max_pages=max_pages)


def _is_retryable_openai_status(status_code: int) -> bool:
    """Return True for transient OpenAI HTTP status codes (429 / 5xx)."""
    return status_code == 429 or 500 <= status_code < 600


def _compute_openai_retry_delay(attempt: int, retry_after_header: Optional[str] = None) -> float:
    """Compute exponential backoff delay (seconds) for OpenAI retry attempt (1-indexed)."""
    idx = min(max(0, attempt - 1), len(OPENAI_RETRY_BACKOFFS) - 1)
    delay = OPENAI_RETRY_BACKOFFS[idx]
    if retry_after_header:
        try:
            ra = float(str(retry_after_header).strip())
            if ra > delay:
                delay = min(ra, OPENAI_RETRY_AFTER_CAP_SEC)
        except (TypeError, ValueError):
            pass
    return delay


def _extract_openai_diagnostics(data: dict) -> dict:
    """Extract diagnostic metadata from an OpenAI Chat Completions JSON response."""
    choices = (data or {}).get("choices") or []
    choice0 = choices[0] if choices and isinstance(choices[0], dict) else {}
    message0 = choice0.get("message") if isinstance(choice0.get("message"), dict) else {}
    usage = (data or {}).get("usage") if isinstance((data or {}).get("usage"), dict) else {}
    comp_details = (
        usage.get("completion_tokens_details")
        if isinstance(usage.get("completion_tokens_details"), dict)
        else {}
    )
    return {
        "finish_reason": choice0.get("finish_reason"),
        "refusal": message0.get("refusal"),
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "reasoning_tokens": comp_details.get("reasoning_tokens"),
    }


def _format_openai_diagnostics(
    diag: dict,
    *,
    reasoning_effort: str,
    max_completion_tokens: int,
) -> str:
    return (
        f"finish_reason={diag.get('finish_reason')}, "
        f"prompt_tokens={diag.get('prompt_tokens')}, "
        f"completion_tokens={diag.get('completion_tokens')}, "
        f"reasoning_tokens={diag.get('reasoning_tokens')}, "
        f"refusal={diag.get('refusal')!r}, "
        f"reasoning_effort={reasoning_effort!r}, "
        f"max_completion_tokens={max_completion_tokens}"
    )


def _resolve_gemini_thinking_budget(model: str, thinking_budget: Optional[int]) -> Optional[int]:
    """
    Resolve model-compatible Gemini `thinking_budget`.
    `gemini-3.5-flash-lite` rejects `thinking_budget=0` with HTTP 400 INVALID_ARGUMENT on both v1 and v1beta;
    map `0 -> 256` (matching SlideBrew's verified production config) so it remains bounded without failing.
    """
    if thinking_budget is None:
        return None
    if "gemini-3.5-flash-lite" in (model or "").lower() and thinking_budget == 0:
        return GEMINI_FLASH_LITE_MIN_THINKING_BUDGET
    return thinking_budget


def _is_gemini_invalid_argument_error(exc: Exception) -> bool:
    msg = str(exc or "")
    return "INVALID_ARGUMENT" in msg or ("400" in msg and "invalid argument" in msg.lower())


def call_openai_chat(
    prompt: str,
    *,
    model: str = DEFAULT_TEXT_MODEL,
    max_completion_tokens: int = 8192,
    reasoning_effort: str = "low",
    response_format: Optional[dict] = None,
    feature: str = "url_rewrite",
    timeout: int = 120,
    max_retries: int = OPENAI_MAX_RETRIES,
) -> str:
    """
    Call OpenAI `/v1/chat/completions` for `gpt-6-luna`.
    Strictly omits `temperature` (HTTP 400 on `gpt-6-luna` if != 1),
    uses `max_completion_tokens` + `reasoning_effort`, retries transient errors
    (429 / 5xx / timeout / connection error / empty content) with exponential backoff,
    logs diagnostic metadata on empty/failed responses, and logs token usage to SQLite.
    """
    api_key = OPENAI_API_KEY or os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not set.")

    total_attempts = max(1, int(max_retries))
    current_max_tokens = int(max_completion_tokens)
    current_reasoning_effort = reasoning_effort
    last_error: Optional[Exception] = None

    for attempt in range(1, total_attempts + 1):
        payload: dict = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_completion_tokens": current_max_tokens,
            "reasoning_effort": current_reasoning_effort,
        }
        if response_format is not None:
            payload["response_format"] = response_format

        try:
            resp = requests.post(
                OPENAI_CHAT_COMPLETIONS_URL,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=timeout,
            )
        except (requests.Timeout, requests.ConnectionError) as net_err:
            last_error = RuntimeError(f"OpenAI {model} network error: {net_err}")
            if attempt < total_attempts:
                delay = _compute_openai_retry_delay(attempt)
                print(
                    f"  [!] OpenAI {model} transient network error (attempt {attempt}/{total_attempts}, "
                    f"feature={feature}): {net_err} — retrying in {delay:.1f}s..."
                )
                time.sleep(delay)
                continue
            print(
                f"  [-] OpenAI {model} failed after {total_attempts} attempts "
                f"(feature={feature}): {net_err}"
            )
            raise last_error from net_err

        if resp.status_code >= 400:
            err_snippet = (resp.text or "")[:300]
            http_err = RuntimeError(f"OpenAI {model} returned HTTP {resp.status_code}: {err_snippet}")
            if _is_retryable_openai_status(resp.status_code) and attempt < total_attempts:
                retry_after = (getattr(resp, "headers", None) or {}).get("Retry-After")
                delay = _compute_openai_retry_delay(attempt, retry_after_header=retry_after)
                print(
                    f"  [!] OpenAI {model} HTTP {resp.status_code} (attempt {attempt}/{total_attempts}, "
                    f"feature={feature}): {err_snippet} — retrying in {delay:.1f}s..."
                )
                time.sleep(delay)
                last_error = http_err
                continue
            raise http_err

        data = resp.json()
        usage_tracker.log_openai_response(data, model=model, app="Readout", feature=feature)

        choices = data.get("choices") or []
        diag = _extract_openai_diagnostics(data)
        diag_str = _format_openai_diagnostics(
            diag,
            reasoning_effort=current_reasoning_effort,
            max_completion_tokens=current_max_tokens,
        )

        if not choices:
            last_error = RuntimeError(f"OpenAI {model} returned no choices ({diag_str}).")
            if attempt < total_attempts:
                delay = _compute_openai_retry_delay(attempt)
                print(
                    f"  [!] OpenAI {model} returned no choices (attempt {attempt}/{total_attempts}, "
                    f"feature={feature}, {diag_str}) — retrying in {delay:.1f}s..."
                )
                time.sleep(delay)
                continue
            print(f"  [-] OpenAI {model} returned no choices after {total_attempts} attempts ({diag_str}).")
            raise last_error

        content = ((choices[0].get("message") or {}).get("content") or "").strip()
        if content:
            return content

        if diag.get("refusal"):
            print(f"  [-] OpenAI {model} refused request (feature={feature}, {diag_str}).")
            raise RuntimeError(f"OpenAI {model} refused request ({diag_str}).")

        last_error = RuntimeError(f"OpenAI {model} returned empty content ({diag_str}).")
        if attempt < total_attempts:
            delay = _compute_openai_retry_delay(attempt)
            next_max_tokens = current_max_tokens
            next_reasoning_effort = current_reasoning_effort

            comp_tok = diag.get("completion_tokens") or 0
            reason_tok = diag.get("reasoning_tokens") or 0
            budget_exhausted = (
                diag.get("finish_reason") == "length"
                or comp_tok >= current_max_tokens
                or (reason_tok > 0 and reason_tok >= comp_tok)
            )
            if budget_exhausted:
                next_max_tokens = min(
                    max(current_max_tokens * 2, OPENAI_EMPTY_RETRY_MIN_TOKENS),
                    OPENAI_EMPTY_RETRY_MAX_TOKENS,
                )

            if attempt + 1 == total_attempts and current_reasoning_effort != "none":
                next_reasoning_effort = "none"
                next_max_tokens = max(next_max_tokens, OPENAI_EMPTY_RETRY_MIN_TOKENS)

            print(
                f"  [!] OpenAI {model} returned empty content (attempt {attempt}/{total_attempts}, "
                f"feature={feature}, {diag_str}) — retrying in {delay:.1f}s "
                f"(next reasoning_effort={next_reasoning_effort!r}, max_completion_tokens={next_max_tokens})..."
            )
            current_reasoning_effort = next_reasoning_effort
            current_max_tokens = next_max_tokens
            time.sleep(delay)
            continue

        print(
            f"  [-] OpenAI {model} returned empty content after {total_attempts} attempts "
            f"(feature={feature}, {diag_str})."
        )
        raise last_error

    raise last_error or RuntimeError(f"OpenAI {model} failed after {total_attempts} attempts.")


def call_gemini_text_fallback(
    prompt: str,
    *,
    max_output_tokens: int = 8192,
    thinking_budget: int = 0,
    feature: str = "url_rewrite",
    models: Optional[list[str]] = None,
) -> tuple[str, str]:
    """
    Call Gemini text models as fallback and log usage.
    Automatically maps `thinking_budget=0 -> 256` for `gemini-3.5-flash-lite` (which rejects `0` with
    400 INVALID_ARGUMENT on both v1 and v1beta), and retries once without `thinking_config` if a model
    rejects it with 400 INVALID_ARGUMENT.
    Returns (text, model_used).
    """
    api_key = GEMINI_API_KEY or os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set.")

    client = genai.Client(api_key=api_key)
    candidates = models or list(TEXT_FALLBACK_GEMINI_MODELS)
    last_err: Optional[Exception] = None

    for g_model in candidates:
        effective_budget = _resolve_gemini_thinking_budget(g_model, thinking_budget)
        if effective_budget != thinking_budget:
            print(
                f"  [*] Gemini {g_model}: adjusting thinking_budget "
                f"{thinking_budget} -> {effective_budget} for model compatibility."
            )

        budget_attempts: list[Optional[int]] = [effective_budget]
        if effective_budget is not None:
            budget_attempts.append(None)

        for idx, attempt_budget in enumerate(budget_attempts):
            try:
                cfg_kwargs: dict = {"max_output_tokens": max_output_tokens}
                if attempt_budget is not None:
                    cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=attempt_budget)

                resp = client.models.generate_content(
                    model=g_model,
                    contents=prompt,
                    config=types.GenerateContentConfig(**cfg_kwargs),
                )
                usage_tracker.log_gemini_response(resp, model=g_model, app="Readout", feature=feature)
                if resp and resp.text and resp.text.strip():
                    return resp.text.strip(), g_model

                g_cands = getattr(resp, "candidates", None) or []
                g_finish = getattr(g_cands[0], "finish_reason", None) if g_cands else None
                g_um = getattr(resp, "usage_metadata", None)
                raise RuntimeError(
                    f"Gemini {g_model} returned empty text "
                    f"(finish_reason={g_finish}, "
                    f"candidates_tokens={getattr(g_um, 'candidates_token_count', None)}, "
                    f"thoughts_tokens={getattr(g_um, 'thoughts_token_count', None)})."
                )
            except Exception as e:
                last_err = e
                if idx == 0 and len(budget_attempts) > 1 and _is_gemini_invalid_argument_error(e):
                    print(
                        f"  [!] Gemini {g_model} returned 400 INVALID_ARGUMENT with thinking_budget={attempt_budget}; "
                        f"retrying without thinking_config..."
                    )
                    continue
                print(f"  [-] Gemini fallback model {g_model} failed: {e}")
                break

    raise RuntimeError(f"All Gemini fallback models failed. Last error: {last_err}")


def rewrite_for_audio(
    title: str,
    content: str,
    site_name: str = "",
    model_name: str = DEFAULT_TEXT_MODEL,
    published_at: Optional[str] = None,
) -> str:
    """
    Rewrite extracted web article text into natural Japanese audio narration script.
    Primary model: `gpt-6-luna` (`reasoning_effort="low"`, `max_completion_tokens=8192`, NO `temperature`).
    Fallback: Gemini (`gemini-3.5-flash-lite` / `gemini-3.5-flash`) with `thinking_budget=0`.
    """
    # Truncate content only if excessively long (over MAX_REWRITE_CONTENT_CHARS = 80,000 chars)
    clipped_content = (
        content[:MAX_REWRITE_CONTENT_CHARS]
        if len(content) > MAX_REWRITE_CONTENT_CHARS
        else content
    )

    clean_site_name = site_name.strip() if site_name else "Web記事"
    prompt = PODCAST_REWRITE_PROMPT.format(site_name=clean_site_name, title=title, content=clipped_content)

    req_model = (model_name or DEFAULT_TEXT_MODEL).strip()
    try_openai_first = (not req_model) or req_model.startswith("gpt-") or req_model == DEFAULT_PDF_MODEL
    openai_model = req_model if req_model.startswith("gpt-") else DEFAULT_TEXT_MODEL

    last_error: Optional[Exception] = None

    if try_openai_first:
        try:
            print(f"[*] Step B: Rewriting content for ear listening with {openai_model}...")
            t0 = time.time()
            script_text = call_openai_chat(
                prompt,
                model=openai_model,
                max_completion_tokens=8192,
                reasoning_effort="low",
                feature="url_rewrite",
            )
            elapsed = time.time() - t0
            print(f"  [+] Successfully generated script ({len(script_text)} chars) using {openai_model} in {elapsed:.2f}s")
            sanitized = sanitize_script_for_tts(script_text)
            return inject_published_date_into_script(sanitized, published_at)
        except Exception as e:
            print(f"  [-] Primary OpenAI model {openai_model} failed ({e}); falling back to Gemini...")
            last_error = e

    gemini_candidates = (
        [req_model] + [m for m in TEXT_FALLBACK_GEMINI_MODELS if m != req_model]
        if (req_model and not req_model.startswith("gpt-") and req_model != DEFAULT_PDF_MODEL)
        else list(TEXT_FALLBACK_GEMINI_MODELS)
    )
    try:
        t0 = time.time()
        print(f"[*] Step B (Fallback): Rewriting content with Gemini ({gemini_candidates[0]})...")
        script_text, used_g_model = call_gemini_text_fallback(
            prompt,
            max_output_tokens=8192,
            thinking_budget=0,
            feature="url_rewrite",
            models=gemini_candidates,
        )
        elapsed = time.time() - t0
        print(f"  [+] Successfully generated script ({len(script_text)} chars) using {used_g_model} in {elapsed:.2f}s")
        sanitized = sanitize_script_for_tts(script_text)
        return inject_published_date_into_script(sanitized, published_at)
    except Exception as e:
        last_error = e

    raise RuntimeError(f"All text rewrite models (OpenAI + Gemini fallback) failed. Last error: {last_error}")


def validate_pdf_bytes(pdf_bytes: bytes, content_type: str = "") -> None:
    """
    Validate that downloaded/uploaded bytes are actually a PDF document before sending to Gemini.
    Raises ValueError with an actionable Japanese message if empty, HTML (e.g. anti-bot/login page),
    or any non-PDF binary/text response.
    """
    if not pdf_bytes:
        raise ValueError(
            "PDFデータが空のため処理できませんでした。"
            "ブラウザでPDFを端末に保存し、ReadoutのPDFアップロード機能から登録してください。"
        )

    head_stripped = pdf_bytes.lstrip()[:1024]
    if b"%PDF-" not in head_stripped:
        ct_lower = (content_type or "").lower()
        head_lower = head_stripped.lower()
        if "html" in ct_lower or b"<html" in head_lower or b"<!doctype html" in head_lower:
            raise ValueError(
                "サイト側がPDFではなくHTML（ボット対策・ログイン画面等）を返したため、URLから直接取得できませんでした。"
                "ブラウザでPDFを端末に保存し、ReadoutのPDFアップロード機能から登録してください。"
            )
        raise ValueError(
            "有効なPDFデータを取得できませんでした（PDF形式以外のレスポンス）。"
            "ブラウザでPDFを端末に保存し、ReadoutのPDFアップロード機能から登録してください。"
        )


def rewrite_pdf_for_audio(
    pdf_bytes: bytes,
    filename: str = "",
    model_name: str = DEFAULT_PDF_MODEL
) -> dict:
    """
    Rewrite PDF document into natural audio podcast narration script using Gemini multimodal input.
    Extracts document title, excludes footnotes/references/headers/footers, and rewrites body for listening.
    Uses bounded `ThinkingConfig(thinking_budget=512)` and logs token usage to SQLite.
    Returns dict containing 'title', 'script_text', 'published_at', and 'model'.
    """
    validate_pdf_bytes(pdf_bytes)

    api_key = GEMINI_API_KEY or os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set. Check .env file.")

    published_at = extract_pdf_creation_date(pdf_bytes)
    client = genai.Client(api_key=api_key)
    pdf_part = types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf")

    primary_pdf_model = (
        model_name
        if (model_name and not model_name.startswith("gpt-"))
        else DEFAULT_PDF_MODEL
    )
    models_to_try = [primary_pdf_model] + [m for m in FALLBACK_MODELS if m != primary_pdf_model]

    last_error = None
    for model in models_to_try:
        try:
            print(f"[*] Step B (PDF): Analyzing & rewriting PDF with {model}...")
            t0 = time.time()
            response = client.models.generate_content(
                model=model,
                contents=[pdf_part, PDF_REWRITE_PROMPT],
                config=types.GenerateContentConfig(
                    temperature=0.7,
                    thinking_config=types.ThinkingConfig(thinking_budget=512),
                )
            )
            usage_tracker.log_gemini_response(response, model=model, app="Readout", feature="pdf_rewrite")
            raw_text = response.text.strip()
            elapsed = time.time() - t0
            print(f"  [+] Successfully generated PDF script ({len(raw_text)} chars) using {model} in {elapsed:.2f}s")

            # Parse TITLE and script body
            lines = raw_text.splitlines()
            extracted_title = ""
            script_body_lines = []

            for idx, line in enumerate(lines):
                line_stripped = line.strip()
                if line_stripped.upper().startswith("TITLE:"):
                    if not extracted_title:
                        extracted_title = line_stripped[6:].strip()
                else:
                    script_body_lines.append(line)

            script_text = "\n".join(script_body_lines).strip()

            # Fallback title if not detected in output
            if not extracted_title:
                if filename:
                    extracted_title = Path(filename).stem.replace("_", " ").strip()
                else:
                    extracted_title = "PDFドキュメント"

            # Ensure script body starts with the required phrase
            expected_prefix = f"{extracted_title}についての解説。"
            if not script_text.startswith(expected_prefix) and not script_text.startswith(f"{extracted_title}についての解説"):
                script_text = f"{expected_prefix}\n\n{script_text}"

            script_text = sanitize_script_for_tts(script_text)
            script_text = inject_published_date_into_script(script_text, published_at)

            return {
                "title": extracted_title,
                "script_text": script_text,
                "published_at": published_at,
                "model": model,
            }
        except Exception as e:
            print(f"  [-] Failed with model {model}: {e}")
            last_error = e

    raise RuntimeError(f"All Gemini models failed for PDF. Last error: {last_error}")


def split_text_for_voicepeak(text: str, max_chars: int = 120) -> list[str]:
    """
    Split text into chunks of <= max_chars (VOICEPEAK single-run limit is 140 chars).
    Splits naturally on sentence boundaries (。, ！, ？, \n) and phrase boundaries (、).
    """
    lines = text.strip().splitlines()
    sentences = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        parts = re.split(r'([。！？\?!])', line)
        for i in range(0, len(parts), 2):
            part = parts[i]
            punct = parts[i+1] if i + 1 < len(parts) else ''
            seg = (part + punct).strip()
            if not seg:
                continue
            if len(seg) > max_chars:
                sub_parts = re.split(r'([、,])', seg)
                sub_cur = ''
                for j in range(0, len(sub_parts), 2):
                    sp = sub_parts[j]
                    punc = sub_parts[j+1] if j + 1 < len(sub_parts) else ''
                    sseg = sp + punc
                    if not sseg:
                        continue
                    if len(sub_cur) + len(sseg) <= max_chars:
                        sub_cur += sseg
                    else:
                        if sub_cur:
                            sentences.append(sub_cur)
                        while len(sseg) > max_chars:
                            sentences.append(sseg[:max_chars])
                            sseg = sseg[max_chars:]
                        sub_cur = sseg
                if sub_cur:
                    sentences.append(sub_cur)
            else:
                sentences.append(seg)

    chunks = []
    cur = ''
    for s in sentences:
        if len(cur) + len(s) <= max_chars:
            cur += s
        else:
            if cur:
                chunks.append(cur)
            cur = s
    if cur:
        chunks.append(cur)
    return chunks


_VOICEPEAK_LOCK = threading.Lock()
VOICEPEAK_CHUNK_COOLDOWN_SEC = 0.4
VOICEPEAK_MAX_RETRIES = 3
VOICEPEAK_RETRY_BACKOFFS = (1.5, 3.0)

_AIVISSPEECH_LOCK = threading.Lock()
AIVISSPEECH_TIMEOUT_SEC = float(os.getenv("AIVISSPEECH_TIMEOUT_SEC", "180"))
AIVISSPEECH_MAX_RETRIES = 3
AIVISSPEECH_RETRY_BACKOFFS = (1.0, 2.0)


TRANSITION_CHIME_PATH = BASE_DIR / "static" / "audio" / "transition_chime.mp3"
TRANSITION_CHIME_GAP_MS = 350  # Short silence after chime before narration starts (250-400ms)
TRANSITION_CHIME_VOLUME = 1.0  # Chime is already gently mastered (-22.2 dB mean / -10.5 dB peak)
TRANSITION_CHIME_FALLBACK_SR = 44100


def _probe_audio_stream_params(audio_path: Path) -> tuple[int, int, str]:
    """
    Probe (sample_rate, channels, channel_layout) of an audio file via ffprobe.
    Falls back to (44100, 1, 'mono') on error.
    """
    ffprobe_bin = shutil.which("ffprobe") or "ffprobe"
    try:
        res = subprocess.run(
            [
                ffprobe_bin,
                "-v", "error",
                "-select_streams", "a:0",
                "-show_entries", "stream=sample_rate,channels,channel_layout",
                "-of", "json",
                str(audio_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout:
            streams = (json.loads(res.stdout) or {}).get("streams") or []
            if streams:
                s = streams[0]
                sr = int(s.get("sample_rate") or TRANSITION_CHIME_FALLBACK_SR)
                ch = int(s.get("channels") or 1)
                if sr <= 0:
                    sr = TRANSITION_CHIME_FALLBACK_SR
                if ch not in (1, 2):
                    ch = 1
                cl = "stereo" if ch == 2 else "mono"
                return sr, ch, cl
    except Exception:
        pass
    return TRANSITION_CHIME_FALLBACK_SR, 1, "mono"


def prepend_transition_chime_to_mp3(
    output_mp3_path: Path,
    chime_path: Optional[Path] = None,
    gap_ms: int = TRANSITION_CHIME_GAP_MS,
    volume: float = TRANSITION_CHIME_VOLUME,
    bitrate: str = "192k",
) -> bool:
    """
    Decode and prepend the transition chime + short silence gap to the head of an MP3 file
    using ffmpeg filter_complex concat (never raw byte concatenation).
    Matches sample rate & channel layout to the narration stream so no pitch/speed/skip issues occur.
    Safe fallback: if the chime file is missing/unreadable or ffmpeg fails, logs a warning and
    leaves `output_mp3_path` completely untouched, returning False.
    """
    target_path = Path(output_mp3_path)
    if not target_path.exists() or target_path.stat().st_size == 0:
        return False

    c_path = Path(chime_path) if chime_path is not None else TRANSITION_CHIME_PATH
    if not c_path.exists() or c_path.stat().st_size == 0:
        print(f"  [!] Warning: Transition chime missing or empty at {c_path}; keeping narration without chime.")
        return False

    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    gap_sec = max(0, int(gap_ms)) / 1000.0
    sample_rate, _channels, channel_layout = _probe_audio_stream_params(target_path)

    tmp_mp3 = target_path.parent / f".{target_path.stem}_chime_tmp_{os.getpid()}_{int(time.time() * 1000)}.mp3"
    try:
        chime_filters = [
            f"aresample={sample_rate}",
            f"aformat=sample_fmts=fltp:channel_layouts={channel_layout}",
        ]
        if abs(volume - 1.0) > 1e-6:
            chime_filters.append(f"volume={volume:.3f}")
        chime_chain = ",".join(chime_filters)
        body_chain = f"aresample={sample_rate},aformat=sample_fmts=fltp:channel_layouts={channel_layout}"

        if gap_sec > 0:
            filter_complex = (
                f"[0:a]{chime_chain}[chime];"
                f"anullsrc=r={sample_rate}:cl={channel_layout},atrim=0:{gap_sec:.3f},aformat=sample_fmts=fltp[gap];"
                f"[1:a]{body_chain}[body];"
                f"[chime][gap][body]concat=n=3:v=0:a=1[out]"
            )
        else:
            filter_complex = (
                f"[0:a]{chime_chain}[chime];"
                f"[1:a]{body_chain}[body];"
                f"[chime][body]concat=n=2:v=0:a=1[out]"
            )

        ff_cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel", "error",
            "-i", str(c_path),
            "-i", str(target_path),
            "-filter_complex", filter_complex,
            "-map", "[out]",
            "-codec:a", "libmp3lame",
            "-ar", str(sample_rate),
            "-b:a", bitrate,
            str(tmp_mp3),
        ]
        ff_res = subprocess.run(ff_cmd, capture_output=True, text=True, check=False)
        if ff_res.returncode != 0 or not tmp_mp3.exists() or tmp_mp3.stat().st_size == 0:
            err_msg = (ff_res.stderr or ff_res.stdout or "empty output").strip()
            print(f"  [!] Warning: Failed to prepend transition chime via ffmpeg (code {ff_res.returncode}): {err_msg}; keeping narration without chime.")
            return False

        os.replace(str(tmp_mp3), str(target_path))
        print(f"  [+] Baked transition chime (+{int(gap_ms)}ms silence, {sample_rate}Hz/{channel_layout}) into {target_path.name}")
        return True
    except Exception as e:
        print(f"  [!] Warning: Unexpected error prepending transition chime ({e}); keeping narration without chime.")
        return False
    finally:
        if tmp_mp3.exists():
            try:
                tmp_mp3.unlink()
            except Exception:
                pass


def _convert_wavs_to_mp3(wav_files: list[Path], output_mp3_path: Path, work_dir: Path) -> None:
    """Concatenate one or more WAV files and encode to 192kbps MP3 via ffmpeg."""
    if not wav_files:
        raise ValueError("No WAV files provided for MP3 conversion.")

    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    output_mp3_path.parent.mkdir(parents=True, exist_ok=True)

    if len(wav_files) == 1:
        ff_cmd = [
            ffmpeg_bin,
            "-y",
            "-i", str(wav_files[0]),
            "-b:a", "192k",
            str(output_mp3_path),
        ]
    else:
        concat_list = work_dir / "concat_list.txt"
        with open(concat_list, "w", encoding="utf-8") as f:
            for w in wav_files:
                escaped = str(w.resolve()).replace("\\", "/")
                f.write(f"file '{escaped}'\n")

        ff_cmd = [
            ffmpeg_bin,
            "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", str(concat_list),
            "-b:a", "192k",
            str(output_mp3_path),
        ]

    ff_res = subprocess.run(ff_cmd, capture_output=True, text=True, check=False)
    if ff_res.returncode != 0:
        err_msg = (ff_res.stderr or ff_res.stdout or "").strip()
        raise RuntimeError(f"ffmpeg conversion failed (code {ff_res.returncode}): {err_msg}")

    if not output_mp3_path.exists() or output_mp3_path.stat().st_size == 0:
        raise RuntimeError(f"ffmpeg produced no MP3 file at {output_mp3_path}")


def _synthesize_aivisspeech_sync(
    text: str,
    output_mp3_path: Path,
    speaker_id: Optional[int] = None,
) -> None:
    """
    Synchronous worker to synthesize Japanese speech via local AivisSpeech-Engine HTTP API
    (VOICEVOX-compatible /audio_query + /synthesis) and convert/concat WAV to 192kbps MP3 via ffmpeg.
    Applies sanitize_script_for_tts() only — intentionally skips VOICEPEAK-only katakanize_english_for_voicepeak()
    and normalize_numbers_for_tts() so AivisSpeech uses its native contextual reading for English acronyms and dates/numbers.
    """
    target_speaker = AIVISSPEECH_SPEAKER_ID if speaker_id is None else int(speaker_id)
    base_url = AIVISSPEECH_URL.rstrip("/")

    output_mp3_path = Path(output_mp3_path)
    output_mp3_path.parent.mkdir(parents=True, exist_ok=True)
    timestamp = int(time.time() * 1000)
    pid = os.getpid()
    work_dir = output_mp3_path.parent / f"_aivis_tmp_{pid}_{timestamp}"
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        clean_text = sanitize_script_for_tts(text)
        chunks = split_text_for_voicepeak(clean_text, max_chars=140)
        if not chunks:
            raise ValueError("No text provided for speech synthesis.")

        wav_files: list[Path] = []
        total_chunks = len(chunks)
        with _AIVISSPEECH_LOCK:
            for idx, chunk in enumerate(chunks):
                temp_wav = work_dir / f"chunk_{idx:04d}.wav"
                last_error_msg = ""
                chunk_succeeded = False

                for attempt in range(1, AIVISSPEECH_MAX_RETRIES + 1):
                    if temp_wav.exists():
                        try:
                            temp_wav.unlink()
                        except Exception:
                            pass

                    try:
                        q_resp = requests.post(
                            f"{base_url}/audio_query",
                            params={"text": chunk, "speaker": target_speaker},
                            timeout=AIVISSPEECH_TIMEOUT_SEC,
                        )
                        q_resp.raise_for_status()
                        query = q_resp.json()
                        query["speedScale"] = AIVISSPEECH_SPEED_SCALE
                        query["intonationScale"] = AIVISSPEECH_INTONATION_SCALE
                        query["tempoDynamicsScale"] = AIVISSPEECH_TEMPO_DYNAMICS_SCALE
                        query["pitchScale"] = AIVISSPEECH_PITCH_SCALE

                        s_resp = requests.post(
                            f"{base_url}/synthesis",
                            params={"speaker": target_speaker},
                            json=query,
                            timeout=AIVISSPEECH_TIMEOUT_SEC,
                        )
                        s_resp.raise_for_status()
                        wav_bytes = s_resp.content
                        if not wav_bytes or len(wav_bytes) <= 44:
                            raise RuntimeError(
                                f"AivisSpeech returned empty/invalid WAV ({len(wav_bytes) if wav_bytes else 0} bytes)"
                            )
                        temp_wav.write_bytes(wav_bytes)
                        chunk_succeeded = True
                        break
                    except Exception as e:
                        last_error_msg = f"AivisSpeech failed on chunk {idx}: {e}"
                        if attempt < AIVISSPEECH_MAX_RETRIES:
                            backoff = (
                                AIVISSPEECH_RETRY_BACKOFFS[attempt - 1]
                                if attempt - 1 < len(AIVISSPEECH_RETRY_BACKOFFS)
                                else AIVISSPEECH_RETRY_BACKOFFS[-1]
                            )
                            print(
                                f"  [!] {last_error_msg} — retrying chunk {idx + 1}/{total_chunks} "
                                f"(attempt {attempt + 1}/{AIVISSPEECH_MAX_RETRIES}) after {backoff:.1f}s..."
                            )
                            time.sleep(backoff)

                if not chunk_succeeded:
                    raise RuntimeError(f"{last_error_msg} (after {AIVISSPEECH_MAX_RETRIES} attempts)")

                wav_files.append(temp_wav)

        _convert_wavs_to_mp3(wav_files, output_mp3_path, work_dir)
    finally:
        if work_dir.exists():
            try:
                shutil.rmtree(work_dir, ignore_errors=True)
            except Exception:
                pass


def _synthesize_voicepeak_sync(text: str, output_mp3_path: Path, narrator: str = DEFAULT_VOICE) -> None:
    """
    Synchronous worker to run VOICEPEAK CLI in chunks and convert/concat WAV to MP3 via ffmpeg.
    Includes per-chunk retry with exponential backoff (1.5s -> 3.0s, up to 3 attempts) and
    short inter-chunk cooldown (0.4s) to prevent transient Access Violation (3221225477) / single-instance (1) failures.
    """
    if not VOICEPEAK_PATH.exists():
        raise FileNotFoundError(f"VOICEPEAK executable not found at {VOICEPEAK_PATH}")

    output_mp3_path = Path(output_mp3_path)
    output_mp3_path.parent.mkdir(parents=True, exist_ok=True)
    timestamp = int(time.time() * 1000)
    pid = os.getpid()
    work_dir = output_mp3_path.parent / f"_vp_tmp_{pid}_{timestamp}"
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        # VOICEPEAK-only TTS preprocessing: sanitize -> acronym katakanization -> number-to-kanji normalization
        # (display script remains natural English acronyms and Arabic numerals)
        tts_text = normalize_numbers_for_tts(
            katakanize_english_for_voicepeak(sanitize_script_for_tts(text))
        )
        chunks = split_text_for_voicepeak(tts_text, max_chars=120)
        if not chunks:
            raise ValueError("No text provided for speech synthesis.")

        wav_files = []
        total_chunks = len(chunks)
        with _VOICEPEAK_LOCK:
            for idx, chunk in enumerate(chunks):
                temp_txt = work_dir / f"chunk_{idx:04d}.txt"
                temp_wav = work_dir / f"chunk_{idx:04d}.wav"
                temp_txt.write_text(chunk, encoding="utf-8")

                vp_cmd = [
                    str(VOICEPEAK_PATH),
                    "-t", str(temp_txt),
                    "-n", narrator,
                    "-o", str(temp_wav)
                ]

                last_error_msg = ""
                chunk_succeeded = False
                for attempt in range(1, VOICEPEAK_MAX_RETRIES + 1):
                    if temp_wav.exists():
                        try:
                            temp_wav.unlink()
                        except Exception:
                            pass

                    res = subprocess.run(vp_cmd, capture_output=True, text=True, check=False)
                    if res.returncode == 0 and temp_wav.exists() and temp_wav.stat().st_size > 0:
                        chunk_succeeded = True
                        break

                    err_detail = (res.stderr or res.stdout or "").strip()
                    if res.returncode != 0:
                        last_error_msg = f"VOICEPEAK failed on chunk {idx} (code {res.returncode}): {err_detail}"
                    else:
                        last_error_msg = f"VOICEPEAK produced no output file for chunk {idx}"

                    if attempt < VOICEPEAK_MAX_RETRIES:
                        backoff = (
                            VOICEPEAK_RETRY_BACKOFFS[attempt - 1]
                            if attempt - 1 < len(VOICEPEAK_RETRY_BACKOFFS)
                            else VOICEPEAK_RETRY_BACKOFFS[-1]
                        )
                        print(
                            f"  [!] {last_error_msg} — retrying chunk {idx + 1}/{total_chunks} "
                            f"(attempt {attempt + 1}/{VOICEPEAK_MAX_RETRIES}) after {backoff:.1f}s..."
                        )
                        time.sleep(backoff)

                if not chunk_succeeded:
                    raise RuntimeError(f"{last_error_msg} (after {VOICEPEAK_MAX_RETRIES} attempts)")

                wav_files.append(temp_wav)
                if idx < total_chunks - 1 and VOICEPEAK_CHUNK_COOLDOWN_SEC > 0:
                    time.sleep(VOICEPEAK_CHUNK_COOLDOWN_SEC)

        _convert_wavs_to_mp3(wav_files, output_mp3_path, work_dir)

    finally:
        # Clean up temporary working directory
        if work_dir.exists():
            try:
                shutil.rmtree(work_dir, ignore_errors=True)
            except Exception:
                pass


async def generate_speech_aivisspeech(text: str, output_path: Path, speaker_id: Optional[int] = None):
    """Generate MP3 audio from text using local AivisSpeech-Engine HTTP API and ffmpeg."""
    sid = AIVISSPEECH_SPEAKER_ID if speaker_id is None else int(speaker_id)
    print(f"[*] Step C: Synthesizing speech with AivisSpeech (speaker: {sid})...")
    t0 = time.time()
    await asyncio.to_thread(_synthesize_aivisspeech_sync, text, output_path, sid)
    elapsed = time.time() - t0
    file_size_kb = Path(output_path).stat().st_size / 1024
    print(f"  [+] Generated audio file via AivisSpeech: {output_path} ({file_size_kb:.1f} KB) in {elapsed:.2f}s")


async def generate_speech_voicepeak(text: str, output_path: Path, narrator: str = DEFAULT_VOICE):
    """Generate MP3 audio from text using local VOICEPEAK CLI and ffmpeg."""
    print(f"[*] Step C: Synthesizing speech with VOICEPEAK (narrator: {narrator})...")
    t0 = time.time()
    await asyncio.to_thread(_synthesize_voicepeak_sync, text, output_path, narrator)
    elapsed = time.time() - t0
    file_size_kb = Path(output_path).stat().st_size / 1024
    print(f"  [+] Generated audio file via VOICEPEAK: {output_path} ({file_size_kb:.1f} KB) in {elapsed:.2f}s")


async def generate_speech_edge_tts(text: str, output_path: Path, voice: str = FALLBACK_EDGE_VOICE):
    """Generate MP3 audio from text using Edge-TTS."""
    print(f"[*] Step C: Synthesizing speech with edge-tts (voice: {voice})...")
    t0 = time.time()
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(str(output_path))
    elapsed = time.time() - t0
    file_size_kb = output_path.stat().st_size / 1024
    print(f"  [+] Generated audio file via edge-tts: {output_path} ({file_size_kb:.1f} KB) in {elapsed:.2f}s")


async def generate_speech_async(
    text: str,
    output_path: Path,
    voice: str = DEFAULT_VOICE,
    engine: Optional[str] = None,
    prepend_chime: bool = True,
) -> str:
    """
    Generate MP3 audio from text, bake the transition chime (+ short silence) into the head
    of the generated MP3, and return the actual TTS engine used
    ("aivisspeech", "voicepeak", or "edge_tts").
    Default fallback chain: AivisSpeech -> VOICEPEAK -> Edge-TTS ('ja-JP-NanamiNeural').
    """
    chosen_engine = (engine or DEFAULT_TTS_ENGINE).strip().lower()
    if voice and voice.startswith("ja-JP-"):
        chosen_engine = "edge_tts"

    used_engine: Optional[str] = None

    if chosen_engine == "aivisspeech":
        try:
            await generate_speech_aivisspeech(text, output_path)
            used_engine = "aivisspeech"
        except Exception as e:
            print(f"  [!] AivisSpeech synthesis failed ({e}). Automatically falling back to VOICEPEAK ({voice or DEFAULT_VOICE})...")
            chosen_engine = "voicepeak"

    if used_engine is None and chosen_engine == "voicepeak":
        try:
            await generate_speech_voicepeak(text, output_path, narrator=voice or DEFAULT_VOICE)
            used_engine = "voicepeak"
        except Exception as e:
            print(f"  [!] VOICEPEAK synthesis failed ({e}). Automatically falling back to Edge-TTS ({FALLBACK_EDGE_VOICE})...")

    if used_engine is None:
        edge_voice = voice if (voice and voice.startswith("ja-JP-")) else FALLBACK_EDGE_VOICE
        await generate_speech_edge_tts(text, output_path, voice=edge_voice)
        used_engine = "edge_tts"

    if prepend_chime:
        await asyncio.to_thread(prepend_transition_chime_to_mp3, Path(output_path))

    return used_engine


def run_pipeline(url: str, output_mp3_path: Path, voice: str = DEFAULT_VOICE, model: str = DEFAULT_MODEL, max_pages: int = 10, engine: str = DEFAULT_TTS_ENGINE) -> dict:
    """Run full pipeline: Multipage Extract -> Rewrite -> TTS."""
    total_t0 = time.time()
    print("=" * 60)
    print("Readout PoC Pipeline Starting (with Multipage Support)")
    print(f"Target URL: {url}")
    print(f"TTS Engine: {engine}")
    print(f"Voice / Narrator: {voice}")
    print(f"LLM Model: {model}")
    print("=" * 60)

    # Step A: Multipage Extract
    extracted = extract_content_from_url(url, max_pages=max_pages)

    # Step B: Rewrite
    script_text = rewrite_for_audio(
        extracted["title"],
        extracted["content"],
        site_name=extracted.get("site_name", ""),
        model_name=model,
        published_at=extracted.get("published_at"),
    )

    # Save script text for inspection alongside MP3
    txt_path = output_mp3_path.with_suffix(".txt")
    txt_path.write_text(script_text, encoding="utf-8")
    print(f"  [+] Saved script text to: {txt_path}")

    # Step C: TTS
    used_engine = asyncio.run(generate_speech_async(script_text, output_mp3_path, voice=voice, engine=engine))

    total_time = time.time() - total_t0
    file_size_kb = output_mp3_path.stat().st_size / 1024

    result = {
        "url": url,
        "title": extracted["title"],
        "page_count": extracted.get("page_count", 1),
        "pages": extracted.get("pages", [url]),
        "original_chars": len(extracted["content"]),
        "script_chars": len(script_text),
        "script_preview": script_text[:250] + "...",
        "output_mp3": str(output_mp3_path),
        "output_txt": str(txt_path),
        "file_size_kb": file_size_kb,
        "total_time_seconds": total_time,
        "engine": used_engine,
        "voice": voice,
        "model": model,
    }

    print("=" * 60)
    print(f"Pipeline Completed Successfully in {total_time:.2f} seconds!")
    print(f"Pages Merged: {result['page_count']}")
    print(f"Audio Output: {output_mp3_path} ({file_size_kb:.1f} KB, engine={used_engine})")
    print("=" * 60)
    return result


def run_pdf_pipeline(
    pdf_bytes: bytes,
    output_mp3_path: Path,
    filename: str = "",
    voice: str = DEFAULT_VOICE,
    model: str = DEFAULT_PDF_MODEL,
    engine: str = DEFAULT_TTS_ENGINE
) -> dict:
    """Run full PDF pipeline: Multimodal Gemini rewrite -> TTS (VOICEPEAK with Edge-TTS fallback)."""
    total_t0 = time.time()
    effective_pdf_model = model if (model and not model.startswith("gpt-")) else DEFAULT_PDF_MODEL
    print("=" * 60)
    print("Readout PDF Pipeline Starting")
    print(f"Filename: {filename}")
    print(f"TTS Engine: {engine}")
    print(f"Voice / Narrator: {voice}")
    print(f"LLM Model: {effective_pdf_model}")
    print("=" * 60)

    rewritten = rewrite_pdf_for_audio(pdf_bytes, filename=filename, model_name=effective_pdf_model)
    title = rewritten["title"]
    script_text = rewritten["script_text"]

    output_mp3_path.parent.mkdir(parents=True, exist_ok=True)
    txt_path = output_mp3_path.with_suffix(".txt")
    txt_path.write_text(script_text, encoding="utf-8")
    print(f"  [+] Saved script text to: {txt_path}")

    used_engine = asyncio.run(generate_speech_async(script_text, output_mp3_path, voice=voice, engine=engine))

    total_time = time.time() - total_t0
    file_size_kb = output_mp3_path.stat().st_size / 1024

    result = {
        "title": title,
        "filename": filename,
        "script_chars": len(script_text),
        "script_preview": script_text[:250] + "...",
        "output_mp3": str(output_mp3_path),
        "output_txt": str(txt_path),
        "file_size_kb": file_size_kb,
        "total_time_seconds": total_time,
        "engine": used_engine,
        "voice": voice,
        "model": rewritten.get("model", effective_pdf_model),
    }

    print("=" * 60)
    print(f"PDF Pipeline Completed Successfully in {total_time:.2f} seconds!")
    print(f"Title: {title}")
    print(f"Audio Output: {output_mp3_path} ({file_size_kb:.1f} KB, engine={used_engine})")
    print("=" * 60)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Readout PoC: Web URL or PDF to Podcast Audio")
    parser.add_argument("target", nargs="?", default=DEFAULT_TEST_URL, help=f"Target URL or local PDF file path (default: {DEFAULT_TEST_URL})")
    parser.add_argument("--voice", default=DEFAULT_VOICE, help=f"Voice / Narrator name (default: {DEFAULT_VOICE})")
    parser.add_argument("--engine", default=DEFAULT_TTS_ENGINE, choices=["aivisspeech", "voicepeak", "edge_tts"], help=f"TTS engine (default: {DEFAULT_TTS_ENGINE})")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Gemini model (default: {DEFAULT_MODEL})")
    parser.add_argument("--max-pages", type=int, default=10, help="Max pages to crawl for web URLs (default: 10)")
    parser.add_argument("--output", default=str(BASE_DIR / "output" / "test_output.mp3"), help="Output MP3 path")
    args = parser.parse_args()

    target_path = Path(args.target)
    out_path = Path(args.output).resolve()

    if target_path.exists() and target_path.suffix.lower() == ".pdf":
        print(f"Detected local PDF file: {target_path}")
        pdf_data = target_path.read_bytes()
        run_pdf_pipeline(
            pdf_bytes=pdf_data,
            output_mp3_path=out_path,
            filename=target_path.name,
            voice=args.voice,
            engine=args.engine,
            model=args.model
        )
    else:
        run_pipeline(
            url=args.target,
            output_mp3_path=out_path,
            voice=args.voice,
            engine=args.engine,
            model=args.model,
            max_pages=args.max_pages
        )
