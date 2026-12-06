"""Reality Check Engine package."""

from __future__ import annotations


def main() -> None:
    """Start the Reality Check Engine FastAPI + Timeline UI server."""
    import uvicorn

    uvicorn.run("tiny_fish.app:app", host="127.0.0.1", port=8000, reload=True)
