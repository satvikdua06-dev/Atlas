"use strict";
// "Tell Atlas": say (or type) what you want. Speech is turned into text on this computer (whisper.cpp); the
// local AI works out the request; anything that changes your files is shown first and needs a click.
// Uses $, esc, api, openModal, showSettings, makeReal, undoBatch, ruleBuilder from the other scripts.

let voiceReady = false;
api("/api/settings").then((s) => { voiceReady = !!s.voice; });

// ---------------------------------------------------------------- recording (16 kHz mono WAV, kept in memory)
async function recordStart() {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
  const ctx = new AudioContext({ sampleRate: 16000 });
  const src = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(4096, 1, 1);
  const chunks = [];
  proc.onaudioprocess = (e) => chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
  src.connect(proc);
  proc.connect(ctx.destination);
  return {
    async stop() {
      proc.disconnect(); src.disconnect();
      stream.getTracks().forEach((t) => t.stop());
      const rate = ctx.sampleRate;
      await ctx.close();
      return toWav(chunks, rate);
    },
  };
}

function toWav(chunks, rate) {
  const n = chunks.reduce((a, c) => a + c.length, 0);
  const buf = new ArrayBuffer(44 + n * 2);
  const v = new DataView(buf);
  const str = (o, s) => [...s].forEach((ch, i) => v.setUint8(o + i, ch.charCodeAt(0)));
  str(0, "RIFF"); v.setUint32(4, 36 + n * 2, true); str(8, "WAVE"); str(12, "fmt ");
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  str(36, "data"); v.setUint32(40, n * 2, true);
  let o = 44;
  for (const c of chunks) for (let i = 0; i < c.length; i++, o += 2) v.setInt16(o, Math.max(-1, Math.min(1, c[i])) * 0x7fff, true);
  return new Blob([buf], { type: "audio/wav" });
}

// ---------------------------------------------------------------- the bar
function openTell() {
  if ($(".modal.tell-box")) return;
  const box = openModal(`<h3>Tell Atlas</h3>
    <p class="muted small">Say or type what you want, e.g. “find the ONGC logo”, “put payment screenshots in Payment proofs”,
      “move Coping.pdf to PTS unit 4”, “make ONGC a real folder”.</p>
    <div class="row tellrow">
      <button class="btn mic${voiceReady ? "" : " hidden"}" id="tl-mic" title="Click, speak, click again">${micIcon()}<span>Speak</span></button>
      <input id="tl-text" placeholder="${voiceReady ? "Speak, or type here" : "Type what you want"}">
      <button class="btn primary" id="tl-go">Go</button>
    </div>
    <div id="tl-msg" class="msg" role="status"></div>
    <div id="tl-out"></div>
    ${voiceReady ? "" : `<p class="muted small">Speaking isn't set up on this computer yet, so type instead.</p>`}`, { wide: true });
  box.classList.add("tell-box");
  const q = (s) => $(s, box);
  let rec = null;
  const msg = (t, kind) => { q("#tl-msg").textContent = t; q("#tl-msg").className = "msg " + (kind || ""); };
  const stopRec = async () => {
    const r = rec; rec = null;
    q("#tl-mic").classList.remove("on"); q("#tl-mic span").textContent = "Speak";
    msg("Listening done. Working out what you said…");
    const wav = await r.stop();
    const res = await fetch("/api/voice", { method: "POST", headers: { "X-Atlas": "1", "Content-Type": "audio/wav" }, body: wav }).then((x) => x.json());
    if (res.error) return msg(res.error, "bad");
    q("#tl-text").value = res.text;
    if (res.text) go(); else msg("I didn't hear anything. Try again a little closer to the microphone.", "bad");
  };
  q("#tl-mic").onclick = async () => {
    if (rec) return stopRec();
    try {
      rec = await recordStart();
    } catch (e) {
      return msg(e.name === "NotAllowedError" ? "Atlas isn't allowed to use the microphone. Allow it in Windows Settings → Privacy → Microphone, then try again."
        : "No microphone found. You can type instead.", "bad");
    }
    q("#tl-mic").classList.add("on"); q("#tl-mic span").textContent = "Stop";
    msg("Listening… click Stop when you're done.");
    setTimeout(() => { if (rec) stopRec(); }, 30000);
  };
  const go = async () => {
    const text = q("#tl-text").value.trim();
    if (!text) return;
    msg("Working it out…");
    q("#tl-out").innerHTML = "";
    const p = await api("/api/command", { text });
    msg("");
    act(p, text, box);
  };
  q("#tl-go").onclick = go;
  q("#tl-text").onkeydown = (e) => { if (e.key === "Enter") go(); };
  if (voiceReady) setTimeout(() => q("#tl-mic").focus(), 0);
}

function runSearch(query, mode) {
  document.querySelectorAll(".mode button").forEach((b) => { if (b.dataset.mode === mode) b.click(); });
  $("#q").value = query;
  $("#qform").requestSubmit();
}

async function act(p, text, box) {
  const out = $("#tl-out", box);
  if (p.action === "search" || p.action === "ask") { box.close(); return runSearch(p.query, p.action); }
  if (p.action === "open_settings") { box.close(); return showSettings(); }
  if (p.action === "open") {
    box.close();
    const f = p.files[0];
    if (ME.local && isAdmin()) return api("/api/open", { id: f.id });
    return canView(f.ext || (f.name.match(/\.[^.]+$/) || [""])[0]) ? viewFile(f.id, f.name, (f.name.match(/\.[^.]+$/) || [""])[0], 0) : download(f.id);
  }
  if (p.action === "unknown") {
    out.innerHTML = `<div class="proposal"><p>${esc(p.summary)}</p><div class="row"><button class="btn primary" id="tl-s">Search</button></div></div>`;
    $("#tl-s", out).onclick = () => { box.close(); runSearch(p.query, "search"); };
    return;
  }
  if (!isAdmin() && ["make_real", "undo_last_move", "make_rule", "open_settings"].includes(p.action)) {
    out.innerHTML = `<div class="proposal"><p>${esc(p.summary)}</p><p class="muted small">Only the admin can do that.</p></div>`;
    return;
  }
  const files = p.files || [];
  out.innerHTML = `<div class="proposal"><p><b>${esc(p.summary)}</b></p>
    ${files.length ? `<div class="rlist">${files.map((f) => `<label class="small"><input type="checkbox" checked data-fid="${f.id}"> ${esc(f.name)}</label>`).join("")}</div>
      <p class="muted small">Untick any file that isn't meant.</p>` : ""}
    <div class="row"><button class="btn primary" id="tl-do">${p.action === "make_real" ? "Show me the files" : p.action === "make_rule" ? "Open the rule" : isAdmin() ? "Do it" : "Ask the admin"}</button>
      <button class="btn" id="tl-cancel">Cancel</button></div></div>`;
  $("#tl-cancel", out).onclick = () => box.close();
  $("#tl-do", out).onclick = async () => {
    if (p.action === "make_real") { box.close(); return makeReal(p.container); }
    if (p.action === "undo_last_move") { box.close(); return undoBatch(p.batch); }
    if (p.action === "make_rule") {
      box.close();
      const data = await api("/api/rules");
      ruleBuilder(null, data.targets, async () => { await loadTree(); });
      const say = $("#rb-say");
      if (say) { say.value = p.sentence; $("#rb-understand").click(); }
      return;
    }
    const items = [...out.querySelectorAll("[data-fid]:checked")].map((c) => +c.dataset.fid);
    if (!items.length) return;
    const res = await api("/api/command", { do: true, action: p.action, items, target: p.target });
    if (res.error) { $("#tl-msg", box).textContent = res.error; return; }
    box.close();
    await loadTree();
    if ($(".layout").classList.contains("with-detail") && items.length === 1) showDetail(items[0]);
  };
}

function micIcon() {
  return `<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="currentColor" d="M12 15a3 3 0 0 0 3-3V6a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3Zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V21h2v-2.08A7 7 0 0 0 19 12h-2Z"/></svg>`;
}

$("#tell").onclick = openTell;
document.addEventListener("keydown", (e) => {
  if (e.ctrlKey && e.code === "Space") { e.preventDefault(); openTell(); }
});
