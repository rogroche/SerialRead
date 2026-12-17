"use strict";
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const state = {
  cfg: null, rows: [], sweep: null,
  status: { connected: false, connecting: false, listening: false }, link: false, simulate: false,
};
if (new URLSearchParams(location.search).has("kiosk")) {
  document.body.classList.add("kiosk");
  document.addEventListener("contextmenu", e => e.preventDefault());
}

/* ---------- helpers ---------- */
function toast(msg, err) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "show" + (err ? " err" : "");
  clearTimeout(toast.h);
  toast.h = setTimeout(() => (t.className = ""), err ? 4500 : 2600);
}
async function api(path, body, method) {
  try {
    const r = await fetch(path, {
      method: method || (body === undefined ? "GET" : "POST"),
      headers: { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.detail || r.statusText);
    return j;
  } catch (e) {
    toast(e.message || String(e), true);
    return null;
  }
}
const store = {
  get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (e) {} },
};
function fmtNum(v) {
  if (!isFinite(v)) return "";
  const a = Math.abs(v);
  if (a === 0) return "0";
  if (a >= 1e6) return +(v / 1e6).toPrecision(3) + "M";
  if (a >= 1e3) return +(v / 1e3).toPrecision(3) + "k";
  if (a >= 1) return +v.toPrecision(3) + "";
  return +v.toPrecision(2) + "";
}
const fmtHz = v => fmtNum(v) + "Hz";

/* ---------- websocket ---------- */
let ws, retry = 500;
function connect() {
  ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws");
  ws.onopen = () => { retry = 500; state.link = true; renderStatus(); };
  ws.onclose = () => {
    state.link = false; renderStatus();
    setTimeout(connect, retry); retry = Math.min(retry * 2, 5000);
  };
  ws.onmessage = e => handle(JSON.parse(e.data));
}
function handle(m) {
  switch (m.type) {
    case "init":
      state.cfg = m.config; state.rows = m.rows; state.sweep = m.sweep; state.status = m.status;
      state.simulate = m.simulate;
      $("#log").textContent = ""; m.console.forEach(addLog);
      applyConfig(); renderAll(); break;
    case "log": addLog(m.e); break;
    case "row": state.rows.push(m.row); renderReadings(); renderProgress(); schedule(); break;
    case "clear": state.rows = []; clearSel(); renderReadings(); renderProgress(); schedule(); break;
    case "status": state.status = m.status; renderStatus(); break;
    case "sweep": state.sweep = m.sweep; renderProgress(); schedule(); break;
    case "config": state.cfg = m.config; applyConfig(); renderAll(); break;
  }
}

/* ---------- header / status ---------- */
function renderStatus() {
  const p = $("#conn");
  const b = $("#btnConnect");
  let text, cls = "unknown";
  if (!state.link) text = "Server offline";
  else if (state.status.connecting) { text = "Checking PCB…"; cls = "checking"; }
  else if (state.simulate) text = "Simulator mode";
  else if (state.status.connected) { text = "PCB available"; cls = "ok"; }
  else if (state.status.listening && state.status.error) { text = "PCB unavailable — listening"; cls = "bad"; }
  else if (state.status.listening) { text = "Listening for PCB…"; cls = "checking"; }
  else if (state.status.error) { text = "PCB unavailable"; cls = "bad"; }
  else text = "Not connected";
  p.className = "pill " + cls;
  p.querySelector("span").textContent = text;
  p.title = state.status.error || state.status.port || text;
  b.disabled = !state.link || state.simulate;
  const active = state.status.connecting || state.status.listening;
  if (state.simulate) b.textContent = "Simulator";
  else if (state.status.connecting) b.textContent = "Cancel";
  else if (active || state.status.connected) b.textContent = "Disconnect";
  else b.textContent = "Connect";
  b.className = "btn connect-btn" +
    (active || state.status.connected ? " danger" : " primary");
}
$("#btnConnect").onclick = async () => {
  const disconnect = state.status.connected || state.status.connecting || state.status.listening;
  if (await api(disconnect ? "/api/disconnect" : "/api/connect", {}))
    toast(disconnect ? "Disconnect requested" : "Checking for PCB…");
};
$$("#tabs button").forEach(b => b.onclick = () => showTab(b.dataset.tab));
function showTab(name) {
  $$("#tabs button").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
  $$(".pane").forEach(p => p.classList.toggle("active", p.id === "pane-" + name));
  schedule();
  if (name === "console") scrollLog(true);
}

/* ---------- sweep inputs + numpad ---------- */
const inputs = { start: $("#inStart"), end: $("#inEnd"), step: $("#inStep") };
(function restore() {
  for (const k in inputs) { const v = store.get("sweep." + k); if (v) inputs[k].value = v; }
})();
function sweepValues() {
  return { start: +inputs.start.value || 0, end: +inputs.end.value || 0, step: +inputs.step.value || 0 };
}
function sweepError(v) {
  if (v.start < 1) return "Start must be ≥ 1 Hz";
  if (v.end <= v.start) return "End must be above start";
  if (v.step < 1) return "Step must be ≥ 1 Hz";
  return "";
}
function validateInputs() {
  const v = sweepValues(), err = sweepError(v), h = $("#points");
  if (err) { h.textContent = err; h.className = "hint bad"; }
  else {
    const n = Math.floor((v.end - v.start) / v.step) + 1;
    h.textContent = n.toLocaleString("en") + " points"; h.className = "hint";
  }
  $("#btnStart").disabled = !!err;
}
let npTarget = null, npBuf = "";
function npShow() { $("#npVal").textContent = npBuf ? (+npBuf).toLocaleString("en") : "0"; }
Object.values(inputs).forEach(inp => inp.addEventListener("click", () => {
  npTarget = inp; npBuf = inp.value; $("#npLabel").textContent = inp.dataset.label;
  npShow(); $("#mdNum").hidden = false;
}));
$$("#mdNum .keys button").forEach(b => b.onclick = () => {
  const k = b.dataset.k;
  if (!k) { if (npBuf.length < 9) npBuf = (npBuf + b.textContent).replace(/^0+(?=\d)/, ""); }
  else if (k === "bs") npBuf = npBuf.slice(0, -1);
  else if (k === "clr") npBuf = "";
  else if (k === "x000") { if (npBuf && npBuf.length < 7) npBuf += "000"; }
  else if (k === "cancel") { $("#mdNum").hidden = true; return; }
  else if (k === "ok") {
    npTarget.value = npBuf || "0";
    store.set("sweep." + Object.keys(inputs).find(x => inputs[x] === npTarget), npTarget.value);
    $("#mdNum").hidden = true; validateInputs(); return;
  }
  npShow();
});
$("#btnStart").onclick = async () => {
  const v = sweepValues();
  const err = sweepError(v);
  if (err) return toast(err, true);
  const r = await api("/api/sweep", v);
  if (r) toast("Sweep started");
};
$("#btnStop").onclick = async () => { if (await api("/api/stop", {})) toast("Stop sent"); };
$("#btnClear").onclick = async () => { await api("/api/clear", {}); };

function renderProgress() {
  const sw = state.sweep, n = state.rows.length;
  $("#rowCount").textContent = n + (n === 1 ? " row" : " rows");
  let pct = 0, text = "idle";
  if (sw) {
    pct = Math.min(100, (n / sw.expected) * 100);
    text = sw.running ? `sweeping ${n} / ${sw.expected}` : `done ${n} / ${sw.expected}`;
  } else if (n) { text = n + " points"; }
  $("#barFill").style.width = pct + "%";
  $("#barText").textContent = text;
}

/* ---------- readings ---------- */
function renderReadings() {
  const dl = $("#readings"), cfg = state.cfg;
  if (!cfg) return;
  const last = state.rows[state.rows.length - 1];
  let html = "";
  const add = (k, v, u) => html += `<dt>${k}</dt><dd>${v}${u ? `<small>${u}</small>` : ""}</dd>`;
  const col = n => cfg.columns.indexOf(n);
  if (last) {
    add("Freq", fmtNum(last[col(cfg.plot.freq)]), "Hz");
    add("Mag", fmtNum(last[col(cfg.plot.mag)]), cfg.plot.mag_unit);
    add("Phase", fmtNum(last[col(cfg.plot.phase)]), cfg.plot.phase_unit === "rad" ? "rad" : "°");
  }
  for (const d of cfg.display || []) {
    const i = col(d.col);
    if (i < 0) continue;
    add(d.label, last ? (last[i] * d.scale).toFixed(d.digits ?? 2) : "–", last ? d.unit : "");
  }
  dl.innerHTML = html || "<dt>No data</dt><dd></dd>";
}

/* ---------- console ---------- */
const logEl = $("#log");
let logQueue = [], logRaf = 0, stick = true;
logEl.addEventListener("scroll", () => {
  stick = logEl.scrollTop + logEl.clientHeight >= logEl.scrollHeight - 30;
});
function addLog(e) {
  logQueue.push(e);
  if (!logRaf) logRaf = requestAnimationFrame(flushLog);
}
function flushLog() {
  logRaf = 0;
  const frag = document.createDocumentFragment();
  for (const e of logQueue) {
    const d = document.createElement("div");
    d.className = e.d;
    const t = document.createElement("span"); t.className = "t"; t.textContent = e.t;
    d.append(t, (e.d === "tx" ? "→ " : e.d === "sys" ? "# " : "") + e.s);
    frag.append(d);
  }
  logQueue = [];
  logEl.append(frag);
  while (logEl.childElementCount > 600) logEl.firstChild.remove();
  if (stick) scrollLog(true);
}
function scrollLog(force) { if (force) logEl.scrollTop = logEl.scrollHeight; }
$("#btnClearLog").onclick = () => { logEl.textContent = ""; };
$("#cmdForm").onsubmit = async ev => {
  ev.preventDefault();
  const v = $("#cmdIn").value.trim();
  if (!v) return;
  if (await api("/api/send", { line: v })) $("#cmdIn").value = "";
};

/* ---------- plotting ---------- */
function niceTicks(lo, hi, n) {
  const span = hi - lo;
  if (!(span > 0)) return [lo];
  const raw = span / n, p = Math.pow(10, Math.floor(Math.log10(raw))), f = raw / p;
  const step = (f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10) * p, t = [];
  for (let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + step * 1e-9; v += step) t.push(+v.toPrecision(12));
  return t;
}
function logTicks(lo, hi) {
  const dec = Math.log10(hi / lo);
  const mult = dec < 1.3 ? [1, 2, 3, 4, 5, 6, 7, 8, 9] : dec < 2.6 ? [1, 2, 5] : [1];
  const t = [];
  for (let e = Math.floor(Math.log10(lo)); e <= Math.ceil(Math.log10(hi)); e++)
    for (const m of mult) {
      const v = m * Math.pow(10, e);
      if (v >= lo * 0.9999 && v <= hi * 1.0001) t.push(v);
    }
  return t;
}
const C = { grid: "#222c39", axis: "#3a4757", text: "#93a1b2", bg: "#161d26" };

function drawPlot(cv, o) {
  const dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
  if (!W || !H) return;
  if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) {
    cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
  }
  const c = cv.getContext("2d");
  c.setTransform(dpr, 0, 0, dpr, 0, 0);
  c.clearRect(0, 0, W, H);
  const M = { l: 52, r: 14, t: 24, b: 30 };
  const px = M.l, py = M.t, pw = W - M.l - M.r, ph = H - M.t - M.b;
  if (pw < 20 || ph < 20) return;

  let pts = o.pts;
  if (o.xlog) pts = pts.filter(p => p[0] > 0);
  let x0, x1, y0, y1;
  if (o.xr) [x0, x1] = o.xr;
  else if (pts.length) { x0 = Infinity; x1 = -Infinity; for (const p of pts) { if (p[0] < x0) x0 = p[0]; if (p[0] > x1) x1 = p[0]; } }
  else [x0, x1] = o.xlog ? [1, 10] : [0, 1];
  if (o.xlog && x0 <= 0) x0 = 1;
  if (x1 <= x0) { if (o.xlog) { x1 = x0 * 2; x0 /= 2; } else { x0 -= 1; x1 += 1; } }
  if (pts.length) {
    y0 = Infinity; y1 = -Infinity;
    for (const p of pts) { if (p[1] < y0) y0 = p[1]; if (p[1] > y1) y1 = p[1]; }
    if (o.yzero) { y0 = Math.min(y0, 0); }
    if (y1 - y0 < 1e-9) { y0 -= 1; y1 += 1; }
    const pad = (y1 - y0) * 0.08; y1 += pad; if (!o.yzero || y0 < 0) y0 -= pad;
  } else [y0, y1] = [0, 1];
  if (o.equal) {
    if (pts.length) { const pad = (x1 - x0) * 0.06; x0 -= pad; x1 += pad; }
    const s = Math.min(pw / (x1 - x0), ph / (y1 - y0));
    const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
    x0 = cx - pw / s / 2; x1 = cx + pw / s / 2; y0 = cy - ph / s / 2; y1 = cy + ph / s / 2;
  }
  const lx0 = o.xlog ? Math.log(x0) : x0, lx1 = o.xlog ? Math.log(x1) : x1;
  const X = v => px + (((o.xlog ? Math.log(v) : v) - lx0) / (lx1 - lx0)) * pw;
  const Y = v => py + ph - ((v - y0) / (y1 - y0)) * ph;

  c.font = "12px system-ui, sans-serif";
  c.lineWidth = 1;
  // grid + tick labels
  c.fillStyle = C.text; c.strokeStyle = C.grid;
  c.textAlign = "right"; c.textBaseline = "middle";
  for (const v of niceTicks(y0, y1, Math.max(2, Math.floor(ph / 42)))) {
    const y = Math.round(Y(v)) + 0.5;
    c.beginPath(); c.moveTo(px, y); c.lineTo(px + pw, y); c.stroke();
    c.fillText(fmtNum(v), px - 6, y);
  }
  c.textAlign = "center"; c.textBaseline = "top";
  const xt = o.xlog ? logTicks(x0, x1) : niceTicks(x0, x1, Math.max(2, Math.floor(pw / 80)));
  let lastLabel = -1e9;
  for (const v of xt) {
    const x = Math.round(X(v)) + 0.5;
    if (x < px - 1 || x > px + pw + 1) continue;
    c.beginPath(); c.moveTo(x, py); c.lineTo(x, py + ph); c.stroke();
    if (x - lastLabel >= 46) { c.fillText(o.xfmt ? o.xfmt(v) : fmtNum(v), x, py + ph + 6); lastLabel = x; }
  }
  c.strokeStyle = C.axis;
  c.strokeRect(px + 0.5, py + 0.5, pw, ph);
  // title
  c.fillStyle = C.text; c.textAlign = "left"; c.textBaseline = "alphabetic";
  c.fillText(o.title, px, py - 8);
  c.textAlign = "right";
  if (o.sub) { c.fillStyle = "#5f6d7e"; c.fillText(o.sub, px + pw, py - 8); }

  // data
  const px_ = [];
  c.save();
  c.beginPath(); c.rect(px, py, pw, ph); c.clip();
  c.strokeStyle = o.color; c.lineWidth = 2; c.lineJoin = "round";
  c.beginPath();
  pts.forEach((p, i) => {
    const x = X(p[0]), y = Y(p[1]);
    px_.push([x, y]);
    if (i) c.lineTo(x, y); else c.moveTo(x, y);
  });
  c.stroke();
  if (pts.length <= 300) {
    c.fillStyle = o.color;
    for (const [x, y] of px_) { c.beginPath(); c.arc(x, y, 3, 0, 7); c.fill(); }
  }
  if (px_.length) {          // latest point: ring in surface colour + dot
    const [x, y] = px_[px_.length - 1];
    c.fillStyle = C.bg; c.beginPath(); c.arc(x, y, 6, 0, 7); c.fill();
    c.fillStyle = o.color; c.beginPath(); c.arc(x, y, 4, 0, 7); c.fill();
  }
  c.restore();

  // probe
  cv._px = px_; cv._pts = pts;
  if (cv._sel != null && px_[cv._sel]) {
    const [x, y] = px_[cv._sel], p = pts[cv._sel];
    c.strokeStyle = "#e8eef5"; c.lineWidth = 1; c.setLineDash([3, 3]);
    c.beginPath(); c.moveTo(x, py); c.lineTo(x, py + ph); c.stroke(); c.setLineDash([]);
    c.fillStyle = o.color; c.strokeStyle = "#e8eef5"; c.lineWidth = 2;
    c.beginPath(); c.arc(x, y, 5, 0, 7); c.fill(); c.stroke();
    const txt = o.probe(p);
    const w = c.measureText(txt).width + 16;
    let bx = x + 12; if (bx + w > W - 4) bx = x - 12 - w;
    let by = Math.min(Math.max(y - 30, py + 4), py + ph - 30);
    c.fillStyle = "#0b1118"; c.strokeStyle = "#3a4757"; c.lineWidth = 1;
    c.beginPath(); c.roundRect(bx, by, w, 26, 6); c.fill(); c.stroke();
    c.fillStyle = "#e8eef5"; c.textAlign = "left"; c.textBaseline = "middle";
    c.fillText(txt, bx + 8, by + 13);
  }
}
function probe(cv, ev) {
  const r = cv.getBoundingClientRect(), x = ev.clientX - r.left, y = ev.clientY - r.top;
  let best = null, bd = 44 * 44;
  (cv._px || []).forEach((p, i) => {
    const d = (p[0] - x) ** 2 + (p[1] - y) ** 2;
    if (d < bd) { bd = d; best = i; }
  });
  cv._sel = best;
  schedule();
}
const cMag = $("#cMag"), cPhase = $("#cPhase"), cNyq = $("#cNyq");
[cMag, cPhase, cNyq].forEach(cv => {
  cv.addEventListener("pointerdown", e => probe(cv, e));
  cv.addEventListener("pointermove", e => { if (e.buttons) probe(cv, e); });
  new ResizeObserver(schedule).observe(cv.parentElement);
});
function clearSel() { [cMag, cPhase, cNyq].forEach(c => (c._sel = null)); }

let raf = 0;
function schedule() { if (!raf) raf = requestAnimationFrame(draw); }
function draw() {
  raf = 0;
  const cfg = state.cfg;
  if (!cfg) return;
  const col = n => cfg.columns.indexOf(n);
  const fi = col(cfg.plot.freq), mi = col(cfg.plot.mag), pi = col(cfg.plot.phase);
  const deg = cfg.plot.phase_unit !== "rad";
  const mag = [], pha = [], nyq = [];
  if (fi >= 0 && mi >= 0 && pi >= 0) for (const r of state.rows) {
    const f = r[fi], m = r[mi], p = r[pi];
    if (!isFinite(f) || !isFinite(m) || !isFinite(p)) continue;
    const rad = deg ? p * Math.PI / 180 : p;
    mag.push([f, m]); pha.push([f, deg ? p : p * 180 / Math.PI]);
    const lin = cfg.plot.mag_db ? Math.pow(10, m / 20) : m;   // dB -> linear ratio
    nyq.push([lin * Math.cos(rad), -lin * Math.sin(rad)]);
  }
  const xr = state.sweep ? [state.sweep.start, state.sweep.end] : null;
  const mu = cfg.plot.mag_unit ? " (" + cfg.plot.mag_unit + ")" : "";
  drawPlot(cMag, { pts: mag, xlog: true, xr, xfmt: fmtNum, color: "#4cc9f0", title: "Bode · magnitude" + mu,
    sub: "log frequency (Hz)", probe: p => `${fmtHz(p[0])}   ${fmtNum(p[1])}${cfg.plot.mag_unit ? " " + cfg.plot.mag_unit : ""}` });
  drawPlot(cPhase, { pts: pha, xlog: true, xr, xfmt: fmtNum, color: "#ffb454", title: "Bode · phase (°)",
    sub: "log frequency (Hz)", probe: p => `${fmtHz(p[0])}   ${p[1].toFixed(1)}°` });
  drawPlot(cNyq, { pts: nyq, equal: true, color: "#7ee787", title: "Nyquist  (Z′ real  vs  −Z″ imaginary)" + mu,
    probe: p => `Z′ ${fmtNum(p[0])}   −Z″ ${fmtNum(p[1])}` });
  // attach frequency to nyquist probe via index lookup
  if (cNyq._sel != null && mag[cNyq._sel]) {
    /* label already shows Z'/Z''; frequency is shown in the console and Bode */
  }
}

/* ---------- USB ---------- */
let usbTimer = 0;
const fmtSize = b => b >= 1e9 ? (b / 1e9).toFixed(1) + " GB" : (b / 1e6).toFixed(0) + " MB";
async function refreshUsb() {
  const list = await api("/api/usb");
  const box = $("#usbList");
  if (!list) return;
  if (!list.length) {
    box.innerHTML = '<p class="hint" style="font-size:14px">No USB drive found. Plug one in…</p>';
    return;
  }
  box.innerHTML = "";
  for (const d of list) {
    const el = document.createElement("div");
    el.className = "usb";
    el.innerHTML = `<div class="meta"><b></b><small></small></div>
      <button class="btn primary">Save</button><button class="btn">Eject</button>`;
    el.querySelector("b").textContent = d.label;
    el.querySelector("small").textContent = `${fmtSize(d.size)} · ${d.fstype}` + (d.mountpoint ? "" : " · not mounted");
    const [save, eject] = el.querySelectorAll("button");
    save.onclick = async () => {
      save.disabled = true;
      const r = await api("/api/export", { device: d.device });
      save.disabled = false;
      if (r) { toast(`Saved ${r.rows} rows → ${r.path}`); }
    };
    eject.onclick = async () => {
      eject.disabled = true;
      if (await api("/api/eject", { device: d.device })) toast("Safe to remove the drive");
      refreshUsb();
    };
    box.append(el);
  }
}
$("#btnUsb").onclick = () => {
  if (!state.rows.length) return toast("No data to save yet", true);
  $("#mdUsb").hidden = false; refreshUsb();
  usbTimer = setInterval(refreshUsb, 3000);
};
$("#usbClose").onclick = () => { $("#mdUsb").hidden = true; clearInterval(usbTimer); };

/* ---------- settings ---------- */
const BAUDS = [9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600, 1000000, 2000000];
function fillSelect(sel, items, cur) {
  sel.innerHTML = "";
  for (const it of items) {
    const o = document.createElement("option");
    o.value = o.textContent = it; sel.append(o);
  }
  sel.value = cur;
}
$("#btnSettings").onclick = async () => {
  const cfg = state.cfg; if (!cfg) return;
  const ports = (await api("/api/ports")) || [];
  if (!ports.includes(cfg.serial.port)) ports.unshift(cfg.serial.port);
  fillSelect($("#sPort"), ports, cfg.serial.port);
  fillSelect($("#sBaud"), BAUDS.includes(cfg.serial.baud) ? BAUDS : [cfg.serial.baud, ...BAUDS], cfg.serial.baud);
  $("#sEol").value = cfg.serial.line_ending || "lf";
  $("#sStop").value = cfg.commands.stop;
  $("#sCols").value = cfg.columns.join(",");
  $("#sUnit").value = cfg.plot.phase_unit;
  fillColSelects(cfg.columns, cfg.plot);
  $("#mdSet").hidden = false;
};
function fillColSelects(cols, plot) {
  fillSelect($("#sFreq"), cols, cols.includes(plot.freq) ? plot.freq : cols[0]);
  fillSelect($("#sMag"), cols, cols.includes(plot.mag) ? plot.mag : cols[Math.min(1, cols.length - 1)]);
  fillSelect($("#sPhase"), cols, cols.includes(plot.phase) ? plot.phase : cols[Math.min(2, cols.length - 1)]);
}
$("#sCols").addEventListener("change", () => {
  const cols = $("#sCols").value.split(",").map(s => s.trim()).filter(Boolean);
  if (cols.length) fillColSelects(cols, { freq: $("#sFreq").value, mag: $("#sMag").value, phase: $("#sPhase").value });
});
$("#setCancel").onclick = () => { $("#mdSet").hidden = true; };
$("#setSave").onclick = async () => {
  const body = {
    serial: { port: $("#sPort").value, baud: +$("#sBaud").value, line_ending: $("#sEol").value },
    columns: $("#sCols").value.split(",").map(s => s.trim()).filter(Boolean),
    plot: { freq: $("#sFreq").value, mag: $("#sMag").value, phase: $("#sPhase").value, phase_unit: $("#sUnit").value },
    commands: { stop: $("#sStop").value },
  };
  if (await api("/api/config", body)) { $("#mdSet").hidden = true; toast("Settings saved"); }
};

/* ---------- init ---------- */
function applyConfig() { /* nothing derived yet; renderAll redraws */ }
function renderAll() { renderStatus(); renderProgress(); renderReadings(); validateInputs(); schedule(); }
window.addEventListener("resize", schedule);
validateInputs();
renderReadings();
connect();
