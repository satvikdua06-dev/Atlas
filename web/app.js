"use strict";
// File Atlas front-end. No external libraries, no network access beyond this local server.

const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const api = async (path, body) => {
  const opts = { headers: { "X-Atlas": "1" } };
  if (body !== undefined) { opts.method = "POST"; opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path, opts);
  if (r.status === 401) { location.replace("/"); return new Promise(() => {}); }   // signed out: back to sign-in
  const out = await r.json();
  if (out && out.requested) toast(out.message || "Sent to the admin. It changes once they approve it.");
  return out;
};

// ---------------------------------------------------------------- who is using Atlas (shared Atlas: sign-in and access)
let ME = { shared: false, local: true, user: { admin: true } };
let EDITABLE = null;                      // ids a signed-in non-admin may ask to change (null: everything)
const isAdmin = () => !ME.shared || ME.user.admin;
const canFix = (id) => isAdmin() || (EDITABLE && EDITABLE.has(+id));
async function loadMe() {
  try { const m = await api("/api/me"); if (m && m.user) ME = m; } catch { return; }   // older server: stay the owner
  EDITABLE = ME.editable ? new Set(ME.editable) : null;
  document.body.classList.toggle("is-shared", !!ME.shared);
  document.body.classList.toggle("is-user", !isAdmin());
  document.body.classList.toggle("is-remote", !ME.local);
  document.body.classList.toggle("can-upload", !!(ME.shared && ME.edit_folders && ME.edit_folders.length));
  if (window.renderAccount) renderAccount();
}
let toastTimer = null;
function toast(text) {
  let t = $("#toast");
  if (!t) { t = document.createElement("div"); t.id = "toast"; t.className = "toast"; t.setAttribute("role", "status"); document.body.appendChild(t); }
  t.textContent = text;
  t.classList.add("on");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("on"), 4000);
}
function download(id) {
  const a = document.createElement("a");
  a.href = "/download/" + id; a.download = "";
  document.body.appendChild(a); a.click(); a.remove();
}

let mode = "search";
let treeData = [];
let lastResultIds = new Set();
let selectedRow = null;
let selectedFile = null;
let shownGroupKey = null;     // which tree node the results pane is showing (null: search results, start…)
let indexVersion = null;
let HEAD = {};
let fileToken = null;     // per-run link token for the in-app viewer
const VIEW_EXT = new Set([".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"]);
const canView = (ext) => VIEW_EXT.has((ext || "").toLowerCase());            // heading id -> {name, group, group_name}
const GROUP_ORDER = ["study", "work", "records", "images", "design", "media", "code", "games", "software", "communication", "protected", "other"];
const gclass = (group) => group ? "g-" + (GROUP_ORDER.includes(group) ? group : "other") : "";
const groupOfKind = (kid) => (HEAD[kid] && HEAD[kid].group) || (kid ? kid.split(".")[0] : "");
async function loadHeadings() {
  const hs = (await api("/api/headings")).headings || [];
  HEAD = Object.fromEntries(hs.map((h) => [h.id, { name: h.name, group: h.group, group_name: h.group_name }]));
}

// ---------------------------------------------------------------- text size (S / M / L / XL), remembered
function setTextSize(v) {
  document.documentElement.dataset.text = v;
  window.textScale = ({ s: 14.5, m: 16, l: 17.5, xl: 19.5 }[v] || 16) / 16;
  if (typeof draw === "function" && typeof graph !== "undefined" && graph) draw();
  try { localStorage.setItem("atlas-text", v); } catch {}
  document.querySelectorAll(".textsize button").forEach((b) => b.classList.toggle("on", b.dataset.size === v));
  if (typeof resizeCanvas === "function") setTimeout(resizeCanvas, 0);
}
document.querySelectorAll(".textsize button").forEach((b) => (b.onclick = () => setTextSize(b.dataset.size)));
setTextSize((() => { try { return localStorage.getItem("atlas-text") || "m"; } catch { return "m"; } })());

// ---------------------------------------------------------------- status
async function refreshStatus() {
  try {
    const s = await api("/api/status");
    fileToken = s.file_token || fileToken;
    if (s.ui_version) {                       // the interface was updated: load the new version by itself
      if (window.uiVersion && window.uiVersion !== s.ui_version && !viewing) return location.reload();
      window.uiVersion = s.ui_version;
    }
    const dot = $("#ai-dot"), lab = $("#ai-label");
    dot.className = "dot " + (s.llm.chat && s.llm.embed ? "ok" : s.llm.online ? "part" : "off");
    lab.textContent = s.describing ? "Describing images…" : s.ocr_running ? "Reading scans…" : s.busy ? "Indexing…" : s.llm.online ? (s.llm.chat && s.llm.embed ? "Local AI ready" : "Local AI: model missing") : "Local AI offline";
    lab.title = `Chat: ${s.llm.chat_model} (${s.llm.chat ? "ok" : "not found"})\nEmbeddings: ${s.llm.embed_model} (${s.llm.embed ? "ok" : "not found"})`;
    $("#stats").textContent = `${s.items} files · ${s.subjects} courses · ${s.topics} topics · ${s.review_count} to review · ${s.unknown} unsorted`;
    const db = $("#describe");
    db.classList.toggle("hidden", !s.describing && !s.describe_pending);
    db.textContent = s.describing ? "Stop describing" : `Describe images (${s.describe_pending})`;
    db.title = s.describing ? "Stop after the current image - progress is kept" : `About ${Math.round(s.describe_pending * 15 / 60)} min with Gemma 4 · Ask AI pauses meanwhile`;
    db.dataset.running = s.describing ? "1" : "";
    const ob = $("#ocr");
    ob.classList.toggle("hidden", !s.ocr_running && !s.ocr_pages);
    ob.textContent = s.ocr_running ? "Stop reading" : `Read scans (${s.ocr_pages} pages)`;
    ob.title = s.ocr_running ? "Stop after the current page - progress is kept" : "Printed pages are read in seconds; handwriting uses Gemma 4 (Ask AI pauses meanwhile)";
    ob.dataset.running = s.ocr_running ? "1" : "";
    const log = $("#log");
    if (s.busy) { log.classList.remove("hidden"); log.textContent = s.log.join("\n"); log.scrollTop = 1e9; }
    else if (!log.classList.contains("hidden") && s.last) setTimeout(() => log.classList.add("hidden"), 4000);
    if (indexVersion !== null && s.version !== indexVersion && !s.busy) {   // index changed: refresh tree + network
      loadTree(); graphLoaded = false;
      if (ME.shared) loadMe();
      if ($("#graph").classList.contains("on")) loadGraph();
    }
    if (!s.busy) indexVersion = s.version;
    if (window.setPending) setPending(s.pending || 0);
    if (window.maybeOfferTour) maybeOfferTour(s);
    return s;
  } catch { $("#ai-label").textContent = "server stopped"; }
}

$("#ocr").onclick = async () => {
  await api("/api/ocr", $("#ocr").dataset.running ? { stop: true } : {});
  $("#log").classList.remove("hidden");
  refreshStatus();
};

$("#reindex").onclick = async () => {
  await api("/api/reindex", { structure: true });
  $("#log").classList.remove("hidden");
  refreshStatus();
};

// ---------------------------------------------------------------- tree
async function loadTree() {
  treeData = await api("/api/tree");
  renderTree();
}

function renderTree() {
  const f = $("#tree-filter").value.trim().toLowerCase();
  const root = $("#tree");
  root.innerHTML = "";
  for (const n of treeData) { const el = treeNode(n, f, 0); if (el) root.appendChild(el); }
}

function nodeMatches(n, f) {
  if (!f) return true;
  if (n.label.toLowerCase().includes(f)) return true;
  if (n.items.some((i) => i.name.toLowerCase().includes(f))) return true;
  return n.children.some((c) => nodeMatches(c, f));
}

function treeNode(n, f, depth) {
  if (!nodeMatches(n, f)) return null;
  const wrap = document.createElement("div");
  wrap.className = `tnode k-${n.kind}` + (n.count === 0 && n.kind === "heading" ? " is-empty" : "") +
    (f || depth === 0 && n.key === "topics" ? "" : " closed");
  const row = document.createElement("div");
  row.className = "trow";
  const group = n.kind === "group" ? n.key.slice(2) : n.kind === "heading" ? groupOfKind(n.hid) : "";
  if (group) row.classList.add(gclass(group));
  row.innerHTML = `<span class="caret">▸</span>${group ? '<i class="gdot"></i>' : ""}<span class="lbl" title="${esc(n.description || n.label)}">${esc(n.label)}</span><span class="cnt">${n.count}</span>`;
  const kids = document.createElement("div");
  kids.className = "kids";
  let filled = false;
  const fill = () => {
    if (filled) return; filled = true;
    for (const c of n.children) { const el = treeNode(c, f, depth + 1); if (el) kids.appendChild(el); }
    const labelHit = f && n.label.toLowerCase().includes(f);
    for (const i of n.items) {
      if (f && !labelHit && !i.name.toLowerCase().includes(f) && !n.children.length) continue;
      const d = document.createElement("div");
      d.className = "tfile";
      d.dataset.id = i.id;
      if (n.okey && !f && isAdmin()) makeReorderable(d, n, kids);
      d.title = i.name + (i.kind_id && HEAD[i.kind_id] ? "  ·  " + HEAD[i.kind_id].name : "");
      const ext = (i.ext || "").replace(".", "").slice(0, 4) || (i.cat === "folder" || i.cat === "code-project" ? "dir" : "—");
      d.innerHTML = `<span class="ext">${esc(ext)}</span><span class="nm">${i.anchor ? "⚓ " : ""}${esc(i.name)}${i.copies ? `  ×${i.copies + 1}` : ""}</span>`;
      d.onclick = (e) => { e.stopPropagation(); openFromTree(row, n, d, i.id); };
      d.oncontextmenu = (e) => fileMenu(e, i);
      kids.appendChild(d);
    }
  };
  if (!wrap.classList.contains("closed")) fill();
  row.onclick = () => {
    fill();
    const showing = shownGroupKey === n.key && $("#results").classList.contains("on");
    if (showing || n.kind === "section") wrap.classList.toggle("closed");   // already showing: fold / unfold
    else wrap.classList.remove("closed");                                    // switching to it: show and keep open
    row.querySelector(".caret").textContent = wrap.classList.contains("closed") ? "▸" : "▾";
    selectGroup(row, n, true);
  };
  row.querySelector(".caret").textContent = wrap.classList.contains("closed") ? "▸" : "▾";
  row.oncontextmenu = (e) => groupMenu(e, n);
  wrap.append(row, kids);
  return wrap;
}
$("#tree-filter").oninput = renderTree;

// ---------------------------------------------------------------- drag (or Alt+↑/↓) to reorder files in a node
let dragEl = null;
function saveOrder(n, kids) {
  const ids = [...kids.children].filter((c) => c.classList.contains("tfile")).map((c) => +c.dataset.id);
  const byId = Object.fromEntries(n.items.map((i) => [i.id, i]));
  n.items = ids.map((id) => byId[id]).filter(Boolean).concat(n.items.filter((i) => !ids.includes(i.id)));
  api("/api/order", { container: n.okey, items: ids });
}
function makeReorderable(d, n, kids) {
  d.draggable = true;
  d.tabIndex = 0;
  d.classList.add("movable");
  d.title += "\nDrag to reorder (or Alt+↑ / Alt+↓)";
  d.addEventListener("dragstart", (e) => { dragEl = d; d.classList.add("dragging"); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", d.dataset.id); });
  d.addEventListener("dragend", () => { d.classList.remove("dragging"); kids.querySelectorAll(".drop-before, .drop-after").forEach((x) => x.classList.remove("drop-before", "drop-after")); dragEl = null; });
  d.addEventListener("dragover", (e) => {
    if (!dragEl || dragEl === d || dragEl.parentElement !== kids) return;     // only within the same unit / topic
    e.preventDefault();
    const after = e.offsetY > d.offsetHeight / 2;
    d.classList.toggle("drop-after", after); d.classList.toggle("drop-before", !after);
  });
  d.addEventListener("dragleave", () => d.classList.remove("drop-before", "drop-after"));
  d.addEventListener("drop", (e) => {
    if (!dragEl || dragEl === d || dragEl.parentElement !== kids) return;
    e.preventDefault();
    const after = d.classList.contains("drop-after");
    d.classList.remove("drop-before", "drop-after");
    kids.insertBefore(dragEl, after ? d.nextSibling : d);
    saveOrder(n, kids);
  });
  d.addEventListener("keydown", (e) => {
    if (!e.altKey || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
    e.preventDefault();
    const sib = e.key === "ArrowUp" ? d.previousElementSibling : d.nextElementSibling;
    if (!sib || !sib.classList.contains("tfile")) return;
    kids.insertBefore(d, e.key === "ArrowUp" ? sib : sib.nextSibling);
    d.focus();
    saveOrder(n, kids);
  });
}

function collectItems(n, out = []) {
  for (const i of n.items) out.push({ ...i, place: n.kind === "unit" || n.kind === "subject" || n.kind === "cluster" ? n.label : "" });
  for (const c of n.children) collectItems(c, out);
  return out;
}

// A unit / topic / heading row is selected and shown; clicking a file inside it selects that too.
function selectGroup(row, n, force) {
  if (selectedRow) selectedRow.classList.remove("sel");
  row.classList.add("sel"); selectedRow = row;
  const showing = shownGroupKey === n.key && $("#results").classList.contains("on");
  if (force || !showing) { if (n.kind === "smart") showSmart(n); else showGroup(n); }
}
function markCurrentFile(id) {
  $("#results").querySelectorAll(".card.cur").forEach((c) => c.classList.remove("cur"));
  const c = $(`#results .card[data-id="${id}"]`);
  if (c) { c.classList.add("cur"); c.scrollIntoView({ block: "nearest" }); }
}
async function openFromTree(row, n, el, id) {
  if (selectedFile) selectedFile.classList.remove("fsel");
  el.classList.add("fsel"); selectedFile = el;
  selectGroup(row, n, false);
  await showDetail(id);
  markCurrentFile(id);
}

function showGroup(n) {
  switchTab("results");
  shownGroupKey = n.key;
  const items = collectItems(n);
  const topics = n.topics && n.topics.length ? `<div class="topics">${n.topics.map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div>` : "";
  const descr = n.description ? `<div class="muted small">${esc(n.description)}</div>` : "";
  const aliases = n.aliases && n.aliases.length ? `<span class="muted small">also matched as: ${esc(n.aliases.join(", "))}</span>` : "";
  $("#results").innerHTML = `<div class="heading"><h2>${esc(n.label)}</h2><span class="muted">${items.length} files</span>${aliases}</div>${descr}${topics}<div id="realbar" class="realbar"></div>` +
    (items.length ? items.map((i) => card({ id: i.id, name: i.name, ext: i.ext, kind: i.cat === "code-project" || i.cat === "game-mod" || i.cat === "tool" || i.cat === "dataset" || i.cat === "folder" ? "bundle" : "file", category: i.cat, kind_id: i.kind_id, place: i.place, anchor: i.anchor, ocr: i.ocr, copies: i.copies, conf: i.conf })).join("")
      : `<div class="empty">No files placed here yet.</div>`);
  bindCards();
  lastShownNode = n;
  realBar(n);
}

// ---------------------------------------------------------------- results
function card(r) {
  const ext = r.kind === "bundle" ? "dir" : (r.ext || "").replace(".", "").slice(0, 4) || "—";
  const badges = [];
  if (r.anchor) badges.push(`<span class="b cif">course file (CIF)</span>`);
  if (r.ocr) badges.push(`<span class="b ocr">scanned / handwritten — text not read yet</span>`);
  if (r.copies) badges.push(`<span class="b">${r.copies + 1} copies</span>`);
  if (r.conf && !r.anchor) badges.push(`<span class="b ${r.conf === "high" ? "high" : r.conf === "low" ? "low" : ""}">${r.conf} confidence</span>`);
  if (r.page) badges.push(`<span class="b">page ${r.page}</span>`);
  if (r.kind === "bundle") badges.push(`<span class="b">${esc(r.category.replace("-", " "))} folder</span>`);
  const h = r.kind_id && HEAD[r.kind_id];
  const cat = h ? `<span class="cat"><i></i>${esc(h.name)}</span>` : "";
  return `<div class="card ${gclass(groupOfKind(r.kind_id))}${r.cited ? " cited" : ""}" data-id="${r.id}">
    <div class="ico ${r.kind === "bundle" ? "bundle" : esc(ext)}">${esc(ext)}</div>
    <div>
      <div class="name">${r.ref ? `<span class="ref-n">[${r.ref}]</span>` : ""}${esc(r.name)}</div>
      ${r.place ? `<div class="place">${esc(r.place)}</div>` : r.rel && r.rel !== r.name ? `<div class="place muted">${esc(r.rel)}</div>` : ""}
      ${r.snippet ? `<div class="snip">${esc(r.snippet)}</div>` : ""}
      ${cat || badges.length ? `<div class="badges">${cat}${badges.join("")}</div>` : ""}
    </div>
    <div class="acts">
      ${canView(r.ext) && r.kind !== "bundle" ? `<button class="btn primary" data-view="${r.id}" data-ext="${esc(r.ext)}" data-name="${esc(r.name)}" data-page="${r.page || ""}">View</button>` : ""}
      <button class="btn${canView(r.ext) && r.kind !== "bundle" ? "" : " primary"} local-only" data-open="${r.id}">Open</button>
      <button class="btn local-only" data-reveal="${r.id}">Show in folder</button>
      ${ME.shared && r.kind !== "bundle" ? `<button class="btn" data-download="${r.id}">Download</button>` : ""}
      ${canFix(r.id) ? `<button class="btn wrong" data-wrong="${r.id}" title="${isAdmin() ? "Put it in a different category, course or topic" : "Ask the admin to put it somewhere else"}">Wrong place?</button>` : ""}
    </div></div>`;
}

function bindCards(root = $("#results")) {
  root.querySelectorAll(".card").forEach((c) => (c.onclick = () => { showDetail(+c.dataset.id); markCurrentFile(+c.dataset.id); }));
  root.querySelectorAll("[data-open]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); api("/api/open", { id: +b.dataset.open }); }));
  root.querySelectorAll("[data-view]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); viewFile(+b.dataset.view, b.dataset.name, b.dataset.ext, +b.dataset.page || 0); }));
  root.querySelectorAll("[data-reveal]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); api("/api/reveal", { id: +b.dataset.reveal }); }));
  root.querySelectorAll("[data-download]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); download(+b.dataset.download); }));
  root.querySelectorAll("[data-wrong]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); openWrongPlace(+b.dataset.wrong); }));
}

document.querySelectorAll(".mode button").forEach((b) => (b.onclick = () => {
  mode = b.dataset.mode;
  document.querySelectorAll(".mode button").forEach((x) => x.classList.toggle("on", x === b));
  $("#q").focus();
}));

$("#qform").onsubmit = async (e) => {
  e.preventDefault();
  const q = $("#q").value.trim();
  if (!q) return;
  switchTab("results");
  const res = $("#results");
  res.innerHTML = `<div class="empty">Searching…</div>`;
  if (mode === "ask") return askStream(q);
  renderResults(await api("/api/search?q=" + encodeURIComponent(q)), "");
};

// Ask AI: files appear as soon as they are found, then the answer types out as the local model writes it.
async function askStream(q) {
  const t0 = performance.now();
  const r = await fetch("/api/ask_stream", { method: "POST", headers: { "X-Atlas": "1", "Content-Type": "application/json" }, body: JSON.stringify({ q }) });
  const reader = r.body.getReader(), dec = new TextDecoder();
  let buf = "", answer = "", data = null, error = "", waiting = false;
  const paint = (final) => {
    const body = error ? esc(error) : answer ? esc(answer).replace(/\[(\d+)\]/g, (m, n) => `<a class="ref" data-ref="${n}">[${n}]</a>`) + (final ? "" : '<span class="cursor">▍</span>') : (waiting ? '<span class="muted">Waiting for a free spot… others are asking too.</span>' : '<span class="muted">Thinking…</span>');
    const who = error ? "Local AI unavailable" : `Local AI · answered only from your files${final ? ` · ${((performance.now() - t0) / 1000).toFixed(1)}s` : ""}`;
    const box = $("#results .answer");
    if (box) { box.innerHTML = `<div class="who">${who}</div>${body}`; bindRefs(data); }
  };
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let nl;
    while ((nl = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, nl); buf = buf.slice(nl + 1);
      if (!line.trim()) continue;
      const ev = JSON.parse(line);
      if (ev.type === "results") { data = ev; renderResults(ev, `<div class="answer"></div>`); paint(false); }
      else if (ev.type === "waiting") { waiting = true; paint(false); }
      else if (ev.type === "delta") { answer += ev.text; paint(false); }
      else if (ev.type === "error") { error = ev.error; paint(true); }
    }
  }
  if (!error) paint(true);
  if (data) {   // highlight the files the answer cited
    const cited = new Set([...answer.matchAll(/\[(\d+)\]/g)].map((m) => +m[1]));
    $("#results").querySelectorAll(".card").forEach((c, i) => c.classList.toggle("cited", cited.has(i + 1)));
  }
}

function bindRefs(data) {
  if (!data) return;
  $("#results").querySelectorAll("a.ref").forEach((a) => (a.onclick = () => {
    const r = data.results.find((x) => x.ref === +a.dataset.ref);
    if (r) showDetail(r.id);
  }));
}

function renderResults(data, top) {
  shownGroupKey = null;
  const res = $("#results");
  lastResultIds = new Set((data.results || []).map((r) => r.id));
  let html = top;
  const extra = [];
  if (data.matched_subjects && data.matched_subjects.length) extra.push("course: " + data.matched_subjects.join(", "));
  if (data.sections && data.sections.length) extra.push("section " + data.sections.join(", ") + (data.section_titles && data.section_titles.length ? " (" + data.section_titles.join("; ") + ")" : ""));
  else if (data.units && data.units.length) extra.push("unit " + data.units.join(", "));
  if (!data.semantic) extra.push("keyword search only (embedding model offline)");
  html += `<div class="heading"><h2>${data.results.length} files</h2><span class="muted small">${esc(extra.join(" · "))}</span></div>`;
  html += data.results.length ? data.results.map(card).join("") : `<div class="empty">Nothing matched. Try different words, a course code, or switch to Ask AI.</div>`;
  if (data.others && data.others.length) {
    html += `<details class="elsewhere"><summary>${data.others.length} related files outside what you asked for</summary>${data.others.map(card).join("")}</details>`;
  }
  res.innerHTML = html;
  bindCards();
  bindRefs(data);
  if (graph) draw();
}

// ---------------------------------------------------------------- detail
async function showDetail(id) {
  const d = await api("/api/item?id=" + id);
  if (d.error) return;
  const L = $(".layout");
  L.classList.add("with-detail");
  const fmt = (n) => n > 1e9 ? (n / 1e9).toFixed(1) + " GB" : n > 1e6 ? (n / 1e6).toFixed(1) + " MB" : (n / 1e3).toFixed(0) + " KB";
  const links = (arr, sub) => arr.map((x) => `<a class="lnk" data-id="${x.id}">${esc(x.name)}<small>${esc(sub(x))}</small></a>`).join("");
  $("#detail").innerHTML = `<div class="inner">
    <button class="close" title="Close">×</button>
    <h3>${esc(d.name)}</h3>
    <div class="path">${esc(d.path)}</div>
    <div class="muted small">${esc((d.type || "").replace("-", " "))} · ${fmt(d.size)}${d.pages ? ` · ${d.pages} pages` : ""} · modified ${new Date(d.mtime * 1000).toLocaleDateString()}</div>
    <div class="row">${d.exists ? `${canView(d.ext) && d.kind === "file" ? `<button class="btn primary" data-view="${d.id}" data-ext="${esc(d.ext)}" data-name="${esc(d.name)}">View</button>` : ""}<button class="btn${canView(d.ext) && d.kind === "file" ? "" : " primary"} local-only" data-open="${d.id}">Open</button><button class="btn local-only" data-reveal="${d.id}">Show in folder</button>${ME.shared && d.kind === "file" ? `<button class="btn" data-download="${d.id}">Download</button>` : ""}${canFix(d.id) ? `<button class="btn wrong" data-wrong="${d.id}">Wrong place?</button>` : ""}` : `<span class="b ocr">file no longer exists</span>`}</div>
    ${await organiserBlock(d)}
    ${d.place ? `<h4>Course</h4><div class="why"><b>${esc(d.place)}</b><br><span class="muted">${esc(d.place_conf || "")} confidence — ${esc(d.place_reason || "")}</span></div>` : ""}
    ${d.note ? `<h4>Note</h4><div class="why">${esc(d.note)}</div>` : ""}
    ${d.units.length ? `<h4>Units defined by this file</h4>` + d.units.map((u) => `<div class="unit"><b>Unit ${u.num}</b> ${esc(u.title)}<div class="topics">${u.topics.map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div></div>`).join("") : ""}
    ${d.copies.length ? `<h4>Identical copies (${d.copies.length})</h4>` + links(d.copies, (x) => x.rel) : ""}
    ${d.versions.length ? `<h4>Other versions</h4>` + links(d.versions, (x) => x.rel) : ""}
    ${d.related.length && !(d.connections || []).length ? `<h4>Related files</h4>` + links(d.related, (x) => `${x.place || ""} · similarity ${x.sim}`) : ""}
    ${d.preview.length ? `<h4>Preview</h4>` + d.preview.map((p) => `<div class="pv">${p.page ? `p.${p.page}  ` : ""}${esc(p.text)}</div>`).join("") : ""}
  </div>`;
  $("#detail .close").onclick = () => L.classList.remove("with-detail");
  bindOrganiser(d);
  bindCards($("#detail"));
  $("#detail").querySelectorAll(".lnk").forEach((a) => (a.onclick = () => showDetail(+a.dataset.id)));
  if (graph) { selectedNode = "i" + id; draw(); }
  setTimeout(resizeCanvas, 0);
}

// ---------------------------------------------------------------- in-app viewer (PDFs and images)
let viewing = null;
async function viewFile(id, name, ext, page) {
  if (!fileToken) await refreshStatus();
  viewing = id;
  const src = `/file/${encodeURIComponent(fileToken)}/${id}`;
  const body = $("#viewer-body");
  body.innerHTML = "";
  if ((ext || "").toLowerCase() === ".pdf") {
    const f = document.createElement("iframe");
    f.title = name;
    f.src = src + (page ? `#page=${page}` : "");
    body.appendChild(f);
  } else {
    const img = document.createElement("img");
    img.alt = name;
    img.src = src;
    body.appendChild(img);
  }
  $("#viewer-name").textContent = name + (page ? `  ·  page ${page}` : "");
  $("#viewer-tab").classList.remove("hidden");
  switchTab("viewer");
}
$("#viewer-open").onclick = () => viewing && api("/api/open", { id: viewing });
$("#viewer-download").onclick = () => viewing && download(viewing);
$("#viewer-reveal").onclick = () => viewing && api("/api/reveal", { id: viewing });
$("#viewer-close").onclick = () => {
  $("#viewer-body").innerHTML = ""; viewing = null;
  $("#viewer-tab").classList.add("hidden");
  switchTab("results");
};

// ---------------------------------------------------------------- tabs
function switchTab(t) {
  document.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === t));
  document.querySelectorAll(".pane").forEach((p) => p.classList.toggle("on", p.id === t));
  if (t === "graph") loadGraph();
}
document.querySelectorAll(".tabs button").forEach((b) => (b.onclick = () => switchTab(b.dataset.tab)));

// ---------------------------------------------------------------- start
// ---------------------------------------------------------------- start screen
function showStart() {
  shownGroupKey = null;
  switchTab("results");
  const courses = [], topicNames = [];
  const walk = (n) => { if (n.kind === "subject") courses.push((n.aliases && n.aliases[0]) || n.label); if (n.kind === "topic") topicNames.push(n.label); n.children.forEach(walk); };
  treeData.forEach(walk);
  const ex = [];
  if (courses.length) ex.push(["search", `${courses[0]} unit 3`]);
  if (courses.length > 1) ex.push(["ask", `What do I need to study for ${courses[1]} unit 2?`]);
  if (topicNames.length) ex.push(["search", topicNames[Math.min(2, topicNames.length - 1)]]);
  ex.push(["search", "handwritten notes"], ["search", "logo I generated"], ["search", "receipt"]);
  const groups = [];
  for (const h of Object.values(HEAD)) if (!groups.find((g) => g[0] === h.group)) groups.push([h.group, h.group_name]);
  $("#results").innerHTML = `<div class="start">
    <h2>What are you looking for?</h2>
    <p>Search by a file's name, by what's written inside it or what an image shows, by course and unit, or by topic.
       Switch to <b>Ask AI</b> to ask a question in plain words. Everything stays on this computer.</p>
    <div class="qchips">${ex.map(([m, q]) => `<button class="qchip" data-mode="${m}" data-q="${esc(q)}"><small>${m === "ask" ? "ASK" : "FIND"}</small>${esc(q)}</button>`).join("")}</div>
    <div class="legendbox"><div class="label">Map key — every file is marked with its category's colour</div>
      ${groups.map(([g, name]) => `<span class="${gclass(g)}"><i></i>${esc(name)}</span>`).join("")}</div>
  </div>`;
  $("#results").querySelectorAll(".qchip").forEach((b) => (b.onclick = () => {
    document.querySelector(`.mode button[data-mode="${b.dataset.mode}"]`).click();
    $("#q").value = b.dataset.q;
    $("#qform").requestSubmit();
  }));
}
$(".brand").onclick = showStart;
$(".brand").style.cursor = "pointer";
$(".brand").title = "Back to the start";

(async () => {
  await loadMe();
  try { await loadHeadings(); } catch {}
  await loadTree();
  showStart();
})();
refreshStatus();
setInterval(refreshStatus, 3000);
