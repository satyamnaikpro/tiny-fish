"""Step 01 (Split): Gemini ADK agent that breaks a claim into checkable statements."""

from __future__ import annotations

from google.adk.agents import Agent
from pydantic import BaseModel, Field

from .adk_helpers import DEFAULT_MODEL, run_structured_agent
from .models import CheckableStatement
from .observability import attach_prompt_metadata, resolve_prompt

LANGFUSE_PROMPT_NAME = "reality-check-split"

DEFAULT_SPLIT_INSTRUCTION = (
    "You split an input claim into atomic, verifiable factual statements. "
    "Keep exact numbers, dates, names, and quoted wording intact—never round or paraphrase figures. "
    "Return 1 to 5 statements with sequential IDs ('stmt-1', 'stmt-2', ...). "
    "Exclude pure opinions or rhetorical filler."
)


class SplitOutput(BaseModel):
    """Structured output returned by the Split agent."""

    statements: list[CheckableStatement] = Field(default_factory=list)


def _build_split_agent(instruction: str) -> Agent:
    return Agent(
        model=DEFAULT_MODEL,
        name="claim_split_agent",
        description="Splits a user claim into atomic, independently checkable factual statements.",
        instruction=instruction,
        output_schema=SplitOutput,
    )


async def split_claim(claim: str) -> list[CheckableStatement]:
    """Split `claim` into atomic checkable statements using Google ADK."""
    cleaned = claim.strip()
    if not cleaned:
        return []
    instruction, prompt_client = resolve_prompt(LANGFUSE_PROMPT_NAME, DEFAULT_SPLIT_INSTRUCTION)
    attach_prompt_metadata(LANGFUSE_PROMPT_NAME, prompt_client, model=DEFAULT_MODEL)
    result = await run_structured_agent(
        agent=_build_split_agent(instruction),
        prompt=f"Split the following claim into atomic checkable factual statements:\n\n{cleaned}",
        response_model=SplitOutput,
    )
    return result.statements
