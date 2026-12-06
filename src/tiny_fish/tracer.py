"""Step 03 (Trace): TinyResearch (client.research) traces citations to the earliest primary source."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from urllib.parse import urlparse

from tinyfish import AsyncTinyFish
from tinyfish.research.types import ResearchCreatedEvent, ResearchEvidence

from .models import CheckableStatement, LedgerRow, SourceNode

StatusHook = Callable[[str], Awaitable[None]]


def _domain_publisher(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host.removeprefix("www.") or "Unknown"


def _evidence_to_node(ev: ResearchEvidence) -> SourceNode:
    """Map TinyResearch evidence into a chronological-chain SourceNode."""
    best_snippet = ""
    if ev.claims:
        best_snippet = ev.claims[0].snippet.strip()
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


async def trace_to_primary_source(
    statement: CheckableStatement,
    ledger_rows: list[LedgerRow],
    *,
    timeout_seconds: float = 65.0,
    on_status: StatusHook | None = None,
    client: AsyncTinyFish | None = None,
) -> tuple[str, list[SourceNode]]:
    """Run TinyResearch (`client.research`) and return `(cited_brief, source_nodes)`."""
    owns_client = client is None
    tf = client or AsyncTinyFish()
    run_id: str | None = None
    try:
        query = _build_research_query(statement, ledger_rows)

        async def _stream_until_done() -> None:
            nonlocal run_id
            async with tf.research.stream(query=query, mode="deep") as stream:
                async for event in stream:
                    if isinstance(event, ResearchCreatedEvent):
                        run_id = event.research_run_id
                        if on_status is not None:
                            await on_status(f"TinyResearch ({statement.id}): started run {run_id[:8]}…")
                    elif on_status is not None and event.event != "heartbeat":
                        label = event.event.replace("_", " ")
                        await on_status(f"TinyResearch ({statement.id}): {label}…")

        try:
            await asyncio.wait_for(_stream_until_done(), timeout=timeout_seconds)
        except TimeoutError:
            if on_status is not None:
                await on_status(f"TinyResearch ({statement.id}): time cap reached, collecting gathered evidence…")
            if run_id:
                await tf.research.cancel(run_id)

        if not run_id:
            return "", []

        detail = await tf.research.get(run_id)
        brief = ""
        if detail.deep_result and detail.deep_result.result:
            brief = detail.deep_result.result
        elif detail.quick_result and detail.quick_result.answer:
            brief = detail.quick_result.answer

        nodes = [_evidence_to_node(ev) for ev in (detail.evidence or [])]
        # Merge any ledger rows whose URLs aren't already in evidence so Verify checks them too.
        seen_urls = {node.url for node in nodes}
        for row in ledger_rows:
            if row.url not in seen_urls:
                nodes.append(
                    SourceNode(
                        url=row.url,
                        publisher=row.publisher,
                        published_date=row.published_date,
                        exact_wording=row.exact_wording,
                        source_quality="secondary",
                    )
                )
                seen_urls.add(row.url)
        return brief, nodes
    finally:
        if owns_client:
            await tf.close()
