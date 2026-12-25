if (localStorage.getItem("ha_theme")) document.documentElement.dataset.theme = localStorage.getItem("ha_theme");
// Help Agent console. Everything a computer reports is shown as text, never as HTML.
// The only innerHTML below is the built-in icon table, which holds constants.
const $ = id => document.getElementById(id);
const el = (tag, { dataset, ...props } = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); Object.assign(e.dataset, dataset); e.append(...kids.flat().filter(k => k !== undefined && k !== null && k !== false)); return e; };
const list = v => Array.isArray(v) ? v : [];
const onOff = v => v === undefined ? undefined : v ? "On" : "Off";
const ago = t => { const m = Math.round((Date.now() / 1000 - t) / 60); return m < 2 ? "just now" : m < 120 ? m + " minutes ago" : m < 2880 ? Math.round(m / 60) + " hours ago" : Math.round(m / 1440) + " days ago"; };
const size = n => n === undefined ? "" : n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB";
const join = (dir, name) => dir.replace(/\/$/, "") + "/" + name;

let computers = [], commands = [], current = localStorage.getItem("ha_device") || "", terminal = null, folder = null, screenTimer = null, view = null;

// ---- icons ----
const ICONS = {
  home: "M3 11l9-8 9 8v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z",
  devices: "M4 5h16v11H4z M2 20h20",
  gear: "M5 12a10 10 0 0 1 14 0 M8.5 15.5a5 5 0 0 1 7 0 M12 19h.01",
  terminal: "M4 17l6-6-6-6 M12 19h8",
  folder: "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z",
  file: "M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z M14 3v6h6",
  bolt: "M13 2L4 14h7l-1 8 9-12h-7z",
  clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z M12 7v5l3 2",
  chart: "M3 3v18h18 M7 14l4-4 3 3 5-6",
  settings: "M4 6h10 M18 6h2 M4 12h4 M12 12h8 M4 18h12 M20 18h0 M16 4v4 M8 10v4 M18 16v4",
  moon: "M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z",
  out: "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4 M16 17l5-5-5-5 M21 12H9",
  menu: "M4 6h16 M4 12h16 M4 18h16",
  plus: "M12 5v14 M5 12h14",
  shield: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z M9 12l2 2 4-4",
  back: "M15 18l-6-6 6-6",
  up: "M12 19V5 M5 12l7-7 7 7",
  down: "M12 3v12 M7 10l5 5 5-5 M5 21h14",
  upload: "M12 15V3 M7 8l5-5 5 5 M5 21h14",
  trash: "M4 7h16 M9 7V4h6v3 M6 7l1 13h10l1-13",
  edit: "M4 20h4L19 9l-4-4L4 16z",
  play: "M6 4l14 8-14 8z",
  screen: "M3 4h18v12H3z M8 20h8 M12 16v4",
  refresh: "M20 11a8 8 0 1 0-2.3 5.7 M20 4v7h-7",
  printer: "M6 9V3h12v6 M6 18H4v-7h16v7h-2 M7 14h10v7H7z",
  msg: "M4 5h16v11H9l-5 4z",
  power: "M12 3v9 M6.3 7a8 8 0 1 0 11.4 0",
  check: "M5 12l5 5 9-10",
  film: "M3 5h18v14H3z M8 5v14 M16 5v14 M3 9.5h5 M3 14.5h5 M16 9.5h5 M16 14.5h5",
  copy: "M9 9h11v12H9z M5 15H4V3h11v2",
};
const icon = name => { const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"); s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("fill", "none"); s.setAttribute("stroke", "currentColor"); s.setAttribute("stroke-width", "1.5"); s.setAttribute("stroke-linecap", "round"); s.setAttribute("stroke-linejoin", "round"); s.setAttribute("aria-hidden", "true"); s.innerHTML = `<path d="${ICONS[name]}"/>`; return s; };

async function api(path, body) {
  const r = await fetch(path, { method: body ? "POST" : "GET", headers: { "X-Help": "1" }, body: body && JSON.stringify(body) });
  if (r.status === 401) { location.href = "/login"; throw new Error("Sign in again."); }
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || "Request failed");
  return data;
}

// ---- small UI helpers ----
const btn = (label, onclick, cls = "", ic) => el("button", { className: "btn " + cls, onclick, type: "button" }, ic && icon(ic), label);

function toast(text, bad) {
  const t = el("div", { className: "toast" + (bad ? " bad" : ""), textContent: text, role: bad ? "alert" : "status" });
  $("toasts").append(t);
  setTimeout(() => { t.style.transition = "opacity .3s"; t.style.opacity = 0; setTimeout(() => t.remove(), 300); }, bad ? 6000 : 3000);
}

// A styled replacement for confirm() and prompt().
function ask(title, text, { ok = "OK", danger = false, input } = {}) {
  return new Promise(resolve => {
    const field = input !== undefined ? el("input", { type: "text", value: input }) : null;
    const dlg = el("dialog", {}, el("h2", { textContent: title }), text ? el("p", { textContent: text }) : "", field && el("div", { style: "margin-top:12px" }, field),
      el("div", { className: "row" }, btn("Cancel", () => dlg.close("cancel")), btn(ok, () => dlg.close("ok"), danger ? "danger" : "primary")));
    dlg.onclose = () => { const v = dlg.returnValue === "ok" ? (field ? field.value : true) : (field ? null : false); dlg.remove(); resolve(v); };
    dlg.onkeydown = e => { if (e.key === "Enter" && field) { e.preventDefault(); dlg.close("ok"); } };
    document.body.append(dlg); dlg.showModal(); (field || dlg.querySelector(".primary, .danger")).focus();
  });
}

const empty = (ic, text) => el("div", { className: "empty" }, icon(ic), el("div", { textContent: text }));
const field = (label, input) => el("label", { className: "field" }, el("span", { textContent: label }), input);
const card = (title, ...kids) => el("section", { className: "card" }, title && el("h3", { textContent: title }), ...kids);
const pageHead = (title, sub, ...tools) => el("div", { className: "head" }, el("div", {}, el("h1", { textContent: title }), sub && el("p", { textContent: sub })), el("div", { className: "tools" }, ...tools));
const dev = id => computers.find(c => c.id === id);
const goto = hash => { location.hash = hash; };

// ---- device status ----
function problemsOf(c) {
  if (!c.online) return [];
  const r = c.report, out = list(r.problems).slice();
  if (r.internet === false) out.push("No internet connection.");
  for (const g of list(r.gear)) if (!g.online) out.push(g.name + " is not answering.");
  return out;
}
const stateOf = c => !c.online ? "off" : problemsOf(c).length ? "bad" : "ok";
const stateText = c => ({ off: "Offline", bad: "Needs attention", ok: "Healthy" })[stateOf(c)];
const pill = c => el("span", { className: "pill " + stateOf(c), textContent: stateText(c) });
const lastSeen = c => c.report.checked ? "Last seen " + ago(c.report.checked) : "Never seen yet";

function headline(c) {
  const r = c.report;
  if (!c.online) return r.checked ? "Offline since " + new Date(r.checked * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "Waiting for the first report.";
  const p = problemsOf(c);
  return p.length ? p[0] + (p.length > 1 ? "  (+" + (p.length - 1) + " more)" : "") : "";
}

function meter(label, pct, text, invert, plain) {
  const v = Math.max(0, Math.min(100, pct)), level = plain ? "" : invert ? (v < 15 ? "bad" : v < 30 ? "warn" : "") : (v > 90 ? "bad" : v > 75 ? "warn" : "");
  return el("div", { className: "meter" }, el("div", { className: "top2" }, el("span", { textContent: label }), el("b", { textContent: text })), el("div", { className: "bar" }, el("i", { className: level, style: "width:" + v + "%" })));
}

function meters(c) {
  const r = c.report, out = [];
  if (!c.online) return out;
  if (r.disk_total_gb) { const used = 100 - Math.round(100 * r.disk_free_gb / r.disk_total_gb); out.push(meter("Disk", used, r.disk_free_gb + " GB free")); }
  if (typeof r.mem_used_pct === "number") out.push(meter("Memory", r.mem_used_pct, r.mem_used_pct + "%"));
  if (typeof r.cpu_load === "number") out.push(meter("CPU", r.cpu_load, r.cpu_load + "%", false, true)); // busy is normal while rendering
  if (typeof r.battery === "number") out.push(meter("Battery", r.battery, r.battery + "%", true));
  return out;
}

const gearState = (g, online) => !online ? ["off", "Not checked"] : !g.online ? ["bad", "Not answering"] : g.state === "stopped" ? ["warn", "Stopped"] : ["ok", "Connected"];
const gearChip = (g, online) => { const [cls, word] = gearState(g, online); return el("span", { className: "chip " + cls, title: word }, el("i"), g.name); };

function deviceCard(c) {
  const r = c.report, s = stateOf(c);
  const a = el("a", { className: "card dev " + s, href: "#/devices/" + c.id },
    el("div", { className: "t" }, el("h2", { className: "grow", textContent: c.name }), pill(c)),
    el("div", { className: "dim small", textContent: [r.os, r.user].filter(Boolean).join(" · ") || "No report yet" }),
    s !== "ok" && el("div", { className: "msg " + (s === "bad" ? "" : "dim"), textContent: headline(c) }),
    el("div", { className: "meters" }, ...meters(c)),
    el("div", { className: "chips" }, ...list(r.gear).map(g => gearChip(g, c.online)), c.online && el("span", { className: "faint small", textContent: lastSeen(c) })));
  return a;
}

// ---- Render: writes the command that shares a Blender render, and shows its progress ----
let via = "", keyPath = "";
const quote = t => /^[\w@%+=:,.\/-]+$/.test(t) ? t : "'" + t.replace(/'/g, "'\\''") + "'";
const quotePath = t => t.startsWith("~/") ? "~/" + (t.length > 2 ? quote(t.slice(2)) : "") : quote(t); // the shell must expand ~
const isWindows = c => /windows/i.test(c.report.os || "");
const cantRender = c => !c.online ? "Offline" : !c.ssh ? "Shell access is off" : "";
const until = t => { const m = Math.max(1, Math.round((t - Date.now() / 1000) / 60)); return m < 60 ? "about " + m + " min left" : "about " + (m / 60).toFixed(1) + " hours left"; };
// Short unique names for the command line, and the way back from them for the progress view.
function shortNames() {
  const out = new Map();
  for (const c of computers) { const base = c.name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "computer"; let n = base, i = 2; while (n === "here" || [...out.values()].includes(n)) n = base + "-" + i++; out.set(c.id, n); }
  return out;
}

function renderCard({ c, r }) {
  const [cls, word] = { running: ["ok", "Rendering"], finished: ["ok", "Finished"], failed: ["bad", "Not finished"], stopped: ["warn", "Stopped"] }[r.state] || ["off", r.state];
  const names = shortNames(), nameOf = n => n === "here" ? c.name : (computers.find(x => names.get(x.id) === n) || { name: n }).name, live = r.state === "running";
  const words = { rendering: "Rendering", waiting: live ? "Ready" : "Done", retrying: "Trying again", failed: "Stopped after two failures" };
  // Each computer's share of the finished frames, not which frames it did: the server doesn't know that.
  const share = (n, i) => el("i", { className: "share", style: "--mix:" + Math.max(25, 100 - 25 * i) + "%;width:" + 100 * n / (r.total || 1) + "%" });
  const earlier = Math.max(0, r.done - r.computers.reduce((n, x) => n + x.done, 0));
  return el("section", { className: "card" }, el("div", { className: "row" }, el("h2", { className: "grow", textContent: r.name }), el("span", { className: "pill " + cls, textContent: word })),
    el("div", { className: "row", style: "margin-top:8px" }, el("span", { className: "count-up grow" }, el("span", { className: "mono", textContent: r.done }), el("span", { className: "dim", textContent: " of " + r.total + " frames" })), el("span", { className: "dim", textContent: live ? (r.eta ? until(r.eta) : "Working out the time left") : ago(r.checked) })),
    el("div", { className: "strip", role: "progressbar", ariaLabel: "Frames finished", ariaValueNow: r.done, ariaValueMax: r.total }, ...r.computers.map((x, i) => share(x.done, i)), earlier ? el("i", { style: "background:var(--faint);width:" + 100 * earlier / (r.total || 1) + "%" }) : ""),
    el("div", { className: "list shares" }, ...r.computers.map((x, i) => el("div", {}, el("i", { className: "key share", style: "--mix:" + Math.max(25, 100 - 25 * i) + "%" }), el("strong", { className: "grow", textContent: nameOf(x.name) }),
      el("span", { className: "doing small " + (x.state === "failed" ? "bad" : x.state === "retrying" ? "warn" : "dim"), textContent: (words[x.state] || x.state) + (x.frames && live ? " " + x.frames : "") }), el("span", { className: "mono small", textContent: x.done + " frames" }))),
      earlier ? el("div", {}, el("i", { className: "key", style: "background:var(--faint)" }), el("strong", { className: "grow", textContent: "Finished earlier" }), el("span", { className: "mono small", textContent: earlier + " frames" })) : ""),
    el("p", { className: "dim small", style: "margin-top:12px", textContent: r.state === "finished" ? "Saved on " + c.name + " in " + r.folder : live ? "" : "Run the same command again to carry on. Finished frames are kept." }));
}

const RENDER_DEFAULTS = { from: "", on: [], mode: "blend", project: "", file: "", first: "1", last: "250", ranges: "0:360", args: "", sync: "", out: "frames", script: "~/HelpAgent/tools/share_render.py" };
function renderCommand(f) {
  const names = shortNames(), others = f.on.map(dev).filter(c => c && c.id !== f.from && !cantRender(c)), blend = f.mode === "blend";
  const first = Number(f.first), last = Number(f.last), sync = f.sync.trim();
  const missing = !dev(f.from) ? "Choose the computer you start from." : !f.project.trim() ? "Fill in the project folder." : blend && !f.file.trim() ? "Fill in the Blender file." :
    blend && !(f.first !== "" && Number.isInteger(first) && Number.isInteger(last) && first >= 0 && last >= first) ? "The last frame must come after the first." :
    !blend && !/^\d+:\d+(,\d+:\d+)*$/.test(f.ranges.trim()) ? "Frame ranges look like 0:360 or 0:72,72:120." : !blend && !f.args.includes("{out}") ? "The Blender arguments need {out}, where frames are saved." :
    !blend && others.length && !sync ? "List the files the other computers need." : !f.out.trim() ? "Choose a folder for the frames." : !f.script.trim() ? "Fill in where the script is." : "";
  if (missing) return { missing };
  const file = f.file.trim();
  return { text: ["cd", quotePath(f.project.trim()), "&& python3", quotePath(f.script.trim()), "--on", quote(["here", ...others.map(c => names.get(c.id) + "=" + c.report.user + ":" + c.port)].join(",")),
    ...(others.length ? ["--via", quote(via), ...(keyPath ? ["--key", quote(keyPath)] : [])] : []), "--frames", blend ? first + ":" + (last + 1) : f.ranges.trim(), "--out", quote(f.out.trim()),
    ...(blend || sync ? ["--sync", ...(blend ? [quote(file)] : []), sync] : []), "--", blend ? "-b " + quote(file) + ' -o "{out}/frame_####" -s "{from}" -e "{last}" -a' : f.args.trim().replace(/\s*\n\s*/g, " ")].filter(Boolean).join(" ") };
}

function renderPage() {
  let f = { ...RENDER_DEFAULTS };
  try { Object.assign(f, JSON.parse(localStorage.getItem("ha_render"))); } catch { /* start fresh */ }
  if (!dev(f.from)) f.from = (computers.find(c => c.online && !isWindows(c)) || computers[0] || {}).id || "";
  const live = el("div", { className: "stack" }), who = el("div", { className: "pick" }), out = el("code"), hint = el("p", { className: "dim small" }), copyBtn = btn("Copy command", () => copy(renderCommand(f).text), "primary", "copy");
  const write = () => { localStorage.setItem("ha_render", JSON.stringify(f)); const { text, missing } = renderCommand(f); out.parentNode.hidden = !text; out.textContent = text || ""; copyBtn.disabled = !text;
    hint.textContent = missing || "Paste it into Terminal on " + dev(f.from).name + ". Progress shows up here."; };
  const input = (label, key, placeholder, tag = "input") => field(label, el(tag, { ...(tag === "input" ? { type: "text" } : { rows: 3, className: "mono" }), value: f[key], placeholder: placeholder || "", spellcheck: false, oninput: e => { f[key] = e.target.value; write(); } }));
  const start = el("select", { onchange: () => { f.from = start.value; people(); write(); } });
  let shown = "";
  const people = () => {
    const now = JSON.stringify([f.from, computers.map(c => [c.id, c.name, cantRender(c), c.report.os])]); if (now === shown) return; shown = now; // keeps focus while typing
    start.replaceChildren(...computers.filter(c => !isWindows(c)).map(c => el("option", { value: c.id, textContent: c.name }))); start.value = f.from;
    const others = computers.filter(c => c.id !== f.from);
    who.replaceChildren(...(others.length ? others.map(c => { const no = cantRender(c);
      return el("label", { className: "pickrow" + (no ? " no" : "") }, el("input", { type: "checkbox", checked: !no && f.on.includes(c.id), disabled: !!no, onchange: e => { f.on = f.on.filter(x => x !== c.id).concat(e.target.checked ? c.id : []); write(); } }),
        el("span", { className: "grow" }, el("strong", { textContent: c.name }), el("small", { textContent: no || c.report.os || "" })));
    }) : [el("p", { className: "dim", textContent: "Only one computer so far. Add another to share the work." })]));
  };
  const blend = el("div", { style: "margin-top:12px" }, input("Blender file", "file", "scene.blend"), el("div", { className: "two" }, input("First frame", "first"), input("Last frame", "last")));
  const script = el("div", { style: "margin-top:12px" }, input("Frame ranges (the end is not included)", "ranges"), input("Blender arguments", "args", '-b --factory-startup -P film.py -- "{out}" "frames={from}:{to}"', "textarea"));
  const seg = el("div", { className: "seg" });
  const setMode = m => { f.mode = m; for (const b of seg.children) { b.classList.toggle("on", b.dataset.m === m); b.ariaPressed = b.dataset.m === m; } blend.hidden = m !== "blend"; script.hidden = m === "blend"; if (out.parentNode) write(); };
  seg.append(...[["blend", "Blender file"], ["script", "Python script"]].map(([m, t]) => el("button", { type: "button", textContent: t, dataset: { m }, onclick: () => setMode(m) })));
  const box = el("div", { className: "cmd" }, out);
  const root = el("div", { className: "page" }, pageHead("Render", "Share a Blender render across your computers.", btn("Add a computer", () => goto("#/add"), "", "plus")), live,
    el("div", { className: "cols" },
      card("1. Computers", field("Start from", start), el("p", { className: "dim small", style: "margin-top:16px", textContent: "Also render on" }), who, el("p", { className: "dim small", textContent: "Every computer needs the same version of Blender." })),
      card("2. Scene", seg, input("Project folder", "project", "~/Films/my-film"), blend, script, input("Other files it needs, such as a textures folder", "sync", "textures"),
        el("details", {}, el("summary", { textContent: "More options" }), input("Save frames in (use a new folder after changing the scene)", "out"), input("Where the sharing script is on your computer", "script")))),
    el("section", { className: "card", style: "margin-top:16px" }, el("h3", { textContent: "3. Start" }), box, el("div", { className: "row", style: "margin-top:16px" }, copyBtn, hint)));
  setMode(f.mode);
  const update = () => {
    const all = computers.filter(c => c.render).map(c => ({ c, r: c.render })).sort((a, b) => b.r.checked - a.r.checked);
    live.replaceChildren(...all.filter(x => x.r.state === "running" || Date.now() / 1000 - x.r.checked < 86400).map(renderCard)); live.style.marginBottom = live.children.length ? "16px" : "";
    people(); write();
  };
  update();
  return { root, update };
}

function addPage() { const c = addCard(), root = el("div", { className: "page" }, pageHead("Add a computer", "Run one command on the new computer. It shows up here within a minute."), c); return { root }; }

// ---- Overview ----
function overviewPage() {
  const stats = el("div", { className: "stats" }), grid = el("div", { className: "grid" }), attention = el("div");
  const root = el("div", { className: "page" }, pageHead("Health", "The computers you look after, at a glance.", btn("Add a computer", () => goto("#/add"), "", "plus")), stats, attention, grid);
  const update = () => {
    const on = computers.filter(c => c.online), bad = computers.filter(c => stateOf(c) === "bad");
    const gears = computers.flatMap(c => list(c.report.gear).map(g => ({ g, c }))), down = gears.filter(x => x.c.online && !x.g.online);
    const low = gears.flatMap(x => list(x.g.supplies)).filter(s => typeof s.level === "number" && s.level >= 0 && s.level < 15);
    const tile = (n, l, cls = "") => el("div", { className: "stat " + cls }, el("div", { className: "n", textContent: n }), el("div", { className: "l", textContent: l }));
    stats.replaceChildren(tile(on.length + "/" + computers.length, "Computers online"),
      tile(bad.length, "Need attention", bad.length ? "bad" : ""), tile(down.length, "Gear not answering", down.length ? "bad" : ""), tile(low.length, "Low on ink", low.length ? "warn" : ""));
    const items = computers.flatMap(c => problemsOf(c).map(p => ({ c, p })));
    attention.replaceChildren(items.length ? card("Needs attention", el("div", { className: "list" }, ...items.slice(0, 8).map(({ c, p }) =>
      el("a", { href: "#/devices/" + c.id }, el("strong", { className: "who", textContent: c.name }), el("span", { className: "grow", textContent: p }), el("span", { className: "faint hide-s", textContent: "Open" }))))) : "");
    attention.firstElementChild && (attention.firstElementChild.style.marginBottom = "16px");
    grid.replaceChildren(...(computers.length ? computers.map(deviceCard) : [el("div", { className: "card" }, empty("devices", "No computers yet. Choose \u201CAdd a computer\u201D to start."))]));
  };
  update();
  return { root, update };
}

let installCmds = {};
function addCard() {
  const row = (label, key) => el("div", { className: "field" }, el("span", { textContent: label }), el("code", { id: "i_" + key }));
  const c = card("", row("Mac, in Terminal", "mac"), row("Windows, in PowerShell as administrator", "win"), row("Windows, in Command Prompt as administrator", "cmd"));
  c.append(el("p", { className: "dim small", style: "margin-top:16px", textContent: "To install Blender for shared renders too, end the Mac command with -s -- --blender, or start the Windows one with $env:HELPAGENT_BLENDER=1; You can also install it later from the computer's page." }));
  c.append(el("div", { className: "row", style: "margin-top:16px" }, btn("Copy Mac command", () => copy(installCmds.mac), "sm"), btn("Copy PowerShell command", () => copy(installCmds.windows), "sm")));
  return c;
}
async function copy(text) { try { await navigator.clipboard.writeText(text); toast("Copied"); } catch { toast("Select the command and copy it.", true); } }
function fillInstall(d) {
  installCmds = d.install || {}; via = d.via || ""; keyPath = d.key || "";
  for (const [k, v] of [["mac", installCmds.mac], ["win", installCmds.windows], ["cmd", installCmds.cmd]]) if ($("i_" + k)) $("i_" + k).textContent = v || "";
}

// ---- Devices ----
function devicesPage() {
  const grid = el("div", { className: "grid" });
  const root = el("div", { className: "page" }, pageHead("Computers", "Open one for its shell, files and details.", btn("Add a computer", () => goto("#/add"), "primary", "plus")), grid);
  const update = () => grid.replaceChildren(...(computers.length ? computers.map(deviceCard) : [el("div", { className: "card" }, empty("devices", "No computers yet."))]));
  update();
  return { root, update };
}

function detailRows(c) {
  const r = c.report;
  const rows = [["System", r.os], ["User", r.user], ["Storage", r.disk_total_gb && r.disk_free_gb + " GB free of " + r.disk_total_gb + " GB"],
    ["Memory", typeof r.mem_used_pct === "number" ? r.mem_used_pct + "% in use" : undefined], ["CPU", typeof r.cpu_load === "number" ? r.cpu_load + "% busy" : undefined],
    ["Battery", r.battery === undefined ? undefined : r.battery + "%" + (r.power ? ", " + r.power : "")],
    ["Battery health", typeof r.battery_health === "number" ? r.battery_health + "%" : r.battery_health || undefined],
    ["Wi-Fi", r.wifi ? r.wifi + (typeof r.wifi_signal === "number" ? ", " + (r.wifi_signal < 0 ? r.wifi_signal + " dBm" : r.wifi_signal + "%") : "") : undefined],
    ["Internet", r.internet === undefined ? undefined : r.internet ? "Connected" : "No connection"],
    ["Updates waiting", r.updates], ["Virus protection", onOff(r.antivirus)], ["Firewall", onOff(r.firewall)], ["Disk encryption", onOff(r.encrypted)],
    ["Last backup", typeof r.last_backup_days === "number" ? (r.last_backup_days === 0 ? "Today" : r.last_backup_days === 1 ? "Yesterday" : r.last_backup_days + " days ago") : undefined],
    ["Days since restart", r.uptime_days], ["Printers", list(r.printers).map(p => p.name).join(", ") || undefined], ["Agent version", r.version],
    ["Shell from your computer", c.ssh ? el("code", { textContent: c.ssh }) : undefined]];
  return rows.filter(([, v]) => v !== undefined && v !== "").flatMap(([k, v]) => [el("dt", { textContent: k }), el("dd", {}, v)]);
}

function inkRow(s) {
  const known = typeof s.level === "number" && s.level >= 0, pct = known ? Math.min(100, s.level) : 0;
  return el("div", { style: "margin-top:12px" }, known ? meter(s.name, pct, pct + "%", true) : el("div", { className: "dim small", textContent: s.name + ": level unknown" }));
}

async function send(body, done) {
  try { await api("/api/device", body); toast(done); await load(); return true; } catch (e) { toast(e.message, true); return false; }
}

function deviceDetailPage(id) {
  const c0 = dev(id);
  if (!c0) return { root: el("div", { className: "page" }, el("a", { className: "crumb", href: "#/devices" }, icon("back"), "All computers"), card("", empty("devices", "That computer is not in the console anymore."))) };
  current = id; localStorage.setItem("ha_device", id);
  const head = el("div", { className: "card" }), body = el("div", { className: "cols", style: "margin-top:16px" }), message = el("input", { type: "text", placeholder: "A message to show on their screen", maxLength: 500 });
  const root = el("div", { className: "page" }, el("a", { className: "crumb", href: "#/devices" }, icon("back"), "All computers"), head, body);
  const fix = (label, ic, action, ask_, cls) => btn(label, async () => { if (await ask(label + "?", ask_, { ok: "Yes, do it", danger: cls === "danger" })) send({ id, do: action }, "Queued for " + dev(id).name); }, "", ic);
  const sendMsg = async () => { if (await send({ id, do: "message", text: message.value }, "Message queued")) message.value = ""; };
  const actions = card("Quick fixes", el("div", { className: "row" }, el("div", { className: "grow", style: "min-width:200px" }, message), btn("Send message", sendMsg, "", "msg")),
    el("div", { className: "row", style: "margin-top:12px" },
      fix("Install updates", "down", "install_updates", "Check for and install updates. They may need to approve it on the computer."),
      fix("Empty Trash and temp files", "trash", "clean_disk", "The Trash and temporary files will be emptied for good."),
      fix("Clear stuck print jobs", "printer", "clear_print_jobs", "All waiting print jobs will be cancelled."),
      fix("Restart printing", "printer", "restart_printing", "Printing will be restarted on the computer."),
      fix("Check for agent update", "refresh", "update", "Ask the agent to look for a newer version."),
      fix("Restart computer", "power", "restart", "The computer will restart.", "danger")));
  const update = () => {
    const c = dev(id); if (!c) return goto("#/devices");
    const r = c.report;
    head.replaceChildren(el("div", { className: "row", style: "gap:16px;align-items:flex-start" },
      el("div", { className: "grow" }, el("div", { className: "row", style: "gap:4px 16px;margin-bottom:4px" }, el("h1", { textContent: c.name }), pill(c)),
        el("div", { className: "dim", textContent: [r.os, r.user && "signed in as " + r.user, lastSeen(c)].filter(Boolean).join(" · ") }),
        c.notes ? el("div", { className: "dim small", textContent: c.notes, style: "margin-top:4px" }) : ""),
      el("div", { className: "row" }, btn("Shell", () => goto("#/terminal"), "primary", "terminal"), btn("Files", () => goto("#/files"), "", "folder"), btn("History", () => goto("#/history"), "", "chart"), btn("Settings", () => goto("#/settings"), "", "settings"))),
      el("div", { className: "meters", style: "margin-top:20px" }, ...meters(c)));
    const probs = problemsOf(c);
    const health = card("Health", !c.online ? el("p", { className: "bad", textContent: headline(c) }) : probs.length ? probs.map(p => el("p", { className: "bad", textContent: p })) : el("p", { textContent: "Everything looks fine." }),
      list(r.gear).length ? el("div", { style: "margin-top:12px" }, ...list(r.gear).map(g => el("div", { style: "margin-top:12px" },
        el("div", { className: "row" }, el("strong", { className: "grow", textContent: g.name }), el("span", { className: "pill " + gearState(g, c.online)[0], textContent: gearState(g, c.online)[1] })),
        ...list(g.supplies).map(inkRow)))) : "",
      c.waiting.length ? el("p", { className: "dim small", textContent: "Waiting for the computer: " + c.waiting.join(", ") }) : "");
    // only agents new enough to install it report this
    const blender = r.blender && card("Blender for renders", el("p", { textContent: c.waiting.includes("install_blender") ? "Waiting for the computer." : {
        installed: "Blender is installed.", installing: "Installing. This can take a while.", missing: "Not installed.",
        failed: "It could not be installed. You can try again.", other: "A different Blender is already there, so it was left alone." }[r.blender] || "" }),
      ["missing", "failed"].includes(r.blender) && !c.waiting.includes("install_blender") ? el("div", { className: "row" },
        fix("Install Blender", "down", "install_blender", "Blender 5.0.1 is a large download on that computer.")) : "");
    const left = el("div", { className: "stack" }, health, blender || "", card("Details", el("dl", { className: "kv" }, ...detailRows(c))));
    const right = el("div", { className: "stack" }, actions, card("Activity", el("div", { className: "log" }, ...(c.log.length ? c.log.map(e => el("p", {}, el("time", { textContent: ago(e.at) }), e.text)) : [el("p", { className: "dim", textContent: "Nothing yet." })]))));
    body.replaceChildren(left, right);
  };
  update();
  return { root, update };
}

// ---- device picker, shared by pages that work on one computer at a time ----
function ensureCurrent() { if (!dev(current) && computers.length) current = computers[0].id; }
function picker(onchange) {
  ensureCurrent();
  const s = el("select", { className: "picker", ariaLabel: "Computer" }, ...computers.map(c => el("option", { value: c.id, textContent: c.name })));
  s.value = current;
  s.onchange = () => { current = s.value; localStorage.setItem("ha_device", current); onchange(); };
  return s;
}

// ---- Gear ----
function gearPage() {
  const grid = el("div", { className: "grid" }), root = el("div", { className: "page" }, pageHead("Gear", "Routers, printers and other devices your computers can see."), grid);
  const update = () => {
    const items = computers.flatMap(c => list(c.report.gear).map(g => ({ g, c })));
    grid.replaceChildren(...(items.length ? items.map(({ g, c }) => {
      const [cls, word] = gearState(g, c.online);
      return el("div", { className: "card dev" }, el("div", { className: "t" }, el("h2", { className: "grow", textContent: g.name }), el("span", { className: "pill " + cls, textContent: word })),
        el("div", { className: "dim small" }, "Seen by ", el("a", { href: "#/devices/" + c.id, textContent: c.name })),
        ...list(g.supplies).map(inkRow));
    }) : [el("div", { className: "card" }, empty("gear", "No gear yet. Add a router or printer in Settings."))]));
  };
  update();
  return { root, update };
}

// ---- Terminal & screen ----
const termHost = el("div", { className: "termwrap" }, el("div", { id: "term" }));
let termMode = "shell";

function terminalPage() {
  const note = el("p", { className: "dim small" }), screenNote = el("p", { className: "dim small" }), img = el("img", { className: "screen", alt: "Screen of the computer", hidden: true });
  const vncBox = el("div", { id: "vnc", className: "vnc", hidden: true }), login = el("form", { className: "row", hidden: true });
  const shellBox = el("div", {}), screenBox = el("div", { hidden: true });
  const seg = el("div", { className: "seg" });
  const setMode = m => { termMode = m; for (const b of seg.children) b.classList.toggle("on", b.dataset.m === m); shellBox.hidden = m !== "shell"; screenBox.hidden = m !== "screen"; if (m === "shell") fitSoon(); };
  seg.append(...[["shell", "Shell"], ["screen", "Screen"]].map(([m, t]) => el("button", { textContent: t, dataset: { m }, onclick: () => setMode(m) })));
  const pick = picker(() => { updateNote(); });
  const updateNote = () => {
    const c = dev(current), live = terminal && terminal.sid;
    note.textContent = live ? "Connected to " + (dev(terminal.id) || {}).name + "." : c ? "You will be asked for your key passphrase after you open a shell on " + c.name + "." : "";
    screenNote.textContent = c && !c.screen ? "Screen view is off for " + c.name + ". Turn it on in Settings first." : "Show screen is a snapshot every couple of seconds. Control screen is live, Mac only. Both need an open shell.";
  };
  shellBox.append(card("", el("div", { className: "row", style: "margin-bottom:12px" }, btn("Open shell", () => startTerminal(current).then(updateNote), "primary", "terminal"), btn("Close", () => { stopTerminal(); updateNote(); }), note), termHost));
  screenBox.append(card("", el("div", { className: "row", style: "margin-bottom:12px" }, btn("Show screen", () => startScreen(img, screenNote), "primary", "screen"), btn("Control screen", () => startControl(img, vncBox, login, screenNote), "", "screen"), btn("Stop", () => stopScreen(img)), screenNote), login, img, vncBox));
  const root = el("div", { className: "page" }, pageHead("Shell", "Type commands on the computer, or look at its screen.", pick, seg), shellBox, screenBox);
  img.id = "screen";
  setMode(termMode); updateNote();
  return { root, update: updateNote, leave: () => { stopControl(); termHost.remove(); } };
}
const fitSoon = () => requestAnimationFrame(() => terminal && terminal.fit && terminal.fit());

async function startTerminal(id) {
  stopTerminal();
  const box = $("term"), term = new Terminal({ fontSize: 14, cursorBlink: true, theme: { background: "#0f0f10" } }), fit = new FitAddon.FitAddon();
  term.loadAddon(fit); term.open(box); fit.fit(); term.focus();
  const me = terminal = { term, sid: null, id, fit: () => fit.fit() };
  try { me.sid = (await api("/api/term/open", { id, cols: term.cols, rows: term.rows })).sid; }
  catch (e) { term.write(e.message); toast(e.message, true); return; }
  if (terminal !== me) return api("/api/term/close", { sid: me.sid });
  let queue = "", busy = false;
  me.send = async d => {
    queue += d;
    if (busy) return;
    busy = true;
    while (queue && terminal === me) { const data = queue.slice(0, 8000); queue = queue.slice(8000); await api("/api/term/write", { sid: me.sid, data }).catch(() => queue = ""); }
    busy = false;
  };
  term.onData(me.send);
  term.onResize(({ cols, rows }) => api("/api/term/resize", { sid: me.sid, cols, rows }).catch(() => {}));
  me.resize = () => fit.fit(); addEventListener("resize", me.resize);
  (async () => {
    while (terminal === me) {
      let r;
      try { r = await api("/api/term/read?sid=" + encodeURIComponent(me.sid)); } catch { r = { data: "", closed: true }; }
      term.write(Uint8Array.from(atob(r.data), ch => ch.charCodeAt(0)));
      if (r.closed) { term.write("\r\n[closed]\r\n"); me.sid = null; break; }
    }
  })();
}

function stopTerminal() {
  if (!terminal) return;
  const t = terminal; terminal = null;
  if (t.sid) api("/api/term/close", { sid: t.sid }).catch(() => {});
  stopScreen();
  if (t.resize) removeEventListener("resize", t.resize);
  t.term.dispose(); $("term").replaceChildren();
  folder = null;
}

async function startScreen(img, note) {
  stopScreen(img);
  if (!terminal || !terminal.sid) { note.textContent = "Open a shell first."; return; }
  const sid = terminal.sid;
  const tick = async () => {
    try {
      const r = await fetch("/api/screen?sid=" + encodeURIComponent(sid), { headers: { "X-Help": "1" } });
      if (!r.ok) { note.textContent = (await r.json()).error; img.hidden = true; return; }
      const url = URL.createObjectURL(await r.blob()), old = img.src;
      img.src = url; img.hidden = false; note.textContent = "Showing the screen.";
      if (old) URL.revokeObjectURL(old);
    } catch { note.textContent = "Lost the connection."; }
  };
  tick(); screenTimer = setInterval(tick, 2500);
}
let rfb = null, controlTry = 0;
const badPassword = new Set();  // computers whose stored password was refused: ask by hand
function stopControl() {
  controlTry++;
  if (rfb) rfb.disconnect();
  rfb = null;
  if ($("vnc")) $("vnc").hidden = true;
}
async function startControl(img, box, login, note) {
  stopScreen(img);
  login.hidden = true;
  if (!terminal || !terminal.sid) { note.textContent = "Open a shell first."; return; }
  const { sid, id } = terminal, mine = controlTry;
  note.textContent = "Connecting…";
  let RFB;
  try { RFB = (await import("/novnc/core/rfb.js")).default; }
  catch { note.textContent = "The VNC viewer is not installed on the server. Run server/setup.sh."; return; }
  if (mine !== controlTry) return;
  box.hidden = false; box.replaceChildren();
  const me = rfb = new RFB(box, location.origin.replace(/^http/, "ws") + "/api/vnc?sid=" + encodeURIComponent(sid));
  me.scaleViewport = true;
  me.addEventListener("connect", () => { note.textContent = "You are controlling the screen."; me.focus(); });
  me.addEventListener("disconnect", () => {
    if (rfb !== me) return;
    rfb = null; box.hidden = true; login.hidden = true;
    note.textContent = badPassword.has(id) ? "That sign-in was refused. Click Control screen again to type it." : "Disconnected. Check that the shell is open and Screen Sharing is on, on that Mac.";
  });
  me.addEventListener("securityfailure", () => badPassword.add(id));
  me.addEventListener("credentialsrequired", async () => {
    const c = dev(id) || {}, user = el("input", { type: "text", placeholder: "Mac user name", autocomplete: "off", value: c.report?.user || "" }),
      pass = el("input", { type: "password", placeholder: "Mac password", autocomplete: "off" });
    login.replaceChildren(user, pass, el("button", { className: "btn primary", type: "submit" }, "Sign in"));
    login.onsubmit = e => { e.preventDefault(); login.hidden = true; me.sendCredentials({ username: user.value, password: pass.value }); login.replaceChildren(); };
    if (!badPassword.has(id)) {
      pass.value = await api("/api/vnc-password?sid=" + encodeURIComponent(sid)).then(r => r.password, () => "");
      if (rfb !== me) return;
      if (user.value && pass.value) return login.onsubmit(new Event("submit"));
    }
    login.hidden = false; note.textContent = "Sign in with an account on that Mac.";
    (user.value ? pass : user).focus();
  });
}
function stopScreen(img = $("screen")) {
  stopControl();
  clearInterval(screenTimer); screenTimer = null;
  if (!img) return;
  if (img.src) URL.revokeObjectURL(img.src);
  img.removeAttribute("src"); img.hidden = true;
}

// ---- Files ----
async function fileRequest(url, options) {
  const r = await fetch(url, { method: "POST", ...options, headers: { "X-Help": "1" } });
  if (!r.ok) throw new Error((await r.json()).error || "Request failed");
  return r;
}
async function files(body) {
  if (!terminal || !terminal.sid) throw new Error("Open a shell and enter your passphrase first.");
  return (await fileRequest("/api/files", { body: JSON.stringify({ sid: terminal.sid, ...body }) })).json();
}

function filesPage() {
  const box = el("div"), root = el("div", { className: "page" }, pageHead("Files", "Browse, download and upload files on the computer."), box);
  const status = el("p", { className: "dim small" }), listing = el("div");
  const path = el("input", { type: "text", placeholder: "Folder" }), chooser = el("input", { type: "file", hidden: true });
  const show = () => {
    path.value = folder ? folder.path : "";
    const parts = folder ? folder.path.split("/").filter(Boolean) : [];
    crumbs.replaceChildren(btn("/", () => browse("/"), "sm ghost"), ...parts.flatMap((p, i) => [el("span", { className: "faint", textContent: "›" }), btn(p, () => browse("/" + parts.slice(0, i + 1).join("/")), "sm ghost")]));
    if (!folder) return listing.replaceChildren(empty("folder", "Pick \u201CShow home folder\u201D to start."));
    const rows = folder.files.slice().sort((a, b) => (b.dir - a.dir) || a.name.localeCompare(b.name)).map(f => {
      const p = join(folder.path, f.name);
      return el("div", { className: "file" + (f.dir ? " dir" : "") }, icon(f.dir ? "folder" : "file"),
        f.dir ? el("a", { className: "nm link", href: "", textContent: f.name, onclick: e => { e.preventDefault(); browse(p); } }) : el("span", { className: "nm", textContent: f.name }),
        el("span", { className: "dim small", textContent: f.dir ? "" : size(f.size) }),
        el("div", { className: "acts" }, f.dir ? "" : btn("", () => download(p, f.name), "sm ghost", "down"),
          btn("", async () => { const to = await ask("Rename", p, { ok: "Rename", input: f.name }); if (to && to !== f.name) change({ do: "rename", path: p, to: join(folder.path, to) }); }, "sm ghost", "edit"),
          btn("", async () => { if (await ask("Delete " + f.name + "?", p + "\nThis cannot be undone.", { ok: "Delete", danger: true })) change({ do: f.dir ? "rmdir" : "delete", path: p }); }, "sm ghost danger", "trash")));
    });
    listing.replaceChildren(...(rows.length ? rows : [empty("folder", "This folder is empty.")]));
  };
  const crumbs = el("div", { className: "crumbs" });
  const attempt = async work => { status.textContent = "Working…"; try { await work(); status.textContent = ""; } catch (e) { status.textContent = ""; toast(e.message, true); } };
  const browse = p => attempt(async () => { folder = await files({ do: "list", path: p }); show(); });
  const change = body => attempt(async () => { await files(body); folder = await files({ do: "list", path: folder.path }); show(); });
  const download = (p, name) => attempt(async () => {
    const r = await fileRequest("/api/files/download", { body: JSON.stringify({ sid: terminal && terminal.sid, path: p }) });
    const url = URL.createObjectURL(await r.blob());
    el("a", { href: url, download: name }).click(); setTimeout(() => URL.revokeObjectURL(url), 60000);
  });
  chooser.onchange = async () => {
    const file = chooser.files[0]; chooser.value = "";
    if (!file || !folder || !terminal) return;
    if (folder.files.some(f => f.name === file.name) && !await ask("Replace " + file.name + "?", "A file with that name is already here.", { ok: "Replace", danger: true })) return;
    attempt(async () => { await fileRequest("/api/files/upload?" + new URLSearchParams({ sid: terminal.sid, path: join(folder.path, file.name) }), { body: file }); folder = await files({ do: "list", path: folder.path }); show(); });
  };
  path.onkeydown = e => e.key === "Enter" && browse(path.value);
  const build = () => {
    const live = terminal && terminal.sid;
    if (!live) { box.replaceChildren(card("", empty("terminal", "Files travel over your shell. Open a shell on a computer first."), el("div", { className: "row", style: "justify-content:center" }, btn("Go to Shell", () => goto("#/terminal"), "primary", "terminal")))); return; }
    box.replaceChildren(card("", el("div", { className: "row" }, el("span", { className: "chip ok" }, el("i"), (dev(terminal.id) || {}).name || "Computer"), el("div", { className: "grow", style: "min-width:200px" }, path), btn("Go", () => browse(path.value), "", "play"), btn("Up", () => folder && browse(folder.path.replace(/\/[^\/]*\/?$/, "") || "/"), "", "up")),
      el("div", { className: "row", style: "margin:12px 0" }, btn("Home folder", () => browse("."), "sm"), btn("Upload file", () => folder ? chooser.click() : browse("."), "sm", "upload"),
        btn("New folder", async () => { const n = folder && await ask("New folder", "", { ok: "Create", input: "" }); if (n) change({ do: "mkdir", path: join(folder.path, n) }); }, "sm", "plus"), chooser, status),
      crumbs, listing));
    show(); if (!folder) browse(".");
  };
  build();
  return { root, update: () => { if (!!(terminal && terminal.sid) !== !!box.querySelector(".crumbs")) build(); } };
}

// ---- Commands ----
async function saveCommand(body) { try { await api("/api/commands", body); await load(); return true; } catch (e) { toast(e.message, true); return false; } }

function commandsPage() {
  const listBox = el("div", { className: "list" }), name = el("input", { type: "text", placeholder: "Name, such as Disk usage", maxLength: 60 }), text = el("textarea", { rows: 3, className: "mono", placeholder: "Command, such as df -h", maxLength: 4000, spellcheck: false });
  const run = async c => {
    if (!terminal || !terminal.sid) { toast("Open a shell first.", true); return goto("#/terminal"); }
    if (!await ask("Run in the open shell?", c.command, { ok: "Run" })) return;
    terminal.send(c.command.replace(/\r?\n/g, "\r") + "\r"); goto("#/terminal"); setMode_shell(); terminal.term.focus();
  };
  const update = () => listBox.replaceChildren(...(commands.length ? commands.map(c => el("div", {}, el("div", { className: "grow" }, el("strong", { textContent: c.name }), el("pre", { textContent: c.command })),
    btn("Run", () => run(c), "sm", "play"), btn("", async () => { if (await ask("Delete the saved command " + c.name + "?", "", { ok: "Delete", danger: true })) saveCommand({ do: "delete", id: c.id }); }, "sm ghost danger", "trash"))) : [empty("bolt", "No saved commands yet.")]));
  update();
  const root = el("div", { className: "page" }, pageHead("Commands", "Saved commands typed into your open shell, so you see the output."),
    el("div", { className: "cols" }, card("Saved", listBox), card("New command", field("Name", name), field("Command", text), el("div", { className: "row", style: "margin-top:16px" }, btn("Save command", async () => { if (await saveCommand({ name: name.value, command: text.value })) name.value = text.value = ""; }, "primary", "check")))));
  return { root, update };
}
const setMode_shell = () => { termMode = "shell"; };

// ---- Schedules ----
const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const SCHEDULE_ACTIONS = [["restart", "Restart computer"], ["install_updates", "Install updates"], ["clean_disk", "Empty Trash and temp files"], ["message", "Show a message"]];
const hhmm = (h, m) => String(h).padStart(2, "0") + ":" + String(m).padStart(2, "0");
function scheduleText(s) {
  const known = SCHEDULE_ACTIONS.find(a => a[0] === s.do);
  return (s.weekday === -1 ? "Every day" : WEEKDAYS[s.weekday]) + " at " + hhmm(s.hour, s.minute) + ": " + (known ? known[1] : s.do) + (s.do === "message" && s.text ? " (" + s.text + ")" : "")
    + (s.min_uptime_days > 0 ? ", only if running for at least " + s.min_uptime_days + " days" : "");
}
async function scheduleRequest(body) { try { await api("/api/schedule", body); toast(body.do === "add" ? "Scheduled" : "Deleted"); await load(); } catch (e) { toast(e.message, true); } }

function schedulesPage() {
  ensureCurrent();
  const listBox = el("div", { className: "list" });
  const who = el("select", {}, ...computers.map(c => el("option", { value: c.id, textContent: c.name }))); who.value = current;
  const action = el("select", {}, ...SCHEDULE_ACTIONS.map(([v, t]) => el("option", { value: v, textContent: t })));
  const message = el("input", { type: "text", placeholder: "A message to show on their screen", maxLength: 500 });
  const day = el("select", {}, el("option", { value: -1, textContent: "Every day" }), ...WEEKDAYS.map((d, i) => el("option", { value: i, textContent: d })));
  const time = el("input", { type: "time", value: "08:00" }), uptime = el("input", { type: "number", min: 0, placeholder: "Any" });
  const msgField = field("Message", message); msgField.hidden = true;
  action.onchange = () => msgField.hidden = action.value !== "message";
  const add = () => {
    if (!time.value) return toast("Pick a time.", true);
    const [hour, minute] = time.value.split(":").map(Number), body = { do: "add", device: who.value, action: action.value, weekday: Number(day.value), hour, minute, min_uptime_days: Number(uptime.value) || 0 };
    if (action.value === "message") body.text = message.value;
    scheduleRequest(body);
  };
  const update = () => {
    const items = computers.flatMap(c => list(c.schedules).map(s => ({ c, s })));
    listBox.replaceChildren(...(items.length ? items.map(({ c, s }) => el("div", {}, el("strong", { className: "who", textContent: c.name }), el("span", { className: "grow", textContent: scheduleText(s) }),
      btn("", async () => { if (await ask("Delete this schedule?", c.name + ": " + scheduleText(s), { ok: "Delete", danger: true })) scheduleRequest({ do: "delete", id: s.id }); }, "sm ghost danger", "trash"))) : [empty("clock", "No schedules yet.")]));
  };
  update();
  const root = el("div", { className: "page" }, pageHead("Schedules", "Run maintenance on its own, at a time that suits them."),
    el("div", { className: "cols" }, card("Upcoming", listBox), card("New schedule", field("Computer", who), field("Action", action), msgField,
      el("div", { className: "two" }, field("Day", day), field("Time", time)), field("Only if running for at least (days, optional)", uptime),
      el("div", { className: "row", style: "margin-top:16px" }, btn("Add schedule", add, "primary", "plus")))));
  return { root, update };
}

// ---- History ----
let hist = null, histBusy = false;
function chart(points, { unit = "", color = "var(--faint)", min, max, wide } = {}) {
  // drawn near its real width, so the labels stay readable
  const phone = innerWidth <= 860, W = wide && !phone ? 1120 : 340, H = wide && !phone ? 280 : 160, L = 34, R = 6, T = 10, B = 22, ts = points.map(p => p[0]), vs = points.map(p => p[1]);
  const t0 = Math.min(...ts), t1 = Math.max(...ts);
  let lo = min !== undefined ? min : Math.min(...vs), hi = max !== undefined ? max : Math.max(...vs);
  if (hi === lo) { hi += 1; lo = Math.max(0, lo - 1); }
  const x = t => L + (t1 > t0 ? (t - t0) / (t1 - t0) : .5) * (W - L - R), y = v => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const NS = "http://www.w3.org/2000/svg", mk = (n, a, t) => { const e = document.createElementNS(NS, n); for (const k in a) e.setAttribute(k, a[k]); if (t) e.textContent = t; return e; };
  const svg = mk("svg", { viewBox: `0 0 ${W} ${H}`, role: "img" });
  for (const f of [0, .5, 1]) { const v = lo + (hi - lo) * f; svg.append(mk("line", { class: "grid", x1: L, x2: W - R, y1: y(v), y2: y(v) }), mk("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end" }, Math.round(v))); }
  const d = points.map(p => x(p[0]).toFixed(1) + "," + y(p[1]).toFixed(1));
  if (points.length > 1) svg.append(mk("polygon", { class: "area", points: `${x(t0)},${H - B} ${d.join(" ")} ${x(t1)},${H - B}` }), mk("polyline", { class: "line", points: d.join(" ") }));
  const fmt = t => new Date(t * 1000).toLocaleDateString([], { month: "short", day: "numeric" });
  svg.append(mk("text", { x: L, y: H - 5 }, fmt(t0)), mk("text", { x: W - R, y: H - 5, "text-anchor": "end" }, "now"));
  const dot = mk("circle", { class: "dot", r: 5, cx: -10, cy: -10 }); svg.append(dot);
  const tip = el("div", { className: "tip" }), box = el("div", { className: "chart", style: "--c:" + color }, svg, tip);
  box.onpointermove = e => {
    const r = svg.getBoundingClientRect(), px = (e.clientX - r.left) / r.width * W;
    const p = points.reduce((a, b) => Math.abs(x(b[0]) - px) < Math.abs(x(a[0]) - px) ? b : a);
    dot.style.visibility = "visible"; dot.setAttribute("cx", x(p[0])); dot.setAttribute("cy", y(p[1]));
    tip.style.left = x(p[0]) / W * r.width + "px"; tip.style.top = y(p[1]) / H * r.height + "px";
    tip.textContent = p[1] + unit + " · " + new Date(p[0] * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }); tip.classList.add("on");
  };
  box.onpointerleave = () => { tip.classList.remove("on"); dot.style.visibility = "hidden"; };
  return box;
}

function historyPage() {
  const out = el("div", { className: "stack" });
  const pick = picker(() => { hist = null; fetchHist(); draw(); });
  const root = el("div", { className: "page" }, pageHead("History", "The last 30 days.", pick), out);
  const fetchHist = () => {
    ensureCurrent(); const id = current;
    if (!id || histBusy || (hist && hist.id === id && Date.now() - hist.at < 60000)) return;
    histBusy = true;
    api("/api/history?id=" + encodeURIComponent(id)).then(d => { hist = { id, at: Date.now(), ...d }; }, () => { hist = { id, at: Date.now(), error: true }; })
      .finally(() => { histBusy = false; if (view && view.root === root) draw(); });
  };
  const draw = () => {
    const h = hist && hist.id === current ? hist : null;
    if (!computers.length) return out.replaceChildren(card("", empty("chart", "No computers yet.")));
    if (!h) { out.replaceChildren(el("div", { className: "skel" })); return fetchHist(); }
    if (h.error) return out.replaceChildren(card("", empty("chart", "History is not available right now.")));
    const series = list(h.series), cols = el("div", { className: "hist" });
    const panel = (key, label, unit, opts) => {
      const pts = series.filter(s => typeof s[key] === "number").map(s => [s.t, s[key]]);
      return card(label, pts.length ? [el("div", { className: "big", textContent: pts[pts.length - 1][1] + unit }), pts.length > 1 ? chart(pts, { unit, ...opts }) : el("p", { className: "dim", textContent: "Not enough readings for a chart yet." })] : el("p", { className: "dim", textContent: "No readings yet." }));
    };
    cols.append(panel("disk_free_gb", "Disk free", " GB", { color: "var(--accent)", wide: true }), panel("battery", "Battery", "%", { min: 0, max: 100 }), panel("mem_used_pct", "Memory in use", "%", { min: 0, max: 100 }), panel("cpu_load", "CPU busy", "%", { min: 0, max: 100 }));
    const events = list(h.events).slice(0, 30);
    out.replaceChildren(cols, card("Problems", events.length ? el("div", { className: "timeline" }, ...events.map(e => el("div", { className: e.cleared_at ? "done" : "" },
      el("div", { textContent: e.text }), el("div", { className: "dim small", textContent: "Started " + ago(e.at) + (e.cleared_at ? ", cleared " + ago(e.cleared_at) : ", still open") })))) : el("p", { className: "dim", textContent: "No problems recorded." })));
  };
  draw();
  return { root, update: () => { fetchHist(); } };
}

// ---- Settings ----
function settingsPage() {
  ensureCurrent();
  const body = el("div"), pick = picker(() => build());
  const root = el("div", { className: "page" }, pageHead("Settings", "Per-computer options.", pick), body);
  const build = () => {
    const c = dev(current);
    if (!c) return body.replaceChildren(card("", empty("settings", "No computers yet.")));
    const name = el("input", { type: "text", value: c.name }), notes = el("textarea", { rows: 3, value: c.notes });
    const shell = el("input", { type: "checkbox", checked: c.shell }), screenOn = el("input", { type: "checkbox", checked: c.screen }), gear = el("div");
    const addGear = (g = { name: "", host: "" }) => {
      const row = el("div", { className: "row", style: "margin-top:8px" }, el("div", { className: "grow" }, el("input", { type: "text", value: g.name, placeholder: "Router" })), el("div", { className: "grow" }, el("input", { type: "text", value: g.host, placeholder: "192.168.1.1" })));
      row.append(btn("", () => row.remove(), "sm ghost danger", "trash")); gear.append(row);
    };
    c.gear.forEach(addGear);
    const save = () => send({ id: c.id, do: "save", name: name.value, notes: notes.value, shell: shell.checked, screen: screenOn.checked,
      gear: [...gear.children].map(r => { const [n, h] = r.querySelectorAll("input"); return { name: n.value, host: h.value }; }).filter(g => g.name || g.host) }, "Saved");
    body.replaceChildren(el("div", { className: "cols" },
      card("General", field("Name", name), field("Notes", notes)),
      card("Access", el("label", { className: "switch" }, el("span", { className: "t" }, "Allow shell access", el("small", { textContent: "Lets you open a terminal and browse files." })), shell),
        el("label", { className: "switch" }, el("span", { className: "t" }, "Allow screen view", el("small", { textContent: "Off by default. Lets you see their screen, and on a Mac control it, while you have a shell open." })), screenOn)),
      card("Other devices this computer checks", gear, el("div", { className: "row", style: "margin-top:16px" }, btn("Add device", () => addGear(), "sm", "plus")))),
      el("div", { className: "row", style: "margin-top:16px;justify-content:space-between" },
        // only a Mac agent new enough to remove itself reports this
        c.report.uninstall ? btn("Uninstall Help Agent", async () => { if (await ask("Uninstall Help Agent from " + c.name + "?", "It removes itself and leaves the console. Remote Login, Screen Sharing and Blender are left as they are.", { ok: "Uninstall", danger: true })) send({ id: c.id, do: "uninstall" }, "Queued for " + c.name); }, "danger", "trash") : "",
        btn("Remove computer", async () => { if (await ask("Remove " + c.name + "?", "It will disappear from the console.", { ok: "Remove", danger: true })) { await send({ id: c.id, do: "remove" }, "Removed"); current = ""; goto("#/devices"); } }, "danger", "trash"),
        btn("Save changes", save, "primary", "check")));
  };
  build();
  return { root, update: () => { if (!dev(current) || !body.firstChild) build(); } };
}

// ---- shell: routing, sidebar, theme ----
const NAV = [["render", "Render", "film"], ["devices", "Computers", "devices"], ["terminal", "Shell", "terminal"], ["files", "Files", "folder"], ["commands", "Commands", "bolt"],
  ["", "Support"], ["overview", "Health", "home"], ["gear", "Gear", "gear"], ["schedules", "Schedules", "clock"], ["history", "History", "chart"], ["settings", "Settings", "settings"]];
const PAGES = { render: renderPage, add: addPage, overview: overviewPage, devices: devicesPage, gear: gearPage, terminal: terminalPage, files: filesPage, commands: commandsPage, schedules: schedulesPage, history: historyPage, settings: settingsPage };

function route() {
  const parts = location.hash.replace(/^#\/?/, "").split("/"), key = parts[0] || "render";
  if (parts.length === 1 && dev(parts[0])) return goto("#/devices/" + parts[0]); // old links
  const name = PAGES[key] ? key : "render";
  if (view && view.leave) view.leave();
  if (view && view.name === "terminal") fitSoon();
  document.body.classList.remove("menu");
  const main = $("view");
  if (!computers.length && !loaded) { main.replaceChildren(el("div", { className: "page" }, el("div", { className: "grid" }, el("div", { className: "skel" }), el("div", { className: "skel" }), el("div", { className: "skel" })))); view = null; return; }
  view = key === "devices" && parts[1] ? { name, ...deviceDetailPage(parts[1]) } : { name, ...PAGES[name]() };
  main.replaceChildren(view.root); if (name === "add") fillInstall({ install: installCmds, via, key: keyPath });
  if (view.root.querySelector("#term") === null && name === "terminal") fitSoon();
  const t = $("title"); t.textContent = name === "add" ? "Add a computer" : NAV.find(n => n[0] === name)[1];
  document.title = t.textContent + " · Help Agent";
  for (const a of document.querySelectorAll("nav a")) a.classList.toggle("on", a.dataset.k === name);
  window.scrollTo(0, 0);
}

function buildShell() {
  const nav = $("nav");
  nav.replaceChildren(...NAV.map(([k, t, ic]) => !k ? el("h3", { textContent: t }) : el("a", { href: "#/" + k, dataset: { k } }, icon(ic), t, k === "devices" ? el("span", { className: "count", id: "badge", hidden: true }) : "")));
  $("brandicon").append(icon("film")); $("menu").prepend(icon("menu"));
  $("menu").onclick = () => document.body.classList.toggle("menu");
  $("scrim").onclick = () => document.body.classList.remove("menu");
  $("signout").prepend(icon("out")); $("themebtn").prepend(icon("moon"));
  $("signout").onclick = () => api("/api/logout", {}).finally(() => location.href = "/login");
  $("themebtn").onclick = () => {
    const dark = matchMedia("(prefers-color-scheme: dark)").matches, now = document.documentElement.dataset.theme || (dark ? "dark" : "light"), next = now === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next; localStorage.setItem("ha_theme", next);
  };
  addEventListener("keydown", e => { if (e.key === "Escape") document.body.classList.remove("menu"); });
}

let loaded = false;
async function load() {
  try {
    const d = await api("/api/all");
    computers = d.computers; commands = d.commands; fillInstall(d);
    const bad = computers.filter(c => stateOf(c) === "bad").length; $("badge").hidden = !bad; $("badge").textContent = bad;
    if (!loaded) { loaded = true; ensureCurrent(); route(); } else if (view && view.update) view.update();
    $("offline").hidden = true;
  } catch (e) { $("offline").hidden = false; }
}

buildShell();
addEventListener("hashchange", route);
route();
load();
setInterval(load, 10000);
