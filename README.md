# Reality Check Engine (`tiny-fish`)

> **Live Demo:** https://tiny-fish-blond.vercel.app/  
> **Demo Video:** [demo/reality-check-engine-demo.mp4](demo/reality-check-engine-demo.mp4)

Trace any claim back to its earliest primary source using **Google ADK (Gemini)**, **TinyFish** (`datasets`, `research`, `fetch`), deterministic plain-Python verification, **Langfuse**, and a **FastAPI + Vanilla JS** Timeline UI.

---

## Pipeline (6 Steps)

1. **01 Split** (`split_agent.py`): Gemini ADK agent splits a claim into atomic checkable statements.
2. **02 Ledger** (`ledger.py`): TinySet (`client.datasets`) builds a repeat ledger (`publisher`, `published_date`, `exact_wording`, `url`).
3. **03 Trace** (`tracer.py`): TinyResearch (`client.research`) traces citations to the earliest primary source.
4. **04 Verify** (`verify.py`): Plain-Python checks verify live links, word-for-word quotes, and chronological dates; failed sources are dropped.
5. **05 Verdict** (`verdict_agent.py`): Gemini ADK agent rules `matches`, `rounded`, `changed`, `misquoted`, or `no_original_source`.
6. **06 Show** (`app.py`, `static/`, `observability.py`): Interactive Timeline UI with change flags, SSE live step updates, and optional Langfuse tracing.

---

## Quick Start by Device & Environment

### Option 1: Any Phone, Tablet, or Browser (Zero Setup)
Open the live deployment directly from any device with internet access:
- **https://tiny-fish-blond.vercel.app/**

---

### Option 2: Windows (PowerShell)

**Prerequisites:** Python `3.14+`, Git, and [`uv`](https://docs.astral.sh/uv/getting-started/installation/).

1. Clone the repository and open the folder:
   ```powershell
   git clone https://github.com/satyamnaikpro/tiny-fish.git
   cd tiny-fish
   ```
2. Install `uv` if not already installed:
   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```
3. Copy `.env.example` to `.env` and add your API keys:
   ```powershell
   Copy-Item .env.example .env
   ```
   Required keys in `.env`:
   - `TINYFISH_API_KEY`
   - `GOOGLE_API_KEY` (or `GEMINI_API_KEY`)
   - Optional: `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`
4. Install dependencies and start the server:
   ```powershell
   uv sync
   uv run tiny-fish
   ```
5. Open **http://127.0.0.1:8000** in your browser.

---

### Option 3: macOS & Linux (Bash / Zsh)

**Prerequisites:** Python `3.14+`, Git, and `curl`.

1. Clone the repository:
   ```bash
   git clone https://github.com/satyamnaikpro/tiny-fish.git
   cd tiny-fish
   ```
2. Install `uv` if not already installed:
   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```
3. Create `.env` from the template and fill in your API keys:
   ```bash
   cp .env.example .env
   ```
4. Install dependencies and launch the server:
   ```bash
   uv sync
   uv run tiny-fish
   ```
5. Open **http://127.0.0.1:8000** in your browser.

---

### Option 4: Test from a Phone, Tablet, or Another Computer on the Same Wi-Fi (LAN)

By default, `uv run tiny-fish` binds to `127.0.0.1` (localhost only). To access your local server from a mobile phone, iPad, or second laptop on the same network:

1. Start Uvicorn bound to all network interfaces (`0.0.0.0`):
   ```bash
   uv run uvicorn tiny_fish.app:app --host 0.0.0.0 --port 8000
   ```
2. Find your host machine's local IP address:
   - **Windows (PowerShell):** `ipconfig` (look for `IPv4 Address`, e.g., `192.168.1.42`)
   - **macOS:** `ipconfig getifaddr en0`
   - **Linux:** `hostname -I`
3. On your phone/tablet/other device (connected to the same Wi-Fi), open:
   ```text
   http://<YOUR_LOCAL_IP>:8000
   ```
4. **Firewall tip:** If the page does not load on the second device, allow TCP port `8000` through Windows Defender Firewall / macOS Firewall for private/local networks.

---

### Option 5: Standard Python `venv` + `pip` (Without `uv`)

If you prefer not to install `uv` (e.g., restricted environments, CI, or containers):

```bash
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# macOS/Linux:        source .venv/bin/activate
pip install --upgrade pip
pip install -e .
uvicorn tiny_fish.app:app --host 127.0.0.1 --port 8000 --reload
```

---

## API Endpoints

- `GET /` — Serves the interactive Timeline UI.
- `GET /api/health` — Reports configured key status (`tinyfish`, `google_gemini`, `langfuse`).
- `POST /api/check` — Runs the full 6-step pipeline and returns JSON (`RealityCheckResponse`).
- `POST /api/check/stream` — Streams live Server-Sent Events (`progress`, `result`, `error`) as each pipeline step completes.

---

## Tests

Run the unit test suite:

```powershell
# Using uv
uv run python -m unittest discover -s tests -v

# Or using the active virtual environment directly (useful if the dev server is already running)
.venv/Scripts/python.exe -m unittest discover -s tests -v
```

---

## Deploy to Vercel

This repository is configured for Vercel's Python + FastAPI Fluid Compute runtime (`[tool.vercel]` entrypoint in `pyproject.toml`, `maxDuration: 300` in `vercel.json`, and `.vercelignore` excluding `demo/` and `tests/` from the serverless bundle):

1. Push `main` to GitHub (`git push origin main`).
2. Import the `tiny-fish` repository at **https://vercel.com/new** (or run `npx vercel --prod`).
3. Add these Environment Variables in **Vercel Project Settings → Environment Variables**:
   - `TINYFISH_API_KEY`
   - `GOOGLE_API_KEY`
   - Optional (for tracing & prompt evals): `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`

---

## Langfuse Prompt Evaluation Setup

When `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are configured:

1. **Managed Prompts (Optional):** Create text prompts in Langfuse **Prompts** named:
   - `reality-check-split` (Step 01 Split instruction)
   - `reality-check-verdict` (Step 05 Verdict instruction)
   The app fetches the `production` label with a 60s cache and safely falls back to the built-in instructions if not created yet.
2. **Automatic Trace Scores:** Every run logs deterministic verification metrics (`statements_extracted`, `sources_verified_count`, `verification_pass_rate`, `has_verified_source`, and `primary_verdict`).
3. **UI Feedback (`POST /api/feedback`):** When Langfuse is active, each result displays **Helpful / Inaccurate** buttons to record `user_feedback` (`1` / `0`) directly on the trace.
