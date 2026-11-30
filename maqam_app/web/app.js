// MMB-piano — الواجهة (نفس الكود للكمبيوتر وللموبايل بعدين)
import { icon } from "./icons.js";
import { Player } from "./player.js";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const fmt = (s) => { s = Math.max(0, s || 0); const m = Math.floor(s / 60); return m + ":" + String(Math.floor(s % 60)).padStart(2, "0"); };
const cssv = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const store = { get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
                set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} } };

// ---------------------------------------------------------------- الكود السري
const qs = new URLSearchParams(location.search);
let token = qs.get("t") || store.get("mt", "");
if (qs.get("t")) store.set("mt", token);
const H = () => ({ "X-Token": token });
const withT = (u) => u + (u.includes("?") ? "&" : "?") + "t=" + encodeURIComponent(token);
async function api(path, opts = {}) {
  const r = await fetch(path, { ...opts, headers: { ...(opts.headers || {}), ...H() } });
  let j = null; try { j = await r.json(); } catch {}
  if (!r.ok) throw new Error((j && j.error) || "خطأ " + r.status);
  return j;
}
const desktop = () => window.pywebview && window.pywebview.api;
function toast(msg, ms = 3500) { const t = $("toast"); t.textContent = msg; t.hidden = false; clearTimeout(toast._h); toast._h = setTimeout(() => (t.hidden = true), ms); }

// ---------------------------------------------------------------- ثيم الألوان
function setThemeAttr(t) {
  if (t === "light") document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme;
}
function applyTheme(t) {
  setThemeAttr(t);
  if (R) { renderMaqam(); renderRhythm(); renderOrgan(); relayout(); drawPlot(); }
}
const themeNow = () => (store.get("theme", "mmb") === "light" ? "light" : "mmb");
setThemeAttr(themeNow());

// ---------------------------------------------------------------- الأيقونات
function setIcons() {
  $("btnOpen").innerHTML = icon("folder-open") + "<span>فتح ملف</span>";
  $("btnOpen2").innerHTML = icon("folder-open", 20) + "<span>اختيار ملف</span>";
  $("urlIc").innerHTML = icon("link", 16);
  $("btnUrl").innerHTML = icon("download") + "<span>حلّل اللينك</span>";
  $("btnExport").innerHTML = icon("download") + "<span>تصدير</span>" + icon("chevron-down", 14);
  $("btnSettings").innerHTML = icon("settings");
  $("btnSide").innerHTML = icon("layout-panel-left");
  $("spin").innerHTML = icon("loader-circle", 34);
  $("pBack").innerHTML = icon("rotate-ccw"); $("pFwd").innerHTML = icon("rotate-cw");
  $("pPlay").innerHTML = icon("play", 22); $("loopT").innerHTML = icon("repeat", 16);
  $("volIc").innerHTML = icon("volume-2", 16);
  $("zIn").innerHTML = icon("zoom-in", 16); $("zOut").innerHTML = icon("zoom-out", 16);
  const tabs = { maqam: ["audio-waveform", "المقام"], notes: ["list-music", "النوتات"], rhythm: ["drum", "الإيقاع"], organ: ["piano", "الأورج"] };
  $("sideTabs").querySelectorAll("button").forEach((b) => { const [i, t] = tabs[b.dataset.tab]; b.innerHTML = icon(i, 16) + `<span>${t}</span>`; });
  const views = { practice: ["keyboard-music", "النوتة والبيانو"], plot: ["audio-waveform", "خط اللحن"] };
  $("viewSeg").querySelectorAll("button").forEach((b) => { const [i, t] = views[b.dataset.view]; b.innerHTML = icon(i, 16) + `<span>${t}</span>`; });
  const pop = $("exportPop");
  pop.innerHTML = [
    ["report", "file-text", "التقرير الكامل (للطباعة أو PDF)"],
    ["midi", "file-music", "MIDI بالربع تون (Pitch Bend)"],
    ["midi_flat", "file-music", "MIDI من غير ربع تون (للأورج بعد Scale Tune)"],
    ["csv", "file-spreadsheet", "النوتات كجدول (CSV)"],
    null,
    ["stems_wav", "download", "كل المسارات WAV (المطرب، الموسيقى، الإيقاع، اللحن بالبيانو والوتريات والأكورديون)"],
    ["stems_mp3", "download", "كل المسارات MP3 (حجم أصغر)"],
  ].map((x) => x ? `<button data-kind="${x[0]}">${icon(x[1])}<span>${x[2]}</span></button>` : "<hr>").join("");
}

// ---------------------------------------------------------------- اللوحات اللي بتتكبر وتتصغر
function setupSplitters() {
  const root = document.documentElement;
  const sideW = store.get("sideW", 360), pianoH = store.get("pianoH2", 230);
  root.style.setProperty("--side-w", sideW + "px"); root.style.setProperty("--piano-h", pianoH + "px");
  const drag = (el, onMove, onEnd) => {
    el.addEventListener("pointerdown", (e) => {
      e.preventDefault(); el.setPointerCapture(e.pointerId); el.classList.add("drag");
      const move = (ev) => onMove(ev);
      const up = () => { el.classList.remove("drag"); el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", up); onEnd(); };
      el.addEventListener("pointermove", move); el.addEventListener("pointerup", up);
    });
  };
  drag($("splitSide"), (e) => {
    const r = $("side").getBoundingClientRect();
    const w = Math.max(260, Math.min(window.innerWidth * 0.6, r.right - e.clientX)); // RTL: اللوحة على اليمين
    root.style.setProperty("--side-w", w + "px");
  }, () => { store.set("sideW", parseInt(getComputedStyle(root).getPropertyValue("--side-w"))); relayout(); });
  drag($("splitPiano"), (e) => {
    const r = $("viewPractice").getBoundingClientRect();
    const h = Math.max(90, Math.min(r.height - 120, r.bottom - e.clientY));
    root.style.setProperty("--piano-h", h + "px");
  }, () => { store.set("pianoH2", parseInt(getComputedStyle(root).getPropertyValue("--piano-h"))); relayout(); });
  $("splitSide").addEventListener("dblclick", () => { root.style.setProperty("--side-w", "360px"); store.set("sideW", 360); relayout(); });
  const side = (on) => { $("ws").classList.toggle("noside", !on); $("btnSide").classList.toggle("on", on); store.set("side", on); relayout(); };
  side(store.get("side", true));
  $("btnSide").onclick = () => side($("ws").classList.contains("noside"));
  window.addEventListener("resize", () => relayout());
}
let relayoutT = null;
function relayout() { clearTimeout(relayoutT); relayoutT = setTimeout(() => { measureScore(); drawPiano(); drawPlot(); }, 60); }

// ---------------------------------------------------------------- فتح الأغاني
function openFile() {
  // نافذة اختيار الملف بتاعة الصفحة نفسها (WebView2) — نافذة ويندوز من خيط تاني كانت بتهنّج البرنامج
  $("file").click();
}
async function analyzePath(p) {
  try { await api("/api/analyze/path", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path: p }) }); poll(true); }
  catch (e) { toast(e.message); }
}
async function analyzeUrl() {
  const url = $("url").value.trim(); if (!url) { $("url").focus(); return; }
  try { await api("/api/analyze/url", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url }) }); poll(true); }
  catch (e) { toast(e.message); }
}
function upload(f) {
  showProgress(true, "رفع " + f.name, 0, "");
  const x = new XMLHttpRequest(); x.open("POST", "/api/analyze/upload");
  x.setRequestHeader("X-Token", token); x.setRequestHeader("X-Filename", encodeURIComponent(f.name));
  x.upload.onprogress = (e) => { if (e.lengthComputable) showProgress(true, "رفع " + f.name, e.loaded / e.total * 0.05, "قراءة الملف…"); };
  x.onload = () => { let j = {}; try { j = JSON.parse(x.responseText); } catch {} if (x.status !== 200 || !j.ok) { toast(j.error || "فشل"); showProgress(false); } else poll(true); };
  x.onerror = () => { toast("فشل الرفع"); showProgress(false); };
  x.send(f);
}
function setupInputs() {
  $("btnOpen").onclick = openFile; $("btnOpen2").onclick = openFile;
  $("file").onchange = () => { const f = $("file").files[0]; if (f) upload(f); $("file").value = ""; };
  $("btnUrl").onclick = analyzeUrl;
  $("url").addEventListener("keydown", (e) => { if (e.key === "Enter") analyzeUrl(); });
  $("btnCancel").onclick = () => api("/api/cancel", { method: "POST" }).catch(() => {});
  const zone = document.body;
  zone.addEventListener("dragover", (e) => { e.preventDefault(); $("empty").classList.add("drag"); });
  zone.addEventListener("dragleave", (e) => { if (e.target === zone) $("empty").classList.remove("drag"); });
  zone.addEventListener("drop", (e) => {
    e.preventDefault(); $("empty").classList.remove("drag");
    const f = e.dataTransfer.files && e.dataTransfer.files[0];
    if (f) return upload(f);
    const t = e.dataTransfer.getData("text"); if (t && /^https?:/.test(t)) { $("url").value = t; analyzeUrl(); }
  });
  document.addEventListener("keydown", (e) => {
    if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT") return;
    if (e.code === "Space") { e.preventDefault(); togglePlay(); }
    if (e.key === "ArrowLeft") seekBy(e.shiftKey ? -1 : -5);
    if (e.key === "ArrowRight") seekBy(e.shiftKey ? 1 : 5);
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "o") { e.preventDefault(); openFile(); }
  });
  // التصدير
  $("btnExport").onclick = (e) => { e.stopPropagation(); $("exportPop").hidden = !$("exportPop").hidden; };
  document.addEventListener("click", () => ($("exportPop").hidden = true));
  $("exportPop").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) doExport(b.dataset.kind); });
  // الإعدادات
  $("btnSettings").onclick = openSettings;
  $("setCancel").onclick = () => ($("settingsModal").hidden = true);
  $("setTheme").value = themeNow();
  $("setTheme").onchange = () => { store.set("theme", $("setTheme").value); applyTheme($("setTheme").value); };
  $("setSave").onclick = saveSettings;
  // اللوحات
  $("sideTabs").querySelectorAll("button").forEach((b) => (b.onclick = () => showTab(b.dataset.tab)));
  $("viewSeg").querySelectorAll("button").forEach((b) => (b.onclick = () => setView(b.dataset.view)));
}
async function doExport(kind) {
  if (!R) return;
  if (kind === "report") {
    if (desktop()) return window.pywebview.api.open_report();
    return window.open(withT("/api/report.html"), "_blank");
  }
  if (kind.startsWith("stems_")) {
    if (!desktop()) return toast("حفظ المسارات متاح في برنامج الكمبيوتر");
    try {
      toast("بيحفظ المسارات…", 15000);
      const p = await window.pywebview.api.save_folder(`${R.title} - المسارات`);
      const j = await api("/api/export/save", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kind, path: p }) });
      toast(j.ok ? "اتحفظت المسارات في التنزيلات: " + j.path : j.error, 6000);
      if (j.ok) window.pywebview.api.show_file(j.path);
    } catch (e) { toast(e.message); }
    return;
  }
  const ext = kind === "csv" ? "csv" : "mid";
  if (desktop()) {
    // بنحفظ في مجلد التنزيلات على طول ونفتح المجلد (من غير نافذة حفظ ويندوز)
    try {
      const p = await window.pywebview.api.save_file(`${R.title}.${ext}`);
      if (!p) return;
      const j = await api("/api/export/save", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kind, path: p }) });
      toast(j.ok ? "اتحفظ في التنزيلات: " + j.path : j.error);
      if (j.ok) window.pywebview.api.show_file(j.path);
    } catch (e) { toast(e.message); }
  } else {
    const url = kind === "csv" ? "/api/export/notes.csv" : `/api/export/melody.mid?bend=${kind === "midi" ? 1 : 0}`;
    window.open(withT(url), "_blank");
  }
}
async function openSettings() {
  try {
    const s = await api("/api/settings");
    $("setAI").checked = !!s.use_ai; $("setSep").value = s.sep_model || "best"; $("setEngine").value = ["auto", "fcpe", "pyin"].includes(s.pitch_engine) ? s.pitch_engine : "auto"; $("setSrc").value = s.melody_source || "auto";
    $("setDevice").textContent = s.device ? "التشغيل على: " + s.device : "";
  } catch {}
  $("settingsModal").hidden = false;
}
async function saveSettings() {
  try { await api("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ use_ai: $("setAI").checked, sep_model: $("setSep").value, pitch_engine: $("setEngine").value, melody_source: $("setSrc").value }) });
    toast("اتحفظت الإعدادات — هتطبق على الأغنية الجاية"); } catch (e) { toast(e.message); }
  $("settingsModal").hidden = true;
}

// ---------------------------------------------------------------- حالة التحليل
let R = null, version = -1, pollT = null;
function showProgress(on, title, frac, msg) {
  $("progress").hidden = !on;
  if (on) { $("pTitle").textContent = title || "جاري التحليل…"; $("pBar").style.width = Math.round((frac || 0) * 100) + "%"; $("pMsg").textContent = (msg || "") + (frac ? `  (${Math.round(frac * 100)}%)` : ""); }
}
async function poll(fast) {
  clearTimeout(pollT);
  let s;
  try { s = await api("/api/state"); } catch { pollT = setTimeout(() => poll(), 2000); return; }
  const j = s.job, running = j.state === "running";
  showProgress(running, j.title || "جاري التحليل…", j.progress, j.message);
  $("btnUrl").disabled = running; $("btnOpen").disabled = running;
  if (j.state === "error" && j.error && j.error !== poll._lastErr) { poll._lastErr = j.error; toast(j.error, 7000); }
  if (s.has_result && s.version !== version) { version = s.version; await loadResult(); }
  pollT = setTimeout(() => poll(), running || fast ? 400 : 2000);
}

// ---------------------------------------------------------------- عرض النتيجة
async function loadResult() {
  try { R = await api("/api/result"); } catch { return; }
  $("empty").hidden = true; $("centerHead").hidden = false; $("btnExport").disabled = false;
  $("songTitle").textContent = R.title;
  const r = R.rhythm;
  $("chips").innerHTML = [
    `<span class="chip main">${esc(R.maqam.name)}</span>`,
    `<span class="chip">القرار: ${esc(R.maqam.tonic)}</span>`,
    `<span class="chip">${esc(r.name)} • <span class="ltr">${Math.round(r.bpm)} BPM</span></span>`,
    ...(R.warnings || []).map((w) => `<span class="chip warn" title="${esc(w)}">⚠ ${esc(w)}</span>`),
  ].join("");
  // اللحن بأنهي صوت + تسمع إيه تحته
  const leads = R.leads || [];
  $("leadSel").querySelectorAll("option").forEach((o) => (o.hidden = o.value !== "none" && !leads.includes(o.value)));
  const lead = store.get("lead", "piano");
  $("leadSel").value = lead === "none" || leads.includes(lead) ? lead : (leads[0] || "none");
  $("bgSel").innerHTML = (R.bgs || []).map((b) => `<option value="${b}">${esc(BG_LABELS[b] || b)}</option>`).join("") +
    `<option value="none">ولا حاجة — اللحن لوحده</option>`;
  const bg = store.get("bg", "mix");
  $("bgSel").value = bg === "none" || (R.bgs || []).includes(bg) ? bg : "mix";
  // نفس الأغنية (مثلًا بعد تصحيح المقام): الصوت متحمّل خلاص — مش بنحمّله تاني
  const songKey = R.audio_key || (R.title + "|" + R.duration);
  if (songKey !== loadResult._song) { loadResult._song = songKey; newSong(); } else setSource();
  renderMaqam(); renderNotes(); renderRhythm(); renderOrgan();
  await loadScore();
  setView(R.score ? store.get("view", "practice") : "plot");
}

function setView(v) {
  $("viewSeg").querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.view === v));
  $("viewPractice").hidden = v !== "practice"; $("viewPlot").hidden = v !== "plot";
  store.set("view", v);
  if (v === "plot") drawPlot();
  else { measureScore(); drawPiano(); }     // القياس متخزن — ده حساب بس (السطور والكيبورد على المقاس الحالي)
}
function showTab(t) {
  $("sideTabs").querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.tab === t));
  document.querySelectorAll(".side-body .tab").forEach((s) => (s.hidden = s.id !== "tab-" + t));
}

// -------- المقامات
function renderMaqam() {
  const M = R.maqam;
  const cands = (M.candidates || []).slice(0, 3);
  const h = M.histogram, mx = Math.max(...h, 1e-9), sc = new Set(M.scale_pcs);
  const L = ["C", "", "C♯", "", "D", "", "E♭", "", "E", "", "F", "", "F♯", "", "G", "", "A♭", "", "A", "", "B♭", "", "B", ""];
  $("tab-maqam").innerHTML = `
    <div class="card"><h4>المقام الأساسي</h4>
      <div class="big" style="color:${M.color}">${esc(M.name)}</div>
      <div>القرار: ${esc(M.tonic)}</div>
      <div class="dim" style="margin-top:6px">${M.ajnas.map(esc).join("<br>")}</div>
      <div class="dim" style="margin-top:6px">${esc(M.description)}</div></div>
    <div class="card"><h4>${R.override ? "اخترته انت" : "أعلى الاحتمالات — دوس على الصح لو مش الأول"}</h4>
      ${cands.map((c, i) => `<div class="cand"><span>${esc(c.name)} <span class="dim">— ${esc(c.tonic)}</span></span>
        <span>${i > 0 && !R.override ? `<button class="btn sm pick" data-k="${c.key}" data-t="${c.tonic_pc}">ده الصح</button> ` : ""}<b class="ltr">${Math.round(c.p * 100)}%</b></span>
        <div class="pbar"><div style="width:${Math.round(c.p * 100)}%;background:${c.color}"></div></div></div>`).join("")}</div>
    <div class="card"><h4>المقام الصح (لو عارفه)</h4>
      <div style="display:flex;gap:6px;flex-wrap:wrap">
        <select id="ovMaqam" style="flex:1">${R.maqam_list.map((m) => `<option value="${m.key}" ${m.key === M.key ? "selected" : ""}>${esc(m.name)}</option>`).join("")}</select>
        <select id="ovTonic" style="flex:1">${R.tonic_list.map((t) => `<option value="${t.pc}" ${t.pc === M.tonic_pc ? "selected" : ""}>${esc(t.label)}</option>`).join("")}</select>
      </div>
      <div style="display:flex;gap:6px;margin-top:8px"><button class="btn accent sm" id="ovApply">طبّق</button>
        ${R.override ? `<button class="btn sm" id="ovReset">رجّع اللي البرنامج طلّعه</button>` : ""}</div>
      <div class="dim" style="margin-top:6px">النوتة الموسيقية وإعدادات الأورج والربع تون بيتحدثوا على طول.</div></div>
    <div class="card"><h4>المقاطع والتحويلات — دوس على مقطع يشتغل من عنده</h4>
      ${R.sections.map((s, i) => `<button class="sec" data-i="${i}" data-s="${s.start}" style="border-color:${s.color}">
        <span class="t">${fmt(s.start)} – ${fmt(s.end)}</span><b>${esc(s.name)}</b><div class="dim">القرار: ${esc(s.tonic)} • ${Math.round(s.probability * 100)}%</div></button>`).join("")}</div>
    <div class="card"><h4>توزيع النوتات</h4>
      <div class="hist">${h.map((v, i) => `<div class="${i === M.tonic_pc ? "tn" : sc.has(i) ? "s" : ""}" style="height:${Math.max(2, (v / mx) * 100)}%"></div>`).join("")}</div>
      <div class="histlab">${L.map((l) => `<span>${l}</span>`).join("")}</div></div>`;
  $("tab-maqam").querySelectorAll(".sec").forEach((b) => (b.onclick = () => playFrom(+b.dataset.s)));
  const override = async (body) => { try { await api("/api/override", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); toast("اتحدث المقام"); poll(true); } catch (e) { toast(e.message); } };
  $("tab-maqam").querySelectorAll(".pick").forEach((b) => (b.onclick = () => override({ maqam: b.dataset.k, tonic: +b.dataset.t })));
  $("ovMaqam").onchange = () => { const m = R.maqam_list.find((x) => x.key === $("ovMaqam").value); if (m) $("ovTonic").value = m.tonic; };
  $("ovApply").onclick = () => override({ maqam: $("ovMaqam").value, tonic: +$("ovTonic").value });
  if ($("ovReset")) $("ovReset").onclick = () => override({ reset: true });
}
// -------- النوتات
function renderNotes() {
  $("tab-notes").innerHTML = `<div class="dim" style="margin-bottom:6px">${R.notes.length} نوتة — ${R.notes.filter((n) => n.clear).length} واضحة. ◆ = ربع تون. دوس على نوتة يشتغل من عندها.</div>
    <table class="grid"><thead><tr><th>الوقت</th><th>السولفيج</th><th>الغربي</th><th>العربي</th><th>الثقة</th></tr></thead><tbody>
    ${R.notes.map((n, i) => `<tr data-i="${i}" class="${n.clear ? "" : "unclear"}"><td class="num">${fmt(n.start)}</td>
      <td class="${n.qt && n.clear ? "qt" : ""}">${esc(n.solfege)}${n.qt ? " ◆" : ""}</td><td class="num">${esc(n.western)}</td>
      <td>${esc(n.arabic)}</td><td class="num">${n.clear ? Math.round(n.conf * 100) + "%" : "غير واضحة"}</td></tr>`).join("")}</tbody></table>`;
  $("tab-notes").querySelector("tbody").addEventListener("click", (e) => { const tr = e.target.closest("tr"); if (tr) playFrom(Math.max(0, R.notes[+tr.dataset.i].start - 0.3)); });
}
// -------- الإيقاع
function renderRhythm() {
  const r = R.rhythm, n = r.cells.length, W = 360, cw = (W - 20) / n;
  let s = "";
  r.cells.forEach((c, i) => {
    const x = 10 + cw * (i + 0.5);
    s += `<text x="${x}" y="12" fill="${cssv("--dim")}" font-size="10" text-anchor="middle">${i + 1}</text>`;
    if (c === "D") s += `<circle cx="${x}" cy="40" r="${Math.min(15, cw * 0.4)}" fill="${cssv("--accent")}"/><text x="${x}" y="44" fill="${cssv("--accent-ink")}" font-size="11" text-anchor="middle">دم</text>`;
    else if (c === "T") s += `<circle cx="${x}" cy="40" r="${Math.min(10, cw * 0.3)}" fill="none" stroke="#f2f2f4" stroke-width="1.6"/><text x="${x}" y="67" fill="#f2f2f4" font-size="10" text-anchor="middle">تك</text>`;
    else s += `<circle cx="${x}" cy="40" r="2" fill="${cssv("--dim")}"/>`;
    const d = r.dum[i] || 0, t = r.tak[i] || 0, bw = Math.max(3, cw * 0.18);
    s += `<rect x="${x - bw - 1}" y="${145 - d * 60}" width="${bw}" height="${d * 60}" rx="2" fill="${cssv("--accent")}"/><rect x="${x + 1}" y="${145 - t * 60}" width="${bw}" height="${t * 60}" rx="2" fill="#f2f2f4"/>`;
  });
  $("tab-rhythm").innerHTML = `<div class="card"><h4>الإيقاع</h4><div class="big">${esc(r.name)}</div>
      <div>الميزان ${esc(r.meter)} • <span class="ltr">${Math.round(r.bpm)} BPM</span></div><div class="dim">الثقة ${Math.round(r.confidence * 100)}%</div></div>
    <div class="card"><h4>الدم والتك (دورة واحدة)</h4><svg viewBox="0 0 ${W} 150" width="100%" style="direction:ltr">${s}</svg>
      <div class="dim">الأعمدة = اللي اتسمع فعلاً (الأزرق دم، الأبيض تك)</div></div>
    <div class="card"><h4>على الأورج</h4>Style: ${esc(r.style)}<br>Tempo: <b class="ltr">${r.tempo}</b></div>
    <div class="card"><h4>احتمالات تانية</h4><div class="dim">${r.alternatives.map(esc).join("، ") || "—"}</div></div>`;
}
// -------- الأورج
function renderOrgan() {
  $("tab-organ").innerHTML = `<div class="card"><h4>${esc(R.organ_model)} — Scale Tune</h4>
      <select id="organSel" style="width:100%"><option value="-1">الأغنية كلها — ${esc(R.maqam.name)}</option>
      ${R.sections.map((s, i) => `<option value="${i}">${fmt(s.start)}–${fmt(s.end)} ${esc(s.name)}</option>`).join("")}</select>
      <div class="big" style="font-size:18px;margin-top:10px" id="organTitle"></div>
      <svg id="organKbd" viewBox="0 0 350 130" width="100%" style="direction:ltr;margin-top:6px;border-radius:8px"></svg>
      <table class="grid" id="organTable"></table></div><div class="card" id="organInfo"></div>`;
  $("organSel").onchange = () => showOrgan(+$("organSel").value);
  showOrgan(-1);
}
function showOrgan(i) {
  const o = i < 0 ? R.organ : R.sections[i].organ;
  $("organTitle").textContent = o.title;
  const white = [0, 2, 4, 5, 7, 9, 11], black = { 1: 0, 3: 1, 6: 3, 8: 4, 10: 5 }, W = 50;
  const sg = (v) => (v > 0 ? "+" : "") + v;
  let s = "";
  s += kbdDefs("og");
  white.forEach((k, j) => { const on = o.offsets[k] !== 0;
    s += `<rect x="${j * W + 1}" y="4" width="${W - 2}" height="122" rx="5" fill="url(#og${on ? "Won" : "W"})" stroke="#0003"/>`;
    s += `<rect x="${j * W + 1}" y="119" width="${W - 2}" height="7" rx="4" fill="${on ? "var(--key-on-3)" : "var(--wk-bot)"}"/>`;
    s += `<text x="${j * W + W / 2}" y="112" font-size="12" text-anchor="middle" fill="#1b1b20">${o.keys[k]}</text>`;
    if (on) s += `<text x="${j * W + W / 2}" y="94" font-size="14" font-weight="700" text-anchor="middle" fill="var(--accent-ink)">${sg(o.offsets[k])}</text>`; });
  s += `<rect x="0" y="4" width="350" height="8" fill="url(#ogSh)"/>`;
  Object.entries(black).forEach(([k, j]) => { k = +k; const on = o.offsets[k] !== 0, x = (j + 1) * W - W * 0.3, bw = W * 0.6, inset = bw * 0.11;
    s += `<g><rect x="${x}" y="2" width="${bw}" height="76" rx="3" fill="url(#og${on ? "Bon" : "B"})"/>`;
    s += `<rect x="${x + inset}" y="2" width="${bw - 2 * inset}" height="69" rx="2" fill="url(#og${on ? "Bont" : "Bt"})"/></g>`;
    if (on) s += `<text x="${x + bw / 2}" y="62" font-size="11" font-weight="700" text-anchor="middle" fill="var(--accent-ink)">${sg(o.offsets[k])}</text>`; });
  s += `<rect x="0" y="0" width="350" height="5" fill="url(#ogFelt)"/>`;
  $("organKbd").innerHTML = s;
  $("organTable").innerHTML = `<tr><th>النوتة</th><th>المفتاح</th><th>Cents</th></tr>` + o.keys.map((k, j) =>
    `<tr class="${o.offsets[j] ? "keys-on" : ""}"><td>${esc(o.keys_ar[j])}</td><td class="num">${k}</td><td class="num">${sg(o.offsets[j])}</td></tr>`).join("");
  $("organInfo").innerHTML = `<h4>الضبط</h4>Master Tune: <b class="ltr">${o.master_tune.toFixed(1)}</b> هرتز<br>Style: ${esc(o.style)} — Tempo: <b class="ltr">${o.tempo}</b>
    <div class="dim" style="margin-top:8px">${o.notes.map(esc).join("<br>")}</div>`;
}

// ---------------------------------------------------------------- النوتة الموسيقية + البيانو
let SC = null;           // {notes, strip}
let NOTEPOS = [];        // لكل نوتة: {x} بإحداثيات النوتة نفسها
let PIANO = null, curIdx = -1;
// النوتة: سطور مترصوصة جنب بعض بتتحرك لوحدها والمؤشر ثابت (زي برامج تعليم البيانو) — مفيش نط من سطر لسطر.
// كل سطر SVG لوحده؛ السطور اللي بره الشاشة مش بتترسم خالص (content-visibility) فالحركة خفيفة.
const SX = { tx: 0, follow: true, anchor: 0, drag: null, pages: [], W: 0 };
async function loadScore() {
  SC = R.score; $("score").innerHTML = ""; NOTEPOS = []; curIdx = -1; tick._lit = -1; SX.follow = true; SX.pages = []; SX.tx = 0;
  if (!SC) return;
  const r = await fetch(withT(SC.lines ? `/api/score/lines.svg?v=${version}` : `/api/score/0.svg?v=${version}`), { headers: H() });
  if (!r.ok) { toast("مقدرتش أحمّل النوتة الموسيقية"); return; }
  const parts = (await r.text()).split("<!--LINE-->").filter((p) => p.includes("<svg"));
  $("score").innerHTML = parts.map((p) => `<div class="pg">${p}</div>`).join("");
  SX.pages = [...$("score").querySelectorAll(".pg")].filter((d) => d.querySelector("svg")).map((d) => {
    const svg = d.querySelector("svg"); const vb = (svg.getAttribute("viewBox") || "0 0 100 30").split(/\s+/).map(Number);
    // مساحة فوق وتحت للخطوط الإضافية (النوتات العالية/الواطية) — السطر بيتقص عند حدوده
    const pad = vb[3] * 0.5;
    svg.setAttribute("viewBox", `${vb[0]} ${vb[1] - pad} ${vb[2]} ${vb[3] + 2 * pad}`);
    svg.removeAttribute("width"); svg.removeAttribute("height");
    return { d, svg, vw: vb[2], vh: vb[3] + 2 * pad };
  });
  SC._u = null;
  $("score").querySelectorAll("g.note").forEach((g) => g.addEventListener("click", () => { if (SX.moved) return; const n = SC.notes.find((n) => n.ids.includes(g.id)); if (n) playFrom(n.s); }));
  const keys = SC.notes.map((n) => n.key);
  if (!keys.length) { PIANO = null; return; }
  let lo = Math.floor(Math.min(...keys) / 12) * 12, hi = (Math.floor(Math.max(...keys) / 12) + 1) * 12;
  if (hi - lo < 24) hi = lo + 24; PIANO = { lo, hi: Math.min(hi, lo + 48) };
  requestAnimationFrame(() => { measureScore(); drawPiano(); });
}
// مقاسات السطور على قد ارتفاع اللوحة
function layoutPages() {
  const H = $("scoreWrap").clientHeight, h = Math.max(80, Math.min(H * 0.96, 420)), top = (H - h) / 2;
  let x = 0;
  for (const p of SX.pages) {
    p.w = (h * p.vw) / p.vh; p.left = x; x += p.w;
    p.d.style.cssText = `width:${p.w.toFixed(1)}px;height:${h.toFixed(1)}px;margin-top:${top.toFixed(1)}px;contain-intrinsic-size:${p.w.toFixed(1)}px ${h.toFixed(1)}px`;
  }
  SX.W = x; $("score").style.width = x + "px";
}
function measureScore() {
  if (!SC || $("viewPractice").hidden || !SX.pages.length) return;
  layoutPages();
  if (!SC._u) {
    // مرة واحدة بس: مكان كل نوتة جوه السطر بتاعها (بوحدات السطر نفسه) — بعد كده أي تكبير/تصغير حساب بس
    $("score").classList.add("measuring");
    // نخلّي المدرج (الخمس خطوط) في نص اللوحة بالظبط في كل السطور
    for (const p of SX.pages) {
      const st = p.svg.querySelector("g.staff"); if (!st) continue;
      const vb = p.svg.getAttribute("viewBox").split(/\s+/).map(Number);
      const pr = p.d.getBoundingClientRect(), sr = st.getBoundingClientRect();
      if (!pr.height || !sr.height) continue;
      const cy = vb[1] + ((sr.top + sr.height / 2 - pr.top) / pr.height) * vb[3];
      p.svg.setAttribute("viewBox", `${vb[0]} ${cy - vb[3] / 2} ${vb[2]} ${vb[3]}`);
    }
    const pageOf = new Map(); SX.pages.forEach((p, i) => pageOf.set(p.d, i));
    const rects = SX.pages.map((p) => p.d.getBoundingClientRect());
    SC._u = SC.notes.map((n) => {
      const g = document.getElementById(n.ids[0]); if (!g) return null;
      const d = g.closest(".pg"), pi = pageOf.get(d); if (pi === undefined) return null;
      const b = g.getBoundingClientRect(), pr = rects[pi];
      return { p: pi, u: ((b.left + b.width / 2 - pr.left) / pr.width) * SX.pages[pi].vw };
    });
    $("score").classList.remove("measuring");
  }
  NOTEPOS = SC._u.map((m) => (m ? { x: SX.pages[m.p].left + (m.u / SX.pages[m.p].vw) * SX.pages[m.p].w } : null));
  SX.anchor = $("scoreWrap").clientWidth * 0.3;
  if (au.paused) setScoreX(SX.anchor - (NOTEPOS[Math.max(0, noteIndexAt(au.currentTime))]?.x || NOTEPOS.find(Boolean)?.x || 0));
}
function setupScoreDrag() {
  // تسحب النوتة بالماوس عشان تشوف اللي قدام/ورا (والتشغيل بيرجعها تمشي لوحدها)
  const w = $("scoreWrap");
  w.addEventListener("pointerdown", (e) => { SX.drag = { x: e.clientX, tx: SX.tx }; SX.moved = false; w.setPointerCapture(e.pointerId); w.classList.add("drag"); });
  w.addEventListener("pointermove", (e) => { if (!SX.drag) return; const dx = e.clientX - SX.drag.x; if (Math.abs(dx) > 4) { SX.moved = true; SX.follow = false; } if (SX.moved) setScoreX(SX.drag.tx + dx); });
  const up = () => { SX.drag = null; w.classList.remove("drag"); setTimeout(() => (SX.moved = false), 0); };
  w.addEventListener("pointerup", up); w.addEventListener("pointercancel", up);
  w.addEventListener("wheel", (e) => { e.preventDefault(); SX.follow = false; setScoreX(SX.tx - (Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY)); }, { passive: false });
}
function setScoreX(tx) {
  const W = SX.W || $("score").scrollWidth, vw = $("scoreWrap").clientWidth;
  tx = Math.min(vw * 0.5, Math.max(vw * 0.5 - W, tx));
  if (Math.abs(tx - SX.tx) < 0.05) return;
  SX.tx = tx; $("score").style.transform = `translate3d(${tx.toFixed(1)}px,0,0)`;
}
const WHITE = { 0: ["Do", "دو"], 2: ["Re", "ري"], 4: ["Mi", "مي"], 5: ["Fa", "فا"], 7: ["Sol", "صول"], 9: ["La", "لا"], 11: ["Si", "سي"] };
const BLACK = { 1: "Di", 3: "Ri", 6: "Fi", 8: "Si", 10: "Li" };
// تدرّجات المفاتيح (شكل مجسّم زي البيانو الحقيقي) — الألوان من ثيم الألوان (CSS variables)
function kbdDefs(p) {
  const st = (c) => `style="stop-color:${c}"`;
  return `<defs>
    <linearGradient id="${p}W" x1="0" y1="0" x2="0" y2="1"><stop offset="0" ${st("var(--wk-top)")}/><stop offset=".82" ${st("var(--wk-mid)")}/><stop offset="1" ${st("var(--wk-bot)")}/></linearGradient>
    <linearGradient id="${p}Won" x1="0" y1="0" x2="0" y2="1"><stop offset="0" ${st("var(--key-on)")}/><stop offset="1" ${st("var(--key-on-2)")}/></linearGradient>
    <linearGradient id="${p}Wnx" x1="0" y1="0" x2="0" y2="1"><stop offset="0" ${st("var(--wk-top)")}/><stop offset="1" ${st("var(--key-next)")}/></linearGradient>
    <linearGradient id="${p}B" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#4b4b53"/><stop offset=".12" stop-color="#26262b"/><stop offset="1" stop-color="#0a0a0c"/></linearGradient>
    <linearGradient id="${p}Bt" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#3a3a41"/><stop offset=".9" stop-color="#1b1b1f"/><stop offset="1" stop-color="#5a5a63"/></linearGradient>
    <linearGradient id="${p}Bon" x1="0" y1="0" x2="0" y2="1"><stop offset="0" ${st("var(--key-on-2)")}/><stop offset="1" ${st("var(--key-on-3)")}/></linearGradient>
    <linearGradient id="${p}Bont" x1="0" y1="0" x2="0" y2="1"><stop offset="0" ${st("var(--key-on)")}/><stop offset="1" ${st("var(--key-on-2)")}/></linearGradient>
    <linearGradient id="${p}Bnx" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#3a3a41"/><stop offset="1" ${st("var(--key-next-dark)")}/></linearGradient>
    <linearGradient id="${p}Sh" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#000" stop-opacity=".45"/><stop offset="1" stop-color="#000" stop-opacity="0"/></linearGradient>
    <linearGradient id="${p}Felt" x1="0" y1="0" x2="0" y2="1"><stop offset="0" ${st("var(--felt-1)")}/><stop offset="1" ${st("var(--felt-2)")}/></linearGradient>
    <radialGradient id="${p}Glow" cx=".5" cy=".75" r=".75"><stop offset="0" stop-color="#fff6c8" stop-opacity=".95"/><stop offset=".45" stop-color="#f2c94c" stop-opacity=".55"/><stop offset="1" stop-color="#e2b84f" stop-opacity="0"/></radialGradient>
  </defs>`;
}
// نسب البيانو الحقيقي: المفتاح الأبيض طوله ~5.6 مرة عرضه، والأسود 58% من العرض و 63% من الطول
const KEY_RATIO = 5.6, BLACK_W = 0.58, BLACK_L = 0.63;
// مكان المفتاح الأسود مش في النص بالظبط (زي البيانو الحقيقي)
const BLACK_OFF = { 1: -0.12, 3: 0.12, 6: -0.14, 8: 0, 10: 0.14 };
function pianoLayout(W, Hav) {
  // أقل مدى لازم يبان (مدى اللحن)، ولو فيه مكان زيادة بنزوّد أوكتافات بدل ما نمط المفاتيح
  const whitesIn = (lo, hi) => { let n = 0; for (let m = lo; m <= hi; m++) if (WHITE[m % 12]) n++; return n; };
  let lo = PIANO.lo, hi = PIANO.hi;
  const need = whitesIn(lo, hi);
  let ww = W / need, keyH = ww * KEY_RATIO;
  if (keyH > Hav) {
    keyH = Hav; ww = keyH / KEY_RATIO;
    let n = Math.floor(W / ww);
    while (whitesIn(lo, hi) < n) {             // نوسّع من الناحيتين بالتبادل
      if (whitesIn(lo, hi + 1) <= n) hi++;
      if (whitesIn(lo - 1, hi) <= n && lo > 21) lo--;
      if (hi >= 108 && lo <= 21) break;
      if (whitesIn(lo, hi) >= n) break;
    }
    while (!WHITE[lo % 12]) lo++;
    while (!WHITE[hi % 12]) hi--;
    ww = W / whitesIn(lo, hi); keyH = Math.min(Hav, ww * KEY_RATIO);
  }
  return { lo, hi, ww, keyH };
}
function drawPiano() {
  if (!PIANO || !R || $("viewPractice").hidden) return;
  const svg = $("piano"), box = svg.getBoundingClientRect();
  if (box.width < 50 || box.height < 30) return;          // اللوحة مخفية أو لسه ماتعرضتش
  const W = Math.max(300, box.width), Hav = Math.max(50, box.height);
  const felt = 6, L = pianoLayout(W, Hav - felt), { ww, keyH } = L;
  const H = keyH + felt, y0 = Hav - H;                 // الكيبورد تحت، ومن غير مط
  svg.setAttribute("viewBox", `0 0 ${W} ${Hav}`);
  const whites = []; for (let m = L.lo; m <= L.hi; m++) if (WHITE[m % 12]) whites.push(m);
  const pos = {}; whites.forEach((m, i) => (pos[m] = i));
  const bw = ww * BLACK_W, bh = keyH * BLACK_L, top = y0 + felt, lip = Math.max(3, keyH * 0.04);
  const fs = Math.max(8, Math.min(13, ww * 0.34)), showAr = ww >= 26;
  let s = kbdDefs("pk");
  s += `<rect x="0" y="${y0}" width="${W}" height="${felt}" fill="url(#pkFelt)"/>`;
  whites.forEach((m, i) => {
    const x = i * ww + 0.5, w = ww - 1;
    s += `<g class="wk" id="k${m}"><rect class="body" x="${x}" y="${top}" width="${w}" height="${keyH}" rx="${Math.min(4, ww * 0.12)}"/>`;
    s += `<rect class="lip" x="${x}" y="${top + keyH - lip}" width="${w}" height="${lip}" rx="2"/>`;
    s += `<rect class="glow" x="${x}" y="${top}" width="${w}" height="${keyH}" rx="3" fill="url(#pkGlow)"/>`;
    const lab = WHITE[m % 12];
    s += `<text x="${x + w / 2}" y="${top + keyH - lip - (showAr ? fs * 1.15 : 4)}" font-size="${fs}" text-anchor="middle" class="kl">${lab[0]}${m % 12 === 0 ? `<tspan class="oct" font-size="${fs * 0.7}">${Math.floor(m / 12) - 1}</tspan>` : ""}</text>`;
    if (showAr) s += `<text x="${x + w / 2}" y="${top + keyH - lip - 3}" font-size="${fs * 0.78}" text-anchor="middle" class="kl2">${lab[1]}</text>`;
    s += `<circle class="qt" cx="${x + w / 2}" cy="${top + keyH * 0.5}" r="${Math.max(4, ww * 0.17)}"/></g>`;
  });
  s += `<rect x="0" y="${top}" width="${W}" height="${Math.max(4, keyH * 0.05)}" fill="url(#pkSh)" pointer-events="none"/>`;
  for (let m = L.lo; m <= L.hi; m++) {
    if (WHITE[m % 12] || pos[m - 1] === undefined) continue;
    const x = (pos[m - 1] + 1) * ww - bw / 2 + BLACK_OFF[m % 12] * bw, inset = bw * 0.1;
    s += `<rect x="${x + 1.5}" y="${top}" width="${bw}" height="${bh + 3}" rx="2" fill="#0007" pointer-events="none"/>`;
    s += `<g class="bk" id="k${m}"><rect class="body" x="${x}" y="${top - 1}" width="${bw}" height="${bh + 1}" rx="2"/>`;
    s += `<rect class="top" x="${x + inset}" y="${top - 1}" width="${bw - 2 * inset}" height="${bh * 0.9}" rx="1.5"/>`;
    s += `<rect class="glow" x="${x}" y="${top - 1}" width="${bw}" height="${bh + 1}" rx="2" fill="url(#pkGlow)"/>`;
    s += `<circle class="qt" cx="${x + bw / 2}" cy="${top + bh * 0.55}" r="${Math.max(3.5, bw * 0.26)}"/></g>`;
  }
  svg.innerHTML = s;
  lastKey = null; lastNext = null;
}
let lastKey = null, lastNext = null;
function setPianoKeys(n, nx) {
  // المفتاح اللي بيتعزف بينوّر (جلو دهبي) — ولو النغمة ربع تون بتظهر دايرة حمرا صغيرة عليه، من غير أي كلام
  const key = n ? n.key : null, next = nx ? nx.key : null, qt = !!(n && n.bend);
  if (key === lastKey && next === lastNext && qt === setPianoKeys._qt) return;
  if (lastKey !== null) { const e = $("k" + lastKey); if (e) e.classList.remove("on", "q"); }
  if (lastNext !== null) $("k" + lastNext)?.classList.remove("next");
  if (next !== null && next !== key) $("k" + next)?.classList.add("next");
  if (key !== null) { const e = $("k" + key); if (e) { e.classList.add("on"); e.classList.toggle("q", qt); } }
  lastKey = key; lastNext = next; setPianoKeys._qt = qt;
}

// ---------------------------------------------------------------- خط اللحن
let zoom = 1;
function drawPlot() {
  if (!R || $("viewPlot").hidden) return;
  const wrap = $("plotWrap"), cv = $("plot"), dpr = window.devicePixelRatio || 1;
  const Wv = wrap.clientWidth, Hh = Math.max(200, wrap.clientHeight - 4), W = Math.round(Wv * zoom);
  // لو مفيش حاجة اتغيرت (نفس الأغنية والمقاس والتكبير والألوان) مش بنرسم تاني — التبديل بين العروض فوري
  const sig = [version, Wv, Hh, zoom, dpr, themeNow()].join("|");
  if (sig === drawPlot._sig && PLOT) return;
  drawPlot._sig = sig;
  const top = 26, bottom = 22;
  // عرض الهامش على قد أطول اسم نوتة
  const gx = cv.getContext("2d"); gx.font = "11px Segoe UI, sans-serif";
  const left = Math.ceil(Math.max(44, ...R.grid.filter((x) => x.scale || x.tonic).map((x) => gx.measureText(x.label).width)) + 12);
  cv.style.width = W + "px"; cv.style.height = Hh + "px"; cv.width = W * dpr; cv.height = Hh * dpr;
  const g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, Hh);
  const ACC = cssv("--accent"), DIM = cssv("--dim"), GQ = cssv("--grid-q"), GL = cssv("--grid");
  const pw = W - left - 8, ph = Hh - top - bottom, D = R.duration || 1;
  const X = (t) => left + (t / D) * pw, Y = (c) => top + ph - ((c - R.c_min) / (R.c_max - R.c_min)) * ph;
  g.font = "11px Segoe UI, sans-serif"; g.textBaseline = "middle";
  R.grid.forEach((gl) => { const y = Y(gl.c); if (y < top - 1 || y > top + ph + 1) return;
    g.strokeStyle = gl.tonic ? ACC : gl.qt ? GQ : GL; g.setLineDash(gl.tonic ? [4, 3] : []);
    g.beginPath(); g.moveTo(left, y); g.lineTo(left + pw, y); g.stroke(); });
  g.setLineDash([]);
  // أسماء النوتات من غير ما تركب على بعض: القرار الأول، وبعدين باقي درجات المقام لو فيه مكان
  const used = [], room = (y) => used.every((u) => Math.abs(u - y) >= 14);
  const label = (gl, col) => { const y = Y(gl.c); if (y < top - 1 || y > top + ph + 1 || !room(y)) return;
    used.push(y); g.fillStyle = col; g.textAlign = "right"; g.fillText(gl.label, left - 6, y); };
  R.grid.filter((x) => x.tonic).forEach((gl) => label(gl, ACC));
  R.grid.filter((x) => x.scale && !x.tonic).forEach((gl) => label(gl, DIM));
  R.sections.forEach((s) => { const x0 = X(s.start), x1 = X(s.end);
    g.fillStyle = s.color + "22"; g.fillRect(x0, top, x1 - x0, ph);
    g.fillStyle = s.color + "66"; g.fillRect(x0 + 1, 3, Math.max(2, x1 - x0 - 2), top - 7);
    g.fillStyle = "#f2f2f4"; g.textAlign = "center"; if (x1 - x0 > 40) g.fillText(s.name, (x0 + x1) / 2, top / 2 - 1, x1 - x0 - 8); });
  const colorAt = (t) => { for (const s of R.sections) if (t >= s.start && t < s.end) return s.color; return ACC; };
  const t = R.melody.t, c = R.melody.c; g.lineWidth = 1.8; let open = false, col = null;
  for (let i = 0; i < t.length; i++) {
    if (c[i] === null) { if (open) { g.stroke(); open = false; } continue; }
    const x = X(t[i]), y = Y(c[i]), cc = colorAt(t[i]);
    if (!open || cc !== col) { if (open) { g.lineTo(x, y); g.stroke(); } g.strokeStyle = cc; col = cc; g.beginPath(); g.moveTo(x, y); open = true; } else g.lineTo(x, y);
  }
  if (open) g.stroke();
  g.fillStyle = DIM; g.textAlign = "center";
  const step = [5, 10, 15, 30, 60, 120].find((s) => pw / (D / s) > 55) || 300;
  for (let tt = 0; tt <= D; tt += step) g.fillText(fmt(tt), X(tt), Hh - 10);
  PLOT = { X, top, ph, left, pw, D, h: Hh };
}
let PLOT = null;

// ---------------------------------------------------------------- المشغل (Web Audio — كل المسارات في الذاكرة، ساعة واحدة)
const au = new Player((name, rate, lite) => withT(`/api/audio/raw/${name}.wav?s=${encodeURIComponent(loadResult._song || "")}` +
  (rate !== 1 ? `&r=${rate}` : "") + (lite ? "&lite=1" : "")));
const now = () => au.audibleTime;
const BG_LABELS = { mix: "الأغنية كاملة", instruments: "الموسيقى من غير المطرب", band: "الموسيقى بالوتريات",
                    vocals: "صوت المطرب بس", drums: "الإيقاع بس" };
const BG_FILE = { mix: "mix", instruments: "instruments", band: "band_strings", vocals: "vocals", drums: "drums" };
function chosenTracks() {
  let lead = $("leadSel").value, bg = $("bgSel").value;
  if (lead === "none" && bg === "none") { bg = "mix"; $("bgSel").value = "mix"; }
  store.set("lead", lead); store.set("bg", bg);
  return [lead === "none" ? null : "lead_" + lead, bg === "none" ? null : BG_FILE[bg]];
}
function setSource() {
  const [lead, bg] = chosenTracks();
  au.setTracks(lead, bg);
}
function newSong() {
  // أغنية جديدة: نفضّي الذاكرة، ونحمّل اللي هيتسمع الأول، وبعدين الباقي في الخلفية
  au.reset(R.duration); $("speedSel").value = "1";
  loop.a = loop.b = null; loop.on = false; ["loopA", "loopB", "loopT"].forEach((id) => $(id).classList.remove("on"));
  const [lead, bg] = chosenTracks();
  au.tracks = { lead, bg };
  const first = [lead, bg].filter(Boolean);
  const rest = ["mix", "instruments", ...(R.leads || []).map((l) => "lead_" + l), ...((R.bgs || []).includes("band") ? ["band_strings"] : [])]
    .filter((n) => !first.includes(n));
  const song = loadResult._song;
  au.preload(first, true).then(() => { if (song === loadResult._song) au.preload(rest); });
}
function fill(el) { el.style.setProperty("--p", ((el.value - el.min) / (el.max - el.min)) * 100 + "%"); }
function togglePlay() { if (!R) return; if (au.paused) au.play().catch((e) => toast("مشكلة في تشغيل الصوت: " + e.message)); else au.pause(); }
function playFrom(t) { if (!R) return; au.seek(Math.max(0, t)); SX.follow = true; if (au.paused) au.play().catch(() => {}); }
function seekBy(d) { if (!R) return; au.seek(Math.max(0, Math.min(R.duration, au.currentTime + d))); SX.follow = true; }
let loop = { a: null, b: null, on: false };
function applyLoop() { au.setLoop(loop.on ? loop.a : null, loop.on ? loop.b : null); }
function setupPlayer() {
  $("pPlay").onclick = togglePlay; $("pBack").onclick = () => seekBy(-5); $("pFwd").onclick = () => seekBy(5);
  au.on("play", () => { $("pPlay").innerHTML = icon("pause", 22); SX.follow = true; });
  au.on("pause", () => ($("pPlay").innerHTML = icon("play", 22)));
  au.on("loading", (on) => { $("player").classList.toggle("loading", on); if (on) toast("بيجهّز الصوت…", 1500); });
  let seeking = false;
  $("seek").addEventListener("input", () => { seeking = true; fill($("seek")); $("pCur").textContent = fmt(($("seek").value / 1000) * (R ? R.duration : 0)); });
  $("seek").addEventListener("change", () => { if (R) { au.seek(($("seek").value / 1000) * R.duration); SX.follow = true; } seeking = false; });
  $("leadSel").onchange = $("bgSel").onchange = setSource;
  $("speedSel").onchange = () => au.setRate(+$("speedSel").value).then((ok) => { if (!ok) $("speedSel").value = String(au.targetRate); });
  au.on("error", (m) => toast(m));
  $("vol").oninput = () => { au.volume = $("vol").value / 100; fill($("vol")); store.set("vol", +$("vol").value); };
  $("vol").value = store.get("vol", 85); au.volume = $("vol").value / 100; fill($("vol")); fill($("seek"));
  // A و B على "اللي بيتسمع دلوقتي" (مش اللي متجدول) — بالظبط اللي ودنك سمعته
  $("loopA").onclick = () => { loop.a = au.audibleTime; $("loopA").classList.add("on");
    if (loop.b !== null && loop.b <= loop.a) { loop.b = null; loop.on = false; $("loopB").classList.remove("on"); }
    else if (loop.b !== null) loop.on = true;
    $("loopT").classList.toggle("on", loop.on); applyLoop(); toast("بداية التكرار " + fmt(loop.a)); };
  $("loopB").onclick = () => { loop.b = au.audibleTime; $("loopB").classList.add("on"); if (loop.a !== null && loop.b > loop.a) { loop.on = true; $("loopT").classList.add("on"); applyLoop(); } toast("نهاية التكرار " + fmt(loop.b)); };
  $("loopT").onclick = () => { loop.on = !loop.on && loop.a !== null && loop.b > loop.a; $("loopT").classList.toggle("on", loop.on);
    if (!loop.on) { loop.a = loop.b = null; $("loopA").classList.remove("on"); $("loopB").classList.remove("on"); } applyLoop(); };
  const plot = $("plot");
  plot.addEventListener("click", (e) => { if (!PLOT) return; const r = plot.getBoundingClientRect(); const t = ((e.clientX - r.left - PLOT.left) / PLOT.pw) * PLOT.D; playFrom(Math.max(0, Math.min(PLOT.D, t))); });
  $("plotWrap").addEventListener("wheel", (e) => { if (!e.ctrlKey && Math.abs(e.deltaY) < Math.abs(e.deltaX)) return; e.preventDefault(); zoom = Math.max(1, Math.min(12, zoom * (e.deltaY < 0 ? 1.25 : 0.8))); drawPlot(); }, { passive: false });
  $("zIn").onclick = () => { zoom = Math.min(12, zoom * 1.5); drawPlot(); }; $("zOut").onclick = () => { zoom = Math.max(1, zoom / 1.5); drawPlot(); };
  const frame = () => { tick(seeking); requestAnimationFrame(frame); };
  requestAnimationFrame(frame);
}

function noteIndexAt(t) {
  const ns = SC.notes; let lo = 0, hi = ns.length - 1, best = -1;
  while (lo <= hi) { const m = (lo + hi) >> 1; if (ns[m].s <= t) { best = m; lo = m + 1; } else hi = m - 1; }
  return best;
}
let lastSecIdx = -1, lastNoteRow = -1;
function tick(seeking) {
  if (!R) return;
  const t = now(), D = R.duration;
  if (!seeking) { const v = Math.round((t / D) * 1000); if (+$("seek").value !== v) { $("seek").value = v; fill($("seek")); } }
  const ts = fmt(t); if (ts !== tick._ts) { tick._ts = ts; $("pCur").textContent = ts; $("pDur").textContent = fmt(D); }
  // المقطع الحالي
  const si = R.sections.findIndex((s) => t >= s.start && t < s.end);
  if (si !== lastSecIdx) { lastSecIdx = si; document.querySelectorAll(".sec").forEach((b) => b.classList.toggle("cur", +b.dataset.i === si)); }
  // النوتة + البيانو + المؤشر الناعم
  if (SC && !$("viewPractice").hidden && NOTEPOS.length) {
    const i = noteIndexAt(t), n = i >= 0 ? SC.notes[i] : null, inNote = n && t < n.e;
    // تلوين النوتة الحالية — بنلمس الـ DOM بس لما الحالة تتغير (مش كل فريم)
    const want = inNote ? i : -1;
    if (want !== tick._lit) {
      if (tick._lit >= 0) SC.notes[tick._lit]?.ids.forEach((id) => document.getElementById(id)?.classList.remove("cur"));
      if (want >= 0) n.ids.forEach((id) => document.getElementById(id)?.classList.add("cur"));
      tick._lit = want;
    }
    curIdx = i;
    setPianoKeys(inNote ? n : null, SC.notes[i + 1] || null);
    // مكان المؤشر: بين النوتة الحالية واللي بعدها حسب الوقت (حركة ناعمة)
    const p = i >= 0 ? NOTEPOS[i] : null, nx = NOTEPOS[i + 1], n2 = SC.notes[i + 1];
    let x = null;
    if (p && nx && n2 && n2.s > n.s) x = p.x + (nx.x - p.x) * Math.min(1, Math.max(0, (t - n.s) / (n2.s - n.s)));
    else if (p) x = p.x;
    else if (NOTEPOS[0]) x = NOTEPOS[0].x * Math.min(1, Math.max(0, t / Math.max(0.1, SC.notes[0].s)));
    if (x !== null) {
      if (SX.follow) setScoreX(SX.anchor - x);
      const cur = $("cursor"); cur.style.left = "0"; cur.style.transform = `translate3d(${(x + SX.tx).toFixed(1)}px,0,0)`; cur.style.opacity = 1;
    }
  }
  // مؤشر خط اللحن
  if (PLOT && !$("viewPlot").hidden) {
    let ph = $("plotHead");
    if (!ph) { ph = document.createElement("div"); ph.id = "plotHead"; ph.style.cssText = "position:absolute;top:0;width:2px;background:#f2f2f4;pointer-events:none;will-change:transform"; $("plotWrap").style.position = "relative"; $("plotWrap").appendChild(ph); }
    const x = PLOT.X(t); if (ph._h !== PLOT.h) { ph._h = PLOT.h; ph.style.height = PLOT.h + "px"; } ph.style.transform = `translate3d(${x}px,0,0)`;
    const w = $("plotWrap"); if (!au.paused && zoom > 1 && (x < w.scrollLeft + 30 || x > w.scrollLeft + w.clientWidth - 60)) w.scrollLeft = x - 60;
  }
  // سطر النوتات في الجدول
  const ni = R.notes.findIndex((n) => t >= n.start && t < n.end);
  if (ni !== lastNoteRow && !$("tab-notes").hidden) { const tb = $("tab-notes").querySelector("tbody"); tb?.querySelector("tr.cur")?.classList.remove("cur");
    if (ni >= 0) { const tr = tb?.querySelector(`tr[data-i="${ni}"]`); tr?.classList.add("cur"); if (!au.paused) tr?.scrollIntoView({ block: "nearest" }); } lastNoteRow = ni; }
}

// ---------------------------------------------------------------- البداية
setIcons(); setupSplitters(); setupInputs(); setupPlayer(); setupScoreDrag();
poll(true);
// للاختبارات الأوتوماتيك بس (قراءة الحالة من بره)
window.__m = { get R() { return R; }, get SC() { return SC; }, get NOTEPOS() { return NOTEPOS; }, now: () => now(), au };
