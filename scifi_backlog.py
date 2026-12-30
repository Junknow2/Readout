#!/usr/bin/env python3
"""
Readout - Sci-Fi Interfaces Dedicated Daily Backlog Manager

Policy:
  - Uses WordPress REST API (https://scifiinterfaces.com/wp-json/wp/v2/posts)
    to avoid HTML scraping HTTP 429 rate limits.
  - Initial sync caches all post metadata (per_page=100 with polite sleep between pages).
  - Daily selection returns at most 1 verified article:
      1. New posts published after initial sync take priority (NEW_POST_ORDER).
      2. Otherwise, undelivered archive posts are drained in ARCHIVE_ORDER ("oldest" by default).
  - Body HTML is fetched on-demand for only the chosen post ID and extracted via trafilatura.
  - Short (< MIN_BODY_CHARS), protected, or 404/410 posts are recorded in `skipped_ids`
    and skipped immediately within the same run (up to MAX_FETCH_RETRIES).
  - State is persisted atomically in data/curator/scifi_interfaces_state.json.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import requests
import trafilatura
from trafilatura.settings import use_config

import curator_sources

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
CURATOR_DIR = DATA_DIR / "curator"
STATE_FILE = CURATOR_DIR / "scifi_interfaces_state.json"

JST = timezone(timedelta(hours=9))
_FILE_LOCK = threading.Lock()

# --- Configurable Constants ---
SITE_URL = "https://scifiinterfaces.com"
WP_POSTS_API = f"{SITE_URL}/wp-json/wp/v2/posts"
WP_USERS_API = f"{SITE_URL}/wp-json/wp/v2/users"
SOURCE_NAME = "Sci-Fi Interfaces"
SOURCE_DOMAIN = "scifiinterfaces.com"
DEFAULT_AUTHOR = "Christopher Noessel"

ARCHIVE_ORDER = "oldest"       # "oldest" (2012 -> chronological) | "newest"
NEW_POST_ORDER = "oldest"      # "oldest" (publish order) | "newest"
MIN_BODY_CHARS = 800
MAX_FETCH_RETRIES = 5
SYNC_PAGE_SIZE = 100
SYNC_PAGE_SLEEP_SEC = 4.0
SYNC_MAX_429_RETRIES = 4
RETRY_SLEEP_SEC = 2.0
REQUEST_TIMEOUT = 20
NEW_CHECK_PAGE_SIZE = 20
MAX_NEW_CHECK_PAGES = 5

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}

# --- Individual UI Analysis Filter (Title / URL / Verified WordPress Categories) ---
# Verified via WP REST API: `~ Meta` (171) is intentionally NOT excluded because it
# mixes real design essays (e.g. "The Design of Evil", "Design fiction in sci-fi")
# with occasional housekeeping posts (handled by title rules below).
EXCLUDED_CATEGORY_IDS: Dict[int, str] = {
    35675647: "category:overview",       # ~ Overview (20)
    134641: "category:report_card",      # ~ Report Cards (28)
    497: "category:site_news",           # ~ Site news (17)
    581062341: "category:poll_reader",   # ~ Readership poll (14)
    310520171: "category:fritzes",       # ~The Fritzes (14)
    581062677: "category:fritzes",       # ~ Fritzes 2021 (4)
    581062735: "category:fritzes",       # ~ Fritzes 2022 (3)
    581062773: "category:fritzes",       # ~ Fritzes 2023 (2)
    581062849: "category:fritzes",       # ~ Fritzes 2024 (1)
    581062904: "category:fritzes",       # ~ Fritzes 2025 (2)
    581062875: "category:fritzes",       # ~ Fritzes 2026 (2)
    11788: "category:interview",         # ~ Interview (8)
    1358721: "category:author_bio",      # ~ Author bio (6)
    259231: "category:movie_night",      # ~ Movie Night (6)
    92238: "category:book_news",         # ~ Book news (1)
    151: "category:web_followup",        # ~ Web (5)
}

# Patterns that must NOT be misclassified as film Overviews (real UI analysis series parts)
_OVERVIEW_KEEP_RE = re.compile(
    r"(?:\bpart\s+\d+\s*:\s*an\s+overview\b|\ba\s+quick\s+overview\b)",
    re.IGNORECASE,
)

# Film / show Overview posts (synopsis / intro, not individual UI analyses)
_OVERVIEW_SKIP_RE = re.compile(
    r"(?:^\s*overview\s*[:\-—–]|[:\-—–]\s*overview\s*$|\boverview\s*$)",
    re.IGNORECASE,
)

# Report Card summaries and meta updates
_REPORT_CARD_SKIP_RE = re.compile(r"\breport\s+cards?\b", re.IGNORECASE)

# Annual Fritzes awards / voting ballots
_FRITZES_SKIP_RE = re.compile(
    r"(?:\bfritz(?:es)?\b|\baudience\s+choice\s+(?:ballot|voting)\b)",
    re.IGNORECASE,
)

# Readership polls, surveys of the blog audience, reader wishes/comments/complaints
_POLL_READER_SKIP_RE = re.compile(
    r"(?:\breadership\s+poll\b"
    r"|\bthe\s+readership\s*:"
    r"|\breader\s+(?:poll|wish|comment|free-form\s+comment|complaint)\s*:)",
    re.IGNORECASE,
)

# Interviews, Q&As, contributor introductions
_INTERVIEW_BIO_SKIP_RE = re.compile(
    r"(?:\ban\s+interview\s+with\b"
    r"|\binterview\s+with\b"
    r"|\bentrevista\b"
    r"|\bq&a\s+with\b"
    r"|^\s*introducing\s+(?!the\b))",
    re.IGNORECASE,
)

# Events, screenings, watch parties, podcasts, merch, book editions, quizzes
_EVENT_PROMO_SKIP_RE = re.compile(
    r"(?:\bpresents?\s*:"
    r"|\bpresents\s+the\b"
    r"|\bgo\s+to\s+the\s+movies\b"
    r"|\bhome\s+viewing\b"
    r"|^\s*galaxy,\s+quested\s*$"
    r"|\bpodcast\b"
    r"|\bfifth\s+element\s+tees\b"
    r"|\bmake\s+it\s+sew\b"
    r"|\b2nd\s+edition\b"
    r"|\bthe\s+museum\s+of\s+one\s+film\b"
    r"|\bname\s+that\s+intro\s+planetscape\b"
    r"|\bwatch\s+a\s+supercut\b)",
    re.IGNORECASE,
)

# Site housekeeping, maintenance, meta commentary, holidays, call-outs, animated-gif tests
_SITE_META_SKIP_RE = re.compile(
    r"(?:^\s*maintenance\s+tweaking\b"
    r"|^\s*correcting\s+attribution\b"
    r"|^\s*call\s+for\s+examples\b"
    r"|^\s*a\s+call\s+out\s+for\b"
    r"|^\s*a\s+shout\s+out\s+for\b"
    r"|^\s*boosting\s+underrepresented\s+voices\b"
    r"|^\s*about\s+the\s+critical\s+stance\b"
    r"|^\s*using\s+imovie\s*$"
    r"|^\s*using\s+the\s+site\s*$"
    r"|^\s*the\s+content\s*$"
    r"|^\s*intermission\s*$"
    r"|^\s*scripts!\s*$"
    r"|^\s*glossary\s*:"
    r"|^\s*nerdsourcing\s*$"
    r"|\bwill\s+be\s+nerdsourced\b"
    r"|^\s*chat\s+follow-up\s*:"
    r"|^\s*followup\s*:"
    r"|^\s*sci-fi\s+animated\s+gif\s*:"
    r"|^\s*happy\s+(?:halloween|independence\s+day|fifth\s+element\s+day)\b"
    r"|\bwishes\s+a\s+merry\s+christmas\b"
    r"|^\s*let[’']s\s+get\s+this\s+party\s+started\s*$"
    r"|^\s*boycott\s+ender[’']s\s+game\s*$"
    r"|^\s*welcome[….]+to\s+jurassic\s+park\s*$"
    r"|^\s*untold\s+ai\s*:\s*poster\s*$"
    r"|^\s*untold\s+ai\s+video\s*$"
    r"|^\s*8\s+reasons\s+you\b"
    r"|^\s*21\s+hyperdiegetic\s+questions\b)",
    re.IGNORECASE,
)

# Exact URL slug fallbacks for posts whose titles alone are ambiguous
_EXCLUDED_URL_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"/2012/08/29/test/?$", re.IGNORECASE), "url:gif_test"),
    (re.compile(r"/2015/11/17/mea-culpa/?$", re.IGNORECASE), "url:correction"),
    (re.compile(r"/2014/01/29/2nd-edition/?$", re.IGNORECASE), "url:book_news"),
    (re.compile(r"/2017/01/04/intermission/?$", re.IGNORECASE), "url:site_meta"),
    (re.compile(r"/2013/11/25/scripts/?$", re.IGNORECASE), "url:site_meta"),
    (re.compile(r"/2017/10/09/using-imovie/?$", re.IGNORECASE), "url:site_meta"),
    (re.compile(r"/2018/02/21/using-the-site/?$", re.IGNORECASE), "url:site_meta"),
    (re.compile(r"/2018/02/23/the-content/?$", re.IGNORECASE), "url:site_meta"),
    # Verified in WP category 35675647 (~ Overview) despite omitting "Overview" in title:
    (re.compile(r"/2017/10/23/black-mirror-white-christmas-2012/?$", re.IGNORECASE), "category:overview"),
    (re.compile(r"/2022/08/09/soylent-green-1973/?$", re.IGNORECASE), "category:overview"),
)


def classify_post_skip_reason(
    meta: Dict[str, Any],
    categories: Optional[List[int]] = None,
) -> Optional[str]:
    """
    Classify whether a Sci-Fi Interfaces post should be excluded from delivery
    (non-individual UI analysis: Overview, Report Card, Fritzes awards, polls,
    interviews/bios, events/promos, site housekeeping/meta).

    Returns a short reason string if excluded, or `None` if eligible for delivery.
    """
    title = _clean_html_title(meta.get("title"))
    url = str(meta.get("url") or meta.get("link") or "").strip()

    # 1. WordPress category check (exact verified non-UI categories)
    raw_cats = categories if categories is not None else meta.get("categories")
    if isinstance(raw_cats, list):
        for cid in raw_cats:
            try:
                cid_int = int(cid)
            except (TypeError, ValueError):
                continue
            if cid_int in EXCLUDED_CATEGORY_IDS:
                return EXCLUDED_CATEGORY_IDS[cid_int]

    # 2. Exact URL slug exclusions
    for rx, reason in _EXCLUDED_URL_PATTERNS:
        if url and rx.search(url):
            return reason

    if not title:
        return None

    # 3. Title-based rules (most specific first)
    if _REPORT_CARD_SKIP_RE.search(title):
        return "title:report_card"
    if _OVERVIEW_SKIP_RE.search(title) and not _OVERVIEW_KEEP_RE.search(title):
        return "title:overview"
    if _FRITZES_SKIP_RE.search(title):
        return "title:fritzes_award"
    if _POLL_READER_SKIP_RE.search(title):
        return "title:poll_reader"
    if _INTERVIEW_BIO_SKIP_RE.search(title):
        return "title:interview_bio"
    if _EVENT_PROMO_SKIP_RE.search(title):
        return "title:event_promo"
    if _SITE_META_SKIP_RE.search(title):
        return "title:site_meta"

    return None


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _FILE_LOCK:
        tmp = path.with_suffix(path.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(str(tmp), str(path))


def _read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    with _FILE_LOCK:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default


def _clean_html_title(raw_title: Any) -> str:
    if isinstance(raw_title, dict):
        raw_title = raw_title.get("rendered", "")
    text = html.unescape(str(raw_title or "")).strip()
    return " ".join(text.split())


def _normalize_post_record(post: Dict[str, Any], author_map: Optional[Dict[int, str]] = None) -> Dict[str, Any]:
    post_id = int(post["id"])
    raw_date = str(post.get("date") or "").strip()
    date_short = raw_date[:10] if len(raw_date) >= 10 else ""
    date_gmt = str(post.get("date_gmt") or raw_date).strip()
    author_id = post.get("author")
    author_name = DEFAULT_AUTHOR
    if isinstance(author_id, int) and author_map and author_id in author_map:
        author_name = author_map[author_id]
    rec: Dict[str, Any] = {
        "id": post_id,
        "date": date_short,
        "date_gmt": date_gmt,
        "url": str(post.get("link") or "").strip(),
        "title": _clean_html_title(post.get("title")),
        "author_id": author_id if isinstance(author_id, int) else None,
        "author": author_name,
    }
    raw_cats = post.get("categories")
    if isinstance(raw_cats, list):
        rec["categories"] = [int(c) for c in raw_cats if isinstance(c, int) or str(c).isdigit()]
    return rec


def _fetch_author_map(author_ids: Set[int], session: Optional[requests.Session] = None) -> Dict[int, str]:
    http = session or requests
    result: Dict[int, str] = {}
    for aid in sorted(author_ids):
        try:
            resp = http.get(
                f"{WP_USERS_API}/{aid}",
                params={"_fields": "id,name"},
                headers=REQUEST_HEADERS,
                timeout=REQUEST_TIMEOUT,
            )
            if resp.status_code == 200:
                name = str((resp.json() or {}).get("name") or "").strip()
                if name:
                    result[aid] = name
        except Exception:
            pass
    return result


def extract_post_body(content_html: str) -> str:
    """Extract clean plain-text body from WordPress `content.rendered` HTML using trafilatura."""
    raw = (content_html or "").strip()
    if not raw:
        return ""
    wrapped = f"<html><body><article>{raw}</article></body></html>"
    cfg = use_config()
    cfg.set("DEFAULT", "EXTRACTION_COVERAGE", "medium")
    try:
        extracted = (
            trafilatura.extract(
                wrapped,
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
        extracted = ""
    return extracted


def load_state(state_path: Optional[Path] = None) -> Dict[str, Any]:
    path = state_path or STATE_FILE
    data = _read_json(path, {}) or {}
    data.setdefault("source", SOURCE_DOMAIN)
    data.setdefault("archive_order", ARCHIVE_ORDER)
    data.setdefault("initial_sync_at", None)
    data.setdefault("initial_max_date_gmt", "")
    data.setdefault("last_checked_at", None)
    data.setdefault("posts_index", [])
    data.setdefault("new_post_ids", [])
    data.setdefault("delivered_ids", [])
    data.setdefault("skipped_ids", {})
    return data


def save_state(state: Dict[str, Any], state_path: Optional[Path] = None) -> None:
    path = state_path or STATE_FILE
    state["updated_at"] = datetime.now(JST).isoformat()
    state["total_indexed"] = len(state.get("posts_index") or [])
    _atomic_write_json(path, state)


def initial_sync(
    state_path: Optional[Path] = None,
    page_sleep_sec: float = SYNC_PAGE_SLEEP_SEC,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Fetch and cache metadata for ALL Sci-Fi Interfaces posts via WP REST API
    (`per_page=100`, polite sleep between pages to avoid HTTP 429).
    Preserves existing `delivered_ids` / `skipped_ids` if already present.
    """
    path = state_path or STATE_FILE
    existing = load_state(path)
    if existing.get("posts_index") and not force:
        return existing

    raw_posts: List[Dict[str, Any]] = []
    seen_ids: Set[int] = set()
    page = 1
    total_pages = 1

    with requests.Session() as sess:
        while page <= total_pages:
            params = {
                "per_page": SYNC_PAGE_SIZE,
                "page": page,
                "orderby": "date",
                "order": "asc",
                "_fields": "id,date,date_gmt,link,title,author,categories",
            }
            resp = None
            for retry in range(SYNC_MAX_429_RETRIES + 1):
                resp = sess.get(WP_POSTS_API, params=params, headers=REQUEST_HEADERS, timeout=REQUEST_TIMEOUT)
                if resp.status_code != 429:
                    break
                retry_after = resp.headers.get("Retry-After")
                try:
                    wait_sec = float(retry_after) if retry_after else 10.0 * (retry + 1)
                except ValueError:
                    wait_sec = 10.0 * (retry + 1)
                wait_sec = min(wait_sec, 60.0)
                if retry >= SYNC_MAX_429_RETRIES:
                    raise RuntimeError(f"Sci-Fi Interfaces WP API rate-limited (HTTP 429) on page {page}")
                print(
                    f"  [SciFiBacklog] Page {page} hit HTTP 429 (Retry-After={retry_after}); "
                    f"backing off {wait_sec:.0f}s (retry {retry + 1}/{SYNC_MAX_429_RETRIES})...",
                    flush=True,
                )
                time.sleep(wait_sec)
            assert resp is not None
            resp.raise_for_status()

            header_total_pages = resp.headers.get("X-WP-TotalPages") or resp.headers.get("x-wp-totalpages")
            if header_total_pages:
                try:
                    total_pages = max(1, int(header_total_pages))
                except ValueError:
                    pass

            batch = resp.json()
            if not isinstance(batch, list) or not batch:
                break
            for p in batch:
                try:
                    pid = int(p["id"])
                except (KeyError, TypeError, ValueError):
                    continue
                if pid not in seen_ids:
                    seen_ids.add(pid)
                    raw_posts.append(p)

            print(
                f"  [SciFiBacklog] Sync page {page}/{total_pages}: "
                f"got {len(batch)} posts (accumulated {len(raw_posts)})",
                flush=True,
            )
            page += 1
            if page <= total_pages and page_sleep_sec > 0:
                time.sleep(page_sleep_sec)

        author_ids = {int(p["author"]) for p in raw_posts if isinstance(p.get("author"), int)}
        author_map = _fetch_author_map(author_ids, session=sess) if author_ids else {}

    records = [_normalize_post_record(p, author_map=author_map) for p in raw_posts]
    records.sort(key=lambda r: (r.get("date_gmt") or "", r["id"]))
    max_date_gmt = max((r.get("date_gmt") or "" for r in records), default="")
    now_iso = datetime.now(JST).isoformat()

    existing["source"] = SOURCE_DOMAIN
    existing["archive_order"] = ARCHIVE_ORDER
    existing["posts_index"] = records
    if not existing.get("initial_sync_at"):
        existing["initial_sync_at"] = now_iso
        existing["initial_max_date_gmt"] = max_date_gmt
    elif force and not existing.get("initial_max_date_gmt"):
        existing["initial_max_date_gmt"] = max_date_gmt
    existing["last_checked_at"] = now_iso
    existing["total_indexed"] = len(records)
    save_state(existing, path)
    return existing


def sync_new_posts(state: Dict[str, Any], state_path: Optional[Path] = None, save: bool = True) -> List[Dict[str, Any]]:
    """
    Lightweight incremental check for newly published posts (typically 1 API request).
    Adds any unseen posts with `date_gmt > initial_max_date_gmt` to `new_post_ids`.
    Gracefully keeps cached index on transient errors / HTTP 429.
    """
    posts_index: List[Dict[str, Any]] = list(state.get("posts_index") or [])
    known_ids: Set[int] = {int(p["id"]) for p in posts_index if "id" in p}
    initial_max_gmt = str(state.get("initial_max_date_gmt") or "")
    new_post_ids: List[int] = [int(x) for x in (state.get("new_post_ids") or [])]
    new_id_set: Set[int] = set(new_post_ids)
    discovered: List[Dict[str, Any]] = []

    try:
        with requests.Session() as sess:
            for page in range(1, MAX_NEW_CHECK_PAGES + 1):
                params = {
                    "per_page": NEW_CHECK_PAGE_SIZE,
                    "page": page,
                    "orderby": "date",
                    "order": "desc",
                    "_fields": "id,date,date_gmt,link,title,author,categories",
                }
                resp = sess.get(WP_POSTS_API, params=params, headers=REQUEST_HEADERS, timeout=REQUEST_TIMEOUT)
                if resp.status_code == 429:
                    print("  [SciFiBacklog] New-post check hit HTTP 429; using cached index.")
                    break
                if resp.status_code >= 400:
                    print(f"  [SciFiBacklog] New-post check returned HTTP {resp.status_code}; using cached index.")
                    break
                batch = resp.json()
                if not isinstance(batch, list) or not batch:
                    break

                saw_known = False
                new_in_batch: List[Dict[str, Any]] = []
                for p in batch:
                    pid = int(p["id"])
                    if pid in known_ids:
                        saw_known = True
                        continue
                    known_ids.add(pid)
                    new_in_batch.append(p)

                if new_in_batch:
                    author_ids = {int(p["author"]) for p in new_in_batch if isinstance(p.get("author"), int)}
                    author_map = _fetch_author_map(author_ids, session=sess) if author_ids else {}
                    skipped_ids: Dict[str, Any] = dict(state.get("skipped_ids") or {})
                    now_date = datetime.now(JST).strftime("%Y-%m-%d")
                    for p in new_in_batch:
                        rec = _normalize_post_record(p, author_map=author_map)
                        posts_index.append(rec)
                        discovered.append(rec)
                        skip_reason = classify_post_skip_reason(rec)
                        if skip_reason:
                            skipped_ids[str(rec["id"])] = {
                                "reason": skip_reason,
                                "skipped_at": now_date,
                                "title": rec.get("title", ""),
                            }
                            continue
                        if (not initial_max_gmt or (rec.get("date_gmt") or "") > initial_max_gmt) and rec["id"] not in new_id_set:
                            new_post_ids.append(rec["id"])
                            new_id_set.add(rec["id"])
                    state["skipped_ids"] = skipped_ids

                if saw_known or len(batch) < NEW_CHECK_PAGE_SIZE:
                    break
                time.sleep(RETRY_SLEEP_SEC)
    except Exception as e:
        print(f"  [SciFiBacklog] New-post check error ({e}); using cached index.")
        return discovered

    posts_index.sort(key=lambda r: (r.get("date_gmt") or "", r["id"]))
    state["posts_index"] = posts_index
    state["new_post_ids"] = new_post_ids
    state["last_checked_at"] = datetime.now(JST).isoformat()
    if save:
        save_state(state, state_path)
    return discovered


def _build_ordered_queue(
    state: Dict[str, Any],
    seen_urls: Optional[Set[str]] = None,
    archive_order: str = ARCHIVE_ORDER,
    new_post_order: str = NEW_POST_ORDER,
) -> List[Tuple[Dict[str, Any], str]]:
    """
    Build ordered list of `(post_meta, origin)` where `origin` is `"new"` or `"archive"`.
    New posts always precede archive posts.
    """
    norm_seen = {curator_sources.normalize_url(u) for u in (seen_urls or ()) if u}
    delivered_ids = {int(x) for x in (state.get("delivered_ids") or [])}
    skipped_raw = state.get("skipped_ids") or {}
    skipped_ids = {int(k) for k in skipped_raw.keys() if str(k).isdigit()}
    new_id_set = {int(x) for x in (state.get("new_post_ids") or [])}
    initial_max_gmt = str(state.get("initial_max_date_gmt") or "")

    new_items: List[Dict[str, Any]] = []
    archive_items: List[Dict[str, Any]] = []

    for rec in state.get("posts_index") or []:
        try:
            pid = int(rec["id"])
        except (KeyError, TypeError, ValueError):
            continue
        if pid in delivered_ids or pid in skipped_ids:
            continue
        if classify_post_skip_reason(rec):
            continue
        n_url = curator_sources.normalize_url(rec.get("url") or "")
        if n_url and n_url in norm_seen:
            continue
        is_new = pid in new_id_set or (
            bool(initial_max_gmt) and str(rec.get("date_gmt") or "") > initial_max_gmt
        )
        if is_new:
            new_items.append(rec)
        else:
            archive_items.append(rec)

    new_items.sort(
        key=lambda r: (r.get("date_gmt") or "", int(r["id"])),
        reverse=(new_post_order == "newest"),
    )
    archive_items.sort(
        key=lambda r: (r.get("date_gmt") or "", int(r["id"])),
        reverse=(archive_order == "newest"),
    )

    return [(r, "new") for r in new_items] + [(r, "archive") for r in archive_items]


def fetch_post_detail(post_id: int) -> Tuple[str, Optional[Dict[str, Any]], str]:
    """
    Fetch full WordPress post JSON for a single `post_id`.
    Returns `(status, post_dict_or_none, detail)`:
      - `"ok"`: fetched JSON successfully
      - `"skip"`: permanent non-usable post (404 / 410 / protected / non-publish)
      - `"retry_later"`: transient error (HTTP 429 / 5xx / timeout / network error)
    """
    try:
        resp = requests.get(
            f"{WP_POSTS_API}/{post_id}",
            params={"_fields": "id,date,date_gmt,link,title,author,categories,content,status"},
            headers=REQUEST_HEADERS,
            timeout=REQUEST_TIMEOUT,
        )
    except Exception as e:
        return "retry_later", None, f"fetch_error:{type(e).__name__}"

    if resp.status_code in (404, 410):
        return "skip", None, f"http_{resp.status_code}"
    if resp.status_code == 429 or resp.status_code >= 500:
        return "retry_later", None, f"http_{resp.status_code}"
    if resp.status_code >= 400:
        return "skip", None, f"http_{resp.status_code}"

    try:
        data = resp.json()
    except Exception:
        return "retry_later", None, "invalid_json"

    if not isinstance(data, dict):
        return "retry_later", None, "unexpected_payload"
    if data.get("status") and data.get("status") != "publish":
        return "skip", None, f"status:{data.get('status')}"
    cat_skip = classify_post_skip_reason(
        {"title": _clean_html_title(data.get("title")), "url": str(data.get("link") or "")},
        categories=data.get("categories") if isinstance(data.get("categories"), list) else None,
    )
    if cat_skip:
        return "skip", None, cat_skip
    content_obj = data.get("content") or {}
    if isinstance(content_obj, dict) and content_obj.get("protected"):
        return "skip", None, "protected_content"
    return "ok", data, "ok"


def apply_filter_to_state(
    state_path: Optional[Path] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Classify every post in `posts_index` using `classify_post_skip_reason()`.
    Records newly matched non-UI posts in `skipped_ids` (and removes them from `new_post_ids`)
    unless `dry_run=True`. Does NOT make any HTTP requests.
    """
    path = state_path or STATE_FILE
    state = load_state(path)
    delivered_ids = {int(x) for x in (state.get("delivered_ids") or [])}
    skipped_ids: Dict[str, Any] = dict(state.get("skipped_ids") or {})
    new_post_ids = [int(x) for x in (state.get("new_post_ids") or [])]
    now_date = datetime.now(JST).strftime("%Y-%m-%d")

    newly_skipped: List[Dict[str, Any]] = []
    skipped_by_reason: Dict[str, List[Dict[str, Any]]] = {}
    for rec in state.get("posts_index") or []:
        pid = int(rec["id"])
        reason = classify_post_skip_reason(rec)
        if not reason:
            continue
        skipped_by_reason.setdefault(reason, []).append(rec)
        if pid in delivered_ids:
            continue
        if str(pid) not in skipped_ids:
            skipped_ids[str(pid)] = {
                "reason": reason,
                "skipped_at": now_date,
                "title": rec.get("title", ""),
            }
            newly_skipped.append({"id": pid, "date": rec.get("date"), "title": rec.get("title"), "reason": reason})

    if newly_skipped and not dry_run:
        state["skipped_ids"] = skipped_ids
        skip_int_set = {int(k) for k in skipped_ids.keys() if str(k).isdigit()}
        state["new_post_ids"] = [pid for pid in new_post_ids if pid not in skip_int_set]
        save_state(state, path)

    queue = _build_ordered_queue(state)
    return {
        "total_indexed": len(state.get("posts_index") or []),
        "delivered_count": len(delivered_ids),
        "filter_matched_total": sum(len(v) for v in skipped_by_reason.values()),
        "newly_skipped_count": len(newly_skipped),
        "total_skipped_in_state": len(skipped_ids),
        "remaining_count": len(queue),
        "by_reason_counts": {k: len(v) for k, v in sorted(skipped_by_reason.items())},
        "by_reason_samples": {
            k: [f"{r['date']} | {r['title']}" for r in v[:5]]
            for k, v in sorted(skipped_by_reason.items())
        },
        "next_10": [
            {"id": m["id"], "date": m["date"], "title": m["title"], "url": m["url"], "origin": o}
            for m, o in queue[:10]
        ],
    }


def pick_next_candidate(
    seen_urls: Optional[Set[str]] = None,
    *,
    state_path: Optional[Path] = None,
    dry_run: bool = False,
    check_new_posts: bool = True,
    max_retries: int = MAX_FETCH_RETRIES,
    retry_sleep_sec: float = RETRY_SLEEP_SEC,
    archive_order: str = ARCHIVE_ORDER,
    new_post_order: str = NEW_POST_ORDER,
    min_body_chars: int = MIN_BODY_CHARS,
) -> Optional[Dict[str, Any]]:
    """
    Pick the next deliverable Sci-Fi Interfaces article (1 per day).
    Does NOT add the chosen article to `delivered_ids`; caller must invoke `mark_delivered()`
    after persisting the daily curation output.
    Returns `None` if exhausted or transiently unavailable (caller falls back to Wild Card #3).
    """
    path = state_path or STATE_FILE
    state = load_state(path)

    if not state.get("posts_index"):
        if dry_run:
            return None
        try:
            state = initial_sync(state_path=path)
        except Exception as e:
            print(f"  [SciFiBacklog] Initial sync failed: {e}")
            return None

    if check_new_posts:
        sync_new_posts(state, state_path=path, save=not dry_run)

    # Record any newly matched non-UI posts into skipped_ids before selecting
    if not dry_run:
        skipped_pre: Dict[str, Any] = dict(state.get("skipped_ids") or {})
        delivered_pre = {int(x) for x in (state.get("delivered_ids") or [])}
        pre_changed = False
        now_pre = datetime.now(JST).strftime("%Y-%m-%d")
        for rec in state.get("posts_index") or []:
            pid_rec = int(rec["id"])
            if pid_rec in delivered_pre or str(pid_rec) in skipped_pre:
                continue
            r_skip = classify_post_skip_reason(rec)
            if r_skip:
                skipped_pre[str(pid_rec)] = {
                    "reason": r_skip,
                    "skipped_at": now_pre,
                    "title": rec.get("title", ""),
                }
                pre_changed = True
        if pre_changed:
            state["skipped_ids"] = skipped_pre
            save_state(state, path)

    queue = _build_ordered_queue(
        state,
        seen_urls=seen_urls,
        archive_order=archive_order,
        new_post_order=new_post_order,
    )
    if not queue:
        print("  [SciFiBacklog] No undelivered Sci-Fi Interfaces posts remaining; falling back to Wild Card.")
        return None

    skipped_ids: Dict[str, Any] = dict(state.get("skipped_ids") or {})
    skipped_changed = False
    now_date = datetime.now(JST).strftime("%Y-%m-%d")

    for attempt, (meta, origin) in enumerate(queue[:max_retries]):
        if attempt > 0 and retry_sleep_sec > 0:
            time.sleep(retry_sleep_sec)

        pid = int(meta["id"])
        status, post_data, detail = fetch_post_detail(pid)

        if status == "retry_later":
            print(f"  [SciFiBacklog] Transient failure on post {pid} ({detail}); deferring until next run.")
            break

        if status == "skip" or post_data is None:
            print(f"  [SciFiBacklog] Skipping post {pid} ({meta.get('title', '')[:40]}): {detail}")
            skipped_ids[str(pid)] = {"reason": detail, "skipped_at": now_date, "title": meta.get("title", "")}
            skipped_changed = True
            continue

        content_html = ((post_data.get("content") or {}).get("rendered") or "")
        body_text = extract_post_body(content_html)
        if len(body_text) < min_body_chars:
            reason = f"content_too_short:{len(body_text)}"
            print(f"  [SciFiBacklog] Skipping post {pid} ({meta.get('title', '')[:40]}): {reason}")
            skipped_ids[str(pid)] = {"reason": reason, "skipped_at": now_date, "title": meta.get("title", "")}
            skipped_changed = True
            continue

        if skipped_changed and not dry_run:
            state["skipped_ids"] = skipped_ids
            save_state(state, path)

        title = _clean_html_title(post_data.get("title")) or meta.get("title") or "Untitled"
        url = str(post_data.get("link") or meta.get("url") or "").strip()
        pub_raw = str(post_data.get("date") or meta.get("date") or "").strip()
        pub_date = pub_raw[:10] if len(pub_raw) >= 10 else ""
        author = meta.get("author") or DEFAULT_AUTHOR

        return {
            "title": title,
            "url": url,
            "source_name": SOURCE_NAME,
            "author": author,
            "published_at": pub_date,
            "category": "scifi_interfaces",
            "track_hint": "scifi",
            "lang": "en",
            "domain": SOURCE_DOMAIN,
            "content": body_text,
            "content_length": len(body_text),
            "access_type": "free_full_text",
            "discovery_channel": "scifi_backlog",
            "verified": True,
            "status": "verified",
            "rejection_reason": None,
            "scifi_post_id": pid,
            "scifi_origin": origin,
        }

    if skipped_changed and not dry_run:
        state["skipped_ids"] = skipped_ids
        save_state(state, path)

    return None


def mark_delivered(
    post_id: int,
    state_path: Optional[Path] = None,
) -> None:
    """Record `post_id` as delivered in state JSON (and remove from `new_post_ids`)."""
    path = state_path or STATE_FILE
    state = load_state(path)
    pid = int(post_id)
    delivered = [int(x) for x in (state.get("delivered_ids") or [])]
    if pid not in delivered:
        delivered.append(pid)
    state["delivered_ids"] = delivered
    state["new_post_ids"] = [int(x) for x in (state.get("new_post_ids") or []) if int(x) != pid]
    save_state(state, path)


def get_summary(state_path: Optional[Path] = None, seen_urls: Optional[Set[str]] = None) -> Dict[str, Any]:
    """Return status summary of Sci-Fi Interfaces backlog."""
    state = load_state(state_path)
    queue = _build_ordered_queue(state, seen_urls=seen_urls)
    next_meta, next_origin = queue[0] if queue else (None, None)
    return {
        "total_indexed": len(state.get("posts_index") or []),
        "delivered_count": len(state.get("delivered_ids") or []),
        "skipped_count": len(state.get("skipped_ids") or {}),
        "remaining_count": len(queue),
        "new_pending_count": sum(1 for _, o in queue if o == "new"),
        "archive_order": state.get("archive_order", ARCHIVE_ORDER),
        "next_post": next_meta,
        "next_origin": next_origin,
        "initial_max_date_gmt": state.get("initial_max_date_gmt"),
        "last_checked_at": state.get("last_checked_at"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Readout Sci-Fi Interfaces Backlog CLI")
    parser.add_argument("--sync", action="store_true", help="Run initial full index sync (no-op if already indexed)")
    parser.add_argument("--force-sync", action="store_true", help="Force re-sync full index")
    parser.add_argument("--dry-run", action="store_true", help="Pick next article and extract body without consuming state")
    parser.add_argument("--status", action="store_true", help="Show backlog summary")
    parser.add_argument("--filter-report", action="store_true", help="Preview individual UI filter results without modifying state")
    parser.add_argument("--apply-filter", action="store_true", help="Persist non-UI filter exclusions into skipped_ids")
    args = parser.parse_args()

    if args.sync or args.force_sync:
        st = initial_sync(force=args.force_sync)
        print(f"[+] Indexed {len(st.get('posts_index') or [])} posts (max_date_gmt={st.get('initial_max_date_gmt')})")

    if args.filter_report or args.apply_filter:
        rep = apply_filter_to_state(dry_run=not args.apply_filter)
        print(json.dumps(rep, ensure_ascii=False, indent=2))

    if args.status:
        print(json.dumps(get_summary(), ensure_ascii=False, indent=2))

    if args.dry_run:
        cand = pick_next_candidate(dry_run=True, check_new_posts=False)
        if not cand:
            print("[-] No candidate returned.")
        else:
            print(
                f"[+] Dry-run picked [{cand['scifi_origin']}] id={cand['scifi_post_id']} "
                f"date={cand['published_at']} title={cand['title']!r} "
                f"author={cand['author']} len={cand['content_length']} url={cand['url']}"
            )
            print(f"    head: {cand['content'][:220]!r}")

    if not (args.sync or args.force_sync or args.filter_report or args.apply_filter or args.status or args.dry_run):
        parser.print_help()


if __name__ == "__main__":
    main()
