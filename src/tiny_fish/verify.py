"""Step 04 (Verify): deterministic plain-Python checks (no LLM).

Checks per source:
1. Link is live (page fetched cleanly).
2. Quote exists word-for-word in the fetched page content.
3. Dates are in chronological order (earliest primary -> later repeats).
Failures are dropped into `dropped_sources` with explicit reasons.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

from tinyfish import AsyncTinyFish

from .models import SourceNode, VerificationResult

_FETCH_BATCH_SIZE = 10
_MAX_VERIFY_SOURCES = 10
_PER_URL_TIMEOUT_MS = 10_000

_TRANSLATION_TABLE = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u00a0": " ",
    }
)


def normalize_for_quote_match(text: str) -> str:
    """Normalize typography, markdown links/emphasis, and whitespace without altering words."""
    cleaned = text.translate(_TRANSLATION_TABLE)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"[*_`#>]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    return cleaned


def quote_exists_word_for_word(quote: str, page_text: str) -> bool:
    """Return True iff `quote` appears word-for-word inside `page_text`."""
    norm_quote = normalize_for_quote_match(quote)
    if not norm_quote or not page_text:
        return False
    norm_page = normalize_for_quote_match(page_text)
    return norm_quote in norm_page


def extract_verified_context(quote: str, page_text: str, window_chars: int = 500) -> str | None:
    """Extract a bounded excerpt around `quote` from the verified page for Step 05 Verdict."""
    if not page_text:
        return None
    norm_quote = normalize_for_quote_match(quote)
    norm_page = normalize_for_quote_match(page_text)
    if not norm_quote:
        return None
    idx = norm_page.find(norm_quote)
    if idx < 0:
        return None
    start = max(0, idx - window_chars // 2)
    end = min(len(norm_page), idx + len(norm_quote) + window_chars // 2)
    return norm_page[start:end].strip()


def parse_date_safe(raw: str | None) -> datetime | None:
    """Parse common ISO / human publication dates into UTC datetimes."""
    if not raw:
        return None
    val = raw.strip()
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        pass

    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y", "%Y-%m", "%Y"):
        try:
            return datetime.strptime(val, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


async def fetch_pages_content(
    urls: list[str],
    *,
    client: AsyncTinyFish | None = None,
) -> dict[str, tuple[str, str | None]]:
    """Fetch markdown content and published_date for each URL via TinyFish Fetch."""
    unique_urls = list(dict.fromkeys(u for u in urls if u.strip()))
    if not unique_urls:
        return {}

    owns_client = client is None
    tf = client or AsyncTinyFish()
    fetched: dict[str, tuple[str, str | None]] = {}
    try:
        for idx in range(0, len(unique_urls), _FETCH_BATCH_SIZE):
            batch = unique_urls[idx : idx + _FETCH_BATCH_SIZE]
            resp = await tf.fetch.get_contents(
                batch,
                format="markdown",
                per_url_timeout_ms=_PER_URL_TIMEOUT_MS,
            )
            for item in resp.results:
                if item.text:
                    fetched[item.url] = (item.text, item.published_date)
                    if item.final_url:
                        fetched[item.final_url] = (item.text, item.published_date)
    finally:
        if owns_client:
            await tf.close()
    return fetched


def verify_sources_against_pages(
    sources: list[SourceNode],
    fetched_pages: dict[str, tuple[str, str | None]],
) -> tuple[list[VerificationResult], list[VerificationResult]]:
    """Run deterministic checks and partition sources into `(passed, dropped)`."""
    preliminary: list[tuple[SourceNode, datetime | None, bool, bool]] = []

    for node in sources:
        page_entry = fetched_pages.get(node.url)
        link_live = page_entry is not None
        page_text = page_entry[0] if page_entry else ""
        resolved_date = node.published_date or (page_entry[1] if page_entry else None)
        parsed_dt = parse_date_safe(resolved_date)
        quote_found = link_live and quote_exists_word_for_word(node.exact_wording, page_text)

        node_with_date = node.model_copy(update={"published_date": resolved_date})
        preliminary.append((node_with_date, parsed_dt, link_live, quote_found))

    # Determine chronological baseline: earliest primary date (or earliest valid date overall).
    primary_dates = [
        dt for node, dt, live, q_ok in preliminary if live and q_ok and dt is not None and node.source_quality == "primary"
    ]
    earliest_primary = min(primary_dates) if primary_dates else None

    passed: list[VerificationResult] = []
    dropped: list[VerificationResult] = []

    # Sort candidates chronologically (earliest first; primary before secondary on ties; undated last).
    def _sort_key(entry: tuple[SourceNode, datetime | None, bool, bool]) -> tuple[int, float, int]:
        node, dt, _, _ = entry
        quality_rank = 0 if node.source_quality == "primary" else (1 if node.source_quality == "secondary" else 2)
        if dt is None:
            return (1, float("inf"), quality_rank)
        return (0, dt.timestamp(), quality_rank)

    for node, parsed_dt, link_live, quote_found in sorted(preliminary, key=_sort_key):
        reasons: list[str] = []
        if not link_live:
            reasons.append("link not live or unreachable")
        if link_live and not quote_found:
            reasons.append("quote not found word-for-word on page")

        dates_ordered = parsed_dt is not None
        if parsed_dt is None:
            reasons.append("missing or unparseable publication date")
        elif earliest_primary is not None and node.source_quality != "primary" and parsed_dt < earliest_primary:
            dates_ordered = False
            reasons.append("dated earlier than primary source")

        ok = link_live and quote_found and dates_ordered
        context = extract_verified_context(node.exact_wording, fetched_pages[node.url][0]) if ok else None
        result = VerificationResult(
            url=node.url,
            publisher=node.publisher,
            published_date=node.published_date,
            exact_wording=node.exact_wording,
            verified_context=context,
            source_quality=node.source_quality,
            link_live=link_live,
            quote_found=quote_found,
            dates_ordered=dates_ordered,
            passed=ok,
            dropped_reason="; ".join(reasons) if reasons else None,
        )
        if ok:
            passed.append(result)
        else:
            dropped.append(result)

    return passed, dropped


async def verify_sources(
    sources: list[SourceNode],
    *,
    client: AsyncTinyFish | None = None,
) -> tuple[list[VerificationResult], list[VerificationResult]]:
    """Fetch prioritized source pages via TinyFish and run plain-Python verification checks."""
    if not sources:
        return [], []
    # Prioritize primary sources first so we verify within a single fast batch.
    quality_priority = {"primary": 0, "secondary": 1, "unknown": 2, "low": 3}
    prioritized = sorted(sources, key=lambda s: quality_priority.get(s.source_quality, 2))[:_MAX_VERIFY_SOURCES]
    fetched = await fetch_pages_content([s.url for s in prioritized], client=client)
    return verify_sources_against_pages(prioritized, fetched)
