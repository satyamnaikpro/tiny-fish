"""Step 02 (Ledger): TinySet (client.datasets) builds the repeat ledger for a statement."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from tinyfish import AsyncTinyFish
from tinyfish.datasets.types import DatasetRunLogEvent, DatasetRunRowEvent, DatasetSpec, DatasetSpecColumn

from .models import CheckableStatement, LedgerRow

StatusHook = Callable[[str], Awaitable[None]]


def _build_ledger_spec(statement: CheckableStatement) -> DatasetSpec:
    """Create the TinySet schema: one row per page with publisher, date, exact wording, link."""
    return DatasetSpec(
        name=f"Repeat Ledger: {statement.id}",
        description=(
            "Find news articles, blog posts, reports, and primary pages that state or repeat "
            f"this claim: {statement.text}"
        ),
        columns=[
            DatasetSpecColumn(
                name="url",
                label="Link",
                type="url",
                is_primary_key=True,
                is_unique=True,
                retrieval_hint="Canonical URL of the page repeating or stating the claim.",
            ),
            DatasetSpecColumn(
                name="publisher",
                label="Publisher",
                type="string",
                is_primary_key=False,
                retrieval_hint="Name of the publication, organization, or website.",
            ),
            DatasetSpecColumn(
                name="published_date",
                label="Published Date",
                type="date",
                is_primary_key=False,
                format="ISO date YYYY-MM-DD when the page was published or updated.",
                retrieval_hint="Publication date shown in the article header or metadata.",
            ),
            DatasetSpecColumn(
                name="exact_wording",
                label="Exact Wording",
                type="string",
                is_primary_key=False,
                retrieval_hint=(
                    "Verbatim sentence or quote from the page that states or repeats the claim, "
                    "copied word-for-word without paraphrasing."
                ),
            ),
            DatasetSpecColumn(
                name="cited_source_url",
                label="Cited Source URL",
                type="url",
                is_primary_key=False,
                retrieval_hint="URL of the upstream source or report cited by this page, if linked.",
            ),
        ],
    )


def _row_to_ledger_row(data: dict[str, Any]) -> LedgerRow | None:
    """Convert raw TinySet cell data to a LedgerRow, skipping incomplete rows."""
    url = str(data.get("url") or "").strip()
    exact_wording = str(data.get("exact_wording") or "").strip()
    if not url or not exact_wording:
        return None
    publisher = str(data.get("publisher") or "Unknown").strip()
    published_date = str(data.get("published_date")).strip() if data.get("published_date") else None
    cited_url = str(data.get("cited_source_url")).strip() if data.get("cited_source_url") else None
    return LedgerRow(
        publisher=publisher,
        published_date=published_date,
        exact_wording=exact_wording,
        url=url,
        cited_source_url=cited_url,
    )


async def build_repeat_ledger(
    statement: CheckableStatement,
    *,
    target_rows: int = 4,
    timeout_seconds: float = 45.0,
    on_status: StatusHook | None = None,
    client: AsyncTinyFish | None = None,
) -> list[LedgerRow]:
    """Run TinySet (`client.datasets`) to collect pages repeating `statement`."""
    owns_client = client is None
    tf = client or AsyncTinyFish()
    try:
        spec = _build_ledger_spec(statement)
        dataset = await tf.datasets.create(spec=spec, target_rows=target_rows, populate=True)

        if dataset.run is not None:
            run_id = dataset.run.id

            async def _follow() -> None:
                row_count = 0
                async with tf.datasets.events(dataset.id, run_id) as stream:
                    async for event in stream:
                        if on_status is None:
                            continue
                        if isinstance(event, DatasetRunRowEvent) and not event.deleted:
                            row_count += 1
                            pub = str(event.data.get("publisher") or "page")
                            await on_status(f"TinySet ({statement.id}): collected {row_count}/{target_rows} — {pub}")
                        elif isinstance(event, DatasetRunLogEvent):
                            await on_status(f"TinySet ({statement.id}): {event.text}")

            try:
                await asyncio.wait_for(_follow(), timeout=timeout_seconds)
            except TimeoutError:
                await tf.datasets.cancel_run(dataset.id, run_id)

        rows: list[LedgerRow] = []
        cursor: str | None = None
        while True:
            page = await tf.datasets.rows(dataset.id, limit=50, after=cursor)
            for raw_row in page.rows:
                parsed = _row_to_ledger_row(raw_row.data)
                if parsed is not None:
                    rows.append(parsed)
            if not page.truncated or not page.next_cursor:
                break
            cursor = page.next_cursor
        return rows
    finally:
        if owns_client:
            await tf.close()
