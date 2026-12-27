#!/usr/bin/env python3
"""
Readout - Cross-Ecosystem Shared API Usage Tracker
Logs every OpenAI and Gemini API call into `C:\\Users\\Jun\\Documents\\Dev\\Fal\\data\\api_usage.db`
using SQLite WAL mode. All telemetry operations are non-blocking and wrapped in try/except
so logging failures never interrupt Readout audio pipelines or Daily Curator runs.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
DEV_ROOT_DIR = BASE_DIR.parent

# Load Readout/.env first, then fallback to Dev/.env and LifeLog/.env without overriding existing vars
for _env_candidate in (
    BASE_DIR / ".env",
    DEV_ROOT_DIR / ".env",
    DEV_ROOT_DIR / "LifeLog" / ".env",
):
    if _env_candidate.exists():
        load_dotenv(_env_candidate, override=False)

JST = timezone(timedelta(hours=9))
DEFAULT_DB_PATH = DEV_ROOT_DIR / "Fal" / "data" / "api_usage.db"
DB_PATH = Path(os.getenv("API_USAGE_DB_PATH", str(DEFAULT_DB_PATH)))

_DB_INIT_LOCK = threading.Lock()
_INITIALIZED_PATHS: set[str] = set()

# Shared single-source-of-truth pricing config (Dev/shared/api_pricing.json)
SHARED_PRICING_PATH = DEV_ROOT_DIR / "shared" / "api_pricing.json"
_PRICING_CACHE: Dict[str, Any] = {"mtime": None, "data": None}
_PRICING_LOCK = threading.Lock()

# Fallback per-1M token pricing in USD (mirrors shared/api_pricing.json)
OPENAI_PRICING_PER_1M: Dict[str, Tuple[float, float, float]] = {
    "gpt-6-luna": (0.125, 0.01, 0.50),
    "gpt-6.1-terra": (1.25, 0.05, 5.00),
    "gpt-5.4-mini": (0.75, 0.075, 4.50),
}

GEMINI_PRICING_PER_1M: Dict[str, Tuple[float, float, float]] = {
    "gemini-3.8-flash": (0.75, 0.075, 3.75),
    "gemini-3.7-flash": (0.75, 0.075, 3.75),
    "gemini-3.6-flash": (0.75, 0.075, 3.75),
    "gemini-3.5-flash-lite": (0.30, 0.03, 2.50),
    "gemini-3.1-flash-lite-preview": (0.25, 0.025, 1.50),
    "gemini-3.1-flash-lite": (0.25, 0.025, 1.50),
    "gemini-3.5-flash": (1.50, 0.15, 9.00),
    "gemini-embedding-001": (0.15, 0.15, 0.00),
    "gemini-embedding-2": (0.15, 0.15, 0.00),
    "gemini-2.5-flash-lite": (0.10, 0.01, 0.40),
    "gemini-2.5-flash": (0.30, 0.03, 2.50),
}

_FALLBACK_SCHEDULE: Dict[str, Tuple[Tuple[str, Tuple[float, float, float]], ...]] = {
    "gemini-3.8-flash": (("2027-01-01", (1.50, 0.15, 7.50)),),
    "gemini-3.7-flash": (("2027-01-01", (1.50, 0.15, 7.50)),),
}


def _load_shared_pricing() -> Optional[Dict[str, Any]]:
    try:
        if not SHARED_PRICING_PATH.exists():
            return None
        mtime = SHARED_PRICING_PATH.stat().st_mtime
        with _PRICING_LOCK:
            if _PRICING_CACHE["mtime"] == mtime and _PRICING_CACHE["data"] is not None:
                return _PRICING_CACHE["data"]
            raw = json.loads(SHARED_PRICING_PATH.read_text(encoding="utf-8"))
            _PRICING_CACHE["mtime"] = mtime
            _PRICING_CACHE["data"] = raw
            return raw
    except Exception:
        return None


def _apply_schedule(
    base_rates: Tuple[float, float, float],
    schedule: Any,
    as_of_date: str,
) -> Tuple[float, float, float]:
    rates = base_rates
    if not schedule:
        return rates
    target = (as_of_date or "")[:10]
    for item in sorted(schedule, key=lambda x: str(x.get("from", "") if isinstance(x, dict) else x[0])):
        if isinstance(item, dict):
            eff_from, r = str(item.get("from") or "")[:10], item.get("rates")
        else:
            eff_from, r = str(item[0])[:10], item[1]
        if eff_from and isinstance(r, (list, tuple)) and len(r) == 3 and target >= eff_from:
            rates = (float(r[0]), float(r[1]), float(r[2]))
    return rates

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS api_usage_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    date_jst TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    app TEXT NOT NULL,
    feature TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    cached_input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    thinking_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    cost_jpy REAL NOT NULL DEFAULT 0.0
);
"""


def get_usd_jpy_rate() -> float:
    raw = os.getenv("USD_JPY_RATE")
    if raw:
        try:
            val = float(raw)
            if val > 0:
                return val
        except (TypeError, ValueError):
            pass
    shared = _load_shared_pricing()
    if shared and shared.get("usd_jpy_rate"):
        try:
            val = float(shared["usd_jpy_rate"])
            if val > 0:
                return val
        except (TypeError, ValueError):
            pass
    return 159.2


def _resolve_model_rates(
    provider: str,
    model: str,
    as_of_date: Optional[str] = None,
) -> Tuple[float, float, float]:
    """Return (uncached_in_per_1m, cached_in_per_1m, out_per_1m) in USD."""
    prov = (provider or "").strip().lower()
    m = (model or "").strip().lower()
    if m.startswith("models/"):
        m = m[len("models/") :]
    date_key = (as_of_date or datetime.now(JST).strftime("%Y-%m-%d"))[:10]

    shared = _load_shared_pricing()
    if shared and isinstance(shared.get("models"), list):
        for entry in shared["models"]:
            prefix = str(entry.get("prefix") or "").strip().lower()
            rates = entry.get("rates")
            if prefix and isinstance(rates, list) and len(rates) == 3:
                if m == prefix or m.startswith(prefix):
                    base = (float(rates[0]), float(rates[1]), float(rates[2]))
                    return _apply_schedule(base, entry.get("schedule"), date_key)
        if prov == "openai" or m.startswith("gpt-"):
            fb = shared.get("fallback_openai") or [0.125, 0.01, 0.50]
            return float(fb[0]), float(fb[1]), float(fb[2])
        fb_gm = shared.get("fallback_gemini") or [0.75, 0.075, 3.75]
        return _apply_schedule(
            (float(fb_gm[0]), float(fb_gm[1]), float(fb_gm[2])),
            shared.get("fallback_gemini_schedule"),
            date_key,
        )

    if prov == "openai" or m.startswith("gpt-"):
        if m in OPENAI_PRICING_PER_1M:
            return OPENAI_PRICING_PER_1M[m]
        for prefix, rates in OPENAI_PRICING_PER_1M.items():
            if m.startswith(prefix):
                return rates
        return OPENAI_PRICING_PER_1M["gpt-6-luna"]

    for key, rates in GEMINI_PRICING_PER_1M.items():
        if m == key or m.startswith(key):
            return _apply_schedule(rates, _FALLBACK_SCHEDULE.get(key), date_key)
    return _apply_schedule(
        GEMINI_PRICING_PER_1M["gemini-3.8-flash"],
        _FALLBACK_SCHEDULE.get("gemini-3.8-flash"),
        date_key,
    )


def calculate_cost(
    provider: str,
    model: str,
    input_tokens: int = 0,
    cached_input_tokens: int = 0,
    output_tokens: int = 0,
    thinking_tokens: int = 0,
    usd_jpy_rate: Optional[float] = None,
    as_of_date: Optional[str] = None,
) -> Tuple[float, float]:
    """
    Calculate (cost_usd, cost_jpy) for an API call.
    - OpenAI (`gpt-6-luna`): `completion_tokens` (passed as `output_tokens`) already includes
      `reasoning_tokens`, so output is billed on `output_tokens` only (no double counting).
      `input_tokens` (`prompt_tokens`) includes `cached_input_tokens`, so uncached = input - cached.
    - Gemini: `candidates_token_count` (`output_tokens`) and `thoughts_token_count` (`thinking_tokens`)
      are separate in `usage_metadata` and both are billed at the output token rate.
    """
    prov = (provider or "").strip().lower()
    in_tok = max(0, int(input_tokens or 0))
    cached_tok = max(0, min(in_tok, int(cached_input_tokens or 0)))
    uncached_in_tok = max(0, in_tok - cached_tok)
    out_tok = max(0, int(output_tokens or 0))
    think_tok = max(0, int(thinking_tokens or 0))

    in_rate, cached_rate, out_rate = _resolve_model_rates(prov, model, as_of_date=as_of_date)

    if prov == "openai" or (model or "").lower().startswith("gpt-"):
        billable_out_tok = out_tok
    else:
        billable_out_tok = out_tok + think_tok

    cost_usd = (
        uncached_in_tok * in_rate
        + cached_tok * cached_rate
        + billable_out_tok * out_rate
    ) / 1_000_000.0
    rate = get_usd_jpy_rate() if usd_jpy_rate is None else float(usd_jpy_rate)
    cost_jpy = cost_usd * rate
    return round(cost_usd, 8), round(cost_jpy, 6)


def _ensure_db_initialized(db_path: Path) -> None:
    key = str(db_path.resolve())
    if key in _INITIALIZED_PATHS and db_path.exists():
        return
    with _DB_INIT_LOCK:
        if key in _INITIALIZED_PATHS and db_path.exists():
            return
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=10.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA busy_timeout=10000;")
            conn.execute(CREATE_TABLE_SQL)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_api_usage_date_jst ON api_usage_logs(date_jst);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_api_usage_app ON api_usage_logs(app);"
            )
            conn.commit()
            _INITIALIZED_PATHS.add(key)
        finally:
            conn.close()


def log_usage(
    *,
    provider: str,
    model: str,
    app: str = "Readout",
    feature: str,
    input_tokens: int = 0,
    cached_input_tokens: int = 0,
    output_tokens: int = 0,
    thinking_tokens: int = 0,
    db_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """
    Insert a single API usage record into `api_usage_logs`.
    Never raises: returns inserted row summary dict on success, or None on error.
    """
    try:
        target_db = Path(db_path) if db_path is not None else DB_PATH
        _ensure_db_initialized(target_db)

        now_jst = datetime.now(JST)
        created_at = now_jst.isoformat()
        date_jst = now_jst.strftime("%Y-%m-%d")

        in_tok = max(0, int(input_tokens or 0))
        cached_tok = max(0, min(in_tok, int(cached_input_tokens or 0)))
        out_tok = max(0, int(output_tokens or 0))
        think_tok = max(0, int(thinking_tokens or 0))

        cost_usd, cost_jpy = calculate_cost(
            provider=provider,
            model=model,
            input_tokens=in_tok,
            cached_input_tokens=cached_tok,
            output_tokens=out_tok,
            thinking_tokens=think_tok,
        )

        conn = sqlite3.connect(str(target_db), timeout=10.0)
        try:
            conn.execute("PRAGMA busy_timeout=10000;")
            cur = conn.execute(
                """
                INSERT INTO api_usage_logs (
                    created_at, date_jst, provider, model, app, feature,
                    input_tokens, cached_input_tokens, output_tokens, thinking_tokens,
                    cost_usd, cost_jpy
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    created_at,
                    date_jst,
                    str(provider),
                    str(model),
                    str(app),
                    str(feature),
                    in_tok,
                    cached_tok,
                    out_tok,
                    think_tok,
                    cost_usd,
                    cost_jpy,
                ),
            )
            row_id = cur.lastrowid
            conn.commit()
        finally:
            conn.close()

        return {
            "id": row_id,
            "created_at": created_at,
            "date_jst": date_jst,
            "provider": provider,
            "model": model,
            "app": app,
            "feature": feature,
            "input_tokens": in_tok,
            "cached_input_tokens": cached_tok,
            "output_tokens": out_tok,
            "thinking_tokens": think_tok,
            "cost_usd": cost_usd,
            "cost_jpy": cost_jpy,
        }
    except Exception as e:
        print(f"  [UsageTracker] Non-fatal telemetry write error ({provider}/{model}/{feature}): {e}")
        return None


def log_openai_response(
    response_json: Dict[str, Any],
    *,
    model: str = "gpt-6-luna",
    app: str = "Readout",
    feature: str,
    db_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Extract token usage from OpenAI `/v1/chat/completions` JSON response and log it."""
    try:
        usage = (response_json or {}).get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        prompt_details = usage.get("prompt_tokens_details") or {}
        cached_tokens = int(prompt_details.get("cached_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        comp_details = usage.get("completion_tokens_details") or {}
        reasoning_tokens = int(comp_details.get("reasoning_tokens") or 0)
        actual_model = str((response_json or {}).get("model") or model)
        return log_usage(
            provider="openai",
            model=actual_model,
            app=app,
            feature=feature,
            input_tokens=prompt_tokens,
            cached_input_tokens=cached_tokens,
            output_tokens=completion_tokens,
            thinking_tokens=reasoning_tokens,
            db_path=db_path,
        )
    except Exception as e:
        print(f"  [UsageTracker] Non-fatal OpenAI usage parse error ({feature}): {e}")
        return None


def log_gemini_response(
    response_obj: Any,
    *,
    model: str,
    app: str = "Readout",
    feature: str,
    db_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Extract token usage from `google-genai` GenerateContentResponse and log it."""
    try:
        um = getattr(response_obj, "usage_metadata", None)
        if um is None:
            return log_usage(
                provider="gemini",
                model=model,
                app=app,
                feature=feature,
                db_path=db_path,
            )
        prompt_tokens = int(getattr(um, "prompt_token_count", 0) or 0)
        tool_prompt_tokens = int(getattr(um, "tool_use_prompt_token_count", 0) or 0)
        cached_tokens = int(getattr(um, "cached_content_token_count", 0) or 0)
        candidates_tokens = int(getattr(um, "candidates_token_count", 0) or 0)
        thoughts_tokens = int(getattr(um, "thoughts_token_count", 0) or 0)
        return log_usage(
            provider="gemini",
            model=model,
            app=app,
            feature=feature,
            input_tokens=prompt_tokens + tool_prompt_tokens,
            cached_input_tokens=cached_tokens,
            output_tokens=candidates_tokens,
            thinking_tokens=thoughts_tokens,
            db_path=db_path,
        )
    except Exception as e:
        print(f"  [UsageTracker] Non-fatal Gemini usage parse error ({feature}): {e}")
        return None
