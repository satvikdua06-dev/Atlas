// ---------------------------------------------------------------- guided tour
// Points at one part of the screen at a time. It only shows and explains: it never moves or changes files.

// Show a topic with files in the middle, so the tour can point at real file cards (viewing only).
function tourOpenSample() {
  if ($("#results [data-wrong]")) return;
  const found = [];
  const walk = (n) => { if (collectItems(n).length) found.push(n); n.children.forEach(walk); };
  treeData.forEach(walk);
  const pick = found.find((n) => n.kind === "topic" && n.okey) || found.find((n) => n.okey) || found[0];
  if (pick) showGroup(pick);
}

const TOUR = [
  { sel: "#q", title: "Search for anything",
    text: "Type what you remember: a file's name, words inside it, or what a picture shows. For example “ONGC logo” or “unit 3 notes”." },
  { sel: ".mode", title: "Search or Ask AI",
    text: "<b>Search</b> finds files. <b>Ask AI</b> answers a question from what's inside your files and shows which files it used." },
  { sel: "#tree", title: "Your files, sorted",
    text: "Atlas sorts every file into <b>topics</b> (a course, a project) and <b>categories</b> (Photos, Receipts). Click one to see its files." },
  { sel: "#results [data-wrong]", before: tourOpenSample, title: "Something in the wrong place?",
    text: "Click <b>Wrong place?</b> and pick where the file belongs. Tick “Remember for similar files” and Atlas learns from it." },
  { sel: ["#tree .tfile", "#tree .k-topic > .trow", "#tree .kids .trow"], title: "Right-click for more",
    text: "Right-click a file to fix its place, view it or show it in its folder. Right-click a topic to make it a real folder." },
  { sel: "#make-real", title: "Make it a real folder",
    text: "Sorting happens inside Atlas only. To make the folder on disk match, click this. You see every move first, and Undo puts everything back." },
  { sel: '.tabs [data-tab="graph"]', title: "See the big picture",
    text: "The <b>Network</b> shows how your courses, topics and files connect." },
  { sel: "#tell", title: "Tell Atlas",
    text: "Say or type what you want, like “put the bank statement under Receipts”. Atlas shows what it will do and waits for your OK. Shortcut: Ctrl+Space." },
  { sel: "#manage, #settings", union: true, title: "Rules and settings",
    text: "<b>Rules</b> are fixed instructions, like “files named IMG… are photos”. <b>Settings</b> changes the folder, private words and the AI. Click <b>?</b> at the top to see this tour again." },
];

let tour = null;

const tourVisible = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && el.offsetParent !== null; };

async function tourTargets(step) {
  for (let t = 0; t < 10; t++) {                        // some parts appear a moment later (e.g. Make this a real folder)
    for (const sel of [].concat(step.sel)) {          // a list = first choice, then fallbacks
      const els = [...document.querySelectorAll(sel)].filter(tourVisible);
      if (els.length) return step.union ? els : [els[0]];
    }
    await new Promise((r) => setTimeout(r, 100));
  }
  return null;
}

function tourRect(els) {
  const rs = els.map((e) => e.getBoundingClientRect());
  const left = Math.min(...rs.map((r) => r.left)), top = Math.min(...rs.map((r) => r.top));
  const right = Math.max(...rs.map((r) => r.right)), bottom = Math.max(...rs.map((r) => r.bottom));
  return { left, top, right, bottom, width: right - left, height: bottom - top };
}

function tourPlace() {
  if (!tour || !tour.els) return;
  const pad = 6, gap = 14, vw = innerWidth, vh = innerHeight;
  const r = tourRect(tour.els);
  const hole = { left: Math.max(4, r.left - pad), top: Math.max(4, r.top - pad) };
  hole.width = Math.min(vw - 4, r.right + pad) - hole.left;
  hole.height = Math.min(vh - 4, r.bottom + pad) - hole.top;
  Object.assign(tour.hole.style, { left: hole.left + "px", top: hole.top + "px", width: hole.width + "px", height: hole.height + "px" });
  const tip = tour.tip, tw = tip.offsetWidth, th = tip.offsetHeight;
  const hb = hole.top + hole.height, hr = hole.left + hole.width;
  let x, y;
  if (vh - hb >= th + gap) { y = hb + gap; x = hole.left; }                       // below
  else if (hole.top >= th + gap) { y = hole.top - th - gap; x = hole.left; }      // above
  else if (vw - hr >= tw + gap) { x = hr + gap; y = hole.top; }                   // right
  else { x = hole.left - tw - gap; y = hole.top; }                                // left
  tip.style.left = Math.max(8, Math.min(x, vw - tw - 8)) + "px";
  tip.style.top = Math.max(8, Math.min(y, vh - th - 8)) + "px";
}

async function tourGo(i, dir) {
  const n = TOUR.length;
  while (i >= 0 && i < n) {
    const step = TOUR[i];
    if (step.before) await step.before();
    const els = await tourTargets(step);
    if (!tour) return;
    if (els) {
      tour.i = i; tour.els = els;
      els[0].scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" });
      const last = i === n - 1;
      tour.tip.innerHTML = `<div class="tour-count">${i + 1} of ${n}</div>
        <h3 id="tour-title">${step.title}</h3><p>${step.text}</p>
        <div class="row"><button class="btn tour-skip">${last ? "Close" : "Skip tour"}</button><span class="spacer"></span>
          ${i ? `<button class="btn tour-back">Back</button>` : ""}<button class="btn primary tour-next">${last ? "Finish" : "Next"}</button></div>`;
      $(".tour-skip", tour.tip).onclick = () => endTour();
      const back = $(".tour-back", tour.tip);
      if (back) back.onclick = () => tourGo(tour.i - 1, -1);
      $(".tour-next", tour.tip).onclick = () => tourGo(tour.i + 1, 1);
      tourPlace();
      $(".tour-next", tour.tip).focus();
      return;
    }
    i += dir;                                          // that part isn't on screen: skip it
  }
  if (i >= n) endTour();
  else tourGo(0, 1);
}

function startTour() {
  closeTourOffer();
  if (tour) return;
  const block = document.createElement("div");
  block.className = "tour-block";
  const hole = document.createElement("div");
  hole.className = "tour-hole";
  const tip = document.createElement("div");
  tip.className = "tour-tip";
  tip.setAttribute("role", "dialog");
  tip.setAttribute("aria-labelledby", "tour-title");
  document.body.append(block, hole, tip);
  const onKey = (e) => {
    if (e.key === "Escape") { e.stopPropagation(); endTour(); }
    else if (e.key === "ArrowRight") tourGo(tour.i + 1, 1);
    else if (e.key === "ArrowLeft" && tour.i > 0) tourGo(tour.i - 1, -1);
  };
  document.addEventListener("keydown", onKey, true);
  tour = { i: 0, els: null, block, hole, tip, onKey, opener: document.activeElement };
  // Follow the highlighted part every frame: the page may scroll, resize, or shift as parts load in.
  const follow = () => { if (!tour) return; tourPlace(); requestAnimationFrame(follow); };
  requestAnimationFrame(follow);
  tourGo(0, 1);
}

function endTour() {
  if (!tour) return;
  const t = tour;
  tour = null;
  t.block.remove(); t.hole.remove(); t.tip.remove();
  document.removeEventListener("keydown", t.onKey, true);
  api("/api/settings", { changes: { tour_done: true } });
  if (t.opener && t.opener.focus) t.opener.focus();
}

// ---------------------------------------------------------------- offered once, after the first read
let tourOffered = false;

function closeTourOffer() { const o = $(".tour-offer"); if (o) o.remove(); }

async function maybeOfferTour(s) {
  if (tourOffered || tour || s.busy || !s.items || document.querySelector(".modal-back")) return;
  tourOffered = true;
  const st = await api("/api/settings");
  if (!st.values || !st.values.setup_done || st.values.tour_done) return;
  const box = document.createElement("div");
  box.className = "tour-offer";
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-label", "Guided tour");
  box.innerHTML = `<b>Your files are sorted.</b><p>Take a one-minute tour of File Atlas?</p>
    <div class="row"><button class="btn primary" id="tour-start">Start tour</button><button class="btn" id="tour-later">Not now</button></div>
    <p class="muted small">You can start it any time with the <b>?</b> button at the top.</p>`;
  document.body.appendChild(box);
  $("#tour-start").onclick = startTour;
  $("#tour-later").onclick = () => { closeTourOffer(); api("/api/settings", { changes: { tour_done: true } }); };
}

$("#help").onclick = startTour;
