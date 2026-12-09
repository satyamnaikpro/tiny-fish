"""Step 05 (Verdict): Gemini ADK agent that rules on wording/numeric fidelity."""

from __future__ import annotations

import json

from google.adk.agents import Agent
from pydantic import BaseModel, Field

from .adk_helpers import DEFAULT_MODEL, run_structured_agent
from .models import ChangeFlag, CheckableStatement, VerdictLabel, VerificationResult
from .observability import attach_prompt_metadata, resolve_prompt

LANGFUSE_PROMPT_NAME = "reality-check-verdict"

DEFAULT_VERDICT_INSTRUCTION = (
    "You are a strict forensic fact-checking editor. Compare the input statement against the verified "
    "source chain (ordered earliest primary source to latest repeat). Use both each source's exact_wording "
    "and its verified_context excerpt from the fetched page, plus trace_brief. Choose exactly one verdict:\n"
    "- 'matches': numbers, facts, and wording align accurately with the verified primary/credible source.\n"
    "- 'rounded': a precise figure in the primary source was rounded, approximated, or turned into a range.\n"
    "- 'changed': scope, qualifier, attribution, timeframe, or meaning shifted along the chain.\n"
    "- 'misquoted': a direct quote or attributed wording does not match what the source actually said.\n"
    "- 'no_original_source': no verified primary or credible earliest source supports the claim.\n"
    "If verified_timeline is empty, you MUST rule 'no_original_source'. "
    "Include concise change_flags pointing out exact differences."
)


class VerdictOutput(BaseModel):
    """Structured ruling returned by the Verdict agent."""

    verdict: VerdictLabel
    change_flags: list[ChangeFlag] = Field(default_factory=list)
    explanation: str


def _build_verdict_agent(instruction: str) -> Agent:
    return Agent(
        model=DEFAULT_MODEL,
        name="verdict_agent",
        description="Compares a claim against verified primary and secondary sources to rule on fidelity.",
        instruction=instruction,
        output_schema=VerdictOutput,
    )


async def judge_statement(
    statement: CheckableStatement,
    verified_timeline: list[VerificationResult],
    trace_brief: str,
) -> VerdictOutput:
    """Rule on `statement` given verified chronological sources and TinyResearch's brief."""
    if not verified_timeline:
        return VerdictOutput(
            verdict="no_original_source",
            change_flags=[
                ChangeFlag(
                    flag_type="no_original_source",
                    detail="No source passed live-link, exact-quote, and chronological checks.",
                )
            ],
            explanation="No original source could be verified for this statement after plain-Python checks.",
        )

    instruction, prompt_client = resolve_prompt(LANGFUSE_PROMPT_NAME, DEFAULT_VERDICT_INSTRUCTION)
    attach_prompt_metadata(LANGFUSE_PROMPT_NAME, prompt_client, model=DEFAULT_MODEL)
    payload = {
        "statement": statement.text,
        "trace_brief": trace_brief,
        "verified_timeline": [item.model_dump() for item in verified_timeline],
    }
    return await run_structured_agent(
        agent=_build_verdict_agent(instruction),
        prompt=f"Evaluate fidelity against the verified timeline:\n\n{json.dumps(payload, indent=2)}",
        response_model=VerdictOutput,
    )
