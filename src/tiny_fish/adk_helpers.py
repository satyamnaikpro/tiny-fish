"""Shared Google ADK runner helper for structured Gemini agent calls."""

from __future__ import annotations

import json
import re
from typing import TypeVar

from google.adk.agents import Agent
from google.adk.runners import InMemoryRunner
from google.genai import types
from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)

DEFAULT_MODEL = "gemini-3.5-flash-lite"


def _extract_json_text(raw: str) -> str:
    """Strip optional markdown code fences around JSON responses."""
    cleaned = raw.strip()
    fenced = re.match(r"^```(?:json)?\s*\n?(.*?)\n?```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    return fenced.group(1).strip() if fenced else cleaned


async def run_structured_agent(
    *,
    agent: Agent,
    prompt: str,
    response_model: type[T],
    app_name: str = "reality_check_engine",
) -> T:
    """Execute an ADK Agent once and parse its final response into `response_model`."""
    runner = InMemoryRunner(agent=agent, app_name=app_name)
    session = await runner.session_service.create_session(app_name=app_name, user_id="pipeline")
    message = types.Content(role="user", parts=[types.Part(text=prompt)])

    final_text = ""
    async for event in runner.run_async(user_id="pipeline", session_id=session.id, new_message=message):
        if event.is_final_response() and event.content and event.content.parts:
            parts_text = [p.text for p in event.content.parts if getattr(p, "text", None)]
            if parts_text:
                final_text = "\n".join(parts_text)

    if not final_text:
        raise RuntimeError(f"Agent {agent.name!r} returned an empty response")

    parsed_json = json.loads(_extract_json_text(final_text))
    return response_model.model_validate(parsed_json)
