const API_BASE = "/api/v1";

const state = {
  token: null,
  user: null,
  users: [],
  messages: [],
};

function authHeaders(extra = {}) {
  const h = { ...extra };
  if (state.token) h["Authorization"] = `Bearer ${state.token}`;
  return h;
}

async function apiFetch(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: authHeaders(options.headers || {}),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.message || data.detail || `HTTP ${res.status}`);
  }
  return data;
}

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function showStatus(msg, isError = false) {
  const bar = document.getElementById("chat-status-bar");
  bar.textContent = msg;
  bar.className = `status-bar${isError ? " error" : ""}`;
  bar.classList.remove("hidden");
}

function hideStatus() {
  document.getElementById("chat-status-bar").classList.add("hidden");
}

async function checkHealth() {
  const pill = document.getElementById("health-pill");
  try {
    const h = await apiFetch("/health");
    pill.textContent = `API: ${h.status.toUpperCase()}`;
    pill.className = "pill ok";
  } catch (err) {
    pill.textContent = "API: DEGRADED";
    pill.className = "pill bad";
  }
}

async function loadDemoUsers() {
  const data = await apiFetch("/auth/demo-users");
  state.users = data.users;
  const sel = document.getElementById("user-select");
  sel.innerHTML = state.users
    .map((u) => `<option value="${escapeHtml(u.user_id)}">${escapeHtml(u.company)} | ${escapeHtml(u.role)} | ${escapeHtml(u.department)} — ${escapeHtml(u.name)}</option>`)
    .join("");
}

async function signIn() {
  const userId = document.getElementById("user-select").value;
  if (!userId) return;
  try {
    const data = await apiFetch("/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_id: userId }),
    });
    state.token = data.access_token;
    state.user = data.user;
    state.messages = [];

    document.getElementById("user-badge").classList.remove("hidden");
    document.getElementById("badge-name").textContent = `${state.user.name} (${state.user.user_id})`;
    document.getElementById("badge-meta").textContent = `${state.user.company} • ${state.user.department} • ${state.user.role}`;

    const uploadPanel = document.getElementById("doc-upload-panel");
    const manageDocsButton = document.getElementById("manage-docs-btn");
    if (state.user.role === "Department Admin") {
      uploadPanel.classList.remove("hidden");
      manageDocsButton.classList.remove("hidden");
    } else {
      uploadPanel.classList.add("hidden");
      manageDocsButton.classList.add("hidden");
    }
    renderMessages();
    hideStatus();
  } catch (err) {
    showStatus(`Sign-in error: ${err.message}`, true);
  }
}

function renderMessages() {
  const box = document.getElementById("chat-messages");
  if (!state.messages.length) {
    box.innerHTML = `<div class="empty-state">${state.user ? "Ask a question about Northwind policies or procedures." : "Sign in first to begin chatting."}</div>`;
    return;
  }
  box.innerHTML = state.messages
    .map((m, idx) => {
      if (m.role === "user") {
        return `<div class="msg user">${escapeHtml(m.content)}</div>`;
      }
      const clsPrefix = m.status.split(" ")[0];
      const citesHtml = (m.citations || [])
        .map(
          (c, cIdx) =>
            `<button type="button" class="cite-chip" data-msg="${idx}" data-cite="${cIdx}">${escapeHtml(c.title)} • ${escapeHtml(c.section)} (${escapeHtml(c.version)})</button>`
        )
        .join("");
      const pollBtn =
        m.status === "Pending review"
          ? `<button type="button" class="btn ghost sm check-review-btn" data-req="${escapeHtml(m.request_id)}" data-idx="${idx}">Check Review Status</button>`
          : "";
      return `
        <div class="msg assistant">
          <div>${escapeHtml(m.content)}</div>
          ${citesHtml ? `<div class="citations-row">${citesHtml}</div>` : ""}
          <div class="msg-meta">
            <span class="status-chip status-${escapeHtml(clsPrefix)}">${escapeHtml(m.status)}</span>
            <span>ID: ${escapeHtml(m.request_id)}</span>
            <span>Prompt: ${escapeHtml(m.prompt_version)}</span>
            <span>${escapeHtml(m.latency_ms)} ms</span>
            ${pollBtn}
          </div>
          <div class="feedback-row">
            <button type="button" class="btn ghost sm fb-btn" data-req="${escapeHtml(m.request_id)}" data-rating="helpful" data-idx="${idx}">👍 Helpful</button>
            <button type="button" class="btn ghost sm fb-btn" data-req="${escapeHtml(m.request_id)}" data-rating="not_helpful" data-idx="${idx}">👎 Not helpful</button>
            <input type="text" placeholder="Optional comment..." id="fb-cmt-${idx}" />
            <span id="fb-ack-${idx}" class="muted"></span>
          </div>
        </div>
      `;
    })
    .join("");

  box.querySelectorAll(".cite-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const m = state.messages[Number(btn.dataset.msg)];
      const c = m.citations[Number(btn.dataset.cite)];
      openCitationModal(c);
    });
  });

  box.querySelectorAll(".fb-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const idx = btn.dataset.idx;
      const comment = document.getElementById(`fb-cmt-${idx}`).value;
      const ack = document.getElementById(`fb-ack-${idx}`);
      try {
        await apiFetch("/feedback", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            request_id: btn.dataset.req,
            rating: btn.dataset.rating,
            comment: comment || null,
          }),
        });
        ack.textContent = "Feedback saved";
      } catch (err) {
        ack.textContent = err.message;
      }
    });
  });

  box.querySelectorAll(".check-review-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const idx = Number(btn.dataset.idx);
      try {
        const conv = await apiFetch(`/conversations/${btn.dataset.req}`);
        state.messages[idx].status = conv.status;
        state.messages[idx].content = conv.answer;
        renderMessages();
      } catch (err) {
        showStatus(err.message, true);
      }
    });
  });

  box.scrollTop = box.scrollHeight;
}

function openCitationModal(cite) {
  document.getElementById("modal-title").textContent = `${cite.title} (${cite.version})`;
  document.getElementById("modal-body").innerHTML = `
    <p><strong>Document ID:</strong> ${escapeHtml(cite.doc_id)}</p>
    <p><strong>Section:</strong> ${escapeHtml(cite.section)}</p>
    <p><strong>Chunk ID:</strong> ${escapeHtml(cite.chunk_id)} | <strong>Similarity Score:</strong> ${escapeHtml(cite.score)}</p>
    <pre>${escapeHtml(cite.excerpt)}</pre>
  `;
  document.getElementById("citation-modal").classList.remove("hidden");
}

async function sendChat(e) {
  e.preventDefault();
  if (!state.token) {
    showStatus("Please sign in first.", true);
    return;
  }
  const input = document.getElementById("chat-input");
  const q = input.value.trim();
  if (!q) return;

  input.value = "";
  state.messages.push({ role: "user", content: q });
  renderMessages();
  showStatus("Running LangGraph classification, filtered vector search, and validation...");

  try {
    const res = await apiFetch("/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: q }),
    });
    hideStatus();
    state.messages.push({
      role: "assistant",
      content: res.answer,
      status: res.status,
      request_id: res.request_id,
      citations: res.citations,
      prompt_version: res.prompt_version,
      model: res.model,
      latency_ms: res.latency_ms,
    });
    renderMessages();
  } catch (err) {
    showStatus(`Error: ${err.message}`, true);
  }
}

async function loadDocuments() {
  if (!state.token) return;
  const tbody = document.getElementById("docs-tbody");
  try {
    const data = await apiFetch("/documents");
    tbody.innerHTML = data.documents
      .map(
        (d) => `
      <tr>
        <td>${escapeHtml(d.doc_id)}</td>
        <td>${escapeHtml(d.title)}</td>
        <td>${escapeHtml(d.department)}</td>
        <td>${escapeHtml(d.access_level)}</td>
        <td>${escapeHtml(d.version)}</td>
        <td>${escapeHtml(d.format)}</td>
        <td>${escapeHtml(d.chunk_count)}</td>
        <td>${
          state.user.role === "Department Admin" && state.user.department === d.department
            ? `<button class="btn danger sm del-doc-btn" data-id="${escapeHtml(d.doc_id)}">Delete</button>`
            : `<span class="muted">Read-only</span>`
        }</td>
      </tr>`
      )
      .join("");
    tbody.querySelectorAll(".del-doc-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        await apiFetch(`/documents/${b.dataset.id}`, { method: "DELETE" });
        loadDocuments();
      });
    });
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="8">${escapeHtml(err.message)}</td></tr>`;
  }
}

async function uploadDocument(e) {
  e.preventDefault();
  if (!state.token) return;
  const msg = document.getElementById("doc-upload-msg");
  const fd = new FormData();
  fd.append("title", document.getElementById("doc-title").value);
  fd.append("department", state.user.department);
  fd.append("access_level", document.getElementById("doc-access").value);
  fd.append("version", document.getElementById("doc-version").value);
  fd.append("file", document.getElementById("doc-file").files[0]);

  try {
    const res = await apiFetch("/documents", { method: "POST", body: fd });
    msg.textContent = `${res.message} (${res.chunks_indexed} chunks)`;
    e.target.reset();
    loadDocuments();
  } catch (err) {
    msg.textContent = `Upload failed: ${err.message}`;
  }
}

async function loadReviews() {
  if (!state.token) return;
  const box = document.getElementById("reviews-list");
  try {
    const data = await apiFetch("/reviews");
    if (!data.reviews.length) {
      box.innerHTML = `<div class="card muted">No items in review queue.</div>`;
      return;
    }
    box.innerHTML = data.reviews
      .map(
        (r) => `
      <div class="card">
        <div><strong>${escapeHtml(r.review_id)}</strong> • <span class="status-chip status-${r.decision === "Pending" ? "Pending" : "Answered"}">${escapeHtml(r.decision)}</span></div>
        <p><strong>Question:</strong> ${escapeHtml(r.question)}</p>
        <p class="muted"><strong>Reason:</strong> ${escapeHtml(r.reason)}</p>
        <p><strong>Draft:</strong> ${escapeHtml(r.draft_answer)}</p>
        ${
          r.decision === "Pending" && state.user.role === "Reviewer"
            ? `<textarea id="rev-edit-${escapeHtml(r.review_id)}">${escapeHtml(r.draft_answer)}</textarea>
               <div class="feedback-row">
                 <button class="btn primary sm rev-act" data-id="${escapeHtml(r.review_id)}" data-dec="Approved">Approve</button>
                 <button class="btn ghost sm rev-act" data-id="${escapeHtml(r.review_id)}" data-dec="Edited">Approve Edited</button>
                 <button class="btn danger sm rev-act" data-id="${escapeHtml(r.review_id)}" data-dec="Rejected">Reject</button>
               </div>`
            : `<p class="muted">Final Answer: ${escapeHtml(r.final_answer || "N/A")}</p>`
        }
      </div>`
      )
      .join("");
    box.querySelectorAll(".rev-act").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.id;
        const dec = btn.dataset.dec;
        const edited = document.getElementById(`rev-edit-${id}`)?.value || null;
        await apiFetch(`/reviews/${id}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ decision: dec, edited_answer: dec === "Edited" ? edited : null }),
        });
        loadReviews();
      });
    });
  } catch (err) {
    box.innerHTML = `<div class="card muted">${escapeHtml(err.message)}</div>`;
  }
}

async function loadMonitoringAndAudit() {
  if (!state.token) return;
  const kpi = document.getElementById("kpi-grid");
  const fbList = document.getElementById("neg-feedback-list");
  const tracesTbody = document.getElementById("traces-tbody");
  const auditTbody = document.getElementById("audit-tbody");

  try {
    const m = await apiFetch("/monitoring");
    kpi.innerHTML = [
      ["Request Volume", m.request_volume],
      ["P95 Latency", `${m.p95_latency_ms} ms`],
      ["Avg Cost / Answer", `$${m.avg_cost_per_answer_usd.toFixed(6)}`],
      ["Error Rate", `${(m.error_rate * 100).toFixed(1)}%`],
      ["Low-Conf Retrievals", m.low_confidence_retrievals],
      ["Review Queue Size", m.review_queue_size],
      ["Helpful Feedback", `${(m.feedback_helpful_ratio * 100).toFixed(1)}%`],
      ["Blocked Attacks", m.blocked_attacks],
    ]
      .map(([lbl, val]) => `<div class="kpi-card"><div class="kpi-label">${lbl}</div><div class="kpi-val">${val}</div></div>`)
      .join("");

    fbList.innerHTML = m.negative_feedback_followups.length
      ? m.negative_feedback_followups
          .map(
            (f) => `<div class="card"><strong>${escapeHtml(f.target_request_id)}</strong> (${escapeHtml(f.user_id)}) — ${escapeHtml(f.comment)}<div class="muted">Q: ${escapeHtml(f.question)}</div></div>`
          )
          .join("")
      : `<div class="muted">No negative feedback comments awaiting follow-up.</div>`;

    tracesTbody.innerHTML = m.recent_traces
      .map(
        (t) => `<tr><td>${escapeHtml(t.request_id)}</td><td>${escapeHtml(t.user_id)}</td><td>${escapeHtml(t.question_category)}</td><td>${escapeHtml(t.max_score)}</td><td>${escapeHtml(t.prompt_version)}</td><td>${escapeHtml(t.tokens_used)}</td><td>${escapeHtml(t.latency_ms)}</td><td>${t.routed_to_review ? "Yes" : "No"}</td></tr>`
      )
      .join("");
  } catch (err) {
    kpi.innerHTML = `<div class="card muted">${escapeHtml(err.message)}</div>`;
  }

  try {
    const a = await apiFetch("/audit?limit=40");
    auditTbody.innerHTML = a.events
      .map(
        (e) => `<tr><td>${escapeHtml(e.timestamp)}</td><td>${escapeHtml(e.user_id)} (${escapeHtml(e.role)})</td><td>${escapeHtml(e.action)}</td><td>${escapeHtml(e.target)}</td><td>${escapeHtml(e.request_id)}</td><td>${escapeHtml(e.reason || "")}</td></tr>`
      )
      .join("");
  } catch (err) {
    auditTbody.innerHTML = `<tr><td colspan="6">${escapeHtml(err.message)}</td></tr>`;
  }
}

function activateTab(tab) {
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tab);
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => panel.classList.remove("active"));
  document.getElementById(`tab-${tab}`).classList.add("active");
  if (tab === "documents") loadDocuments();
  if (tab === "reviews") loadReviews();
  if (tab === "monitoring") loadMonitoringAndAudit();
}

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => activateTab(btn.dataset.tab));
});

document.getElementById("login-btn").addEventListener("click", signIn);
document.getElementById("chat-form").addEventListener("submit", sendChat);
document.getElementById("manage-docs-btn").addEventListener("click", () => activateTab("documents"));
document.getElementById("clear-chat-btn").addEventListener("click", () => {
  state.messages = [];
  renderMessages();
});
document.getElementById("refresh-docs-btn").addEventListener("click", loadDocuments);
document.getElementById("doc-upload-form").addEventListener("submit", uploadDocument);
document.getElementById("refresh-reviews-btn").addEventListener("click", loadReviews);
document.getElementById("refresh-mon-btn").addEventListener("click", loadMonitoringAndAudit);
document.getElementById("modal-close").addEventListener("click", () => {
  document.getElementById("citation-modal").classList.add("hidden");
});

checkHealth();
loadDemoUsers().catch(() => {});
