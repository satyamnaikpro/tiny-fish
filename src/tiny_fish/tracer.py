"""Step 03 (Trace): TinyResearch (client.research) traces citations to the earliest primary source."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from urllib.parse import urlparse

from tinyfish import AsyncTinyFish
from tinyfish.research.types import ResearchCreatedEvent, ResearchEvidence, ResearchFinalResultEvent

from .models import CheckableStatement, LedgerRow, SourceNode

StatusHook = Callable[[str], Awaitable[None]]

_STOPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "is",
        "are",
        "was",
        "were",
        "that",
        "this",
        "there",
        "in",
        "on",
        "of",
        "to",
        "for",
        "and",
        "or",
        "by",
        "than",
        "its",
        "it",
        "with",
        "from",
        "as",
        "at",
    }
)


def _statement_tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", text.lower()) if (t.isdigit() or len(t) > 2) and t not in _STOPWORDS}


def _pick_best_snippet(ev: ResearchEvidence, statement_text: str) -> str:
    """Select the claim snippet with highest keyword overlap against `statement_text`."""
    if not ev.claims:
        return ""
    target_tokens = _statement_tokens(statement_text)
    if not target_tokens:
        return ev.claims[0].snippet.strip()

    def _score(idx_claim: tuple[int, object]) -> tuple[int, int]:
        idx, claim = idx_claim
        snippet = getattr(claim, "snippet", "") or ""
        claim_text = getattr(claim, "claim", "") or ""
        tokens = _statement_tokens(f"{snippet} {claim_text}")
        overlap = len(target_tokens & tokens)
        # Prefer higher overlap, breaking ties by earlier appearance.
        return (overlap, -idx)

    best_idx, best_claim = max(enumerate(ev.claims), key=_score)
    _ = best_idx
    return best_claim.snippet.strip()


def _domain_publisher(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host.removeprefix("www.") or "Unknown"


def _evidence_to_node(ev: ResearchEvidence, statement_text: str) -> SourceNode:
    """Map TinyResearch evidence into a chronological-chain SourceNode."""
    best_snippet = _pick_best_snippet(ev, statement_text)
    quality = ev.source_quality if ev.source_quality in ("primary", "secondary", "low") else "unknown"
    return SourceNode(
        url=ev.url,
        title=ev.title,
        publisher=ev.title or _domain_publisher(ev.url),
        published_date=ev.published_date,
        exact_wording=best_snippet,
        source_quality=quality,
    )


def _build_research_query(statement: CheckableStatement, ledger_rows: list[LedgerRow]) -> str:
    seed_lines = "\n".join(
        f"- {row.publisher} ({row.published_date or 'date unknown'}): {row.url}"
        + (f" -> cites {row.cited_source_url}" if row.cited_source_url else "")
        for row in ledger_rows[:6]
    )
    seeds_block = f"\nKnown repeat pages:\n{seed_lines}\n" if seed_lines else ""
    return (
        f"Trace the following factual claim back through citations to its earliest, most primary original source "
        f"(such as an official report, research paper, press release, government filing, or original interview):\n\n"
        f"Claim: {statement.text}\n"
        f"{seeds_block}\n"
        f"Return a cited brief listing each hop from the earliest primary source to secondary coverage, "
        f"including exact wording/quotes and publication dates."
    )


def merge_ledger_into_sources(nodes: list[SourceNode], ledger_rows: list[LedgerRow]) -> list[SourceNode]:
    """Append unique repeat-ledger pages into `nodes` before Step 04 verification."""
    merged = list(nodes)
    seen_urls = {node.url for node in merged}
    for row in ledger_rows:
        if row.url not in seen_urls:
            merged.append(
                SourceNode(
                    url=row.url,
                    publisher=row.publisher,
                    published_date=row.published_date,
                    exact_wording=row.exact_wording,
                    source_quality="secondary",
                )
            )
            seen_urls.add(row.url)
    return merged


async def trace_to_primary_source(
    statement: CheckableStatement,
    ledger_rows: list[LedgerRow] | None = None,
    *,
    timeout_seconds: float = 45.0,
    on_status: StatusHook | None = None,
    client: AsyncTinyFish | None = None,
) -> tuple[str, list[SourceNode]]:
    """Run TinyResearch + TinySearch concurrently and return `(cited_brief, source_nodes)`."""
    owns_client = client is None
    tf = client or AsyncTinyFish()
    run_id: str | None = None
    final_brief_from_stream = ""
    try:
        query = _build_research_query(statement, ledger_rows or [])

        async def _stream_until_done() -> None:
            nonlocal run_id, final_brief_from_stream
            async with tf.research.stream(query=query, mode="deep") as stream:
                async for event in stream:
                    if isinstance(event, ResearchCreatedEvent):
                        run_id = event.research_run_id
                        if on_status is not None:
                            await on_status(f"TinyResearch ({statement.id}): started run {run_id[:8]}…")
                    elif isinstance(event, ResearchFinalResultEvent):
                        final_brief_from_stream = event.result
                        # Stop waiting once final_result arrives; evidence is already saved server-side.
                        return
                    elif on_status is not None and event.event != "heartbeat":
                        label = event.event.replace("_", " ")
                        await on_status(f"TinyResearch ({statement.id}): {label}…")

        async def _run_research() -> None:
            try:
                await asyncio.wait_for(_stream_until_done(), timeout=timeout_seconds)
            except TimeoutError:
                if on_status is not None:
                    await on_status(f"TinyResearch ({statement.id}): time cap reached, collecting gathered evidence…")
                if run_id:
                    await tf.research.cancel(run_id)

        async def _run_search() -> list[SourceNode]:
            try:
                resp = await tf.search.query(
                    statement.text,
                    location="US",
                    language="en",
                    exclude_domains="reddit.com,quora.com,pinterest.com",
                )
                return [
                    SourceNode(
                        url=r.url,
                        title=r.title,
                        publisher=r.publisher or r.site_name or _domain_publisher(r.url),
                        published_date=r.date,
                        exact_wording=r.snippet.strip(),
                        source_quality="primary"
                        if any(ext in r.site_name.lower() for ext in (".gov", ".edu", "nasa.", "who.", "iea."))
                        else "secondary",
                    )
                    for r in resp.results[:6]
                ]
            except Exception:
                return []

        _, search_nodes = await asyncio.gather(_run_research(), _run_search())

        brief = final_brief_from_stream
        nodes: list[SourceNode] = []
        if run_id:
            detail = await tf.research.get(run_id)
            if not brief:
                if detail.deep_result and detail.deep_result.result:
                    brief = detail.deep_result.result
                elif detail.quick_result and detail.quick_result.answer:
                    brief = detail.quick_result.answer
            nodes = [_evidence_to_node(ev, statement.text) for ev in (detail.evidence or [])]

        seen_urls = {node.url for node in nodes}
        for snode in search_nodes:
            if snode.url not in seen_urls:
                nodes.append(snode)
                seen_urls.add(snode.url)

        if ledger_rows:
            nodes = merge_ledger_into_sources(nodes, ledger_rows)
        return brief, nodes
    finally:
        if owns_client:
            await tf.close()
