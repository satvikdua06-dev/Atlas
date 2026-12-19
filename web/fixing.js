"use strict";
// Making Atlas easy to correct: the "Wrong place?" dialog, a right-click menu on files, rules in plain words,
// Settings and the welcome guide. Uses $, esc, api, loadTree, showDetail, switchTab, organiserBlock and
// bindOrganiser from app.js / organiser.js.

// ---------------------------------------------------------------- a small dialog
function openModal(html, { wide = false, onClose } = {}) {
  const opener = document.activeElement;
  const back = document.createElement("div");
  back.className = "modal-back";
  back.innerHTML = `<div class="modal${wide ? " wide" : ""}" role="dialog" aria-modal="true">
    <button class="close" title="Close" aria-label="Close">×</button>${html}</div>`;
  document.body.appendChild(back);
  const box = $(".modal", back);
  const close = () => {
    back.remove();
    document.removeEventListener("keydown", onKey);
    if (onClose) onClose();
    if (opener && opener.focus) opener.focus();
  };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", onKey);
  back.addEventListener("mousedown", (e) => { if (e.target === back) close(); });
  $(".close", box).onclick = close;
  box.close = close;
  setTimeout(() => { const f = box.querySelector("select, input, textarea, button:not(.close)"); if (f) f.focus(); }, 0);
  return box;
}

// ---------------------------------------------------------------- Wrong place?
async function openWrongPlace(id) {
  const d = await api("/api/item?id=" + id);
  if (d.error) return;
  await getHeadings();
  const where = [d.category && d.category.name, d.place, ...(d.topics || []).map((t) => "# " + t.name)].filter(Boolean);
  const box = openModal(`<h3>Where does <span class="fname">${esc(d.name)}</span> belong?</h3>
    <div class="now"><span class="label">Now</span> ${where.map((w) => `<span class="chip">${esc(w)}</span>`).join("") || '<span class="muted">nowhere yet</span>'}</div>
    <p class="muted small">${isAdmin() ? `Change any of these. Atlas changes just this file unless you tick <b>Remember for similar files</b>.`
      : `Pick where it belongs. Your choice goes to the admin, and the file moves once they approve it.`}</p>
    ${await organiserBlock(d, { compact: true })}`);
  box.onDone = async () => {
    box.close();
    await loadTree();
    if ($(".layout").classList.contains("with-detail")) showDetail(id);
  };
  box.onCancel = () => box.close();
  bindOrganiser(d, box);
}

// ---------------------------------------------------------------- right-click menu on a file
function showMenu(x, y, entries) {
  closeMenu();
  const m = document.createElement("div");
  m.className = "ctxmenu";
  m.setAttribute("role", "menu");
  m.innerHTML = entries.map((e, i) => `<button role="menuitem" data-i="${i}">${esc(e.label)}</button>`).join("");
  document.body.appendChild(m);
  const r = m.getBoundingClientRect();
  m.style.left = Math.min(x, innerWidth - r.width - 8) + "px";
  m.style.top = Math.min(y, innerHeight - r.height - 8) + "px";
  m.querySelectorAll("button").forEach((b) => (b.onclick = () => { closeMenu(); entries[+b.dataset.i].run(); }));
  $("button", m).focus();
  setTimeout(() => document.addEventListener("mousedown", closeMenuOutside), 0);
  m.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeMenu();
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const bs = [...m.querySelectorAll("button")];
      const k = bs.indexOf(document.activeElement);
      bs[(k + (e.key === "ArrowDown" ? 1 : bs.length - 1)) % bs.length].focus();
    }
  });
}
function closeMenu() { document.querySelectorAll(".ctxmenu").forEach((m) => m.remove()); document.removeEventListener("mousedown", closeMenuOutside); }
function closeMenuOutside(e) { if (!e.target.closest(".ctxmenu")) closeMenu(); }

function fileMenu(e, item) {
  e.preventDefault();
  const entries = canFix(item.id) ? [{ label: "Wrong place?", run: () => openWrongPlace(item.id) }] : [];
  if (canView(item.ext)) entries.push({ label: "View", run: () => viewFile(item.id, item.name, item.ext, 0) });
  if (ME.local && isAdmin()) entries.push({ label: "Open", run: () => api("/api/open", { id: item.id }) },
                             { label: "Show in folder", run: () => api("/api/reveal", { id: item.id }) });
  if (ME.shared && item.cat !== "folder") entries.push({ label: "Download", run: () => download(item.id) });
  if (entries.length) showMenu(e.clientX, e.clientY, entries);
}

// ---------------------------------------------------------------- rules in plain words
const FIELD_LABEL = { description: "What it's about", name: "File name", kind: "What Atlas thinks it is",
                      extension: "File type", folder: "Folder" };
const OP_LABEL = { contains: "contains", starts_with: "starts with", equals: "is" };
const TARGET_LABEL = { category: "Category", topic: "Topic", course: "Course or unit" };

async function renderRules(host) {
  const data = await api("/api/rules");
  const rules = data.rules;
  host.innerHTML = `<div class="heading"><h2>Rules</h2><span class="muted small">Atlas follows these for every file, old and new</span>
      <span class="spacer"></span><button class="btn primary" id="rule-new">New rule</button></div>
    ${rules.length ? `<div class="rulelist">${rules.map((r) => `<div class="rule${r.enabled ? "" : " off"}">
        <div class="sent">If <b>${esc(FIELD_LABEL[r.field] || r.field)}</b> ${esc(r.field === "description" && r.op === "contains" ? "mentions" : OP_LABEL[r.op] || r.op)} “${esc(r.value)}”
          → put in <b>${esc(r.target_name || r.target)}</b>${r.target_type === "topic" ? ' <span class="muted small">(topic)</span>' : ""}
          ${r.basis === "name" ? '<div class="muted small">Looks at the name, so a file whose content clearly says otherwise can go elsewhere.</div>' : ""}</div>
        <span class="cnt">${r.count} file${r.count === 1 ? "" : "s"}</span>
        <div class="acts"><button class="btn" data-edit="${r.id}">Edit</button>
          <button class="btn" data-tog="${r.id}">${r.enabled ? "Turn off" : "Turn on"}</button>
          <button class="btn" data-del="${r.id}">Delete</button></div></div>`).join("")}</div>`
      : `<div class="empty">No rules yet. A rule says where a kind of file always goes, for example<br>“files named IMG… go in Photos”. Click <b>New rule</b> to make one.</div>`}`;
  const redo = async () => { await loadTree(); renderRules(host); };
  $("#rule-new", host).onclick = () => ruleBuilder(null, data.targets, redo);
  host.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => ruleBuilder(rules.find((r) => r.id === +b.dataset.edit), data.targets, redo)));
  host.querySelectorAll("[data-tog]").forEach((b) => (b.onclick = async () => { await api("/api/rules", { action: "toggle", id: +b.dataset.tog }); redo(); }));
  host.querySelectorAll("[data-del]").forEach((b) => (b.onclick = async () => {
    if (confirm("Delete this rule? Files it placed go back to where Atlas would put them.")) { await api("/api/rules", { action: "delete", id: +b.dataset.del }); redo(); }
  }));
}

function targetOptions(targets, type, selected) {
  if (type === "category") {
    const groups = {};
    targets.category.forEach((c) => (groups[c.group] = groups[c.group] || []).push(c));
    return Object.entries(groups).map(([g, list]) => `<optgroup label="${esc(g)}">${list.map((c) =>
      `<option value="${esc(c.id)}"${String(c.id) === String(selected) ? " selected" : ""}>${esc(c.name)}</option>`).join("")}</optgroup>`).join("");
  }
  const list = type === "topic" ? targets.topic.map((t) => ({ v: t.id, n: t.name })) : targets.course.map((c) => ({ v: c.target, n: c.name }));
  if (!list.length) return `<option value="">(none yet)</option>`;
  return list.map((x) => `<option value="${esc(x.v)}"${String(x.v) === String(selected) ? " selected" : ""}>${esc(x.n)}</option>`).join("");
}

function ruleBuilder(rule, targets, onSaved) {
  const r = rule || { field: "description", op: "contains", value: "", target_type: "category", target: "" };
  const box = openModal(`<h3>${rule ? "Edit rule" : "New rule"}</h3>
    <label class="label" for="rb-say">Say it in your own words</label>
    <div class="row"><input id="rb-say" placeholder="e.g. payment screenshots go in Payment proofs"><button class="btn" id="rb-understand">Fill in</button></div>
    <div id="rb-msg" class="muted small"></div>
    <div class="label">Or pick the parts</div>
    <div class="rulegrid">
      <span>If</span><select id="rb-field">${Object.entries(FIELD_LABEL).map(([k, v]) => `<option value="${k}"${k === r.field ? " selected" : ""}>${esc(v)}</option>`).join("")}</select>
      <select id="rb-op">${Object.entries(OP_LABEL).map(([k, v]) => `<option value="${k}"${k === r.op ? " selected" : ""}>${esc(v)}</option>`).join("")}</select>
      <input id="rb-value" value="${esc(r.value)}" placeholder="a word or phrase">
      <span>Put in</span><select id="rb-type">${Object.entries(TARGET_LABEL).map(([k, v]) => `<option value="${k}"${k === r.target_type ? " selected" : ""}>${esc(v)}</option>`).join("")}</select>
      <select id="rb-target" class="wide">${targetOptions(targets, r.target_type, r.target)}</select>
    </div>
    <div id="rb-prev" class="rprev muted small"></div>
    <div class="row"><button class="btn primary" id="rb-save">Save rule</button><button class="btn" id="rb-cancel">Cancel</button></div>`, { wide: true });
  const q = (s) => $(s, box);
  const current = () => ({ field: q("#rb-field").value, op: q("#rb-op").value, value: q("#rb-value").value.trim(),
                           target_type: q("#rb-type").value, target: q("#rb-target").value });
  let timer = 0;
  const preview = () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const c = current();
      if (!c.value) { q("#rb-prev").textContent = "Type a word to see which files it matches."; return; }
      const p = await api("/api/rules", { action: "preview", rule: c });
      q("#rb-prev").innerHTML = `This rule matches <b>${p.count}</b> file${p.count === 1 ? "" : "s"} now` +
        (p.count ? `: ${p.sample.map(esc).join(" · ")}${p.count > p.sample.length ? " …" : ""}` : ".");
    }, 250);
  };
  q("#rb-type").onchange = () => { q("#rb-target").innerHTML = targetOptions(targets, q("#rb-type").value, ""); preview(); };
  ["#rb-field", "#rb-op", "#rb-target"].forEach((s) => (q(s).onchange = preview));
  q("#rb-value").oninput = preview;
  const understand = async () => {
    const text = q("#rb-say").value.trim();
    if (!text) return;
    q("#rb-msg").textContent = "Working it out…";
    const out = await api("/api/rules", { action: "parse", text });
    if (out.error) { q("#rb-msg").textContent = out.error; return; }
    const g = out.rule;
    q("#rb-field").value = g.field; q("#rb-op").value = g.op; q("#rb-value").value = g.value;
    q("#rb-type").value = g.target_type; q("#rb-target").innerHTML = targetOptions(targets, g.target_type, g.target);
    q("#rb-msg").textContent = "Filled in below. Check it, then Save rule.";
    preview();
  };
  q("#rb-understand").onclick = understand;
  q("#rb-say").onkeydown = (e) => { if (e.key === "Enter") understand(); };
  q("#rb-cancel").onclick = () => box.close();
  q("#rb-save").onclick = async () => {
    const c = current();
    if (!c.value || !c.target) { q("#rb-prev").textContent = "Fill in a word to look for and where to put the files."; return; }
    if (rule) await api("/api/rules", { action: "update", rule: { ...c, id: rule.id, enabled: rule.enabled } });
    else await api("/api/rules", { action: "create", rule: c });
    box.close();
    onSaved();
  };
  preview();
}

// ---------------------------------------------------------------- Settings
async function showSettings() {
  switchTab("results");
  shownGroupKey = null;
  const s = await api("/api/settings");
  const v = s.values;
  const words = [...(v.private_words || [])];
  const R = $("#results");
  R.innerHTML = `<div class="heading"><h2>Settings</h2></div>
    <div class="settings">
      <label class="label" for="st-root">Folder to organise</label>
      <div class="row"><input id="st-root" value="${esc(v.root)}">${window.pywebview ? `<button class="btn" id="st-browse">Browse…</button>` : ""}</div>
      <div class="muted small">Atlas lists and reads the files in this folder. Changing it re-scans; files from the old folder leave the list.</div>

      <label class="label" for="st-mb">Large files</label>
      <div class="row">Files bigger than <input id="st-mb" type="number" min="10" max="100000" value="${v.max_read_mb}" class="num"> MB are listed by name only, not read.</div>

      <label class="label" for="st-watch">New downloads</label>
      <div class="row">Check for new files every <input id="st-watch" type="number" min="3" max="3600" value="${v.watch_seconds}" class="num"> seconds.</div>

      <label class="check"><input type="checkbox" id="st-ocr"${v.auto_ocr ? " checked" : ""}> Read scanned pages and handwriting automatically</label>

      <label class="label" for="st-word">Private words</label>
      <div class="muted small">A file whose name contains one of these is listed by name only. Atlas never reads it.</div>
      <div class="chips" id="st-words"></div>
      <div class="row"><input id="st-word" placeholder="add a word, e.g. salary"><button class="btn" id="st-addword">Add</button></div>

      <div id="st-models-wrap" class="hidden"><label class="label">AI quality</label><div id="st-models"></div></div>
      <details class="adv" id="st-adv"><summary class="label">Advanced: AI models</summary>
        <div class="muted small">Atlas only talks to AI running on this computer.</div>
        <label class="small" for="st-url">AI server address</label><input id="st-url" value="${esc(v.llm_base_url)}">
        <label class="small" for="st-chat">Chat model</label><input id="st-chat" value="${esc(v.chat_model)}">
        <label class="small" for="st-embed">Search model</label><input id="st-embed" value="${esc(v.embed_model)}">
        <label class="small" for="st-vision">Image model</label><input id="st-vision" value="${esc(v.vision_model)}">
      </details>

      ${s.can_switch ? switchSection(document.body.classList.contains("is-shared")) : ""}

      <label class="label">Changes on disk</label>
      <div class="muted small">Folders Atlas made real. Undo puts the files back where they were.</div>
      <div id="st-disk" class="rulelist"></div>

      <div id="st-msg" class="msg" role="status"></div>
      <div class="row"><button class="btn primary" id="st-save">Save</button>
        <button class="btn" id="st-rescan">Re-scan everything</button>
        <button class="btn" id="st-guide">Show the welcome guide</button></div>
    </div>`;
  const drawWords = () => {
    $("#st-words").innerHTML = words.map((w, i) => `<span class="chip">${esc(w)}<button data-w="${i}" title="Remove">×</button></span>`).join("") || '<span class="muted small">none</span>';
    R.querySelectorAll("[data-w]").forEach((b) => (b.onclick = () => { words.splice(+b.dataset.w, 1); drawWords(); }));
  };
  drawWords();
  renderDiskChanges($("#st-disk"));
  if (v.ai_backend === "builtin") {
    $("#st-models-wrap").classList.remove("hidden");
    $("#st-adv").classList.add("hidden");
    modelPicker($("#st-models"));
  }
  const addWord = () => { const w = $("#st-word").value.trim(); if (w && !words.includes(w)) words.push(w); $("#st-word").value = ""; drawWords(); };
  $("#st-addword").onclick = addWord;
  $("#st-word").onkeydown = (e) => { if (e.key === "Enter") addWord(); };
  if ($("#st-browse")) $("#st-browse").onclick = async () => { const p = await window.pywebview.api.pick_folder(); if (p) $("#st-root").value = p; };
  $("#st-rescan").onclick = async () => { await api("/api/reindex", { structure: true }); msg("Re-scanning the whole folder. This runs in the background.", "ok"); refreshStatus(); };
  $("#st-guide").onclick = () => showGuide(v);
  bindSwitch(R);
  const msg = (t, kind) => { const m = $("#st-msg"); m.textContent = t; m.className = "msg " + (kind || ""); };
  $("#st-save").onclick = async () => {
    const want = { root: $("#st-root").value.trim(), max_read_mb: +$("#st-mb").value, watch_seconds: +$("#st-watch").value,
                   auto_ocr: $("#st-ocr").checked, private_words: words };
    if (v.ai_backend !== "builtin") Object.assign(want, { llm_base_url: $("#st-url").value.trim(),
                   chat_model: $("#st-chat").value.trim(), embed_model: $("#st-embed").value.trim(), vision_model: $("#st-vision").value.trim() });
    const changes = Object.fromEntries(Object.entries(want).filter(([k, x]) => JSON.stringify(x) !== JSON.stringify(v[k])));
    if (!Object.keys(changes).length) return msg("Nothing changed.");
    if (changes.root && !confirm(`Organise ${changes.root} instead of ${v.root}? Files from the old folder leave the list (your rules stay).`)) return;
    const out = await api("/api/settings", { changes });
    if (out.error) return msg(out.error, "bad");
    Object.assign(v, out.values);
    msg(changes.root || changes.max_read_mb || changes.private_words ? "Saved. Atlas is updating the list in the background." : "Saved.", "ok");
    refreshStatus();
  };
}

// ---------------------------------------------------------------- personal <-> shared Atlas
function switchSection(isShared) {
  return isShared
    ? `<label class="label">Personal Atlas</label>
       <div class="muted small">Close the shared Atlas and reopen your own. People on the network can't sign in until you switch back.</div>
       <div class="row"><button class="btn" data-switch="personal">Switch to my personal Atlas</button></div>`
    : `<label class="label">Share with people on my network</label>
       <div class="muted small">The shared Atlas has its own folder (Documents\\AtlasShared), its own list and its own accounts. Your own files stay private.</div>
       <div class="row"><button class="btn" data-switch="shared">Switch to the shared Atlas</button></div>`;
}

function bindSwitch(scope) {
  scope.querySelectorAll("[data-switch]").forEach((b) => (b.onclick = async () => {
    const to = b.dataset.switch;
    const ask = to === "shared"
      ? "Close this Atlas and reopen as the shared Atlas? People on the same network can then sign in. Next time File Atlas opens as the shared one, until you switch back."
      : "Close the shared Atlas and reopen your personal one? People signed in from other devices lose access until you switch back.";
    if (!confirm(ask)) return;
    const out = await api("/api/switch_mode", { to });
    if (out.error) return alert(out.error);
    document.body.innerHTML = `<div class="switching"><h2>Switching to the ${to} Atlas…</h2><p class="muted">This window closes and File Atlas reopens in a few seconds.</p></div>`;
  }));
}

// ---------------------------------------------------------------- welcome guide (first start)
function showGuide(values) {
  let step = 0;
  let root = values.root;
  const box = openModal(`<div id="g-body"></div>
    <div class="row guide-nav"><span class="dots" id="g-dots"></span><span class="spacer"></span>
      <button class="btn" id="g-back">Back</button><button class="btn primary" id="g-next">Next</button></div>`, { wide: true });
  const builtin = values.ai_backend === "builtin";
  const screens = [
    () => `<h3>File Atlas keeps your downloads findable</h3>
      <p>It reads what is in each file, then sorts it into <b>topics</b> (like a course or a project) and <b>categories</b> (like Photos or Receipts).</p>
      <p>Search by what you remember, “the ONGC logo I made”, or ask a question about your files.</p>
      <p class="muted">Everything stays on this computer. Atlas never moves or changes your files unless you ask it to.</p>`,
    () => `<h3>Which folder should Atlas organise?</h3>
      <div class="row"><input id="g-root" value="${esc(root)}">${window.pywebview ? `<button class="btn" id="g-browse">Browse…</button>` : ""}</div>
      <p class="muted small">Most people choose Downloads. You can change this later in Settings.</p>
      <div id="g-msg" class="msg"></div>`,
    ...(builtin ? [() => `<h3>Choose the AI that runs on this computer</h3>
      <p class="muted small">Atlas reads and sorts your files with AI that runs here, on your own computer. Pick one; you can change it later in Settings.</p>
      <div id="g-models"></div>`] : []),
    () => `<h3>When Atlas gets something wrong</h3>
      <p>Click <b>Wrong place?</b> on any file, or right-click it in the list on the left. Pick where it belongs.</p>
      <p>Tick <b>Remember for similar files</b> and Atlas learns from it. For a fixed rule, like “files named IMG… are photos”, open <b>Rules</b>.</p>
      <p class="muted">Once your files are sorted, Atlas offers a short tour of the screen. Click <b>?</b> at the top to see it any time.</p>`,
  ];
  const draw = () => {
    $("#g-body", box).innerHTML = screens[step]();
    $("#g-dots", box).innerHTML = screens.map((_, i) => `<i class="${i === step ? "on" : ""}"></i>`).join("");
    $("#g-back", box).classList.toggle("hidden", step === 0);
    $("#g-next", box).textContent = step === screens.length - 1 ? "Start" : "Next";
    if ($("#g-models", box)) modelPicker($("#g-models", box));
    const b = $("#g-browse", box);
    if (b) b.onclick = async () => { const p = await window.pywebview.api.pick_folder(); if (p) $("#g-root", box).value = p; };
  };
  $("#g-back", box).onclick = () => { step--; draw(); };
  $("#g-next", box).onclick = async () => {
    if (step === 1) {
      root = $("#g-root", box).value.trim();
      if (root !== values.root) {
        const out = await api("/api/settings", { changes: { root } });
        if (out.error) { $("#g-msg", box).textContent = out.error; $("#g-msg", box).className = "msg bad"; return; }
        values.root = root;
      }
    }
    if (step < screens.length - 1) { step++; return draw(); }
    if (!values.setup_done) await api("/api/settings", { changes: { setup_done: true } });
    values.setup_done = true;
    box.close();
    await api("/api/reindex", {});
    refreshStatus();
  };
  draw();
}

$("#settings").onclick = showSettings;
api("/api/settings").then((s) => { if (!s.limited && !s.values.setup_done && s.index_empty) showGuide(s.values); });

// ---------------------------------------------------------------- make it real (move files into real folders)
const REAL_KINDS = new Set(["topic", "subject", "unit", "heading"]);
let realCache = null;
var lastShownNode = null;          // the topic / course / category shown in the middle (set by showGroup)
function refreshRealBar() { if (lastShownNode && $("#realbar")) realBar(lastShownNode); }
async function realInfo(fresh) {
  if (!realCache || fresh) realCache = await api("/api/real");
  return realCache;
}

// The bar under a topic / course / unit / category heading: make it real, or show where its real folder is.
async function realBar(n) {
  const host = $("#realbar");
  if (!host || !n.okey || !REAL_KINDS.has(n.kind) || !isAdmin()) return;
  const info = await realInfo();
  const path = info.folders[n.okey];
  if (!path) {
    host.innerHTML = `<button class="btn" id="make-real" title="Move these files into a folder on disk">Make this a real folder</button>`;
    $("#make-real").onclick = () => makeReal(n.okey);
    return;
  }
  host.innerHTML = `<span class="realtag" title="${esc(path)}">▣ Real folder: ${esc(path)}</span>`;
  const p = await api("/api/real", { action: "plan", container: n.okey, dest: path });
  const waiting = (p.rows || []).filter((r) => r.action !== "skip").length;
  if (waiting && $("#realbar") === host) {
    host.insertAdjacentHTML("beforeend", ` <button class="btn" id="move-new">${waiting} file${waiting === 1 ? "" : "s"} belong here: move them</button>`);
    $("#move-new").onclick = () => makeReal(n.okey, path);
  }
}

async function makeReal(container, dest) {
  const p = await api("/api/real", { action: "plan", container, dest });
  if (p.error) return alert(p.error);
  const move = p.rows.filter((r) => r.action === "move" && !r.also.length);
  const shared = p.rows.filter((r) => r.action === "move" && r.also.length);
  const filed = p.rows.filter((r) => r.action === "link");
  const skip = p.rows.filter((r) => r.action === "skip");
  const rel = (r) => r.dst.slice(p.dest.length + 1);
  const box = openModal(`<h3>Make “${esc(p.label)}” a real folder</h3>
    <p class="muted small">Atlas moves these files on disk into the folder below. You can undo it afterwards.</p>
    <label class="label" for="rf-dest">Folder</label>
    <div class="row"><input id="rf-dest" value="${esc(p.dest)}"><button class="btn" id="rf-redo">Update</button></div>
    ${move.length ? `<h4>Will move (${move.length})</h4><div class="rlist">${move.map((r) => `<div>${esc(r.name)} <span class="muted small">→ ${esc(rel(r))}</span></div>`).join("")}</div>` : ""}
    ${shared.length ? `<h4>Also in other places (${shared.length})</h4>
      <p class="muted small">A file can live in one folder. Keep it here, or leave it for the other place to get when you make that one real.</p>
      <div class="row"><button class="btn" id="rf-allhere">Keep all of these here</button></div>
      <div class="rlist">${shared.map((r) => `<div class="pick"><span>${esc(r.name)}</span><select data-id="${r.id}">
        <option value="move">Here: ${esc(p.label)}</option>${r.also.map((a) => `<option value="skip">Leave for ${esc(a.label)}</option>`).join("")}</select></div>`).join("")}</div>` : ""}
    ${filed.length ? `<h4>Already in another real folder (${filed.length})</h4>
      <p class="muted small"><b>Link</b> shows the same file in both folders without using more space: edit one and both change. <b>Copy</b> makes a separate copy.</p>
      <div class="rlist">${filed.map((r) => `<div class="pick"><span>${esc(r.name)} <span class="muted small">${esc(r.reason)}</span></span><select data-id="${r.id}">
        <option value="link">Link here</option><option value="copy">Copy here</option><option value="skip">Skip</option></select></div>`).join("")}</div>` : ""}
    ${skip.length ? `<h4>Not moved (${skip.length})</h4><div class="rlist muted">${skip.map((r) => `<div>${esc(r.name)} <span class="small">— ${esc(r.reason)}</span></div>`).join("")}</div>` : ""}
    <div id="rf-msg" class="msg"></div>
    <div class="row"><button class="btn primary" id="rf-go"${move.length + shared.length + filed.length ? "" : " disabled"}>Move files</button><button class="btn" id="rf-cancel">Cancel</button></div>`, { wide: true });
  $("#rf-cancel", box).onclick = () => box.close();
  $("#rf-redo", box).onclick = () => { box.close(); makeReal(container, $("#rf-dest", box).value.trim()); };
  const all = $("#rf-allhere", box);
  if (all) all.onclick = () => box.querySelectorAll(".pick select").forEach((s) => { if (s.options[0].value === "move") s.value = "move"; });
  $("#rf-go", box).onclick = async () => {
    const choices = {};
    box.querySelectorAll("select[data-id]").forEach((s) => (choices[s.dataset.id] = s.value));
    $("#rf-go", box).disabled = true;
    $("#rf-msg", box).textContent = "Moving files…";
    const out = await api("/api/real", { action: "run", container, dest: $("#rf-dest", box).value.trim(), choices });
    if (out.error) { $("#rf-msg", box).textContent = out.error; $("#rf-msg", box).className = "msg bad"; $("#rf-go", box).disabled = false; return; }
    box.close();
    await realInfo(true);
    await loadTree();
    refreshRealBar();
    showRealResult(out, p.label);
  };
}

function showRealResult(out, label) {
  const parts = [out.moved && `${out.moved} moved`, out.linked && `${out.linked} linked`, out.copied && `${out.copied} copied`].filter(Boolean);
  const box = openModal(`<h3>“${esc(label)}” is now a real folder</h3>
    <p>${parts.join(", ") || "Nothing needed to move"}.</p>
    ${out.skipped.length ? `<h4>Not moved</h4><div class="rlist muted">${out.skipped.map((s) => `<div>${esc(s.name)} <span class="small">— ${esc(s.reason)}</span></div>`).join("")}</div>` : ""}
    <div class="row"><button class="btn primary" id="rr-ok">Done</button><button class="btn" id="rr-undo">Undo</button></div>`);
  $("#rr-ok", box).onclick = () => box.close();
  $("#rr-undo", box).onclick = async () => { box.close(); await undoBatch(out.batch); };
}

async function undoBatch(batch) {
  const res = await api("/api/real", { action: "undo", batch });
  if (res.error) return alert(res.error);
  await realInfo(true);
  await loadTree();
  refreshRealBar();
  const box = openModal(`<h3>Undone</h3>
    <p>${res.restored} file${res.restored === 1 ? "" : "s"} put back${res.removed ? `, ${res.removed} link${res.removed === 1 ? "" : "s"} or cop${res.removed === 1 ? "y" : "ies"} removed` : ""}.</p>
    ${res.kept.length ? `<h4>Left in place</h4><div class="rlist muted">${res.kept.map((k) => `<div>${esc(k.name)} <span class="small">— ${esc(k.reason)}</span></div>`).join("")}</div>` : ""}
    <div class="row"><button class="btn primary" id="ud-ok">Done</button></div>`);
  $("#ud-ok", box).onclick = () => box.close();
}

async function renderDiskChanges(host) {
  const info = await realInfo(true);
  const bs = info.batches;
  host.innerHTML = bs.length ? bs.map((b) => {
    const s = b.summary || {};
    const what = [s.moved && `${s.moved} moved`, s.linked && `${s.linked} linked`, s.copied && `${s.copied} copied`].filter(Boolean).join(", ") || "nothing moved";
    return `<div class="rule${b.undone ? " off" : ""}"><div class="sent"><b>${esc(b.label)}</b> → ${esc(b.dest)}<div class="muted small">${new Date(b.created * 1000).toLocaleString()} · ${what}${b.undone ? " · undone" : ""}</div></div>
      <span></span><div class="acts">${b.undone ? "" : `<button class="btn" data-undo="${b.id}">Undo</button>`}</div></div>`;
  }).join("") : `<div class="muted small">Nothing yet. Use <b>Make this a real folder</b> on a topic, course, unit or category.</div>`;
  host.querySelectorAll("[data-undo]").forEach((b) => (b.onclick = async () => { await undoBatch(+b.dataset.undo); renderDiskChanges(host); }));
}

function groupMenu(e, n) {
  if (!n.okey || !REAL_KINDS.has(n.kind) || !isAdmin()) return;
  e.preventDefault();
  showMenu(e.clientX, e.clientY, [{ label: "Make this a real folder…", run: () => makeReal(n.okey) }]);
}

// ---------------------------------------------------------------- AI models (installed app: built-in engine)
const gb = (n) => (n / 1e9).toFixed(n >= 1e10 ? 0 : 1) + " GB";
async function modelPicker(host, onReady) {
  let st = await api("/api/models");
  if (st.backend !== "builtin") { host.innerHTML = ""; return; }
  let timer = 0;
  const draw = () => {
    const j = st.job;
    host.innerHTML = `<div class="sets">${Object.entries(st.sets).map(([id, s]) => `<label class="set${st.chosen === id ? " on" : ""}">
        <input type="radio" name="mset" value="${id}"${(j.running ? j.set === id : (st.chosen === id && s.ready) || (!Object.values(st.sets).some((x) => x.ready) && st.recommended === id)) ? " checked" : ""}${j.running ? " disabled" : ""}>
        <span class="t">${esc(s.label)}${st.recommended === id ? ' <span class="rec">recommended for this computer</span>' : ""}</span>
        <span class="muted small">${esc(s.about)}</span>
        <span class="small">${s.ready ? "Downloaded" : s.to_download < s.size ? `${gb(s.to_download)} left to download` : `${gb(s.size)} download`}${st.chosen === id && s.ready ? " · in use" : ""}</span>
      </label>`).join("")}</div>
      ${j.running ? `<div class="bar"><i style="width:${j.total ? (100 * j.done / j.total).toFixed(1) : 0}%"></i></div>
        <div class="muted small">Downloading ${esc(j.file)} · ${gb(j.done)} of ${gb(j.total)}. You can keep using Atlas.</div>
        <div class="row"><button class="btn" id="m-stop">Pause download</button></div>`
      : `${j.error ? `<div class="msg bad">${esc(j.error)}</div>` : ""}
        <div class="row"><button class="btn primary" id="m-go">Download and use</button></div>
        <div class="muted small">Downloaded once from huggingface.co and checked. After that, Atlas never uses the internet.</div>`}`;
    const go = $("#m-go", host);
    if (go) {
      const sel = () => (host.querySelector("input[name=mset]:checked") || {}).value;
      const setLabel = () => { const s = st.sets[sel()]; if (s) go.textContent = s.ready ? (st.chosen === sel() ? "In use" : "Use this") : "Download and use"; go.disabled = !!(s && s.ready && st.chosen === sel()); };
      host.querySelectorAll("input[name=mset]").forEach((r) => (r.onchange = setLabel));
      setLabel();
      go.onclick = async () => { st = await api("/api/models", { action: "download", set: sel() }); draw(); poll(); };
    }
    const stop = $("#m-stop", host);
    if (stop) stop.onclick = () => api("/api/models", { action: "cancel" });
  };
  const poll = () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      if (!document.body.contains(host)) return;
      st = await api("/api/models");
      draw();
      if (st.job.running) poll();
      else if (onReady && st.sets[st.chosen] && st.sets[st.chosen].ready) onReady();
    }, 1000);
  };
  draw();
  if (st.job.running) poll();
}
