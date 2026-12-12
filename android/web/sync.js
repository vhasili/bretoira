/* Bretoira — pantalla de sincronización de la app de Android.
   Copyright (C) 2026 Javier Casas · SPDX-License-Identifier: AGPL-3.0-only */
const $ = (s) => document.querySelector(s);
const read = () => JSON.parse(BretoiraApp.state());
let timer = null;
let askCredentials = false;

function render(st) {
  $("#credentials").classList.toggle("hidden", st.loggedIn && !st.needLogin && !askCredentials);
  $("#viewLink").classList.toggle("hidden", !st.hasData || st.running);
  $("#switchBtn").classList.toggle("hidden", !st.loggedIn || st.running || askCredentials);
  $("#forgetBtn").classList.toggle("hidden", !(st.hasData || st.loggedIn) || st.running);
  $("#syncBtn").disabled = st.running;
  const icon = st.running ? "⏳ " : st.finished ? "✅ " : "";
  $("#status").textContent = st.error ? "❌ " + st.error : icon + st.message;
}

function poll() {
  clearTimeout(timer);
  const st = read();
  if (st.finished) askCredentials = false;
  render(st);
  if (st.running) timer = setTimeout(poll, 400);
}

const first = read();
const linked = new URLSearchParams(location.search).get("server");
$("#server").value = linked || first.server || "";
$("#name").value = first.name || "";
askCredentials = !!linked && linked !== first.server;
poll();

// con otra dirección hay que volver a entrar: la sesión es de un ordenador concreto
$("#server").addEventListener("input", () => {
  askCredentials = $("#server").value.trim() !== read().server;
  render(read());
});
$("#syncForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const visible = !$("#credentials").classList.contains("hidden");
  BretoiraApp.sync($("#server").value, visible ? $("#name").value : "", visible ? $("#password").value : "");
  $("#password").value = "";
  askCredentials = false;
  poll();
});
$("#switchBtn").addEventListener("click", () => {
  askCredentials = true;
  render(read());
  $("#name").focus();
});
let forgetArmed = false;
$("#forgetBtn").addEventListener("click", () => {
  if (!forgetArmed) { // se pide un segundo toque como confirmación
    forgetArmed = true;
    $("#forgetBtn").textContent = "Toca otra vez para borrar (en el ordenador no se borra nada)";
    return;
  }
  BretoiraApp.forget();
  location.replace("/sync");
});
