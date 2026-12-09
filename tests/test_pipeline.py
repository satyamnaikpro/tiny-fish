"""Tests for the Reality Check Engine plain-Python verification and FastAPI endpoints."""

from __future__ import annotations

import os
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from tiny_fish.app import _format_pipeline_error, app, normalize_api_keys
from tiny_fish.observability import resolve_prompt
from tiny_fish.models import (
    ChangeFlag,
    CheckableStatement,
    LedgerRow,
    SourceNode,
)
from tiny_fish.tracer import _pick_best_snippet
from tiny_fish.verdict_agent import VerdictOutput
from tiny_fish.verify import quote_exists_word_for_word, verify_sources_against_pages
from tinyfish.research.types import ResearchClaim, ResearchEvidence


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

        passed, dropped = verify_sources_against_pages(sources, pages, statement_text="Sales rose 35%", max_results=1)
        self.assertEqual([p.url for p in passed], ["https://repeat.example.com/article"])
        dropped_by_url = {d.url: d.dropped_reason for d in dropped}
        self.assertIn("dated earlier than primary source", dropped_by_url["https://early-bad.example.com/rumor"] or "")
        self.assertIn("link not live", dropped_by_url["https://dead.example.com/404"] or "")
        self.assertIn("quote not found", dropped_by_url["https://misquote.example.com/post"] or "")

    def test_verified_context_and_best_snippet_selection(self) -> None:
        ev = ResearchEvidence(
            url="https://cfa.example.edu/venus",
            title="CfA",
            subquestions_covered=["q1"],
            source_quality="secondary",
            claims=[
                ResearchClaim(
                    claim="orbital period",
                    snippet="Venus takes 224.65 days to orbit the Sun.",
                    subquestion_id="q1",
                    confidence="high",
                ),
                ResearchClaim(
                    claim="day longer than year",
                    snippet="A sidereal day on Venus lasts 243 Earth days, longer than its year.",
                    subquestion_id="q1",
                    confidence="high",
                ),
            ],
        )
        picked = _pick_best_snippet(ev, "A day on Venus is longer than a year there.")
        self.assertIn("longer than its year", picked)

        node = SourceNode(
            url="https://cfa.example.edu/venus",
            publisher="CfA",
            published_date="2019-10-18",
            exact_wording=picked,
            source_quality="secondary",
        )
        pages = {
            "https://cfa.example.edu/venus": (
                "Intro text. A sidereal day on Venus lasts 243 Earth days, longer than its year. End text.",
                None,
            )
        }
        passed, dropped = verify_sources_against_pages([node], pages)
        self.assertEqual(len(dropped), 0)
        self.assertEqual(len(passed), 1)
        self.assertIsNotNone(passed[0].verified_context)
        self.assertIn("243 earth days", passed[0].verified_context or "")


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

    def test_normalize_api_keys_strips_quotes_and_rejects_placeholders(self) -> None:
        with patch.dict(
            os.environ,
            {
                "TINYFISH_API_KEY": '  "sk-tinyfish-real-test"  ',
                "GOOGLE_API_KEY": "your-gemini-api-key-here",
                "GEMINI_API_KEY": " 'AIzaTestKey123' ",
                "LANGFUSE_PUBLIC_KEY": ' "pk-lf-real-123" ',
                "LANGFUSE_SECRET_KEY": "sk-lf-...",
                "LANGFUSE_HOST": " https://us.cloud.langfuse.com ",
            },
            clear=False,
        ):
            status = normalize_api_keys()
            self.assertTrue(status["tinyfish"])
            self.assertTrue(status["google_gemini"])
            self.assertFalse(status["langfuse"])
            self.assertEqual(os.environ["TINYFISH_API_KEY"], "sk-tinyfish-real-test")
            self.assertEqual(os.environ["GOOGLE_API_KEY"], "AIzaTestKey123")
            self.assertEqual(os.environ["LANGFUSE_BASE_URL"], "https://us.cloud.langfuse.com")

        friendly = _format_pipeline_error(RuntimeError("400 INVALID_ARGUMENT API_KEY_INVALID"))
        self.assertIn("Vercel Environment Variables", friendly)

    def test_resolve_prompt_fallback_and_langfuse_override(self) -> None:
        with patch("tiny_fish.observability.init_observability", return_value=False):
            text, client = resolve_prompt("reality-check-split", "fallback prompt")
            self.assertEqual(text, "fallback prompt")
            self.assertIsNone(client)

        class _FakePrompt:
            version = 3

            def compile(self) -> str:
                return "managed prompt v3"

        class _FakeLangfuse:
            def get_prompt(self, name: str, **kwargs: object) -> _FakePrompt:
                return _FakePrompt()

        with (
            patch("tiny_fish.observability.init_observability", return_value=True),
            patch("langfuse.get_client", return_value=_FakeLangfuse()),
        ):
            text, client = resolve_prompt("reality-check-split", "fallback prompt")
            self.assertEqual(text, "managed prompt v3")
            self.assertEqual(getattr(client, "version", None), 3)

    def test_feedback_endpoint(self) -> None:
        with patch("tiny_fish.app.record_user_feedback", return_value=True) as mock_fb:
            res = self.client.post("/api/feedback", json={"trace_id": "trace-abc-123", "value": 1})
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json(), {"status": "ok", "recorded": True})
            mock_fb.assert_called_once_with("trace-abc-123", 1, None)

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
