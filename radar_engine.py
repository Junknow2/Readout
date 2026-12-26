#!/usr/bin/env python3
"""
Readout Radar Engine
Daily unique data-collection & consumer/CPG frontline radar:
  1. Hybrid collection via `radar_sources.py` (clean RSS + Google News rotation + Tavily <= 6 credits)
  2. Persistent deduplication history (`data/radar/history.json`) with atomic writes + lock
  3. LLM selection (`gpt-6-luna` via `poc_pipeline.call_openai_chat`, usage logged to `Fal/data/api_usage.db`)
     - 18-22 items/day (`discovery` 11-13 + `consumer_client` 7-9)
     - Strict exclusion of ad-targeting/ROAS/retail-media ad-slot noise
     - `source_type` and `url` strictly bound from candidate ID map (never trusted from LLM output)
  4. Radio-style calm Japanese digest script (no item numbers read aloud) + TTS synthesis
     (AivisSpeech primary -> VOICEPEAK -> Edge-TTS fallback, transition chime baked in)
  5. 14-day auto-cleanup of old un-enqueued digest MP3s (JSON & history preserved permanently)
  6. Instant enqueue into Readout's main playback queue
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import sqlite3
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from mutagen.mp3 import MP3

import poc_pipeline
import queue_manager
import radar_sources
import usage_tracker

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
RADAR_DIR = DATA_DIR / "radar"
RADAR_AUDIO_DIR = RADAR_DIR / "audio"
HISTORY_FILE = RADAR_DIR / "history.json"
OUTPUT_DIR = BASE_DIR / "output"

JST = timezone(timedelta(hours=9))
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_FILE_LOCK = threading.RLock()
_STATUS_LOCK = threading.Lock()

VALID_CATEGORIES = ("discovery", "consumer_client")
VALID_LENSES = set(radar_sources.RADAR_LENSES)

_RADAR_STATUS: Dict[str, Any] = {
    "running": False,
    "date": None,
    "phase": "idle",
    "message": "待機中",
    "progress": 0,
    "items_count": 0,
    "audio_status": "idle",
    "started_at": None,
    "finished_at": None,
    "error": None,
}


def ensure_dirs() -> None:
    RADAR_DIR.mkdir(parents=True, exist_ok=True)
    RADAR_AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    queue_manager.ensure_dirs()
    if not HISTORY_FILE.exists():
        _atomic_write_json(
            HISTORY_FILE,
            {
                "seen_urls": [],
                "seen_titles": [],
                "updated_at": datetime.now(JST).isoformat(),
            },
        )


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


def today_jst_str() -> str:
    return datetime.now(JST).strftime("%Y-%m-%d")


def is_valid_date_str(date_str: Optional[str]) -> bool:
    if not date_str or not DATE_RE.match(date_str.strip()):
        return False
    try:
        datetime.strptime(date_str.strip(), "%Y-%m-%d")
        return True
    except ValueError:
        return False


def get_status() -> Dict[str, Any]:
    with _STATUS_LOCK:
        return dict(_RADAR_STATUS)


def _update_status(**kwargs: Any) -> None:
    with _STATUS_LOCK:
        _RADAR_STATUS.update(kwargs)


def try_acquire_run(date_str: Optional[str] = None) -> bool:
    """Atomically reserve the radar runner slot. Returns False if already running."""
    with _STATUS_LOCK:
        if _RADAR_STATUS.get("running"):
            return False
        target = (date_str or "").strip() or today_jst_str()
        _RADAR_STATUS.update(
            {
                "running": True,
                "date": target,
                "phase": "starting",
                "message": f"{target} の Radar 収集を開始しています...",
                "progress": 5,
                "items_count": 0,
                "audio_status": "pending",
                "started_at": datetime.now(JST).isoformat(),
                "finished_at": None,
                "error": None,
            }
        )
        return True


def load_history() -> Dict[str, Any]:
    ensure_dirs()
    data = _read_json(HISTORY_FILE, {}) or {}
    if not isinstance(data.get("seen_urls"), list):
        data["seen_urls"] = []
    if not isinstance(data.get("seen_titles"), list):
        data["seen_titles"] = []
    return data


def save_history(history: Dict[str, Any]) -> None:
    history["updated_at"] = datetime.now(JST).isoformat()
    _atomic_write_json(HISTORY_FILE, history)


def list_radar_dates() -> List[str]:
    ensure_dirs()
    dates: List[str] = []
    for p in RADAR_DIR.glob("daily_*.json"):
        m = re.match(r"^daily_(\d{4}-\d{2}-\d{2})\.json$", p.name)
        if m:
            dates.append(m.group(1))
    dates.sort(reverse=True)
    return dates


def load_daily(date_str: Optional[str] = None) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Load Radar daily JSON for specified date (or latest available)."""
    ensure_dirs()
    target = (date_str or "").strip() or None
    if not target:
        dates = list_radar_dates()
        target = dates[0] if dates else None
    if not target or not is_valid_date_str(target):
        return None, None
    doc = _read_json(RADAR_DIR / f"daily_{target}.json")
    return target, doc


def get_audio_path(date_str: str) -> Path:
    return RADAR_AUDIO_DIR / f"radar_{date_str}.mp3"


def _extract_json_object(text: str) -> Dict[str, Any]:
    raw = (text or "").strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", raw)
    if m:
        raw = m.group(1).strip()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    s = raw.find("{")
    e = raw.rfind("}")
    if s != -1 and e != -1 and e > s:
        parsed = json.loads(raw[s : e + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError(f"Could not parse JSON object from LLM output: {raw[:200]}")


def _get_usage_max_id() -> int:
    try:
        db_path = usage_tracker.DB_PATH
        if not db_path.exists():
            return 0
        conn = sqlite3.connect(str(db_path), timeout=5.0)
        try:
            row = conn.execute("SELECT COALESCE(MAX(id), 0) FROM api_usage_logs").fetchone()
            return int(row[0] or 0) if row else 0
        finally:
            conn.close()
    except Exception:
        return 0


def _summarize_usage_since(before_id: int) -> Dict[str, Any]:
    """Read-only sum of api_usage_logs rows written by Radar during this run."""
    summary: Dict[str, Any] = {
        "calls": 0,
        "input_tokens": 0,
        "cached_input_tokens": 0,
        "output_tokens": 0,
        "thinking_tokens": 0,
        "cost_usd": 0.0,
        "cost_jpy": 0.0,
        "models": [],
    }
    try:
        db_path = usage_tracker.DB_PATH
        if not db_path.exists():
            return summary
        conn = sqlite3.connect(str(db_path), timeout=5.0)
        try:
            rows = conn.execute(
                """
                SELECT model, input_tokens, cached_input_tokens, output_tokens, thinking_tokens, cost_usd, cost_jpy
                FROM api_usage_logs
                WHERE id > ? AND app = 'Readout' AND feature LIKE 'radar_%'
                """,
                (before_id,),
            ).fetchall()
            models: Set[str] = set()
            for model, in_t, ca_t, out_t, th_t, usd, jpy in rows:
                summary["calls"] += 1
                summary["input_tokens"] += int(in_t or 0)
                summary["cached_input_tokens"] += int(ca_t or 0)
                summary["output_tokens"] += int(out_t or 0)
                summary["thinking_tokens"] += int(th_t or 0)
                summary["cost_usd"] += float(usd or 0.0)
                summary["cost_jpy"] += float(jpy or 0.0)
                if model:
                    models.add(str(model))
            summary["cost_usd"] = round(summary["cost_usd"], 8)
            summary["cost_jpy"] = round(summary["cost_jpy"], 4)
            summary["models"] = sorted(models)
        finally:
            conn.close()
    except Exception:
        pass
    return summary


def _call_radar_llm(
    prompt: str,
    *,
    feature: str,
    max_completion_tokens: int = 8192,
    response_format: Optional[Dict[str, Any]] = None,
) -> str:
    """Primary: gpt-6-luna (no temperature, usage_tracker logged). Fallback: Gemini."""
    try:
        return poc_pipeline.call_openai_chat(
            prompt,
            model=poc_pipeline.DEFAULT_TEXT_MODEL,
            max_completion_tokens=max_completion_tokens,
            reasoning_effort="low",
            response_format=response_format,
            feature=feature,
            timeout=150,
        )
    except Exception as e:
        print(f"  [Radar/LLM] OpenAI {poc_pipeline.DEFAULT_TEXT_MODEL} failed ({e}); falling back to Gemini...", flush=True)
        text, _used = poc_pipeline.call_gemini_text_fallback(
            prompt,
            max_output_tokens=max_completion_tokens,
            thinking_budget=0,
            feature=feature,
        )
        return text


def build_selection_prompt(candidates: List[Dict[str, Any]]) -> str:
    lines: List[str] = []
    for c in candidates:
        cat_hint = c.get("category_hint", "")
        lines.append(
            f"[{c['candidate_id']}] ({c['source_type']} | {cat_hint} | {c['source_name']} | {c.get('published_at') or 'n/a'})\n"
            f"TITLE: {c['title']}\n"
            f"SNIPPET: {c.get('snippet', '')}"
        )
    catalog = "\n\n".join(lines)

    return f"""あなたは生活者・市場データ・マーケティングリサーチ会社の企画＆R&D視点を持つ「Readout Radar」の編集者です。

以下の実データ候補一覧から、**合計 18〜22 件**（目安：`discovery` **11〜13 件** ＋ `consumer_client` **7〜9 件**）を厳選してください。

### 2カテゴリ構成
1. `discovery`（発想・ユニーク計測枠：11〜13 件）
   - 以下のいずれかの `lens` を付けること：
     - `発想・仕組み`（ローテクでも参加したくなる設計、日常の不満解決のついで、ゲーム化、市民科学など）
     - `新しい行動計測`（アンケートでは取れない無意識・非接触・ウェアラブル・音声・画像等の行動計測）
     - `副産物データ転用`（別目的のログ、レシート、下水、廃棄物、設備ログなどの転用）
     - `ニッチ独自データ`（大手パネルが拾えない特定層・生活場面・地域・現場のデータ）
     - `データ流通`（データ協同組合、生活者への還元、独自データセット販売・ライセンスなど）
2. `consumer_client`（生活者・消費財×クライアント現場枠：7〜9 件）
   - `lens` は `生活者・消費財現場`（または内容に応じて上記5レンズでも可）
   - 対象：食品・飲料・日用品・化粧品・家電など消費財メーカーの直接データ獲得（スマートパッケージ・QR・コネクテッド家電・診断アプリ・コミュニティ・返品/不満データ）、使用シーン計測（調理・冷蔵庫・スキンケア・家事・店舗内の迷い行動）、営業・商品開発・店頭でのクライアント現場データ活用（ID-POS 現場活用など）。

### 明示的除外ルール（厳守）
以下は既視感が強くノイズになるため**必ず弾くこと**：
- 「〇〇データで広告ターゲティング開始」「リテールメディア広告枠拡充」「ROAS 改善」などのアドテク・広告配信ニュース
- 調査会社・SaaS の定型サービス紹介やPR色だけのプレスリリース
- 抽象的な「AIが変える」論評、四半期決算・株価・人事・買収速報
- データ収集・計測・生活者インサイトに接続しない純粋なガジェット/エンタメ/DIY工作

### 表現ルール
- `catchy_headline`: 走り終わったあとに見返して「あ、これこれ」と情景が浮かぶ具体的な 1 行見出し（28〜44文字目安）。
- `summary_ja`: 2〜3 行の落ち着いた日本語。どんなきっかけ・不満か → 何のデータをどう集めているか。
- `why_interesting`: 独自データ・クライアント視点で何が面白いか（1 行、28〜55文字目安）。
- 煽り語（画期的、革新的、衝撃的、劇的、パラダイムシフト等）は使わず、候補の TITLE / SNIPPET に書かれた事実だけを基に記述し、推測・捏造をしないこと。
- 可能な範囲で `specialist_rss` / `google_news_rss` / `tavily` からバランスよく選ぶこと（ただし質を最優先し、基準未満の水増しはしない）。
- 同一トピックの重複は 1 件に絞ること。

### 出力形式（厳守：JSON オブジェクトのみ）
```json
{{
  "curator_note": "本日の収集全体の傾向と 3 系統それぞれの特徴（2 文以内）",
  "items": [
    {{
      "candidate_id": "C001",
      "category": "discovery",
      "lens": "発想・仕組み",
      "catchy_headline": "...",
      "summary_ja": "...",
      "why_interesting": "..."
    }}
  ]
}}
```

### 候補一覧（全 {len(candidates)} 件）
{catalog}
"""


def select_items_from_candidates(
    candidates: List[Dict[str, Any]],
    date_str: str,
) -> Tuple[List[Dict[str, Any]], str]:
    """
    Use `gpt-6-luna` to select 18-22 items.
    Strictly binds `url`, `source_type`, `source_name`, `original_title`, `published_at`
    from `cand_map[candidate_id]` rather than trusting LLM output.
    """
    if not candidates:
        return [], "新規候補が 0 件でした。"

    # Keep prompt crisp & cost-controlled (cap at 240 candidates, balanced across source types & categories)
    if len(candidates) > 240:
        by_type: Dict[str, List[Dict[str, Any]]] = {"specialist_rss": [], "google_news_rss": [], "tavily": []}
        for c in candidates:
            by_type.setdefault(c.get("source_type", "specialist_rss"), []).append(c)
        trimmed: List[Dict[str, Any]] = []
        # Take all tavily (usually <= 48), up to 80 gnews, rest specialist_rss
        trimmed.extend(by_type.get("tavily", [])[:60])
        trimmed.extend(by_type.get("google_news_rss", [])[:80])
        rem = max(0, 240 - len(trimmed))
        trimmed.extend(by_type.get("specialist_rss", [])[:rem])
        candidates = trimmed

    cand_map = {c["candidate_id"]: c for c in candidates}
    prompt = build_selection_prompt(candidates)

    raw = _call_radar_llm(
        prompt,
        feature="radar_select",
        max_completion_tokens=8192,
        response_format={"type": "json_object"},
    )
    parsed = _extract_json_object(raw)
    raw_items = parsed.get("items") or []
    curator_note = str(parsed.get("curator_note") or "").strip()

    selected: List[Dict[str, Any]] = []
    seen_cids: Set[str] = set()
    seen_nurls: Set[str] = set()

    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        cid = str(entry.get("candidate_id") or "").strip()
        if cid not in cand_map or cid in seen_cids:
            continue
        orig = cand_map[cid]
        nurl = radar_sources.normalize_url(orig.get("url", ""))
        if not nurl or nurl in seen_nurls:
            continue

        seen_cids.add(cid)
        seen_nurls.add(nurl)

        category = str(entry.get("category") or orig.get("category_hint") or "discovery").strip()
        if category not in VALID_CATEGORIES:
            category = "consumer_client" if "consumer" in category else "discovery"

        lens = str(entry.get("lens") or "").strip()
        if lens not in VALID_LENSES:
            matched = next((l for l in radar_sources.RADAR_LENSES if l in lens or lens in l), "")
            lens = matched or ("生活者・消費財現場" if category == "consumer_client" else "発想・仕組み")

        headline = str(entry.get("catchy_headline") or orig.get("title") or "").strip()
        summary_ja = str(entry.get("summary_ja") or "").strip()
        why_interesting = str(entry.get("why_interesting") or "").strip()
        if not headline or not summary_ja:
            continue

        selected.append(
            {
                "id": f"radar_{date_str}_{len(selected) + 1:02d}",
                "category": category,
                "lens": lens,
                "catchy_headline": headline,
                "summary_ja": summary_ja,
                "why_interesting": why_interesting,
                # Strictly bound from verified candidate metadata (never LLM-generated!)
                "source_name": orig.get("source_name") or "",
                "source_type": orig.get("source_type") or "",
                "url": orig.get("url") or "",
                "original_title": orig.get("title") or "",
                "published_at": orig.get("published_at") or "",
                "sent_to_matrix": False,
                "matrix_note_id": None,
                "matrix_sent_at": None,
            }
        )
        if len(selected) >= 22:
            break

    return selected, curator_note


def sanitize_radar_script(text: str) -> str:
    """Clean markdown, URLs, and accidental numbered prefixes for smooth TTS reading."""
    cleaned = text or ""
    cleaned = re.sub(r"https?://\S+", "", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"(?m)^\s*(?:#{1,6}\s*|[-*・•]\s+|\d+[.、)）]\s*|[①-⑳]\s*)", "", cleaned)
    cleaned = re.sub(r"[|*_#`~<>]", "", cleaned)
    cleaned = poc_pipeline.sanitize_script_for_tts(cleaned)
    return cleaned.strip()


def build_digest_script_prompt(items: List[Dict[str, Any]], date_str: str) -> str:
    discovery_items = [it for it in items if it.get("category") == "discovery"]
    consumer_items = [it for it in items if it.get("category") == "consumer_client"]

    def fmt_block(lst: List[Dict[str, Any]]) -> str:
        out = []
        for it in lst:
            out.append(
                f"- レンズ: {it['lens']} / 媒体: {it['source_name']}\n"
                f"  見出し: {it['catchy_headline']}\n"
                f"  要約: {it['summary_ja']}\n"
                f"  面白み: {it['why_interesting']}"
            )
        return "\n".join(out) if out else "（該当なし）"

    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", date_str)
    spoken_date = f"{int(m.group(2))}月{int(m.group(3))}日" if m else date_str

    return f"""あなたはランニング中や移動中に気持ちよく聴き流せる「独自データ・生活者レーダー」の音声台本ライターです。

以下の本日の厳選トピック全 {len(items)} 件をもとに、ラジオのショートトピックコーナーのような、落ち着いた自然な日本語の読み上げ台本を 1 本作成してください。

【構成（厳守）】
1. 短い導入（1〜2 文、例：「{spoken_date}のレーダーです。今日は、発想が光る独自データの集め方と、生活者や消費財の現場でのデータ活用をまとめてご紹介します。」）
2. 発想・ユニーク計測トピック群（{len(discovery_items)} 件）をテンポよく紹介
3. 自然な転換の 1 文（必ずこの趣旨で区切る：「続いて、生活者や消費財、企業の現場でのデータ活用です。」）
4. 生活者・消費財×クライアント現場トピック群（{len(consumer_items)} 件）を紹介
5. 短い結び（1〜2 文。応援や過剰な挨拶は避け、さらっと締める）

【絶対ルール】
- **番号の読み上げは全面禁止**（「1つ目」「2番目」「続いて3件目」「第1に」等は絶対に使わない）。代わりに「まずは」「続いて」「一方、」「ほかにも」「こんな動きもあります」など自然な接続で繋ぐこと。
- **1 件あたり 130〜180 字程度** で簡潔にまとめ、全体の尺が **10〜14 分程度**（目安 3,000〜3,800 字）に収まるリズムにすること。
- 大げさな煽り表現（「画期的」「革新的」「衝撃的」「驚くべき」「ゲームチェンジャー」など）や過剰な修飾を避け、落ち着いた自然な日本語（「です・ます」調）で書くこと。
- 元の要約にない数値や仕様を捏造しないこと。
- 見出し記号（#）、箇条書き記号（-・*）、URL、絵文字、ト書き（（音楽）など）は一切出力せず、句読点中心のプレーンテキストのみ出力すること。
- 年号や数値は `2026年` や `30%` のように半角アラビア数字で書くこと。

【発想・ユニーク計測トピック（{len(discovery_items)} 件）】
{fmt_block(discovery_items)}

【生活者・消費財×クライアント現場トピック（{len(consumer_items)} 件）】
{fmt_block(consumer_items)}
"""


def generate_digest_script(items: List[Dict[str, Any]], date_str: str) -> str:
    prompt = build_digest_script_prompt(items, date_str)
    raw = _call_radar_llm(
        prompt,
        feature="radar_script",
        max_completion_tokens=8192,
    )
    return sanitize_radar_script(raw)


def cleanup_old_radar_audio(retention_days: int = 14) -> Dict[str, Any]:
    """Delete un-enqueued Radar digest MP3 files older than `retention_days`. JSON & history remain permanently."""
    ensure_dirs()
    cutoff_date = datetime.now(JST).date() - timedelta(days=retention_days)
    deleted: List[str] = []
    freed_bytes = 0

    for mp3_path in RADAR_AUDIO_DIR.glob("radar_*.mp3"):
        m = re.match(r"^radar_(\d{4}-\d{2}-\d{2})\.mp3$", mp3_path.name)
        if not m:
            continue
        d_str = m.group(1)
        try:
            file_date = datetime.strptime(d_str, "%Y-%m-%d").date()
        except ValueError:
            continue
        if file_date >= cutoff_date:
            continue

        daily_path = RADAR_DIR / f"daily_{d_str}.json"
        daily = _read_json(daily_path)
        if isinstance(daily, dict) and daily.get("enqueued"):
            continue

        try:
            size = mp3_path.stat().st_size
            mp3_path.unlink()
            deleted.append(mp3_path.name)
            freed_bytes += size
            if isinstance(daily, dict):
                daily["audio_status"] = "expired"
                _atomic_write_json(daily_path, daily)
        except Exception as e:
            print(f"[Radar/Cleanup] Failed to delete {mp3_path}: {e}", flush=True)

    if deleted:
        print(f"[Radar/Cleanup] Deleted {len(deleted)} old Radar MP3(s) ({freed_bytes} bytes freed): {deleted}", flush=True)
    return {"retention_days": retention_days, "deleted_count": len(deleted), "deleted_files": deleted, "freed_bytes": freed_bytes}


async def run_daily_radar(
    *,
    date_str: Optional[str] = None,
    synthesize_audio: bool = True,
    max_tavily_queries: int = radar_sources.MAX_TAVILY_QUERIES,
    _already_acquired: bool = False,
) -> Dict[str, Any]:
    """Execute full daily Radar pipeline: collect -> dedupe -> select -> script -> TTS -> persist."""
    ensure_dirs()
    target_date = (date_str or "").strip() or today_jst_str()
    if not is_valid_date_str(target_date):
        raise ValueError(f"Invalid date format: {target_date!r} (expected YYYY-MM-DD)")

    if not _already_acquired:
        if not try_acquire_run(target_date):
            raise RuntimeError("Radar の収集はすでに実行中です。")

    usage_before_id = _get_usage_max_id()

    try:
        history = load_history()
        seen_urls = set(history.get("seen_urls", []))
        seen_titles = set(history.get("seen_titles", []))

        # Phase 1: Hybrid source collection
        _update_status(
            phase="collecting",
            message="RSS / Google News / Tavily から候補を収集中...",
            progress=15,
            date=target_date,
        )
        collect_res = await asyncio.to_thread(
            radar_sources.fetch_all_radar_candidates,
            target_date=target_date,
            excluded_urls=seen_urls,
            excluded_titles=seen_titles,
            max_tavily_queries=max_tavily_queries,
        )
        candidates = collect_res["candidates"]
        if not candidates:
            raise RuntimeError("新規候補が0件でした（すべて既出または取得エラー）。")

        # Phase 2: LLM selection (18-22 items)
        _update_status(
            phase="selecting",
            message=f"新規候補 {len(candidates)} 件から 18〜22 件を厳選中...",
            progress=40,
        )
        items, curator_note = await asyncio.to_thread(
            select_items_from_candidates,
            candidates,
            target_date,
        )
        if not items:
            raise RuntimeError("LLM 選定結果が 0 件でした。")

        discovery_count = sum(1 for it in items if it["category"] == "discovery")
        consumer_count = sum(1 for it in items if it["category"] == "consumer_client")
        selected_by_type = {
            "specialist_rss": sum(1 for it in items if it["source_type"] == "specialist_rss"),
            "google_news_rss": sum(1 for it in items if it["source_type"] == "google_news_rss"),
            "tavily": sum(1 for it in items if it["source_type"] == "tavily"),
        }

        # Phase 3: Radio-style digest script
        _update_status(
            phase="scripting",
            message=f"厳選 {len(items)} 件のダイジェスト台本を生成中...",
            progress=58,
            items_count=len(items),
        )
        script_text = await asyncio.to_thread(generate_digest_script, items, target_date)

        audio_filename = f"radar_{target_date}.mp3"
        mp3_path = RADAR_AUDIO_DIR / audio_filename

        usage_summary = _summarize_usage_since(usage_before_id)
        stats: Dict[str, Any] = {
            "raw_total": collect_res["raw_total"],
            "raw_by_type": collect_res["raw_by_type"],
            "deduped_total": len(candidates),
            "deduped_by_type": collect_res["deduped_by_type"],
            "selected_total": len(items),
            "selected_by_category": {
                "discovery": discovery_count,
                "consumer_client": consumer_count,
            },
            "selected_by_source_type": selected_by_type,
            "tavily_credits_used": collect_res["tavily_credits"],
            "llm_usage": usage_summary,
            "source_stats": collect_res["source_stats"],
        }

        daily_doc: Dict[str, Any] = {
            "date": target_date,
            "generated_at": datetime.now(JST).isoformat(),
            "audio_filename": audio_filename,
            "audio_status": "synthesizing" if synthesize_audio else "script_only",
            "audio_duration_sec": 0.0,
            "tts_engine": None,
            "script_text": script_text,
            "script_chars": len(script_text),
            "curator_note": curator_note,
            "enqueued": False,
            "queue_item_id": None,
            "items": items,
            "stats": stats,
        }

        daily_path = RADAR_DIR / f"daily_{target_date}.json"
        _atomic_write_json(daily_path, daily_doc)

        # Persist newly selected URLs & titles into history.json so Evergreen articles never repeat
        seen_url_set = set(history.get("seen_urls", []))
        seen_title_set = set(history.get("seen_titles", []))
        for it in items:
            nu = radar_sources.normalize_url(it.get("url", ""))
            nt = radar_sources.normalize_title(it.get("original_title") or it.get("catchy_headline") or "")
            if nu and nu not in seen_url_set:
                history["seen_urls"].append(nu)
                seen_url_set.add(nu)
            if len(nt) >= 14 and nt not in seen_title_set:
                history["seen_titles"].append(nt)
                seen_title_set.add(nt)
        save_history(history)

        # Phase 4: TTS Synthesis (AivisSpeech -> VOICEPEAK -> Edge-TTS)
        if synthesize_audio:
            _update_status(
                phase="synthesizing",
                message=f"ダイジェスト音声を合成中（{len(script_text)} 文字）...",
                progress=72,
                audio_status="synthesizing",
            )
            try:
                used_engine = await poc_pipeline.generate_speech_async(
                    script_text,
                    mp3_path,
                    voice=poc_pipeline.DEFAULT_VOICE,
                    engine=poc_pipeline.DEFAULT_TTS_ENGINE,
                    prepend_chime=True,
                )
                try:
                    dur = round(MP3(str(mp3_path)).info.length, 1)
                except Exception:
                    dur = round(len(script_text) / 5.5, 1)
                daily_doc["audio_status"] = "ready"
                daily_doc["audio_duration_sec"] = dur
                daily_doc["tts_engine"] = used_engine
            except Exception as e:
                print(f"[Radar/TTS] Synthesis failed: {e}", flush=True)
                daily_doc["audio_status"] = "failed"
                daily_doc["audio_error"] = str(e)
            _atomic_write_json(daily_path, daily_doc)

        # Refresh cleanup
        cleanup_old_radar_audio(retention_days=14)

        _update_status(
            running=False,
            phase="completed",
            message=(
                f"{target_date} の Radar 完了（{len(items)} 件 / "
                f"音声: {daily_doc['audio_status']} {daily_doc['audio_duration_sec']}秒）"
            ),
            progress=100,
            items_count=len(items),
            audio_status=daily_doc["audio_status"],
            finished_at=datetime.now(JST).isoformat(),
            error=None,
        )
        return daily_doc

    except Exception as e:
        print(f"[Radar] Pipeline failed: {e}", flush=True)
        _update_status(
            running=False,
            phase="failed",
            message=f"エラー: {e}",
            audio_status="failed",
            finished_at=datetime.now(JST).isoformat(),
            error=str(e),
        )
        raise


def enqueue_radar_digest(date_str: str, force: bool = False) -> Tuple[Dict[str, Any], bool, bool, Optional[str]]:
    """
    Enqueue a Radar daily digest MP3 into Readout's main playback queue.
    Returns: (queue_item, already_enqueued, needs_bg_tts, script_text_if_needed)
    """
    ensure_dirs()
    target = (date_str or "").strip()
    if not is_valid_date_str(target):
        raise ValueError(f"Invalid date format: {target!r}")

    daily_path = RADAR_DIR / f"daily_{target}.json"
    daily = _read_json(daily_path)
    if not daily:
        raise FileNotFoundError(f"Radar data not found for {target}")

    radar_url = f"radar:{target}"

    # Avoid duplicate unread queue entries unless force=True
    if not force:
        existing_qid = daily.get("queue_item_id")
        if existing_qid:
            existing_item = queue_manager.get_item(existing_qid)
            if existing_item and existing_item.get("status") != "listened":
                mp3_ok = (OUTPUT_DIR / (existing_item.get("audio_filename") or f"{existing_qid}.mp3")).exists()
                if mp3_ok or existing_item.get("status") in ("processing", "pending"):
                    return queue_manager._enrich_item(existing_item), True, False, None

    items = daily.get("items") or []
    disc_n = sum(1 for it in items if it.get("category") == "discovery")
    cons_n = sum(1 for it in items if it.get("category") == "consumer_client")
    display_title = f"[RADAR] {target} 独自データ・消費財レーダー（{len(items)}件）"
    summary = (
        f"発想・ユニーク計測 {disc_n} 件 ＋ 生活者・消費財現場 {cons_n} 件。"
        + (f" {daily.get('curator_note')}" if daily.get("curator_note") else "")
    ).strip()
    script_text = daily.get("script_text") or ""

    item = queue_manager.add_item(
        url=radar_url,
        title=display_title,
        item_type="radar",
    )
    item_id = item["id"]
    dest_mp3 = OUTPUT_DIR / f"{item_id}.mp3"
    dest_txt = OUTPUT_DIR / f"{item_id}.txt"
    dest_txt.write_text(script_text, encoding="utf-8")

    pre_mp3 = RADAR_AUDIO_DIR / (daily.get("audio_filename") or f"radar_{target}.mp3")
    needs_bg_tts = True

    if daily.get("audio_status") == "ready" and pre_mp3.exists() and pre_mp3.stat().st_size > 0:
        shutil.copy2(str(pre_mp3), str(dest_mp3))
        dur = float(daily.get("audio_duration_sec") or 0.0)
        if dur <= 0:
            try:
                dur = round(MP3(str(dest_mp3)).info.length, 1)
            except Exception:
                dur = round(len(script_text) / 5.5, 1)
        item = queue_manager.update_item(
            item_id,
            title=display_title,
            summary=summary,
            source_name="Readout Radar",
            published_at=target,
            audio_duration_sec=dur,
            tts_engine=daily.get("tts_engine"),
            status="ready",
            error_message=None,
        ) or item
        needs_bg_tts = False
    else:
        item = queue_manager.update_item(
            item_id,
            title=display_title,
            summary=summary,
            source_name="Readout Radar",
            published_at=target,
            status="processing",
        ) or item

    daily["enqueued"] = True
    daily["queue_item_id"] = item_id
    _atomic_write_json(daily_path, daily)

    return queue_manager._enrich_item(item), False, needs_bg_tts, (script_text if needs_bg_tts else None)


def mark_item_sent_to_matrix(date_str: str, item_id: str, note_id: str) -> Optional[Dict[str, Any]]:
    """Persist `sent_to_matrix = True` for a Radar item in daily_YYYY-MM-DD.json."""
    ensure_dirs()
    target = (date_str or "").strip()
    if not is_valid_date_str(target):
        return None
    daily_path = RADAR_DIR / f"daily_{target}.json"
    daily = _read_json(daily_path)
    if not daily or not isinstance(daily.get("items"), list):
        return None
    updated = None
    for it in daily["items"]:
        if it.get("id") == item_id:
            it["sent_to_matrix"] = True
            it["matrix_note_id"] = note_id
            it["matrix_sent_at"] = datetime.now(JST).isoformat()
            updated = it
            break
    if updated is not None:
        _atomic_write_json(daily_path, daily)
    return updated


def main() -> None:
    parser = argparse.ArgumentParser(description="Readout Daily Radar CLI")
    parser.add_argument("--run", action="store_true", help="Run daily Radar collection, selection, script, and audio")
    parser.add_argument("--date", type=str, default=None, help="Target date YYYY-MM-DD (default: today JST)")
    parser.add_argument("--no-audio", action="store_true", help="Skip TTS synthesis (scripts only)")
    parser.add_argument("--max-tavily", type=int, default=radar_sources.MAX_TAVILY_QUERIES, help="Max Tavily credits (<= 6)")
    args = parser.parse_args()

    if args.run:
        res = asyncio.run(
            run_daily_radar(
                date_str=args.date,
                synthesize_audio=not args.no_audio,
                max_tavily_queries=min(radar_sources.MAX_TAVILY_QUERIES, max(0, args.max_tavily)),
            )
        )
        st = res.get("stats", {})
        print(
            f"[+] Radar finished for {res['date']}: "
            f"{len(res.get('items', []))} items "
            f"(discovery={st.get('selected_by_category', {}).get('discovery', 0)}, "
            f"consumer_client={st.get('selected_by_category', {}).get('consumer_client', 0)}), "
            f"audio={res.get('audio_status')} ({res.get('audio_duration_sec')}s, engine={res.get('tts_engine')}), "
            f"tavily_credits={st.get('tavily_credits_used', 0)}, "
            f"llm_cost_jpy={st.get('llm_usage', {}).get('cost_jpy', 0)}"
        )
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
