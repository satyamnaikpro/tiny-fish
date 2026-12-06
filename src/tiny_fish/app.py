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

from .models import CheckRequest, RealityCheckResponse
from .observability import init_observability, is_langfuse_enabled
from .pipeline import run_reality_check

load_dotenv()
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
        "keys": {
            "tinyfish": bool(os.getenv("TINYFISH_API_KEY")),
            "google_gemini": bool(os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")),
            "langfuse": is_langfuse_enabled(),
        },
    }


@app.post("/api/check", response_model=RealityCheckResponse)
async def check_claim(payload: CheckRequest) -> RealityCheckResponse:
    """Run the full 6-step Reality Check pipeline and return the Timeline payload."""
    if not os.getenv("TINYFISH_API_KEY"):
        raise HTTPException(status_code=400, detail="TINYFISH_API_KEY is missing from environment/.env")
    if not (os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")):
        raise HTTPException(status_code=400, detail="GOOGLE_API_KEY is missing from environment/.env")
    return await run_reality_check(payload.claim)


@app.post("/api/check/stream")
async def check_claim_stream(payload: CheckRequest) -> StreamingResponse:
    """Stream live 6-step pipeline progress events followed by the final timeline payload."""
    if not os.getenv("TINYFISH_API_KEY") or not (os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")):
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
            await queue.put(_sse_frame("error", {"message": str(exc)}))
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
