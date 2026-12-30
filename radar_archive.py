#!/usr/bin/env python3
"""
Readout Radar - Verified Past-Idea Archive Pool (`data/radar/archive_pool.json`)
Collects timeless, real-world clever data-collection cases from the past 10-15 years
across an 8 Domain x 6 Method matrix (48 cells):
  - Domains: 生活・家事 / 小売・店舗 / 食品・CPG / 健康・非侵襲 / 都市・移動 / 農業・環境 / 市民科学・研究 / 工場・現場
  - Methods: 音・振動 / 画像・視線 / 廃棄物・ゴミ・下水 / 購買・レシート / 電力・インフラ / アナログ工夫・行動ログ

Cost-conscious design:
  - Uses Tavily `search_depth="basic"`, `max_results=10` (1 credit per query, NO month time_range)
  - Batches multiple cells into one LLM extraction call (`gpt-6-luna` primary, Gemini fallback)
    via `poc_pipeline`, logged automatically to `Fal/data/api_usage.db`
  - Every item URL and source_name is strictly bound from Tavily search results (never LLM-invented)
  - Tracks searched cells to prevent duplicate exploration
  - Deduplicates against existing archive pool AND `data/radar/history.json`

CLI:
  python radar_archive.py --stats
  python radar_archive.py --refill --queries 5
  python radar_archive.py --init --queries 30
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sqlite3
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import requests
from dotenv import load_dotenv

import poc_pipeline
import radar_sources
import usage_tracker

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent
DEV_DIR = BASE_DIR.parent
LIFELOG_DIR = DEV_DIR / "LifeLog"
for _env_file in (BASE_DIR / ".env", DEV_DIR / ".env", LIFELOG_DIR / ".env"):
    if _env_file.exists():
        load_dotenv(_env_file, override=False)

JST = timezone(timedelta(hours=9))
DATA_DIR = BASE_DIR / "data"
RADAR_DIR = DATA_DIR / "radar"
ARCHIVE_FILE = RADAR_DIR / "archive_pool.json"
RAW_CACHE_FILE = RADAR_DIR / "archive_raw_cache.json"
HISTORY_FILE = RADAR_DIR / "history.json"

_FILE_LOCK = threading.RLock()

AUTO_REFILL_LOW_WATERMARK = 30
WEEKLY_REFILL_CAP = 150
AUTO_REFILL_QUERIES = 4
DEFAULT_INIT_QUERIES = 30
MAX_INIT_QUERIES = 35
MAX_BULK_QUERIES = 85
TAVILY_ARCHIVE_MAX_RESULTS = 15

ARCHIVE_DOMAINS: List[str] = [
    "生活・家事",
    "小売・店舗",
    "食品・CPG",
    "健康・非侵襲",
    "都市・移動",
    "農業・環境",
    "市民科学・研究",
    "工場・現場",
]

ARCHIVE_METHODS: List[str] = [
    "音・振動",
    "画像・視線",
    "廃棄物・ゴミ・下水",
    "購買・レシート",
    "電力・インフラ",
    "アナログ工夫・行動ログ",
]

DOMAIN_CATEGORY_MAP: Dict[str, str] = {
    "生活・家事": "consumer_client",
    "小売・店舗": "consumer_client",
    "食品・CPG": "consumer_client",
    "健康・非侵襲": "discovery",
    "都市・移動": "discovery",
    "農業・環境": "discovery",
    "市民科学・研究": "discovery",
    "工場・現場": "discovery",
}

METHOD_LENS_MAP: Dict[str, str] = {
    "音・振動": "新しい行動計測",
    "画像・視線": "新しい行動計測",
    "廃棄物・ゴミ・下水": "副産物データ転用",
    "購買・レシート": "副産物データ転用",
    "電力・インフラ": "副産物データ転用",
    "アナログ工夫・行動ログ": "発想・仕組み",
}

DOMAIN_QUERY_TERMS: Dict[str, Tuple[str, str]] = {
    "生活・家事": ("household kitchen laundry home daily life", "家事 冷蔵庫 キッチン 洗濯 暮らし"),
    "小売・店舗": ("retail store supermarket shelf shopper", "小売 店舗 売場 スーパー 店頭"),
    "食品・CPG": ("CPG FMCG food beverage packaging consumer brand", "食品 飲料 日用品 消費財 パッケージ"),
    "健康・非侵襲": ("healthcare sleep elderly patient wellness", "健康 睡眠 高齢者 介護 医療"),
    "都市・移動": ("city urban traffic street transit infrastructure", "都市 交通 道路 街 移動"),
    "農業・環境": ("agriculture farm wildlife forest ocean climate", "農業 森林 野生動物 環境 生態"),
    "市民科学・研究": ("citizen science crowdsourcing volunteers university study", "市民科学 ボランティア 参加型 研究"),
    "工場・現場": ("factory manufacturing logistics warehouse field worker", "工場 製造 物流 現場 点検 職人"),
}

METHOD_QUERY_TERMS: Dict[str, Tuple[str, str]] = {
    "音・振動": ("acoustic sound microphone vibration sensor", "音 音響 振動 マイク 異音"),
    "画像・視線": ("computer vision camera photo eye tracking", "カメラ 画像 写真 視線 映像"),
    "廃棄物・ゴミ・下水": ("wastewater sewage trash garbage waste bin", "ゴミ 廃棄物 下水 ごみ箱 残飯"),
    "購買・レシート": ("receipt scanning barcode loyalty card purchase", "レシート 購買 バーコード QR ポイント"),
    "電力・インフラ": ("smart meter electricity water usage utility wifi", "電力 スマートメーター 水道 Wi-Fi 設備"),
    "アナログ工夫・行動ログ": ("sticker button diary gamified log analog clever", "アナログ ボタン スタンプ 日記 ゲーム 工夫"),
}


def ensure_dirs() -> None:
    RADAR_DIR.mkdir(parents=True, exist_ok=True)
    if not ARCHIVE_FILE.exists():
        _atomic_write_json(
            ARCHIVE_FILE,
            {
                "version": 1,
                "updated_at": datetime.now(JST).isoformat(),
                "searched_cells": [],
                "items": [],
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


def load_archive_pool() -> Dict[str, Any]:
    ensure_dirs()
    data = _read_json(ARCHIVE_FILE, {}) or {}
    if not isinstance(data.get("items"), list):
        data["items"] = []
    if not isinstance(data.get("searched_cells"), list):
        data["searched_cells"] = []
    data.setdefault("version", 1)
    return data


def save_archive_pool(pool: Dict[str, Any]) -> None:
    pool["updated_at"] = datetime.now(JST).isoformat()
    _atomic_write_json(ARCHIVE_FILE, pool)


def make_cell_key(domain: str, method: str, round_num: int = 1) -> str:
    if round_num <= 1:
        return f"{domain}|{method}"
    return f"{domain}|{method}|r{round_num}"


def list_all_cells(round_num: int = 1) -> List[Tuple[str, str]]:
    """Return all 48 (domain, method) pairs interleaved diagonally so slices stay diverse."""
    cells: List[Tuple[str, str]] = []
    n_d = len(ARCHIVE_DOMAINS)
    n_m = len(ARCHIVE_METHODS)
    shift = (round_num - 1) % n_m
    for step in range(n_m):
        for i in range(n_d):
            cells.append((ARCHIVE_DOMAINS[i], ARCHIVE_METHODS[(i + step + shift) % n_m]))
    return cells


def list_all_matrix_slots(max_rounds: int = 3) -> List[Tuple[str, str, int]]:
    """Return all 144 (domain, method, round_num) slots across Rounds 1-3 (48 cells each)."""
    slots: List[Tuple[str, str, int]] = []
    for r in range(1, max_rounds + 1):
        for domain, method in list_all_cells(round_num=r):
            slots.append((domain, method, r))
    return slots


# Round 2 (EN alternate angle: brands / startups / patents / civic proxy indicators)
# Round 3 (JA domestic angle: 企業R&D / 自治体実証 / 小売現場 / 特許 / 行動観察)
ROUND2_DOMAIN_TERMS: Dict[str, str] = {
    "生活・家事": "startup brand home appliance consumer diary ethnography",
    "小売・店舗": "grocery store supermarket brand shopper analytics startup",
    "食品・CPG": "FMCG consumer goods manufacturer packaging brand loyalty",
    "健康・非侵襲": "hospital clinic eldercare startup health screening passive",
    "都市・移動": "municipality city transit road sidewalk parking startup",
    "農業・環境": "farm orchard wildlife ocean forest conservation project",
    "市民科学・研究": "museum archive university crowdsourced game volunteers",
    "工場・現場": "manufacturing warehouse construction maintenance inspection startup",
}

ROUND2_METHOD_TERMS: Dict[str, str] = {
    "音・振動": "microphone acoustic sound signature vibration anomaly patent",
    "画像・視線": "camera timelapse thermal eye-tracking photo submission",
    "廃棄物・ゴミ・下水": "garbage waste audit compost sewage biomarker tracking",
    "購買・レシート": "receipt loyalty barcode QR code return reason panel",
    "電力・インフラ": "smart meter utility water flow Wi-Fi signal occupancy",
    "アナログ工夫・行動ログ": "button sticker tally postcard physical trigger habit log",
}

ROUND3_DOMAIN_TERMS: Dict[str, str] = {
    "生活・家事": "家電 住宅 キッチン 洗濯 掃除 日常 暮らし 自治体 企業",
    "小売・店舗": "スーパー ドラッグストア コンビニ 売場 店頭 棚 小売",
    "食品・CPG": "食品 飲料 日用品 化粧品 メーカー ブランド 商品開発",
    "健康・非侵襲": "介護 見守り 病院 睡眠 歩行 発声 健康 自治体",
    "都市・移動": "自治体 道路 バス 電車 マンホール 公園 街づくり",
    "農業・環境": "農家 漁業 森林 河川 野生動物 環境 調査",
    "市民科学・研究": "市民科学 参加型 博物館 大学 調査 投稿 ゲーム",
    "工場・現場": "工場 物流 建設 インフラ 点検 設備 保守 職人",
}

ROUND3_METHOD_TERMS: Dict[str, str] = {
    "音・振動": "音 異音 振動 マイク 音響 周波数 実証 事例",
    "画像・視線": "カメラ 映像 写真 視線 熱画像 撮影 事例",
    "廃棄物・ゴミ・下水": "ゴミ ごみ収集 下水 残飯 食品ロス 廃棄 実証 事例",
    "購買・レシート": "レシート ID-POS QR バーコード 返品 口コミ 事例",
    "電力・インフラ": "電力 スマートメーター 水道 ガス Wi-Fi 人感 事例",
    "アナログ工夫・行動ログ": "スタンプ ボタン 日記 チェック表 貼り紙 参加 工夫 事例",
}


def build_cell_query(domain: str, method: str, prefer_ja: bool = False, round_num: int = 1) -> str:
    if round_num == 2:
        return f"{ROUND2_DOMAIN_TERMS[domain]} {ROUND2_METHOD_TERMS[method]} proxy data case study"
    if round_num == 3:
        return f"{ROUND3_DOMAIN_TERMS[domain]} {ROUND3_METHOD_TERMS[method]} データ収集 活用"
    d_en, d_ja = DOMAIN_QUERY_TERMS[domain]
    m_en, m_ja = METHOD_QUERY_TERMS[method]
    if prefer_ja:
        return f"{d_ja} {m_ja} 独自データ 行動計測 事例"
    return f"clever real-world data collection case study {d_en} {m_en}"


def get_archive_stats(pool: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    p = pool if pool is not None else load_archive_pool()
    items = p.get("items") or []
    delivered = [it for it in items if it.get("delivered_date")]
    undelivered = [it for it in items if not it.get("delivered_date")]
    by_domain: Dict[str, int] = {}
    by_method: Dict[str, int] = {}
    for it in undelivered:
        d = it.get("domain") or "unknown"
        m = it.get("method") or "unknown"
        by_domain[d] = by_domain.get(d, 0) + 1
        by_method[m] = by_method.get(m, 0) + 1
    total_cells = len(list_all_matrix_slots(max_rounds=3))
    searched = set(p.get("searched_cells") or [])
    return {
        "total_items": len(items),
        "undelivered_count": len(undelivered),
        "delivered_count": len(delivered),
        "searched_cells_count": len(searched),
        "remaining_cells_count": max(0, total_cells - len(searched)),
        "total_cells": total_cells,
        "undelivered_by_domain": by_domain,
        "undelivered_by_method": by_method,
    }


def _load_history_exclusions() -> Tuple[Set[str], Set[str], Set[str]]:
    """Return (excluded_urls, excluded_titles, excluded_entities) from history.json."""
    h = _read_json(HISTORY_FILE, {}) or {}
    urls = {radar_sources.normalize_url(u) for u in (h.get("seen_urls") or []) if u}
    titles = {
        radar_sources.normalize_title(t)
        for t in (h.get("seen_titles") or [])
        if t and len(radar_sources.normalize_title(t)) >= 12
    }
    entities: Set[str] = set()
    for rt in h.get("recent_topics") or []:
        if isinstance(rt, dict):
            ent = _norm_entity(rt.get("entity") or "")
            if len(ent) >= 3:
                entities.add(ent)
            if rt.get("url"):
                urls.add(radar_sources.normalize_url(rt["url"]))
    return urls, titles, entities


def _norm_entity(text: str) -> str:
    return re.sub(r"[\s\-_・.,/()（）「」『』\[\]]+", "", (text or "").lower())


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


def _summarize_archive_usage_since(before_id: int) -> Dict[str, Any]:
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
                WHERE id > ? AND app = 'Readout' AND feature = 'radar_archive_extract'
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


def _call_archive_llm(prompt: str, max_completion_tokens: int = 8192) -> str:
    """Primary: gpt-6-luna (usage_tracker logged). Fallback: Gemini."""
    try:
        return poc_pipeline.call_openai_chat(
            prompt,
            model=poc_pipeline.DEFAULT_TEXT_MODEL,
            max_completion_tokens=max_completion_tokens,
            reasoning_effort="low",
            response_format={"type": "json_object"},
            feature="radar_archive_extract",
            timeout=150,
        )
    except Exception as e:
        print(f"  [Radar/Archive] OpenAI failed ({e}); falling back to Gemini...", flush=True)
        text, _used = poc_pipeline.call_gemini_text_fallback(
            prompt,
            max_output_tokens=max_completion_tokens,
            thinking_budget=0,
            feature="radar_archive_extract",
        )
        return text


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
    raise ValueError(f"Could not parse JSON object from archive LLM output: {raw[:200]}")


def _tavily_search_archive(query: str, timeout: int = 25) -> Tuple[List[Dict[str, Any]], int, str]:
    """Run a single Tavily basic search (NO time_range so classic 10-15y cases appear)."""
    api_key = (os.getenv("TAVILY_API_KEY") or "").strip()
    if not api_key:
        return [], 0, "TAVILY_API_KEY not set"

    payload = {
        "api_key": api_key,
        "query": query,
        "search_depth": "basic",
        "max_results": TAVILY_ARCHIVE_MAX_RESULTS,
        "include_answer": False,
        "include_raw_content": False,
    }
    try:
        resp = requests.post(
            "https://api.tavily.com/search",
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=timeout,
        )
        if resp.status_code >= 400:
            return [], 0, f"HTTP {resp.status_code}"
        data = resp.json()
        results: List[Dict[str, Any]] = []
        for r in data.get("results") or []:
            title = radar_sources.clean_text(r.get("title") or "", 220)
            url = (r.get("url") or "").strip()
            snippet = radar_sources.clean_text(r.get("content") or "", 460)
            pub = str(r.get("published_date") or "")[:32]
            if title and url and url.startswith(("http://", "https://")):
                results.append(
                    {
                        "title": title,
                        "url": url,
                        "source_name": radar_sources.domain_from_url(url) or "web",
                        "snippet": snippet,
                        "published_at": pub,
                    }
                )
        return results, 1, ""
    except Exception as e:
        return [], 0, f"{type(e).__name__}: {str(e)[:120]}"


def _build_archive_extract_prompt(
    batch_candidates: List[Dict[str, Any]],
    existing_entities: List[str],
    target_min: int,
    target_max: int,
    *,
    domain: str = "",
    method: str = "",
) -> str:
    lines = []
    for c in batch_candidates:
        lines.append(
            f"[{c['cid']}] ({c['source_name']} | {c.get('published_at') or 'n/a'})\n"
            f"URL: {c['url']}\n"
            f"TITLE: {c['title']}\n"
            f"SNIPPET: {c['snippet']}"
        )
    catalog = "\n\n".join(lines)
    ex_block = "、".join(existing_entities[:60]) if existing_entities else "（なし）"
    cell_label = f"{domain} × {method}" if (domain and method) else "各領域"

    return f"""あなたは市場調査・生活者インサイトの企画＆R&D視点を持つ「独自データ収集・発想アーカイブ」の編集者です。

以下は「**{cell_label}**」の切り口で検索された候補一覧（全 {len(batch_candidates)} 件）です。
この中から、**実在する企業・サービス・自治体・研究事例**で、「おー、そういううまいデータの取り方があったか！」「意外な代替指標（プロキシ）だ」「生活者の小さな不満や行動を上手にデータ化している」と思える**具体的で発想の柔らかい事例を {target_min}〜{target_max} 件**厳選・構造化してください。

### 厳選基準（厳守）
- 最新ニュースである必要はない（2011年〜2026年の名事例・実証・サービスを広く歓迎）。
- 抽象的な「〜の重要性」「まとめ記事」「SEOブログ」「ツール紹介リスト」「製品カタログ」は除外すること。
- 可能な限り「特定の1つの企業/サービス/自治体/研究プロジェクト」が主語になっている具体事例を選ぶこと。
- 既存のアドテク（広告ターゲティング、リテールメディア枠、ROAS改善）は除外すること。
- **既存アーカイブ・既出と実質同じ企業/プロジェクトの重複は除外すること**：
  既存リスト: {ex_block}
- 同一候補内でも同じ企業・同じプロジェクトは1件に絞ること。
- **厳守（URL 紐づけの正確性）**: 各出力には、その事例の根拠となった候補の `cid` と `source_url`（上記 `URL:` 行の完全コピー）を必ず両方記載すること。別候補の URL や情報を絶対に混ぜないこと。
- TITLE / SNIPPET に書かれた事実だけを基に記述し、年号・数値・仕様を捏造しないこと（年代が明確に分からなければ `year_hint` は `""`）。

### 出力形式（厳守：JSONオブジェクトのみ）
```json
{{
  "items": [
    {{
      "cid": "A001",
      "source_url": "https://...（候補のURLをそのまま完全一致でコピー）",
      "title": "モノや情景が浮かぶ具体的な日本語1行見出し（24〜42文字目安、煽り語禁止）",
      "entity": "企業・サービス・自治体・研究機関名",
      "year_hint": "2018",
      "domain_override": "",
      "method_override": "",
      "summary_ja": "2〜3行の落ち着いた日本語。どんな工夫・プロキシで何のデータをどう集めたか。",
      "why_interesting_ja": "発想のヒント・クライアント視点で何が面白いか1行（24〜52文字目安）"
    }}
  ]
}}
```
※`domain_override` / `method_override` は通常空文字 `""` にしてください。候補記事の実際のテーマが「{cell_label}」と大きく異なる場合のみ、次から最も近いものを指定してください：
- domain 選択肢: {" / ".join(ARCHIVE_DOMAINS)}
- method 選択肢: {" / ".join(ARCHIVE_METHODS)}

### 候補一覧（全 {len(batch_candidates)} 件）
{catalog}
"""


def _next_archive_id(existing_items: List[Dict[str, Any]]) -> int:
    max_id = 0
    for it in existing_items:
        m = re.match(r"^arch_(\d+)$", str(it.get("id") or ""))
        if m:
            max_id = max(max_id, int(m.group(1)))
    return max_id + 1


def _append_raw_cache(entries: List[Dict[str, Any]]) -> None:
    if not entries:
        return
    cache = _read_json(RAW_CACHE_FILE, []) or []
    if not isinstance(cache, list):
        cache = []
    cache.extend(entries)
    _atomic_write_json(RAW_CACHE_FILE, cache)


def _match_candidate_strict(
    row: Dict[str, Any],
    cand_map: Dict[str, Dict[str, Any]],
    url_map: Dict[str, Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """
    Strictly bind LLM output to its exact Tavily candidate using BOTH `cid` and `source_url`.
    Prevents off-by-N CID hallucinations completely.
    """
    cid = str(row.get("cid") or "").strip()
    echo_url = str(row.get("source_url") or "").strip()
    echo_nurl = radar_sources.normalize_url(echo_url) if echo_url else ""

    if echo_nurl and echo_nurl in url_map:
        # Exact URL echo matches a real candidate in THIS cell (even if cid number slipped)
        return url_map[echo_nurl]
    if cid in cand_map:
        # If source_url was echoed and does NOT match cid's URL, reject mismatch!
        if echo_nurl:
            orig_nurl = radar_sources.normalize_url(cand_map[cid]["url"])
            if echo_nurl != orig_nurl:
                return None
            return cand_map[cid]
        # Require source_url echo to prevent blind cid mismatch
        return None
    return None


def refill_archive(
    *,
    max_queries: int = AUTO_REFILL_QUERIES,
    batch_size: int = 1,
    is_init: bool = False,
    is_bulk: bool = False,
    target_total: Optional[int] = None,
    prefer_round_order: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """
    Search unsearched (domain, method, round) matrix slots via Tavily and extract verified
    unique past-idea cases into `data/radar/archive_pool.json`.
    Processes 1 cell per LLM call with strict `source_url` echo matching so URL/content
    mismatches cannot occur, and caches raw Tavily responses for 0-credit re-extraction.
    """
    ensure_dirs()
    api_key = (os.getenv("TAVILY_API_KEY") or "").strip()
    if not api_key:
        print("[Radar/Archive] TAVILY_API_KEY not configured; skipping refill.", flush=True)
        return {
            "triggered": False,
            "reason": "TAVILY_API_KEY not set",
            "added_count": 0,
            "credits_used": 0,
            "mismatch_rejected_total": 0,
            "llm_usage": {"calls": 0, "cost_usd": 0.0, "cost_jpy": 0.0},
        }

    cap = MAX_BULK_QUERIES if is_bulk else (MAX_INIT_QUERIES if is_init else 10)
    target_queries = max(0, min(cap, int(max_queries)))
    if target_queries == 0:
        return {"triggered": False, "reason": "queries=0", "added_count": 0, "credits_used": 0, "mismatch_rejected_total": 0}

    pool = load_archive_pool()
    if target_total is not None and len(pool.get("items") or []) >= target_total:
        return {
            "triggered": False,
            "reason": f"target_total_reached ({len(pool.get('items') or [])} >= {target_total})",
            "added_count": 0,
            "credits_used": 0,
            "mismatch_rejected_total": 0,
            "stats": get_archive_stats(pool),
        }

    searched_set = set(pool.get("searched_cells") or [])
    rounds = prefer_round_order or [1, 2, 3]
    all_slots: List[Tuple[str, str, int]] = []
    for r in rounds:
        for dom, mth in list_all_cells(round_num=r):
            all_slots.append((dom, mth, r))
    unsearched = [s for s in all_slots if make_cell_key(s[0], s[1], s[2]) not in searched_set]

    if not unsearched:
        print("[Radar/Archive] All matrix slots already searched.", flush=True)
        return {
            "triggered": False,
            "reason": "all_cells_searched",
            "added_count": 0,
            "credits_used": 0,
            "mismatch_rejected_total": 0,
            "stats": get_archive_stats(pool),
        }

    chosen_slots = unsearched[:target_queries]
    usage_before_id = _get_usage_max_id()

    hist_urls, hist_titles, _hist_entities = _load_history_exclusions()
    pool_urls = {radar_sources.normalize_url(it.get("url") or "") for it in pool["items"] if it.get("url")}
    pool_titles = {
        radar_sources.normalize_title(it.get("title") or "")
        for it in pool["items"]
        if it.get("title")
    }
    pool_entities = {
        _norm_entity(it.get("entity") or "")
        for it in pool["items"]
        if _norm_entity(it.get("entity") or "")
    }
    existing_entity_labels: List[str] = [
        str(it.get("entity") or it.get("title") or "")[:40]
        for it in pool["items"]
        if (it.get("entity") or it.get("title"))
    ]

    total_credits = 0
    total_raw_results = 0
    total_added = 0
    total_mismatch_rejected = 0
    added_items: List[Dict[str, Any]] = []
    cells_completed: List[str] = []
    next_id_num = _next_archive_id(pool["items"])

    for cell_idx, (domain, method, round_num) in enumerate(chosen_slots):
        if target_total is not None and len(pool["items"]) >= target_total:
            print(f"[Radar/Archive] Reached target_total={target_total} (items={len(pool['items'])}); stopping early.", flush=True)
            break

        prefer_ja = (round_num == 3) or (round_num == 1 and cell_idx % 3 == 2)
        query = build_cell_query(domain, method, prefer_ja=prefer_ja, round_num=round_num)
        lang_tag = "JA" if prefer_ja else "EN"
        print(
            f"[Radar/Archive] Query {cell_idx + 1}/{len(chosen_slots)} (R{round_num}/{lang_tag}): "
            f"{domain} × {method} [pool={len(pool['items'])}]",
            flush=True,
        )
        results, credit, err = _tavily_search_archive(query)
        total_credits += credit
        if err:
            print(f"  -> Tavily error: {err}", flush=True)
            continue

        cell_key = make_cell_key(domain, method, round_num)
        cells_completed.append(cell_key)
        total_raw_results += len(results)
        _append_raw_cache(
            [
                {
                    "fetched_at": datetime.now(JST).isoformat(),
                    "cell": cell_key,
                    "round": round_num,
                    "domain": domain,
                    "method": method,
                    "query": query,
                    "results": results,
                }
            ]
        )

        cell_candidates: List[Dict[str, Any]] = []
        seen_cell_urls: Set[str] = set()
        for r in results:
            nurl = radar_sources.normalize_url(r["url"])
            if not nurl or nurl in hist_urls or nurl in pool_urls or nurl in seen_cell_urls:
                continue
            seen_cell_urls.add(nurl)
            cid = f"A{len(cell_candidates) + 1:03d}"
            cell_candidates.append(
                {
                    "cid": cid,
                    "domain": domain,
                    "method": method,
                    "title": r["title"],
                    "url": r["url"],
                    "source_name": r["source_name"],
                    "snippet": r["snippet"],
                    "published_at": r["published_at"],
                }
            )

        if cell_candidates:
            prompt = _build_archive_extract_prompt(
                batch_candidates=cell_candidates,
                existing_entities=existing_entity_labels,
                target_min=min(4, len(cell_candidates)),
                target_max=min(9, len(cell_candidates)),
                domain=domain,
                method=method,
            )
            try:
                raw_llm = _call_archive_llm(prompt, max_completion_tokens=4096)
                parsed = _extract_json_object(raw_llm)
            except Exception as e:
                print(f"  -> Archive LLM extract failed for cell {cell_key}: {e}", flush=True)
                parsed = {"items": []}

            cand_map = {c["cid"]: c for c in cell_candidates}
            url_map = {radar_sources.normalize_url(c["url"]): c for c in cell_candidates}
            now_iso = datetime.now(JST).isoformat()
            cell_added = 0
            rejected_mismatch = 0

            for row in parsed.get("items") or []:
                if not isinstance(row, dict):
                    continue
                orig = _match_candidate_strict(row, cand_map, url_map)
                if orig is None:
                    rejected_mismatch += 1
                    total_mismatch_rejected += 1
                    continue
                nurl = radar_sources.normalize_url(orig["url"])
                title = str(row.get("title") or "").strip()
                entity = str(row.get("entity") or "").strip()
                ntitle = radar_sources.normalize_title(title)
                nent = _norm_entity(entity)
                summary_ja = str(row.get("summary_ja") or "").strip()
                why_ja = str(row.get("why_interesting_ja") or "").strip()
                year_hint = str(row.get("year_hint") or "").strip()
                if year_hint and not re.match(r"^(?:19|20)\d{2}$", year_hint):
                    year_m = re.search(r"(?:19|20)\d{2}", year_hint)
                    year_hint = year_m.group(0) if year_m else ""
                if not year_hint and orig.get("published_at"):
                    pm = re.match(r"^((?:19|20)\d{2})", str(orig["published_at"]))
                    if pm:
                        year_hint = pm.group(1)

                dom_ov = str(row.get("domain_override") or "").strip()
                mth_ov = str(row.get("method_override") or "").strip()
                final_domain = dom_ov if dom_ov in ARCHIVE_DOMAINS else orig["domain"]
                final_method = mth_ov if mth_ov in ARCHIVE_METHODS else orig["method"]

                if not title or not summary_ja:
                    continue
                if nurl in pool_urls or nurl in hist_urls:
                    continue
                if len(ntitle) >= 12 and (ntitle in pool_titles or ntitle in hist_titles):
                    continue
                if len(nent) >= 4 and nent in pool_entities:
                    continue

                item = {
                    "id": f"arch_{next_id_num:03d}",
                    "title": title,
                    "entity": entity,
                    "url": orig["url"],
                    "source_name": orig["source_name"],
                    "year_hint": year_hint,
                    "domain": final_domain,
                    "method": final_method,
                    "category": DOMAIN_CATEGORY_MAP.get(final_domain, "discovery"),
                    "lens": METHOD_LENS_MAP.get(final_method, "発想・仕組み"),
                    "summary_ja": summary_ja,
                    "why_interesting_ja": why_ja,
                    "created_at": now_iso,
                    "delivered_date": None,
                }
                next_id_num += 1
                pool["items"].append(item)
                added_items.append(item)
                pool_urls.add(nurl)
                if len(ntitle) >= 12:
                    pool_titles.add(ntitle)
                if len(nent) >= 4:
                    pool_entities.add(nent)
                if entity:
                    existing_entity_labels.append(entity)
                cell_added += 1
                total_added += 1

            print(f"  -> +{cell_added} verified item(s) (mismatch_rejected={rejected_mismatch}, pool={len(pool['items'])})", flush=True)

        if cell_key not in searched_set:
            pool["searched_cells"].append(cell_key)
            searched_set.add(cell_key)
        save_archive_pool(pool)

    usage_summary = _summarize_archive_usage_since(usage_before_id)
    stats = get_archive_stats(pool)
    return {
        "triggered": True,
        "cells_searched": len(cells_completed),
        "raw_results": total_raw_results,
        "added_count": total_added,
        "credits_used": total_credits,
        "mismatch_rejected_total": total_mismatch_rejected,
        "llm_usage": usage_summary,
        "stats": stats,
        "sample_added": [
            {
                "id": it["id"],
                "year_hint": it["year_hint"],
                "domain": it["domain"],
                "method": it["method"],
                "entity": it["entity"],
                "title": it["title"],
                "url": it["url"],
            }
            for it in added_items[:10]
        ],
    }


def maybe_auto_refill(target_date: Optional[str] = None) -> Dict[str, Any]:
    """
    Automatic maintenance hook for daily `radar_engine.py`:
      - Refills 4 unsearched cells (~15-25 items) when undelivered < 30
      - OR on Sundays (weekday==6) when undelivered < 150
    """
    pool = load_archive_pool()
    stats = get_archive_stats(pool)
    undelivered = stats["undelivered_count"]
    remaining_cells = stats["remaining_cells_count"]

    if remaining_cells <= 0:
        return {"triggered": False, "reason": "all_cells_searched", "stats": stats}

    ref_date = datetime.now(JST).date()
    if target_date:
        try:
            ref_date = datetime.strptime(target_date[:10], "%Y-%m-%d").date()
        except ValueError:
            pass
    is_sunday = ref_date.weekday() == 6

    should_refill = (undelivered < AUTO_REFILL_LOW_WATERMARK) or (is_sunday and undelivered < WEEKLY_REFILL_CAP)
    if not should_refill:
        return {"triggered": False, "reason": f"sufficient_pool ({undelivered})", "stats": stats}

    print(
        f"[Radar/Archive] Auto-refill triggered (undelivered={undelivered}, sunday={is_sunday}, remaining_cells={remaining_cells})",
        flush=True,
    )
    return refill_archive(max_queries=AUTO_REFILL_QUERIES, batch_size=AUTO_REFILL_QUERIES, is_init=False)


def pick_archive_items(
    count: int,
    target_date: str,
    excluded_urls: Optional[Set[str]] = None,
    excluded_entities: Optional[Set[str]] = None,
) -> List[Dict[str, Any]]:
    """
    Pick `count` undelivered archive items with balanced domain & method diversity.
    Deterministic per `target_date` so repeated dry runs behave cleanly.
    """
    if count <= 0:
        return []
    pool = load_archive_pool()
    ex_urls = {radar_sources.normalize_url(u) for u in (excluded_urls or set()) if u}
    ex_ents = {_norm_entity(e) for e in (excluded_entities or set()) if _norm_entity(e) and len(_norm_entity(e)) >= 3}

    candidates = [
        it
        for it in (pool.get("items") or [])
        if not it.get("delivered_date")
        and radar_sources.normalize_url(it.get("url") or "") not in ex_urls
        and (len(_norm_entity(it.get("entity") or "")) < 3 or _norm_entity(it.get("entity") or "") not in ex_ents)
    ]
    if not candidates:
        return []

    rng = random.Random(f"radar_archive_{target_date}")
    by_domain: Dict[str, List[Dict[str, Any]]] = {}
    for it in candidates:
        d = it.get("domain") or "その他"
        by_domain.setdefault(d, []).append(it)
    for lst in by_domain.values():
        rng.shuffle(lst)

    domain_keys = sorted(by_domain.keys())
    rng.shuffle(domain_keys)

    picked: List[Dict[str, Any]] = []
    used_ids: Set[str] = set()
    method_counts: Dict[str, int] = {}

    # Round-robin across domains, preferring less-used methods inside each domain
    while len(picked) < count:
        progressed = False
        for dk in domain_keys:
            if len(picked) >= count:
                break
            bucket = [it for it in by_domain[dk] if it.get("id") not in used_ids]
            if not bucket:
                continue
            bucket.sort(key=lambda x: method_counts.get(x.get("method") or "", 0))
            chosen = bucket[0]
            picked.append(chosen)
            used_ids.add(chosen["id"])
            m = chosen.get("method") or ""
            method_counts[m] = method_counts.get(m, 0) + 1
            progressed = True
        if not progressed:
            break

    return picked


def mark_delivered(item_ids: List[str], date_str: str) -> int:
    """Mark specified archive item IDs as delivered on `date_str`."""
    id_set = set(item_ids or [])
    if not id_set:
        return 0
    pool = load_archive_pool()
    updated = 0
    for it in pool.get("items") or []:
        if it.get("id") in id_set and not it.get("delivered_date"):
            it["delivered_date"] = date_str
            updated += 1
    if updated > 0:
        save_archive_pool(pool)
    return updated


def main() -> None:
    parser = argparse.ArgumentParser(description="Readout Radar Past-Idea Archive CLI")
    parser.add_argument("--stats", action="store_true", help="Show archive pool statistics")
    parser.add_argument("--refill", action="store_true", help="Refill archive from unsearched matrix cells")
    parser.add_argument("--init", action="store_true", help="Initial archive build (<= 35 Tavily credits)")
    parser.add_argument("--bulk", action="store_true", help="Bulk archive build across Rounds 1-3 (<= 85 Tavily credits)")
    parser.add_argument("--target-total", type=int, default=None, help="Stop early when total_items reaches target")
    parser.add_argument("--queries", type=int, default=5, help="Number of Tavily queries (cells) to search")
    parser.add_argument("--batch-size", type=int, default=1, help="Deprecated (always 1 cell per LLM call)")
    args = parser.parse_args()

    if args.stats:
        print(json.dumps(get_archive_stats(), ensure_ascii=False, indent=2))
        return

    if args.bulk:
        q = min(MAX_BULK_QUERIES, max(1, args.queries if args.queries != 5 else MAX_BULK_QUERIES))
        res = refill_archive(max_queries=q, is_bulk=True, target_total=args.target_total)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    if args.init:
        q = min(MAX_INIT_QUERIES, max(1, args.queries if args.queries != 5 else DEFAULT_INIT_QUERIES))
        res = refill_archive(max_queries=q, is_init=True, target_total=args.target_total)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    if args.refill:
        res = refill_archive(max_queries=max(1, min(10, args.queries)), is_init=False, target_total=args.target_total)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    parser.print_help()


if __name__ == "__main__":
    main()
