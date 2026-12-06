"""Tests for the Reality Check Engine plain-Python verification and FastAPI endpoints."""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from tiny_fish.app import app
from tiny_fish.models import (
    ChangeFlag,
    CheckableStatement,
    LedgerRow,
    SourceNode,
)
from tiny_fish.verdict_agent import VerdictOutput
from tiny_fish.verify import quote_exists_word_for_word, verify_sources_against_pages


class VerifyTests(unittest.TestCase):
    def test_word_for_word_normalization(self) -> None:
        page = "In May, **IEA** reported: \u201cGlobal EV sales grew by 34.6%\u201d in 2025."
        self.assertTrue(quote_exists_word_for_word('Global EV sales grew by 34.6%', page))
        self.assertFalse(quote_exists_word_for_word('Global EV sales grew by 35%', page))

    def test_drops_dead_misquoted_and_out_of_order_sources(self) -> None:
        sources = [
            SourceNode(
                url="https://primary.example.com/report",
                publisher="Primary Org",
                published_date="2025-05-10",
                exact_wording="Sales rose 34.6% year-over-year.",
                source_quality="primary",
            ),
            SourceNode(
                url="https://repeat.example.com/article",
                publisher="Repeat News",
                published_date="2025-05-12",
                exact_wording="Sales rose 35% last year.",
                source_quality="secondary",
            ),
            SourceNode(
                url="https://early-bad.example.com/rumor",
                publisher="Too Early Blog",
                published_date="2025-05-01",
                exact_wording="Sales rose 35% last year.",
                source_quality="secondary",
            ),
            SourceNode(
                url="https://dead.example.com/404",
                publisher="Dead Link",
                published_date="2025-05-14",
                exact_wording="Sales rose 35% last year.",
                source_quality="secondary",
            ),
            SourceNode(
                url="https://misquote.example.com/post",
                publisher="Wrong Quote",
                published_date="2025-05-15",
                exact_wording="Sales doubled in 2025.",
                source_quality="secondary",
            ),
        ]
        pages = {
            "https://primary.example.com/report": ("Official report: Sales rose 34.6% year-over-year.", None),
            "https://repeat.example.com/article": ("Report notes: Sales rose 35% last year.", None),
            "https://early-bad.example.com/rumor": ("Blog claims: Sales rose 35% last year.", None),
            "https://misquote.example.com/post": ("Nothing like that quote appears here.", None),
        }

        passed, dropped = verify_sources_against_pages(sources, pages)
        self.assertEqual([p.url for p in passed], ["https://primary.example.com/report", "https://repeat.example.com/article"])
        dropped_by_url = {d.url: d.dropped_reason for d in dropped}
        self.assertIn("dated earlier than primary source", dropped_by_url["https://early-bad.example.com/rumor"] or "")
        self.assertIn("link not live", dropped_by_url["https://dead.example.com/404"] or "")
        self.assertIn("quote not found", dropped_by_url["https://misquote.example.com/post"] or "")


class AppApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_health_and_index(self) -> None:
        index_res = self.client.get("/")
        self.assertEqual(index_res.status_code, 200)
        self.assertIn("Reality Check Engine", index_res.text)

        health_res = self.client.get("/api/health")
        self.assertEqual(health_res.status_code, 200)
        self.assertEqual(health_res.json()["status"], "ok")

    def test_check_and_stream_with_mocked_pipeline(self) -> None:
        stmt = CheckableStatement(id="stmt-1", text="Global EV sales rose 35% in 2025.")
        primary = SourceNode(
            url="https://primary.example.com/iea",
            publisher="IEA",
            published_date="2025-05-10",
            exact_wording="Global EV sales rose 34.6% in 2025.",
            source_quality="primary",
        )
        verdict = VerdictOutput(
            verdict="rounded",
            change_flags=[ChangeFlag(flag_type="rounded", detail="34.6% was rounded to 35%.")],
            explanation="Primary IEA report said 34.6%, rounded to 35%.",
        )

        with (
            patch("tiny_fish.pipeline.split_claim", AsyncMock(return_value=[stmt])),
            patch(
                "tiny_fish.pipeline.build_repeat_ledger",
                AsyncMock(
                    return_value=[
                        LedgerRow(
                            publisher="IEA",
                            published_date="2025-05-10",
                            exact_wording="Global EV sales rose 34.6% in 2025.",
                            url="https://primary.example.com/iea",
                        )
                    ]
                ),
            ),
            patch(
                "tiny_fish.pipeline.trace_to_primary_source",
                AsyncMock(return_value=("IEA report stated 34.6%.", [primary])),
            ),
            patch(
                "tiny_fish.verify.fetch_pages_content",
                AsyncMock(
                    return_value={"https://primary.example.com/iea": ("Global EV sales rose 34.6% in 2025.", None)}
                ),
            ),
            patch("tiny_fish.pipeline.judge_statement", AsyncMock(return_value=verdict)),
        ):
            res = self.client.post("/api/check", json={"claim": "Global EV sales rose 35% in 2025."})
            self.assertEqual(res.status_code, 200)
            body = res.json()
            self.assertEqual(body["mode"], "live")
            self.assertEqual(body["statements"][0]["verdict"], "rounded")

            stream_res = self.client.post("/api/check/stream", json={"claim": "Global EV sales rose 35% in 2025."})
            self.assertEqual(stream_res.status_code, 200)
            self.assertIn("event: progress", stream_res.text)
            self.assertIn("event: result", stream_res.text)


if __name__ == "__main__":
    unittest.main()
