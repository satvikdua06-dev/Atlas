"use strict";
// Categories, topics, corrections ("remember" / "always"), Needs review, rules and headings.
// Uses $, esc, api, showDetail, loadTree, bindCards, card, switchTab from app.js.

let headingList = null;
async function getHeadings(fresh) {
  if (!headingList || fresh) headingList = (await api("/api/headings")).headings;
  return headingList;
}
function topicList() {   // [{id, name}] from the loaded tree
  const out = [];
  const walk = (n) => { if (n.kind === "topic") out.push({ id: +n.key.slice(1), name: n.label }); n.children.forEach(walk); };
  treeData.forEach(walk);
  return out.sort((a, b) => a.name.localeCompare(b.name));
}
const SOURCE = { manual: "set by you", rule: "your rule", example: "learned from your examples", kind: "Atlas's reading of the file",
                 entity: "Atlas found the subject", copy: "same as its original" };

// ---------------------------------------------------------------- details panel block
async function organiserBlock(d) {
  const hs = await getHeadings();
  const groups = {};
  hs.filter((h) => !h.hidden).forEach((h) => (groups[h.group_name] = groups[h.group_name] || []).push(h));
  const opts = Object.entries(groups).map(([g, list]) => `<optgroup label="${esc(g)}">${list.map((h) =>
    `<option value="${esc(h.id)}"${h.id === d.category.id ? " selected" : ""}>${esc(h.name)}</option>`).join("")}</optgroup>`).join("");
  const chips = d.topics.map((t) => `<span class="chip topic" title="${esc(t.reason || "")}">${esc(t.name)}<button data-rm="${t.id}" title="Remove from this topic">×</button></span>`).join("");
  const labs = Object.entries(d.labels || {}).filter(([dim]) => dim !== "format").flatMap(([dim, vs]) => vs.map((v) => `<span class="b lab-${esc(dim)}">${esc(v.replace(/-/g, " "))}</span>`)).join("");
  const conflict = (d.labels.status || []).includes("rule-conflict");
  return `<div class="org">
    <h4>Category</h4>
    <select id="cat-pick">${opts}</select>
    <div class="why small muted">${esc(SOURCE[d.category.source] || "")}${d.category.reason ? " — " + esc(d.category.reason) : ""}</div>
    ${conflict ? `<div class="conflict">Your name rule was skipped because the content says otherwise.
      <button class="btn" data-conflict="keep">Keep</button><button class="btn" data-conflict="follow">Follow my rule</button></div>` : ""}
    <h4>Topics</h4>
    <div class="topics">${chips || '<span class="muted small">not in any topic</span>'}</div>
    <div class="row"><input id="topic-add" list="topic-names" placeholder="+ add to topic (or type a new one)"><datalist id="topic-names">${topicList().map((t) => `<option value="${esc(t.name)}">`).join("")}</datalist></div>
    <div id="teach" class="teach hidden"></div>
    ${labs ? `<div class="badges">${labs}</div>` : ""}
    ${d.description ? `<h4>What it is</h4><div class="why">${esc(d.description)}</div>` : ""}
    ${d.connections && d.connections.length ? `<h4>Connected to</h4>` + d.connections.map((c) =>
      `<a class="lnk" data-id="${c.id}">${esc(c.name)}<small>${esc(c.reason)}</small></a>`).join("") : ""}
  </div>`;
}

function bindOrganiser(d) {
  const root = $("#detail");
  const pick = $("#cat-pick", root);
  if (pick) pick.onchange = () => teach(d, "category", pick.value, pick.options[pick.selectedIndex].text);
  const add = $("#topic-add", root);
  if (add) add.onkeydown = (e) => {
    if (e.key !== "Enter" || !add.value.trim()) return;
    const name = add.value.trim();
    const t = topicList().find((x) => x.name.toLowerCase() === name.toLowerCase());
    teach(d, "topic", t ? t.id : name, name);
  };
  root.querySelectorAll("[data-rm]").forEach((b) => (b.onclick = async () => {
    await api("/api/topics", { item: d.id, add: [], remove: [+b.dataset.rm] });
    after(d.id);
  }));
  root.querySelectorAll("[data-conflict]").forEach((b) => (b.onclick = async () => {
    await api("/api/conflict", { item: d.id, action: b.dataset.conflict });
    after(d.id);
  }));
}

// The bar shown after a change: remember for similar files (with a preview) and/or make a rule.
async function teach(d, type, target, label) {
  const box = $("#teach");
  box.classList.remove("hidden");
  const isNew = type === "topic" && typeof target === "string";
  let prev = [];
  if (!isNew) prev = (await api("/api/preview", { item: d.id, target_type: type, target: String(target) })).items || [];
  const proposal = isNew ? null : (await api("/api/propose_rule", { item: d.id, target_type: type, target: String(target) })).rule;
  box.innerHTML = `<div class="small"><b>${type === "category" ? "Category" : "Topic"}: ${esc(label)}</b></div>
    <label><input type="checkbox" id="t-remember"> Remember for similar files
      ${prev.length ? `<span class="muted">— would also change ${prev.length} file${prev.length > 1 ? "s" : ""}</span>` : `<span class="muted">— no look-alikes right now</span>`}</label>
    <div id="t-prev" class="prev hidden">${prev.map((p) => `<label class="small"><input type="checkbox" checked data-pid="${p.id}"> ${esc(p.name)}</label>`).join("")}</div>
    <label><input type="checkbox" id="t-rule"> Always (make a rule)</label>
    <div id="t-ruleform" class="ruleform hidden">
      <select id="r-field">${["description", "name", "folder", "extension", "kind"].map((f) => `<option${proposal && proposal.field === f ? " selected" : ""}>${f}</option>`).join("")}</select>
      <select id="r-op">${["contains", "starts_with", "equals"].map((o) => `<option value="${o}"${proposal && proposal.op === o ? " selected" : ""}>${o.replace("_", " ")}</option>`).join("")}</select>
      <input id="r-value" value="${esc(proposal ? proposal.value : "")}">
      <div class="muted small" id="r-note"></div>
    </div>
    <div class="row"><button class="btn primary" id="t-save">Save</button><button class="btn" id="t-cancel">Cancel</button></div>`;
  const note = () => { const f = $("#r-field").value; $("#r-note").textContent = ["description", "kind"].includes(f) ? "looks at what the file contains" : "name-based: may be overridden when the content clearly says otherwise"; };
  $("#t-remember").onchange = (e) => $("#t-prev").classList.toggle("hidden", !e.target.checked || !prev.length);
  $("#t-rule").onchange = (e) => { $("#t-ruleform").classList.toggle("hidden", !e.target.checked); note(); };
  $("#r-field").onchange = note;
  $("#t-cancel").onclick = () => showDetail(d.id);
  $("#t-save").onclick = async () => {
    const remember = $("#t-remember").checked;
    const rule = $("#t-rule").checked && $("#r-value").value.trim()
      ? { field: $("#r-field").value, op: $("#r-op").value, value: $("#r-value").value.trim() } : null;
    let topicId = target;
    if (type === "category") await api("/api/category", { item: d.id, kind_id: target, remember, rule });
    else {
      const out = await api("/api/topics", { item: d.id, add: [target], remove: [], remember });
      topicId = out.added && out.added[0];
      if (rule && topicId) await api("/api/rules", { action: "create", rule: { ...rule, target_type: "topic", target: topicId } });
    }
    if (remember) {   // files the owner unticked keep their place: pin them where they are
      const unticked = [...document.querySelectorAll("#t-prev input:not(:checked)")].map((x) => +x.dataset.pid);
      for (const id of unticked) {
        const it = await api("/api/item?id=" + id);
        if (type === "category") await api("/api/category", { item: id, kind_id: it.category.id, remember: false });
        else await api("/api/topics", { item: id, add: [], remove: [topicId] });
      }
    }
    after(d.id);
  };
}

async function after(id) { await loadTree(); showDetail(id); }

// ---------------------------------------------------------------- smart views and Needs review
async function showSmart(n) {
  switchTab("results");
  const key = n.key.slice(2);
  const data = await api("/api/smart?key=" + key);
  let html = `<div class="heading"><h2>${esc(n.label)}</h2><span class="muted">${data.items.length} files</span></div>`;
  if (key === "needs-review") {
    const s = data.suggestions || [];
    html += s.length ? `<h3 class="sub">Suggested topics</h3>` + s.map((x) => `<div class="sugg" data-sid="${x.id}">
        <div><b>${esc(x.name)}</b> <span class="muted small">${x.count} files · ${esc(x.reason)}</span>
        <div class="muted small">${x.sample.map(esc).join(" · ")}${x.count > x.sample.length ? " …" : ""}</div></div>
        <div class="acts"><button class="btn primary" data-acc>Make topic</button><button class="btn" data-ren>Rename…</button><button class="btn" data-dis>Dismiss</button></div>
      </div>`).join("") : "";
    html += data.items.length ? `<h3 class="sub">Rule conflicts</h3>` : "";
  }
  html += data.items.map((i) => card({ id: i.id, name: i.name, ext: i.ext, kind: "file", category: i.category,
    place: (i.kind_reason || ""), rel: i.rel })).join("") || (key === "needs-review" && (data.suggestions || []).length ? "" : `<div class="empty">Nothing here.</div>`);
  $("#results").innerHTML = html;
  bindCards();
  $("#results").querySelectorAll(".sugg").forEach((el) => {
    const sid = +el.dataset.sid;
    const act = async (action, name) => { await api("/api/suggestion", { id: sid, action, name }); await loadTree(); showSmart(n); };
    $("[data-acc]", el).onclick = () => act("accept");
    $("[data-dis]", el).onclick = () => act("dismiss");
    $("[data-ren]", el).onclick = () => { const name = prompt("Topic name", $("b", el).textContent); if (name) act("accept", name); };
  });
}

// ---------------------------------------------------------------- rules and headings
async function showManage() {
  switchTab("results");
  const [rules, hs] = [(await api("/api/rules")).rules, await getHeadings(true)];
  const groups = {};
  hs.forEach((h) => (groups[h.group] = groups[h.group] || { name: h.group_name, list: [] }).list.push(h));
  $("#results").innerHTML = `<div class="heading"><h2>Rules</h2><span class="muted small">made with "Always" in a file's details</span></div>
    ${rules.length ? `<table class="rules"><tr><th>When</th><th>Put in</th><th>Files</th><th></th></tr>${rules.map((r) => `<tr class="${r.enabled ? "" : "off"}">
      <td>${esc(r.text)}${r.basis === "name" ? ' <span class="muted small">(content can override)</span>' : ""}</td>
      <td>${esc(r.target_type === "topic" ? "topic " : "")}${esc(r.target_name || r.target)}</td><td>${r.count}</td>
      <td><button class="btn" data-tog="${r.id}">${r.enabled ? "Turn off" : "Turn on"}</button><button class="btn" data-del="${r.id}">Delete</button></td></tr>`).join("")}</table>`
      : `<div class="empty">No rules yet.</div>`}
    <div class="heading"><h2>Headings</h2><span class="muted small">rename, hide, or add your own</span></div>
    ${Object.entries(groups).map(([g, x]) => `<div class="hgroup"><h4>${esc(x.name)}</h4>${x.list.map((h) => `<div class="hrow${h.hidden ? " off" : ""}">
      <span title="${esc(h.description)}">${esc(h.name)}</span>
      <button class="btn" data-hren="${esc(h.id)}">Rename</button><button class="btn" data-hhide="${esc(h.id)}" data-hidden="${h.hidden ? 1 : ""}">${h.hidden ? "Show" : "Hide"}</button></div>`).join("")}
      <button class="btn" data-hadd="${esc(g)}">+ Add heading</button></div>`).join("")}`;
  const R = $("#results");
  const redo = async () => { headingList = null; await loadTree(); showManage(); };
  R.querySelectorAll("[data-tog]").forEach((b) => (b.onclick = async () => { await api("/api/rules", { action: "toggle", id: +b.dataset.tog }); redo(); }));
  R.querySelectorAll("[data-del]").forEach((b) => (b.onclick = async () => { if (confirm("Delete this rule?")) { await api("/api/rules", { action: "delete", id: +b.dataset.del }); redo(); } }));
  R.querySelectorAll("[data-hren]").forEach((b) => (b.onclick = async () => { const name = prompt("New name"); if (name) { await api("/api/headings", { action: "rename", id: b.dataset.hren, name }); redo(); } }));
  R.querySelectorAll("[data-hhide]").forEach((b) => (b.onclick = async () => { await api("/api/headings", { action: b.dataset.hidden ? "show" : "hide", id: b.dataset.hhide }); redo(); }));
  R.querySelectorAll("[data-hadd]").forEach((b) => (b.onclick = async () => {
    const name = prompt("Heading name"); if (!name) return;
    const description = prompt("One line describing what goes here (Atlas uses it when sorting)") || "";
    await api("/api/headings", { action: "add", group: b.dataset.hadd, name, description }); redo();
  }));
}
$("#manage").onclick = showManage;

$("#describe").onclick = async () => {
  await api("/api/describe", $("#describe").dataset.running ? { stop: true } : {});
  $("#log").classList.remove("hidden");
  refreshStatus();
};
