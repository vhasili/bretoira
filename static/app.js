/*
 * Bretoira — análisis y plan de entrenamientos de carrera y trail
 * Copyright (C) 2026 Javier Casas
 *
 * Este programa es software libre: puede redistribuirlo y/o modificarlo bajo
 * los términos de la Licencia Pública General Affero de GNU (GNU AGPL),
 * versión 3, publicada por la Free Software Foundation.
 *
 * Si modifica este programa o lo usa en otro, el resultado también debe
 * publicarse con su código fuente bajo esta misma licencia (incluso si solo
 * se ofrece a otros como servicio web).
 *
 * Se distribuye SIN NINGUNA GARANTÍA. Vea el archivo LICENSE para el texto
 * completo de la licencia (en inglés, versión oficial).
 *
 * SPDX-License-Identifier: AGPL-3.0-only
 */

/* Bretoira — lógica de la interfaz.
   Todo el análisis pesado (parseo del binario .fit) ocurre en el servidor
   local (app.py, usando la librería fitparse). Este script solo pinta
   lo que el servidor devuelve: tablas, mapa y gráfico. */

// En pantallas estrechas (móvil) los gráficos, pensados apaisados para el
// escritorio, quedan aplastados: les damos una proporción más alta.
if (window.Chart && window.innerWidth < 700) {
  Chart.defaults.aspectRatio = 1.4;
}
// Gráficos con la tipografía y los colores del tema (también en modo oscuro).
if (window.Chart) {
  const css = getComputedStyle(document.documentElement);
  Chart.defaults.font.family = '"IBM Plex Sans", "Segoe UI", system-ui, sans-serif';
  Chart.defaults.color = css.getPropertyValue("--muted").trim() || "#5b6b78";
  Chart.defaults.borderColor = css.getPropertyValue("--border").trim() || "#d5dde3";
}

// Logo de la cabecera: fijo, y se anima (la niebla se abre) al pasar el ratón.
document.querySelectorAll(".brand-icon").forEach(img => {
  img.addEventListener("mouseenter", () => { img.src = img.dataset.anim + "?t=" + Date.now(); });
  img.addEventListener("mouseleave", () => { img.src = img.dataset.still; });
});

/* ---- Usuario de esta página ----
   Todas las peticiones dicen de quién son, así cada pestaña sigue con su
   usuario aunque en otra se cambie. */
const USER_ID = document.body.dataset.user;
const rawFetch = window.fetch.bind(window);
window.fetch = (url, opts = {}) => {
  if (typeof url !== "string" || !url.startsWith("/api/")) return rawFetch(url, opts);
  const headers = new Headers(opts.headers);
  headers.set("X-Bretoira-User", USER_ID);
  return rawFetch(url, { ...opts, headers }).then(resp => {
    if (resp.status === 401) location.href = "/entrar";  // móvil: sesión caducada
    return resp;
  });
};
// preferencias del navegador, por usuario (las del primero conservan su nombre de siempre)
const userKey = (name) => USER_ID === "principal" ? name : `${name}:${USER_ID}`;

let currentData = null;
let currentFileBaseName = "archivo";
let chartInstance = null;
let mapInstance = null;
let powerCurveChartInstance = null;
let hrZonesChartInstance = null;
let historyCharts = {};
let currentSettings = {};

const $ = (sel) => document.querySelector(sel);
const $all = (sel) => Array.from(document.querySelectorAll(sel));

const fitInput = $("#fitInput");
const dropzone = $("#dropzone");
const fileInfo = $("#fileInfo");
const fileNameEl = $("#fileName");
const analyzeBtn = $("#analyzeBtn");
const loadingEl = $("#loading");
const errorBox = $("#errorBox");
const summaryCard = $("#summaryCard");

let selectedFile = null;
let selectedFiles = [];  // si se eligen varios: se importan todos al historial

fitInput.addEventListener("change", () => {
  if (fitInput.files.length > 0) selectFiles(Array.from(fitInput.files));
});

["dragover", "dragenter"].forEach(evt =>
  dropzone.addEventListener(evt, (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  })
);
["dragleave", "drop"].forEach(evt =>
  dropzone.addEventListener(evt, (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
  })
);
dropzone.addEventListener("drop", (e) => {
  const files = Array.from(e.dataTransfer.files);
  if (files.length) selectFiles(files);
});

function selectFiles(files) {
  const valid = files.filter(f => /\.(fit|zip)$/i.test(f.name));
  if (!valid.length) {
    showError("Por favor elige archivos .fit o los .zip que baja Garmin Connect");
    return;
  }
  errorBox.classList.add("hidden");
  $("#batchResult").classList.add("hidden");
  fileInfo.classList.remove("hidden");
  if (valid.length === 1) {
    selectedFile = valid[0];
    selectedFiles = [];
    fileNameEl.textContent = `${selectedFile.name} (${(selectedFile.size / 1024).toFixed(0)} KB)`;
    analyzeBtn.textContent = "Analizar archivo";
  } else {
    selectedFile = null;
    selectedFiles = valid;
    const kb = valid.reduce((t, f) => t + f.size, 0) / 1024;
    const skipped = files.length - valid.length;
    fileNameEl.textContent = `${valid.length} archivos (${kb.toFixed(0)} KB)` + (skipped ? ` · ${skipped} ignorado(s) por no ser .fit/.zip` : "");
    analyzeBtn.textContent = `Importar ${valid.length} archivos al historial`;
  }
}

async function importBatch(files) {
  errorBox.classList.add("hidden");
  loadingEl.textContent = `⏳ Analizando ${files.length} archivos, puede tardar un poco…`;
  loadingEl.classList.remove("hidden");
  const box = $("#batchResult");
  box.classList.add("hidden");
  const formData = new FormData();
  files.forEach(f => formData.append("files", f));
  try {
    const resp = await fetch("/api/import-batch", { method: "POST", body: formData });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || "No se pudieron importar los archivos.");
    const esc = (v) => String(v ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
    box.innerHTML = `<p>✅ <strong>${data.saved}</strong> sesión(es) nueva(s) guardada(s) en tu historial
        · ${data.already} ya estaba(n) · ${data.errors} con error.</p>
      <div class="table-scroll"><table class="data-table"><thead><tr><th>Fecha</th><th>Archivo</th><th>Deporte</th><th>Distancia</th><th>Duración</th><th>Estado</th></tr></thead><tbody>${
        data.rows.map(r => `<tr>
          <td>${esc((r.date || "").substring(0, 16).replace("T", " "))}</td>
          <td>${esc(r.file)}</td>
          <td>${esc(r.sport || "")}</td>
          <td>${r.distance_m ? fmtDistance(r.distance_m) : ""}</td>
          <td>${r.duration_s ? fmtDuration(r.duration_s) : ""}</td>
          <td>${r.status === "error" ? "❌ " + esc(r.detail) : esc(r.status)}</td>
        </tr>`).join("")
      }</tbody></table></div>`;
    box.classList.remove("hidden");
    fileInfo.classList.add("hidden");
    loadHistory();
  } catch (err) {
    showError(err.message);
  } finally {
    loadingEl.classList.add("hidden");
    loadingEl.textContent = "⏳ Procesando archivo, un momento...";
  }
}

analyzeBtn.addEventListener("click", async () => {
  if (selectedFiles.length > 1) return importBatch(selectedFiles);
  if (!selectedFile) return;
  errorBox.classList.add("hidden");
  loadingEl.classList.remove("hidden");
  summaryCard.classList.add("hidden");
  $("#saveStatus").textContent = "";

  const formData = new FormData();
  formData.append("file", selectedFile);

  try {
    const resp = await fetch("/api/parse", { method: "POST", body: formData });
    const data = await resp.json();
    if (!resp.ok) {
      throw new Error(data.error || "Error desconocido al procesar el archivo.");
    }
    currentData = data;
    currentFileBaseName = selectedFile.name.replace(/\.(fit|zip)$/i, "");
    renderResults(data);
  } catch (err) {
    showError(err.message);
  } finally {
    loadingEl.classList.add("hidden");
  }
});

/* ---------------- Importar desde enlace de Garmin Connect ----------------
   Garmin pide iniciar sesión para bajar el .fit, y Bretoira no maneja tu
   contraseña. Abrimos la descarga en una pestaña nueva de TU navegador (donde
   ya tienes Garmin abierto); el .zip queda en Descargas y el servidor local lo
   detecta y lo analiza solo. */
let garminPollTimer = null;

$("#garminLinkBtn").addEventListener("click", async () => {
  const statusEl = $("#garminStatus");
  errorBox.classList.add("hidden");
  if (garminPollTimer) { clearInterval(garminPollTimer); garminPollTimer = null; }

  let info;
  statusEl.classList.remove("hidden");
  statusEl.textContent = "⏳ Buscando la actividad en Garmin Connect…";
  try {
    const resp = await fetch("/api/garmin/link", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: $("#garminLinkInput").value }),
    });
    info = await resp.json();
    if (!resp.ok) throw new Error(info.error || "Enlace no válido.");
  } catch (err) {
    statusEl.classList.add("hidden");
    showError(err.message);
    return;
  }

  // Cuenta conectada: el servidor ya bajó y analizó la actividad.
  if (info.status === "ok") {
    statusEl.innerHTML = `✅ Importado desde ${escHtml(info.result.imported_from)}`;
    showGarminResult(info.result);
    return;
  }

  window.open(info.download_url, "_blank");
  statusEl.classList.remove("hidden");
  statusEl.innerHTML = `⏳ Se abrió la descarga de la actividad <strong>${info.activity_id}</strong> en una pestaña nueva.
    Si Garmin te pide iniciar sesión, hacelo ahí y la descarga empieza sola.
    Esperando el archivo en <code>${info.downloads_dir}</code>…
    <br>Si no se abre, <a href="${info.download_url}" target="_blank" rel="noopener">haz clic aquí para descargarlo</a>.`;

  const startedAt = Date.now();
  garminPollTimer = setInterval(async () => {
    if (Date.now() - startedAt > 5 * 60 * 1000) {
      clearInterval(garminPollTimer); garminPollTimer = null;
      statusEl.innerHTML = `No encontré el archivo en Descargas después de 5 minutos. Si lo bajaste a otra carpeta, arrastra el .zip al recuadro de arriba.`;
      return;
    }
    try {
      const resp = await fetch(`/api/garmin/check/${info.activity_id}`);
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "Error al leer el archivo descargado.");
      if (data.status !== "ok") return;
      clearInterval(garminPollTimer); garminPollTimer = null;
      statusEl.innerHTML = `✅ Importado desde <code>${data.result.imported_from}</code>`;
      showGarminResult(data.result);
    } catch (err) {
      clearInterval(garminPollTimer); garminPollTimer = null;
      statusEl.classList.add("hidden");
      showError(err.message);
    }
  }, 2000);
});

function showGarminResult(result) {
  currentData = result;
  currentFileBaseName = result.source_file.replace(/\.fit$/i, "");
  $("#saveStatus").textContent = "";
  renderResults(result);
}

/* ---- Marca del reloj: Garmin va con su propia clave API; las demás, con intervals.icu ---- */
let watch = null;
let garminConnected = false;
let icuConnected = false;

function renderWatchState() {
  if (!watch) return;
  const on = watch.source === "garmin" ? garminConnected : icuConnected;
  $("#garminAccountState").textContent = `${watch.name} · ${on ? "conectado ✅" : "sin conectar (opcional)"}`;
}

function renderWatch(w) {
  watch = w;
  const garmin = w.source === "garmin";
  $("#watchBrand").replaceChildren(...w.brands.map(b => new Option(b.name, b.id, false, b.id === w.brand)));
  $all(".garmin-only").forEach(el => el.classList.toggle("hidden", !garmin));
  $all(".other-only").forEach(el => el.classList.toggle("hidden", garmin));
  $("#watchConnectStep").textContent = w.connect;
  $("#watchConnectHint").textContent = w.connect ? `Si no aparecen tus carreras, revisa este paso: ${w.connect}` : "";
  $all(".watch-planned").forEach(el => { el.textContent = w.planned; });
  renderWatchState();
}

// tras conectar o cambiar de reloj, el servidor empieza a sincronizar en segundo plano
function syncStarted() {
  garminLastSeenRun = null;
  pollGarminSync();
  setTimeout(pollGarminSync, 2000);
}

$("#watchBrand").addEventListener("change", async (e) => {
  const before = watch;
  try {
    const resp = await fetch("/api/watch", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ brand: e.target.value }),
    });
    const w = await resp.json();
    if (!resp.ok) throw new Error(w.error || "No se pudo cambiar el reloj.");
    renderWatch(w);
    $("#garminMissingPanel").classList.add("hidden");
    $("#garminStatus").classList.add("hidden");
    syncStarted();
  } catch (err) {
    renderWatch(before);
    showError(err.message);
  }
});

/* ---- Cuenta de Garmin Connect (clave API personal, solo lectura) ---- */
function renderGarminAccount(st) {
  const show = (id, on) => $(id).classList.toggle("hidden", !on);
  garminConnected = st.api_key_configured;
  renderWatchState();
  show("#garminApiKeyForm", !st.api_key_configured);
  show("#garminApiKeyBox", st.api_key_configured);
}

async function garminPost(url, body) {
  const msg = $("#garminAccountMsg");
  msg.textContent = "⏳ Conectando con Garmin…";
  try {
    const resp = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || "Error al conectar con Garmin.");
    msg.textContent = "✅ Clave API comprobada con Garmin y guardada.";
    renderGarminAccount(data);
  } catch (err) {
    msg.textContent = "❌ " + err.message;
  }
}

/* ---- Sincronización automática de carreras (Garmin o intervals.icu) ---- */
let garminSyncTimer = null;
let garminLastSeenRun;  // undefined = todavía no se consultó

function renderGarminSync(st) {
  const bar = $("#garminSyncBar");
  bar.classList.toggle("hidden", !st.configured);
  if (!st.configured) return;
  const when = st.last_run ? ` · última: ${st.last_run.substring(11, 16)}` : "";
  let text = `🔄 ${st.source_name}: ${st.message}${st.running ? "" : when}`;
  if (st.running && st.progress && st.progress.total) text += ` (${st.progress.done}/${st.progress.total})`;
  $("#garminMissingBtn").disabled = st.running;
  if (!st.running && st.imported && st.imported.length) {
    text += " (" + st.imported.map(a => `${a.date.substring(0, 10)} ${a.name || a.activity_id}`).join(", ") + ")";
  }
  if (st.note) text += ` ℹ️ ${st.note}`;
  if (st.last_error) text += ` ⚠️ ${st.last_error}`;
  $("#garminSyncText").textContent = text;
  bar.classList.toggle("error", !!st.last_error);
  $("#garminSyncBtn").disabled = st.running;
}

// Mientras sincroniza, pregunta cada 3 s; si no, cada 5 min (por la pasada
// automática de cada hora). Cuando termina con carreras nuevas, recarga el historial.
async function pollGarminSync() {
  clearTimeout(garminSyncTimer);
  let st;
  try {
    st = await (await fetch("/api/garmin/sync")).json();
  } catch (err) {
    garminSyncTimer = setTimeout(pollGarminSync, 30 * 1000);
    return;
  }
  renderGarminSync(st);
  if (!st.configured) return;
  if (garminLastSeenRun === undefined) {
    garminLastSeenRun = st.running ? null : st.last_run;
  } else if (!st.running && st.last_run !== garminLastSeenRun) {
    garminLastSeenRun = st.last_run;
    if (st.imported.length) loadHistory();
  }
  garminSyncTimer = setTimeout(pollGarminSync, st.running ? 3000 : 5 * 60 * 1000);
}

$("#garminSyncBtn").addEventListener("click", async () => {
  const st = await (await fetch("/api/garmin/sync", { method: "POST" })).json();
  renderGarminSync(st);
  pollGarminSync();
});

/* ---- Buscar en tu cuenta las actividades que faltan en el historial ---- */
const escHtml = (v) => String(v ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

async function searchGarminMissing() {
  const panel = $("#garminMissingPanel");
  const list = $("#garminMissingList");
  const summary = $("#garminMissingSummary");
  panel.classList.remove("hidden");
  $("#garminMissingActions").classList.add("hidden");
  list.innerHTML = "";
  summary.textContent = "⏳ Revisando tu cuenta…";
  try {
    const allTypes = $("#garminMissingAllTypes").checked ? "1" : "0";
    const allHistory = $("#garminMissingAllHistory").checked ? "1" : "0";
    const resp = await fetch(`/api/garmin/missing?all_types=${allTypes}&all_history=${allHistory}`);
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || "No se pudo consultar tu cuenta.");
    const what = allTypes === "1" ? "actividades" : "carreras y entrenos cruzados";
    const since = data.since ? ` desde el ${new Date(data.since + "T12:00:00").toLocaleDateString("es-ES")}` : "";
    summary.textContent = `${data.source_name} tiene ${data.considered} ${what}${since} (de ${data.total} actividades en ese período): `
      + `${data.already_saved} ya están en tu historial, faltan ${data.missing.length}.`
      + (data.unavailable ? ` Otras ${data.unavailable} llegaron a intervals.icu desde Strava y no se pueden bajar.` : "");
    if (!data.missing.length) { list.innerHTML = "<p>✅ No falta ninguna.</p>"; return; }
    list.innerHTML = `<div class="table-scroll"><table class="data-table"><thead><tr><th></th><th>Fecha</th><th>Actividad</th><th>Tipo</th><th>Distancia</th><th>Duración</th></tr></thead><tbody>${
      data.missing.map(a => `<tr>
        <td><input type="checkbox" class="missing-cb" value="${escHtml(a.activity_id)}" checked></td>
        <td>${escHtml((a.start_local || "").substring(0, 16))}</td>
        <td>${escHtml(a.name)}</td>
        <td>${escHtml(a.type)}</td>
        <td>${a.distance_m ? fmtDistance(a.distance_m) : ""}</td>
        <td>${a.duration_s ? fmtDuration(a.duration_s) : ""}</td>
      </tr>`).join("")
    }</tbody></table></div>`;
    list.querySelectorAll(".missing-cb").forEach(cb => cb.addEventListener("change", updateMissingCount));
    $("#garminMissingActions").classList.remove("hidden");
    updateMissingCount();
  } catch (err) {
    summary.textContent = "❌ " + err.message;
  }
}

function updateMissingCount() {
  const n = $all(".missing-cb").filter(cb => cb.checked).length;
  $("#garminMissingDownload").textContent = `Descargar seleccionadas (${n})`;
  $("#garminMissingDownload").disabled = n === 0;
}

$("#garminMissingBtn").addEventListener("click", searchGarminMissing);
$("#garminMissingAllTypes").addEventListener("change", searchGarminMissing);
$("#garminMissingAllHistory").addEventListener("change", searchGarminMissing);
$("#garminMissingSelectAll").addEventListener("click", () => {
  const cbs = $all(".missing-cb");
  const allOn = cbs.every(cb => cb.checked);
  cbs.forEach(cb => { cb.checked = !allOn; });
  updateMissingCount();
});
$("#garminMissingDownload").addEventListener("click", async () => {
  const ids = $all(".missing-cb").filter(cb => cb.checked).map(cb => cb.value);
  if (!ids.length) return;
  try {
    const resp = await fetch("/api/garmin/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids }),
    });
    const st = await resp.json();
    if (!resp.ok) throw new Error(st.error || "No se pudo iniciar la descarga.");
    $("#garminMissingPanel").classList.add("hidden");
    renderGarminSync(st);
    pollGarminSync();
  } catch (err) {
    $("#garminMissingSummary").textContent = "❌ " + err.message;
  }
});

/* ---- Clave API personal de Garmin ---- */
$("#garminApiKeySaveBtn").addEventListener("click", async () => {
  await garminPost("/api/garmin/apikey", { key: $("#garminApiKeyInput").value });
  $("#garminApiKeyInput").value = "";  // no la dejamos en la página
  pollGarminSync();
});
$("#garminApiKeyInput").addEventListener("keydown", e => { if (e.key === "Enter") $("#garminApiKeySaveBtn").click(); });
$("#garminApiKeyDeleteBtn").addEventListener("click", async () => {
  const resp = await fetch("/api/garmin/apikey", { method: "DELETE" });
  $("#garminRecentList").innerHTML = "";
  $("#garminSyncBar").classList.add("hidden");
  $("#garminAccountMsg").textContent = "Clave borrada.";
  renderGarminAccount(await resp.json());
});

$("#garminRecentBtn").addEventListener("click", async () => {
  const list = $("#garminRecentList");
  list.textContent = "⏳ Pidiendo tus actividades a Garmin…";
  try {
    const resp = await fetch("/api/garmin/recent");
    const acts = await resp.json();
    if (!resp.ok) throw new Error(acts.error || "No se pudo listar.");
    if (!acts.length) { list.textContent = "Garmin no devolvió actividades."; return; }
    const esc = (v) => String(v ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
    list.innerHTML = `<table class="data-table"><thead><tr><th>Fecha</th><th>Actividad</th><th>Tipo</th><th>Distancia</th><th>Duración</th><th></th></tr></thead><tbody>${
      acts.map(a => `<tr>
        <td>${esc((a.start_local || "").substring(0, 16))}</td>
        <td>${esc(a.name)}</td>
        <td>${esc(a.type)}</td>
        <td>${fmtDistance(a.distance_m)}</td>
        <td>${fmtDuration(a.duration_s)}</td>
        <td><button class="btn-secondary garmin-import-btn" data-id="${esc(a.activity_id)}">Analizar</button></td>
      </tr>`).join("")
    }</tbody></table>`;
    list.querySelectorAll(".garmin-import-btn").forEach(btn =>
      btn.addEventListener("click", () => {
        $("#garminLinkInput").value = btn.dataset.id;
        $("#garminLinkBtn").click();
        window.scrollTo({ top: 0, behavior: "smooth" });
      })
    );
  } catch (err) {
    list.textContent = "❌ " + err.message;
  }
});

async function loadGarminStatus() {
  try {
    const [w, st, icu] = await Promise.all(
      ["/api/watch", "/api/garmin/status", "/api/intervals/status"].map(async u => (await fetch(u)).json()));
    renderWatch(w);
    renderGarminAccount(st);
    renderIntervals(icu);
    $("#garminAccount").open = !document.body.classList.contains("remote") && !(w.source === "garmin" ? garminConnected : icuConnected);
  } catch (err) {
    $("#garminAccountState").textContent = "no disponible";
  }
}

function showError(msg) {
  errorBox.textContent = "❌ " + msg;
  errorBox.classList.remove("hidden");
}

/* ---------------- Tabs ---------------- */
$all(".tab-btn").forEach(btn => {
  btn.addEventListener("click", () => {
    $all(".tab-btn").forEach(b => b.classList.remove("active"));
    $all(".tab-pane").forEach(p => p.classList.remove("active"));
    btn.classList.add("active");
    $("#" + btn.dataset.tab).classList.add("active");
    if (btn.dataset.tab === "mapTab" && mapInstance) {
      setTimeout(fitMap, 50);
    }
  });
});

/* ---------------- Render principal ---------------- */
function renderResults(data) {
  summaryCard.classList.remove("hidden");
  renderExplanation(data);
  $("#noDataMapMsg").classList.add("hidden");
  $("#noDataChartMsg").classList.add("hidden");
  $("#noDataZonesMsg").classList.add("hidden");
  $("#noDataCurveMsg").classList.add("hidden");
  $("#noDataTablesMsg").classList.add("hidden");

  renderSummary(data);
  renderZoneStrip(data);
  renderTreadmillBox(data);
  const { cross, cross_kind } = data.session_summary || {};
  $("#crossSelect").value = cross_kind || "";
  $("#crossAuto").textContent = "Lo que dice el reloj" + (cross && !cross_kind ? ` (${cross})` : "");
  $("#crossStatus").textContent = "";
  $("#rpeSelect").value = (data.session_summary || {}).rpe || "";
  $("#rpeStatus").textContent = "";
  renderMap(data);
  renderChart(data);
  renderZones(data);
  renderPowerCurve(data);
  renderTables(data);
}

// Las 3 zonas de un vistazo, encima del resumen
function renderZoneStrip(data) {
  const zones = data.hr_zones || [], total = zones.reduce((n, z) => n + z.seconds, 0);
  $("#zoneStrip").classList.toggle("hidden", !total);
  if (!total) return;
  $("#zoneStripBar").innerHTML = zones.map((z, i) => z.seconds
    ? `<span style="flex:${z.seconds};background:${HR_ZONE_COLORS[i]}" title="${escHtml(z.zone)}"></span>` : "").join("");
  $("#zoneStripLegend").innerHTML = zones.map((z, i) => {
    const [name, range] = z.zone.replace(/\)$/, "").split(" (");
    return `<li><span class="heat-dot" style="background:${HR_ZONE_COLORS[i]}"></span><b>${escHtml(name)}</b><br>
      ${fmtDuration(z.seconds)} · ${fmtNum(z.seconds / total * 100, 0)} %<br><span class="small">${escHtml(range || "")}</span></li>`;
  }).join("");
}

function renderSummary(data) {
  const grid = $("#summaryGrid");
  const numTypes = Object.keys(data.message_type_counts).length;
  const recordCount = data.message_type_counts["record"] || 0;
  const s = data.session_summary || {};

  const lc = data.load_context;
  const items = [
    [data.source_file, "Archivo"],
    [escHtml(s.cross || s.sport || "-") + (s.is_treadmill ? " (cinta)" : ""), "Deporte"],
    [fmtDuration(s.duration_s), "Duración"],
    [fmtDistance(s.distance_m), "Distancia"],
    [fmtNum(s.avg_hr, 0) + (s.avg_hr ? " bpm" : ""), "FC media"],
    [fmtNum(s.max_hr, 0) + (s.max_hr ? " bpm" : ""), "FC máxima"],
    [s.avg_power ? fmtNum(s.avg_power, 0) + " W" : "-", "Potencia media"],
    [s.normalized_power ? fmtNum(s.normalized_power, 0) + " W" : "-", "Potencia normalizada"],
    [s.avg_cadence_total ? fmtNum(s.avg_cadence_total, 0) + " spm/rpm" : "-", "Cadencia media"],
    [s.avg_stance_time ? fmtNum(s.avg_stance_time, 0) + " ms" : "-", "GCT medio"],
    [s.hrv_rmssd_ms ? fmtNum(s.hrv_rmssd_ms, 1) + " ms" : "-", "HRV (RMSSD, sesión)"],
    [s.ftp_estimate_w ? fmtNum(s.ftp_estimate_w, 0) + " W" : "-", "FTP estimado"],
    [s.cp_estimate_w ? fmtNum(s.cp_estimate_w, 0) + " W" : "-", "Potencia Crítica (CP)"],
    [s.w_prime_kj ? fmtNum(s.w_prime_kj, 1) + " kJ" : "-", "W' (reserva anaeróbica)"],
    [s.tss_estimate ? fmtNum(s.tss_estimate, 0) : "-", "TSS (carga)"],
    [s.intensity_factor ? fmtNum(s.intensity_factor, 2) : "-", "Factor de intensidad (IF)"],
    [s.trimp ? fmtNum(s.trimp, 0) : "-", "TRIMP (carga por pulso)"],
    [s.rpe ? `${s.rpe}/10` : "-", "Esfuerzo percibido (RPE)"],
    [s.decoupling_pct != null ? fmtNum(s.decoupling_pct, 1) + " %" : "-", "Desacople aeróbico"],
    ...((data.threshold_analysis || {}).decoupling_pace_pct != null ? [[fmtNum(data.threshold_analysis.decoupling_pace_pct, 1) + " %", "Desacople por ritmo"]] : []),
    ...(s.weather && !s.is_treadmill && !s.cross ? [[`<span class="heat-dot heat-${heatLevel(s.weather.wbgt)}"></span>${fmtNum(s.weather.wbgt, 1)} °C`, "Calor (WBGT)"]] : []),
    [lc ? fmtNum(lc.ctl, 0) : "-", "Forma ese día (CTL)"],
    [lc ? fmtNum(lc.atl, 0) : "-", "Fatiga ese día (ATL)"],
    [lc ? fmtSigned(lc.tsb) : "-", "Frescura al llegar (TSB)"],
    [lc && lc.acwr != null ? fmtNum(lc.acwr, 2) : "-", "ACWR ese día"],
    [numTypes, "Tipos de mensaje"],
    [recordCount.toLocaleString("es-AR"), 'Puntos "record"'],
  ];

  // en el entreno cruzado, los datos de carrera no significan nada
  const runOnly = ["Distancia", "Potencia", "Cadencia", "GCT", "HRV", "FTP", "W'", "Desacople"];
  grid.innerHTML = items
    .filter(([, label]) => !s.cross || !runOnly.some(p => label.startsWith(p)))
    .map(([value, label]) => `<div class="summary-item"><div class="value">${value}</div><div class="label">${label}</div></div>`)
    .join("");
}

function fmtNum(v, decimals) {
  if (v == null || Number.isNaN(v)) return "-";
  return Number(v).toLocaleString("es-AR", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}
function fmtDuration(seconds) {
  if (!seconds) return "-";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  return h > 0 ? `${h}h ${m}m` : `${m}m ${s}s`;
}
function fmtDistance(meters) {
  if (!meters) return "-";
  return meters >= 1000 ? `${(meters / 1000).toFixed(2)} km` : `${Math.round(meters)} m`;
}

/* ---------------- Calor (WBGT) ---------------- */
const heatLevel = w => (w < 10 ? "cold" : w < 15 ? "green" : w < 18 ? "lime" : w < 22 ? "yellow" : w < 28 ? "red" : "black");
const HEAT_COLORS = { cold: "#60a5fa", lime: "#bef264", green: "#4ade80", yellow: "#facc15", red: "#ef4444", black: "#6b21a8" };
let weatherTimer = null;

function renderHeatChart(sessions) {
  const rows = sessions.filter(s => s.weather && !s.is_treadmill && !s.cross);
  $("#wbgtChart").classList.toggle("hidden", !rows.length);
  if (!rows.length) return;
  historyCharts.wbgt = new Chart($("#wbgtChart"), {
    data: {
      labels: rows.map(s => (s.activity_date || "").substring(0, 10)),
      datasets: [
        { type: "line", label: "Temperatura del aire (°C)", data: rows.map(s => s.weather.dry), borderColor: "#0891b2", backgroundColor: "#0891b2", pointRadius: 2, borderWidth: 1.5, tension: 0.2 },
        { type: "bar", label: "WBGT medio (°C)", data: rows.map(s => s.weather.wbgt), backgroundColor: rows.map(s => HEAT_COLORS[heatLevel(s.weather.wbgt)]) },
      ],
    },
    options: {
      responsive: true, animation: false, interaction: { mode: "index", intersect: false },
      plugins: { tooltip: { callbacks: { afterBody: items => {
        const w = rows[items[0].dataIndex].weather;
        return `Máximo ${fmtNum(w.wbgt_max, 1)} °C · humedad ${fmtNum(w.humidity, 0)} % · viento ${fmtNum(w.wind_kmh, 0)} km/h · sol ${fmtNum(w.solar, 0)} W/m²`;
      } } } },
      scales: { y: { title: { display: true, text: "°C" } } },
    },
  });
}

// Estado de la búsqueda del tiempo; mientras trabaja, se vuelve a mirar y al acabar se refresca el historial.
async function checkWeather(st) {
  if (document.body.classList.contains("viewer")) return;
  clearTimeout(weatherTimer);
  if (!st) {
    const resp = await fetch("/api/weather");
    if (!resp.ok) return;
    st = await resp.json();
  }
  $("#weatherOff").classList.toggle("hidden", st.enabled);
  $("#weatherOffBtn").classList.toggle("hidden", !st.enabled);
  const missing = st.total - st.with_weather;
  $("#weatherStatus").textContent = !st.enabled ? ""
    : st.running ? `⏳ Leyendo de dónde saliste y buscando el tiempo que hacía… (${st.read} de ${st.to_read} sesiones; la primera vez tarda unos minutos)`
    : `${st.error ? "❌ " + st.error + " " : ""}WBGT en ${st.with_weather} de ${st.total} sesiones.`
      + (st.no_place ? ` ${st.no_place} no tienen GPS o su archivo original, así que no se sabe dónde fueron.` : "")
      + (missing > st.no_place && !st.error ? " Las más recientes pueden tardar unas horas en tener datos." : "");
  if (st.running) weatherTimer = setTimeout(async () => {
    const next = await (await fetch("/api/weather")).json();
    if (next.running) checkWeather(next); else loadHistory();
  }, 2500);
}

async function switchWeather(enabled) {
  const resp = await fetch("/api/weather", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled }),
  });
  const st = await resp.json();
  if (!resp.ok) throw new Error(st.error || "No se pudo cambiar.");
  await checkWeather(st);
}
$("#weatherOnBtn").addEventListener("click", e => withBusy(e.currentTarget, "⏳ Activando…", () => switchWeather(true).catch(err => showError(err.message))));
$("#weatherOffBtn").addEventListener("click", () => switchWeather(false).catch(err => showError(err.message)));

$("#wbgtForm").addEventListener("submit", async e => {
  e.preventDefault();
  const box = $("#wbgtResult");
  try {
    const resp = await fetch("/api/wbgt", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(Object.fromEntries(new FormData(e.target))),
    });
    const r = await resp.json();
    if (!resp.ok) throw new Error(r.error || "No se pudo calcular.");
    const adj = r.level.adjust_pct;
    const loss = !adj ? "Con este calor no se corrige el ritmo: se cambia la sesión."
      : adj[1] === 0 ? "No hace falta ajustar el ritmo."
      : `Ajuste orientativo: ${adj[0]}–${adj[1]} % más lento` + (r.adjusted_pace ? `, es decir, entre ${r.adjusted_pace[0]} y ${r.adjusted_pace[1]} min/km.` : ".");
    box.innerHTML = `<p><span class="heat-dot heat-${escHtml(r.level.key)}"></span><b>WBGT ${fmtNum(r.wbgt, 1)} °C · ${escHtml(r.level.name)}</b></p>
      <p class="small">0,7 × ${fmtNum(r.wet, 1)} (húmeda) + 0,2 × ${fmtNum(r.globe, 1)} (globo) + 0,1 × ${fmtNum(r.dry, 1)} (seca)</p>
      <p>${escHtml(r.level.advice)} ${escHtml(loss)}</p>`;
  } catch (err) {
    box.textContent = "❌ " + err.message;
  }
});

/* ---------------- Cinta de correr ---------------- */
const RUNNING_SPORTS = ["running", "walking", "hiking", "trail_running", "track_running"];

function renderTreadmillBox(data) {
  const s = data.session_summary || {};
  const on = !!s.is_treadmill;
  $("#treadmillBox").classList.toggle("hidden", !!s.cross || !RUNNING_SPORTS.includes(s.sport));
  $("#treadmillCheck").checked = on;
  $("#treadmillForm").classList.toggle("hidden", !on);
  $("#treadmillKm").value = s.treadmill_distance_m ? String(s.treadmill_distance_m / 1000).replace(".", ",") : "";
  $("#treadmillIncline").value = s.treadmill_incline_pct != null ? String(s.treadmill_incline_pct).replace(".", ",") : "";
  $("#treadmillStatus").textContent = "";
  const hasGps = (data.record_series || []).some(r => r.position_lat_degrees != null);
  $("#treadmillHint").textContent = on
    ? (s.treadmill == null ? "Lo dice el propio reloj. Desmárcala si no es así." : "")
    : (!hasGps && s.treadmill == null ? "El archivo no trae GPS: si corriste en cinta, márcala." : "");
}

async function postTreadmill(id, body) {
  const resp = await fetch(`/api/sessions/${id}/treadmill`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const result = await resp.json();
  if (!resp.ok) throw new Error(result.error || "No se pudo guardar.");
  return result;
}

// El id de la sesión abierta; si aún no está en el historial, la guarda antes.
async function ensureSaved(data) {
  if (data.saved_session_id) return data.saved_session_id;
  const resp = await fetch("/api/sessions", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data.session_summary),
  });
  const saved = await resp.json();
  if (!resp.ok) throw new Error(saved.error || "No se pudo guardar la sesión.");
  return saved.id;
}

async function reopenSession(id, data) {
  const resp = await fetch(`/api/sessions/${id}/analysis`);
  const fresh = await resp.json();
  if (!resp.ok) throw new Error(fresh.error || "No se pudo volver a abrir la sesión.");
  if (currentData !== data) return false;   // entretanto abriste otra
  currentData = fresh;
  renderResults(fresh);
  return true;
}

// Guarda el RPE o el tipo de entreno de la sesión abierta
const saveSelect = (path, field, statusId, key) => async e => {
  const data = currentData, select = e.target, status = $(statusId), value = select.value;
  if (!data) return;
  select.disabled = true;
  status.textContent = "Guardando…";
  try {
    const id = await ensureSaved(data);
    const resp = await fetch(`/api/sessions/${id}/${path}`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ [field]: value }),
    });
    const result = await resp.json();
    if (!resp.ok) throw new Error(result.error || "No se pudo guardar.");
    if (await reopenSession(id, data)) status.textContent = "✅ Guardado";
    await loadHistory();
  } catch (err) {
    if (currentData === data) select.value = (data.session_summary || {})[key] || "";
    status.textContent = "❌ " + err.message;
  } finally {
    select.disabled = false;
  }
};
$("#rpeSelect").addEventListener("change", saveSelect("rpe", "rpe", "#rpeStatus", "rpe"));
$("#crossSelect").addEventListener("change", saveSelect("cross", "kind", "#crossStatus", "cross_kind"));

/* ---------------- Ritmo umbral ---------------- */
function renderThreshold(a) {
  const show = !!a && (a.zones.length || a.blocks.length || a.heat_conditioned);
  $("#thresholdPanel").classList.toggle("hidden", !show);
  if (!show) return;
  $("#thresholdIntro").textContent = a.pace
    ? `Tu ritmo umbral: ${a.pace} min/km ${a.pace_source === "tuyo" ? "(el de tu configuración)" : "(estimado con tu potencia; pon el tuyo en Historial → Tu configuración si lo conoces)"}`
      + (a.threshold_hr ? ` · FC de umbral: ${fmtNum(a.threshold_hr, 0)} lpm.` : ".")
    : "Todavía no hay datos para estimar tu ritmo umbral: ponlo en Historial → Tu configuración.";
  $("#heatTag").classList.toggle("hidden", !a.heat_conditioned);
  const sug = a.suggestion;
  $("#thresholdSuggestion").classList.toggle("hidden", !sug);
  if (sug) $("#thresholdSuggestion span").textContent = `${sug.direction === "faster" ? "📈" : "📉"} Propuesta: ${sug.pace} min/km, porque ${sug.reason}.`;
  const total = a.zones.reduce((n, z) => n + z.seconds, 0);
  $("#thresholdZones").innerHTML = !a.zones.length ? "" : `<table class="data-table"><thead><tr><th>Zona</th><th>Ritmo /km</th><th>Pulso</th><th>Tiempo</th><th>Por encima del techo</th></tr></thead><tbody>${
    a.zones.map(z => `<tr><td>${escHtml(z.label)}</td><td>${escHtml(z.pace)}</td><td>${escHtml(z.hr_range || "-")}</td>
      <td>${fmtDuration(z.seconds)}${total ? ` (${fmtNum(z.seconds / total * 100, 0)} %)` : ""}</td><td>${z.over_ceiling_pct != null ? z.over_ceiling_pct + " %" : "-"}</td></tr>`).join("")}</tbody></table>`;
  $("#thresholdBlocks").innerHTML = !a.blocks.length ? "" : `<h4>Tramos a ritmo constante</h4><table class="data-table"><thead><tr><th>Tramo</th><th>Ritmo /km</th><th>Pulso 1ª → 2ª mitad</th><th>Resultado</th></tr></thead><tbody>${
    a.blocks.map(b => `<tr><td>${fmtDistance(b.distance_m)}</td><td>${escHtml(b.pace)}</td><td>${b.hr_first} → ${b.hr_second} (${b.diff > 0 ? "+" : ""}${b.diff})</td>
      <td>${b.tests_threshold ? escHtml(b.state_text) : b.hilly ? "Con cuestas: no sirve de prueba" : "Lejos de tu umbral: no sirve de prueba"}</td></tr>`).join("")}</tbody></table>`;
}

$("#useThresholdBtn").addEventListener("click", e => withBusy(e.currentTarget, "⏳", async () => {
  const data = currentData;
  try {
    const resp = await fetch("/api/settings", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ threshold_pace: data.threshold_analysis.suggestion.pace }),
    });
    const saved = await resp.json();
    if (!resp.ok) throw new Error(saved.error || "No se pudo guardar.");
    await loadSettings();
    await reopenSession(await ensureSaved(data), data);
    await Promise.all([loadHistory(), loadPlan()]);   // zonas y ritmos del plan, ya con el nuevo umbral
  } catch (err) {
    showError(err.message);
  }
}));

// Guarda la marca de la sesión abierta (si aún no está en el historial, la
// guarda antes) y vuelve a cargarla con los valores ya ajustados.
async function saveTreadmill(body) {
  const data = currentData;
  if (!data) return;
  const controls = $all("#treadmillBox input, #treadmillBox button");
  const status = $("#treadmillStatus");
  controls.forEach(c => { c.disabled = true; });
  status.textContent = "Recalculando…";
  try {
    const id = await ensureSaved(data);
    await postTreadmill(id, body);
    if (await reopenSession(id, data)) {
      status.textContent = body.treadmill ? "✅ Guardada como sesión en cinta." : "✅ Vuelve a contar como carrera al aire libre.";
    }
    await loadHistory();
  } catch (err) {
    if (currentData === data) $("#treadmillCheck").checked = !!(data.session_summary || {}).is_treadmill;
    status.textContent = "❌ " + err.message;
  } finally {
    controls.forEach(c => { c.disabled = false; });
  }
}

$("#treadmillCheck").addEventListener("change", e => saveTreadmill({ treadmill: e.target.checked }));
$("#treadmillForm").addEventListener("submit", e => {
  e.preventDefault();
  saveTreadmill({ treadmill: true, distance_km: $("#treadmillKm").value, incline_pct: $("#treadmillIncline").value });
});

/* ---------------- Mapa ---------------- */
let mapPendingBounds = null;

// El recorrido solo se puede encuadrar con el mapa a la vista: si se dibujó con
// la pestaña oculta, se encuadra al abrirla (una vez, para respetar tu zoom).
function fitMap() {
  if (!mapInstance || !$("#map").clientWidth) return;
  mapInstance.invalidateSize();
  if (mapPendingBounds) mapInstance.fitBounds(mapPendingBounds, { padding: [20, 20], animate: false });
  mapPendingBounds = null;
}

function renderMap(data) {
  const onTreadmill = (data.session_summary || {}).is_treadmill;  // su GPS, si lo hay, no es un recorrido
  $("#noMapMsg").textContent = onTreadmill
    ? "Sesión en cinta: no hay recorrido que dibujar."
    : "Este archivo no tiene datos de posición GPS.";
  const points = onTreadmill ? [] : data.record_series
    .filter(r => r.position_lat_degrees != null && r.position_long_degrees != null)
    .map(r => [r.position_lat_degrees, r.position_long_degrees]);

  if (points.length === 0) {
    $("#noMapMsg").classList.remove("hidden");
    $("#map").classList.add("hidden");
    return;
  }
  $("#noMapMsg").classList.add("hidden");
  $("#map").classList.remove("hidden");

  if (mapInstance) {
    mapInstance.remove();
    mapInstance = null;
  }

  mapInstance = L.map("map");
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    attribution: "&copy; OpenStreetMap contributors",
    maxZoom: 19,
  }).addTo(mapInstance);

  const polyline = L.polyline(points, { color: "#2563eb", weight: 4 }).addTo(mapInstance);
  L.marker(points[0]).addTo(mapInstance).bindPopup("Inicio");
  L.marker(points[points.length - 1]).addTo(mapInstance).bindPopup("Fin");
  mapPendingBounds = polyline.getBounds();
  mapInstance.setView(mapPendingBounds.getCenter(), 13);
  fitMap();
}

/* ---------------- Gráfico ---------------- */
const CHART_METRIC_CANDIDATES = [
  { key: "heart_rate", label: "Frecuencia cardíaca (bpm)", color: "#dc2626" },
  { key: "power", label: "Potencia (W)", color: "#059669" },
  { key: "cadence_total", label: "Cadencia (ambos pies/pedaleo)", color: "#7c3aed" },
  { key: "cadence", label: "Cadencia cruda (mono-pie, sin corregir)", color: "#a78bfa" },
  { key: "enhanced_speed", label: "Velocidad (m/s)", color: "#2563eb" },
  { key: "speed", label: "Velocidad (m/s)", color: "#2563eb" },
  { key: "enhanced_altitude", label: "Altitud (m)", color: "#d97706" },
  { key: "altitude", label: "Altitud (m)", color: "#d97706" },
  { key: "aerobic_efficiency_smoothed", label: "Eficiencia aeróbica (suavizada)", color: "#16a34a" },
  { key: "stance_time", label: "Tiempo de contacto GCT (ms)", color: "#b91c1c" },
  { key: "stance_time_percent", label: "GCT (% del ciclo)", color: "#f97316" },
  { key: "vertical_oscillation", label: "Oscilación vertical", color: "#0d9488" },
  { key: "vertical_ratio", label: "Ratio vertical (%)", color: "#0891b2" },
  { key: "step_length", label: "Longitud de zancada", color: "#4338ca" },
  { key: "enhanced_respiration_rate", label: "Frecuencia respiratoria", color: "#be185d" },
  { key: "stamina", label: "Stamina / Body battery", color: "#65a30d" },
  { key: "body_battery", label: "Body battery", color: "#65a30d" },
  { key: "grade_adjusted_speed", label: "Velocidad ajustada a pendiente", color: "#1d4ed8" },
  { key: "temperature", label: "Temperatura (°C)", color: "#0891b2" },
];

function renderChart(data) {
  const records = data.record_series || [];
  if (records.length === 0) {
    $("#noChartMsg").classList.remove("hidden");
    $("#metricsChart").classList.add("hidden");
    $("#chartControls").innerHTML = "";
    return;
  }
  $("#noChartMsg").classList.add("hidden");
  $("#metricsChart").classList.remove("hidden");

  const availableMetrics = CHART_METRIC_CANDIDATES.filter(m =>
    records.some(r => typeof r[m.key] === "number")
  );
  // evita duplicar "velocidad" o "altitud" si vienen las versiones enhanced y normal juntas
  const seen = new Set();
  const metrics = availableMetrics.filter(m => {
    if (seen.has(m.label)) return false;
    seen.add(m.label);
    return true;
  });

  const labels = records.map((r, i) => {
    if (r.timestamp) return r.timestamp;
    return i;
  });

  const controls = $("#chartControls");
  controls.innerHTML = metrics
    .map((m, i) => `
      <label>
        <input type="checkbox" data-idx="${i}" ${i < 3 ? "checked" : ""}>
        <span style="color:${m.color}">●</span> ${m.label}
      </label>
    `).join("");

  function buildDatasets() {
    return metrics
      .map((m, i) => ({ m, i }))
      .filter(({ i }) => controls.querySelector(`input[data-idx="${i}"]`).checked)
      .map(({ m }) => ({
        label: m.label,
        data: records.map(r => (typeof r[m.key] === "number" ? r[m.key] : null)),
        borderColor: m.color,
        backgroundColor: m.color,
        pointRadius: 0,
        borderWidth: 1.5,
        tension: 0.15,
        yAxisID: m.label,
      }));
  }

  function draw() {
    const datasets = buildDatasets();
    if (chartInstance) chartInstance.destroy();
    const narrow = window.innerWidth < 700;
    chartInstance = new Chart($("#metricsChart"), {
      type: "line",
      data: { labels, datasets },
      options: {
        ...(narrow ? { aspectRatio: 1 } : {}),
        responsive: true,
        animation: false,
        interaction: { mode: "index", intersect: false },
        scales: {
          x: {
            ticks: {
              maxTicksLimit: narrow ? 5 : 10,
              maxRotation: narrow ? 0 : 50,
              // en el eje basta la hora; la fecha completa sigue en el detalle del punto
              callback(value) { return String(this.getLabelForValue(value)).replace(/^\d{4}-\d\d-\d\dT(\d\d:\d\d).*$/, "$1"); },
            },
            title: { display: !narrow, text: "Hora" },
          },
        },
      },
    });
  }

  controls.querySelectorAll("input[type=checkbox]").forEach(cb =>
    cb.addEventListener("change", draw)
  );
  draw();
}

/* ---------------- Zonas (FC y potencia) ---------------- */
const HR_ZONE_COLORS = ["#4ade80", "#94a3b8", "#facc15", "#ef4444"];   // Z1, transición, Z2, Z3
function renderZones(data) {
  $("#zonesContent").classList.remove("hidden");
  renderThreshold(data.threshold_analysis);

  if (hrZonesChartInstance) { hrZonesChartInstance.destroy(); hrZonesChartInstance = null; }

  const hrInfo = data.hr_zones_info;
  $("#hrZonesInfo").textContent = !hrInfo ? "" : `Según tu FC de umbral: ${fmtNum(hrInfo.threshold_hr, 0)} lpm (${hrInfo.source}).`
    + (hrInfo.warning ? " ⚠️ " + hrInfo.warning : "");
  if (data.hr_zones && data.hr_zones.length) {
    $("#noHrZonesMsg").classList.add("hidden");
    $("#hrZonesChart").classList.remove("hidden");
    hrZonesChartInstance = new Chart($("#hrZonesChart"), {
      type: "bar",
      data: {
        labels: data.hr_zones.map(z => z.zone.replace(/\)$/, "").split(" (")),   // nombre y pulsaciones, en dos líneas
        datasets: [{
          label: "Minutos en zona",
          data: data.hr_zones.map(z => Math.round(z.seconds / 60 * 10) / 10),
          backgroundColor: HR_ZONE_COLORS,
        }],
      },
      options: { responsive: true, animation: false, plugins: { legend: { display: false } } },
    });
  } else {
    $("#noHrZonesMsg").classList.remove("hidden");
    $("#hrZonesChart").classList.add("hidden");
  }
}

/* ---------------- Curva de duración de potencia ---------------- */
const DURATION_LABELS = {
  1: "1s", 5: "5s", 10: "10s", 30: "30s", 60: "1min", 120: "2min",
  300: "5min", 600: "10min", 1200: "20min", 1800: "30min", 3600: "60min", 5400: "90min",
};

function renderPowerCurve(data) {
  const curve = data.power_curve || [];
  const cpBox = $("#cpBox");

  if (curve.length === 0) {
    $("#noCurveMsg").classList.remove("hidden");
    $("#powerCurveChart").classList.add("hidden");
    cpBox.classList.add("hidden");
    return;
  }
  $("#noCurveMsg").classList.add("hidden");
  $("#powerCurveChart").classList.remove("hidden");

  const hist = data.historical_power_curve || {};
  const histByDuration = Object.fromEntries((hist.best_curve || []).map(p => [p.duration_s, p.watts]));
  const datasets = [{
    label: "Esta sesión (W)",
    data: curve.map(p => p.watts),
    borderColor: "#059669",
    backgroundColor: "#059669",
    tension: 0.2,
  }];
  if (hist.best_curve && hist.best_curve.length && hist.sessions_used > 1) {
    datasets.push({
      label: `Tu curva actual: últimos ${hist.window_days} días (${hist.sessions_used} sesiones)`,
      data: curve.map(p => histByDuration[p.duration_s] ?? null),
      borderColor: "#7c3aed",
      backgroundColor: "#7c3aed",
      borderDash: [5, 3],
      tension: 0.2,
    });
  }

  if (powerCurveChartInstance) powerCurveChartInstance.destroy();
  powerCurveChartInstance = new Chart($("#powerCurveChart"), {
    type: "line",
    data: {
      labels: curve.map(p => DURATION_LABELS[p.duration_s] || `${p.duration_s}s`),
      datasets,
    },
    options: {
      responsive: true,
      animation: false,
      interaction: { mode: "index", intersect: false },
      plugins: { legend: { display: datasets.length > 1 } },
      scales: { x: { title: { display: true, text: "Duración" } }, y: { title: { display: true, text: "Vatios" } } },
    },
  });

  const s = data.session_summary || {};
  cpBox.classList.remove("hidden");
  if (s.cp_estimate_w) {
    cpBox.classList.remove("warn");
    cpBox.innerHTML = `Potencia Crítica (CP) de <strong>esta sesión</strong>: <strong>${fmtNum(s.cp_estimate_w, 0)} W</strong>
      · W' (reserva anaeróbica): <strong>${fmtNum(s.w_prime_kj, 1)} kJ</strong>
      ${s.cp_r_squared != null ? `· ajuste R²=${fmtNum(s.cp_r_squared, 2)}` : ""}
      <br><span class="small muted">Calculado con el modelo de 2 parámetros (CP = pendiente de trabajo vs. tiempo, entre 2 y 20 min de esta actividad). Guarda varias sesiones y mira la pestaña Historial para una estimación de CP más robusta, calculada con tus sesiones de las últimas semanas.</span>`;
  } else {
    cpBox.classList.add("warn");
    cpBox.innerHTML = `No hay suficientes esfuerzos entre 2 y 20 minutos en esta sesión para estimar la Potencia Crítica (CP).
      <br><span class="small">Guarda esta sesión en tu <strong>Historial</strong>: ahí la CP se calcula combinando tus sesiones de las últimas semanas (ventana configurable), no solo esta.</span>`;
  }

  const records = (hist.session_vs_best || []).filter(p => p.is_new_record && p.previous_best_watts != null);
  if (records.length) {
    cpBox.innerHTML += `<br>🏆 Superaste tu nivel de los últimos ${hist.window_days} días en: <strong>${records
      .map(p => `${DURATION_LABELS[p.duration_s] || p.duration_s + "s"} (${fmtNum(p.session_watts, 0)} W)`)
      .join(", ")}</strong>`;
  }
}

/* ---------------- Tablas por tipo de mensaje ---------------- */
const ROWS_PER_PAGE = 10;

function renderTables(data) {
  const container = $("#messageTypesList");
  container.innerHTML = "";

  // Agrupamos los mensajes por tipo, en el orden en que aparece cada tipo por primera vez.
  const grouped = {};
  const order = [];
  data.messages.forEach(msg => {
    if (!grouped[msg.message_type]) {
      grouped[msg.message_type] = [];
      order.push(msg.message_type);
    }
    grouped[msg.message_type].push(msg);
  });

  order.forEach((typeName, idx) => {
    const rows = grouped[typeName];
    const block = document.createElement("div");
    block.className = "msg-type-block" + (idx === 0 ? " open" : "");

    const header = document.createElement("div");
    header.className = "msg-type-header";
    header.innerHTML = `<span>${typeName}</span><span class="count">${rows.length} fila${rows.length === 1 ? "" : "s"}</span>`;
    header.addEventListener("click", () => block.classList.toggle("open"));

    const body = document.createElement("div");
    body.className = "msg-type-body";

    let page = 0;
    const totalPages = Math.max(1, Math.ceil(rows.length / ROWS_PER_PAGE));

    function renderPage() {
      const start = page * ROWS_PER_PAGE;
      const pageRows = rows.slice(start, start + ROWS_PER_PAGE);
      body.innerHTML = "";
      body.appendChild(buildTable(pageRows));

      if (totalPages > 1) {
        const pager = document.createElement("div");
        pager.className = "pager";
        pager.innerHTML = `
          <button ${page === 0 ? "disabled" : ""} data-dir="-1">‹ Anterior</button>
          <span>Página ${page + 1} de ${totalPages}</span>
          <button ${page === totalPages - 1 ? "disabled" : ""} data-dir="1">Siguiente ›</button>
        `;
        pager.querySelectorAll("button").forEach(b =>
          b.addEventListener("click", (e) => {
            e.stopPropagation();
            page += parseInt(b.dataset.dir, 10);
            renderPage();
          })
        );
        body.appendChild(pager);
      }
    }
    renderPage();

    block.appendChild(header);
    block.appendChild(body);
    container.appendChild(block);
  });
}

function buildTable(messages) {
  // Reunimos todas las columnas (campos) que aparecen en este grupo de mensajes.
  const columns = [];
  const seen = new Set();
  messages.forEach(msg => {
    Object.keys(msg.fields).forEach(name => {
      if (!seen.has(name)) {
        seen.add(name);
        columns.push(name);
      }
    });
  });

  const table = document.createElement("table");
  table.className = "data-table";

  const thead = document.createElement("thead");
  thead.innerHTML = "<tr>" + columns.map(c => `<th>${c}</th>`).join("") + "</tr>";
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  messages.forEach(msg => {
    const tr = document.createElement("tr");
    tr.innerHTML = columns.map(c => {
      const field = msg.fields[c];
      return `<td>${formatFieldValue(field)}</td>`;
    }).join("");
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);

  return table;
}

function formatFieldValue(field) {
  if (field == null) return "";
  if (Array.isArray(field)) {
    return field.map(f => formatFieldValue(f)).join(" | ");
  }
  if (typeof field === "object" && "value" in field) {
    let v = field.value;
    if (v == null) return "-";
    if (Array.isArray(v)) v = v.join(", ");
    return field.units ? `${v} ${field.units}` : String(v);
  }
  return String(field);
}

/* ---------------- Descargas ---------------- */
$("#downloadJsonBtn").addEventListener("click", () => {
  if (!currentData) return;
  downloadBlob(
    JSON.stringify(currentData, null, 2),
    `${currentFileBaseName}.json`,
    "application/json"
  );
});

$("#downloadCsvBtn").addEventListener("click", () => {
  if (!currentData) return;
  const csv = buildCsv(currentData);
  downloadBlob(csv, `${currentFileBaseName}.csv`, "text/csv");
});

function buildCsv(data) {
  // Igual criterio que el script fit_to_csv.py: una fila por mensaje,
  // con todas las columnas de todos los tipos (columnas vacías donde no aplique).
  const columns = ["message_type"];
  const seen = new Set(["message_type"]);
  data.messages.forEach(msg => {
    Object.keys(msg.fields).forEach(name => {
      if (!seen.has(name)) {
        seen.add(name);
        columns.push(name);
      }
    });
  });

  const escape = (v) => {
    const s = v == null ? "" : String(v);
    if (/[",\n]/.test(s)) return '"' + s.replace(/"/g, '""') + '"';
    return s;
  };

  const lines = [columns.map(escape).join(",")];
  data.messages.forEach(msg => {
    const row = columns.map(col => {
      if (col === "message_type") return msg.message_type;
      const field = msg.fields[col];
      if (field == null) return "";
      if (Array.isArray(field)) return field.map(f => f.value).join(" | ");
      return field.value != null ? field.value : "";
    });
    lines.push(row.map(escape).join(","));
  });

  return lines.join("\n");
}

function downloadBlob(content, filename, mime) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

/* =====================================================================
   HISTORIAL — configuración, guardado de sesiones y comparación entre
   entrenamientos (eficiencia aeróbica, FC, potencia, biomecánica, HRV,
   evolución de FTP y carga de entrenamiento / PMC).
   ===================================================================== */

$("#saveSessionBtn").addEventListener("click", async () => {
  if (!currentData || !currentData.session_summary) return;
  const statusEl = $("#saveStatus");
  statusEl.textContent = "Guardando...";
  try {
    const resp = await fetch("/api/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(currentData.session_summary),
    });
    const result = await resp.json();
    if (!resp.ok) throw new Error(result.error || "No se pudo guardar.");
    statusEl.textContent = result.already_saved ? "ℹ️ Esta sesión ya estaba en tu historial (no se duplicó)." : "✅ Guardada en tu historial.";
    await loadHistory();
  } catch (err) {
    statusEl.textContent = "❌ " + err.message;
  }
});

/* ---- Configuración (FTP / FC máx / FC reposo) ---- */
async function loadSettings() {
  try {
    const resp = await fetch("/api/settings");
    currentSettings = await resp.json();
    $("#settingFtp").value = currentSettings.ftp || "";
    $("#settingMaxHr").value = currentSettings.max_hr || "";
    $("#settingRestHr").value = currentSettings.rest_hr || "";
    $("#settingPowerWindow").value = currentSettings.power_window_days || "";
    $("#settingThresholdPace").value = currentSettings.threshold_pace || "";
    $("#settingThresholdHr").value = currentSettings.threshold_hr || "";
    $("#settingSex").value = currentSettings.sex || "";
  } catch (err) {
    console.error("No se pudo cargar la configuración", err);
  }
}

$("#saveSettingsBtn").addEventListener("click", async () => {
  const payload = {
    ftp: $("#settingFtp").value || null,
    max_hr: $("#settingMaxHr").value || null,
    rest_hr: $("#settingRestHr").value || null,
    power_window_days: $("#settingPowerWindow").value || null,
    threshold_pace: $("#settingThresholdPace").value || null,
    threshold_hr: $("#settingThresholdHr").value || null,
    sex: $("#settingSex").value || null,
  };
  const resp = await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const saved = await resp.json();
  if (!resp.ok) { showError(saved.error); errorBox.scrollIntoView({ behavior: "smooth" }); return; }
  currentSettings = saved;
  loadHistory();
  loadPlan();
  $("#saveSettingsBtn").textContent = "✅ Guardado";
  setTimeout(() => { $("#saveSettingsBtn").textContent = "Guardar configuración"; }, 1500);
});

/* ---- Carga y render del historial ---- */
async function loadHistory() {
  const [sessionsResp, pmcResp, cpResp, hrvResp, loadResp] = await Promise.all([
    fetch("/api/sessions"),
    fetch("/api/pmc"),
    fetch("/api/critical-power"),
    fetch("/api/hrv-trend"),
    fetch("/api/load"),
  ]);
  const sessions = await sessionsResp.json();
  const pmc = await pmcResp.json();
  const load = await loadResp.json();
  const cpHistory = await cpResp.json();
  const hrvTrend = await hrvResp.json();

  if (!sessions.length) {
    $("#noHistoryMsg").classList.remove("hidden");
    $("#historyContent").classList.add("hidden");
    return;
  }
  $("#noHistoryMsg").classList.add("hidden");
  $("#historyContent").classList.remove("hidden");

  renderHistoryTable(sessions);
  renderHistoryCharts(sessions, pmc);
  renderLoadPanel(load);
  renderLoadCharts(load);
  renderCriticalPowerHistory(cpHistory);
  renderHrvTrend(hrvTrend, sessions);
  renderHrZonesNote(load.hr_zones_info, sessions);
  renderHeatChart(sessions);
  checkWeather().catch(() => {});
}

const MONTH_COLORS = ["#d1d5db", "#a5b4fc", "#818cf8", "#6366f1", "#4f46e5", "#059669"];

function renderPowerCurveBlocks(blocks) {
  const labels = Array.from(
    new Set(blocks.flatMap(b => b.curve.map(p => p.duration_s)))
  ).sort((a, b) => a - b);

  const datasets = blocks.map((b, i) => {
    const byDuration = Object.fromEntries(b.curve.map(p => [p.duration_s, p.watts]));
    const isLast = i === blocks.length - 1;
    return {
      label: b.block,
      data: labels.map(d => byDuration[d] ?? null),
      borderColor: MONTH_COLORS[i % MONTH_COLORS.length],
      backgroundColor: MONTH_COLORS[i % MONTH_COLORS.length],
      borderWidth: isLast ? 3 : 1.5,
      tension: 0.2,
      spanGaps: true,
    };
  });

  historyCharts.powerCurveBlocks = new Chart($("#powerCurveBlocksChart"), {
    type: "line",
    data: { labels: labels.map(d => DURATION_LABELS[d] || `${d}s`), datasets },
    options: {
      responsive: true,
      animation: false,
      scales: { y: { title: { display: true, text: "Vatios" } } },
    },
  });
}

function renderHrZonesNote(info, sessions) {
  const old = sessions.filter(s => s.avg_hr && s.hr_seconds == null).length;
  $("#hrZonesNote").textContent = (info
    ? `FC de umbral en uso: ${fmtNum(info.threshold_hr, 0)} lpm (${info.source}). Z1 ${info.ranges.z1} · transición ${info.ranges.mid} · Z2 ${info.ranges.z2} · Z3 ${info.ranges.z3}.`
      + (info.warning ? " ⚠️ " + info.warning : "")
    : "Pon tu FC de umbral en Tu configuración para ver las tres zonas.")
    + (old ? ` Faltan ${old} sesiones guardadas antes de este cambio: pulsa «Recalcular carga (TSS)»; solo se pueden completar las que tienen su archivo original.` : "");
}

function renderHrvTrend(trend, sessions) {
  const old = sessions.filter(s => s.hrv_rmssd_ms && s.hrv_artifact_pct == null).length;
  const anyClean = sessions.some(s => s.hrv_artifact_pct != null);
  const note = !trend.length ? "Ninguna sesión guardada tiene HRV fiable. Para grabarla, activa en el reloj el registro de la variabilidad del pulso (HRV o VFC); con banda de pecho sale mucho mejor que con el sensor de muñeca."
    : !old ? ""
    : anyClean ? `${old} sesiones no salen: su HRV se calculó sin quitar los latidos mal leídos. Pulsa «Recalcular carga (TSS)»; las que no tengan su archivo original en este ordenador no se pueden corregir.`
    : "Estos valores incluyen latidos mal leídos, que esconden la tendencia. Pulsa «Recalcular carga (TSS)» para corregirlos.";
  $("#hrvNote").textContent = note;
  $("#hrvNote").classList.toggle("hidden", !note);
  $("#hrvTrendChart").classList.toggle("hidden", !trend.length);
  if (!trend.length) return;
  historyCharts.hrvTrend = new Chart($("#hrvTrendChart"), {
    type: "line",
    data: {
      labels: trend.map(p => p.date),
      datasets: [
        { label: "HRV por sesión (ms)", data: trend.map(p => p.hrv), borderColor: "#cbd5e1", backgroundColor: "#cbd5e1", pointRadius: 2, borderWidth: 1, tension: 0.1 },
        { label: "Media móvil 7 días", data: trend.map(p => p.hrv_7d_avg), borderColor: "#0891b2", backgroundColor: "#0891b2", pointRadius: 0, borderWidth: 2, tension: 0.25 },
        { label: "Media móvil 28 días", data: trend.map(p => p.hrv_28d_avg), borderColor: "#c2410c", backgroundColor: "#c2410c", pointRadius: 0, borderWidth: 2, tension: 0.25, borderDash: [5, 3] },
      ],
    },
    options: {
      responsive: true,
      animation: false,
      interaction: { mode: "index", intersect: false },
      scales: { y: { title: { display: true, text: "ms" } } },
    },
  });
}

function renderCriticalPowerHistory(cp) {
  const box = $("#cpCurrentBox");
  if (cp.current) {
    box.classList.remove("warn");
    box.innerHTML = `Tu <strong>Potencia Crítica actual</strong> (últimos ${cp.window_days} días hasta tu última sesión, ${cp.sessions_used} sesión${cp.sessions_used === 1 ? "" : "es"}):
      <strong>${fmtNum(cp.current.cp_w, 0)} W</strong> · W': <strong>${fmtNum(cp.current.w_prime_kj, 1)} kJ</strong>
      · ajuste R²=${fmtNum(cp.current.r_squared, 2)}`;
  } else {
    box.classList.add("warn");
    box.innerHTML = `No hay suficientes datos combinados entre 2 y 20 minutos en los últimos ${cp.window_days} días para estimar la Potencia Crítica. Guarda sesiones con esfuerzos en ese rango de duración (series, tempo, contrarreloj) para que se pueda calcular.`;
  }

  historyCharts.cpEvolution = new Chart($("#cpEvolutionChart"), {
    type: "line",
    data: {
      labels: cp.evolution.map(p => p.date),
      datasets: [{
        label: "CP estimado (W)",
        data: cp.evolution.map(p => p.cp_w),
        borderColor: "#059669",
        backgroundColor: "#059669",
        tension: 0.2,
      }],
    },
    options: {
      responsive: true,
      animation: false,
      plugins: { legend: { display: false } },
      scales: { y: { title: { display: true, text: "Vatios" } } },
    },
  });

  historyCharts.cpBestCurve = new Chart($("#cpBestCurveChart"), {
    type: "line",
    data: {
      labels: cp.best_curve.map(p => DURATION_LABELS[p.duration_s] || `${p.duration_s}s`),
      datasets: [{
        label: `Mejor potencia en los últimos ${cp.window_days} días (W)`,
        data: cp.best_curve.map(p => p.watts),
        borderColor: "#7c3aed",
        backgroundColor: "#7c3aed",
        tension: 0.2,
      }],
    },
    options: {
      responsive: true,
      animation: false,
      plugins: { legend: { display: false } },
      scales: { y: { title: { display: true, text: "Vatios" } } },
    },
  });

  if (cp.blocks && cp.blocks.length) {
    renderPowerCurveBlocks(cp.blocks);
  }
}

function renderHistoryTable(sessions) {
  const wrap = $("#historyTableWrap");
  const rows = sessions.slice().reverse(); // más reciente primero
  const table = document.createElement("table");
  table.className = "data-table";
  table.innerHTML = `
    <thead><tr>
      <th></th><th>Fecha</th><th></th><th class="wide-only">Archivo</th><th class="wide-only">Deporte</th><th class="treadmill-col" title="Marca las sesiones hechas en cinta">Cinta</th><th>Duración</th><th>Distancia</th>
      <th>FC media</th><th>Potencia media</th><th>Eficiencia</th><th>HRV</th><th>TSS</th><th title="Carga por pulso (Banister)">TRIMP</th><th title="Esfuerzo percibido, de 1 a 10">RPE</th><th>IF</th><th>Desacople</th><th title="Calor medio de la sesión: índice WBGT">WBGT</th><th></th><th></th><th></th>
    </tr></thead>
  `;
  const tbody = document.createElement("tbody");
  rows.forEach(s => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><input type="checkbox" class="session-select" value="${s.id}" aria-label="Elegir esta sesión para el prompt" ${selectedSessionIds.has(String(s.id)) ? "checked" : ""}></td>
      <td>${s.activity_date ? s.activity_date.substring(0, 10) : "-"}${s.is_treadmill ? ' <span class="treadmill-badge">cinta</span>' : s.cross ? ` <span class="treadmill-badge">${escHtml(s.cross.toLowerCase())}</span>` : ""}</td>
      <td><button data-id="${s.id}" class="btn-secondary view-session-btn" title="Ver el análisis completo y la explicación">Ver</button></td>
      <td class="wide-only">${escHtml(s.source_file || "-")}</td>
      <td class="wide-only">${escHtml(s.cross || s.sport || "-")}</td>
      <td class="treadmill-col">${RUNNING_SPORTS.includes(s.sport) && !s.cross ? `<input type="checkbox" class="treadmill-toggle" data-id="${s.id}" aria-label="Sesión en cinta" ${s.is_treadmill ? "checked" : ""}>` : ""}</td>
      <td>${fmtDuration(s.duration_s)}</td>
      <td>${s.cross ? "-" : fmtDistance(s.distance_m)}</td>
      <td>${fmtNum(s.avg_hr, 0)}</td>
      <td>${s.avg_power && !s.cross ? fmtNum(s.avg_power, 0) + " W" : "-"}</td>
      <td>${s.aerobic_efficiency_avg && !s.cross ? fmtNum(s.aerobic_efficiency_avg, 2) : "-"}</td>
      <td>${s.hrv_rmssd_ms && !s.cross ? fmtNum(s.hrv_rmssd_ms, 1) : "-"}</td>
      <td title="${escHtml(s.tss_method || "")}">${s.tss_estimate ? fmtNum(s.tss_estimate, 0) : "-"}</td>
      <td>${s.trimp ? fmtNum(s.trimp, 0) : "-"}</td>
      <td>${s.rpe || "-"}</td>
      <td>${s.intensity_factor ? fmtNum(s.intensity_factor, 2) : "-"}</td>
      <td>${s.decoupling_pct != null && !s.cross ? fmtNum(s.decoupling_pct, 1) + " %" : "-"}</td>
      <td>${s.weather && !s.is_treadmill && !s.cross ? `<span class="heat-dot heat-${heatLevel(s.weather.wbgt)}"></span>${fmtNum(s.weather.wbgt, 0)} °C` : "-"}</td>
      <td><button data-id="${s.id}" class="btn-secondary ai-prompt-btn" title="Prompt anónimo con los datos de esta sesión para pegar en una IA">Prompt IA</button></td>
      <td><button data-id="${s.id}" class="btn-secondary coach-json-btn" title="JSON compacto para pasarle a una IA entrenadora">JSON IA</button></td>
      <td><button data-id="${s.id}" class="btn-secondary delete-session-btn">Borrar</button></td>
    `;
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  wrap.innerHTML = "";
  wrap.appendChild(table);

  wrap.querySelectorAll(".view-session-btn").forEach(btn =>
    btn.addEventListener("click", () => openSavedSession(btn.dataset.id, btn))
  );
  wrap.querySelectorAll(".treadmill-toggle").forEach(cb => cb.addEventListener("change", async () => {
    cb.disabled = true;
    try {
      await postTreadmill(cb.dataset.id, { treadmill: cb.checked });
      // si es la sesión que tienes abierta, se refresca también
      if (currentData && String(currentData.saved_session_id) === cb.dataset.id) {
        const resp = await fetch(`/api/sessions/${cb.dataset.id}/analysis`);
        if (resp.ok) { currentData = await resp.json(); renderResults(currentData); }
      }
      const top = wrap.scrollTop;
      await loadHistory();
      wrap.scrollTop = top;
    } catch (err) {
      cb.checked = !cb.checked;
      cb.disabled = false;
      showError(err.message);
      errorBox.scrollIntoView({ behavior: "smooth" });
    }
  }));
  wrap.querySelectorAll(".session-select").forEach(cb => cb.addEventListener("change", () => {
    if (cb.checked) selectedSessionIds.add(cb.value); else selectedSessionIds.delete(cb.value);
    updateSelectedCount();
  }));
  updateSelectedCount();
  wrap.querySelectorAll(".ai-prompt-btn").forEach(btn =>
    btn.addEventListener("click", () => withBusy(btn, "⏳", () => openAiPrompt(`/api/sessions/${btn.dataset.id}/ai-prompt`, "Prompt de esta sesión para tu entrenador IA")))
  );
  wrap.querySelectorAll(".coach-json-btn").forEach(btn =>
    btn.addEventListener("click", () => downloadCoachJson(btn.dataset.id, btn))
  );
  wrap.querySelectorAll(".delete-session-btn").forEach(btn => {
    btn.addEventListener("click", async () => {
      await fetch(`/api/sessions/${btn.dataset.id}`, { method: "DELETE" });
      loadHistory();
    });
  });
}

$("#dedupeBtn").addEventListener("click", async () => {
  const statusEl = $("#dedupeStatus");
  statusEl.textContent = "Buscando duplicados…";
  try {
    const resp = await fetch("/api/sessions/duplicates", { method: "DELETE" });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || "No se pudo limpiar.");
    const n = data.removed.length;
    statusEl.textContent = n
      ? `✅ Se borraron ${n} sesión${n === 1 ? "" : "es"} repetida${n === 1 ? "" : "s"} (`
        + data.removed.map(r => (r.activity_date || "").substring(0, 10)).join(", ")
        + "). Copia de seguridad en data/history_backup_antes_duplicados.db."
      : "No hay sesiones duplicadas.";
    if (n) loadHistory();
  } catch (err) {
    statusEl.textContent = "❌ " + err.message;
  }
});

/* ---- Prompt anónimo para pegar en una IA ---- */
const selectedSessionIds = new Set();  // sesiones marcadas en la tabla del historial

function updateSelectedCount() {
  const valid = new Set($all(".session-select").map(cb => cb.value));
  [...selectedSessionIds].forEach(id => { if (!valid.has(id)) selectedSessionIds.delete(id); });
  const n = selectedSessionIds.size;
  const btn = $("#aiPromptSelectedBtn");
  btn.textContent = `🤖 Prompt con las marcadas (${n})`;
  btn.disabled = n === 0;
}

$("#selectAllSessionsBtn").addEventListener("click", () => {
  const cbs = $all(".session-select");
  const allOn = cbs.length && cbs.every(cb => cb.checked);
  cbs.forEach(cb => {
    cb.checked = !allOn;
    if (cb.checked) selectedSessionIds.add(cb.value); else selectedSessionIds.delete(cb.value);
  });
  updateSelectedCount();
});

$("#aiPromptSelectedBtn").addEventListener("click", (e) => withBusy(e.currentTarget, "⏳ Preparando…", async () => {
  try {
    const ids = [...selectedSessionIds].map(Number);
    const resp = await fetch("/api/ai-prompt/sessions", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || "No se pudo generar el prompt.");
    const title = data.sessions === 1 ? "Prompt de esta sesión para tu entrenador IA" : `Prompt de ${data.sessions} sesiones para tu entrenador IA`;
    showAiPrompt(data.prompt, title);
    if (data.summary_only) {
      $("#aiPromptInfo").textContent += ` · ${data.summary_only} sesión(es) solo con resumen (sin archivo original)`;
    }
  } catch (err) {
    showError(err.message);
    errorBox.scrollIntoView({ behavior: "smooth" });
  }
}));
function showAiPrompt(text, title) {
  $("#aiPromptTitle").textContent = title;
  $("#aiPromptText").value = text;
  $("#aiPromptInfo").textContent = `${text.length.toLocaleString("es-ES")} caracteres`;
  $("#aiPromptCopyBtn").textContent = "Copiar prompt";
  $("#aiPromptDialog").showModal();
  $("#aiPromptText").scrollTop = 0;
}

async function openAiPrompt(url, title) {
  try {
    const resp = await fetch(url);
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || "No se pudo generar el prompt.");
    showAiPrompt(data.prompt, title);
  } catch (err) {
    showError(err.message);
    errorBox.scrollIntoView({ behavior: "smooth" });
  }
}

$("#aiPromptCopyBtn").addEventListener("click", async () => {
  const ta = $("#aiPromptText");
  try {
    await navigator.clipboard.writeText(ta.value);
  } catch (e) {
    ta.select();
    document.execCommand("copy");
  }
  $("#aiPromptCopyBtn").textContent = "✅ Copiado";
});

$("#aiPromptCurrentBtn").addEventListener("click", () => {
  if (!currentData || !currentData.ai_prompt) {
    showError("Analiza un archivo (o abre una sesión guardada) para generar su prompt.");
    return;
  }
  showAiPrompt(currentData.ai_prompt, "Prompt de esta sesión para tu entrenador IA");
});

$("#aiPromptGeneralBtn").addEventListener("click", (e) =>
  withBusy(e.currentTarget, "⏳", () => openAiPrompt("/api/ai-prompt/general", "Prompt de tu estado general para tu entrenador IA"))
);

/* ---- Sesión guardada: ver análisis + explicación, y JSON para IA ---- */
function renderExplanation(data) {
  const box = $("#explanationBox");
  if (!data.explanation || !data.explanation.length) { box.classList.add("hidden"); return; }
  $("#explanationList").innerHTML = data.explanation.map(l => `<li>${escHtml(l)}</li>`).join("");
  $("#loadedFrom").textContent = data.loaded_from ? `Sesión guardada, cargada desde: ${data.loaded_from}.` : "";
  box.classList.remove("hidden");
}

async function withBusy(btn, label, fn) {
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = label;
  try { await fn(); } finally { btn.disabled = false; btn.textContent = old; }
}

async function openSavedSession(id, btn) {
  await withBusy(btn, "⏳", async () => {
    try {
      const resp = await fetch(`/api/sessions/${id}/analysis`);
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "No se pudo abrir la sesión.");
      errorBox.classList.add("hidden");
      currentData = data;
      currentFileBaseName = (data.source_file || "sesion").replace(/\.fit$/i, "");
      $("#saveStatus").textContent = "";
      renderResults(data);
      $all(".tab-btn").find(b => b.dataset.tab === "mapTab").click();
      summaryCard.scrollIntoView({ behavior: "smooth" });
    } catch (err) {
      showError(err.message);
      errorBox.scrollIntoView({ behavior: "smooth" });
    }
  });
}

async function downloadCoachJson(id, btn) {
  await withBusy(btn, "⏳", async () => {
    try {
      const resp = await fetch(`/api/sessions/${id}/coach-json`);
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.error || "No se pudo generar el JSON.");
      }
      const name = (resp.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/);
      downloadBlob(await resp.text(), name ? name[1] : `sesion_${id}_IA.json`, "application/json");
    } catch (err) {
      showError(err.message);
      errorBox.scrollIntoView({ behavior: "smooth" });
    }
  });
}

/* ---- Estado de carga y fatiga (Historial) ---- */
function fmtSigned(v, d = 0) {
  if (v == null) return "-";
  return (v > 0 ? "+" : "") + fmtNum(v, d);
}

function loadCard(value, label, hint, tone) {
  return `<div class="load-card ${tone || ""}" title="${escHtml(hint)}">
    <div class="value">${value}</div><div class="label">${label}</div></div>`;
}

function toneTsb(v) { return v == null ? "" : v < -30 ? "bad" : v < -10 ? "warn" : v > 15 ? "warn" : "good"; }
function toneAcwr(v) { return v == null ? "" : v > 1.5 ? "bad" : v > 1.3 || v < 0.8 ? "warn" : "good"; }
function toneRamp(v) { return v == null ? "" : v > 8 ? "bad" : v > 5 ? "warn" : "good"; }
function toneMono(v) { return v == null ? "" : v > 2 ? "bad" : v > 1.5 ? "warn" : "good"; }

function renderLoadPanel(load) {
  const t = load.today;
  if (!t) {
    $("#loadCards").innerHTML = "";
    $("#loadDescription").innerHTML = "";
    $("#loadNote").textContent = "Todavía no hay TSS calculado en tus sesiones: pulsa «Recalcular carga (TSS)».";
    return;
  }
  $("#loadPanelDate").textContent = `(${document.body.classList.contains("viewer") ? "el" : "hoy,"} ${t.date})`;
  $("#loadCards").innerHTML = [
    loadCard(fmtNum(t.ctl, 0), "Forma (CTL)", "Carga media de ~42 días: tu nivel de entrenamiento acumulado."),
    loadCard(fmtNum(t.atl, 0), "Fatiga (ATL)", "Carga media de ~7 días: cuánto te cargaste esta última semana."),
    loadCard(fmtSigned(t.tsb), "Frescura (TSB)", "Forma − fatiga: positivo = descansado; muy negativo = fatiga acumulada.", toneTsb(t.tsb)),
    loadCard(t.acwr != null ? fmtNum(t.acwr, 2) : "-", "ACWR", "Carga aguda / crónica. 0,8–1,3 óptimo; >1,5 subida brusca (riesgo de lesión).", toneAcwr(t.acwr)),
    loadCard(fmtSigned(t.ramp, 1), "Rampa CTL / 7 d", "Cuánto subió tu forma en la última semana. >5–8 = progresión agresiva.", toneRamp(t.ramp)),
    loadCard(t.monotony != null ? fmtNum(t.monotony, 2) : "-", "Monotonía", "Media / variabilidad de la carga diaria de 7 días. >2 = semana sin días suaves.", toneMono(t.monotony)),
    loadCard(t.strain != null ? fmtNum(t.strain, 0) : "-", "Strain", "Carga de 7 días × monotonía (Foster)."),
    loadCard(fmtNum(t.tss_7d, 0), "TSS últimos 7 días", "Suma de la carga de los últimos 7 días."),
  ].join("");
  $("#loadDescription").innerHTML = (t.description || []).map(l => `<li>${escHtml(l)}</li>`).join("");
  const missing = load.sessions_missing_device_data;
  $("#loadNote").textContent =
    `TSS calculado en ${load.sessions_with_tss} de ${load.sessions_total} sesiones con tu configuración o, si no la cargaste, con el FTP y la FC del reloj.`
    + (missing ? ` ${missing} sesiones no tienen su archivo original disponible y usan los umbrales del reloj de la sesión más cercana en fecha.` : "");
}

function renderLoadCharts(load) {
  const series = load.series || [];
  const commonOpts = { responsive: true, animation: false, interaction: { mode: "index", intersect: false } };
  const labels = series.map(p => p.date);

  historyCharts.acwr = new Chart($("#acwrChart"), {
    type: "line",
    data: {
      labels,
      datasets: [
        { label: "Zona óptima (1,3)", data: series.map(() => 1.3), borderColor: "rgba(22,163,74,0.35)", backgroundColor: "rgba(22,163,74,0.12)", pointRadius: 0, borderWidth: 1, fill: "+1", yAxisID: "y" },
        { label: "Zona óptima (0,8)", data: series.map(() => 0.8), borderColor: "rgba(22,163,74,0.35)", pointRadius: 0, borderWidth: 1, fill: false, yAxisID: "y" },
        { label: "ACWR (fatiga / forma)", data: series.map(p => p.acwr), borderColor: "#7c3aed", backgroundColor: "#7c3aed", pointRadius: 0, borderWidth: 2, tension: 0.2, yAxisID: "y" },
        { label: "Rampa CTL (pts / 7 días)", data: series.map(p => p.ramp), borderColor: "#f59e0b", backgroundColor: "#f59e0b", pointRadius: 0, borderWidth: 1.5, borderDash: [4, 3], tension: 0.2, yAxisID: "y1" },
      ],
    },
    options: {
      ...commonOpts,
      plugins: { legend: { labels: { filter: item => !item.text.startsWith("Zona óptima (0") } } },
      scales: {
        y: { position: "left", title: { display: true, text: "ACWR" }, suggestedMin: 0, suggestedMax: 2 },
        y1: { position: "right", title: { display: true, text: "Rampa" }, grid: { drawOnChartArea: false } },
      },
    },
  });

  historyCharts.monotony = new Chart($("#monotonyChart"), {
    type: "line",
    data: {
      labels,
      datasets: [
        { label: "Monotonía", data: series.map(p => p.monotony), borderColor: "#0891b2", backgroundColor: "#0891b2", pointRadius: 0, borderWidth: 2, tension: 0.2, yAxisID: "y" },
        { label: "Strain", data: series.map(p => p.strain), borderColor: "#dc2626", backgroundColor: "#dc2626", pointRadius: 0, borderWidth: 1.5, borderDash: [4, 3], tension: 0.2, yAxisID: "y1" },
      ],
    },
    options: {
      ...commonOpts,
      scales: {
        y: { position: "left", title: { display: true, text: "Monotonía" }, suggestedMin: 0 },
        y1: { position: "right", title: { display: true, text: "Strain" }, grid: { drawOnChartArea: false } },
      },
    },
  });

  historyCharts.trimp = new Chart($("#trimpChart"), {
    data: {
      labels,
      datasets: [
        { type: "line", label: "Forma (CTL)", data: series.map(p => p.trimp_ctl), borderColor: "#2563eb", backgroundColor: "#2563eb", pointRadius: 0, borderWidth: 2, tension: 0.15 },
        { type: "line", label: "Fatiga (ATL)", data: series.map(p => p.trimp_atl), borderColor: "#dc2626", backgroundColor: "#dc2626", pointRadius: 0, borderWidth: 2, tension: 0.15 },
        { type: "line", label: "Frescura (TSB)", data: series.map(p => p.trimp_tsb), borderColor: "#16a34a", backgroundColor: "#16a34a", pointRadius: 0, borderWidth: 2, borderDash: [4, 3], tension: 0.15 },
        { type: "bar", label: "TRIMP del día", data: series.map(p => p.trimp || null), backgroundColor: "rgba(148,163,184,0.45)" },
      ],
    },
    options: commonOpts,
  });

  const weeks = load.weekly || [];
  const weekLabels = weeks.map(w => w.week);
  historyCharts.weeklyVolume = new Chart($("#weeklyVolumeChart"), {
    data: {
      labels: weekLabels,
      datasets: [
        ...(weeks.some(w => w.treadmill_km) ? [
          { type: "bar", label: "Km fuera", data: weeks.map(w => Math.round((w.km - w.treadmill_km) * 10) / 10), backgroundColor: "#93c5fd", yAxisID: "y", stack: "km" },
          { type: "bar", label: "Km en cinta", data: weeks.map(w => w.treadmill_km), backgroundColor: "#f0b27a", yAxisID: "y", stack: "km" },
        ] : [{ type: "bar", label: "Km", data: weeks.map(w => w.km), backgroundColor: "#93c5fd", yAxisID: "y" }]),
        { type: "line", label: "TSS", data: weeks.map(w => w.tss), borderColor: "#dc2626", backgroundColor: "#dc2626", tension: 0.2, yAxisID: "y1" },
        ...(weeks.some(w => w.cross_hours) ? [{ type: "bar", label: "Horas de entreno cruzado", data: weeks.map(w => w.cross_hours || null), backgroundColor: "#c4b5fd", yAxisID: "y2" }] : []),
        { type: "line", label: "Horas", data: weeks.map(w => w.hours), borderColor: "#16a34a", backgroundColor: "#16a34a", borderDash: [4, 3], tension: 0.2, yAxisID: "y2" },
      ],
    },
    options: {
      ...commonOpts,
      scales: {
        y: { position: "left", title: { display: true, text: "Km" }, beginAtZero: true },
        y1: { position: "right", title: { display: true, text: "TSS" }, beginAtZero: true, grid: { drawOnChartArea: false } },
        y2: { display: false, beginAtZero: true },
      },
    },
  });

  historyCharts.weeklyIntensity = new Chart($("#weeklyIntensityChart"), {
    type: "bar",
    data: {
      labels: weekLabels,
      datasets: [
        { label: "Z1 · Rodaje", data: weeks.map(w => w.z1_pct), backgroundColor: HR_ZONE_COLORS[0] },
        { label: "Transición", data: weeks.map(w => w.mid_pct), backgroundColor: HR_ZONE_COLORS[1] },
        { label: "Z2 · Controlado", data: weeks.map(w => w.z2_pct), backgroundColor: HR_ZONE_COLORS[2] },
        { label: "Z3 · Alta intensidad", data: weeks.map(w => w.z3_pct), backgroundColor: HR_ZONE_COLORS[3] },
      ],
    },
    options: {
      ...commonOpts,
      scales: { x: { stacked: true }, y: { stacked: true, max: 100, title: { display: true, text: "% del tiempo" } } },
    },
  });
}

async function pollLoadRecompute() {
  const btn = $("#loadRecomputeBtn");
  const note = $("#loadNote");
  btn.disabled = true;
  for (;;) {
    const st = await (await fetch("/api/load/recompute")).json();
    note.textContent = "⏳ " + (st.message || "Recalculando…");
    if (!st.running) {
      btn.disabled = false;
      await loadHistory();
      note.textContent = `✅ ${st.message}` + (st.errors && st.errors.length
        ? ` (${st.errors.length} sesiones sin archivo original: se usaron los umbrales del reloj de la sesión más cercana).` : "");
      return;
    }
    await new Promise(r => setTimeout(r, 1500));
  }
}

$("#loadRecomputeBtn").addEventListener("click", async () => {
  await fetch("/api/load/recompute", { method: "POST" });
  pollLoadRecompute();
});

function destroyHistoryCharts() {
  Object.values(historyCharts).forEach(c => c && c.destroy());
  historyCharts = {};
}

function renderHistoryCharts(sessions, pmc) {
  destroyHistoryCharts();

  const labels = sessions.map(s => (s.activity_date || "").substring(0, 10) || s.source_file);
  const commonOpts = {
    responsive: true,
    animation: false,
    interaction: { mode: "index", intersect: false },
    spanGaps: true,
  };
  // En cinta el reloj no mide igual la potencia ni la técnica: esas sesiones no
  // se dibujan en las tendencias (la línea une las de fuera).
  const outdoor = key => sessions.map(s => (s.is_treadmill || s.cross ? null : s[key]));
  const runs = key => sessions.map(s => (s.cross ? null : s[key]));
  const nCross = sessions.filter(s => s.cross).length;
  const nTreadmill = sessions.filter(s => s.is_treadmill).length;
  $("#treadmillHistoryNote").classList.toggle("hidden", !nTreadmill && !nCross);
  $("#treadmillHistoryNote").textContent = (nTreadmill
    ? `${nTreadmill === 1 ? "1 sesión en cinta cuenta" : `${nTreadmill} sesiones en cinta cuentan`} para la carga, el pulso y los kilómetros, pero no para la potencia, la eficiencia, la técnica ni los ritmos del plan. `
    : "") + (nCross ? `${nCross === 1 ? "1 sesión de entrenamiento cruzado cuenta" : `${nCross} sesiones de entrenamiento cruzado cuentan`} para la carga, las horas y las zonas de pulso, pero no para los kilómetros ni las tendencias de carrera.` : "");

  historyCharts.eff = new Chart($("#effHistoryChart"), {
    type: "line",
    data: {
      labels,
      datasets: [{
        label: "Eficiencia aeróbica (potencia o velocidad / FC)",
        data: outdoor("aerobic_efficiency_avg"),
        borderColor: "#16a34a", backgroundColor: "#16a34a", tension: 0.2,
      }],
    },
    options: commonOpts,
  });

  historyCharts.hr = new Chart($("#hrHistoryChart"), {
    type: "line",
    data: {
      labels,
      datasets: [
        { label: "FC media", data: runs("avg_hr"), borderColor: "#dc2626", backgroundColor: "#dc2626", tension: 0.2 },
        { label: "FC máxima", data: runs("max_hr"), borderColor: "#f87171", backgroundColor: "#f87171", tension: 0.2, borderDash: [5, 3] },
      ],
    },
    options: commonOpts,
  });

  historyCharts.power = new Chart($("#powerHistoryChart"), {
    type: "line",
    data: {
      labels,
      datasets: [
        { label: "Potencia media", data: outdoor("avg_power"), borderColor: "#059669", backgroundColor: "#059669", tension: 0.2 },
        { label: "Potencia normalizada", data: outdoor("normalized_power"), borderColor: "#0d9488", backgroundColor: "#0d9488", tension: 0.2, borderDash: [5, 3] },
      ],
    },
    options: commonOpts,
  });

  historyCharts.biomech = new Chart($("#biomechHistoryChart"), {
    type: "line",
    data: {
      labels,
      datasets: [
        { label: "Cadencia media", data: outdoor("avg_cadence_total"), borderColor: "#7c3aed", backgroundColor: "#7c3aed", tension: 0.2, yAxisID: "y" },
        { label: "GCT medio (ms)", data: outdoor("avg_stance_time"), borderColor: "#b91c1c", backgroundColor: "#b91c1c", tension: 0.2, yAxisID: "y1" },
      ],
    },
    options: {
      ...commonOpts,
      scales: {
        y: { type: "linear", position: "left", title: { display: true, text: "Cadencia" } },
        y1: { type: "linear", position: "right", title: { display: true, text: "GCT (ms)" }, grid: { drawOnChartArea: false } },
      },
    },
  });

  historyCharts.fatigueDrift = new Chart($("#fatigueDriftChart"), {
    type: "bar",
    data: {
      labels,
      datasets: [{
        label: "Cambio de GCT: fin vs. inicio de la sesión (ms)",
        data: sessions.map(s => s.stance_time_drift_ms),
        backgroundColor: sessions.map(s =>
          s.stance_time_drift_ms == null ? "#d1d5db" : (s.stance_time_drift_ms <= 0 ? "#4ade80" : "#f87171")
        ),
      }],
    },
    options: {
      ...commonOpts,
      plugins: { legend: { display: false } },
      scales: { y: { title: { display: true, text: "ms (positivo = peor)" } } },
    },
  });

  historyCharts.pmc = new Chart($("#pmcChart"), {
    type: "line",
    data: {
      labels: pmc.map(p => p.date),
      datasets: [
        { label: "Fitness (CTL)", data: pmc.map(p => p.ctl), borderColor: "#2563eb", backgroundColor: "#2563eb", pointRadius: 0, tension: 0.15 },
        { label: "Fatiga (ATL)", data: pmc.map(p => p.atl), borderColor: "#dc2626", backgroundColor: "#dc2626", pointRadius: 0, tension: 0.15 },
        { label: "Forma (TSB)", data: pmc.map(p => p.tsb), borderColor: "#16a34a", backgroundColor: "#16a34a", pointRadius: 0, tension: 0.15, borderDash: [4, 3] },
      ],
    },
    options: {
      ...commonOpts,
      plugins: { tooltip: { mode: "index" } },
    },
  });

  if (pmc.length === 0) {
    $("#pmcChart").parentElement.querySelector("h4").textContent +=
      " (necesita el TSS estimado — configura tu FTP o tu FC máxima/reposo arriba)";
  }
}

/* =====================================================================
   PLAN 7 DÍAS — objetivo de carrera, propuesta semanal, esquema de cada
   sesión y envío al calendario de Garmin a través de intervals.icu.
   ===================================================================== */
const RACE_DEFAULT_KM = { maraton: 42.195, media: 21.0975, "10k": 10, rapida: 5, trail: 21 };
let planVariants = {};
let lastPlan = null;

function loadPlanVariants() {
  try { planVariants = JSON.parse(localStorage.getItem(userKey("planVariants")) || "{}") || {}; }
  catch (e) { planVariants = {}; }
}
function savePlanVariants() {
  try { localStorage.setItem(userKey("planVariants"), JSON.stringify(planVariants)); } catch (e) { /* sin almacenamiento */ }
}

function planDays() { return $all(".plan-day").filter(cb => cb.checked).map(cb => Number(cb.value)); }

function fillGoalForm(st) {
  $("#goalRaceType").value = st.goal_race_type || "";
  $("#goalDistance").value = st.goal_distance_km || (RACE_DEFAULT_KM[st.goal_race_type] ?? "");
  $("#goalElevation").value = st.goal_elevation_m || "";
  $("#goalDate").value = st.goal_race_date || "";
  $("#goalTargetTime").value = st.goal_target_time || "";
  const days = (st.plan_available_days || "1,3,5,6").split(",").filter(Boolean);
  $all(".plan-day").forEach(cb => { cb.checked = days.includes(cb.value); });
  $("#planLongRunDay").value = st.plan_long_run_day || "6";
  $("#goalElevationLabel").classList.toggle("hidden", st.goal_race_type !== "trail");
}

$("#goalRaceType").addEventListener("change", () => {
  const t = $("#goalRaceType").value;
  if (RACE_DEFAULT_KM[t] != null) $("#goalDistance").value = RACE_DEFAULT_KM[t];
  $("#goalElevationLabel").classList.toggle("hidden", t !== "trail");
});

$("#goalSaveBtn").addEventListener("click", async () => {
  const payload = {
    goal_race_type: $("#goalRaceType").value || null,
    goal_distance_km: $("#goalDistance").value || null,
    goal_elevation_m: $("#goalElevation").value || null,
    goal_race_date: $("#goalDate").value || null,
    goal_target_time: $("#goalTargetTime").value.trim() || null,
    plan_available_days: planDays().join(","),
    plan_days_per_week: String(planDays().length),
    plan_long_run_day: $("#planLongRunDay").value || "6",
  };
  if (!payload.goal_race_type) { showError("Elige el tipo de carrera para proponer la semana."); return; }
  if (!planDays().length) { showError("Marca al menos un día en el que puedas entrenar."); return; }
  showPlanView("bretoira");
  await fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
  planVariants = {};
  savePlanVariants();
  loadPlan();
});

async function loadPlan() {
  const resp = await fetch(`/api/plan?variants=${encodeURIComponent(JSON.stringify(planVariants))}`);
  const plan = await resp.json();
  lastPlan = plan;
  if (plan.needs_goal) {
    $("#planEmpty").classList.remove("hidden");
    $("#planContent").classList.add("hidden");
    return;
  }
  $("#planEmpty").classList.add("hidden");
  $("#planContent").classList.remove("hidden");
  renderPlan(plan);
}

function renderBib(g) {
  const days = g.days_to_race;
  const count = days == null ? "—" : days === 0 ? "HOY" : days;
  const unit = days == null ? "sin fecha" : days === 0 ? "es el día" : days === 1 ? "día" : "días";
  const date = g.race_date ? new Date(g.race_date + "T12:00:00").toLocaleDateString("es-ES", { day: "numeric", month: "long", year: "numeric" }) : "Sin fecha elegida";
  $("#planBib").innerHTML = `
    <div class="bib-band">${escHtml(g.label)}${g.race_type === "trail" ? ` · ${fmtNum(g.distance_km, 1)} km` : ""}${g.elevation_m ? ` · +${fmtNum(g.elevation_m, 0)} m` : ""}</div>
    <div class="bib-number">${count}</div>
    <div class="bib-unit">${unit}</div>
    <div class="bib-foot">
      <span>${escHtml(date)}</span>
      <span>${g.target_time ? `Objetivo <b>${escHtml(g.target_time)}</b>` : "Sin tiempo objetivo"}${g.target_pace ? ` · <b>${escHtml(g.target_pace)}</b>/km` : ""}</span>
    </div>`;
}

function renderPlan(plan) {
  const g = plan.goal;
  renderBib(g);
  $("#planPhase").textContent = plan.phase_label + (g.weeks_to_race != null ? ` · faltan ${fmtNum(g.weeks_to_race, 1)} semanas` : "");
  $("#planFeasibility").textContent = g.feasibility
    || (g.predicted_time ? `Con tu nivel actual, la estimación para esta carrera es ${g.predicted_time}.` : "Todavía no hay datos de potencia suficientes para estimar tu tiempo.");
  $("#planState").textContent = plan.state_note || "";

  const a = plan.athlete, w = plan.week, l = a.load || {};
  $("#planWeekStats").innerHTML = [
    ["Km objetivo", fmtNum(w.target_km, 0)],
    ["Km planificados", fmtNum(w.planned_km, 0)],
    ["TSS de la semana", fmtNum(w.planned_tss, 0)],
    ["Días que corres", w.run_days],
    ["Tu CP", a.cp_w ? `${a.cp_w} W` : "-"],
    ["Km/semana (4 sem.)", fmtNum(a.weekly_km_avg, 0)],
    ["Frescura hoy", l.tsb != null ? fmtSigned(l.tsb) : "-"],
  ].map(([k, v]) => `<div><span>${k}</span><b>${v}</b></div>`).join("");

  $("#planZones").innerHTML = `<table class="data-table zones-table"><thead><tr><th>Zona</th><th>Potencia</th><th>Ritmo /km</th></tr></thead><tbody>${
    plan.zones.map(z => `<tr><td><i class="zone-dot" style="background:${z.color}"></i>${escHtml(z.label)}</td>
      <td class="num">${z.power_w[0] ? `${z.power_w[0]}–${z.power_w[1]} W` : "-"}</td>
      <td class="num">${z.pace[0] ? `${z.pace[1]}–${z.pace[0]}` : "-"}</td></tr>`).join("")
  }</tbody></table>` + ((plan.threshold_zones || []).length ? `
    <h4>Las 3 zonas, desde tu ritmo umbral${a.threshold_pace ? ` (${escHtml(a.threshold_pace)} min/km, ${a.threshold_pace_source === "tuyo" ? "el tuyo" : "estimado"})` : ""}</h4>
    <div class="table-scroll"><table class="data-table"><thead><tr><th>Zona</th><th>Ritmo /km</th><th>Pulso</th><th>Para qué</th></tr></thead><tbody>${
    plan.threshold_zones.filter(z => z.key !== "mid").map(z => `<tr><td>${escHtml(z.label)}</td><td class="num">${escHtml(z.pace)}</td><td class="num">${escHtml(z.hr_range || "-")}</td><td>${escHtml(z.purpose)}</td></tr>`).join("")
  }</tbody></table></div><p class="small">El pulso es un techo, no un objetivo: si lo pasas, afloja aunque vayas al ritmo previsto.</p>` : "");

  $("#planDisclaimer").textContent = plan.disclaimer || "";

  $("#planDays").innerHTML = plan.days.map(d => dayCard(d, plan)).join("");
  $all(".day-other").forEach(btn => btn.addEventListener("click", () => {
    planVariants[btn.dataset.date] = (planVariants[btn.dataset.date] || 0) + 1;
    savePlanVariants();
    loadPlan();
  }));
  $("#planDays").querySelectorAll(".day-icu").forEach(btn => btn.addEventListener("click", () => sendToIntervals(btn, btn.dataset.date)));
}

function stepLabel(st) {
  const kinds = { warmup: "Calentamiento", cooldown: "Vuelta a la calma", recovery: "Recuperación" };
  const secs = st.duration_s || 0;
  const time = secs % 60 === 0 ? `${secs / 60} min` : secs < 60 ? `${secs} s` : `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")} min`;
  const amount = st.distance_m ? (st.distance_m >= 1000 ? `${fmtNum(st.distance_m / 1000, st.distance_m % 1000 ? 1 : 0)} km` : `${st.distance_m} m`)
    : time;
  // en los tramos de trabajo mostramos la intensidad (Tempo, Umbral, VO2máx…)
  return { kind: kinds[st.kind] || st.zone_label, amount, ...stepTargets(st) };
}

function stepTargets(st) {
  const pace = st.pace && st.pace[0] ? `${st.pace[1]}–${st.pace[0]} /km` : "";
  const power = st.power_w && st.power_w[0] ? `${st.power_w[0]}–${st.power_w[1]} W` : "";
  return { pace, power };
}

function stepsHtml(steps) {
  return steps.map(st => {
    if (st.type === "repeat") {
      const note = (st.note || "").replace(new RegExp(`^${st.times}×`), "").trim();  // sin repetir el "4×"
      return `<li class="step-repeat"><div class="repeat-head">${st.times} × ${escHtml(note)}</div><ol>${stepsHtml(st.steps)}</ol></li>`;
    }
    const l = stepLabel(st);
    return `<li><i class="zone-dot" style="background:${st.color}"></i>
      <span class="step-kind">${l.kind}</span>
      <span class="step-amount num">${l.amount}</span>
      <span class="step-target num">${[l.pace, l.power].filter(Boolean).join(" · ") || escHtml(st.zone_label)}</span>
      ${st.note ? `<span class="step-note">${escHtml(st.note)}</span>` : ""}</li>`;
  }).join("");
}

function flatSteps(steps) {
  const out = [];
  steps.forEach(st => {
    if (st.type === "repeat") { for (let i = 0; i < st.times; i++) out.push(...flatSteps(st.steps)); }
    else out.push(st);
  });
  return out;
}

// Esquema de la sesión: cada tramo es una barra; el ancho es su duración y la
// altura, su intensidad (potencia respecto de tu CP).
function profileSvg(steps, cp) {
  const flat = flatSteps(steps);
  if (!flat.length) return "";
  const dur = st => {
    if (st.duration_s) return st.duration_s;
    const v = st.speed_mps && st.speed_mps[0] ? (st.speed_mps[0] + st.speed_mps[1]) / 2 : 3;
    return st.distance_m / v;
  };
  const total = flat.reduce((t, st) => t + dur(st), 0);
  const W = 600, H = 64;
  let x = 0;
  const rects = flat.map(st => {
    const w = dur(st) / total * W;
    const p = st.power_w && st.power_w[0] ? (st.power_w[0] + st.power_w[1]) / 2 : null;
    const rel = p && cp ? p / cp : 0.75;
    const h = Math.max(8, Math.min(1, (rel - 0.45) / 0.85) * H);
    const r = `<rect x="${x.toFixed(1)}" y="${(H - h).toFixed(1)}" width="${Math.max(1, w - 1).toFixed(1)}" height="${h.toFixed(1)}" rx="2" fill="${st.color}"><title>${escHtml(st.zone_label)} · ${escHtml(stepLabel(st).amount)}</title></rect>`;
    x += w;
    return r;
  }).join("");
  return `<svg class="profile" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="Esquema de intensidad de la sesión">${rects}</svg>`;
}

function dayCard(d, plan) {
  const date = new Date(d.date + "T12:00:00").toLocaleDateString("es-ES", { day: "numeric", month: "short" });
  const t = d.totals;
  const rest = d.kind === "rest";
  return `<article class="day-card kind-${d.kind}">
    <header>
      <div class="day-when"><span class="day-name">${escHtml(d.weekday)}</span><span class="day-date">${escHtml(date)}</span></div>
      <div class="day-title">
        <h4>${escHtml(d.title)}</h4>
        ${rest ? "" : `<div class="day-meta num">${escHtml(t.duration)} · ${fmtNum(t.distance_km, 1)} km${t.tss ? ` · ${t.tss} TSS` : ""}</div>`}
      </div>
    </header>
    <p class="day-desc">${escHtml(d.description)}</p>
    ${rest ? "" : `
      ${profileSvg(d.steps, plan.athlete.cp_w)}
      <details class="day-steps"><summary>Ver los tramos</summary><ol>${stepsHtml(d.steps)}</ol></details>
      <p class="day-why small">${escHtml(d.why)}</p>
      <div class="day-actions">
        ${d.can_regenerate ? `<button class="btn-secondary day-other" data-date="${d.date}">↻ Otra propuesta</button>` : ""}
        <button class="btn-secondary day-icu" data-date="${d.date}" data-source="${plan.source || "bretoira"}" ${icuConnected ? "" : "disabled title=\"Conecta intervals.icu (recuadro de arriba)\""}>📅 Al calendario</button>
        <span class="day-status small"></span>
      </div>`}
  </article>`;
}

// Objetivo de las sesiones en el reloj (automático, pulso, ritmo o potencia): se recuerda
function planTarget() {
  try { return localStorage.getItem(userKey("planTarget")) || "auto"; } catch (e) { return "auto"; }
}
$all(".plan-target").forEach(sel => {
  sel.value = planTarget();
  sel.addEventListener("change", () => { try { localStorage.setItem(userKey("planTarget"), sel.value); } catch (e) { /* sin almacenamiento */ } });
});

// Propuesta de Bretoira (7 días) o plan hecho con IA: dos vistas de la misma pestaña
let planView = "bretoira";
function showPlanView(view) {
  planView = view === "ai" ? "ai" : "bretoira";
  try { localStorage.setItem(userKey("planView"), planView); } catch (e) { /* sin almacenamiento */ }
  $all(".plan-switch-btn").forEach(b => b.classList.toggle("active", b.dataset.view === planView));
  $("#planViewBretoira").classList.toggle("hidden", planView !== "bretoira");
  $("#planViewAi").classList.toggle("hidden", planView !== "ai");
}
$all(".plan-switch-btn").forEach(b => b.addEventListener("click", () => showPlanView(b.dataset.view)));

// intervals.icu: puente oficial hacia el calendario del reloj

function renderIntervals(st) {
  icuConnected = !!st.configured;
  renderWatchState();
  $all(".icu-off").forEach(el => el.classList.toggle("hidden", icuConnected));
  $all(".icu-on").forEach(el => el.classList.toggle("hidden", !icuConnected));
  $all(".icu-badge").forEach(el => { el.textContent = icuConnected ? `✅ conectado (${[st.athlete_name, st.athlete_id].filter(Boolean).join(", ")})` : ""; });
  $all(".icu-shared").forEach(el => {
    el.classList.toggle("hidden", !st.shared_with);
    el.textContent = st.shared_with ? `⚠️ Es la misma cuenta que usa ${st.shared_with}: las sesiones de los dos van al mismo calendario, con el nombre de cada uno delante. Si no es lo que quieres, pulsa «Desconectar» y conecta la cuenta de esta persona.` : "";
  });
  $all(".day-icu").forEach(btn => {
    btn.disabled = !icuConnected;
    btn.title = icuConnected ? "Crea la sesión ese día en tu calendario de intervals.icu" : "Conecta intervals.icu (recuadro de arriba)";
  });
}

$all(".icu-save").forEach(btn => btn.addEventListener("click", () => withBusy(btn, "⏳ Comprobando…", async () => {
  const box = btn.closest(".icu-box");
  const status = box.querySelector(".icu-status");
  try {
    const resp = await fetch("/api/intervals/key", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key: box.querySelector(".icu-key").value.trim(), athlete_id: box.querySelector(".icu-athlete").value.trim() }),
    });
    const r = await resp.json();
    if (!resp.ok) throw new Error(r.error || "No se pudo conectar.");
    $all(".icu-key, .icu-athlete").forEach(i => { i.value = ""; });
    renderIntervals(r);
    status.textContent = "✅ Conectado con intervals.icu.";
    if (watch && watch.source === "intervals") syncStarted();
  } catch (err) {
    status.textContent = "❌ " + err.message;
  }
})));

$all(".icu-delete").forEach(btn => btn.addEventListener("click", async () => {
  if (!confirm("¿Desconectar intervals.icu? Se borra la clave guardada. Tus carreras bajadas y las sesiones ya enviadas se conservan.")) return;
  renderIntervals(await (await fetch("/api/intervals/key", { method: "DELETE" })).json());
  $all(".icu-status").forEach(el => { el.textContent = ""; });
  $("#garminMissingPanel").classList.add("hidden");
  pollGarminSync();
}));

$all(".icu-all").forEach(btn => btn.addEventListener("click", () => {
  const which = planView === "ai" ? "del plan hecho con IA" : "de la propuesta de Bretoira";
  if (confirm(`¿Enviar todas las sesiones ${which} (de hoy en adelante) a tu calendario?`)) sendToIntervals(btn, "all");
}));

async function sendToIntervals(btn, date) {
  const status = btn.closest(".day-actions, .icu-box").querySelector(".day-status, .icu-status");
  btn.disabled = true;
  status.textContent = "Enviando a intervals.icu…";
  try {
    const source = btn.dataset.source || (planView === "ai" ? "imported" : "bretoira");
    const body = { date, source, target: planTarget() };
    if (source !== "imported") body.variants = planVariants;
    const resp = await fetch("/api/plan/intervals", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    const r = await resp.json();
    if (!resp.ok) throw new Error((r.error || "No se pudo enviar.") + (r.sent && r.sent.length ? ` (se enviaron ${r.sent.length} antes del error)` : ""));
    const n = r.sent.length;
    status.innerHTML = `✅ ${n === 1 ? "Sesión enviada" : `${n} sesiones enviadas`} a tu calendario. <a href="${r.url}" target="_blank" rel="noopener">Ver en intervals.icu</a>${watch && watch.brand === "garmin" ? " · llegará a Garmin Connect en unos minutos." : ""}`;
  } catch (err) {
    status.textContent = "❌ " + err.message;
  }
  btn.disabled = false;
}

/* =====================================================================
   PLAN CON IA — prompt con tu estado + objetivo + disponibilidad, e
   importación / exportación del plan en el formato JSON de Bretoira.
   ===================================================================== */
function isoDate(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function fillAiPlanForm(st) {
  if (st.plan_weeks !== undefined && st.plan_weeks !== null) $("#aiPlanWeeks").value = st.plan_weeks;
  $("#aiPlanNotes").value = st.plan_notes || "";
  const tomorrow = new Date(); tomorrow.setDate(tomorrow.getDate() + 1);
  $("#aiPlanStart").value = isoDate(tomorrow);
}

$("#aiPlanPromptBtn").addEventListener("click", (e) => withBusy(e.currentTarget, "⏳ Preparando…", async () => {
  const body = {
    goal_race_type: $("#goalRaceType").value,
    goal_distance_km: $("#goalDistance").value || null,
    goal_elevation_m: $("#goalElevation").value || null,
    goal_race_date: $("#goalDate").value || null,
    goal_target_time: $("#goalTargetTime").value.trim() || null,
    plan_long_run_day: $("#planLongRunDay").value,
    plan_weeks: $("#aiPlanWeeks").value,
    plan_notes: $("#aiPlanNotes").value.trim(),
    start: $("#aiPlanStart").value || null,
    days: planDays(),
  };
  try {
    const resp = await fetch("/api/ai-prompt/plan", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || "No se pudo generar el prompt.");
    showAiPrompt(data.prompt, "Prompt para que la IA te prepare el plan");
    loadPlan();  // el objetivo es el mismo para la propuesta de Bretoira
  } catch (err) {
    showError(err.message);
    errorBox.scrollIntoView({ behavior: "smooth" });
  }
}));

async function importAiPlan(text) {
  const status = $("#aiPlanImportStatus");
  status.textContent = "⏳ Importando…";
  try {
    const resp = await fetch("/api/plan/import", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }),
    });
    const plan = await resp.json();
    if (!resp.ok) throw new Error(plan.error || "No se pudo importar el plan.");
    status.textContent = `✅ Plan importado: ${plan.summary.days} días (${plan.summary.first} → ${plan.summary.last}).`;
    $("#aiPlanImportText").value = "";
    renderAiPlan(plan);
    $("#aiPlanContent").scrollIntoView({ behavior: "smooth" });
  } catch (err) {
    status.textContent = "❌ " + err.message;
  }
}

$("#aiPlanImportBtn").addEventListener("click", () => importAiPlan($("#aiPlanImportText").value));
$("#aiPlanImportFile").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (file) importAiPlan(await file.text());
  e.target.value = "";
});

$("#aiPlanExportBtn").addEventListener("click", () => downloadPlanJson("imported"));
$("#aiPlanDeleteBtn").addEventListener("click", async () => {
  if (!confirm("¿Borrar el plan importado? Si lo quieres conservar, expórtalo antes.")) return;
  await fetch("/api/plan/imported", { method: "DELETE" });
  renderAiPlan(null);
  $("#aiPlanImportStatus").textContent = "Plan borrado.";
});

async function downloadPlanJson(source) {
  try {
    const qs = source === "imported" ? "source=imported" : `variants=${encodeURIComponent(JSON.stringify(planVariants))}`;
    const resp = await fetch(`/api/plan/export?${qs}`);
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.error || "No se pudo exportar el plan.");
    }
    const name = (resp.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/);
    downloadBlob(await resp.text(), name ? name[1] : "plan_bretoira.json", "application/json");
  } catch (err) {
    showError(err.message);
    errorBox.scrollIntoView({ behavior: "smooth" });
  }
}

function renderAiPlan(plan) {
  if (!plan) {
    $("#aiPlanEmpty").classList.remove("hidden");
    $("#aiPlanContent").classList.add("hidden");
    return;
  }
  $("#aiPlanEmpty").classList.add("hidden");
  $("#aiPlanContent").classList.remove("hidden");
  const g = plan.goal_json || {};
  $("#aiPlanTitle").textContent = plan.title;
  const goalTxt = [g.carrera, g.distancia_km ? `${fmtNum(g.distancia_km, 1)} km` : "", g.fecha, g.tiempo_objetivo ? `objetivo ${g.tiempo_objetivo}` : ""]
    .filter(Boolean).join(" · ");
  const when = plan.imported_at ? `importado el ${new Date(plan.imported_at).toLocaleString("es-ES")}` : "";
  $("#aiPlanMeta").textContent = [goalTxt, when].filter(Boolean).join(" — ");
  $("#aiPlanNotesOut").textContent = plan.notes || "";
  const warn = plan.warnings || [];
  $("#aiPlanWarnings").innerHTML = warn.map(w => `<li>${escHtml(w)}</li>`).join("");
  $("#aiPlanWarnings").classList.toggle("hidden", !warn.length);
  const s = plan.summary;
  $("#aiPlanWeekStats").innerHTML = [
    ["Días", s.days], ["Días de entreno", s.run_days], ["Km planificados", fmtNum(s.planned_km, 0)],
    ["TSS total", fmtNum(s.planned_tss, 0)], ["Del", s.first], ["Al", s.last],
  ].map(([k, v]) => `<div><span>${k}</span><b>${escHtml(String(v))}</b></div>`).join("");
  // tarjetas, con un separador por semana
  let html = "", lastWeek = null;
  plan.days.forEach(d => {
    const dt = new Date(d.date + "T12:00:00");
    const monday = new Date(dt); monday.setDate(dt.getDate() - ((dt.getDay() + 6) % 7));
    const wk = isoDate(monday);
    if (wk !== lastWeek) {
      html += `<h4 class="week-sep">Semana del ${monday.toLocaleDateString("es-ES", { day: "numeric", month: "long" })}</h4>`;
      lastWeek = wk;
    }
    html += dayCard(d, plan);
  });
  $("#aiPlanDays").innerHTML = html;
  $("#aiPlanDays").querySelectorAll(".day-icu").forEach(btn => btn.addEventListener("click", () => sendToIntervals(btn, btn.dataset.date)));
}

async function initAiPlan() {
  try {
    fillAiPlanForm(await (await fetch("/api/settings")).json());
    const imported = await (await fetch("/api/plan/imported")).json();
    renderAiPlan(imported);
    let saved = null;
    try { saved = localStorage.getItem(userKey("planView")); } catch (e) { /* sin almacenamiento */ }
    showPlanView(saved || (imported ? "ai" : "bretoira"));
  } catch (e) { /* se reintenta al abrir la pestaña */ }
}

$("#planExportBtn").addEventListener("click", () => downloadPlanJson("bretoira"));

async function initPlan() {
  loadPlanVariants();
  try {
    const st = await (await fetch("/api/settings")).json();
    fillGoalForm(st);
  } catch (e) { /* se reintenta al abrir la pestaña */ }
  loadPlan();
}

/* =====================================================================
   USUARIOS — cambiar, añadir, renombrar y borrar.
   ===================================================================== */
const goToUser = (id) => { location.href = `/?u=${encodeURIComponent(id)}`; };

$("#userSelect").addEventListener("change", (e) => goToUser(e.target.value));
// al volver atrás el navegador puede recordar otra opción: manda la página
window.addEventListener("pageshow", () => { $("#userSelect").value = USER_ID; });

async function usersApi(method, path, body) {
  const resp = await fetch("/api/users" + path, {
    method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined,
  });
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.error || "No se pudo completar.");
  return data;
}

function renderUsers(list) {
  const make = (tag, cls, text) => { const el = document.createElement(tag); el.className = cls; el.textContent = text; return el; };
  $("#usersList").replaceChildren(...list.map(u => {
    const li = document.createElement("li");
    const info = document.createElement("div");
    info.append(make("b", "", u.name + (u.id === USER_ID ? " (en esta página)" : "")),
      make("span", "small muted-inline", [`${u.sessions} ${u.sessions === 1 ? "sesión" : "sesiones"}`,
        u.watch, ...(u.garmin ? ["clave de Garmin"] : []), u.intervals ? "intervals.icu conectado" : "sin intervals.icu"].join(" · ")));
    const actions = make("div", "users-actions", "");
    const add = (label, fn) => {
      const b = make("button", "btn-secondary", label);
      b.type = "button";
      b.addEventListener("click", async () => {
        try { await fn(); } catch (err) { $("#usersStatus").textContent = "❌ " + err.message; }
      });
      actions.append(b);
    };
    if (u.id !== USER_ID) add("Abrir", () => goToUser(u.id));
    add("Renombrar", async () => {
      const name = prompt("Nuevo nombre:", u.name);
      if (name === null) return;
      const saved = await usersApi("PATCH", "/" + u.id, { name });
      const opt = $all("#userSelect option").find(o => o.value === u.id);
      if (opt) opt.textContent = saved.name;
      renderUsers(await usersApi("GET", ""));
      $("#usersStatus").textContent = "✅ Nombre cambiado.";
    });
    if (!u.main) add("Borrar", async () => {
      const typed = prompt(`Se borrarán PARA SIEMPRE las ${u.sessions} sesiones, los archivos, el plan y las claves de «${u.name}». No se puede deshacer.\n\nPara confirmarlo, escribe su nombre:`);
      if (typed === null) return;
      const rest = await usersApi("DELETE", "/" + u.id, { confirm_name: typed });
      if (u.id === USER_ID) { goToUser(rest[0].id); return; }
      const opt = $all("#userSelect option").find(o => o.value === u.id);
      if (opt) opt.remove();
      renderUsers(rest);
      $("#usersStatus").textContent = `Usuario «${u.name}» borrado.`;
    });
    li.append(info, actions);
    return li;
  }));
}

$("#usersManageBtn").addEventListener("click", async () => {
  $("#usersStatus").textContent = "";
  $("#usersDialog").showModal();
  try { renderUsers(await usersApi("GET", "")); } catch (err) { $("#usersStatus").textContent = "❌ " + err.message; }
});
$("#usersCloseBtn").addEventListener("click", () => $("#usersDialog").close());
$("#userAddForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try { goToUser((await usersApi("POST", "", { name: $("#userAddName").value })).id); }
  catch (err) { $("#usersStatus").textContent = "❌ " + err.message; }
});

/* =====================================================================
   VER EN EL MÓVIL — contraseñas, interruptores y códigos QR (solo en el
   ordenador; el servidor rechaza esto desde otros dispositivos).
   ===================================================================== */
async function mobileApi(method, path, body) {
  const resp = await fetch("/api/mobile" + path, {
    method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined,
  });
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.error || "No se pudo completar.");
  return data;
}

function renderMobile(st) {
  const make = (tag, cls, text) => { const el = document.createElement(tag); el.className = cls; el.textContent = text || ""; return el; };

  $("#mobileUsers").replaceChildren(...st.users.map(u => {
    const li = document.createElement("li");
    const info = make("div", "");
    info.append(make("b", "", u.name), make("span", "small muted-inline", u.password ? "✅ con contraseña" : "sin contraseña: no puede entrar"));
    const form = make("form", "users-actions");
    const input = document.createElement("input");
    Object.assign(input, { type: "password", minLength: st.min_password, maxLength: 200, required: true, autocomplete: "new-password",
      placeholder: `Mínimo ${st.min_password} caracteres` });
    input.setAttribute("aria-label", `Contraseña nueva de ${u.name}`);
    form.append(input, make("button", "btn-secondary", u.password ? "Cambiar" : "Poner"));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      mobileDo(() => mobileApi("POST", "/password", { user: u.id, password: input.value }),
        `✅ Contraseña de «${u.name}» guardada.${u.password ? " Se han cerrado sus sesiones en el móvil." : ""}`);
    });
    li.append(info, form);
    return li;
  }));

  const address = (box, way, missing) => {
    box.replaceChildren();
    if (!way.on) return;
    if (!way.url) { box.append(make("p", "small", "⚠️ " + missing)); return; }
    if (way.qr) {
      const img = document.createElement("img");
      Object.assign(img, { src: way.qr, alt: "Código QR con la dirección de Bretoira", className: "mobile-qr" });
      box.append(img);
    }
    box.append(make("code", "mobile-url", way.url));
  };
  $all("[data-way]").forEach(cb => { cb.checked = st[cb.dataset.way].on; });
  address($("#mobileWifi"), st.wifi, "No encuentro la dirección de este ordenador en la red. Comprueba que está conectado al wifi.");
  address($("#mobileTailscale"), st.tailscale, st.tailscale.installed
    ? "Tailscale está instalado pero no conectado. Ábrelo, inicia sesión y vuelve a abrir esta ventana."
    : "Tailscale no está instalado en este ordenador.");
  $("#mobileCloseSessions").disabled = !st.sessions;
  $("#mobileStatus").textContent = st.error ? "❌ " + st.error : "";
}

async function mobileDo(action, done) {
  try {
    renderMobile(await action());
    if (done) $("#mobileStatus").textContent = done;
  } catch (err) {
    try { renderMobile(await mobileApi("GET", "")); } catch (e) { /* se muestra el primer error */ }
    $("#mobileStatus").textContent = "❌ " + err.message;
  }
}

$("#mobileBtn").addEventListener("click", () => { $("#mobileDialog").showModal(); mobileDo(() => mobileApi("GET", "")); });
$("#mobileCloseBtn").addEventListener("click", () => $("#mobileDialog").close());
$all("[data-way]").forEach(cb => cb.addEventListener("change", () =>
  mobileDo(() => mobileApi("POST", "", { which: cb.dataset.way, on: cb.checked }))));
$("#mobileCloseSessions").addEventListener("click", () => mobileDo(() => mobileApi("DELETE", "/sessions"), "Sesiones cerradas en todos los móviles."));

document.addEventListener("DOMContentLoaded", () => {
  loadGarminStatus();
  // en el móvil se entra a consultar: se abre por el historial, no por un mapa vacío
  if (document.body.classList.contains("remote")) $('.tab-btn[data-tab="historyTab"]').click();
  pollGarminSync();
  initPlan();
  initAiPlan();
  loadSettings();
  loadHistory();
});

// Botón «atrás» de la app de Android. Devuelve true si ha hecho algo.
window.bretoiraBack = () => {
  const dialog = $("dialog[open]");
  if (dialog) { dialog.close(); return true; }
  if ($("#historyTab").classList.contains("active")) return false;
  $('.tab-btn[data-tab="historyTab"]').click();
  $("#historyTab").scrollIntoView();
  return true;
};
