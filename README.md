# Reality Check Engine (`tiny-fish`)

Trace any claim back to its earliest primary source using **Google ADK (Gemini)**, **TinyFish** (`datasets`, `research`, `fetch`), deterministic plain-Python verification, **Langfuse**, and a **FastAPI + Vanilla JS** Timeline UI.

## Pipeline (6 Steps)
1. **01 Split** (`split_agent.py`): Gemini ADK agent splits a claim into atomic checkable statements.
2. **02 Ledger** (`ledger.py`): TinySet (`client.datasets`) builds a repeat ledger (`publisher`, `published_date`, `exact_wording`, `url`).
3. **03 Trace** (`tracer.py`): TinyResearch (`client.research`) traces citations to the earliest primary source.
4. **04 Verify** (`verify.py`): Plain-Python checks verify live links, word-for-word quotes, and chronological dates; failures are dropped.
5. **05 Verdict** (`verdict_agent.py`): Gemini ADK agent rules `matches`, `rounded`, `changed`, `misquoted`, or `no_original_source`.
6. **06 Show** (`app.py`, `static/`, `observability.py`): Interactive Timeline UI with change flags and optional Langfuse tracing.

## Setup

1. Copy `.env.example` to `.env` and fill in your keys:
   ```powershell
   Copy-Item .env.example .env
   ```
2. Install dependencies with `uv`:
   ```powershell
   uv sync
   ```
3. Run the web server:
   ```powershell
   uv run tiny-fish
   ```
   Open **http://127.0.0.1:8000**.

## Tests

```powershell
uv run python -m unittest discover -s tests -v
```
