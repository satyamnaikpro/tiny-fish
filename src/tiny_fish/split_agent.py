"""Step 01 (Split): Gemini ADK agent that breaks a claim into checkable statements."""

from __future__ import annotations

from google.adk.agents import Agent
from pydantic import BaseModel, Field

from .adk_helpers import DEFAULT_MODEL, run_structured_agent
from .models import CheckableStatement


class SplitOutput(BaseModel):
    """Structured output returned by the Split agent."""

    statements: list[CheckableStatement] = Field(default_factory=list)


_split_agent = Agent(
    model=DEFAULT_MODEL,
    name="claim_split_agent",
    description="Splits a user claim into atomic, independently checkable factual statements.",
    instruction=(
        "You split an input claim into atomic, verifiable factual statements. "
        "Keep exact numbers, dates, names, and quoted wording intact—never round or paraphrase figures. "
        "Return 1 to 5 statements with sequential IDs ('stmt-1', 'stmt-2', ...). "
        "Exclude pure opinions or rhetorical filler."
    ),
    output_schema=SplitOutput,
)


async def split_claim(claim: str) -> list[CheckableStatement]:
    """Split `claim` into atomic checkable statements using Google ADK."""
    cleaned = claim.strip()
    if not cleaned:
        return []
    result = await run_structured_agent(
        agent=_split_agent,
        prompt=f"Split the following claim into atomic checkable factual statements:\n\n{cleaned}",
        response_model=SplitOutput,
    )
    return result.statements
