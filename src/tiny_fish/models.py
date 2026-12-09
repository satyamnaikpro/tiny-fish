"""Pydantic data models for the Reality Check Engine 6-step pipeline."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

VerdictLabel = Literal[
    "matches",
    "rounded",
    "changed",
    "misquoted",
    "no_original_source",
]


class CheckRequest(BaseModel):
    """Input claim submitted from the Timeline UI."""

    claim: str = Field(..., min_length=3, description="Claim text to trace back to its original source")


class CheckableStatement(BaseModel):
    """Step 01 (Split): an atomic factual statement extracted from the claim."""

    id: str
    text: str


class LedgerRow(BaseModel):
    """Step 02 (Ledger): one row per page from TinySet (client.datasets)."""

    publisher: str
    published_date: str | None = None
    exact_wording: str
    url: str
    cited_source_url: str | None = None


class SourceNode(BaseModel):
    """Step 03 (Trace): a source node returned along the citation chain by TinyResearch."""

    url: str
    title: str | None = None
    publisher: str | None = None
    published_date: str | None = None
    exact_wording: str = ""
    source_quality: Literal["primary", "secondary", "low", "unknown"] = "unknown"


class VerificationResult(BaseModel):
    """Step 04 (Verify): deterministic plain-Python checks for one source row."""

    url: str
    publisher: str | None = None
    published_date: str | None = None
    exact_wording: str
    verified_context: str | None = None
    source_quality: str = "unknown"
    link_live: bool
    quote_found: bool
    dates_ordered: bool
    passed: bool
    dropped_reason: str | None = None


class ChangeFlag(BaseModel):
    """A concrete wording or numeric shift flagged between steps."""

    flag_type: VerdictLabel
    detail: str


class StatementReport(BaseModel):
    """Complete traced timeline and Step 05 (Verdict) for one checkable statement."""

    statement: CheckableStatement
    ledger_rows: list[LedgerRow] = Field(default_factory=list)
    trace_brief: str = ""
    traced_sources: list[SourceNode] = Field(default_factory=list)
    verified_timeline: list[VerificationResult] = Field(default_factory=list)
    dropped_sources: list[VerificationResult] = Field(default_factory=list)
    verdict: VerdictLabel = "no_original_source"
    change_flags: list[ChangeFlag] = Field(default_factory=list)
    explanation: str = ""


class RealityCheckResponse(BaseModel):
    """Full API response rendered by Step 06 (Show) Timeline UI."""

    claim: str
    mode: Literal["live", "preview"] = "preview"
    statements: list[StatementReport] = Field(default_factory=list)
    trace_id: str | None = None


class FeedbackRequest(BaseModel):
    """User evaluation feedback linked to a Langfuse trace."""

    trace_id: str = Field(..., min_length=1, description="Langfuse trace ID to score")
    value: Literal[0, 1] = Field(..., description="1 for helpful/accurate, 0 for inaccurate")
    comment: str | None = Field(default=None, max_length=500)
