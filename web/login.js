"use strict";
// Sign-in for the shared Atlas: sign in, set your own password the first time, or (on the host) create the admin.
const $ = (s) => document.querySelector(s);
const post = async (path, body) => {
  const r = await fetch(path, { method: "POST", headers: { "X-Atlas": "1", "Content-Type": "application/json" }, body: JSON.stringify(body) });
  try { return await r.json(); } catch { return { error: "Something went wrong. Try again." }; }
};
let mode = "signin";           // signin | change | setup
const show = (id, on) => $(id).classList.toggle("hidden", !on);
const msg = (t, kind) => { $("#msg").textContent = t || ""; $("#msg").className = "msg" + (kind ? " " + kind : ""); };

function setMode(m) {
  mode = m;
  show("#row-name", m === "setup");
  show("#row-new", m !== "signin");
  show("#row-new2", m !== "signin");
  show("#row-pw", m !== "setup");
  $("#password").required = m !== "setup";
  $("#newpw").required = m !== "signin";
  if (m === "change") {
    $("#title").textContent = "Choose your password";
    $("#lead").textContent = "This is your first time signing in. Pick a password only you know (at least 8 characters).";
    $("#go").textContent = "Save and sign in";
    $("#username").readOnly = true;
    $("#newpw").focus();
  } else if (m === "setup") {
    $("#title").textContent = "Create the admin account";
    $("#lead").textContent = "You're on the computer running Atlas. This first account is the admin: it decides who can see which folders.";
    $("#go").textContent = "Create admin and sign in";
    $("#name").focus();
  }
}

fetch("/api/auth", { headers: { "X-Atlas": "1" } }).then((r) => r.json()).then((a) => {
  if (a.can_setup) setMode("setup");
  else if (a.setup_needed) {
    $("#lead").textContent = "Atlas isn't set up yet. The person running it needs to create the admin account on that computer first.";
    $("#go").disabled = true;
  }
}).catch(() => {});

$("#f").onsubmit = async (e) => {
  e.preventDefault();
  msg("");
  const username = $("#username").value.trim();
  if (mode !== "signin" && $("#newpw").value !== $("#newpw2").value) return msg("The two new passwords are different.", "bad");
  $("#go").disabled = true;
  let out;
  if (mode === "setup") out = await post("/api/setup", { username, name: $("#name").value.trim(), password: $("#newpw").value });
  else out = await post("/api/login", { username, password: $("#password").value, ...(mode === "change" ? { new_password: $("#newpw").value } : {}) });
  $("#go").disabled = false;
  if (out.ok) return location.replace("/");
  if (out.must_change && mode !== "change") setMode("change");
  if (out.error) msg(out.error, "bad");
};
$("#username").focus();
