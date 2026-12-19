"use strict";
// Shared Atlas: account menu, uploads, "my requests", and the admin's People & access panel.

const FOLDER_LABEL = (f) => f ? f.replace(/\//g, " › ") : "Whole shared folder";
const when = (ts) => { const d = new Date(ts * 1000); return d.toLocaleDateString() + " " + d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); };
const sizeOf = (n) => n > 1e9 ? (n / 1e9).toFixed(1) + " GB" : n > 1e6 ? (n / 1e6).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1e3)) + " KB";
function tempPassword() {
  const abc = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  const r = crypto.getRandomValues(new Uint32Array(10));
  return Array.from(r, (x) => abc[x % abc.length]).join("");
}

// ---------------------------------------------------------------- account menu (top right)
function renderAccount() {
  const b = $("#account");
  if (!b || !ME.shared) return;
  b.textContent = ME.user.name || ME.user.username;
  b.title = `Signed in as ${ME.user.username}${ME.user.admin ? " (admin)" : ME.user.level_name ? ` · ${ME.user.level_name}` : ""}`;
  b.onclick = () => {
    const r = b.getBoundingClientRect();
    const entries = [];
    if (!ME.user.admin) entries.push({ label: "My requests and uploads", run: showMine });
    entries.push({ label: "Change password", run: changePassword }, { label: "Sign out", run: signOut });
    showMenu(r.right - 200, r.bottom + 6, entries);
  };
}
async function signOut() { await api("/api/logout", {}); location.replace("/"); }

function changePassword() {
  const box = openModal(`<h3>Change your password</h3>
    <label>Current password <input type="password" id="cp-old" autocomplete="current-password"></label>
    <label>New password <input type="password" id="cp-new" autocomplete="new-password"></label>
    <label>New password again <input type="password" id="cp-new2" autocomplete="new-password"></label>
    <div id="cp-msg" class="msg"></div>
    <div class="row"><button class="btn primary" id="cp-go">Change password</button></div>`);
  $("#cp-go", box).onclick = async () => {
    const m = $("#cp-msg", box);
    if ($("#cp-new", box).value !== $("#cp-new2", box).value) { m.textContent = "The two new passwords are different."; m.className = "msg bad"; return; }
    const out = await api("/api/password", { old: $("#cp-old", box).value, new: $("#cp-new", box).value });
    if (out.error) { m.textContent = out.error; m.className = "msg bad"; return; }
    box.close(); toast("Password changed.");
  };
}

const STATUS = { pending: "Waiting for the admin", approved: "Approved", rejected: "Turned down" };
async function showMine() {
  const d = await api("/api/mine");
  const rows = [...d.requests.map((r) => ({ ts: r.created, what: r.summary, status: r.status })),
                ...d.uploads.map((u) => ({ ts: u.created, what: `Upload “${u.name}” to ${FOLDER_LABEL(u.folder)}`, status: u.status }))]
    .sort((a, b) => b.ts - a.ts);
  openModal(`<h3>My requests and uploads</h3>
    ${rows.length ? `<div class="plist">${rows.map((r) => `<div class="prow"><div><div>${esc(r.what)}</div><div class="muted small">${when(r.ts)}</div></div>
      <span class="state s-${r.status}">${STATUS[r.status] || r.status}</span></div>`).join("")}</div>`
      : `<p class="muted">Nothing yet. Use <b>Wrong place?</b> on a file in a folder you can edit, or <b>Upload</b>.</p>`}`, { wide: true });
}

// ---------------------------------------------------------------- uploads
async function showUpload() {
  const { folders } = await api("/api/folders");
  if (!folders.length) return toast("You can't add files to any folder.");
  const box = openModal(`<h3>Upload files</h3>
    <label>Into the folder <select id="up-folder">${folders.map((f) => `<option value="${esc(f)}">${esc(FOLDER_LABEL(f))}</option>`).join("")}</select></label>
    <label class="drop" id="up-drop"><input type="file" id="up-files" multiple><span>Choose files, or drop them here</span></label>
    <div id="up-list" class="plist"></div>
    <p class="muted small">${isAdmin() ? "Your uploads go straight into the folder." : "The admin checks uploads before they appear for everyone, unless they've switched that off."}</p>
    <div class="row"><button class="btn primary" id="up-go" disabled>Upload</button></div>`);
  let chosen = [];
  const list = () => {
    $("#up-list", box).innerHTML = chosen.map((f, i) => `<div class="prow" data-i="${i}"><span>${esc(f.name)}</span><span class="muted small state">${sizeOf(f.size)}</span></div>`).join("");
    $("#up-go", box).disabled = !chosen.length;
  };
  $("#up-files", box).onchange = (e) => { chosen = [...e.target.files]; list(); };
  const drop = $("#up-drop", box);
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); chosen = [...e.dataTransfer.files]; list(); };
  $("#up-go", box).onclick = async () => {
    $("#up-go", box).disabled = true;
    const folder = $("#up-folder", box).value;
    let waiting = 0, added = 0;
    for (let i = 0; i < chosen.length; i++) {
      const row = box.querySelector(`[data-i="${i}"] .state`);
      row.textContent = "Uploading…";
      const r = await fetch(`/api/upload?folder=${encodeURIComponent(folder)}&name=${encodeURIComponent(chosen[i].name)}`,
                            { method: "POST", headers: { "X-Atlas": "1" }, body: chosen[i] });
      let out = {};
      try { out = await r.json(); } catch {}
      if (out.error) { row.textContent = out.error; row.classList.add("bad"); continue; }
      if (out.requested) { waiting++; row.textContent = "Waiting for the admin"; } else { added++; row.textContent = "Added"; }
    }
    toast(waiting ? `${waiting} file${waiting > 1 ? "s" : ""} sent to the admin for approval.` : `${added} file${added > 1 ? "s" : ""} added. Atlas is reading ${added > 1 ? "them" : "it"} now.`);
  };
}

// ---------------------------------------------------------------- admin: People & access
function setPending(n) {
  const p = $("#pending");
  if (!p) return;
  p.textContent = n;
  p.classList.toggle("hidden", !n);
}

const TABS = [["people", "People"], ["levels", "Levels & folders"], ["waiting", "Waiting for you"], ["network", "Network"], ["activity", "Activity"]];
async function showPeople(tab = "people") {
  const box = openModal(`<h3>People &amp; access</h3>
    <nav class="ptabs" role="tablist">${TABS.map(([k, l]) => `<button role="tab" data-t="${k}">${l}</button>`).join("")}</nav>
    <div id="p-body"></div><div id="p-msg" class="msg"></div>`, { wide: true });
  box.classList.add("people");
  let data = await api("/api/admin");
  const msg = (t, kind) => { const m = $("#p-msg", box); m.textContent = t || ""; m.className = "msg" + (kind ? " " + kind : ""); };
  const run = async (body, ok) => {
    const out = await api("/api/admin", body);
    if (out.error) { msg(out.error, "bad"); return null; }
    data = out; msg(ok || "", ok ? "ok" : ""); draw(); refreshStatus();
    return out;
  };
  const levelOpts = (sel) => `<option value="none"${sel == null ? " selected" : ""}>No access yet</option>` +
    data.levels.map((l) => `<option value="${l.id}"${l.id === sel ? " selected" : ""}>${esc(l.name)}</option>`).join("");
  const folderOpts = (sel) => data.folders.map((f) => `<option value="${esc(f)}"${f === sel ? " selected" : ""}>${esc(FOLDER_LABEL(f))}</option>`).join("");

  const draw = () => {
    const n = data.requests.length + data.uploads.length;
    box.querySelectorAll(".ptabs button").forEach((b) => {
      b.classList.toggle("on", b.dataset.t === tab);
      b.setAttribute("aria-selected", b.dataset.t === tab);
      if (b.dataset.t === "waiting") b.innerHTML = `Waiting for you${n ? ` <span class="pill">${n}</span>` : ""}`;
    });
    const body = $("#p-body", box);
    if (tab === "people") body.innerHTML = peopleTab();
    if (tab === "levels") body.innerHTML = levelsTab();
    if (tab === "waiting") body.innerHTML = waitingTab();
    if (tab === "network") body.innerHTML = networkTab();
    if (tab === "activity") { body.innerHTML = `<p class="muted">Loading…</p>`; activityTab(body); }
    bind(body);
  };

  const peopleTab = () => `
    <table class="ptable"><thead><tr><th>Name</th><th>User name</th><th>Access level</th><th>Admin</th><th>Can sign in</th><th></th></tr></thead><tbody>
    ${data.users.map((u) => `<tr data-u="${u.id}">
      <td>${esc(u.name)}${u.id === ME.user.id ? ` <span class="muted small">(you)</span>` : ""}</td><td>${esc(u.username)}</td>
      <td>${u.admin ? `<span class="muted small">Sees everything</span>` : `<select data-act="level">${levelOpts(u.level_id)}</select>`}</td>
      <td><input type="checkbox" data-act="admin"${u.admin ? " checked" : ""} aria-label="Admin"></td>
      <td><input type="checkbox" data-act="active"${u.disabled ? "" : " checked"} aria-label="Can sign in"></td>
      <td class="acts"><button class="btn" data-act="reset">New password</button>${u.id === ME.user.id ? "" : `<button class="btn" data-act="del">Remove</button>`}</td></tr>`).join("")}
    </tbody></table>
    <h4>Add a person</h4>
    <div class="pform">
      <label>Name <input id="nu-name" placeholder="Anna Sharma"></label>
      <label>User name <input id="nu-user" placeholder="anna" autocapitalize="none" spellcheck="false"></label>
      <label>Temporary password <input id="nu-pw" value="${tempPassword()}" spellcheck="false"></label>
      <label>Access level <select id="nu-level">${levelOpts(data.levels[0] ? data.levels[0].id : null)}</select></label>
      <label class="check"><input type="checkbox" id="nu-admin"> Admin (sees everything, manages people)</label>
    </div>
    <div class="row"><button class="btn primary" id="nu-go">Add person</button></div>
    <div id="nu-done"></div>
    ${data.levels.length ? "" : `<p class="muted small">Tip: make an access level first (Levels &amp; folders), so new people can see something.</p>`}`;

  const levelsTab = () => `
    ${data.levels.length ? "" : `<p class="muted">An access level says which folders people with that level can see. For example <b>Finance</b> sees the Finance folder; <b>Intern</b> sees only Shared.</p>`}
    ${data.levels.map((l) => `<section class="level" data-l="${l.id}">
      <div class="lhead"><input class="lname" value="${esc(l.name)}" aria-label="Level name"><span class="muted small">${l.people} ${l.people === 1 ? "person" : "people"}</span>
        <span class="spacer"></span><button class="btn" data-act="del-level">Remove level</button></div>
      <div class="grants">${(l.grants.length ? l.grants : []).map((g) => grantRow(g)).join("") || `<p class="muted small none">No folders yet: people with this level see nothing.</p>`}</div>
      <div class="row"><button class="btn" data-act="add-grant">+ Add a folder</button><span class="spacer"></span><button class="btn primary" data-act="save-level">Save</button></div>
    </section>`).join("")}
    <h4>New access level</h4>
    <div class="row"><input id="nl-name" placeholder="e.g. Finance, Engineering, Intern"><button class="btn primary" id="nl-go">Add level</button></div>
    <p class="muted small">View: search, Ask AI, read and download. Edit: also ask for changes and upload; the admin approves them. A folder includes its subfolders.</p>`;
  const grantRow = (g) => `<div class="grant"><select class="gf">${folderOpts(g.folder)}</select>
      <select class="gm"><option value="view"${g.mode === "view" ? " selected" : ""}>View</option><option value="edit"${g.mode === "edit" ? " selected" : ""}>Edit</option></select>
      <button class="btn" data-act="rm-grant" aria-label="Remove this folder">Remove</button></div>`;

  const waitingTab = () => {
    if (!data.requests.length && !data.uploads.length) return `<p class="muted">Nothing is waiting. Changes and uploads people ask for show up here.</p>`;
    return `${data.requests.length ? `<h4>Changes</h4><div class="plist">${data.requests.map((r) => `<div class="prow" data-r="${r.id}">
        <div><div>${esc(r.summary)}</div><div class="muted small">${esc(r.name || r.username)} · ${when(r.created)}</div></div>
        <div class="acts"><button class="btn primary" data-act="approve">Approve</button><button class="btn" data-act="reject">Turn down</button></div></div>`).join("")}</div>` : ""}
      ${data.uploads.length ? `<h4>Uploads</h4><div class="plist">${data.uploads.map((u) => `<div class="prow" data-up="${u.id}">
        <div><div>${esc(u.name)} <span class="muted small">${sizeOf(u.size)} → ${esc(FOLDER_LABEL(u.folder))}</span></div><div class="muted small">${esc(u.who || u.username)} · ${when(u.created)}</div></div>
        <div class="acts"><a class="btn" href="/api/upload_file?id=${u.id}" data-act="peek">Download to check</a><button class="btn primary" data-act="approve-up">Approve</button><button class="btn" data-act="reject-up">Turn down</button></div></div>`).join("")}</div>` : ""}`;
  };

  const networkTab = () => {
    const s = data.share;
    return `<label class="check big"><input type="checkbox" id="nw-on"${s.enabled ? " checked" : ""}> Share on my network</label>
      ${s.enabled && s.running ? `<p>Give people this address. They open it in a browser on the same Wi-Fi or office network and sign in:</p>
        <div class="addr">${s.addresses.length ? `<code>${esc(s.addresses[0])}</code>` : `<span class="muted">No network address found. Is this computer connected to Wi-Fi or a cable?</span>`}</div>
        ${s.addresses.length > 1 ? `<details class="muted small"><summary>Other addresses on this computer</summary>
          <p>Try these only if the one above doesn't work. They usually belong to virtual adapters (WSL, VirtualBox, VPN).</p>
          ${s.addresses.slice(1).map((a) => `<div><code>${esc(a)}</code></div>`).join("")}</details>` : ""}
        <ul class="muted small steps"><li>The first time, the browser says the connection isn't private. That's because Atlas made its own certificate. Choose <b>Advanced</b> → <b>Continue</b>.</li>
        <li>On this computer, if Windows asks whether to let Atlas through the firewall, allow it for <b>private networks</b>.</li>
        <li>This computer has to stay on and awake while people use Atlas.</li></ul>`
      : s.enabled ? `<p class="msg bad">${esc(s.error || "Not running.")}</p>` : `<p class="muted">Only this computer can use Atlas right now.</p>`}
      <h4>Uploads</h4>
      <label class="check"><input type="checkbox" id="nw-auto"${data.auto_accept_uploads ? " checked" : ""}> Accept uploads automatically <span class="muted small">— off: you approve each upload first</span></label>
      <label class="inline">Largest upload <input type="number" id="nw-max" min="1" max="4000" value="${data.upload_max_mb}"> MB</label>
      <h4>Ask AI</h4>
      <label class="inline">Questions answered at once <input type="number" id="nw-par" min="1" max="8" value="${data.parallel_answers}"></label>
      <p class="muted small">Anyone past this waits for a free spot. More means each answer comes a little slower and uses a little more graphics memory.</p>
      <p class="muted small">Shared folder: ${esc(data.root)}</p>
      ${data.can_switch ? switchSection(true) : ""}`;
  };

  const activityTab = async (body) => {
    const { log } = await api("/api/audit?limit=300");
    body.innerHTML = log.length ? `<table class="ptable"><thead><tr><th>When</th><th>Who</th><th>What</th><th></th></tr></thead><tbody>
      ${log.map((e) => `<tr><td class="nowrap">${when(e.ts)}</td><td>${esc(e.username)}</td><td>${esc(e.action)}</td><td>${esc(e.detail)}</td></tr>`).join("")}</tbody></table>`
      : `<p class="muted">Nothing yet.</p>`;
  };

  const bind = (body) => {
    body.querySelectorAll("tr[data-u]").forEach((tr) => {
      const id = +tr.dataset.u;
      const lv = tr.querySelector('[data-act="level"]');
      if (lv) lv.onchange = () => run({ action: "update_user", id, level_id: lv.value }, "Access level changed.");
      tr.querySelector('[data-act="admin"]').onchange = (e) => run({ action: "update_user", id, admin: e.target.checked }, "Saved.");
      tr.querySelector('[data-act="active"]').onchange = (e) => run({ action: "update_user", id, disabled: !e.target.checked }, e.target.checked ? "They can sign in again." : "They can't sign in now.");
      tr.querySelector('[data-act="reset"]').onclick = async () => {
        const pw = tempPassword();
        if (await run({ action: "reset_password", id, password: pw })) msg(`New temporary password for ${data.users.find((u) => u.id === id).username}: ${pw} — they choose their own when they next sign in.`, "ok");
      };
      const del = tr.querySelector('[data-act="del"]');
      if (del) del.onclick = () => { if (confirm("Remove this person? They won't be able to sign in. Their past activity stays in the log.")) run({ action: "delete_user", id }, "Removed."); };
    });
    const nu = $("#nu-go", body);
    if (nu) nu.onclick = async () => {
      const u = { action: "add_user", name: $("#nu-name", body).value.trim(), username: $("#nu-user", body).value.trim(), password: $("#nu-pw", body).value,
                  level_id: $("#nu-level", body).value, admin: $("#nu-admin", body).checked };
      const out = await run(u);
      if (out) {
        const addr = (out.share.addresses || [])[0];
        msg(`Added. Give ${u.name || u.username}: address ${addr || "(turn on Network sharing)"}, user name “${u.username}”, temporary password “${u.password}”.`, "ok");
      }
    };
    body.querySelectorAll("section.level").forEach((sec) => {
      const id = +sec.dataset.l;
      const grants = $(".grants", sec);
      grants.querySelectorAll('[data-act="rm-grant"]').forEach((b) => (b.onclick = () => b.closest(".grant").remove()));
      sec.querySelector('[data-act="add-grant"]').onclick = () => {
        const none = $(".none", grants); if (none) none.remove();
        grants.insertAdjacentHTML("beforeend", grantRow({ folder: data.folders[1] || "", mode: "view" }));
        const row = grants.lastElementChild;
        row.querySelector('[data-act="rm-grant"]').onclick = () => row.remove();
        row.querySelector("select").focus();
      };
      sec.querySelector('[data-act="save-level"]').onclick = async () => {
        const name = $(".lname", sec).value.trim();
        const lv = data.levels.find((l) => l.id === id);
        if (name !== lv.name && !(await run({ action: "rename_level", id, name }))) return;
        const gs = [...grants.querySelectorAll(".grant")].map((g) => ({ folder: $(".gf", g).value, mode: $(".gm", g).value }));
        run({ action: "set_grants", id, grants: gs }, `Saved “${name}”.`);
      };
      sec.querySelector('[data-act="del-level"]').onclick = () => { if (confirm("Remove this access level?")) run({ action: "delete_level", id }, "Removed."); };
    });
    const nl = $("#nl-go", body);
    if (nl) nl.onclick = () => run({ action: "add_level", name: $("#nl-name", body).value.trim() }, "Level added. Now add its folders and press Save.");
    body.querySelectorAll("[data-r]").forEach((row) => {
      const id = +row.dataset.r;
      row.querySelector('[data-act="approve"]').onclick = async () => { if (await run({ action: "decide", id, approve: true }, "Approved and done.")) loadTree(); };
      row.querySelector('[data-act="reject"]').onclick = () => run({ action: "decide", id, approve: false }, "Turned down.");
    });
    body.querySelectorAll("[data-up]").forEach((row) => {
      const id = +row.dataset.up;
      row.querySelector('[data-act="approve-up"]').onclick = () => run({ action: "decide_upload", id, approve: true }, "Approved. Atlas is reading the file now.");
      row.querySelector('[data-act="reject-up"]').onclick = () => run({ action: "decide_upload", id, approve: false }, "Turned down. The file was deleted.");
    });
    const on = $("#nw-on", body);
    if (on) {
      const setting = async (changes, ok) => {
        const out = await api("/api/settings", { changes });
        if (out.error) return msg(out.error, "bad");
        data = await api("/api/admin"); msg(ok, "ok"); draw();
      };
      on.onchange = () => setting({ share_enabled: on.checked }, on.checked ? "Sharing on the network." : "Stopped sharing. Only this computer can use Atlas.");
      $("#nw-auto", body).onchange = (e) => setting({ auto_accept_uploads: e.target.checked }, e.target.checked ? "Uploads now go straight in." : "You'll approve each upload first.");
      $("#nw-max", body).onchange = (e) => setting({ upload_max_mb: +e.target.value }, "Saved.");
      bindSwitch(body);
      $("#nw-par", body).onchange = (e) => setting({ parallel_answers: +e.target.value }, "Saved. The AI restarts in the background, which takes under a minute.");
    }
  };

  box.querySelectorAll(".ptabs button").forEach((b) => (b.onclick = () => { tab = b.dataset.t; msg(""); draw(); }));
  draw();
}

if ($("#people")) $("#people").onclick = () => showPeople(+($("#pending").textContent || 0) ? "waiting" : "people");
if ($("#upload")) $("#upload").onclick = showUpload;
renderAccount();          // app.js may have learned who is signed in before this file loaded
