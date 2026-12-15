#!/usr/bin/env python3
"""
Readout - Personal Knowledge Curator: Source Discovery & Strict Verification
Crawls priority RSS/Atom feeds, OpenAlex, J-STAGE, and optional Gemini Search Grounding.
Verifies every candidate URL via real HTTP fetch + trafilatura extraction (or official API abstract),
mechanically rejecting 404s, login walls, paywalls, and insufficient body text.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

import feedparser
import requests
import trafilatura
from trafilatura.settings import use_config

import poc_pipeline
import usage_tracker


def is_search_grounding_enabled() -> bool:
    """
    Google Search Grounding is disabled by default to avoid per-query grounding charges.
    Set `READOUT_ENABLE_SEARCH_GROUNDING=1` in `.env` to opt in explicitly.
    """
    return os.getenv("READOUT_ENABLE_SEARCH_GROUNDING", "").strip().lower() in ("1", "true", "yes", "on")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
REQUEST_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
}

# Priority RSS / Atom Sources organized by editorial track (34 verified HTTP 200 full-text / OA feeds)
PRIORITY_FEEDS: List[Dict[str, Any]] = [
    # --- 経営・組織・戦略 (Core: Management / Strategy / Governance) ---
    {
        "name": "MIT Sloan Management Review",
        "url": "https://sloanreview.mit.edu/feed/",
        "category": "management",
        "track_hint": "core",
        "lang": "en",
        "domain": "sloanreview.mit.edu",
    },
    {
        "name": "Harvard Business School Working Knowledge",
        "url": "https://hbswk.hbs.edu/rss/rss.xml",
        "category": "management",
        "track_hint": "core",
        "lang": "en",
        "domain": "hbswk.hbs.edu",
    },
    {
        "name": "LSE Business Review",
        "url": "https://blogs.lse.ac.uk/businessreview/feed/",
        "category": "management",
        "track_hint": "core",
        "lang": "en",
        "domain": "blogs.lse.ac.uk",
    },
    {
        "name": "Stanford Social Innovation Review",
        "url": "https://ssir.org/site/rss_2.0",
        "category": "management",
        "track_hint": "core",
        "lang": "en",
        "domain": "ssir.org",
    },
    {
        "name": "ProMarket (Stigler Center Booth)",
        "url": "https://www.promarket.org/feed/",
        "category": "management",
        "track_hint": "core",
        "lang": "en",
        "domain": "www.promarket.org",
    },
    {
        "name": "Harvard Law CorpGov",
        "url": "https://corpgov.law.harvard.edu/feed/",
        "category": "management",
        "track_hint": "core",
        "lang": "en",
        "domain": "corpgov.law.harvard.edu",
    },
    {
        "name": "RIETI",
        "url": "https://www.rieti.go.jp/jp/rss/index.rdf",
        "category": "management",
        "track_hint": "core",
        "lang": "ja",
        "domain": "www.rieti.go.jp",
    },
    {
        "name": "One Useful Thing (Ethan Mollick)",
        "url": "https://www.oneusefulthing.org/feed",
        "category": "tech_management",
        "track_hint": "core",
        "lang": "en",
        "domain": "www.oneusefulthing.org",
    },
    {
        "name": "Kellogg Insight",
        "url": "https://insight.kellogg.northwestern.edu/feed/rss",
        "category": "management",
        "track_hint": "core",
        "lang": "en",
        "domain": "insight.kellogg.northwestern.edu",
    },
    {
        "name": "First Round Review",
        "url": "https://review.firstround.com/articles/rss/",
        "category": "management",
        "track_hint": "core",
        "lang": "en",
        "domain": "review.firstround.com",
    },
    {
        "name": "California Management Review (CMR Insights)",
        "url": "https://cmr.berkeley.edu/feed.xml",
        "category": "management",
        "track_hint": "core",
        "lang": "en",
        "domain": "cmr.berkeley.edu",
    },
    {
        "name": "Commoncog",
        "url": "https://commoncog.com/rss/",
        "category": "management",
        "track_hint": "core",
        "lang": "en",
        "domain": "commoncog.com",
    },
    # --- 企業文化・組織開発 (Core: Organization & Workplace Culture) ---
    {
        "name": "Charter (Charter Works)",
        "url": "https://www.charterworks.com/rss/",
        "category": "organization_hr",
        "track_hint": "core",
        "lang": "en",
        "domain": "www.charterworks.com",
    },
    # --- マーケティング・市場調査データ (Core: Marketing & Survey Research) ---
    {
        "name": "Ipsos",
        "url": "https://www.ipsos.com/en/rss.xml",
        "category": "marketing_research",
        "track_hint": "core",
        "lang": "en",
        "domain": "www.ipsos.com",
    },
    {
        "name": "YouGov US",
        "url": "https://today.yougov.com/rss",
        "category": "marketing_research",
        "track_hint": "core",
        "lang": "en",
        "domain": "today.yougov.com",
    },
    {
        "name": "Pew Research Center",
        "url": "https://www.pewresearch.org/feed/",
        "category": "marketing_research",
        "track_hint": "core",
        "lang": "en",
        "domain": "www.pewresearch.org",
    },
    {
        "name": "Marketing Dive",
        "url": "https://www.marketingdive.com/feeds/news/",
        "category": "marketing_research",
        "track_hint": "core",
        "lang": "en",
        "domain": "www.marketingdive.com",
    },
    {
        "name": "Gallup Workplace",
        "url": "https://news.gallup.com/topic/workplace.rss",
        "category": "marketing_research",
        "track_hint": "core",
        "lang": "en",
        "domain": "news.gallup.com",
    },
    {
        "name": "Gallup Business",
        "url": "https://news.gallup.com/topic/business.rss",
        "category": "marketing_research",
        "track_hint": "core",
        "lang": "en",
        "domain": "news.gallup.com",
    },
    {
        "name": "Think with Google",
        "url": "https://www.thinkwithgoogle.com/rss.xml",
        "category": "marketing_research",
        "track_hint": "core",
        "lang": "en",
        "domain": "www.thinkwithgoogle.com",
    },
    {
        "name": "Forrester Blogs",
        "url": "https://www.forrester.com/blogs/feed/",
        "category": "marketing_research",
        "track_hint": "core",
        "lang": "en",
        "domain": "www.forrester.com",
    },
    {
        "name": "Nielsen Norman Group",
        "url": "https://www.nngroup.com/feed/rss/",
        "category": "marketing_research",
        "track_hint": "core",
        "lang": "en",
        "domain": "www.nngroup.com",
    },
    # --- テック・AI 戦略 (Core: Tech & AI) ---
    {
        "name": "Benedict Evans",
        "url": "https://www.ben-evans.com/benedictevans?format=rss",
        "category": "tech_strategy",
        "track_hint": "core",
        "lang": "en",
        "domain": "www.ben-evans.com",
    },
    {
        "name": "IEEE Spectrum",
        "url": "https://spectrum.ieee.org/feeds/feed.rss",
        "category": "tech_strategy",
        "track_hint": "core",
        "lang": "en",
        "domain": "spectrum.ieee.org",
    },
    {
        "name": "Publickey",
        "url": "https://www.publickey1.jp/atom.xml",
        "category": "tech_strategy",
        "track_hint": "core",
        "lang": "ja",
        "domain": "www.publickey1.jp",
    },
    # --- 隣接領域・行動科学・経済・社会システム (Discovery) ---
    {
        "name": "Behavioral Scientist",
        "url": "https://behavioralscientist.org/feed/",
        "category": "behavioral_science",
        "track_hint": "discovery",
        "lang": "en",
        "domain": "behavioralscientist.org",
    },
    {
        "name": "The Conversation",
        "url": "https://theconversation.com/global/articles.atom",
        "category": "society_business",
        "track_hint": "discovery",
        "lang": "en",
        "domain": "theconversation.com",
    },
    {
        "name": "NBER Working Papers",
        "url": "https://www.nber.org/rss/new.xml",
        "category": "economics_research",
        "track_hint": "discovery",
        "lang": "en",
        "domain": "www.nber.org",
        "allow_abstract_only": True,
    },
    {
        "name": "Noahpinion",
        "url": "https://www.noahpinion.blog/feed",
        "category": "economics_policy",
        "track_hint": "discovery",
        "lang": "en",
        "domain": "www.noahpinion.blog",
    },
    {
        "name": "Freakonomics",
        "url": "https://freakonomics.com/feed/",
        "category": "behavioral_economics",
        "track_hint": "discovery",
        "lang": "en",
        "domain": "freakonomics.com",
    },
    {
        "name": "Visual Capitalist",
        "url": "https://www.visualcapitalist.com/feed/",
        "category": "data_markets",
        "track_hint": "discovery",
        "lang": "en",
        "domain": "www.visualcapitalist.com",
    },
    # --- 幅広い知的発見 (Wild Card: Data Essays & Society) ---
    {
        "name": "Our World in Data",
        "url": "https://ourworldindata.org/atom.xml",
        "category": "data_science_world",
        "track_hint": "wildcard",
        "lang": "en",
        "domain": "ourworldindata.org",
    },
    {
        "name": "Asterisk Magazine",
        "url": "https://asteriskmag.com/feed",
        "category": "progress_society",
        "track_hint": "wildcard",
        "lang": "en",
        "domain": "asteriskmag.com",
    },
    {
        "name": "Pudding.cool",
        "url": "https://pudding.cool/rss.xml",
        "category": "data_journalism",
        "track_hint": "wildcard",
        "lang": "en",
        "domain": "pudding.cool",
    },
]

PRIORITY_DOMAINS: Set[str] = {
    f["domain"].lower().replace("www.", "") for f in PRIORITY_FEEDS
} | {"openalex.org", "jstage.jst.go.jp", "doi.org"}

# Paywall / Login-wall markers (case-insensitive)
PAYWALL_TEXT_PATTERNS = [
    r"subscribe\s+to\s+(?:continue\s+)?read(?:ing)?",
    r"sign\s+in\s+to\s+(?:continue\s+)?read(?:ing)?",
    r"log\s+in\s+to\s+(?:continue\s+)?read(?:ing)?",
    r"already\s+a\s+subscriber",
    r"this\s+article\s+is\s+for\s+subscribers\s+only",
    r"become\s+a\s+member\s+to\s+read",
    r"create\s+a\s+free\s+account\s+to\s+(?:continue|read)",
    r"register\s+to\s+continue\s+reading",
    r"purchase\s+this\s+article",
    r"buy\s+this\s+article",
    r"get\s+full\s+access\s+to\s+this\s+article",
    r"unlock\s+this\s+article",
    r"有料会員限定",
    r"この記事は会員限定です",
    r"会員登録して続きを読む",
    r"ログインして続きを読む",
    r"有料記事です",
    r"定期購読.*続きを読む",
]
PAYWALL_TEXT_RE = re.compile("|".join(PAYWALL_TEXT_PATTERNS), re.IGNORECASE)

PAYWALL_HTML_PATTERNS = [
    r'"isAccessibleForFree"\s*:\s*(?:false|"False"|"false")',
    r'class="[^"]*(?:paywall-overlay|subscriber-only-wall|metered-paywall|article-paywall)[^"]*"',
]
PAYWALL_HTML_RE = re.compile("|".join(PAYWALL_HTML_PATTERNS), re.IGNORECASE)

# Domains known to be hard-paywalled
KNOWN_PAYWALL_DOMAINS = {
    "wsj.com",
    "ft.com",
    "economist.com",
    "nytimes.com",
    "nikkei.com",
    "newspicks.com",
    "hbr.org",
    "bloomberg.com",
    "barrons.com",
    "theinformation.com",
}

MIN_WEB_BODY_CHARS = 800
MIN_ACADEMIC_ABSTRACT_CHARS = 250


def normalize_url(url: str) -> str:
    """Normalize URL for deduplication (strip fragments, tracking params, trailing slash)."""
    if not url:
        return ""
    try:
        parsed = urllib.parse.urlsplit(url.strip())
        query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        filtered = [
            (k, v)
            for k, v in query_pairs
            if not k.lower().startswith("utm_")
            and k.lower() not in {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "source"}
        ]
        clean_query = urllib.parse.urlencode(filtered)
        clean_path = parsed.path.rstrip("/") or "/"
        return urllib.parse.urlunsplit(
            (parsed.scheme.lower(), parsed.netloc.lower(), clean_path, clean_query, "")
        )
    except Exception:
        return url.strip().rstrip("/")


def extract_domain(url: str) -> str:
    """Extract normalized domain without www."""
    try:
        return urllib.parse.urlparse(url).netloc.lower().replace("www.", "")
    except Exception:
        return ""


def detect_paywall(html_text: str, body_text: str, url: str = "") -> Optional[str]:
    """
    Detect whether a page is behind a paywall or login wall.
    Returns rejection reason string if paywalled, otherwise None.
    """
    domain = extract_domain(url)
    if domain in KNOWN_PAYWALL_DOMAINS:
        return f"paywall_domain ({domain})"

    # Check schema.org isAccessibleForFree: false or explicit paywall overlay
    if html_text and PAYWALL_HTML_RE.search(html_text):
        # Some sites like MIT SMR have metered paywalls where full text is still absent
        if len(body_text or "") < 2500:
            return "paywall_html_marker"

    # Check body text for explicit paywall / login prompts
    if body_text and PAYWALL_TEXT_RE.search(body_text):
        # If body is short or the paywall notice is prominent, reject
        if len(body_text) < 2800:
            return "paywall_text_detected"

    return None


def verify_and_extract_candidate(candidate: Dict[str, Any], timeout: int = 12) -> Dict[str, Any]:
    """
    Verify a candidate URL by actually fetching and extracting text (or validating official academic abstract).
    Returns updated candidate dict with:
      - verified: bool
      - status: "verified" | "rejected"
      - rejection_reason: Optional[str]
      - content: str
      - content_length: int
      - access_type: "free_full_text" | "open_abstract" | "rejected"
    """
    cand = dict(candidate)
    url = (cand.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        cand["verified"] = False
        cand["status"] = "rejected"
        cand["rejection_reason"] = "invalid_url"
        cand["access_type"] = "rejected"
        return cand

    domain = extract_domain(url)
    cand["domain"] = domain
    if domain in KNOWN_PAYWALL_DOMAINS:
        cand["verified"] = False
        cand["status"] = "rejected"
        cand["rejection_reason"] = f"paywall_domain ({domain})"
        cand["access_type"] = "rejected"
        return cand

    allow_abstract = bool(cand.get("allow_abstract_only", False))
    api_abstract = (cand.get("abstract") or "").strip()

    # For OpenAlex / J-STAGE / NBER where we already have an official API abstract,
    # still verify URL reachability (HEAD/GET) so we never recommend dead/404 links.
    try:
        resp = requests.get(url, headers=REQUEST_HEADERS, timeout=timeout, allow_redirects=True)
    except requests.exceptions.Timeout:
        cand["verified"] = False
        cand["status"] = "rejected"
        cand["rejection_reason"] = "fetch_timeout"
        cand["access_type"] = "rejected"
        return cand
    except Exception as e:
        cand["verified"] = False
        cand["status"] = "rejected"
        cand["rejection_reason"] = f"fetch_error ({type(e).__name__})"
        cand["access_type"] = "rejected"
        return cand

    if resp.status_code in (401, 402, 403):
        # Some academic sites (e.g. DOI redirects to publisher) return 403 to bots even when OA abstract exists
        if allow_abstract and len(api_abstract) >= MIN_ACADEMIC_ABSTRACT_CHARS:
            cand["verified"] = True
            cand["status"] = "verified"
            cand["rejection_reason"] = None
            cand["content"] = api_abstract
            cand["content_length"] = len(api_abstract)
            cand["access_type"] = "open_abstract"
            return cand
        cand["verified"] = False
        cand["status"] = "rejected"
        cand["rejection_reason"] = f"http_{resp.status_code}_blocked"
        cand["access_type"] = "rejected"
        return cand

    if resp.status_code >= 400:
        cand["verified"] = False
        cand["status"] = "rejected"
        cand["rejection_reason"] = f"http_{resp.status_code}"
        cand["access_type"] = "rejected"
        return cand

    # Check final redirected URL against paywall domains
    final_url = resp.url or url
    final_domain = extract_domain(final_url)
    if final_domain in KNOWN_PAYWALL_DOMAINS:
        cand["verified"] = False
        cand["status"] = "rejected"
        cand["rejection_reason"] = f"paywall_redirect ({final_domain})"
        cand["access_type"] = "rejected"
        return cand

    content_type = (resp.headers.get("content-type") or "").lower()
    if "application/pdf" in content_type:
        # If it's an academic OA PDF and we have a substantial API abstract, accept via abstract
        if allow_abstract and len(api_abstract) >= MIN_ACADEMIC_ABSTRACT_CHARS:
            cand["verified"] = True
            cand["status"] = "verified"
            cand["rejection_reason"] = None
            cand["content"] = api_abstract
            cand["content_length"] = len(api_abstract)
            cand["access_type"] = "open_abstract"
            return cand
        cand["verified"] = False
        cand["status"] = "rejected"
        cand["rejection_reason"] = "direct_pdf_without_abstract"
        cand["access_type"] = "rejected"
        return cand

    resp.encoding = resp.apparent_encoding or resp.encoding or "utf-8"
    html_text = resp.text

    # Extract main body with trafilatura
    cfg = use_config()
    cfg.set("DEFAULT", "EXTRACTION_COVERAGE", "medium")
    try:
        extracted_text = (
            trafilatura.extract(
                html_text,
                config=cfg,
                include_comments=False,
                include_tables=False,
                include_images=False,
                include_links=False,
                favor_recall=True,
            )
            or ""
        ).strip()
    except Exception:
        extracted_text = ""

    # Fill missing metadata from HTML
    try:
        meta = trafilatura.extract_metadata(html_text)
        if meta:
            if not cand.get("title") and getattr(meta, "title", None):
                cand["title"] = meta.title.strip()
            if not cand.get("author") and getattr(meta, "author", None):
                cand["author"] = meta.author.strip()
            if not cand.get("source_name") and getattr(meta, "sitename", None):
                cand["source_name"] = meta.sitename.strip()
        norm_existing = poc_pipeline.normalize_published_date(cand.get("published_at"))
        if norm_existing:
            cand["published_at"] = norm_existing
        else:
            extracted_pub = poc_pipeline.extract_published_date_from_html(html_text, metadata=meta)
            if extracted_pub:
                cand["published_at"] = extracted_pub
    except Exception:
        pass

    # Paywall check
    pw_reason = detect_paywall(html_text, extracted_text, final_url)
    if pw_reason:
        cand["verified"] = False
        cand["status"] = "rejected"
        cand["rejection_reason"] = pw_reason
        cand["access_type"] = "rejected"
        return cand

    # Decide content: extracted full text vs academic abstract
    if len(extracted_text) >= MIN_WEB_BODY_CHARS:
        cand["verified"] = True
        cand["status"] = "verified"
        cand["rejection_reason"] = None
        cand["content"] = extracted_text
        cand["content_length"] = len(extracted_text)
        cand["access_type"] = "free_full_text"
        return cand

    # Academic abstract fallback (NBER / OpenAlex / J-STAGE)
    best_abstract = api_abstract if len(api_abstract) >= len(extracted_text) else extracted_text
    if allow_abstract and len(best_abstract) >= MIN_ACADEMIC_ABSTRACT_CHARS:
        cand["verified"] = True
        cand["status"] = "verified"
        cand["rejection_reason"] = None
        cand["content"] = best_abstract
        cand["content_length"] = len(best_abstract)
        cand["access_type"] = "open_abstract"
        return cand

    cand["verified"] = False
    cand["status"] = "rejected"
    cand["rejection_reason"] = f"content_too_short ({len(extracted_text)} chars)"
    cand["access_type"] = "rejected"
    return cand


def _parse_feed_date(entry: Any) -> str:
    """Format feedparser entry published date as YYYY-MM-DD."""
    for attr in ("published_parsed", "updated_parsed"):
        val = entry.get(attr)
        if val:
            try:
                return f"{val.tm_year:04d}-{val.tm_mon:02d}-{val.tm_mday:02d}"
            except Exception:
                pass
    raw = entry.get("published") or entry.get("updated") or ""
    if raw:
        norm = poc_pipeline.normalize_published_date(str(raw))
        if norm:
            return norm
    return ""


RSS_SCAN_LIMIT = 25
RSS_MAX_PER_FEED = 4
MAX_VERIFY_CANDIDATES = 60

# Non-article RSS filter patterns (job postings, recruitment, events, webinars, notices)
NON_ARTICLE_TITLE_RE = re.compile(
    r"(?:"
    r"\b(?:we['’]re\s+hiring|now\s+hiring|job\s+opening|career\s+opportunit|call\s+for\s+(?:papers|submissions|applications)"
    r"|register\s+now|upcoming\s+webinar|join\s+our\s+webinar|live\s+webinar|event\s+announcement"
    r"|conference\s+registration|apply\s+now|fellowship\s+application|internship\s+opportunity)\b"
    r"|^(?:webinar|event|seminar|symposium|announcement|notice|job|career)\s*[:：\-]"
    r"|求人|採用情報|募集要項|スタッフ募集|インターン募集|参加者募集|ウェビナー開催|セミナー開催"
    r"|シンポジウム開催|イベント開催|開催のご案内|開催のお知らせ|公募のお知らせ|お詫びと訂正|メンテナンスのお知らせ"
    r")",
    re.IGNORECASE,
)

NON_ARTICLE_URL_RE = re.compile(
    r"/(?:events?|webinars?|careers?|jobs?|recruiting|seminars?|symposiums?|press-releases?)(?:/|$|\?)",
    re.IGNORECASE,
)

# Non-paper / short-review J-STAGE title filter patterns
JSTAGE_NON_PAPER_RE = re.compile(
    r"(?:"
    r"書評|新刊紹介|図書紹介|学会報告|大会報告|研究会報告|シンポジウム報告|年次報告|活動報告|受賞報告"
    r"|巻頭言|編集後記|編集委員会|追悼|訃報|総目次|目次|正誤表|訂正|会告|事務局から|お知らせ|座談会"
    r"|抄録集|講演要旨|ポスター発表|文献紹介"
    r"|\b(?:book\s+review|editorial|erratum|corrigendum|obituary|preface|foreword|table\s+of\s+contents)\b"
    r")",
    re.IGNORECASE,
)

# OpenAlex daily rotation query pool (18 queries: 6 Core / 6 Discovery / 6 Wild Card)
OPENALEX_QUERY_POOL: List[Tuple[str, str]] = [
    # Core (6)
    ("organizational strategy decision making innovation", "core"),
    ("consumer behavior marketing research field experiment", "core"),
    ("pricing strategy brand equity customer retention empirical", "core"),
    ("corporate governance executive leadership firm performance", "core"),
    ("generative artificial intelligence workplace productivity organizations", "core"),
    ("survey methodology market research causal inference", "core"),
    # Discovery (6)
    ("collective intelligence complex systems adaptation", "discovery"),
    ("behavioral economics nudge choice architecture field study", "discovery"),
    ("social norms trust cooperation institutions", "discovery"),
    ("judgment decision making cognitive bias heuristics", "discovery"),
    ("labor markets automation skills economic transition", "discovery"),
    ("network effects platform competition digital economy", "discovery"),
    # Wild Card (6)
    ("history of science urban evolution ecology", "wildcard"),
    ("cultural evolution language history human cognition", "wildcard"),
    ("infrastructure energy transition industrial history", "wildcard"),
    ("sleep neuroscience memory learning longitudinal", "wildcard"),
    ("biodiversity ecosystem resilience climate adaptation", "wildcard"),
    ("demography aging longevity public health trends", "wildcard"),
]

# J-STAGE daily rotation query pool (15 queries: 5 Core / 5 Discovery / 5 Wild Card)
JSTAGE_QUERY_POOL: List[Tuple[str, str]] = [
    # Core (5)
    ("組織 意思決定 経営戦略", "core"),
    ("マーケティング 消費者行動 リサーチ", "core"),
    ("イノベーション 組織学習 動的ケイパビリティ", "core"),
    ("ブランド 価格戦略 購買行動 実証", "core"),
    ("生成AI 生産性 組織変革 業務", "core"),
    # Discovery (5)
    ("行動経済学 社会心理学 意思決定", "discovery"),
    ("人的資本 労働市場 働き方 実証分析", "discovery"),
    ("プラットフォーム ネットワーク外部性 競争戦略", "discovery"),
    ("社会関係資本 信頼 協力行動 実験", "discovery"),
    ("因果推論 フィールド実験 政策評価", "discovery"),
    # Wild Card (5)
    ("科学史 認知科学 複雑系", "wildcard"),
    ("都市計画 交通 人口動態 歴史", "wildcard"),
    ("生態系 進化 生物多様性 ネットワーク", "wildcard"),
    ("睡眠 記憶 脳科学 学習", "wildcard"),
    ("技術史 エネルギー インフラ 社会変容", "wildcard"),
]


def is_non_article_rss_item(title: str, url: str = "") -> bool:
    """Return True if an RSS item is a job posting, recruitment notice, or event/webinar announcement."""
    if title and NON_ARTICLE_TITLE_RE.search(title.strip()):
        return True
    if url and NON_ARTICLE_URL_RE.search(url.strip()):
        return True
    return False


def is_non_paper_jstage_title(title: str) -> bool:
    """Return True if a J-STAGE title is a book review, conference report, preface, editorial note, etc."""
    cleaned = (title or "").strip()
    if len(cleaned) < 4:
        return True
    return bool(JSTAGE_NON_PAPER_RE.search(cleaned))


def _resolve_rotation_date(target_date: Optional[str] = None) -> date:
    """Resolve YYYY-MM-DD target_date string to a date object, defaulting to today (JST)."""
    if target_date:
        try:
            return datetime.strptime(target_date[:10], "%Y-%m-%d").date()
        except ValueError:
            pass
    return datetime.now(timezone(timedelta(hours=9))).date()


def select_daily_queries(
    pool: List[Tuple[str, str]],
    per_track: int = 2,
    target_date: Optional[str] = None,
) -> List[Tuple[str, str]]:
    """
    Deterministically rotate queries by date (JST), selecting `per_track` queries
    per track (core / discovery / wildcard) from `pool`.
    """
    ref_date = _resolve_rotation_date(target_date)
    ordinal = ref_date.toordinal()
    by_track: Dict[str, List[Tuple[str, str]]] = {"core": [], "discovery": [], "wildcard": []}
    for q, track in pool:
        by_track.setdefault(track, []).append((q, track))

    selected: List[Tuple[str, str]] = []
    for track in ("core", "discovery", "wildcard"):
        items = by_track.get(track) or []
        if not items:
            continue
        count = min(per_track, len(items))
        start = (ordinal * count) % len(items)
        for i in range(count):
            selected.append(items[(start + i) % len(items)])
    return selected


def interleave_candidates_round_robin(
    candidates: List[Dict[str, Any]],
    target_date: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Group candidates by `source_name`, normalize feed order deterministically
    (PRIORITY_FEEDS order first, then insertion order), rotate the starting source
    by `target_date` (JST), and interleave in round-robin order (1st item from every
    source, then 2nd item from every source, ...).
    """
    if len(candidates) <= 1:
        return list(candidates)

    groups: Dict[str, List[Dict[str, Any]]] = {}
    for cand in candidates:
        key = (cand.get("source_name") or cand.get("domain") or "unknown").strip() or "unknown"
        groups.setdefault(key, []).append(cand)

    feed_order = {f["name"]: idx for idx, f in enumerate(PRIORITY_FEEDS)}
    default_rank = len(PRIORITY_FEEDS)
    source_keys = list(groups.keys())
    source_keys.sort(key=lambda name: feed_order.get(name, default_rank))

    ref_date = _resolve_rotation_date(target_date)
    offset = ref_date.toordinal() % len(source_keys)
    rotated_keys = source_keys[offset:] + source_keys[:offset]

    interleaved: List[Dict[str, Any]] = []
    max_depth = max(len(groups[k]) for k in rotated_keys)
    for depth in range(max_depth):
        for k in rotated_keys:
            bucket = groups[k]
            if depth < len(bucket):
                interleaved.append(bucket[depth])
    return interleaved


def fetch_priority_rss_candidates(
    max_per_feed: int = RSS_MAX_PER_FEED,
    scan_limit: int = RSS_SCAN_LIMIT,
    excluded_urls: Optional[Set[str]] = None,
    excluded_titles: Optional[Set[str]] = None,
) -> List[Dict[str, Any]]:
    """
    Fetch recent unread items from priority RSS/Atom feeds in parallel.
    Scans up to `scan_limit` entries per feed, skipping non-article announcements
    and already-seen/skipped URLs & titles, returning up to `max_per_feed` fresh items per feed.
    """
    candidates: List[Dict[str, Any]] = []
    norm_excluded_urls = {normalize_url(u) for u in (excluded_urls or ()) if u}
    norm_excluded_titles = {t.strip().lower() for t in (excluded_titles or ()) if isinstance(t, str) and t.strip()}

    def _fetch_one(feed_cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        seen_local_urls: Set[str] = set()
        try:
            resp = requests.get(feed_cfg["url"], headers=REQUEST_HEADERS, timeout=10)
            if resp.status_code >= 400:
                print(f"  [Curator/RSS] {feed_cfg['name']} HTTP {resp.status_code}")
                return items
            parsed = feedparser.parse(resp.content)
            for entry in (parsed.entries or [])[:scan_limit]:
                if len(items) >= max_per_feed:
                    break
                link = (entry.get("link") or "").strip()
                title = (entry.get("title") or "").strip()
                if not link or not title:
                    continue
                if not link.startswith(("http://", "https://")):
                    link = urllib.parse.urljoin(feed_cfg["url"], link)
                if not link.startswith(("http://", "https://")):
                    continue
                if is_non_article_rss_item(title, link):
                    continue
                n_link = normalize_url(link)
                n_title = title.lower()
                if not n_link or n_link in seen_local_urls:
                    continue
                if n_link in norm_excluded_urls or (n_title and n_title in norm_excluded_titles):
                    continue
                seen_local_urls.add(n_link)
                summary = re.sub(r"<[^>]+>", " ", entry.get("summary") or entry.get("description") or "")
                summary = re.sub(r"\s+", " ", summary).strip()
                author = (entry.get("author") or "").strip()
                items.append(
                    {
                        "title": title,
                        "url": link,
                        "source_name": feed_cfg["name"],
                        "author": author,
                        "published_at": _parse_feed_date(entry),
                        "category": feed_cfg["category"],
                        "track_hint": feed_cfg["track_hint"],
                        "lang": feed_cfg["lang"],
                        "abstract": summary,
                        "allow_abstract_only": bool(feed_cfg.get("allow_abstract_only", False)),
                        "discovery_channel": "priority_rss",
                    }
                )
        except Exception as e:
            print(f"  [Curator/RSS] Error fetching {feed_cfg['name']}: {e}")
        return items

    with ThreadPoolExecutor(max_workers=10) as ex:
        futures = [ex.submit(_fetch_one, cfg) for cfg in PRIORITY_FEEDS]
        for fut in as_completed(futures):
            candidates.extend(fut.result())

    print(f"[Curator/Sources] Priority RSS fetched {len(candidates)} raw candidates (scan_limit={scan_limit})")
    return candidates


def _reconstruct_openalex_abstract(inv_index: Optional[Dict[str, List[int]]]) -> str:
    """Reconstruct plain-text abstract from OpenAlex abstract_inverted_index."""
    if not inv_index or not isinstance(inv_index, dict):
        return ""
    pos_map: Dict[int, str] = {}
    for word, positions in inv_index.items():
        for pos in positions:
            pos_map[pos] = word
    if not pos_map:
        return ""
    return " ".join(pos_map[i] for i in sorted(pos_map.keys()))


def fetch_openalex_candidates(
    queries: List[Tuple[str, str]],
    per_query: int = 3,
) -> List[Dict[str, Any]]:
    """
    Search OpenAlex free academic API for open-access works.
    queries: list of (query_string, track_hint)
    """
    candidates: List[Dict[str, Any]] = []
    for query, track_hint in queries:
        try:
            params = {
                "search": query,
                "filter": "open_access.is_oa:true,has_abstract:true,from_publication_date:2022-01-01",
                "sort": "cited_by_count:desc",
                "per-page": per_query,
                "mailto": "readout-curator@local.dev",
            }
            resp = requests.get(
                "https://api.openalex.org/works",
                params=params,
                headers={"User-Agent": "ReadoutCurator/1.0 (mailto:readout-curator@local.dev)"},
                timeout=12,
            )
            if resp.status_code != 200:
                continue
            data = resp.json()
            for work in data.get("results", []):
                title = (work.get("title") or "").strip()
                if not title:
                    continue
                oa_url = (work.get("open_access") or {}).get("oa_url")
                primary_loc = work.get("primary_location") or {}
                landing_url = primary_loc.get("landing_page_url")
                doi = work.get("doi")
                url = landing_url or oa_url or doi
                if not url:
                    continue
                abstract = _reconstruct_openalex_abstract(work.get("abstract_inverted_index"))
                if len(abstract) < MIN_ACADEMIC_ABSTRACT_CHARS:
                    continue
                authors = [
                    (a.get("author") or {}).get("display_name", "")
                    for a in (work.get("authorships") or [])[:3]
                ]
                authors_str = ", ".join(a for a in authors if a)
                source_title = ((primary_loc.get("source") or {}).get("display_name") or "OpenAlex OA")
                pub_date = work.get("publication_date") or str(work.get("publication_year") or "")
                candidates.append(
                    {
                        "title": title,
                        "url": url,
                        "source_name": f"{source_title} (OpenAlex)",
                        "author": authors_str,
                        "published_at": pub_date,
                        "category": "academic_openalex",
                        "track_hint": track_hint,
                        "lang": "en",
                        "abstract": abstract,
                        "allow_abstract_only": True,
                        "discovery_channel": "openalex_api",
                    }
                )
        except Exception as e:
            print(f"  [Curator/OpenAlex] Query '{query}' failed: {e}")
    print(f"[Curator/Sources] OpenAlex fetched {len(candidates)} raw candidates")
    return candidates


def fetch_jstage_candidates(
    queries: List[Tuple[str, str]],
    per_query: int = 3,
    pubyearfrom: int = 2020,
) -> List[Dict[str, Any]]:
    """
    Search J-STAGE free public API for Japanese academic papers (`pubyearfrom=2020`),
    filtering out book reviews, conference reports, prefaces, editorial notes, and other non-papers.
    queries: list of (japanese_query, track_hint)
    """
    candidates: List[Dict[str, Any]] = []
    ns = {
        "atom": "http://www.w3.org/2005/Atom",
        "prism": "http://prismstandard.org/namespaces/basic/2.0/",
    }
    fetch_count = max(per_query * 3, 6)
    for query, track_hint in queries:
        try:
            params = {
                "service": "3",
                "text": query,
                "count": str(fetch_count),
                "pubyearfrom": str(pubyearfrom),
            }
            resp = requests.get(
                "https://api.jstage.jst.go.jp/searchapi/do",
                params=params,
                headers={"User-Agent": USER_AGENT},
                timeout=12,
            )
            if resp.status_code != 200:
                continue
            root = ET.fromstring(resp.content)
            added_for_query = 0
            for entry in root.findall("atom:entry", ns):
                if added_for_query >= per_query:
                    break
                title_el = entry.find("atom:title", ns)
                link_el = entry.find("atom:link", ns)
                title = (title_el.text or "").strip() if title_el is not None else ""
                url = (link_el.attrib.get("href", "") or "").strip() if link_el is not None else ""
                if not title or not url:
                    continue
                if is_non_paper_jstage_title(title):
                    continue
                author_els = entry.findall("atom:author/atom:name", ns)
                authors = ", ".join((a.text or "").strip() for a in author_els[:3] if a.text)
                pub_el = entry.find("prism:publicationName", ns)
                pub_name = (pub_el.text or "").strip() if pub_el is not None else "J-STAGE"
                year_el = entry.find("prism:publicationDate", ns)
                pub_date = (year_el.text or "").strip() if year_el is not None else ""
                summary_el = entry.find("atom:summary", ns)
                summary = (summary_el.text or "").strip() if summary_el is not None else ""
                candidates.append(
                    {
                        "title": title,
                        "url": url,
                        "source_name": f"{pub_name} (J-STAGE)",
                        "author": authors,
                        "published_at": pub_date,
                        "category": "academic_jstage",
                        "track_hint": track_hint,
                        "lang": "ja",
                        "abstract": summary,
                        "allow_abstract_only": True,
                        "discovery_channel": "jstage_api",
                    }
                )
                added_for_query += 1
        except Exception as e:
            print(f"  [Curator/J-STAGE] Query '{query}' failed: {e}")
    print(f"[Curator/Sources] J-STAGE fetched {len(candidates)} raw candidates")
    return candidates


def fetch_gemini_grounding_candidates(
    track_prompts: List[Tuple[str, str]],
) -> List[Dict[str, Any]]:
    """
    Use Gemini Google Search Grounding (if available in SDK & API key) to discover
    free-access essays/articles from unknown/adjacent sources (English & Japanese).
    Gracefully returns [] if unavailable.
    """
    if not poc_pipeline.GEMINI_API_KEY:
        return []

    candidates: List[Dict[str, Any]] = []
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=poc_pipeline.GEMINI_API_KEY)
        search_tool = types.Tool(google_search=types.GoogleSearch())
    except Exception as e:
        print(f"  [Curator/Grounding] Google Search Grounding unavailable: {e}")
        return []

    grounding_model = "gemini-3.5-flash-lite"
    for prompt_text, track_hint in track_prompts:
        try:
            resp = client.models.generate_content(
                model=grounding_model,
                contents=prompt_text,
                config=types.GenerateContentConfig(
                    tools=[search_tool],
                    temperature=0.4,
                    thinking_config=types.ThinkingConfig(thinking_budget=0),
                ),
            )
            usage_tracker.log_gemini_response(
                resp,
                model=grounding_model,
                app="Readout",
                feature="curator_grounding",
            )
            # Extract real grounded URLs from grounding_metadata (never trust hallucinated URLs)
            g_chunks = []
            if resp.candidates:
                gmeta = getattr(resp.candidates[0], "grounding_metadata", None)
                if gmeta and getattr(gmeta, "grounding_chunks", None):
                    g_chunks = gmeta.grounding_chunks

            for ch in g_chunks[:4]:
                web = getattr(ch, "web", None)
                if not web:
                    continue
                uri = getattr(web, "uri", None) or ""
                title = getattr(web, "title", None) or ""
                if not uri.startswith(("http://", "https://")):
                    continue
                # Note: grounding redirect URLs will be resolved during verify_and_extract_candidate
                candidates.append(
                    {
                        "title": title.strip() or "Web Article",
                        "url": uri.strip(),
                        "source_name": title.strip() or "Web Discovery",
                        "author": "",
                        "published_at": "",
                        "category": "web_grounding",
                        "track_hint": track_hint,
                        "lang": "ja" if any("\u3040" <= c <= "\u9fff" for c in title) else "en",
                        "abstract": "",
                        "allow_abstract_only": False,
                        "discovery_channel": "gemini_grounding",
                    }
                )
        except Exception as e:
            print(f"  [Curator/Grounding] Search failed for {track_hint}: {e}")

    print(f"[Curator/Sources] Gemini Grounding fetched {len(candidates)} raw candidates")
    return candidates


def collect_and_verify_candidates(
    seen_urls: Set[str],
    seen_titles: Set[str],
    core_preference_summary: str = "",
    enable_grounding: Optional[bool] = None,
    max_verify_workers: int = 8,
    skipped_urls: Optional[Set[str]] = None,
    rotation_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Run full multi-source collection and strict Python-side verification.
    `enable_grounding` defaults to `None` -> disabled unless `READOUT_ENABLE_SEARCH_GROUNDING=1` is set in env.
    Returns:
      {
        "verified": [ ... ],
        "rejected": [ ... ],
        "new_sources_discovered": [ ... ],
        "stats": { ... },
      }
    """
    use_grounding = (
        is_search_grounding_enabled() if enable_grounding is None else bool(enable_grounding)
    )
    norm_seen_urls = {normalize_url(u) for u in seen_urls if u}
    norm_skipped_urls = {normalize_url(u) for u in (skipped_urls or ()) if u}
    norm_seen_titles = {t.strip().lower() for t in seen_titles if t}
    all_excluded_urls = norm_seen_urls | norm_skipped_urls

    raw_candidates: List[Dict[str, Any]] = []

    # 1. Priority RSS feeds (scan up to 25 entries, skip seen/skipped & non-articles, take top 4 unread)
    raw_candidates.extend(
        fetch_priority_rss_candidates(
            max_per_feed=RSS_MAX_PER_FEED,
            scan_limit=RSS_SCAN_LIMIT,
            excluded_urls=all_excluded_urls,
            excluded_titles=norm_seen_titles,
        )
    )

    # 2. OpenAlex free academic API (daily rotation over 18-query pool)
    openalex_queries = select_daily_queries(OPENALEX_QUERY_POOL, per_track=2, target_date=rotation_date)
    raw_candidates.extend(fetch_openalex_candidates(openalex_queries, per_query=3))

    # 3. J-STAGE Japanese free academic API (daily rotation over 15-query pool, pubyearfrom=2020)
    jstage_queries = select_daily_queries(JSTAGE_QUERY_POOL, per_track=2, target_date=rotation_date)
    raw_candidates.extend(fetch_jstage_candidates(jstage_queries, per_query=2, pubyearfrom=2020))

    # 4. Optional Gemini Google Search Grounding (disabled by default unless READOUT_ENABLE_SEARCH_GROUNDING=1)
    # Note: Wild Card grounding prompt deliberately omits core_preference_summary!
    if use_grounding:
        core_hint = (
            f"特に以下の関心軸に関連する無料公開の長文解説・調査記事を探してください: {core_preference_summary[:250]}"
            if core_preference_summary
            else "経営戦略・組織論・マーケティングリサーチ・意思決定に関する無料公開の長文解説記事を探してください。"
        )
        grounding_prompts = [
            (
                f"{core_hint}\n"
                "有料会員限定やペイウォール記事は除外し、誰でも全文読める日本語または英語の良質な記事を3件見つけて要約してください。",
                "core",
            ),
            (
                "科学史、生態学、都市論、認知科学、技術史、芸術・文化など、ビジネス以外の分野で知的好奇心を強く刺激する"
                "無料公開の長文エッセイや解説記事（日本語または英語）を3件見つけて要約してください。",
                "wildcard",
            ),
        ]
        raw_candidates.extend(fetch_gemini_grounding_candidates(grounding_prompts))

    # Deduplicate by normalized URL and exclude already-seen / 30-day skipped URLs & titles
    deduped: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    seen_in_batch: Set[str] = set()

    for cand in raw_candidates:
        n_url = normalize_url(cand.get("url", ""))
        n_title = (cand.get("title") or "").strip().lower()
        if not n_url or n_url in seen_in_batch:
            continue
        seen_in_batch.add(n_url)

        if n_url in norm_skipped_urls and n_url not in norm_seen_urls:
            r = dict(cand)
            r["verified"] = False
            r["status"] = "rejected"
            r["rejection_reason"] = "skipped_recently"
            r["access_type"] = "rejected"
            rejected.append(r)
            continue

        if n_url in norm_seen_urls or (n_title and n_title in norm_seen_titles):
            r = dict(cand)
            r["verified"] = False
            r["status"] = "rejected"
            r["rejection_reason"] = "already_seen"
            r["access_type"] = "rejected"
            rejected.append(r)
            continue

        deduped.append(cand)

    # Cap verification batch to MAX_VERIFY_CANDIDATES (60), balanced across tracks (20 each)
    # while ensuring rotated OpenAlex & J-STAGE candidates get represented alongside priority RSS.
    if len(deduped) > MAX_VERIFY_CANDIDATES:
        by_track: Dict[str, List[Dict[str, Any]]] = {"core": [], "discovery": [], "wildcard": []}
        for c in deduped:
            t = c.get("track_hint", "discovery")
            by_track.setdefault(t, []).append(c)
        per_track_quota = MAX_VERIFY_CANDIDATES // 3
        balanced: List[Dict[str, Any]] = []
        overflow: List[Dict[str, Any]] = []
        for t in ("core", "discovery", "wildcard"):
            track_items = by_track.get(t, [])
            oa_items = [c for c in track_items if c.get("discovery_channel") == "openalex_api"]
            js_items = [c for c in track_items if c.get("discovery_channel") == "jstage_api"]
            other_items = interleave_candidates_round_robin(
                [
                    c for c in track_items
                    if c.get("discovery_channel") not in ("openalex_api", "jstage_api")
                ],
                target_date=rotation_date,
            )
            chosen: List[Dict[str, Any]] = []
            # Reserve up to 2 OpenAlex + 2 J-STAGE per track, fill remaining 16+ from round-robin RSS/other
            chosen.extend(oa_items[:2])
            chosen.extend(js_items[:2])
            rem = per_track_quota - len(chosen)
            chosen.extend(other_items[:rem])
            # Backfill within track if still under per_track_quota
            leftovers = other_items[rem:] + oa_items[2:] + js_items[2:]
            if len(chosen) < per_track_quota and leftovers:
                need = per_track_quota - len(chosen)
                chosen.extend(leftovers[:need])
                leftovers = leftovers[need:]
            balanced.extend(chosen)
            overflow.extend(leftovers)
        if len(balanced) < MAX_VERIFY_CANDIDATES and overflow:
            balanced.extend(overflow[: MAX_VERIFY_CANDIDATES - len(balanced)])
        deduped = balanced[:MAX_VERIFY_CANDIDATES]

    verified: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max_verify_workers) as ex:
        futures = [ex.submit(verify_and_extract_candidate, c) for c in deduped]
        for fut in as_completed(futures):
            res = fut.result()
            if res.get("verified"):
                verified.append(res)
            else:
                rejected.append(res)

    # Identify newly discovered sources outside priority list
    new_sources: Set[str] = set()
    for c in verified:
        dom = (c.get("domain") or extract_domain(c.get("url", ""))).lower()
        if dom and dom not in PRIORITY_DOMAINS:
            new_sources.add(f"{c.get('source_name', dom)} ({dom})")

    stats = {
        "raw_collected": len(raw_candidates),
        "deduped_checked": len(deduped),
        "verified_count": len(verified),
        "rejected_count": len(rejected),
        "shortfall_warning": (
            f"検証通過候補が {len(verified)} 件（目標15件未満）でした。"
            if len(verified) < 15
            else None
        ),
    }
    print(
        f"[Curator/Sources] Verification complete: "
        f"{len(verified)} verified, {len(rejected)} rejected (raw={len(raw_candidates)})"
    )
    return {
        "verified": verified,
        "rejected": rejected,
        "new_sources_discovered": sorted(new_sources),
        "stats": stats,
    }
