"""FastAPI backend for the Reality Check Engine Timeline UI."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .models import CheckRequest, FeedbackRequest, RealityCheckResponse
from .observability import init_observability, is_langfuse_enabled, record_user_feedback
from .pipeline import run_reality_check

load_dotenv()


_PLACEHOLDER_PREFIXES = ("your-", "sk-tinyfish-your-", "pk-lf-...", "sk-lf-...")


def _clean_env_value(raw: str | None) -> str:
    """Strip whitespace and accidental surrounding quotes from env var values."""
    if not raw:
        return ""
    cleaned = raw.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    if cleaned.lower().startswith(_PLACEHOLDER_PREFIXES):
        return ""
    return cleaned


def normalize_api_keys() -> dict[str, bool]:
    """Normalize API key env vars in-place and report availability."""
    tinyfish_key = _clean_env_value(os.getenv("TINYFISH_API_KEY"))
    if tinyfish_key:
        os.environ["TINYFISH_API_KEY"] = tinyfish_key
    else:
        os.environ.pop("TINYFISH_API_KEY", None)

    google_key = _clean_env_value(os.getenv("GOOGLE_API_KEY"))
    gemini_key = _clean_env_value(os.getenv("GEMINI_API_KEY"))
    resolved_gemini = google_key or gemini_key
    if resolved_gemini:
        os.environ["GOOGLE_API_KEY"] = resolved_gemini
        if gemini_key:
            os.environ["GEMINI_API_KEY"] = gemini_key
        else:
            os.environ.pop("GEMINI_API_KEY", None)
    else:
        os.environ.pop("GOOGLE_API_KEY", None)
        os.environ.pop("GEMINI_API_KEY", None)

    langfuse_pub = _clean_env_value(os.getenv("LANGFUSE_PUBLIC_KEY"))
    langfuse_sec = _clean_env_value(os.getenv("LANGFUSE_SECRET_KEY"))
    langfuse_url = _clean_env_value(os.getenv("LANGFUSE_BASE_URL")) or _clean_env_value(os.getenv("LANGFUSE_HOST"))
    for key_name, val in (
        ("LANGFUSE_PUBLIC_KEY", langfuse_pub),
        ("LANGFUSE_SECRET_KEY", langfuse_sec),
        ("LANGFUSE_BASE_URL", langfuse_url),
    ):
        if val:
            os.environ[key_name] = val
        else:
            os.environ.pop(key_name, None)

    return {
        "tinyfish": bool(tinyfish_key),
        "google_gemini": bool(resolved_gemini),
        "langfuse": is_langfuse_enabled(),
    }


def _format_pipeline_error(exc: Exception) -> str:
    msg = str(exc)
    if "API_KEY_INVALID" in msg or "API key not valid" in msg:
        return (
            "Google Gemini rejected GOOGLE_API_KEY (API_KEY_INVALID). "
            "Verify GOOGLE_API_KEY in Vercel Environment Variables (no quotes/spaces, enabled for Preview & Production) "
            "and remove any HTTP-referrer or IP restrictions on the key, then redeploy."
        )
    return msg


normalize_api_keys()
init_observability()

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(title="Reality Check Engine", version="0.1.0")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def _sse_frame(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@app.get("/")
def serve_index() -> FileResponse:
    """Serve the Step 06 Timeline UI."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health() -> dict[str, object]:
    """Report which pipeline credentials are currently configured."""
    return {
        "status": "ok",
        "keys": normalize_api_keys(),
    }


@app.post("/api/check", response_model=RealityCheckResponse)
async def check_claim(payload: CheckRequest) -> RealityCheckResponse:
    """Run the full 6-step Reality Check pipeline and return the Timeline payload."""
    keys = normalize_api_keys()
    if not keys["tinyfish"]:
        raise HTTPException(status_code=400, detail="TINYFISH_API_KEY is missing from environment/.env")
    if not keys["google_gemini"]:
        raise HTTPException(status_code=400, detail="GOOGLE_API_KEY is missing from environment/.env")
    try:
        return await run_reality_check(payload.claim)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=_format_pipeline_error(exc)) from exc


@app.post("/api/check/stream")
async def check_claim_stream(payload: CheckRequest) -> StreamingResponse:
    """Stream live 6-step pipeline progress events followed by the final timeline payload."""
    keys = normalize_api_keys()
    if not keys["tinyfish"] or not keys["google_gemini"]:
        raise HTTPException(
            status_code=400,
            detail="Both TINYFISH_API_KEY and GOOGLE_API_KEY are required in .env",
        )

    queue: asyncio.Queue[str | None] = asyncio.Queue()

    async def on_progress(step: int, message: str, data: dict[str, Any] | None = None) -> None:
        await queue.put(_sse_frame("progress", {"step": step, "message": message, "data": data or {}}))

    async def _worker() -> None:
        try:
            result = await run_reality_check(payload.claim, on_progress=on_progress)
            await queue.put(_sse_frame("result", result.model_dump()))
        except Exception as exc:
            await queue.put(_sse_frame("error", {"message": _format_pipeline_error(exc)}))
        finally:
            await queue.put(None)

    async def event_generator() -> AsyncGenerator[str, None]:
        task = asyncio.create_task(_worker())
        try:
            while True:
                frame = await queue.get()
                if frame is None:
                    break
                yield frame
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/feedback")
def submit_feedback(payload: FeedbackRequest) -> dict[str, object]:
    """Record a thumbs-up/down user evaluation score on the given Langfuse trace."""
    normalize_api_keys()
    recorded = record_user_feedback(payload.trace_id, payload.value, payload.comment)
    return {"status": "ok", "recorded": recorded}
