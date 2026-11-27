/* Travel Helper — Streaming Concierge, Server-Side Thread Persistence & 3D Globe */

/* ── Server-side thread store (replaces localStorage) ──────────────────────── */
const API_THREADS = "/api/v1/threads";
let threads = [];           // in-memory mirror of server threads
let activeThreadId = null;
let isStreaming = false;
let mapInstance = null;
let markerLayer = null;

/* Fetch all threads from server on boot */
async function loadThreadsFromServer() {
  try {
    const res = await fetch(API_THREADS);
    if (!res.ok) throw new Error("fetch failed");
    const data = await res.json();
    threads = data.threads || [];
  } catch {
    threads = [];
  }
  if (!threads.length) {
    await createThreadOnServer("New Travel Chat");
  }
  activeThreadId = threads[0]?.id || null;
}

async function createThreadOnServer(title = "New Travel Chat") {
  const id = `th_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
  try {
    const res = await fetch(API_THREADS, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id, title, messages: [] }),
    });
    const data = await res.json();
    const t = data.thread;
    threads.unshift(t);
    return t;
  } catch {
    // fallback: add locally
    const t = { id, title, messages: [], created_at: new Date().toISOString(), updated_at: new Date().toISOString() };
    threads.unshift(t);
    return t;
  }
}

async function saveThreadToServer(thread) {
  try {
    await fetch(`${API_THREADS}/${thread.id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: thread.title, messages: thread.messages }),
    });
  } catch { /* non-fatal */ }
}

async function deleteThreadOnServer(threadId) {
  threads = threads.filter((t) => t.id !== threadId);
  try {
    await fetch(`${API_THREADS}/${threadId}`, { method: "DELETE" });
  } catch { /* non-fatal */ }
}

function getActiveThread() {
  let t = threads.find((x) => x.id === activeThreadId);
  if (!t) { t = threads[0]; activeThreadId = t?.id || null; }
  return t;
}

/* ── Helpers ────────────────────────────────────────────────────────────────── */
function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/* Clean Safe Markdown & Table Formatter */
function renderMarkdown(md) {
  const lines = String(md || "").split(/\r?\n/);
  const out = [];
  let inList = false;
  let tableRows = [];

  function flushList() {
    if (inList) { out.push("</ul>"); inList = false; }
  }
  function flushTable() {
    if (!tableRows.length) return;
    const rows = tableRows.filter((r) => !/^\|?[\s:-]+\|[\s|:-]*$/.test(r));
    if (rows.length) {
      let tbl = `<div class="table-wrap"><table>`;
      rows.forEach((raw, idx) => {
        const cells = raw.replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => formatInline(c.trim()));
        const tag = idx === 0 ? "th" : "td";
        tbl += `<tr>${cells.map((c) => `<${tag}>${c}</${tag}>`).join("")}</tr>`;
      });
      tbl += `</table></div>`;
      out.push(tbl);
    }
    tableRows = [];
  }
  function formatInline(s) {
    let t = escapeHtml(s).replace(/\s*--\s*/g, " · ");
    t = t.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, `<a href="$2" target="_blank" rel="noopener">$1</a>`);
    t = t.replace(/&lt;(https?:\/\/[^&;\s]+)&gt;/g, `<a href="$1" target="_blank" rel="noopener">$1</a>`);
    t = t.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    t = t.replace(/`([^`]+)`/g, "<code>$1</code>");
    t = t.replace(/\[(\d+)\]/g, `<span class="cite-badge">$1</span>`);
    return t;
  }

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) { flushList(); flushTable(); continue; }
    if (/^[-*_]{2,}$/.test(line)) { flushList(); flushTable(); out.push(`<div class="md-divider"></div>`); continue; }
    if (line.startsWith("|") && line.includes("|")) { flushList(); tableRows.push(line); continue; }
    flushTable();
    if (line.startsWith("### ")) { flushList(); out.push(`<h4>${formatInline(line.slice(4))}</h4>`); }
    else if (line.startsWith("## ") || line.startsWith("# ")) { flushList(); out.push(`<h3>${formatInline(line.replace(/^#+\s*/, ""))}</h3>`); }
    else if (/^[-*•]\s+/.test(line) || /^\d+\.\s+/.test(line)) {
      if (!inList) { out.push("<ul>"); inList = true; }
      out.push(`<li>${formatInline(line.replace(/^([-*•]|\d+\.)\s+/, ""))}</li>`);
    } else { flushList(); out.push(`<p>${formatInline(line)}</p>`); }
  }
  flushList(); flushTable();
  return out.join("");
}

/* ── 3D Interactive Dotted Globe ─────────────────────────────────────────────── */
function initInteractive3DGlobe() {
  const canvas = document.getElementById("globe-canvas");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const W = canvas.width, H = canvas.height, R = 92;
  const pts = [];
  for (let lat = -75; lat <= 75; lat += 15) {
    const rLat = (lat * Math.PI) / 180;
    const stepLon = Math.max(15, Math.round(15 / Math.max(0.25, Math.cos(rLat))));
    for (let lon = -180; lon < 180; lon += stepLon)
      pts.push({ lat: rLat, lon: (lon * Math.PI) / 180, hub: false });
  }
  const hubs = [
    { name: "Dhaka",      lat: 23.81, lon: 90.41, color: "#ED835E" },
    { name: "Bandarban",  lat: 22.19, lon: 92.21, color: "#f5b040" },
    { name: "Sylhet",     lat: 24.89, lon: 91.87, color: "#58C4EF" },
    { name: "Sundarbans", lat: 21.95, lon: 89.18, color: "#58C4EF" },
    { name: "Bangkok",    lat: 13.75, lon: 100.5,  color: "#f5b040" },
    { name: "Tokyo",      lat: 35.67, lon: 139.65, color: "#EDE5D4" },
    { name: "Paris",      lat: 48.85, lon: 2.35,   color: "#f5b040" },
  ];
  hubs.forEach((h) => pts.push({ lat: (h.lat * Math.PI) / 180, lon: (h.lon * Math.PI) / 180, hub: true, color: h.color, name: h.name }));

  let rotY = -1.55, rotX = 0.35, dragging = false, lastX = 0, lastY = 0;
  canvas.addEventListener("pointerdown", (e) => { dragging = true; lastX = e.clientX; lastY = e.clientY; });
  window.addEventListener("pointerup", () => (dragging = false));
  window.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    rotY += (e.clientX - lastX) * 0.008;
    rotX = Math.max(-1.1, Math.min(1.1, rotX + (e.clientY - lastY) * 0.008));
    lastX = e.clientX; lastY = e.clientY;
  });

  function draw() {
    ctx.clearRect(0, 0, W, H);
    if (!dragging) rotY += 0.004;
    const grad = ctx.createRadialGradient(W / 2 - 20, H / 2 - 20, 12, W / 2, H / 2, R + 16);
    grad.addColorStop(0, "rgba(245,176,64,0.22)");
    grad.addColorStop(0.55, "rgba(37,31,26,0.6)");
    grad.addColorStop(1, "rgba(13,10,7,0)");
    ctx.fillStyle = grad;
    ctx.beginPath(); ctx.arc(W / 2, H / 2, R + 14, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = "rgba(245,176,64,0.28)"; ctx.lineWidth = 1.1;
    ctx.beginPath(); ctx.arc(W / 2, H / 2, R, 0, Math.PI * 2); ctx.stroke();

    const projected = pts.map((p) => {
      const cosLat = Math.cos(p.lat);
      const x0 = R * cosLat * Math.cos(p.lon + rotY);
      const y0 = R * Math.sin(p.lat);
      const z0 = R * cosLat * Math.sin(p.lon + rotY);
      const y1 = y0 * Math.cos(rotX) - z0 * Math.sin(rotX);
      const z1 = y0 * Math.sin(rotX) + z0 * Math.cos(rotX);
      return { ...p, x: W / 2 + x0, y: H / 2 - y1, z: z1 };
    });
    projected.sort((a, b) => a.z - b.z);
    projected.forEach((p) => {
      const front = (p.z + R) / (2 * R);
      if (p.hub && p.z > -15) {
        ctx.fillStyle = p.color;
        ctx.beginPath(); ctx.arc(p.x, p.y, 4.3, 0, Math.PI * 2); ctx.fill();
        ctx.fillStyle = "#EDE5D4"; ctx.font = "600 9.5px 'JetBrains Mono', monospace";
        ctx.fillText(p.name, p.x + 7, p.y + 3);
      } else {
        ctx.fillStyle = `rgba(245,176,64,${0.12 + front * 0.36})`;
        ctx.beginPath(); ctx.arc(p.x, p.y, 1.2 + front * 0.9, 0, Math.PI * 2); ctx.fill();
      }
    });
    requestAnimationFrame(draw);
  }
  draw();
}

/* 3D Mouse Tilt on Starter Cards */
document.querySelectorAll(".tilt-card").forEach((card) => {
  card.addEventListener("mousemove", (e) => {
    const rect = card.getBoundingClientRect();
    const x = (e.clientX - rect.left) / rect.width - 0.5;
    const y = (e.clientY - rect.top) / rect.height - 0.5;
    card.style.transform = `rotateY(${x * 10}deg) rotateX(${-y * 10}deg) translateY(-3px)`;
  });
  card.addEventListener("mouseleave", () => { card.style.transform = ""; });
  card.addEventListener("click", () => sendMessage(card.dataset.prompt));
});

/* ── Sidebar Thread Rendering ─────────────────────────────────────────────── */
function renderSidebarThreads() {
  const el = document.getElementById("thread-list");
  el.innerHTML = threads
    .map(
      (t) =>
        `<div class="thread-item ${t.id === activeThreadId ? "active" : ""}" data-id="${escapeHtml(t.id)}">` +
        `<span class="thread-title">${escapeHtml(t.title)}</span>` +
        `<button class="thread-del" data-del="${escapeHtml(t.id)}" title="Delete chat">✕</button></div>`
    )
    .join("");

  el.querySelectorAll(".thread-item").forEach((item) => {
    item.addEventListener("click", async (e) => {
      if (e.target.dataset.del) {
        const delId = e.target.dataset.del;
        await deleteThreadOnServer(delId);
        if (!threads.length) await createThreadOnServer();
        activeThreadId = threads[0].id;
        renderSidebarThreads();
        renderActiveConversation();
        return;
      }
      activeThreadId = item.dataset.id;
      renderSidebarThreads();
      renderActiveConversation();
    });
  });
}

/* ── Artifact Card Renderer ───────────────────────────────────────────────── */
function renderArtifactsHtml(data) {
  if (!data || data.needs_clarification) return "";
  const tabs = [];
  if ((data.findings || []).length) tabs.push({ id: "places", label: `📍 Places (${data.findings.length})` });
  if (data.itinerary?.daily_plan?.length) tabs.push({ id: "plan", label: `🗓️ ${data.itinerary.duration_days}-Day Plan` });
  if (data.budget) tabs.push({ id: "budget", label: `💰 Budget (${data.budget.group_total} ${data.budget.currency})` });
  if (data.tickets && ((data.tickets.db_corridors || []).length || (data.tickets.ticket_references || []).length || (data.tickets.booking_portals || []).length))
    tabs.push({ id: "tickets", label: `🎫 Trains & Bus Tickets` });
  if (data.hotels && ((data.hotels.booking_hotels || []).length || (data.hotels.db_stays || []).length || data.hotels.booking_portal_url)) {
    const hCnt = (data.hotels.booking_hotels || []).length + (data.hotels.db_stays || []).length;
    tabs.push({ id: "hotels", label: `🏨 Hotels (${hCnt})` });
  }
  if (data.flights?.flights?.length) tabs.push({ id: "flights", label: `✈️ Flights (${data.flights.flights.length})` });
  if (data.visa?.visa_record_found) tabs.push({ id: "visa", label: `🛂 Visa (${data.visa.iso_code})` });
  if ((data.citations || []).length) tabs.push({ id: "sources", label: `🔗 Sources (${data.citations.length})` });
  if (!tabs.length) return "";

  const panes = {};
  if ((data.findings || []).length) {
    panes.places = `<div class="art-grid">` +
      data.findings.slice(0, 6).map((f) => {
        const cls = f.discovery_status === "verified" ? "" : "partial";
        return `<div class="mini-card"><span class="status-pill ${cls}">${escapeHtml(f.discovery_status)}</span>` +
          `<b>${escapeHtml(f.name_en)}</b>` +
          `<div style="color:var(--muted-foreground);margin-top:4px;">${escapeHtml((f.summary || "").slice(0, 120))}</div></div>`;
      }).join("") + `</div>`;
  }
  if (data.itinerary?.daily_plan?.length) {
    panes.plan = data.itinerary.daily_plan.map((d) =>
      `<div class="mini-card" style="margin-bottom:6px;"><b>Day ${d.day}</b> (~${d.estimated_active_hours} hrs)<ul>` +
      d.activities.map((a) => `<li><b>${escapeHtml(a.title)}</b>${a.travel_from_previous ? ` <i>(${a.travel_from_previous.distance_km} km · ${a.travel_from_previous.duration_minutes}m)</i>` : ""}</li>`).join("") +
      `</ul></div>`
    ).join("");
  }
  if (data.budget) {
    panes.budget = `<table><tr><th>Category</th><th>Item</th><th>Provenance</th><th>${escapeHtml(data.budget.currency)}</th></tr>` +
      (data.budget.line_items || []).map((li) =>
        `<tr><td>${escapeHtml(li.category)}</td><td>${escapeHtml(li.label)}</td><td>${escapeHtml(li.price_type)}</td><td><b>${li.total_requested}</b></td></tr>`
      ).join("") + `</table>`;
  }
  if (data.tickets) {
    const corrRows = (data.tickets.db_corridors || [])
      .map((c) => `<tr><td>${escapeHtml(c.provider || c.mode)}</td><td>${escapeHtml(c.seat_class)}</td><td><b>${c.price_amount ?? "—"} ${escapeHtml(c.currency)}</b></td><td>${c.duration_minutes ?? "—"}m</td></tr>`)
      .join("");
    const portals = (data.tickets.booking_portals || [])
      .map((p) => `<div class="mini-card" style="margin-top:6px;"><a href="${escapeHtml(p.url)}" target="_blank" rel="noopener">${escapeHtml(p.name)} ↗</a><div style="color:var(--muted-foreground);margin-top:2px;">${escapeHtml(p.note)}</div></div>`)
      .join("");
    const tRefs = (data.tickets.ticket_references || [])
      .map((tr) => `<div style="margin-top:5px;">· <a href="${escapeHtml(tr.url)}" target="_blank" rel="noopener">${escapeHtml(tr.title)}</a></div>`)
      .join("");
    panes.tickets =
      (corrRows ? `<table><tr><th>Operator</th><th>Class</th><th>Fare</th><th>Est. Time</th></tr>${corrRows}</table>` : "") +
      portals + (tRefs ? `<div style="margin-top:8px;"><b>Live Shohoz / Railway References:</b>${tRefs}</div>` : "");
  }
  if (data.hotels) {
    const bRows = (data.hotels.booking_hotels || [])
      .map((h) => {
        const rate = h.observed_price != null ? `${h.observed_price} ${h.currency}` : "Check live";
        return `<tr><td><a href="${escapeHtml(h.url)}" target="_blank" rel="noopener">${escapeHtml(h.name)} ↗</a></td><td><b>${escapeHtml(rate)}</b></td><td>${escapeHtml(h.rating ? `${h.rating}/10` : "Listed")}</td></tr>`;
      }).join("");
    const dbRows = (data.hotels.db_stays || [])
      .map((s) => `<div class="mini-card" style="margin-top:6px;"><b>${escapeHtml(s.name)}</b> (${escapeHtml(s.room_type)}) · <code>${s.nightly_price ?? "—"} ${escapeHtml(s.currency)}/night</code></div>`)
      .join("");
    const portalCard = data.hotels.booking_portal_url
      ? `<div class="mini-card" style="margin-top:6px;"><a href="${escapeHtml(data.hotels.booking_portal_url)}" target="_blank" rel="noopener">Search ${escapeHtml(data.hotels.destination)} on Booking.com ↗</a><div style="color:var(--muted-foreground);margin-top:2px;">${data.hotels.nights} night(s) · ${data.hotels.rooms_needed} room(s)</div></div>`
      : "";
    panes.hotels = (bRows ? `<table><tr><th>Property (Booking.com)</th><th>Nightly Rate</th><th>Rating</th></tr>${bRows}</table>` : "") + dbRows + portalCard;
  }
  if (data.flights?.flights?.length) {
    panes.flights = `<table><tr><th>Airline</th><th>Flight</th><th>Status</th><th>Scheduled</th></tr>` +
      data.flights.flights.slice(0, 6).map((fl) =>
        `<tr><td>${escapeHtml(fl.airline)}</td><td><code>${escapeHtml(fl.flight_iata)}</code></td><td>${escapeHtml(fl.flight_status)}</td><td>${escapeHtml((fl.departure_scheduled || "").slice(0, 16).replace("T", " "))}</td></tr>`
      ).join("") + `</table>`;
  }
  if (data.visa?.visa_record_found) {
    panes.visa = `<div class="mini-card"><b>Policy:</b> <code>${escapeHtml(data.visa.visa_policy)}</code> · Fee: $${data.visa.fee_usd ?? "—"}<br/>${escapeHtml(data.visa.requirements_summary)}</div>`;
  }
  if ((data.citations || []).length) {
    panes.sources = data.citations.slice(0, 6).map((c, idx) =>
      `<div style="margin-bottom:4px;">[${idx + 1}] <a href="${escapeHtml(c.source_url)}" target="_blank" rel="noopener">${escapeHtml(c.source_title || c.source_url)}</a></div>`
    ).join("");
  }

  const uid = `art_${Math.random().toString(36).slice(2, 8)}`;
  return `<div class="artifacts-box" data-art="${uid}">` +
    `<div class="art-tabs">` +
    tabs.map((t, i) => `<button class="art-tab ${i === 0 ? "active" : ""}" data-pane="${t.id}">${t.label}</button>`).join("") +
    ((data.map_pins || []).length ? `<button class="art-tab" data-open-pins="1">🗺️ Plot ${data.map_pins.length} on Map</button>` : "") +
    `</div>` +
    `<div class="art-body">` +
    tabs.map((t, i) => `<div class="art-pane" data-pane-id="${t.id}" style="display:${i === 0 ? "block" : "none"};">${panes[t.id] || ""}</div>`).join("") +
    `</div></div>`;
}

function wireArtifactInteractions(container, artifactsData) {
  container.querySelectorAll(".art-tab[data-pane]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const box = btn.closest(".artifacts-box");
      box.querySelectorAll(".art-tab[data-pane]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      box.querySelectorAll(".art-pane").forEach((p) => {
        p.style.display = p.dataset.paneId === btn.dataset.pane ? "block" : "none";
      });
    });
  });
  const mapBtn = container.querySelector("[data-open-pins]");
  if (mapBtn && artifactsData?.map_pins)
    mapBtn.addEventListener("click", () => openMapWithPins(artifactsData.map_pins));
}

/* ── Render Active Thread ─────────────────────────────────────────────────── */
function renderActiveConversation() {
  const thread = getActiveThread();
  const hero = document.getElementById("welcome-hero");
  const feed = document.getElementById("messages-feed");
  feed.innerHTML = "";

  if (!thread || !thread.messages.length) {
    hero.style.display = "block";
    return;
  }
  hero.style.display = "none";

  thread.messages.forEach((m) => {
    if (m.role === "user") {
      const row = document.createElement("div");
      row.className = "msg-row user";
      row.innerHTML = `<div class="msg-bubble user">${escapeHtml(m.content)}</div>`;
      feed.appendChild(row);
    } else {
      const row = document.createElement("div");
      row.className = "msg-row assistant";
      const stepsHtml = (m.steps || [])
        .map((s) => `<div class="step-line done"><span class="step-left"><span class="step-dot"></span>${escapeHtml(s.label)}</span><span class="step-ms">${s.ms || 0} ms</span></div>`)
        .join("");
      row.innerHTML = `
        <div class="assistant-avatar">T</div>
        <div class="assistant-col">
          ${stepsHtml ? `<div class="process-card collapsed"><div class="process-header"><span>✓ Researched &amp; verified (${m.latency_ms || 0} ms)</span><span>▾</span></div><div class="process-steps">${stepsHtml}</div></div>` : ""}
          <div class="markdown-body">${renderMarkdown(m.content)}</div>
          ${renderArtifactsHtml(m.artifacts)}
        </div>`;
      row.querySelector(".process-header")?.addEventListener("click", (e) => e.currentTarget.parentElement.classList.toggle("collapsed"));
      wireArtifactInteractions(row, m.artifacts);
      feed.appendChild(row);
    }
  });
  scrollToBottom();
}

function scrollToBottom() {
  const vp = document.getElementById("messages-viewport");
  vp.scrollTop = vp.scrollHeight;
}

/* ── SSE Streaming Chat ───────────────────────────────────────────────────── */
async function sendMessage(textOverride = null, explicitOrigin = null) {
  if (isStreaming) return;
  const input = document.getElementById("chat-input");
  const msg = (textOverride ?? input.value).trim();
  if (!msg) return;

  let thread = getActiveThread();
  if (!thread) {
    thread = await createThreadOnServer();
    activeThreadId = thread.id;
    threads.unshift(thread);
  }
  if (!thread.messages.length) {
    thread.title = msg.slice(0, 48) + (msg.length > 48 ? "…" : "");
    await saveThreadToServer(thread);
  }
  const displayMsg = explicitOrigin ? `From ${explicitOrigin}: ${msg}` : msg;
  thread.messages.push({ role: "user", content: displayMsg });
  await saveThreadToServer(thread);
  renderSidebarThreads();

  input.value = "";
  input.style.height = "auto";
  document.getElementById("welcome-hero").style.display = "none";

  const feed = document.getElementById("messages-feed");
  const userRow = document.createElement("div");
  userRow.className = "msg-row user";
  userRow.innerHTML = `<div class="msg-bubble user">${escapeHtml(displayMsg)}</div>`;
  feed.appendChild(userRow);

  const asstRow = document.createElement("div");
  asstRow.className = "msg-row assistant";
  asstRow.innerHTML = `
    <div class="assistant-avatar">T</div>
    <div class="assistant-col">
      <div class="process-card running">
        <div class="process-header"><span class="proc-title">Travel Helper is working…</span><span>▾</span></div>
        <div class="process-steps">
          <div class="step-line running" data-step="init"><span class="step-left"><span class="step-dot"></span>Connecting to Travel Helper…</span><span class="step-ms">…</span></div>
        </div>
      </div>
      <div class="markdown-body"><span class="stream-cursor"></span></div>
      <div class="hitl-slot"></div>
      <div class="art-slot"></div>
    </div>`;
  feed.appendChild(asstRow);
  asstRow.querySelector(".process-header").addEventListener("click", (e) => e.currentTarget.parentElement.classList.toggle("collapsed"));
  scrollToBottom();

  isStreaming = true;
  document.getElementById("btn-send").disabled = true;

  const procCard  = asstRow.querySelector(".process-card");
  const procTitle = asstRow.querySelector(".proc-title");
  const procSteps = asstRow.querySelector(".process-steps");
  const mdEl      = asstRow.querySelector(".markdown-body");
  const hitlSlot  = asstRow.querySelector(".hitl-slot");
  const artSlot   = asstRow.querySelector(".art-slot");

  const collectedSteps = [];
  let collectedArtifacts = null;
  let fullText = "";
  let totalLatency = 0;
  let pausedForHitl = false;

  try {
    const resp = await fetch("/api/v1/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: msg,
        origin: explicitOrigin,
        thread_id: thread.id,
        history: thread.messages.slice(-6).map((m) => ({ role: m.role, content: m.content })),
        allow_live_tools: document.getElementById("chk-live-tools")?.checked ?? true,
        use_llm: true,
        allow_remote_embeddings: true,
      }),
    });

    if (!resp.ok) throw new Error(`HTTP ${resp.status}: ${await resp.text()}`);
    const reader  = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split(/\r?\n\r?\n/);
      buffer = parts.pop() || "";

      for (const chunk of parts) {
        const cleanChunk = chunk.trim();
        if (!cleanChunk.startsWith("data: ")) continue;
        const ev = JSON.parse(cleanChunk.slice(6));
        if (ev.type === "step") {
          procSteps.querySelector('[data-step="init"]')?.remove();
          let lineEl = procSteps.querySelector(`[data-step="${ev.id}"]`);
          if (!lineEl) { lineEl = document.createElement("div"); lineEl.dataset.step = ev.id; procSteps.appendChild(lineEl); }
          lineEl.className = `step-line ${ev.status}`;
          lineEl.innerHTML = `<span class="step-left"><span class="step-dot"></span>${escapeHtml(ev.label)}</span><span class="step-ms">${ev.ms ? `${ev.ms} ms` : "…"}</span>`;
          if (ev.status === "done") {
            const idx = collectedSteps.findIndex((s) => s.id === ev.id);
            if (idx >= 0) collectedSteps[idx] = ev; else collectedSteps.push(ev);
          }
          scrollToBottom();
        } else if (ev.type === "artifacts") {
          collectedArtifacts = ev.data;
          artSlot.innerHTML = renderArtifactsHtml(collectedArtifacts);
          wireArtifactInteractions(artSlot, collectedArtifacts);
          scrollToBottom();
        } else if (ev.type === "hitl") {
          pausedForHitl = true;
          const allOpts = (ev.all_districts || ev.quick_options || [])
            .map((d) => `<option value="${escapeHtml(d)}" ${d === "Dhaka" ? "selected" : ""}>${escapeHtml(d)}</option>`)
            .join("");
          hitlSlot.innerHTML = `
            <div class="hitl-card">
              <div class="hitl-title">📍 ${escapeHtml(ev.question)}</div>
              <div class="hitl-chips">
                ${(ev.quick_options || []).map((opt) => `<button type="button" class="hitl-chip" data-origin="${escapeHtml(opt)}">${escapeHtml(opt)}</button>`).join("")}
              </div>
              <div class="hitl-select-row">
                <select class="hitl-district-select">${allOpts}</select>
                <button type="button" class="btn-mini hitl-continue-btn">Continue Plan →</button>
              </div>
            </div>`;
          const resumeWithOrigin = (chosen) => {
            hitlSlot.innerHTML = `<div class="mini-card" style="margin-top:8px;color:var(--emerald);border-color:rgba(45,212,191,0.35);">✓ Starting district set to <b>${escapeHtml(chosen)}</b></div>`;
            sendMessage(ev.original_message || msg, chosen);
          };
          hitlSlot.querySelectorAll(".hitl-chip").forEach((ch) =>
            ch.addEventListener("click", () => resumeWithOrigin(ch.dataset.origin))
          );
          hitlSlot.querySelector(".hitl-continue-btn").addEventListener("click", () => {
            const val = hitlSlot.querySelector(".hitl-district-select").value;
            if (val) resumeWithOrigin(val);
          });
          scrollToBottom();
        } else if (ev.type === "token") {
          fullText += ev.text;
          mdEl.innerHTML = `${renderMarkdown(fullText)}<span class="stream-cursor"></span>`;
          scrollToBottom();
        } else if (ev.type === "done") {
          totalLatency = ev.latency_ms || 0;
        }
      }
    }

    mdEl.innerHTML = renderMarkdown(fullText);
    procCard.classList.remove("running");
    procCard.classList.add("collapsed");
    procTitle.textContent = pausedForHitl
      ? "⏸ Waiting for your starting district"
      : `✓ Verified pipeline complete (${totalLatency} ms)`;

    thread.messages.push({
      role: "assistant",
      content: fullText,
      steps: collectedSteps,
      artifacts: collectedArtifacts,
      latency_ms: totalLatency,
    });
    await saveThreadToServer(thread);
  } catch (err) {
    mdEl.innerHTML = `<p style="color:#b91c1c;font-weight:600;">Request failed: ${escapeHtml(err.message)}</p>`;
    procCard.classList.remove("running");
  } finally {
    isStreaming = false;
    document.getElementById("btn-send").disabled = false;
  }
}

/* ── Map & Drawer ─────────────────────────────────────────────────────────── */
function ensureMap() {
  if (mapInstance || typeof L === "undefined") return;
  mapInstance = L.map("leaflet-map").setView([23.685, 90.356], 7);
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 18, attribution: "&copy; OpenStreetMap" }).addTo(mapInstance);
  markerLayer = L.layerGroup().addTo(mapInstance);
}
function openDrawer(paneId) {
  document.getElementById("right-drawer").classList.add("open");
  document.querySelectorAll(".drawer-pane").forEach((p) => p.classList.remove("active"));
  document.getElementById(`drawer-${paneId}`).classList.add("active");
  const titles = { map: "Interactive Travel Map", compare: "Compare Destinations", coverage: "BD 64-District Coverage" };
  document.getElementById("drawer-title").textContent = titles[paneId] || "Workspace";
  if (paneId === "map") { ensureMap(); setTimeout(() => mapInstance?.invalidateSize(), 260); }
  else if (paneId === "coverage") loadDrawerCoverage();
}
async function openMapWithPins(pins = null) {
  openDrawer("map"); ensureMap();
  setTimeout(async () => {
    mapInstance.invalidateSize(); markerLayer.clearLayers();
    let list = pins;
    if (!list) {
      const data = await (await fetch("/api/v1/destinations?limit=80")).json();
      list = (data.destinations || []).map((d) => ({ ...d, status: d.discovery_status }));
    }
    const bounds = [];
    list.forEach((p) => {
      if (p.latitude == null || p.longitude == null) return;
      const color = p.status === "verified" ? "#20c997" : p.status === "partially_verified" ? "#fcc419" : "#ff6b57";
      L.circleMarker([p.latitude, p.longitude], { radius: 7, fillColor: color, color: "#fff", weight: 1.5, fillOpacity: 0.9 })
        .bindPopup(`<b>${escapeHtml(p.name_en)}</b><br/>${escapeHtml(p.district || "")} · ${escapeHtml(p.status)}`).addTo(markerLayer);
      bounds.push([p.latitude, p.longitude]);
    });
    if (bounds.length) mapInstance.fitBounds(bounds, { padding: [25, 25], maxZoom: 11 });
  }, 260);
}
async function loadDrawerCoverage() {
  const [cov, divs] = await Promise.all([
    fetch("/api/v1/coverage").then((r) => r.json()),
    fetch("/api/v1/geo/divisions").then((r) => r.json()),
  ]);
  document.getElementById("cov-cards").innerHTML = `
    <div class="cov-stat"><b>${cov.total_divisions}</b>BD Divisions</div>
    <div class="cov-stat"><b>${cov.total_districts}</b>BD Districts (${cov.researched_districts} res.)</div>
    <div class="cov-stat"><b>${cov.total_upazilas}</b>BD Upazilas</div>
    <div class="cov-stat"><b>${cov.total_unions}</b>BD Unions</div>
    <div class="cov-stat"><b>${cov.total_destinations}</b>Total Spots</div>
    <div class="cov-stat"><b>${cov.total_chunks}</b>RAG Chunks</div>`;
  document.getElementById("div-cov-list").innerHTML = (divs.divisions || [])
    .map((d) =>
      `<div class="mini-card"><b>${escapeHtml(d.name_en)}</b>` +
      (d.name_bn ? ` (${escapeHtml(d.name_bn)})` : "") +
      ` · ${d.districts_researched ?? 0}/${d.districts_total ?? 0} districts · ${d.destinations_discovered ?? 0} spots (${d.coverage_pct ?? 0}%)</div>`
    ).join("");
}

/* ── Event Wiring ──────────────────────────────────────────────────────────── */
document.addEventListener("DOMContentLoaded", async () => {
  document.getElementById("sidebar-status").textContent = "loading…";
  await loadThreadsFromServer();
  renderSidebarThreads();
  renderActiveConversation();
  document.getElementById("sidebar-status").textContent = "ready";

  document.getElementById("btn-new-chat").addEventListener("click", async () => {
    await createThreadOnServer();
    renderSidebarThreads();
    renderActiveConversation();
    document.getElementById("chat-input").focus();
  });

  document.getElementById("btn-toggle-sidebar").addEventListener("click", () => {
    document.querySelector(".sidebar").classList.add("collapsed");
    document.body.classList.add("sidebar-collapsed");
  });

  document.getElementById("btn-reopen-sidebar").addEventListener("click", () => {
    document.querySelector(".sidebar").classList.remove("collapsed");
    document.body.classList.remove("sidebar-collapsed");
  });

  // Mobile menu toggle
  const mobileMenuBtn = document.getElementById("btn-mobile-menu");
  const sidebar = document.querySelector(".sidebar");
  
  mobileMenuBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    sidebar.classList.toggle("mobile-open");
    document.body.classList.toggle("sidebar-open");
  });
  
  // Close sidebar when clicking outside on mobile
  document.addEventListener("click", (e) => {
    if (window.innerWidth <= 768 && 
        sidebar.classList.contains("mobile-open") &&
        !sidebar.contains(e.target) && 
        !mobileMenuBtn.contains(e.target)) {
      sidebar.classList.remove("mobile-open");
      document.body.classList.remove("sidebar-open");
    }
  });
  
  // Close sidebar when clicking any thread on mobile
  sidebar.addEventListener("click", (e) => {
    if (window.innerWidth <= 768 && e.target.closest(".thread-item")) {
      setTimeout(() => {
        sidebar.classList.remove("mobile-open");
        document.body.classList.remove("sidebar-open");
      }, 100);
    }
  });

  document.getElementById("btn-send").addEventListener("click", () => sendMessage());
  document.getElementById("chat-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMessage(); }
  });
  document.getElementById("chat-input").addEventListener("input", (e) => {
    e.target.style.height = "auto";
    e.target.style.height = `${Math.min(e.target.scrollHeight, 150)}px`;
  });

  document.getElementById("btn-open-map").addEventListener("click", () => openMapWithPins());
  document.getElementById("btn-close-drawer").addEventListener("click", () => document.getElementById("right-drawer").classList.remove("open"));

  document.querySelectorAll(".tool-nav-btn").forEach((btn) => btn.addEventListener("click", () => openDrawer(btn.dataset.drawer)));
  document.querySelectorAll(".fm-site").forEach((site) => {
    site.addEventListener("click", () => {
      document.getElementById("fm-terminal-body").innerHTML = `
        <div><span class="prompt-amber">$ </span>describe ${site.dataset.site}</div>
        <div class="term-muted">${escapeHtml(site.dataset.info)}</div>
        <div style="margin-top:5px;"><span class="prompt-amber">$ </span>generate_itinerary --from=Dhaka --to=${site.dataset.site}</div>
        <div class="term-dim"># ready to plan...</div>`;
      sendMessage(site.dataset.prompt);
    });
    site.addEventListener("mouseenter", () => {
      const info = document.getElementById("fm-readout");
      const body = document.getElementById("fm-terminal-body");
      body.innerHTML = `
        <div><span class="prompt-amber">$ </span>describe ${site.dataset.site}</div>
        <div class="term-muted">${escapeHtml(site.dataset.info)}</div>
        <div class="term-dim"># hover a marker to preview or click to plan your trip</div>`;
    });
  });

  document.getElementById("hero-btn-plan").addEventListener("click", () => {
    document.getElementById("chat-input").value = "Plan a 3-day trip from Dhaka";
    document.getElementById("chat-input").focus();
  });
  document.getElementById("hero-btn-districts").addEventListener("click", () => openDrawer("coverage"));

  initInteractive3DGlobe();
});─ */
document.getElementById("composer-form").addEventListener("submit", (e) => { e.preventDefault(); sendMessage(); });
const chatInput = document.getElementById("chat-input");
chatInput.addEventListener("input", () => { chatInput.style.height = "auto"; chatInput.style.height = `${Math.min(chatInput.scrollHeight, 150)}px`; });
chatInput.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMessage(); } });

document.getElementById("btn-new-chat").addEventListener("click", async () => {
  const t = await createThreadOnServer();
  activeThreadId = t.id;
  renderSidebarThreads();
  renderActiveConversation();
});

function toggleSidebar() {
  const sb = document.getElementById("sidebar");
  if (window.innerWidth <= 900) { sb.classList.toggle("mobile-open"); }
  else {
    const collapsed = sb.classList.toggle("collapsed");
    document.body.classList.toggle("sidebar-collapsed", collapsed);
  }
}
document.getElementById("btn-toggle-sidebar").addEventListener("click", toggleSidebar);
document.getElementById("btn-reopen-sidebar")?.addEventListener("click", toggleSidebar);
document.getElementById("btn-mobile-menu").addEventListener("click", toggleSidebar);
document.getElementById("hero-btn-districts")?.addEventListener("click", () => openDrawer("coverage"));
document.getElementById("hero-btn-plan")?.addEventListener("click", () => {
  const ci = document.getElementById("chat-input"); ci.focus();
  ci.placeholder = "Type a trip like: Plan a 3 day trip to Sajek or Bandarban…";
});

document.querySelectorAll(".fm-site").forEach((siteBtn) => {
  const showInfo = () => {
    const term = document.getElementById("fm-terminal-body");
    if (!term) return;
    const slug = (siteBtn.dataset.site || "site").toLowerCase().replace(/[^a-z0-9]+/g, "_");
    term.innerHTML =
      `<div><span class="prompt-amber">$ </span>cat routes/${escapeHtml(slug)}.info</div>` +
      `<div style="color:var(--foreground);margin-top:3px;"><b>${escapeHtml(siteBtn.dataset.site)}</b> — ${escapeHtml(siteBtn.dataset.info || "")}</div>` +
      `<div class="term-dim"># click marker to ask: "${escapeHtml(siteBtn.dataset.prompt || "")}"</div>`;
  };
  siteBtn.addEventListener("mouseenter", showInfo);
  siteBtn.addEventListener("focus", showInfo);
  siteBtn.addEventListener("click", () => { if (siteBtn.dataset.prompt) sendMessage(siteBtn.dataset.prompt); });
});

document.getElementById("btn-open-map").addEventListener("click", () => openMapWithPins(null));
document.getElementById("btn-close-drawer").addEventListener("click", () => document.getElementById("right-drawer").classList.remove("open"));
document.querySelectorAll(".tool-nav-btn").forEach((b) =>
  b.addEventListener("click", () => (b.dataset.drawer === "map" ? openMapWithPins(null) : openDrawer(b.dataset.drawer)))
);
document.getElementById("btn-drawer-geo").addEventListener("click", async () => {
  const q = document.getElementById("drawer-geo-q").value.trim();
  if (!q) return;
  const res = await fetch(`/api/v1/geo/search?q=${encodeURIComponent(q)}&limit=12`).then((r) => r.json());
  document.getElementById("drawer-geo-out").innerHTML = (res.results || [])
    .map((r) => `<div class="mini-card"><code>${escapeHtml(r.level)}</code> <b>${escapeHtml(r.name_en)}</b> · ${escapeHtml(r.parent)}</div>`)
    .join("");
});
document.getElementById("btn-drawer-cmp").addEventListener("click", async () => {
  const dests = document.getElementById("cmp-input").value.split(",").map((s) => s.trim()).filter(Boolean);
  const res = await fetch("/api/v1/plan/compare", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ origin: document.getElementById("origin-select")?.value || "Dhaka", destinations: dests, duration_days: 3, travelers_count: 2 }),
  }).then((r) => r.json());
  document.getElementById("cmp-out").innerHTML = `<table><tr><th>Place</th><th>Spots</th><th>Budget</th><th>Weather</th></tr>` +
    (res.comparisons || []).map((c) => `<tr><td><b>${escapeHtml(c.destination)}</b></td><td>${c.indexed_attractions}</td><td>${c.estimated_group_budget}</td><td>${escapeHtml(c.weather_condition)}</td></tr>`).join("") +
    `</table>`;
});

/* ── Boot ─────────────────────────────────────────────────────────────────── */
window.addEventListener("DOMContentLoaded", async () => {
  initInteractive3DGlobe();
  await loadThreadsFromServer();     // 🔑 load threads from DB, not localStorage
  renderSidebarThreads();
  renderActiveConversation();
  try {
    const cov = await fetch("/api/v1/coverage").then((r) => r.json());
    document.getElementById("sidebar-status").textContent = `ONLINE · ${cov.total_districts} BD dist · ${cov.total_destinations} spots · ${cov.total_chunks} RAG`;
  } catch {
    document.getElementById("sidebar-status").textContent = "Backend reachable";
  }
});
