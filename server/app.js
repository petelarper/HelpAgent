// Everything a computer reports is shown as text, never as HTML.
const $ = id => document.getElementById(id);
const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const onOff = v => v === undefined ? undefined : v ? "On" : "Off";
const ago = t => { const m = Math.round((Date.now() / 1000 - t) / 60); return m < 2 ? "just now" : m < 120 ? m + " minutes ago" : m < 2880 ? Math.round(m / 60) + " hours ago" : Math.round(m / 1440) + " days ago"; };
let computers = [], commands = [], shown = null, terminal = null, folder = null, screenTimer = null;

async function api(path, body) {
  const r = await fetch(path, { method: body ? "POST" : "GET", headers: { "X-Help": "1" }, body: body && JSON.stringify(body) });
  if (r.status === 401) { location.href = "/login"; throw new Error("Sign in again."); }
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || "Request failed");
  return data;
}

const list = v => Array.isArray(v) ? v : [];
function health(c) {
  const r = c.report, out = [];
  if (!c.online) return [el("p", { className: "bad", textContent: r.checked ? "Offline. Last seen " + ago(r.checked) + "." : "Offline. Never seen yet." })];
  for (const p of list(r.problems)) out.push(el("p", { className: "bad", textContent: p }));
  for (const g of list(r.gear)) out.push(el("p", { className: g.online ? "ok" : "bad", textContent: g.name + ": " + (g.online ? "connected" : "not answering") }));
  if (!list(r.problems).length && list(r.gear).every(g => g.online)) out.unshift(el("p", { className: "ok", textContent: "Everything looks fine." }));
  return out;
}

function details(c) {
  const r = c.report, dl = el("dl");
  const rows = [["System", r.os], ["User", r.user], ["Storage", r.disk_total_gb && r.disk_free_gb + " GB free of " + r.disk_total_gb + " GB"],
    ["Battery", r.battery === undefined ? undefined : r.battery + "%" + (r.power ? ", " + r.power : "")], ["Updates waiting", r.updates],
    ["Virus protection", onOff(r.antivirus)], ["Firewall", onOff(r.firewall)], ["Disk encryption", onOff(r.encrypted)],
    ["Days since restart", r.uptime_days], ["Printers", list(r.printers).map(p => p.name).join(", ") || undefined],
    ["Agent version", r.version], ["Shell from your computer", c.ssh ? el("code", { textContent: c.ssh }) : undefined]];
  for (const [k, v] of rows) if (v !== undefined && v !== "") dl.append(el("dt", { textContent: k }), el("dd", {}, v));
  return dl;
}

const button = (textContent, onclick, className = "") => el("button", { textContent, onclick, className });

function showCommands() {
  if (!$("saved")) return;
  $("saved").replaceChildren(...commands.map(c => el("div", { className: "saved" },
    el("div", {}, el("strong", { textContent: c.name }), el("pre", { textContent: c.command })),
    button("Run", () => runCommand(c)),
    button("Delete", () => confirm("Delete the saved command " + c.name + "?") && saveCommand({ do: "delete", id: c.id }), "bad"))));
}

async function saveCommand(body) {
  try { await api("/api/commands", body); $("cmdnote").textContent = ""; await load(); return true; }
  catch (e) { $("cmdnote").textContent = e.message; return false; }
}

// Saved commands are typed into your open shell, so you see them and their output.
function runCommand(c) {
  if (!terminal || !terminal.sid) { $("cmdnote").textContent = "Open a shell first."; return; }
  if (!confirm("Run this in the open shell?\n\n" + c.command)) return;
  $("cmdnote").textContent = "";
  terminal.send(c.command.replace(/\r?\n/g, "\r") + "\r");
  terminal.term.focus();
}

// ---- files ----

const join = (dir, name) => dir.replace(/\/$/, "") + "/" + name;
const size = n => n === undefined ? "" : n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB";

async function fileRequest(url, options) {
  const r = await fetch(url, { method: "POST", ...options, headers: { "X-Help": "1" } });
  if (!r.ok) throw new Error((await r.json()).error || "Request failed");
  return r;
}

async function files(body) {
  if (!terminal || !terminal.sid) throw new Error("Open a shell and enter your passphrase first.");
  return (await fileRequest("/api/files", { body: JSON.stringify({ sid: terminal.sid, ...body }) })).json();
}

async function attempt(work) {
  const note = $("filenote");
  note.textContent = "Working…";
  try { await work(); note.textContent = ""; }
  catch (e) { note.textContent = e.message; }
}

const browse = path => attempt(async () => { folder = await files({ do: "list", path }); showFiles(); });
const change = body => attempt(async () => { await files(body); folder = await files({ do: "list", path: folder.path }); showFiles(); });

function download(path, name) {
  attempt(async () => {
    const r = await fileRequest("/api/files/download", { body: JSON.stringify({ sid: terminal && terminal.sid, path }) });
    const url = URL.createObjectURL(await r.blob());
    el("a", { href: url, download: name }).click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  });
}

function upload(input) {
  const file = input.files[0];
  input.value = "";
  if (!file || !folder || !terminal) return;
  if (folder.files.some(f => f.name === file.name) && !confirm("Replace " + file.name + "?")) return;
  attempt(async () => {
    const q = new URLSearchParams({ sid: terminal.sid, path: join(folder.path, file.name) });
    await fileRequest("/api/files/upload?" + q, { body: file });
    folder = await files({ do: "list", path: folder.path });
    showFiles();
  });
}

function showFiles() {
  $("path").value = folder.path;
  $("files").replaceChildren(...folder.files.map(f => {
    const path = join(folder.path, f.name);
    const name = f.dir
      ? el("a", { href: "", textContent: f.name + "/", onclick: e => { e.preventDefault(); browse(path); } })
      : el("span", { textContent: f.name });
    return el("div", { className: "file" }, name, el("span", { className: "dim", textContent: f.dir ? "" : size(f.size) }),
      f.dir ? "" : button("Download", () => download(path, f.name)),
      button("Rename", () => { const to = prompt("New name", f.name); if (to && to !== f.name) change({ do: "rename", path, to: join(folder.path, to) }); }),
      button("Delete", () => confirm("Delete " + path + "? This cannot be undone.") && change({ do: f.dir ? "rmdir" : "delete", path }), "bad"));
  }));
}

const SVG_NS = "http://www.w3.org/2000/svg";
const signal = s => s < 0 ? s + " dBm" : s + "%";
const backupWhen = d => d === 0 ? "Today" : d === 1 ? "Yesterday" : d + " days ago";

// Extra rows for the device page's details list (memory, CPU, Wi-Fi, backup, battery health, internet).
function moreRows(r) {
  const rows = [["Memory", typeof r.mem_used_pct === "number" ? r.mem_used_pct + "% in use" : undefined],
    ["CPU", typeof r.cpu_load === "number" ? r.cpu_load + "% busy" : undefined],
    ["Wi-Fi", r.wifi ? r.wifi + (typeof r.wifi_signal === "number" ? ", " + signal(r.wifi_signal) : "") : undefined],
    ["Last backup", typeof r.last_backup_days === "number" ? backupWhen(r.last_backup_days) : undefined],
    ["Battery health", typeof r.battery_health === "number" ? r.battery_health + "%" : r.battery_health || undefined],
    ["Internet", r.internet === undefined ? undefined : r.internet ? "Connected" : "No connection"]];
  return rows.filter(([, v]) => v !== undefined && v !== "").flatMap(([k, v]) => [el("dt", { textContent: k }), el("dd", { textContent: v })]);
}

// A small line chart drawn as inline SVG. points are [time, value], oldest first.
function spark(points, label) {
  const ts = points.map(p => p[0]), vs = points.map(p => p[1]);
  const t0 = Math.min(...ts), t1 = Math.max(...ts), v0 = Math.min(...vs), v1 = Math.max(...vs);
  const xy = ([t, v]) => {
    const x = t1 > t0 ? (t - t0) / (t1 - t0) : 0.5, y = v1 > v0 ? (v - v0) / (v1 - v0) : 0.5;
    return (2 + x * 296).toFixed(1) + "," + (58 - y * 56).toFixed(1);
  };
  const svg = document.createElementNS(SVG_NS, "svg"), line = document.createElementNS(SVG_NS, "polyline");
  svg.setAttribute("viewBox", "0 0 300 60");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("class", "spark");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", label);
  line.setAttribute("points", points.map(xy).join(" "));
  svg.append(line);
  return svg;
}

// The 30-day history for the device page: one fetch at most every 60 s.
let hist = null, histAt = 0, histBusy = false;
function refreshHistory(c) {
  if (histBusy || (hist && hist.id === c.id && Date.now() - histAt < 60000)) return;
  const id = c.id;
  histBusy = true;
  api("/api/history?id=" + encodeURIComponent(id))
    .then(d => { hist = { id, ...d }; }, () => { hist = { id, error: true }; })
    .finally(() => {
      histBusy = false; histAt = Date.now();
      const cur = computers.find(x => x.id === id);
      if (shown === id && cur) status(cur);
    });
}

function historyBox(h) {
  const box = el("div", { className: "history" }, el("h3", { textContent: "Last 30 days" }));
  if (!h) return box.append(el("p", { className: "dim", textContent: "Loading history…" })), box;
  if (h.error) return box.append(el("p", { className: "dim", textContent: "History is not available right now." })), box;
  const series = list(h.series);
  const chart = (key, label, unit) => {
    const pts = series.filter(s => typeof s[key] === "number").map(s => [s.t, s[key]]);
    if (!pts.length) return el("p", { className: "dim", textContent: label + ": no readings yet." });
    const last = pts[pts.length - 1][1];
    return el("div", { className: "chart" }, el("p", { textContent: label + ": " + last + unit + " now" }),
      pts.length > 1 ? spark(pts, label) : el("p", { className: "dim", textContent: "Not enough readings for a chart yet." }));
  };
  const events = list(h.events).slice(0, 30).map(e => el("p", { className: e.cleared_at ? "dim" : "bad",
    textContent: "Started " + ago(e.at) + (e.cleared_at ? ", cleared " + ago(e.cleared_at) : "") + ": " + e.text }));
  box.append(chart("disk_free_gb", "Disk free", " GB"), chart("battery", "Battery", "%"), el("h3", { textContent: "History" }),
    ...(events.length ? events : [el("p", { className: "dim", textContent: "No problems recorded." })]));
  return box;
}

function status(c) {
  const box = $("status"), dl = details(c);
  dl.append(...moreRows(c.report));
  box.replaceChildren(el("h2", { textContent: c.name }), ...health(c), dl);
  if (c.waiting.length) box.append(el("p", { className: "dim", textContent: "Waiting for the computer: " + c.waiting.join(", ") }));
  box.append(historyBox(hist && hist.id === c.id ? hist : null));
  refreshHistory(c);
  $("log").replaceChildren(...c.log.map(e => el("p", { className: "dim", textContent: ago(e.at) + ": " + e.text })));
}

// Home page: one card per computer, with its gear cards underneath.
function firstLine(c) {
  const r = c.report;
  if (!c.online) return "Offline.";
  if (list(r.problems).length) return r.problems[0];
  if (r.internet === false) return "This computer has no internet connection.";
  const g = list(r.gear).find(g => !g.online);
  return g ? g.name + " is not answering." : "Everything looks fine.";
}

function inkRow(s) {
  const known = typeof s.level === "number" && s.level >= 0, pct = known ? Math.min(100, s.level) : 0;
  const fill = el("span", { className: pct < 15 ? "low" : "" });
  fill.style.width = pct + "%";
  return el("div", { className: "ink" }, el("span", { textContent: s.name }),
    known ? el("div", { className: "bar" }, fill) : el("span", { className: "dim", textContent: "level unknown" }),
    el("span", { textContent: known ? pct + "%" : "" }));
}

function gearCard(g, online) {
  const state = !online ? "not checked" : !g.online ? "not answering" : g.state === "stopped" ? "stopped" : "connected";
  const cls = !online ? "dim" : g.online ? "ok" : "bad";
  return el("div", { className: "gear" }, el("div", {}, el("strong", { textContent: g.name }), " ", el("span", { className: cls, textContent: state })),
    ...list(g.supplies).map(inkRow));
}

function homeCard(c) {
  const r = c.report, bad = c.online && (list(r.problems).length || r.internet === false || list(r.gear).some(g => !g.online));
  const dot = !c.online ? "off" : bad ? "bad" : "ok", cls = !c.online ? "dim" : bad ? "bad" : "ok";
  return el("a", { className: "card", href: "#" + c.id },
    el("section", {},
      el("h2", {}, el("span", { className: "dot " + dot }), c.name),
      el("p", { className: cls, textContent: firstLine(c) }),
      el("p", { className: "dim", textContent: r.checked ? "Last seen " + ago(r.checked) : "Never seen yet." }),
      el("p", { className: "dim", textContent: c.notes }),
      ...list(r.gear).map(g => gearCard(g, c.online))));
}

async function send(body, done) {
  const note = $("note");
  try { await api("/api/device", body); note.className = "ok"; note.textContent = done; await load(); }
  catch (e) { note.className = "bad"; note.textContent = e.message; }
}

// The settings page is built once, so refreshing never overwrites what you are typing.
function open(c) {
  const name = el("input", { type: "text", value: c.name }), notes = el("textarea", { rows: 3, value: c.notes });
  const shell = el("input", { type: "checkbox", checked: c.shell });
  const screenOn = el("input", { type: "checkbox", checked: c.screen }), gear = el("div");
  const addGear = (g = { name: "", host: "" }) => {
    const row = el("div", { className: "row" }, el("input", { type: "text", value: g.name, placeholder: "Router" }), el("input", { type: "text", value: g.host, placeholder: "192.168.1.1" }));
    row.append(el("button", { textContent: "Delete", onclick: () => row.remove() }));
    gear.append(row);
  };
  c.gear.forEach(addGear);
  const save = () => send({ id: c.id, do: "save", name: name.value, notes: notes.value, shell: shell.checked, screen: screenOn.checked,
    gear: [...gear.children].map(r => { const [n, h] = r.querySelectorAll("input"); return { name: n.value, host: h.value }; }).filter(g => g.name || g.host) }, "Saved.");
  const message = el("input", { type: "text", placeholder: "A message to show on their screen", maxLength: 500 });
  const cmdName = el("input", { type: "text", placeholder: "Name, such as Disk usage", maxLength: 60 });
  const cmdText = el("textarea", { rows: 2, placeholder: "Command, such as df -h", maxLength: 4000, spellcheck: false });
  const path = el("input", { type: "text", id: "path", placeholder: "Folder" });
  path.onkeydown = e => e.key === "Enter" && browse(path.value);
  const chooser = el("input", { type: "file", hidden: true });
  chooser.onchange = () => upload(chooser);
  folder = null;

  $("device").replaceChildren(
    el("p", {}, el("a", { href: "#", textContent: "← All computers" })),
    el("section", { id: "status" }),
    el("section", {}, el("h3", { textContent: "Controls" }),
      el("div", { className: "row" }, message, button("Send", () => send({ id: c.id, do: "message", text: message.value }, "Message queued.").then(() => message.value = ""))),
      el("div", { className: "row" },
        button("Restart computer", () => confirm("Restart " + c.name + "?") && send({ id: c.id, do: "restart" }, "Restart queued.")),
        button("Check for agent update", () => send({ id: c.id, do: "update" }, "Queued.")),
        button("Remove", () => confirm("Remove " + c.name + " from the console?") && send({ id: c.id, do: "remove" }, "Removed.").then(() => location.hash = ""), "bad")),
      el("div", { className: "row" },
        button("Install updates", () => confirm("Check for and install updates on " + c.name + "? They may need to approve it on the computer.") && send({ id: c.id, do: "install_updates" }, "Queued.")),
        button("Empty Trash and temp files", () => confirm("Empty the Trash and temporary files on " + c.name + "? Anything in the Trash will be gone for good.") && send({ id: c.id, do: "clean_disk" }, "Queued.")),
        button("Clear stuck print jobs", () => confirm("Cancel all waiting print jobs on " + c.name + "?") && send({ id: c.id, do: "clear_print_jobs" }, "Queued.")),
        button("Restart printing", () => confirm("Restart printing on " + c.name + "?") && send({ id: c.id, do: "restart_printing" }, "Queued."))),
      el("p", { id: "note" })),
    scheduleSection(c),
    el("section", {}, el("h3", { textContent: "Terminal" }),
      el("div", { className: "row" }, button("Open shell", () => startTerminal(c.id)), button("Close", stopTerminal)),
      el("p", { id: "termnote", className: "dim", textContent: "You will be asked for your key passphrase." }),
      el("div", { id: "term", hidden: true })),
    el("section", {}, el("h3", { textContent: "Screen" }),
      el("div", { className: "row" }, button("Show screen", startScreen), button("Stop", stopScreen)),
      el("p", { className: "dim" }, "A snapshot every couple of seconds, not live control."),
      el("p", { id: "screennote", className: "dim" }), el("img", { id: "screen", hidden: true })),
    el("section", {}, el("h3", { textContent: "Saved commands" }), el("div", { id: "saved" }),
      el("label", {}, "New command", cmdName), cmdText,
      el("div", { className: "row" }, button("Save command", async () => { if (await saveCommand({ name: cmdName.value, command: cmdText.value })) cmdName.value = cmdText.value = ""; })),
      el("p", { id: "cmdnote", className: "bad" })),
    el("section", {}, el("h3", { textContent: "Files" }),
      el("div", { className: "row" }, path, button("Go", () => browse(path.value)),
        button("Up", () => folder && browse(folder.path.replace(/\/[^\/]*\/?$/, "") || "/"))),
      el("div", { className: "row" }, button("Show home folder", () => browse(".")),
        button("Upload file", () => folder ? chooser.click() : browse(".")),
        button("New folder", () => { const n = folder && prompt("Folder name"); if (n) change({ do: "mkdir", path: join(folder.path, n) }); }), chooser),
      el("p", { id: "filenote", className: "dim", textContent: "Open a shell and enter your passphrase first." }),
      el("div", { id: "files" })),
    el("section", {}, el("h3", { textContent: "Settings" }),
      el("label", {}, "Name", name), el("label", {}, "Notes", notes),
      el("label", {}, shell, " Allow shell access"),
      el("label", { textContent: "Other devices this computer checks" }), gear,
      el("div", { className: "row" }, button("Add device", () => addGear()), button("Save", save))),
    el("section", {}, el("h3", { textContent: "Activity" }), el("div", { id: "log" })));
  status(c);
  showCommands();
}

// ---- schedules ----

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const SCHEDULE_ACTIONS = [["restart", "Restart computer"], ["install_updates", "Install updates"], ["clean_disk", "Empty Trash and temp files"], ["message", "Show a message"]];
const hhmm = (h, m) => String(h).padStart(2, "0") + ":" + String(m).padStart(2, "0");

function scheduleText(s) {
  const known = SCHEDULE_ACTIONS.find(a => a[0] === s.do);
  const when = (s.weekday === -1 ? "Every day" : WEEKDAYS[s.weekday]) + " at " + hhmm(s.hour, s.minute);
  const text = s.do === "message" && s.text ? " (" + s.text + ")" : "";
  const uptime = s.min_uptime_days > 0 ? ", only if running for at least " + s.min_uptime_days + " days" : "";
  return when + ": " + (known ? known[1] : s.do) + text + uptime;
}

// One row per schedule, or a note when there are none.
function scheduleRows(c) {
  const items = list(c.schedules);
  if (!items.length) return [el("p", { className: "dim", textContent: "No schedules yet." })];
  return items.map(s => el("div", { className: "saved" },
    el("span", { textContent: scheduleText(s) }),
    button("Delete", () => confirm("Delete this schedule?") && scheduleRequest({ do: "delete", id: s.id }), "bad")));
}

// Rebuilds only the list, from the latest report, after an add or delete.
function showSchedules() {
  const box = $("schedules"), c = computers.find(x => x.id === shown);
  if (box && c) box.replaceChildren(...scheduleRows(c));
}

async function scheduleRequest(body) {
  const note = $("schednote");
  try { await api("/api/schedule", body); note.className = "ok"; note.textContent = body.do === "add" ? "Scheduled." : "Deleted."; await load(); showSchedules(); }
  catch (e) { note.className = "bad"; note.textContent = e.message; }
}

function scheduleSection(c) {
  const action = el("select", {}, ...SCHEDULE_ACTIONS.map(([v, t]) => el("option", { value: v, textContent: t })));
  const message = el("input", { type: "text", placeholder: "A message to show on their screen", maxLength: 500 });
  const day = el("select", {}, el("option", { value: -1, textContent: "Every day" }), ...WEEKDAYS.map((d, i) => el("option", { value: i, textContent: d })));
  const time = el("input", { type: "time", value: "08:00" });
  const uptime = el("input", { type: "number", min: 0, placeholder: "Any" });
  const add = () => {
    if (!time.value) { $("schednote").className = "bad"; $("schednote").textContent = "Pick a time."; return; }
    const [hour, minute] = time.value.split(":").map(Number);
    const body = { do: "add", device: c.id, action: action.value, weekday: Number(day.value), hour, minute, min_uptime_days: Number(uptime.value) || 0 };
    if (action.value === "message") body.text = message.value;
    scheduleRequest(body);
  };
  return el("section", {}, el("h3", { textContent: "Schedule" }), el("div", { id: "schedules" }, ...scheduleRows(c)),
    el("label", {}, "Action", action), el("label", {}, "Message (for Show a message)", message),
    el("div", { className: "row" }, el("label", {}, "Day", day), el("label", {}, "Time", time)),
    el("label", {}, "Only if running for at least (days, optional)", uptime),
    el("div", { className: "row" }, button("Add schedule", add)),
    el("p", { id: "schednote" }));
}

async function startTerminal(id) {
  stopTerminal();
  const box = $("term"); box.hidden = false;
  const term = new Terminal({ fontSize: 14, cursorBlink: true }), fit = new FitAddon.FitAddon();
  term.loadAddon(fit); term.open(box); fit.fit(); term.focus();
  const me = terminal = { term, sid: null };
  try { me.sid = (await api("/api/term/open", { id, cols: term.cols, rows: term.rows })).sid; }
  catch (e) { term.write(e.message); return; }
  if (terminal !== me) return api("/api/term/close", { sid: me.sid });
  // send keystrokes one request at a time, so they arrive in order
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
  while (terminal === me) {
    let r;
    try { r = await api("/api/term/read?sid=" + encodeURIComponent(me.sid)); }
    catch { r = { data: "", closed: true }; }
    term.write(Uint8Array.from(atob(r.data), ch => ch.charCodeAt(0)));
    if (r.closed) { term.write("\r\n[closed]\r\n"); break; }
  }
}

async function startScreen() {
  stopScreen();
  if (!terminal || !terminal.sid) return $("screennote").textContent = "Open a shell first.";
  const sid = terminal.sid, img = $("screen"), note = $("screennote");
  const tick = async () => {
    try {
      const r = await fetch("/api/screen?sid=" + encodeURIComponent(sid), { headers: { "X-Help": "1" } });
      if (!r.ok) { note.textContent = (await r.json()).error; img.hidden = true; return; }
      const url = URL.createObjectURL(await r.blob()), old = img.src;
      img.src = url; img.hidden = false; note.textContent = "";
      if (old) URL.revokeObjectURL(old);
    } catch { note.textContent = "Lost the connection."; }
  };
  tick();
  screenTimer = setInterval(tick, 2500);
}

function stopScreen() {
  clearInterval(screenTimer); screenTimer = null;
  const img = $("screen"); if (!img) return;
  if (img.src) URL.revokeObjectURL(img.src);
  img.src = ""; img.hidden = true;
}

function stopTerminal() {
  if (!terminal) return;
  const t = terminal; terminal = null;
  if (t.sid) api("/api/term/close", { sid: t.sid }).catch(() => {});
  stopScreen();
  removeEventListener("resize", t.resize);
  t.term.dispose();
  if ($("term")) $("term").hidden = true;
}

function render() {
  const id = location.hash.slice(1), c = computers.find(c => c.id === id);
  $("list").hidden = $("add").hidden = !!c;
  $("device").hidden = !c;
  if (c) { if (shown !== id) { stopTerminal(); shown = id; open(c); } else status(c); return; }
  stopTerminal(); shown = null; $("device").replaceChildren();
  $("list").replaceChildren(...computers.map(homeCard));
}

async function load() {
  try {
    const d = await api("/api/all");
    computers = d.computers;
    if (JSON.stringify(commands) !== JSON.stringify(d.commands)) { commands = d.commands; showCommands(); }
    const on = computers.filter(c => c.online).length, bad = computers.filter(c => c.online && list(c.report.problems).length).length;
    $("summary").textContent = computers.length ? `${on} of ${computers.length} online, ${bad} with problems` : "No computers added yet.";
    $("mac").textContent = d.install.mac; $("win").textContent = d.install.windows; $("cmd").textContent = d.install.cmd;
    render();
  } catch { $("summary").textContent = "Cannot reach the server."; }
}
addEventListener("hashchange", render);
$("signout").onclick = () => api("/api/logout", {}).finally(() => location.href = "/login");
load();
setInterval(load, 10000);
