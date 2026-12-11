"use strict";
// Network view: one "solar system" per course (course -> units -> files), laid out deterministically,
// with course-to-course bridges whose thickness = number of files with similar content.
// Uses helpers from app.js ($, api, esc, treeData, showDetail, collectItems, lastResultIds).

const cv = $("#canvas"), ctx = cv.getContext("2d");
let graph = null, graphLoaded = false, scope = "courses", showLinks = false;
let view = { x: 0, y: 0, k: 1 }, hover = null, selectedNode = null, focusHub = null, panning = null, downAt = null;
const PALETTE = ["#7aa2f7", "#9ece6a", "#e0af68", "#f7768e", "#bb9af7", "#7dcfff", "#ff9e64", "#73daca", "#e6c384", "#d27e99"];
const HUB_GRAY = "#8a93a3";

function resizeCanvas() {
  const r = cv.getBoundingClientRect();
  if (!r.width) return;
  cv.width = r.width * devicePixelRatio; cv.height = r.height * devicePixelRatio;
  if (graph) draw();
}
window.addEventListener("resize", resizeCanvas);

$("#scope").onchange = (e) => { scope = e.target.value; graphLoaded = false; focusHub = null; selectedNode = null; loadGraph(); };
$("#links").onchange = (e) => { showLinks = e.target.checked; draw(); };
$("#fit").onclick = () => { focusHub = null; selectedNode = null; fitAll(true); renderChips(); };

async function loadGraph() {
  resizeCanvas();
  if (graphLoaded) return;
  graphLoaded = true;
  const g = await api("/api/graph?scope=" + scope);
  layout(g);
  graph = g;
  renderChips();
  fitAll(false);
}

// ---------------------------------------------------------------- layout
function phyllotaxis(list, start, step) {           // even spiral of dots around (0,0)
  list.forEach((n, i) => { const r = start + step * Math.sqrt(i + 1), a = i * 2.39996; n.rx = Math.cos(a) * r; n.ry = Math.sin(a) * r; });
  return list.length ? start + step * Math.sqrt(list.length) : 0;
}

function layout(g) {
  const byId = new Map(g.nodes.map((n) => [n.id, n]));
  g.byId = byId;
  g.nodes.forEach((n) => (n.children = []));
  g.nodes.forEach((n) => { if (n.parent && byId.has(n.parent)) byId.get(n.parent).children.push(n); });
  const hubs = g.nodes.filter((n) => !n.parent);
  let ci = 0;
  hubs.forEach((h) => { h.color = h.kind === "subject" ? PALETTE[ci++ % PALETTE.length] : HUB_GRAY; });

  for (const h of hubs) {
    const groups = h.children.filter((c) => c.kind !== "file");
    const direct = h.children.filter((c) => c.kind === "file");
    const inner = Math.max(40, phyllotaxis(direct, 34, 10) + 24);
    for (const gr of groups) gr.ext = Math.max(22, phyllotaxis(gr.children, 18, 8) + 10);
    const maxExt = Math.max(0, ...groups.map((x) => x.ext));
    const circ = groups.reduce((s, x) => s + 2 * x.ext + 26, 0);
    const R1 = Math.max(inner + maxExt + 26, circ / (2 * Math.PI));
    let acc = 0;
    for (const gr of groups) {
      const a = ((acc + gr.ext + 13) / circ) * Math.PI * 2 - Math.PI / 2;
      acc += 2 * gr.ext + 26;
      gr.rx = Math.cos(a) * R1; gr.ry = Math.sin(a) * R1;
    }
    h.ext = groups.length ? R1 + maxExt + 16 : inner;
  }
  // hubs on a ring (courses first), each given room for its own size
  const gap = 260, circ = hubs.reduce((s, h) => s + 2 * h.ext + gap, 0);
  const R = hubs.length > 1 ? Math.max(circ / (2 * Math.PI), Math.max(...hubs.map((h) => h.ext)) + gap) : 0;
  let acc = 0;
  for (const h of hubs) {
    const a = ((acc + h.ext + gap / 2) / circ) * Math.PI * 2 - Math.PI / 2;
    acc += 2 * h.ext + gap;
    h.x = Math.cos(a) * R; h.y = Math.sin(a) * R;
    const place = (n, px, py) => {
      n.x = px + (n.rx || 0); n.y = py + (n.ry || 0);
      n.color = n.kind === "file" && n.parent === h.id && h.kind === "hub" ? HUB_GRAY : h.color;
      n.hub = h;
      for (const c of n.children) place(c, n.x, n.y);
    };
    for (const c of h.children) place(c, h.x, h.y);
    h.hub = h;
  }
  for (const n of g.nodes) {
    n.r = n.kind === "subject" || n.kind === "hub" ? 15 : n.kind === "unit" || n.kind === "group" ? 7 : n.anchor ? 5.5 : 3.2;
  }
  g.links = g.links.filter((l) => byId.has(l.s) && byId.has(l.t)).map((l) => ({ ...l, a: byId.get(l.s), b: byId.get(l.t) }));
  g.bridges = (g.bridges || []).filter((l) => byId.has(l.s) && byId.has(l.t)).map((l) => ({ ...l, a: byId.get(l.s), b: byId.get(l.t) }));
}

// ---------------------------------------------------------------- view helpers
function setView(cx, cy, ext, animate) {
  const w = cv.clientWidth || 800, h = cv.clientHeight || 600;
  const target = { k: Math.min(w, h) / (2 * ext + 40), x: 0, y: 0 };
  target.k = Math.min(target.k, 4);
  target.x = -cx * target.k; target.y = -cy * target.k;
  if (!animate || document.hidden) { view = target; draw(); return; }
  const from = { ...view }, t0 = performance.now();
  const stepAnim = (t) => {
    const p = Math.min(1, (t - t0) / 350), e = 1 - Math.pow(1 - p, 3);
    view = { k: from.k + (target.k - from.k) * e, x: from.x + (target.x - from.x) * e, y: from.y + (target.y - from.y) * e };
    draw();
    if (p < 1) requestAnimationFrame(stepAnim);
  };
  requestAnimationFrame(stepAnim);
}
function fitAll(animate) {
  if (!graph) return;
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const n of graph.nodes) { x0 = Math.min(x0, n.x); y0 = Math.min(y0, n.y); x1 = Math.max(x1, n.x); y1 = Math.max(y1, n.y); }
  setView((x0 + x1) / 2, (y0 + y1) / 2, Math.max(x1 - x0, y1 - y0) / 2 + 30, animate);
}
function focusOn(hub) {
  focusHub = hub; selectedNode = null;
  renderChips();
  const t = findTreeNode(treeData, treeKey(hub.id));
  if (t) showGroupSide(t);
  setTimeout(() => { resizeCanvas(); setView(hub.x, hub.y, hub.ext, true); }, 30);   // after the side panel has opened
}
const treeKey = (id) => id === "hub-topics" ? "topics" : id === "hub-personal" ? "personal" : id.startsWith("c-") ? id : id;

function renderChips() {
  const el = $("#chips");
  if (!graph) { el.innerHTML = ""; return; }
  el.innerHTML = graph.nodes.filter((n) => !n.parent).map((h) =>
    `<button class="chip-btn${focusHub === h ? " on" : ""}" data-id="${esc(h.id)}"><i style="background:${h.color}"></i>${esc(h.label.replace(/\s*\(.*\)$/, ""))}</button>`).join("");
  el.querySelectorAll(".chip-btn").forEach((b) => (b.onclick = () => focusOn(graph.byId.get(b.dataset.id))));
}

// ---------------------------------------------------------------- drawing
function draw() {
  if (!graph) return;
  const dpr = devicePixelRatio, k = view.k;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, cv.width, cv.height);
  ctx.setTransform(k * dpr, 0, 0, k * dpr, cv.width / 2 + view.x * dpr, cv.height / 2 + view.y * dpr);
  const sel = selectedNode && graph.byId.get(selectedNode);
  const dimmed = (n) => focusHub && n.hub !== focusHub;

  // course-to-course bridges (shared content)
  if (!sel) for (const l of graph.bridges) {
    const hot = !focusHub || l.a === focusHub || l.b === focusHub;
    const mx = (l.a.x + l.b.x) / 2 * 0.75, my = (l.a.y + l.b.y) / 2 * 0.75;   // bow toward the centre
    ctx.globalAlpha = hot ? 0.45 : 0.08;
    ctx.strokeStyle = "#7aa2f7";
    ctx.lineWidth = (1.5 + Math.log2(l.count) * 2) / k;
    ctx.beginPath(); ctx.moveTo(l.a.x, l.a.y); ctx.quadraticCurveTo(mx, my, l.b.x, l.b.y); ctx.stroke();
    if (hot) {
      ctx.globalAlpha = 0.9; ctx.fillStyle = "#c0caf5"; ctx.font = `${12 / k}px Bahnschrift, "Segoe UI", sans-serif`; ctx.textAlign = "center";
      const tx = 0.25 * l.a.x + 0.5 * mx + 0.25 * l.b.x, ty = 0.25 * l.a.y + 0.5 * my + 0.25 * l.b.y;
      ctx.fillText(`${l.count} similar file${l.count > 1 ? "s" : ""}`, tx, ty);
    }
  }
  // tree spokes
  ctx.lineWidth = 1 / k;
  for (const n of graph.nodes) {
    if (!n.parent) continue;
    const p = graph.byId.get(n.parent);
    ctx.globalAlpha = dimmed(n) ? 0.04 : n.kind === "file" ? 0.18 : 0.4;
    ctx.strokeStyle = n.color;
    ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(n.x, n.y); ctx.stroke();
  }
  // content links (similar / versions): on demand, for the focused course, or for the selected file
  const neigh = new Set();
  for (const l of graph.links) {
    const touchesSel = sel && (l.a === sel || l.b === sel);
    const touchesHub = focusHub && (l.a.hub === focusHub || l.b.hub === focusHub);
    if (!(showLinks || touchesSel || touchesHub)) continue;
    if (touchesSel) { neigh.add(l.a); neigh.add(l.b); }
    const cross = l.a.hub !== l.b.hub;
    ctx.globalAlpha = touchesSel ? 0.95 : cross ? 0.55 : 0.25;
    ctx.strokeStyle = l.kind === "version" ? "#e0af68" : cross ? "#c0caf5" : "#7aa2f7";
    ctx.lineWidth = (touchesSel ? 1.8 : 1) / k;
    ctx.setLineDash(l.kind === "similar" ? [4 / k, 3 / k] : []);
    ctx.beginPath(); ctx.moveTo(l.a.x, l.a.y); ctx.lineTo(l.b.x, l.b.y); ctx.stroke();
  }
  ctx.setLineDash([]);
  // nodes
  for (const n of graph.nodes) {
    const dim = (dimmed(n) && !neigh.has(n)) || (sel && n !== sel && !neigh.has(n) && n.kind === "file");
    ctx.globalAlpha = dim ? 0.18 : 1;
    const r = Math.max(n.r, (n.kind === "file" ? 1.8 : 4) / k);
    ctx.fillStyle = n.kind === "subject" || n.kind === "hub" ? "#0f1115" : n.color;
    ctx.beginPath(); ctx.arc(n.x, n.y, r, 0, Math.PI * 2); ctx.fill();
    if (n.kind === "subject" || n.kind === "hub" || n.kind === "unit" || n.kind === "group") {
      ctx.strokeStyle = n.color; ctx.lineWidth = (n.kind === "unit" || n.kind === "group" ? 1.5 : 3) / k; ctx.stroke();
    }
    if (n.kind === "file" && lastResultIds.has(+n.id.slice(1))) {
      ctx.strokeStyle = "#ffffff"; ctx.lineWidth = 2 / k;
      ctx.beginPath(); ctx.arc(n.x, n.y, r + 4 / k, 0, Math.PI * 2); ctx.stroke();
    }
    if (n === sel || n === hover) {
      ctx.strokeStyle = "#ffffff"; ctx.lineWidth = 2 / k;
      ctx.beginPath(); ctx.arc(n.x, n.y, r + 3 / k, 0, Math.PI * 2); ctx.stroke();
    }
  }
  // labels (constant on-screen size)
  ctx.textAlign = "center";
  for (const n of graph.nodes) {
    const big = n.kind === "subject" || n.kind === "hub";
    const mid = n.kind === "unit" || n.kind === "group";
    const inFocus = focusHub && n.hub === focusHub;
    const show = big || n === hover || n === sel || neigh.has(n) ||
      (mid && (k > 0.45 || inFocus)) || (n.kind === "file" && k > 2.4);
    if (!show) continue;
    const dim = dimmed(n) && !neigh.has(n);
    const scale = window.textScale || 1;   // follows the text-size setting
    const fs = (big ? 15.5 : mid ? 12.5 : 11.5) * scale;
    ctx.font = big ? `600 ${fs / k}px Bahnschrift, "Segoe UI", sans-serif` : `${mid ? 600 : 400} ${fs / k}px "Segoe UI Variable Text", "Segoe UI", sans-serif`;
    const maxLen = big ? 40 : mid ? 30 : 34;
    // zoomed out: course short names (CEC, DSP…) so neighbouring labels never collide
    const text = big && n.short && k < 0.7 && n !== hover && focusHub !== n ? n.short : n.label;
    const label = text.length > maxLen ? text.slice(0, maxLen - 1) + "…" : text;
    const y = n.y - Math.max(n.r, 4 / k) - 5 / k;
    ctx.globalAlpha = dim ? 0.3 : 1;
    ctx.lineWidth = 3.5 / k; ctx.strokeStyle = "#0f1115"; ctx.strokeText(label, n.x, y);
    ctx.fillStyle = big ? "#ffffff" : mid ? n.color : "#d5dae3";
    ctx.fillText(label, n.x, y);
  }
  ctx.globalAlpha = 1;
}

// ---------------------------------------------------------------- interaction
function toWorld(px, py) { return [(px - cv.clientWidth / 2 - view.x) / view.k, (py - cv.clientHeight / 2 - view.y) / view.k]; }
function pick(ev) {
  const r = cv.getBoundingClientRect();
  const [wx, wy] = toWorld(ev.clientX - r.left, ev.clientY - r.top);
  let best = null, bd = Infinity;
  for (const n of graph.nodes) {
    const d = Math.hypot(n.x - wx, n.y - wy), reach = Math.max(n.r, 7 / view.k);
    if (d < reach && d < bd) { best = n; bd = d; }
  }
  return best;
}
cv.addEventListener("wheel", (ev) => {
  ev.preventDefault();
  const r = cv.getBoundingClientRect();
  const mx = ev.clientX - r.left - cv.clientWidth / 2, my = ev.clientY - r.top - cv.clientHeight / 2;
  const nk = Math.min(12, Math.max(0.05, view.k * Math.exp(-ev.deltaY * 0.0015)));
  view.x = mx - (mx - view.x) * (nk / view.k); view.y = my - (my - view.y) * (nk / view.k); view.k = nk;
  draw();
}, { passive: false });
cv.addEventListener("mousedown", (ev) => { if (!graph) return; downAt = [ev.clientX, ev.clientY]; panning = { x: ev.clientX - view.x, y: ev.clientY - view.y }; cv.style.cursor = "grabbing"; });
window.addEventListener("mousemove", (ev) => {
  if (!graph) return;
  if (panning && downAt && Math.hypot(ev.clientX - downAt[0], ev.clientY - downAt[1]) > 3) { view.x = ev.clientX - panning.x; view.y = ev.clientY - panning.y; draw(); return; }
  if (ev.target !== cv) return;
  const n = pick(ev);
  if (n !== hover) { hover = n; draw(); }
  const tip = $("#tip");
  if (n) {
    const r = cv.getBoundingClientRect();
    const where = n.kind === "file" && n.parent ? graph.byId.get(n.parent).label : n.children.length ? `${n.children.length} items` : "";
    tip.style.display = "block"; tip.style.left = ev.clientX - r.left + 14 + "px"; tip.style.top = ev.clientY - r.top + 44 + "px";
    tip.innerHTML = `<b>${esc(n.label)}</b>${where ? `<br><span class="muted">${esc(where)}</span>` : ""}`;
  } else tip.style.display = "none";
});
window.addEventListener("mouseup", (ev) => {
  const moved = downAt && Math.hypot(ev.clientX - downAt[0], ev.clientY - downAt[1]) > 3;
  if (!moved && graph && ev.target === cv) {
    const n = pick(ev);
    if (!n) { selectedNode = null; draw(); }
    else if (n.kind === "file") { selectedNode = n.id; draw(); showDetail(+n.id.slice(1)); }
    else if (!n.parent) focusOn(n);
    else {   // unit / group: zoom to it and list its files
      focusHub = n.hub; selectedNode = null; renderChips();
      setView(n.x, n.y, Math.max(n.ext || 40, 60), true);
      const t = findTreeNode(treeData, n.id); if (t) showGroupSide(t);
      setTimeout(() => { resizeCanvas(); setView(n.x, n.y, Math.max(n.ext || 40, 60), true); }, 30);
    }
  }
  panning = null; downAt = null; cv.style.cursor = "grab";
});
window.addEventListener("keydown", (e) => { if (e.key === "Escape" && graph && $("#graph").classList.contains("on")) $("#fit").click(); });

function findTreeNode(list, key) {
  for (const n of list) {
    if (n.key === key || (key.startsWith("c-") && (n.key === "b-" + key.slice(2) || n.key === "f-" + key.slice(2)))) return n;
    const f = findTreeNode(n.children, key); if (f) return f;
  }
  return null;
}
function showGroupSide(n) {
  const items = collectItems(n);
  $(".layout").classList.add("with-detail");
  $("#detail").innerHTML = `<div class="inner"><button class="close">×</button><h3>${esc(n.label)}</h3><div class="path">${items.length} files</div>
    ${n.topics && n.topics.length ? `<div class="topics">${n.topics.map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div>` : ""}
    ${items.map((i) => `<a class="lnk" data-id="${i.id}">${i.anchor ? "⚓ " : ""}${esc(i.name)}<small>${esc(i.place || "")}</small></a>`).join("")}</div>`;
  $("#detail .close").onclick = () => { $(".layout").classList.remove("with-detail"); setTimeout(resizeCanvas, 0); };
  $("#detail").querySelectorAll(".lnk").forEach((a) => (a.onclick = () => { selectedNode = "i" + a.dataset.id; draw(); showDetail(+a.dataset.id); }));
  setTimeout(resizeCanvas, 0);
}
