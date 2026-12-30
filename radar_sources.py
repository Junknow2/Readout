#!/usr/bin/env python3
"""
Readout Radar - Data Sources, Rotation & Deduplication Helpers
Collects candidates from 3 complementary systems:
  1. Specialist RSS feeds (24 verified clean feeds across discovery & consumer_client + Show HN keyword-filtered)
  2. Google News RSS (free EN/JA query rotation: 8 queries/day)
  3. Tavily API (basic depth, max_results=8, strictly capped at <= 6 queries/run)

Never logs or exposes TAVILY_API_KEY.
"""

from __future__ import annotations

import html
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qsl, quote_plus, urlencode, urlparse, urlunparse

import feedparser
import lxml.html
import requests
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
DEV_DIR = BASE_DIR.parent
LIFELOG_DIR = DEV_DIR / "LifeLog"

for _env_file in (BASE_DIR / ".env", DEV_DIR / ".env", LIFELOG_DIR / ".env"):
    if _env_file.exists():
        load_dotenv(_env_file, override=False)

JST = timezone(timedelta(hours=9))

MAX_TAVILY_QUERIES = 6
TAVILY_MAX_RESULTS = 8

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36 ReadoutRadar/1.0"
    ),
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, application/json, */*;q=0.8",
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
}

RADAR_LENSES: List[str] = [
    "発想・仕組み",
    "新しい行動計測",
    "副産物データ転用",
    "ニッチ独自データ",
    "データ流通",
    "生活者・消費財現場",
]

# Verified clean RSS/Atom feeds ONLY (AdExchanger / ExchangeWire / Agenda Note explicitly excluded)
SPECIALIST_FEEDS: List[Dict[str, Any]] = [
    # --- 発想・ユニーク計測枠 (discovery): 19 RSS + Show HN ---
    {"name": "The Pudding", "category": "discovery", "kind": "rss", "url": "https://pudding.cool/rss.xml", "limit": 8},
    {"name": "FlowingData", "category": "discovery", "kind": "rss", "url": "https://flowingdata.com/feed/", "limit": 10},
    {"name": "Quantified Self", "category": "discovery", "kind": "rss", "url": "https://thequantifiedself.substack.com/feed", "limit": 8},
    {"name": "Our World in Data", "category": "discovery", "kind": "rss", "url": "https://ourworldindata.org/atom.xml", "limit": 6},
    {"name": "Zooniverse Blog", "category": "discovery", "kind": "rss", "url": "https://blog.zooniverse.org/feed/", "limit": 8},
    {"name": "SciStarter Blog", "category": "discovery", "kind": "rss", "url": "https://blog.scistarter.org/feed/", "limit": 8},
    {"name": "Rest of World", "category": "discovery", "kind": "rss", "url": "https://restofworld.org/feed/latest/", "limit": 10},
    {"name": "Core77", "category": "discovery", "kind": "rss", "url": "https://feeds.feedburner.com/core77/blog", "limit": 8},
    {"name": "Yanko Design", "category": "discovery", "kind": "rss", "url": "https://www.yankodesign.com/feed/", "limit": 8},
    {"name": "Fast Company", "category": "discovery", "kind": "rss", "url": "https://www.fastcompany.com/latest/rss", "limit": 8},
    {"name": "TechCrunch", "category": "discovery", "kind": "rss", "url": "https://techcrunch.com/feed/", "limit": 8},
    {"name": "Wired", "category": "discovery", "kind": "rss", "url": "https://www.wired.com/feed/rss", "limit": 8},
    {"name": "MIT Technology Review", "category": "discovery", "kind": "rss", "url": "https://www.technologyreview.com/feed/", "limit": 8},
    {"name": "IEEE Spectrum", "category": "discovery", "kind": "rss", "url": "https://spectrum.ieee.org/feeds/feed.rss", "limit": 8},
    {"name": "404 Media", "category": "discovery", "kind": "rss", "url": "https://www.404media.co/rss/", "limit": 8},
    {"name": "Ars Technica", "category": "discovery", "kind": "rss", "url": "https://feeds.arstechnica.com/arstechnica/index", "limit": 8},
    {"name": "The Verge", "category": "discovery", "kind": "rss", "url": "https://www.theverge.com/rss/index.xml", "limit": 6},
    {"name": "Kottke", "category": "discovery", "kind": "rss", "url": "https://feeds.kottke.org/main", "limit": 8},
    {"name": "GIGAZINE", "category": "discovery", "kind": "rss", "url": "https://gigazine.net/news/rss_2.0/", "limit": 10},
    {
        "name": "Show HN",
        "category": "discovery",
        "kind": "hn_algolia",
        "url": "https://hn.algolia.com/api/v1/search_by_date?tags=show_hn&hitsPerPage=80",
        "limit": 12,
    },
    # --- 生活者・消費財×クライアント現場枠 (consumer_client): 5 clean feeds ---
    {"name": "Grocery Dive", "category": "consumer_client", "kind": "rss", "url": "https://www.grocerydive.com/feeds/news/", "limit": 10},
    {"name": "Modern Retail", "category": "consumer_client", "kind": "rss", "url": "https://www.modernretail.co/feed/", "limit": 10},
    {"name": "Retail Dive", "category": "consumer_client", "kind": "rss", "url": "https://www.retaildive.com/feeds/news/", "limit": 10},
    {"name": "DCSオンライン", "category": "consumer_client", "kind": "rss", "url": "https://diamond-rm.net/feed/", "limit": 10},
    {"name": "流通ニュース", "category": "consumer_client", "kind": "rss", "url": "https://www.ryutsuu.biz/feed", "limit": 12},
]

SHOW_HN_KEYWORD_RE = re.compile(
    r"\b("
    r"data|dataset|datasets|track|tracker|tracking|sensor|sensors|measure|measurement|"
    r"survey|surveys|crowdsource|crowdsourced|crowdsourcing|map|mapping|monitor|"
    r"receipt|receipts|retail|consumer|behavior|behaviour|wearable|telemetry|"
    r"sleep|acoustic|habit|panel|poll|scan|price|prices|citizen\s+science|quantified"
    r")\b",
    re.IGNORECASE,
)

# Google News RSS rotating query pools (daily selection: 4 discovery + 4 consumer_client = 8 queries)
GOOGLE_NEWS_DISCOVERY_POOL: List[Dict[str, str]] = [
    {
        "name": "GNews EN: Citizen Science",
        "category": "discovery",
        "query": '("citizen science" OR "participatory research" OR "crowdsourced dataset") (data OR app OR study OR map)',
        "hl": "en-US", "gl": "US", "ceid": "US:en",
    },
    {
        "name": "GNews EN: Wearable & Passive Sensing",
        "category": "discovery",
        "query": '("wearable" OR "contactless sensor" OR "acoustic sensor" OR "passive sensing") (behavior OR sleep OR study OR data)',
        "hl": "en-US", "gl": "US", "ceid": "US:en",
    },
    {
        "name": "GNews EN: Exhaust & Proxy Data",
        "category": "discovery",
        "query": '("exhaust data" OR "proxy data" OR "wastewater" OR "satellite imagery" OR "receipt data") (behavior OR consumer OR city OR demand)',
        "hl": "en-US", "gl": "US", "ceid": "US:en",
    },
    {
        "name": "GNews EN: Gamified & Pain-Point Data",
        "category": "discovery",
        "query": '("gamified" OR "game" OR "photo log" OR "community app") (dataset OR crowdsourced OR tracking OR users)',
        "hl": "en-US", "gl": "US", "ceid": "US:en",
    },
    {
        "name": "GNews JA: 市民科学・参加型データ",
        "category": "discovery",
        "query": '("市民科学" OR "参加型" OR "クラウドソーシング" OR "コミュニティ") ("データ収集" OR "データセット" OR "調査" OR "計測")',
        "hl": "ja", "gl": "JP", "ceid": "JP:ja",
    },
    {
        "name": "GNews JA: 非接触・日常行動計測",
        "category": "discovery",
        "query": '("非接触" OR "ウェアラブル" OR "センシング" OR "音声解析" OR "日常ログ") ("行動計測" OR "行動データ" OR "実証" OR "生活")',
        "hl": "ja", "gl": "JP", "ceid": "JP:ja",
    },
    {
        "name": "GNews JA: 副産物データ・レシート転用",
        "category": "discovery",
        "query": '("副産物" OR "レシート" OR "廃棄物" OR "水道" OR "スマートメーター") ("データ活用" OR "独自データ" OR "推定" OR "検知")',
        "hl": "ja", "gl": "JP", "ceid": "JP:ja",
    },
    {
        "name": "GNews EN: Data Cooperative & Licensing",
        "category": "discovery",
        "query": '("data cooperative" OR "paid for your data" OR "data dividend" OR "licensing dataset") (consumer OR users OR behavioral OR real-world)',
        "hl": "en-US", "gl": "US", "ceid": "US:en",
    },
]

GOOGLE_NEWS_CONSUMER_POOL: List[Dict[str, str]] = [
    {
        "name": "GNews JA: 消費財スマートパッケージ/QR",
        "category": "consumer_client",
        "query": '("消費財" OR "食品メーカー" OR "飲料メーカー" OR "日用品" OR "化粧品") ("QR" OR "スマートパッケージ" OR "診断アプリ" OR "コミュニティ" OR "ファンコミュニティ") データ',
        "hl": "ja", "gl": "JP", "ceid": "JP:ja",
    },
    {
        "name": "GNews JA: 使用シーン計測・家事/調理/肌",
        "category": "consumer_client",
        "query": '("冷蔵庫" OR "調理" OR "スキンケア" OR "家事" OR "洗面") ("センサー" OR "カメラ" OR "診断" OR "行動データ" OR "計測")',
        "hl": "ja", "gl": "JP", "ceid": "JP:ja",
    },
    {
        "name": "GNews JA: 店舗内行動・店頭データ活用",
        "category": "consumer_client",
        "query": '("棚" OR "店舗内" OR "売場" OR "店頭" OR "来店客") ("ID-POS" OR "動線" OR "視線" OR "迷い" OR "AIカメラ" OR "購買データ") -広告配信 -リテールメディア枠',
        "hl": "ja", "gl": "JP", "ceid": "JP:ja",
    },
    {
        "name": "GNews JA: 返品・不満データ・商品開発",
        "category": "consumer_client",
        "query": '("商品開発" OR "営業" OR "棚割" OR "返品" OR "顧客の声") ("購買データ" OR "ID-POS" OR "口コミ" OR "行動データ" OR "現場") 活用',
        "hl": "ja", "gl": "JP", "ceid": "JP:ja",
    },
    {
        "name": "GNews EN: CPG Smart Packaging & First-Party",
        "category": "consumer_client",
        "query": '("CPG" OR "FMCG" OR "consumer brand") ("smart packaging" OR "QR code" OR "connected appliance" OR "diagnostic app") data -adtech -ROAS',
        "hl": "en-US", "gl": "US", "ceid": "US:en",
    },
    {
        "name": "GNews EN: In-Home Usage Sensing",
        "category": "consumer_client",
        "query": '("smart fridge" OR "smart kitchen" OR "skincare app" OR "laundry" OR "connected home") ("usage data" OR "sensor" OR "behavior" OR "consumer insights")',
        "hl": "en-US", "gl": "US", "ceid": "US:en",
    },
    {
        "name": "GNews EN: In-Store Shopper Behavior",
        "category": "consumer_client",
        "query": '("in-store" OR "shelf" OR "aisle" OR "shopper behavior") ("computer vision" OR "dwell time" OR "smart cart" OR "planogram" OR "hesitation") retail',
        "hl": "en-US", "gl": "US", "ceid": "US:en",
    },
    {
        "name": "GNews EN: Returns & Product Dev Data",
        "category": "consumer_client",
        "query": '("return data" OR "product returns" OR "warranty data" OR "customer feedback") ("product development" OR "CPG" OR "retailer" OR "brand")',
        "hl": "en-US", "gl": "US", "ceid": "US:en",
    },
]

# Tavily API rotating query pool (strictly <= 6 queries/day, basic search, max_results=8)
TAVILY_LENS_POOL: List[Dict[str, str]] = [
    # Lens 1: 副産物データ転用
    {
        "name": "Tavily L1: Exhaust Data EN",
        "category": "discovery",
        "lens": "副産物データ転用",
        "query": "startup repurposes everyday exhaust data receipt utility wastewater phone metadata consumer insights dataset",
    },
    {
        "name": "Tavily L1: Exhaust Data JA",
        "category": "discovery",
        "lens": "副産物データ転用",
        "query": "副産物データ 未活用データ 転用 レシート ゴミ 電気 移動ログ 生活者データ 事例",
    },
    # Lens 2: 新しい行動計測
    {
        "name": "Tavily L2: Novel Sensing EN",
        "category": "discovery",
        "lens": "新しい行動計測",
        "query": "novel human behavior measurement contactless sensor wearable acoustic vision real-world study",
    },
    {
        "name": "Tavily L2: Novel Sensing JA",
        "category": "discovery",
        "lens": "新しい行動計測",
        "query": "新しい行動計測 非接触 センサー ウェアラブル 視線 音声 生活行動 計測 実証",
    },
    # Lens 3: 発想・仕組み
    {
        "name": "Tavily L3: Creative Collection EN",
        "category": "discovery",
        "lens": "発想・仕組み",
        "query": "citizen science gamified app everyday annoyance crowdsources unique real-world dataset",
    },
    {
        "name": "Tavily L3: Creative Collection JA",
        "category": "discovery",
        "lens": "発想・仕組み",
        "query": "市民科学 ゲーム化 不満解消 投稿 参加型 独自データ 収集 アプリ 仕組み",
    },
    # Lens 4: ニッチ独自データ
    {
        "name": "Tavily L4: Niche Data EN",
        "category": "discovery",
        "lens": "ニッチ独自データ",
        "query": "unique niche dataset hyperlocal informal economy field workers emerging market data collection",
    },
    {
        "name": "Tavily L4: Niche Data JA",
        "category": "discovery",
        "lens": "ニッチ独自データ",
        "query": "ニッチ 独自データ 隙間データ 現場作業 地域限定 生活場面 データベース 事例",
    },
    # Lens 5: データ流通
    {
        "name": "Tavily L5: Data Distribution EN",
        "category": "discovery",
        "lens": "データ流通",
        "query": "data cooperative users paid for behavioral data licensing proprietary real-world dataset",
    },
    {
        "name": "Tavily L5: Data Distribution JA",
        "category": "discovery",
        "lens": "データ流通",
        "query": "データ協同組合 個人データ 収益還元 独自データセット 販売 ライセンス 事例",
    },
]

TAVILY_CONSUMER_POOL: List[Dict[str, str]] = [
    {
        "name": "Tavily C1: CPG Direct Data EN",
        "category": "consumer_client",
        "lens": "生活者・消費財現場",
        "query": "CPG FMCG brand smart packaging QR code connected appliance diagnostic app first-party usage data case study",
    },
    {
        "name": "Tavily C2: Consumer Usage Scene JA",
        "category": "consumer_client",
        "lens": "生活者・消費財現場",
        "query": "食品 飲料 日用品 化粧品 メーカー 家電 使用シーン 冷蔵庫 調理 スキンケア データ収集 事例",
    },
    {
        "name": "Tavily C3: Frontline Retail/ID-POS JA",
        "category": "consumer_client",
        "lens": "生活者・消費財現場",
        "query": "消費財 営業 商品開発 店頭 ID-POS 返品データ 顧客の声 現場活用 棚割 事例",
    },
    {
        "name": "Tavily C4: In-Store Hesitation & Returns EN",
        "category": "consumer_client",
        "lens": "生活者・消費財現場",
        "query": "retail shopper hesitation dwell time smart shelf planogram product return data brand insights",
    },
]


def clean_text(raw: str, max_len: int = 420) -> str:
    if not raw:
        return ""
    text = html.unescape(str(raw))
    if "<" in text and ">" in text:
        try:
            doc = lxml.html.fromstring(text)
            text = doc.text_content()
        except Exception:
            text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def normalize_url(url: str) -> str:
    if not url:
        return ""
    try:
        parsed = urlparse(url.strip())
        scheme = (parsed.scheme or "https").lower()
        netloc = parsed.netloc.lower()
        if netloc.startswith("www."):
            netloc = netloc[4:]
        query_items = [
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=False)
            if not k.lower().startswith("utm_")
            and k.lower() not in {"ref", "fbclid", "gclid", "mc_cid", "mc_eid", "source"}
        ]
        path = parsed.path.rstrip("/")
        return urlunparse((scheme, netloc, path, "", urlencode(query_items), ""))
    except Exception:
        return url.strip()


def normalize_title(title: str) -> str:
    t = re.sub(r"\s+", " ", (title or "").lower()).strip()
    t = re.sub(r"[^\w\sぁ-んァ-ヶ一-龥]", "", t)
    return t


def domain_from_url(url: str) -> str:
    try:
        netloc = urlparse(url).netloc.lower()
        return netloc[4:] if netloc.startswith("www.") else netloc
    except Exception:
        return ""


def _resolve_date(target_date: Optional[str] = None) -> date:
    if target_date:
        try:
            return datetime.strptime(target_date[:10], "%Y-%m-%d").date()
        except ValueError:
            pass
    return datetime.now(JST).date()


# Day-of-week thematic query rotation (0=Mon .. 6=Sun) to avoid daily query stagnation
WEEKDAY_THEMES: Dict[int, Dict[str, Any]] = {
    0: {
        "key": "consumer_pain",
        "label": "生活者の不満・家事/日常",
        "gnews": [
            {
                "name": "GNews Mon: Daily Pain & Chores EN",
                "category": "consumer_client",
                "query": '("household chores" OR "daily routine" OR "laundry" OR "cooking" OR "food waste") (data OR sensor OR app OR tracker OR study)',
                "hl": "en-US", "gl": "US", "ceid": "US:en",
            },
            {
                "name": "GNews Mon: 生活の不満・家事ログ JA",
                "category": "consumer_client",
                "query": '("家事" OR "不満" OR "調理" OR "洗濯" OR "食品ロス") ("データ収集" OR "記録アプリ" OR "行動データ" OR "調査") -広告配信',
                "hl": "ja", "gl": "JP", "ceid": "JP:ja",
            },
        ],
        "tavily": [
            {
                "name": "Tavily Mon: Everyday Friction EN",
                "category": "discovery",
                "lens": "発想・仕組み",
                "query": "app turns everyday household annoyance chore pain point into unique behavioral dataset",
            },
            {
                "name": "Tavily Mon: 家事・日常ログ JA",
                "category": "consumer_client",
                "lens": "生活者・消費財現場",
                "query": "家事 育児 調理 不満 日常の困りごと アプリ 行動ログ 独自データ 事例",
            },
        ],
    },
    1: {
        "key": "health_noninvasive",
        "label": "医療・ヘルスケアの非侵襲計測",
        "gnews": [
            {
                "name": "GNews Tue: Non-invasive Health Sensing EN",
                "category": "discovery",
                "query": '("non-invasive" OR "passive sensing" OR "smart toilet" OR "voice biomarker" OR "gait") (health OR sleep OR study OR data)',
                "hl": "en-US", "gl": "US", "ceid": "US:en",
            },
            {
                "name": "GNews Tue: 非侵襲・健康センシング JA",
                "category": "discovery",
                "query": '("非侵襲" OR "音声解析" OR "歩行" OR "睡眠" OR "トイレ") ("センサー" OR "計測" OR "体調推定" OR "データ")',
                "hl": "ja", "gl": "JP", "ceid": "JP:ja",
            },
        ],
        "tavily": [
            {
                "name": "Tavily Tue: Non-invasive Biomarkers EN",
                "category": "discovery",
                "lens": "新しい行動計測",
                "query": "non-invasive passive health monitoring smart toilet voice cough gait sensor real-world data",
            },
            {
                "name": "Tavily Tue: 非侵襲・生体データ JA",
                "category": "discovery",
                "lens": "新しい行動計測",
                "query": "非侵襲 センシング 体調 睡眠 声 歩行 トイレ 独自データ 実証 事例",
            },
        ],
    },
    2: {
        "key": "urban_mobility_infra",
        "label": "都市・移動・インフラ",
        "gnews": [
            {
                "name": "GNews Wed: Urban Infra Proxy Data EN",
                "category": "discovery",
                "query": '("wastewater" OR "dashcam" OR "smart meter" OR "road sensor" OR "pedestrian") (city OR data OR mapping OR monitoring)',
                "hl": "en-US", "gl": "US", "ceid": "US:en",
            },
            {
                "name": "GNews Wed: 都市・インフラ計測 JA",
                "category": "discovery",
                "query": '("ドラレコ" OR "下水" OR "人流" OR "路面" OR "スマートメーター") ("データ活用" OR "検知" OR "観測" OR "推定")',
                "hl": "ja", "gl": "JP", "ceid": "JP:ja",
            },
        ],
        "tavily": [
            {
                "name": "Tavily Wed: City & Infrastructure Exhaust EN",
                "category": "discovery",
                "lens": "副産物データ転用",
                "query": "city repurposes wastewater dashcam garbage truck utility meter acoustic sensor data",
            },
            {
                "name": "Tavily Wed: 都市インフラ副産物 JA",
                "category": "discovery",
                "lens": "副産物データ転用",
                "query": "都市 インフラ ゴミ収集車 ドラレコ 下水 マンホール 副産物データ 事例",
            },
        ],
    },
    3: {
        "key": "food_cpg_client",
        "label": "食品・消費財・CPG・クライアント活用",
        "gnews": [
            {
                "name": "GNews Thu: CPG First-Party Usage EN",
                "category": "consumer_client",
                "query": '("CPG" OR "FMCG" OR "food brand" OR "beverage brand") ("QR code" OR "smart packaging" OR "fan community" OR "usage data") -ROAS -adtech',
                "hl": "en-US", "gl": "US", "ceid": "US:en",
            },
            {
                "name": "GNews Thu: 食品・消費財の直接データ JA",
                "category": "consumer_client",
                "query": '("食品メーカー" OR "飲料メーカー" OR "日用品" OR "化粧品") ("QR" OR "ファンコミュニティ" OR "ID-POS" OR "商品開発") データ活用',
                "hl": "ja", "gl": "JP", "ceid": "JP:ja",
            },
        ],
        "tavily": [
            {
                "name": "Tavily Thu: CPG Direct Insights EN",
                "category": "consumer_client",
                "lens": "生活者・消費財現場",
                "query": "CPG food beverage manufacturer smart packaging QR code co-creation community consumer data case study",
            },
            {
                "name": "Tavily Thu: 消費財商品開発・営業活用 JA",
                "category": "consumer_client",
                "lens": "生活者・消費財現場",
                "query": "消費財 食品 日用品 化粧品 商品開発 営業 現場 ID-POS パッケージQR データ活用 事例",
            },
        ],
    },
    4: {
        "key": "retail_unconscious",
        "label": "小売・店舗・無意識行動",
        "gnews": [
            {
                "name": "GNews Fri: In-Store Shopper Hesitation EN",
                "category": "consumer_client",
                "query": '("in-store" OR "smart cart" OR "shelf sensor" OR "dwell time") ("shopper behavior" OR "hesitation" OR "planogram" OR "returns") -ROAS',
                "hl": "en-US", "gl": "US", "ceid": "US:en",
            },
            {
                "name": "GNews Fri: 店頭・無意識行動計測 JA",
                "category": "consumer_client",
                "query": '("売場" OR "棚前" OR "店舗内" OR "スマートカート") ("滞留" OR "視線" OR "迷い" OR "動線" OR "返品") 計測 OR データ',
                "hl": "ja", "gl": "JP", "ceid": "JP:ja",
            },
        ],
        "tavily": [
            {
                "name": "Tavily Fri: Retail Micro-Behavior EN",
                "category": "consumer_client",
                "lens": "新しい行動計測",
                "query": "retail store shelf eye tracking dwell time product pickup hesitation return reason data insights",
            },
            {
                "name": "Tavily Fri: 小売店頭行動データ JA",
                "category": "consumer_client",
                "lens": "生活者・消費財現場",
                "query": "小売 店舗 店頭 棚 視線 滞留 手に取る 迷い 行動計測 データ 事例",
            },
        ],
    },
    5: {
        "key": "citizen_science_sensors",
        "label": "市民科学・研究・ユニークセンサー",
        "gnews": [
            {
                "name": "GNews Sat: Citizen Science & BioBlitz EN",
                "category": "discovery",
                "query": '("citizen science" OR "BioBlitz" OR "crowdsourced dataset" OR "participatory sensing") (app OR study OR sensor OR wildlife)',
                "hl": "en-US", "gl": "US", "ceid": "US:en",
            },
            {
                "name": "GNews Sat: 市民科学・参加型観測 JA",
                "category": "discovery",
                "query": '("市民科学" OR "参加型調査" OR "生きもの調査" OR "クラウドソーシング") ("データ" OR "投稿" OR "アプリ" OR "マップ")',
                "hl": "ja", "gl": "JP", "ceid": "JP:ja",
            },
        ],
        "tavily": [
            {
                "name": "Tavily Sat: Creative Citizen Science EN",
                "category": "discovery",
                "lens": "発想・仕組み",
                "query": "citizen science project unusual sensor gamified crowdsourced real-world dataset discovery",
            },
            {
                "name": "Tavily Sat: ユニーク計測・市民科学 JA",
                "category": "discovery",
                "lens": "発想・仕組み",
                "query": "市民科学 ゲーム化 参加型 観測 珍しいセンサー 独自データ 収集 事例",
            },
        ],
    },
    6: {
        "key": "analog_frontline",
        "label": "異業種・現場アナログのデータ化",
        "gnews": [
            {
                "name": "GNews Sun: Analog & Field Worker Data EN",
                "category": "discovery",
                "query": '("field worker" OR "agriculture" OR "factory" OR "artisan" OR "logistics") ("analog" OR "acoustic" OR "vibration" OR "photo log") dataset OR sensor',
                "hl": "en-US", "gl": "US", "ceid": "US:en",
            },
            {
                "name": "GNews Sun: 現場アナログ・異業種データ JA",
                "category": "discovery",
                "query": '("農業" OR "工場" OR "物流" OR "介護" OR "職人") ("アナログ" OR "音" OR "振動" OR "点検" OR "日報") データ化',
                "hl": "ja", "gl": "JP", "ceid": "JP:ja",
            },
        ],
        "tavily": [
            {
                "name": "Tavily Sun: Cross-Industry Analog Data EN",
                "category": "discovery",
                "lens": "ニッチ独自データ",
                "query": "digitizing analog frontline records factory vibration acoustic agriculture paper log unique dataset",
            },
            {
                "name": "Tavily Sun: 異業種現場データ化 JA",
                "category": "discovery",
                "lens": "ニッチ独自データ",
                "query": "異業種 現場 アナログ 点検 日報 音 振動 熟練技 データ化 独自データ 事例",
            },
        ],
    },
}


def get_weekday_theme(target_date: Optional[str] = None) -> Dict[str, Any]:
    """Return the day-of-week theme definition for `target_date` (JST)."""
    dt = _resolve_date(target_date)
    wd = dt.weekday()
    theme = WEEKDAY_THEMES[wd]
    return {
        "weekday": wd,
        "key": theme["key"],
        "label": theme["label"],
        "gnews": list(theme["gnews"]),
        "tavily": list(theme["tavily"]),
    }


def select_daily_google_news_queries(
    target_date: Optional[str] = None,
    per_category: int = 4,
) -> List[Dict[str, str]]:
    """
    Day-of-week thematic rotation + base pool rotation (default 8 queries/day:
    2 weekday-themed EN/JA + 6 rotated across discovery & consumer_client).
    """
    dt = _resolve_date(target_date)
    ordinal = dt.toordinal()
    theme = get_weekday_theme(target_date)
    theme_queries = theme["gnews"]

    total_target = max(2, per_category * 2)
    selected: List[Dict[str, str]] = list(theme_queries[:2])
    seen_names = {q["name"] for q in selected}

    disc_have = sum(1 for q in selected if q["category"] == "discovery")
    cons_have = sum(1 for q in selected if q["category"] == "consumer_client")
    disc_need = max(0, per_category - disc_have)
    cons_need = max(0, per_category - cons_have)

    for pool, need in (
        (GOOGLE_NEWS_DISCOVERY_POOL, disc_need),
        (GOOGLE_NEWS_CONSUMER_POOL, cons_need),
    ):
        n = len(pool)
        if n == 0 or need <= 0:
            continue
        start = (ordinal * 3) % n
        added = 0
        for offset in range(n):
            if added >= need:
                break
            q = pool[(start + offset) % n]
            if q["name"] in seen_names:
                continue
            selected.append(q)
            seen_names.add(q["name"])
            added += 1

    return selected[:total_target]


def select_daily_tavily_queries(
    target_date: Optional[str] = None,
    max_queries: int = MAX_TAVILY_QUERIES,
) -> List[Dict[str, str]]:
    """
    Deterministically rotate Tavily queries using the day-of-week theme + lens/consumer pools.
    Strictly capped at <= 6 credits/run.
    """
    cap = max(0, min(MAX_TAVILY_QUERIES, int(max_queries)))
    if cap == 0:
        return []
    dt = _resolve_date(target_date)
    ordinal = dt.toordinal()
    theme = get_weekday_theme(target_date)

    selected: List[Dict[str, str]] = []
    seen_names: Set[str] = set()

    # Start with up to 2 weekday-themed queries (EN + JA)
    for q in theme["tavily"]:
        if len(selected) >= min(2, cap):
            break
        selected.append(q)
        seen_names.add(q["name"])

    # Fill remaining slots with balanced consumer_client (up to 2 total) & lens rotation
    cons_have = sum(1 for q in selected if q["category"] == "consumer_client")
    cons_need = max(0, min(2 - cons_have, cap - len(selected)))
    cons_start = ordinal % len(TAVILY_CONSUMER_POOL)
    for offset in range(len(TAVILY_CONSUMER_POOL)):
        if cons_need <= 0 or len(selected) >= cap:
            break
        q = TAVILY_CONSUMER_POOL[(cons_start + offset) % len(TAVILY_CONSUMER_POOL)]
        if q["name"] in seen_names:
            continue
        selected.append(q)
        seen_names.add(q["name"])
        cons_need -= 1

    lens_start = (ordinal * 3) % len(TAVILY_LENS_POOL)
    for offset in range(len(TAVILY_LENS_POOL)):
        if len(selected) >= cap:
            break
        q = TAVILY_LENS_POOL[(lens_start + offset * 2) % len(TAVILY_LENS_POOL)]
        if q["name"] not in seen_names:
            selected.append(q)
            seen_names.add(q["name"])
    for q in TAVILY_LENS_POOL:
        if len(selected) >= cap:
            break
        if q["name"] not in seen_names:
            selected.append(q)
            seen_names.add(q["name"])

    return selected[:cap]


def _fetch_single_specialist_feed(src: Dict[str, Any], timeout: int = 15) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    name = src["name"]
    category = src["category"]
    kind = src["kind"]
    limit = src["limit"]
    url = src["url"]
    fetched: List[Dict[str, Any]] = []
    status = 0
    error = ""

    try:
        resp = requests.get(url, headers=HTTP_HEADERS, timeout=timeout, allow_redirects=True)
        status = resp.status_code
        if status >= 400:
            error = f"HTTP {status}"
        elif kind == "hn_algolia":
            data = resp.json()
            for h in data.get("hits") or []:
                raw_title = clean_text(h.get("title") or "", 200)
                raw_text = clean_text(h.get("story_text") or "", 420)
                blob = f"{raw_title} {raw_text}"
                if not SHOW_HN_KEYWORD_RE.search(blob):
                    continue
                oid = h.get("objectID") or ""
                item_url = (h.get("url") or "").strip() or (
                    f"https://news.ycombinator.com/item?id={oid}" if oid else ""
                )
                if not raw_title or not item_url:
                    continue
                pts = h.get("points") or 0
                cmts = h.get("num_comments") or 0
                snippet = raw_text or f"Show HN submission (points: {pts}, comments: {cmts})"
                fetched.append(
                    {
                        "source_type": "specialist_rss",
                        "source_name": name,
                        "category_hint": category,
                        "title": raw_title,
                        "snippet": snippet,
                        "url": item_url,
                        "published_at": str(h.get("created_at") or "")[:10],
                    }
                )
                if len(fetched) >= limit:
                    break
        else:
            parsed = feedparser.parse(resp.content)
            entries = list(parsed.entries or [])
            if not entries and getattr(parsed, "bozo", False):
                error = f"parse_error: {str(getattr(parsed, 'bozo_exception', ''))[:120]}"
            for entry in entries[:limit]:
                title = clean_text(entry.get("title") or "", 220)
                link = (entry.get("link") or "").strip()
                summary_raw = entry.get("summary") or entry.get("description") or ""
                if not summary_raw and entry.get("content"):
                    try:
                        summary_raw = entry["content"][0].get("value", "")
                    except Exception:
                        summary_raw = ""
                snippet = clean_text(summary_raw, 420)
                pub = str(entry.get("published") or entry.get("updated") or "")[:32]
                if title and link:
                    fetched.append(
                        {
                            "source_type": "specialist_rss",
                            "source_name": name,
                            "category_hint": category,
                            "title": title,
                            "snippet": snippet,
                            "url": link,
                            "published_at": pub,
                        }
                    )
    except Exception as e:
        error = f"{type(e).__name__}: {str(e)[:120]}"

    stat = {
        "source_type": "specialist_rss",
        "source_name": name,
        "category_hint": category,
        "http_status": status,
        "fetched_count": len(fetched),
        "error": error,
    }
    return fetched, stat


def fetch_specialist_rss(max_workers: int = 8) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    items: List[Dict[str, Any]] = []
    stats: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = [ex.submit(_fetch_single_specialist_feed, src) for src in SPECIALIST_FEEDS]
        for fut in as_completed(futures):
            fetched, stat = fut.result()
            items.extend(fetched)
            stats.append(stat)
    order = {s["name"]: i for i, s in enumerate(SPECIALIST_FEEDS)}
    stats.sort(key=lambda x: order.get(x["source_name"], 999))
    return items, stats


def _fetch_single_gnews(qdef: Dict[str, str], limit: int = 10, timeout: int = 15) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    url = (
        "https://news.google.com/rss/search?"
        f"q={quote_plus(qdef['query'])}"
        f"&hl={qdef['hl']}&gl={qdef['gl']}&ceid={qdef['ceid']}"
    )
    fetched: List[Dict[str, Any]] = []
    status = 0
    error = ""
    try:
        resp = requests.get(url, headers=HTTP_HEADERS, timeout=timeout, allow_redirects=True)
        status = resp.status_code
        if status >= 400:
            error = f"HTTP {status}"
        else:
            parsed = feedparser.parse(resp.content)
            for entry in (parsed.entries or [])[:limit]:
                title = clean_text(entry.get("title") or "", 220)
                link = (entry.get("link") or "").strip()
                snippet = clean_text(entry.get("summary") or entry.get("description") or "", 360)
                pub = str(entry.get("published") or "")[:32]
                publisher = ""
                src_obj = entry.get("source")
                if isinstance(src_obj, dict):
                    publisher = clean_text(src_obj.get("title") or "", 80)
                elif hasattr(src_obj, "get"):
                    publisher = clean_text(src_obj.get("title") or "", 80)
                if publisher and title.endswith(f" - {publisher}"):
                    title = title[: -(len(publisher) + 3)].strip()
                if title and link:
                    fetched.append(
                        {
                            "source_type": "google_news_rss",
                            "source_name": publisher or "Google News",
                            "category_hint": qdef["category"],
                            "query_group": qdef["name"],
                            "title": title,
                            "snippet": snippet,
                            "url": link,
                            "published_at": pub,
                        }
                    )
    except Exception as e:
        error = f"{type(e).__name__}: {str(e)[:120]}"

    stat = {
        "source_type": "google_news_rss",
        "source_name": qdef["name"],
        "category_hint": qdef["category"],
        "http_status": status,
        "fetched_count": len(fetched),
        "error": error,
    }
    return fetched, stat


def fetch_google_news_rss(
    target_date: Optional[str] = None,
    per_category: int = 4,
    limit_per_query: int = 10,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    queries = select_daily_google_news_queries(target_date=target_date, per_category=per_category)
    items: List[Dict[str, Any]] = []
    stats: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futures = [ex.submit(_fetch_single_gnews, q, limit_per_query) for q in queries]
        for fut in as_completed(futures):
            fetched, stat = fut.result()
            items.extend(fetched)
            stats.append(stat)
    order = {q["name"]: i for i, q in enumerate(queries)}
    stats.sort(key=lambda x: order.get(x["source_name"], 999))
    return items, stats


def fetch_tavily(
    target_date: Optional[str] = None,
    max_queries: int = MAX_TAVILY_QUERIES,
    timeout: int = 25,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
    """
    Query Tavily Search API with strict cost guard:
      - search_depth="basic", max_results=8
      - strictly capped at <= 6 queries (6 credits) per run
      - cleanly skips if TAVILY_API_KEY is missing (RSS-only fallback)
    """
    api_key = (os.getenv("TAVILY_API_KEY") or "").strip()
    if not api_key:
        print("  [Radar/Tavily] TAVILY_API_KEY not configured; skipping Tavily (RSS-only mode).", flush=True)
        return (
            [],
            [
                {
                    "source_type": "tavily",
                    "source_name": "SKIPPED",
                    "http_status": 0,
                    "fetched_count": 0,
                    "credits": 0,
                    "error": "TAVILY_API_KEY not set (skipped)",
                }
            ],
            0,
        )

    queries = select_daily_tavily_queries(target_date=target_date, max_queries=max_queries)
    items: List[Dict[str, Any]] = []
    stats: List[Dict[str, Any]] = []
    credits_used = 0

    for qdef in queries:
        payload = {
            "api_key": api_key,
            "query": qdef["query"],
            "search_depth": "basic",
            "max_results": TAVILY_MAX_RESULTS,
            "time_range": "month",
            "include_answer": False,
            "include_raw_content": False,
        }
        status = 0
        error = ""
        fetched: List[Dict[str, Any]] = []
        used_credit = 0
        try:
            resp = requests.post(
                "https://api.tavily.com/search",
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=timeout,
            )
            status = resp.status_code
            if status >= 400:
                error = f"HTTP {status}"
            else:
                used_credit = 1
                credits_used += 1
                data = resp.json()
                for r in data.get("results") or []:
                    title = clean_text(r.get("title") or "", 220)
                    url = (r.get("url") or "").strip()
                    snippet = clean_text(r.get("content") or "", 420)
                    pub = str(r.get("published_date") or "")[:32]
                    if title and url:
                        fetched.append(
                            {
                                "source_type": "tavily",
                                "source_name": domain_from_url(url) or "tavily",
                                "category_hint": qdef["category"],
                                "lens_hint": qdef.get("lens", ""),
                                "query_group": qdef["name"],
                                "title": title,
                                "snippet": snippet,
                                "url": url,
                                "published_at": pub,
                            }
                        )
        except Exception as e:
            error = f"{type(e).__name__}: {str(e)[:120]}"

        items.extend(fetched)
        stats.append(
            {
                "source_type": "tavily",
                "source_name": qdef["name"],
                "category_hint": qdef["category"],
                "http_status": status,
                "fetched_count": len(fetched),
                "credits": used_credit,
                "error": error,
            }
        )

    return items, stats, credits_used


def dedupe_candidates(
    all_items: List[Dict[str, Any]],
    excluded_urls: Optional[Set[str]] = None,
    excluded_titles: Optional[Set[str]] = None,
) -> List[Dict[str, Any]]:
    """Deduplicate within batch and filter out previously seen URLs/normalized titles."""
    seen_urls: Set[str] = {normalize_url(u) for u in (excluded_urls or set()) if u}
    seen_titles: Set[str] = {normalize_title(t) for t in (excluded_titles or set()) if t and len(normalize_title(t)) >= 14}

    deduped: List[Dict[str, Any]] = []
    skipped_history = 0
    skipped_dup = 0
    history_url_set = set(seen_urls)
    history_title_set = set(seen_titles)

    for item in all_items:
        raw_url = (item.get("url") or "").strip()
        raw_title = (item.get("title") or "").strip()
        if not raw_url or not raw_title or not raw_url.startswith(("http://", "https://")):
            continue
        nurl = normalize_url(raw_url)
        ntitle = normalize_title(raw_title)
        if not nurl:
            continue
        if nurl in seen_urls or (len(ntitle) >= 14 and ntitle in seen_titles):
            if nurl in history_url_set or (len(ntitle) >= 14 and ntitle in history_title_set):
                skipped_history += 1
            else:
                skipped_dup += 1
            continue
        seen_urls.add(nurl)
        if len(ntitle) >= 14:
            seen_titles.add(ntitle)
        cand = dict(item)
        cand["candidate_id"] = f"C{len(deduped) + 1:03d}"
        deduped.append(cand)

    return deduped


def fetch_all_radar_candidates(
    *,
    target_date: Optional[str] = None,
    excluded_urls: Optional[Set[str]] = None,
    excluded_titles: Optional[Set[str]] = None,
    max_tavily_queries: int = MAX_TAVILY_QUERIES,
) -> Dict[str, Any]:
    """Run all 3 source systems and return deduplicated candidates + source statistics."""
    theme = get_weekday_theme(target_date)
    print(f"[Radar/Sources] Weekday theme ({target_date or 'today'}): {theme['label']}", flush=True)
    print(f"[Radar/Sources] Fetching specialist RSS ({len(SPECIALIST_FEEDS)} sources)...", flush=True)
    rss_items, rss_stats = fetch_specialist_rss()
    print(f"  -> specialist_rss raw: {len(rss_items)}", flush=True)

    print("[Radar/Sources] Fetching Google News RSS (8 rotated queries)...", flush=True)
    gnews_items, gnews_stats = fetch_google_news_rss(target_date=target_date)
    print(f"  -> google_news_rss raw: {len(gnews_items)}", flush=True)

    print(f"[Radar/Sources] Fetching Tavily API (cap={min(MAX_TAVILY_QUERIES, max_tavily_queries)} credits)...", flush=True)
    tavily_items, tavily_stats, tavily_credits = fetch_tavily(
        target_date=target_date,
        max_queries=max_tavily_queries,
    )
    print(f"  -> tavily raw: {len(tavily_items)} (credits={tavily_credits})", flush=True)

    all_raw = rss_items + gnews_items + tavily_items
    deduped = dedupe_candidates(
        all_raw,
        excluded_urls=excluded_urls,
        excluded_titles=excluded_titles,
    )
    print(f"[Radar/Sources] Total raw={len(all_raw)} -> deduped/new={len(deduped)}", flush=True)

    return {
        "candidates": deduped,
        "raw_total": len(all_raw),
        "raw_by_type": {
            "specialist_rss": len(rss_items),
            "google_news_rss": len(gnews_items),
            "tavily": len(tavily_items),
        },
        "deduped_by_type": {
            "specialist_rss": sum(1 for c in deduped if c["source_type"] == "specialist_rss"),
            "google_news_rss": sum(1 for c in deduped if c["source_type"] == "google_news_rss"),
            "tavily": sum(1 for c in deduped if c["source_type"] == "tavily"),
        },
        "tavily_credits": tavily_credits,
        "weekday_theme": {"weekday": theme["weekday"], "key": theme["key"], "label": theme["label"]},
        "source_stats": {
            "specialist_rss": rss_stats,
            "google_news_rss": gnews_stats,
            "tavily": tavily_stats,
        },
    }
