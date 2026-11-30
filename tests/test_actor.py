"""Unit and integration tests for IntentRadar Apify Actor."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from src import main as actor_main  # noqa: E402


def _mock_fetcher(url: str, timeout: int = 10):
    if url.endswith("/askstories.json"):
        return [101, 102, 103, 104]
    if url.endswith("/showstories.json") or url.endswith("/newstories.json"):
        return []
    if url.endswith("/item/101.json"):
        return {
            "id": 101,
            "title": "Looking for a tool to automate SaaS billing — willing to pay",
            "text": "Frustrated with manual work every month.",
            "score": 14,
            "descendants": 6,
            "time": 1700000000,
        }
    if url.endswith("/item/102.json"):
        # High engagement, keyword match, but NO buying-intent signal.
        return {
            "id": 102,
            "title": "Show HN: New AI benchmark dataset",
            "text": "Open source evaluation results.",
            "score": 40,
            "descendants": 10,
            "time": 1700000100,
        }
    if url.endswith("/item/103.json"):
        return {"id": 103, "deleted": True, "title": "Deleted"}
    if url.endswith("/item/104.json"):
        return {
            "id": 104,
            "title": "Unrelated gardening post",
            "text": "Willing to pay for seeds",
            "score": 20,
            "descendants": 5,
            "time": 1700000200,
        }
    if "api.github.com/search/issues" in url:
        return {
            "items": [
                {
                    "id": 9001,
                    "title": "Need automation script for CI logs",
                    "body": "Looking for an alternative to manual work.",
                    "comments": 4,
                    "html_url": "https://github.com/org/repo/issues/9001",
                    "updated_at": "2026-11-30T18:00:00Z",
                },
                {
                    "id": 9002,
                    "title": "Minor typo in README",
                    "body": "Fixed link.",
                    "comments": 0,
                    "html_url": "https://github.com/org/repo/issues/9002",
                    "updated_at": "2026-11-30T17:00:00Z",
                },
            ]
        }
    raise ValueError(f"Unexpected URL in mock fetcher: {url}")


class TestIntentRadarActor(unittest.TestCase):
    def test_score_text_signals_and_cap(self):
        score, signals = actor_main.score_text(
            "Looking for a tool to automate invoices — willing to pay",
            "Frustrated with manual work; need automation freelancer.",
            engagement=50,
        )
        self.assertEqual(score, 100)
        self.assertIn("willing_to_pay", signals)
        self.assertIn("looking_for_tool", signals)
        self.assertIn("pain_point", signals)
        self.assertIn("hire_build", signals)

    def test_score_text_zero_intent(self):
        score, signals = actor_main.score_text("Personal blog update", "Released v1.0", engagement=2)
        self.assertEqual(score, 0)
        self.assertEqual(signals, [])

    def test_normalize_config(self):
        cfg = actor_main.normalize_config(
            {"keywords": "ai, saas , ", "minScore": 150, "strict": 1, "maxItems": 0}
        )
        self.assertEqual(cfg["keywords"], ["ai", "saas"])
        self.assertEqual(cfg["minScore"], 100)
        self.assertTrue(cfg["strict"])
        self.assertEqual(cfg["maxItems"], 1)

    def test_run_radar_non_strict_vs_strict_and_max_items(self):
        leads_non_strict = actor_main.run_radar(
            keywords=["saas", "ai", "automation"],
            min_score=15,
            strict=False,
            max_items=10,
            fetcher=_mock_fetcher,
        )
        ids_non_strict = [item["id"] for item in leads_non_strict]
        self.assertEqual(ids_non_strict, ["hn:101", "gh:9001", "hn:102"])
        self.assertGreater(leads_non_strict[0]["score"], leads_non_strict[1]["score"])

        leads_strict = actor_main.run_radar(
            keywords=["saas", "ai", "automation"],
            min_score=15,
            strict=True,
            max_items=1,
            fetcher=_mock_fetcher,
        )
        self.assertEqual(len(leads_strict), 1)
        self.assertEqual(leads_strict[0]["id"], "hn:101")

    def test_standalone_cli_produces_valid_json_file_and_stdout(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "leads.json"
            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()
            with (
                patch.object(actor_main, "fetch_json", side_effect=_mock_fetcher),
                contextlib.redirect_stdout(stdout_buf),
                contextlib.redirect_stderr(stderr_buf),
            ):
                rc = actor_main.main(
                    [
                        "--standalone",
                        "--keywords",
                        "saas",
                        "automation",
                        "--min-score",
                        "15",
                        "--strict",
                        "--max-items",
                        "5",
                        "--out",
                        str(out_file),
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertTrue(out_file.exists())
            stdout_items = json.loads(stdout_buf.getvalue())
            file_items = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(stdout_items, file_items)
            self.assertEqual(len(file_items), 2)
            for key in ("id", "source", "title", "url", "score", "matched_signals", "engagement", "snippet", "created_utc"):
                self.assertIn(key, file_items[0])

    def test_apify_actor_runtime_pushes_dataset(self):
        pushed: list[list[dict]] = []

        class FakeLog:
            def info(self, msg: str) -> None:
                return None

        class FakeActor:
            log = FakeLog()

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def get_input(self):
                return {
                    "keywords": ["saas", "automation"],
                    "minScore": 20,
                    "strict": True,
                    "maxItems": 2,
                }

            async def push_data(self, items):
                pushed.append(items)

        with (
            patch.object(actor_main, "Actor", FakeActor()),
            patch.object(actor_main, "fetch_json", side_effect=_mock_fetcher),
        ):
            rc = asyncio.run(actor_main.run_apify_actor())

        self.assertEqual(rc, 0)
        self.assertEqual(len(pushed), 1)
        self.assertEqual([x["id"] for x in pushed[0]], ["hn:101", "gh:9001"])

    def test_actor_metadata_schemas_are_valid_utf8_json(self):
        actor_json = json.loads((ROOT_DIR / ".actor" / "actor.json").read_text(encoding="utf-8"))
        input_schema = json.loads((ROOT_DIR / ".actor" / "input_schema.json").read_text(encoding="utf-8"))

        self.assertEqual(actor_json["actorSpecification"], 1)
        self.assertEqual(actor_json["input"], "./input_schema.json")
        self.assertEqual(actor_json["dockerfile"], "../Dockerfile")
        props = input_schema["properties"]
        for field in ("keywords", "minScore", "strict", "maxItems"):
            self.assertIn(field, props)


if __name__ == "__main__":
    unittest.main()
