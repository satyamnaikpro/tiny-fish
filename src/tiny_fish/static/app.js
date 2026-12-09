const form = document.getElementById("claim-form");
const input = document.getElementById("claim-input");
const submitBtn = document.getElementById("submit-btn");
const resultsEl = document.getElementById("results");
const pipelineWrap = document.getElementById("pipeline-wrap");
const pipelineBar = document.getElementById("pipeline-bar");
const statusLine = document.getElementById("status-line");
const keyStatusEl = document.getElementById("key-status");

async function loadHealth() {
  try {
    const res = await fetch("/api/health");
    const data = await res.json();
    const keys = data.keys || {};
    keyStatusEl.innerHTML = [
      pill("TinyFish", keys.tinyfish),
      pill("Gemini", keys.google_gemini),
      pill("Langfuse", keys.langfuse),
    ].join("");
  } catch {
    keyStatusEl.textContent = "Backend unreachable";
  }
}

function pill(label, ok) {
  return `<span class="key-pill ${ok ? "ok" : ""}">${label}: ${ok ? "ready" : "missing"}</span>`;
}

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function setPipelineStep(currentStep, message) {
  pipelineWrap.classList.remove("hidden");
  statusLine.textContent = message || "";
  pipelineBar.querySelectorAll(".step").forEach((el) => {
    const n = Number(el.dataset.step);
    el.classList.remove("active", "done");
    if (n < currentStep) {
      el.classList.add("done");
    } else if (n === currentStep) {
      el.classList.add("active");
    }
  });
}

function finishPipelineBar() {
  pipelineWrap.classList.remove("hidden");
  pipelineBar.querySelectorAll(".step").forEach((el) => {
    el.classList.remove("active");
    el.classList.add("done");
  });
  statusLine.textContent = "Pipeline complete.";
}

function renderReport(data) {
  finishPipelineBar();

  if (!data.statements || data.statements.length === 0) {
    resultsEl.innerHTML = `<div class="statement-card">No checkable statements extracted.</div>`;
    return;
  }

  const traceHeader = data.trace_id
    ? `<div class="trace-bar">
        <div class="trace-pill">Langfuse Trace ID: <code>${escapeHtml(data.trace_id)}</code></div>
        <div class="feedback-controls" data-trace-id="${escapeHtml(data.trace_id)}">
          <span class="feedback-label">Eval:</span>
          <button type="button" class="feedback-btn" data-score="1">Helpful</button>
          <button type="button" class="feedback-btn" data-score="0">Inaccurate</button>
          <span class="feedback-status"></span>
        </div>
      </div>`
    : "";

  resultsEl.innerHTML =
    traceHeader +
    data.statements
      .map((item) => {
        const bestArticle = item.verified_timeline[0];
        const hops = bestArticle
          ? `
          <div class="hop">
            <div class="hop-meta">
              <strong>Verified Source · ${escapeHtml(bestArticle.publisher || "Source")} (${escapeHtml(bestArticle.source_quality)})</strong>
              <span>${escapeHtml(bestArticle.published_date || "Reference page")} · ${bestArticle.link_live ? "LIVE" : "DEAD"} · ${bestArticle.quote_found ? "QUOTE VERIFIED" : "UNVERIFIED"} · ${bestArticle.dates_ordered ? "DATE OK" : "DATE OUT OF ORDER"}</span>
            </div>
            <p class="hop-quote">"${escapeHtml(bestArticle.exact_wording)}"</p>
            <a href="${escapeHtml(bestArticle.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(bestArticle.url)}</a>
          </div>
        `
          : `<div class="hop">No verified source article found stating this fact.</div>`;

        const flagsHtml = item.change_flags.length
          ? `<div class="flags-list">${item.change_flags
              .map(
                (f) =>
                  `<div class="flag-item"><span class="tag tag-${escapeHtml(f.flag_type)}">${escapeHtml(f.flag_type.replaceAll("_", " "))}</span> ${escapeHtml(f.detail)}</div>`
              )
              .join("")}</div>`
          : "";

        const ledgerDetails = item.ledger_rows.length
          ? `<details class="stage-details"><summary>02 Ledger — TinySet (${item.ledger_rows.length} pages)</summary><ul class="mini-list">${item.ledger_rows
              .map(
                (r) =>
                  `<li><strong>${escapeHtml(r.publisher)}</strong> (${escapeHtml(r.published_date || "n/d")}): "${escapeHtml(r.exact_wording)}" — <a href="${escapeHtml(r.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(r.url)}</a></li>`
              )
              .join("")}</ul></details>`
          : "";

        const briefDetails = item.trace_brief
          ? `<details class="stage-details"><summary>03 Trace — TinyResearch Cited Brief</summary><p>${escapeHtml(item.trace_brief)}</p></details>`
          : "";

        const droppedDetails = item.dropped_sources.length
          ? `<details class="stage-details"><summary>04 Verify — Dropped Failures (${item.dropped_sources.length})</summary><ul class="mini-list">${item.dropped_sources
              .map(
                (d) =>
                  `<li><strong>${escapeHtml(d.publisher || d.url)}</strong> (${escapeHtml(d.dropped_reason || "failed")}): <a href="${escapeHtml(d.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(d.url)}</a></li>`
              )
              .join("")}</ul></details>`
          : "";

        return `
        <article class="statement-card">
          <div class="statement-head">
            <div>
              <div style="font-size:12px;color:#9e9b93;margin-bottom:4px;">${escapeHtml(data.mode.toUpperCase())} · ${escapeHtml(item.statement.id)}</div>
              <h2>${escapeHtml(item.statement.text)}</h2>
            </div>
            <span class="tag tag-${escapeHtml(item.verdict)}">${escapeHtml(item.verdict.replaceAll("_", " "))}</span>
          </div>
          ${flagsHtml}
          <div class="timeline">${hops}</div>
          <p class="explanation">${escapeHtml(item.explanation)}</p>
          ${ledgerDetails}
          ${briefDetails}
          ${droppedDetails}
        </article>
      `;
      })
      .join("");
}

async function runStream(claim) {
  const res = await fetch("/api/check/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ claim }),
  });

  if (!res.ok) {
    const errBody = await res.json().catch(() => ({}));
    throw new Error(errBody.detail || `HTTP ${res.status}`);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const frames = buffer.split("\n\n");
    buffer = frames.pop() || "";

    for (const frame of frames) {
      const lines = frame.split("\n");
      let eventName = "message";
      let dataStr = "";
      for (const line of lines) {
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        if (line.startsWith("data:")) dataStr += line.slice(5).trim();
      }
      if (!dataStr) continue;
      const payload = JSON.parse(dataStr);

      if (eventName === "progress") {
        setPipelineStep(payload.step, payload.message);
      } else if (eventName === "result") {
        renderReport(payload);
      } else if (eventName === "error") {
        throw new Error(payload.message || "Pipeline error");
      }
    }
  }
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const claim = input.value.trim();
  if (!claim) return;

  submitBtn.disabled = true;
  submitBtn.textContent = "Tracing...";
  resultsEl.innerHTML = "";
  setPipelineStep(1, "Starting 6-step pipeline…");

  try {
    await runStream(claim);
  } catch (err) {
    statusLine.textContent = `Error: ${err.message}`;
    resultsEl.innerHTML = `<div class="statement-card">Error: ${escapeHtml(err.message)}</div>`;
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = "Trace Claim";
  }
});

resultsEl.addEventListener("click", async (e) => {
  const btn = e.target.closest(".feedback-btn");
  if (!btn) return;
  const wrap = btn.closest(".feedback-controls");
  const traceId = wrap?.dataset.traceId;
  if (!traceId) return;

  const value = Number(btn.dataset.score);
  const statusEl = wrap.querySelector(".feedback-status");
  wrap.querySelectorAll(".feedback-btn").forEach((b) => {
    b.disabled = true;
    b.classList.toggle("selected", b === btn);
  });
  if (statusEl) statusEl.textContent = "Saving...";

  try {
    const res = await fetch("/api/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ trace_id: traceId, value }),
    });
    const body = await res.json();
    if (!res.ok) throw new Error(body.detail || `HTTP ${res.status}`);
    if (statusEl) {
      statusEl.textContent = body.recorded ? "Saved to Langfuse" : "Langfuse disabled";
      statusEl.classList.toggle("saved", Boolean(body.recorded));
    }
  } catch (err) {
    if (statusEl) statusEl.textContent = `Error: ${err.message}`;
    wrap.querySelectorAll(".feedback-btn").forEach((b) => {
      b.disabled = false;
    });
  }
});

loadHealth();
