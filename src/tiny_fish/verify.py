"""Step 04 (Verify): deterministic plain-Python checks (no LLM).

Checks per source:
1. Link is live (page fetched cleanly).
2. Quote/fact exists word-for-word in the fetched page content.
3. Dates are valid and ordered.
Selects the single best verified article where the asked fact is mentioned.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

from tinyfish import AsyncTinyFish

from .models import SourceNode, VerificationResult

_FETCH_BATCH_SIZE = 10
_MAX_VERIFY_SOURCES = 10
_PER_URL_TIMEOUT_MS = 10_000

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


def _keywords(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", text.lower()) if (t.isdigit() or len(t) > 2) and t not in _STOPWORDS}


def quote_exists_word_for_word(quote: str, page_text: str) -> bool:
    """Return True iff `quote` appears word-for-word inside `page_text`."""
    norm_quote = normalize_for_quote_match(quote)
    if not norm_quote or not page_text:
        return False
    norm_page = normalize_for_quote_match(page_text)
    return norm_quote in norm_page


def extract_best_fact_sentence(statement_text: str, page_text: str) -> tuple[str, float]:
    """Find the verbatim sentence(s) in `page_text` with highest keyword overlap to `statement_text`."""
    if not page_text or not statement_text:
        return "", 0.0
    target_kw = _keywords(statement_text)
    if not target_kw:
        return "", 0.0

    # Clean markdown formatting while keeping original casing and punctuation intact.
    plain = page_text.translate(_TRANSLATION_TABLE)
    plain = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", plain)
    plain = re.sub(r"[*_`#>]+", " ", plain)
    plain = re.sub(r"\s+", " ", plain).strip()

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", plain) if 20 <= len(s.strip()) <= 450]
    if not sentences:
        return "", 0.0

    best_score = 0.0
    best_text = ""
    for i, sent in enumerate(sentences):
        # Evaluate 1-sentence and 2-sentence windows so split-sentence facts still match.
        candidates = [sent]
        if i + 1 < len(sentences) and len(sent) + len(sentences[i + 1]) <= 500:
            candidates.append(f"{sent} {sentences[i + 1]}")
        for cand in candidates:
            overlap = len(target_kw & _keywords(cand))
            score = overlap / len(target_kw)
            if score > best_score:
                best_score = score
                best_text = cand
    return best_text, best_score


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


def _fact_relevance_rank(result: VerificationResult, statement_text: str) -> tuple[float, int, int, float]:
    """Score verified candidates so the single article most directly stating the fact wins."""
    target_kw = _keywords(statement_text)
    if target_kw:
        overlap = len(target_kw & _keywords(result.exact_wording))
        ratio = overlap / len(target_kw)
    else:
        ratio = 0.0
    quality_bonus = 1 if result.source_quality == "primary" else 0
    dt = parse_date_safe(result.published_date)
    has_date = 1 if dt is not None else 0
    # Prefer highest fact-overlap ratio, then primary source, then dated/earlier source.
    return (round(ratio, 3), quality_bonus, has_date, -(dt.timestamp() if dt else 0.0))


def verify_sources_against_pages(
    sources: list[SourceNode],
    fetched_pages: dict[str, tuple[str, str | None]],
    *,
    statement_text: str = "",
    max_results: int | None = None,
) -> tuple[list[VerificationResult], list[VerificationResult]]:
    """Run deterministic checks and partition sources into `(passed, dropped)`."""
    preliminary: list[tuple[SourceNode, datetime | None, bool, bool, str]] = []

    for node in sources:
        page_entry = fetched_pages.get(node.url)
        link_live = page_entry is not None
        page_text = page_entry[0] if page_entry else ""
        resolved_date = node.published_date or (page_entry[1] if page_entry else None)
        parsed_dt = parse_date_safe(resolved_date)

        # If the page is live and we know the statement, prefer the verbatim sentence on the page
        # that actually mentions the asked fact over a tangential summary snippet.
        display_quote = node.exact_wording
        if link_live and statement_text:
            best_sent, best_score = extract_best_fact_sentence(statement_text, page_text)
            orig_score = (
                len(_keywords(statement_text) & _keywords(node.exact_wording)) / max(1, len(_keywords(statement_text)))
                if node.exact_wording
                else 0.0
            )
            if best_sent and best_score > orig_score and quote_exists_word_for_word(best_sent, page_text):
                display_quote = best_sent

        quote_found = link_live and quote_exists_word_for_word(display_quote, page_text)
        node_with_date = node.model_copy(update={"published_date": resolved_date, "exact_wording": display_quote})
        preliminary.append((node_with_date, parsed_dt, link_live, quote_found, page_text))

    primary_dates = [
        dt for node, dt, live, q_ok, _ in preliminary if live and q_ok and dt is not None and node.source_quality == "primary"
    ]
    earliest_primary = min(primary_dates) if primary_dates else None

    passed: list[VerificationResult] = []
    dropped: list[VerificationResult] = []

    def _sort_key(entry: tuple[SourceNode, datetime | None, bool, bool, str]) -> tuple[int, float, int]:
        node, dt, _, _, _ = entry
        quality_rank = 0 if node.source_quality == "primary" else (1 if node.source_quality == "secondary" else 2)
        if dt is None:
            return (1, float("inf"), quality_rank)
        return (0, dt.timestamp(), quality_rank)

    for node, parsed_dt, link_live, quote_found, page_text in sorted(preliminary, key=_sort_key):
        reasons: list[str] = []
        if not link_live:
            reasons.append("link not live or unreachable")
        if link_live and not quote_found:
            reasons.append("quote not found word-for-word on page")

        # Chronological check: reject only explicit out-of-order dates; undated reference pages remain eligible.
        dates_ordered = True
        if parsed_dt is not None and earliest_primary is not None and node.source_quality != "primary":
            if parsed_dt < earliest_primary:
                dates_ordered = False
                reasons.append("dated earlier than primary source")

        ok = link_live and quote_found and dates_ordered
        context = extract_verified_context(node.exact_wording, page_text) if ok else None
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

    if max_results is not None and len(passed) > max_results and statement_text:
        passed = sorted(passed, key=lambda r: _fact_relevance_rank(r, statement_text), reverse=True)[:max_results]
    elif max_results is not None and len(passed) > max_results:
        passed = passed[:max_results]

    return passed, dropped


async def verify_sources(
    sources: list[SourceNode],
    *,
    statement_text: str = "",
    max_results: int | None = 1,
    client: AsyncTinyFish | None = None,
) -> tuple[list[VerificationResult], list[VerificationResult]]:
    """Fetch prioritized source pages via TinyFish and return the top verified article(s)."""
    if not sources:
        return [], []
    target_kw = _keywords(statement_text)

    def _pre_rank(s: SourceNode) -> tuple[int, int]:
        kw_hits = len(target_kw & _keywords(f"{s.title or ''} {s.exact_wording}")) if target_kw else 0
        q_bonus = 1 if s.source_quality == "primary" else 0
        return (kw_hits, q_bonus)

    prioritized = sorted(sources, key=_pre_rank, reverse=True)[:_MAX_VERIFY_SOURCES]
    fetched = await fetch_pages_content([s.url for s in prioritized], client=client)
    return verify_sources_against_pages(
        prioritized,
        fetched,
        statement_text=statement_text,
        max_results=max_results,
    )
