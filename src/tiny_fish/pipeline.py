"""End-to-end 6-step Reality Check Engine pipeline orchestrator."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from tinyfish import AsyncTinyFish

from .ledger import build_repeat_ledger
from .models import (
    CheckableStatement,
    LedgerRow,
    RealityCheckResponse,
    SourceNode,
    StatementReport,
    VerificationResult,
)
from .observability import (
    current_trace_id,
    flush_observability,
    init_observability,
    score_pipeline_trace,
    traced,
)
from .split_agent import split_claim
from .tracer import merge_ledger_into_sources, trace_to_primary_source
from .verdict_agent import VerdictOutput, judge_statement
from .verify import verify_sources

ProgressCallback = Callable[[int, str, dict[str, Any] | None], Awaitable[None]]


async def _notify(cb: ProgressCallback | None, step: int, message: str, data: dict[str, Any] | None = None) -> None:
    if cb is not None:
        await cb(step, message, data)


@traced(name="01_split", as_type="generation")
async def _step_split(claim: str) -> list[CheckableStatement]:
    return await split_claim(claim)


@traced(name="02_ledger_tinyset", as_type="tool")
async def _step_ledger(
    stmt: CheckableStatement,
    client: AsyncTinyFish,
    on_status: Callable[[str], Awaitable[None]] | None = None,
) -> list[LedgerRow]:
    return await build_repeat_ledger(stmt, client=client, on_status=on_status)


@traced(name="03_trace_tinyresearch", as_type="tool")
async def _step_trace(
    stmt: CheckableStatement,
    ledger_rows: list[LedgerRow],
    client: AsyncTinyFish,
    on_status: Callable[[str], Awaitable[None]] | None = None,
) -> tuple[str, list[SourceNode]]:
    return await trace_to_primary_source(stmt, ledger_rows, client=client, on_status=on_status)


@traced(name="04_verify_python", as_type="chain")
async def _step_verify(
    sources: list[SourceNode],
    statement_text: str,
    client: AsyncTinyFish,
) -> tuple[list[VerificationResult], list[VerificationResult]]:
    return await verify_sources(sources, statement_text=statement_text, max_results=1, client=client)


@traced(name="05_verdict", as_type="generation")
async def _step_verdict(
    stmt: CheckableStatement,
    verified_timeline: list[VerificationResult],
    trace_brief: str,
) -> VerdictOutput:
    return await judge_statement(stmt, verified_timeline, trace_brief)


async def _process_statement(
    stmt: CheckableStatement,
    client: AsyncTinyFish,
    on_progress: ProgressCallback | None,
) -> StatementReport:
    async def _ledger_status(msg: str) -> None:
        await _notify(on_progress, 2, msg)

    async def _trace_status(msg: str) -> None:
        await _notify(on_progress, 3, msg)

    # Run TinySet (02 Ledger) and TinyResearch (03 Trace) concurrently to cut wall-clock latency
    # nearly in half, then merge both sets of discovered URLs before Step 04 Verify.
    await _notify(on_progress, 2, f"Running TinySet Ledger & TinyResearch Trace in parallel for {stmt.id}…")

    async def _run_ledger() -> list[LedgerRow]:
        try:
            return await _step_ledger(stmt, client, _ledger_status)
        except Exception:
            return []

    async def _run_trace() -> tuple[str, list[SourceNode]]:
        try:
            return await _step_trace(stmt, [], client, _trace_status)
        except Exception as exc:
            return f"Research failed: {exc}", []

    ledger_rows, (trace_brief, traced_sources) = await asyncio.gather(_run_ledger(), _run_trace())
    traced_sources = merge_ledger_into_sources(traced_sources, ledger_rows)

    await _notify(on_progress, 4, f"Running plain-Python verification checks for {stmt.id}…")
    try:
        verified_timeline, dropped_sources = await _step_verify(traced_sources, stmt.text, client)
    except Exception as exc:
        verified_timeline = []
        dropped_sources = [
            VerificationResult(
                url=s.url,
                publisher=s.publisher,
                published_date=s.published_date,
                exact_wording=s.exact_wording,
                source_quality=s.source_quality,
                link_live=False,
                quote_found=False,
                dates_ordered=False,
                passed=False,
                dropped_reason=f"fetch error: {exc}",
            )
            for s in traced_sources
        ]

    await _notify(on_progress, 5, f"Ruling on wording and numeric fidelity for {stmt.id}…")
    verdict_out = await _step_verdict(stmt, verified_timeline, trace_brief)

    return StatementReport(
        statement=stmt,
        ledger_rows=ledger_rows,
        trace_brief=trace_brief,
        traced_sources=traced_sources,
        verified_timeline=verified_timeline,
        dropped_sources=dropped_sources,
        verdict=verdict_out.verdict,
        change_flags=verdict_out.change_flags,
        explanation=verdict_out.explanation,
    )


@traced(name="reality_check_pipeline", as_type="chain")
async def run_reality_check(
    claim: str,
    *,
    on_progress: ProgressCallback | None = None,
) -> RealityCheckResponse:
    """Execute Steps 01 -> 05 for `claim` and return the structured Timeline UI payload."""
    init_observability()
    cleaned_claim = claim.strip()

    await _notify(on_progress, 1, "Splitting claim into checkable statements (Gemini ADK)…")
    statements = await _step_split(cleaned_claim)
    if not statements:
        statements = [CheckableStatement(id="stmt-1", text=cleaned_claim)]

    async with AsyncTinyFish() as tf_client:
        reports = await asyncio.gather(
            *(_process_statement(stmt, tf_client, on_progress) for stmt in statements)
        )

    await _notify(on_progress, 6, "Rendering timeline and flushing Langfuse trace…")
    report_list = list(reports)
    score_pipeline_trace(report_list)
    trace_id = current_trace_id()
    flush_observability()

    return RealityCheckResponse(
        claim=cleaned_claim,
        mode="live",
        statements=report_list,
        trace_id=trace_id,
    )
