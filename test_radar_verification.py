#!/usr/bin/env python3
"""
Readout Radar Verification Suite (isolated temp dirs, mocked external APIs)
Tests:
  - Clean RSS source list excludes AdExchanger / ExchangeWire / Agenda Note
  - Tavily query cap strictly <= 6 credits and skips cleanly when TAVILY_API_KEY missing
  - Google News RSS daily rotation produces 8 queries (4 discovery + 4 consumer_client)
  - Persistent deduplication filters history URLs & normalized titles
  - Candidate ID binding prevents LLM URL / source_type spoofing
  - Script sanitizer strips markdown, URLs, and leading numbered prefixes
  - 14-day audio cleanup deletes old un-enqueued MP3s while keeping enqueued ones and JSON
  - Enqueue copies pre-synthesized MP3 to main queue (instant_ready=True) and avoids duplicates
  - Matrix Note API endpoint sends exact tags and persists sent_to_matrix=True (prevents double send)
  - API path validation rejects invalid date strings (400)
  - Concurrent run guard rejects duplicate POST /api/radar/run
  - Range header audio streaming on GET /api/radar/audio/{date_str}
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import main
import queue_manager
import radar_archive
import radar_engine
import radar_sources

JST = timezone(timedelta(hours=9))


class TestRadarSourcesAndEngine(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.radar_dir = self.tmp_path / "radar"
        self.radar_audio_dir = self.radar_dir / "audio"
        self.history_file = self.radar_dir / "history.json"
        self.archive_file = self.radar_dir / "archive_pool.json"
        self.queue_dir = self.tmp_path / "queue_data"
        self.output_dir = self.tmp_path / "output"
        self.queue_file = self.queue_dir / "queue.json"

        self.patches = [
            mock.patch.object(radar_engine, "RADAR_DIR", self.radar_dir),
            mock.patch.object(radar_engine, "RADAR_AUDIO_DIR", self.radar_audio_dir),
            mock.patch.object(radar_engine, "HISTORY_FILE", self.history_file),
            mock.patch.object(radar_engine, "OUTPUT_DIR", self.output_dir),
            mock.patch.object(radar_archive, "RADAR_DIR", self.radar_dir),
            mock.patch.object(radar_archive, "ARCHIVE_FILE", self.archive_file),
            mock.patch.object(radar_archive, "HISTORY_FILE", self.history_file),
            mock.patch.object(queue_manager, "DATA_DIR", self.queue_dir),
            mock.patch.object(queue_manager, "PDF_DIR", self.queue_dir / "pdfs"),
            mock.patch.object(queue_manager, "QUEUE_FILE", self.queue_file),
            mock.patch.object(queue_manager, "OUTPUT_DIR", self.output_dir),
        ]
        for p in self.patches:
            p.start()
        radar_engine.ensure_dirs()
        radar_archive.ensure_dirs()
        queue_manager.ensure_dirs()
        with radar_engine._STATUS_LOCK:
            radar_engine._RADAR_STATUS["running"] = False

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self._tmp.cleanup()

    def test_excluded_adtech_feeds_absent(self):
        names = [f["name"].lower() for f in radar_sources.SPECIALIST_FEEDS]
        urls = [f["url"].lower() for f in radar_sources.SPECIALIST_FEEDS]
        for banned in ("adexchanger", "exchangewire", "agenda-note", "agenda note"):
            self.assertFalse(any(banned in n for n in names), f"Banned feed name found: {banned}")
            self.assertFalse(any(banned in u for u in urls), f"Banned feed URL found: {banned}")
        self.assertTrue(any("thequantifiedself.substack.com/feed" in u for u in urls))
        self.assertTrue(any("pudding.cool/rss.xml" in u for u in urls))
        self.assertTrue(any("diamond-rm.net/feed" in u for u in urls))
        self.assertTrue(any("ryutsuu.biz/feed" in u for u in urls))

    def test_google_news_and_tavily_rotation_caps(self):
        gn = radar_sources.select_daily_google_news_queries("2026-12-26")
        self.assertEqual(len(gn), 8)
        self.assertEqual(sum(1 for q in gn if q["category"] == "discovery"), 4)
        self.assertEqual(sum(1 for q in gn if q["category"] == "consumer_client"), 4)

        tv_cap = radar_sources.select_daily_tavily_queries("2026-12-26", max_queries=99)
        self.assertLessEqual(len(tv_cap), 6)
        self.assertEqual(len(tv_cap), 6)
        self.assertGreaterEqual(sum(1 for q in tv_cap if q["category"] == "consumer_client"), 1)

    def test_tavily_skips_when_key_missing(self):
        with mock.patch.dict(os.environ, {"TAVILY_API_KEY": ""}, clear=False):
            items, stats, credits = radar_sources.fetch_tavily("2026-12-26")
            self.assertEqual(items, [])
            self.assertEqual(credits, 0)
            self.assertEqual(stats[0]["source_name"], "SKIPPED")

    def test_dedupe_against_history_and_batch(self):
        raw = [
            {"source_type": "specialist_rss", "source_name": "A", "title": "Unique Sensor Study in Homes", "url": "https://example.com/a?utm_source=x"},
            {"source_type": "tavily", "source_name": "B", "title": "Another title", "url": "https://example.com/a/"},
            {"source_type": "google_news_rss", "source_name": "C", "title": "Seen History Article About Data", "url": "https://example.com/c"},
            {"source_type": "specialist_rss", "source_name": "D", "title": "Brand New Citizen Science Map", "url": "https://example.com/d"},
        ]
        res = radar_sources.dedupe_candidates(
            raw,
            excluded_urls={"https://other.com/x"},
            excluded_titles={"Seen History Article About Data"},
        )
        self.assertEqual(len(res), 2)
        self.assertEqual([c["candidate_id"] for c in res], ["C001", "C002"])
        self.assertEqual(res[1]["url"], "https://example.com/d")

    def test_llm_selection_binds_verified_url_and_source_type(self):
        cands = [
            {
                "candidate_id": "C001",
                "source_type": "specialist_rss",
                "source_name": "The Pudding",
                "category_hint": "discovery",
                "title": "Real Verified Title",
                "snippet": "Real snippet describing unique dataset collection.",
                "url": "https://pudding.cool/real-article",
                "published_at": "2026-12-20",
            }
        ]
        fake_llm_resp = json.dumps(
            {
                "curator_note": "テスト観察。",
                "items": [
                    {
                        "candidate_id": "C001",
                        "category": "discovery",
                        "lens": "発想・仕組み",
                        "catchy_headline": "テスト見出し",
                        "summary_ja": "テスト要約です。",
                        "why_interesting": "テスト面白みです。",
                        "url": "https://spoofed.evil/fake",
                        "source_type": "spoofed_type",
                        "source_name": "Fake Media",
                    },
                    {
                        "candidate_id": "C999",
                        "category": "discovery",
                        "lens": "発想・仕組み",
                        "catchy_headline": "存在しないID",
                        "summary_ja": "無視されるべき",
                        "why_interesting": "x",
                    },
                ],
            },
            ensure_ascii=False,
        )
        with mock.patch.object(radar_engine, "_call_radar_llm", return_value=fake_llm_resp):
            selected, note = radar_engine.select_items_from_candidates(cands, "2026-12-26")
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["url"], "https://pudding.cool/real-article")
        self.assertEqual(selected[0]["source_type"], "specialist_rss")
        self.assertEqual(selected[0]["source_name"], "The Pudding")
        self.assertEqual(selected[0]["id"], "radar_2026-12-26_01")
        self.assertFalse(selected[0]["sent_to_matrix"])
        self.assertEqual(note, "テスト観察。")

    def test_script_sanitizer_removes_markdown_urls_and_numbers(self):
        raw = "# 見出し\n1. まずはこちらです。https://example.com\n② 続いての話題です。\n- *強調*テスト"
        cleaned = radar_engine.sanitize_radar_script(raw)
        self.assertNotIn("#", cleaned)
        self.assertNotIn("https://", cleaned)
        self.assertNotIn("1.", cleaned)
        self.assertNotIn("②", cleaned)
        self.assertNotIn("*", cleaned)

    def test_cleanup_old_radar_audio_preserves_enqueued(self):
        old_unq = (datetime.now(JST).date() - timedelta(days=20)).strftime("%Y-%m-%d")
        old_enq = (datetime.now(JST).date() - timedelta(days=20)).strftime("%Y-%m-%d")
        # Use distinct dates
        old_enq = (datetime.now(JST).date() - timedelta(days=18)).strftime("%Y-%m-%d")
        fresh = (datetime.now(JST).date() - timedelta(days=2)).strftime("%Y-%m-%d")

        for d, enq in ((old_unq, False), (old_enq, True), (fresh, False)):
            (self.radar_audio_dir / f"radar_{d}.mp3").write_bytes(b"ID3" + b"\x00" * 64)
            radar_engine._atomic_write_json(
                self.radar_dir / f"daily_{d}.json",
                {"date": d, "audio_status": "ready", "enqueued": enq, "items": []},
            )

        res = radar_engine.cleanup_old_radar_audio(retention_days=14)
        self.assertEqual(res["deleted_count"], 1)
        self.assertFalse((self.radar_audio_dir / f"radar_{old_unq}.mp3").exists())
        self.assertTrue((self.radar_audio_dir / f"radar_{old_enq}.mp3").exists())
        self.assertTrue((self.radar_audio_dir / f"radar_{fresh}.mp3").exists())
        self.assertEqual(json.loads((self.radar_dir / f"daily_{old_unq}.json").read_text("utf-8"))["audio_status"], "expired")

    def test_api_endpoints_enqueue_and_matrix_note(self):
        d = "2026-12-26"
        mp3_bytes = b"ID3" + b"\x11" * 256
        (self.radar_audio_dir / f"radar_{d}.mp3").write_bytes(mp3_bytes)
        sample_doc = {
            "date": d,
            "generated_at": datetime.now(JST).isoformat(),
            "audio_filename": f"radar_{d}.mp3",
            "audio_status": "ready",
            "audio_duration_sec": 612.5,
            "tts_engine": "aivisspeech",
            "script_text": "テスト台本です。",
            "script_chars": 8,
            "curator_note": "テストノート",
            "enqueued": False,
            "queue_item_id": None,
            "items": [
                {
                    "id": f"radar_{d}_01",
                    "category": "consumer_client",
                    "lens": "生活者・消費財現場",
                    "catchy_headline": "飲料ボトルのQRで飲用シーンを把握",
                    "summary_ja": "消費財メーカーがQR経由の使用ログを取得。",
                    "why_interesting": "購買後のリアル利用場面が取れる点が面白い。",
                    "source_name": "Grocery Dive",
                    "source_type": "specialist_rss",
                    "url": "https://www.grocerydive.com/news/test",
                    "original_title": "Test Title",
                    "published_at": d,
                    "sent_to_matrix": False,
                }
            ],
            "stats": {},
        }
        radar_engine._atomic_write_json(self.radar_dir / f"daily_{d}.json", sample_doc)

        # Use deterministic test-only Basic Auth credentials (fail-closed middleware stays active)
        with mock.patch.object(main, "READOUT_USERNAME", "testuser"), mock.patch.object(main, "READOUT_PASSWORD", "testpass"):
            client = TestClient(main.app)
            client.auth = ("testuser", "testpass")

            # Invalid date -> 400
            self.assertEqual(client.get("/api/radar/date/bad-date").status_code, 400)
            self.assertEqual(client.get("/api/radar/audio/../secret").status_code, 404)

            # Today endpoint
            r_today = client.get("/api/radar/today")
            self.assertEqual(r_today.status_code, 200)
            self.assertEqual(r_today.json()["date"], d)
            self.assertEqual(len(r_today.json()["data"]["items"]), 1)

            # Range audio streaming
            r_audio = client.get(f"/api/radar/audio/{d}", headers={"Range": "bytes=0-15"})
            self.assertIn(r_audio.status_code, (200, 206))
            self.assertEqual(r_audio.headers.get("accept-ranges"), "bytes")
            self.assertEqual(r_audio.content[:3], b"ID3")

            # Enqueue once & second call returns already_enqueued=True
            r_enq1 = client.post("/api/radar/enqueue", json={"date": d})
            self.assertEqual(r_enq1.status_code, 200)
            j1 = r_enq1.json()
            self.assertTrue(j1["instant_ready"])
            self.assertFalse(j1["already_enqueued"])
            qid = j1["item"]["id"]
            self.assertTrue((self.output_dir / f"{qid}.mp3").exists())

            r_enq2 = client.post("/api/radar/enqueue", json={"date": d})
            self.assertEqual(r_enq2.status_code, 200)
            self.assertTrue(r_enq2.json()["already_enqueued"])
            self.assertEqual(r_enq2.json()["item"]["id"], qid)

            # Matrix Note send persists sent_to_matrix=True and blocks duplicate send
            captured = {}

            def fake_post(title, content, tags, source):
                captured.update({"title": title, "content": content, "tags": tags, "source": source})
                return {"note": {"id": "note_123"}}

            with mock.patch.object(main, "_post_to_matrix_note", side_effect=fake_post):
                r_m1 = client.post(
                    "/api/radar/send-to-matrix-note",
                    json={"date": d, "item_id": f"radar_{d}_01"},
                )
                self.assertEqual(r_m1.status_code, 200)
                self.assertFalse(r_m1.json()["already_sent"])
                self.assertEqual(captured["tags"], ["Readout", "Radar", "消費財現場"])

                # Duplicate send prevented
                r_m2 = client.post(
                    "/api/radar/send-to-matrix-note",
                    json={"date": d, "item_id": f"radar_{d}_01"},
                )
                self.assertEqual(r_m2.status_code, 200)
                self.assertTrue(r_m2.json()["already_sent"])

            persisted = json.loads((self.radar_dir / f"daily_{d}.json").read_text("utf-8"))
            self.assertTrue(persisted["items"][0]["sent_to_matrix"])
            self.assertEqual(persisted["items"][0]["matrix_note_id"], "note_123")

            # Concurrency guard on /api/radar/run
            self.assertTrue(radar_engine.try_acquire_run(d))
            r_dup = client.post("/api/radar/run", json={"date": d})
            self.assertEqual(r_dup.status_code, 200)
            self.assertFalse(r_dup.json()["started"])

    def test_weekday_query_rotation_differs_across_week(self):
        # 2026-12-28 (Mon) .. 2027-01-03 (Sun)
        themes = []
        gnews_first = []
        tavily_first = []
        for day_offset in range(7):
            d = (datetime(2026, 12, 28) + timedelta(days=day_offset)).strftime("%Y-%m-%d")
            th = radar_sources.get_weekday_theme(d)
            themes.append(th["key"])
            gn = radar_sources.select_daily_google_news_queries(d)
            tv = radar_sources.select_daily_tavily_queries(d)
            self.assertEqual(len(gn), 8)
            self.assertEqual(len(tv), 6)
            gnews_first.append(gn[0]["name"])
            tavily_first.append(tv[0]["name"])
        self.assertEqual(len(set(themes)), 7)
        self.assertEqual(len(set(gnews_first)), 7)
        self.assertEqual(len(set(tavily_first)), 7)

    def test_semantic_recent_topics_backfill_and_prompt_dedupe(self):
        # Seed one daily JSON inside 30d and one outside 30d
        radar_engine._atomic_write_json(
            self.radar_dir / "daily_2026-12-29.json",
            {
                "date": "2026-12-29",
                "items": [
                    {
                        "id": "radar_2026-12-29_01",
                        "entity": "パナソニック",
                        "catchy_headline": "カメラ付き冷蔵庫で食材管理",
                        "url": "https://example.com/pana1",
                        "source_name": "PR TIMES",
                    }
                ],
            },
        )
        radar_engine._atomic_write_json(
            self.radar_dir / "daily_2026-11-01.json",
            {
                "date": "2026-11-01",
                "items": [
                    {
                        "id": "radar_2026-11-01_01",
                        "entity": "古い企業",
                        "catchy_headline": "古いトピック",
                        "url": "https://example.com/old",
                        "source_name": "Old News",
                    }
                ],
            },
        )
        hist = radar_engine.load_history()
        added = radar_engine.backfill_recent_topics_from_dailies(hist, ref_date_str="2026-12-30", days=30)
        self.assertEqual(added, 1)
        # Idempotent re-run
        self.assertEqual(radar_engine.backfill_recent_topics_from_dailies(hist, ref_date_str="2026-12-30", days=30), 0)
        recent = radar_engine.get_recent_topics(hist, ref_date_str="2026-12-30", days=30)
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]["entity"], "パナソニック")

        prompt = radar_engine.build_selection_prompt([], recent_topics=recent, max_latest=5)
        self.assertIn("パナソニック", prompt)
        self.assertIn("必ず除外", prompt)

        # Same-day entity dedupe guard
        cands = [
            {"candidate_id": "C001", "source_type": "google_news_rss", "source_name": "A", "category_hint": "consumer_client", "title": "Pana Fridge 1", "snippet": "s1", "url": "https://a.com/1"},
            {"candidate_id": "C002", "source_type": "google_news_rss", "source_name": "B", "category_hint": "consumer_client", "title": "Pana Fridge 2", "snippet": "s2", "url": "https://b.com/2"},
        ]
        fake_resp = json.dumps(
            {
                "curator_note": "note",
                "items": [
                    {"candidate_id": "C001", "category": "consumer_client", "lens": "生活者・消費財現場", "entity": "パナソニック", "topic_1line": "冷蔵庫カメラ1", "catchy_headline": "見出し1", "summary_ja": "要約1", "why_interesting": "面白み1"},
                    {"candidate_id": "C002", "category": "consumer_client", "lens": "生活者・消費財現場", "entity": "パナソニック", "topic_1line": "冷蔵庫カメラ2", "catchy_headline": "見出し2", "summary_ja": "要約2", "why_interesting": "面白み2"},
                ],
            },
            ensure_ascii=False,
        )
        with mock.patch.object(radar_engine, "_call_radar_llm", return_value=fake_resp):
            selected, _ = radar_engine.select_items_from_candidates(cands, "2026-12-30", recent_topics=[], max_latest=5)
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["entry_type"], "latest")

    def test_archive_matrix_pick_diversity_refill_and_hybrid_allocation(self):
        # Verify 144 unique slots across 3 rounds (48 cells each)
        cells = radar_archive.list_all_cells()
        self.assertEqual(len(cells), 48)
        self.assertEqual(len(set(cells)), 48)
        slots = radar_archive.list_all_matrix_slots(max_rounds=3)
        self.assertEqual(len(slots), 144)
        slot_keys = {radar_archive.make_cell_key(d, m, r) for d, m, r in slots}
        self.assertEqual(len(slot_keys), 144)

        # Verify hybrid allocation counts (total 10-14, topped up when latest scarce)
        self.assertEqual(radar_engine.compute_hybrid_archive_count(0), 10)
        self.assertEqual(radar_engine.compute_hybrid_archive_count(2), 10)
        self.assertEqual(radar_engine.compute_hybrid_archive_count(3), 8)
        self.assertEqual(radar_engine.compute_hybrid_archive_count(5), 7)

        # Seed diverse archive pool
        pool = radar_archive.load_archive_pool()
        for i in range(12):
            dom = radar_archive.ARCHIVE_DOMAINS[i % len(radar_archive.ARCHIVE_DOMAINS)]
            mth = radar_archive.ARCHIVE_METHODS[i % len(radar_archive.ARCHIVE_METHODS)]
            pool["items"].append(
                {
                    "id": f"arch_{i + 1:03d}",
                    "title": f"事例 {i + 1}",
                    "entity": f"Entity{i + 1}",
                    "url": f"https://archive.example/{i + 1}",
                    "source_name": "archive.example",
                    "year_hint": str(2015 + (i % 10)),
                    "domain": dom,
                    "method": mth,
                    "category": radar_archive.DOMAIN_CATEGORY_MAP[dom],
                    "lens": radar_archive.METHOD_LENS_MAP[mth],
                    "summary_ja": f"要約 {i + 1}",
                    "why_interesting_ja": f"面白み {i + 1}",
                    "created_at": datetime.now(JST).isoformat(),
                    "delivered_date": None,
                }
            )
        radar_archive.save_archive_pool(pool)

        picked = radar_archive.pick_archive_items(6, "2026-12-30", excluded_entities={"Entity1"})
        self.assertEqual(len(picked), 6)
        self.assertTrue(all(p["entity"] != "Entity1" for p in picked))
        self.assertEqual(len({p["domain"] for p in picked}), 6)
        self.assertEqual(radar_archive.mark_delivered([p["id"] for p in picked], "2026-12-30"), 6)
        self.assertEqual(radar_archive.get_archive_stats()["undelivered_count"], 6)

        # Test hybrid digest script prompt mentions latest & archive sections cleanly
        sample_latest = {
            "entry_type": "latest", "category": "discovery", "lens": "新しい行動計測",
            "source_name": "MIT", "catchy_headline": "最新トピック", "summary_ja": "要約", "why_interesting": "面白み",
        }
        sample_arch = radar_engine.convert_archive_to_radar_item(picked[0], "2026-12-30", 2)
        sp = radar_engine.build_digest_script_prompt([sample_latest, sample_arch], "2026-12-30", weekday_theme={"label": "都市・移動・インフラ"})
        self.assertIn("最新トピック", sp)
        self.assertIn("過去アーカイブ", sp)
        self.assertIn("発想のヒント", sp)

        # Test refill_archive binds URLs strictly via source_url echo & rejects mismatches
        fake_tavily = ([{"title": "Real Case", "url": "https://real.org/case1", "source_name": "real.org", "snippet": "clever sound sensor", "published_at": "2019-05-01"}], 1, "")
        fake_llm = json.dumps(
            {
                "items": [
                    {
                        "cid": "A001", "source_url": "https://real.org/case1",
                        "title": "実在する音センサー事例", "entity": "RealOrg", "year_hint": "2019",
                        "summary_ja": "音で故障を検知した。", "why_interesting_ja": "非接触で取れる点が面白い。",
                    },
                    {
                        "cid": "A001", "source_url": "https://spoofed.bad/x",
                        "title": "不一致ケース（破棄されるべき）", "entity": "BadOrg", "year_hint": "2020",
                        "summary_ja": "破棄テスト。", "why_interesting_ja": "破棄テスト。",
                    },
                ]
            },
            ensure_ascii=False,
        )
        with mock.patch.dict(os.environ, {"TAVILY_API_KEY": "dummy-key"}, clear=False), \
             mock.patch.object(radar_archive, "RAW_CACHE_FILE", self.radar_dir / "raw_cache.json"), \
             mock.patch.object(radar_archive, "_tavily_search_archive", return_value=fake_tavily), \
             mock.patch.object(radar_archive, "_call_archive_llm", return_value=fake_llm):
            ref_res = radar_archive.refill_archive(max_queries=1, batch_size=1, is_init=False)
        self.assertTrue(ref_res["triggered"])
        self.assertEqual(ref_res["added_count"], 1)
        self.assertEqual(ref_res["credits_used"], 1)
        reloaded = radar_archive.load_archive_pool()
        self.assertEqual(len(reloaded["searched_cells"]), 1)
        self.assertEqual(reloaded["items"][-1]["url"], "https://real.org/case1")

        # Auto-refill triggers when undelivered < 30
        with mock.patch.object(radar_archive, "refill_archive", return_value={"triggered": True, "added_count": 5}) as m_refill:
            ar = radar_archive.maybe_auto_refill("2026-12-30")
            self.assertTrue(ar["triggered"])
            m_refill.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
