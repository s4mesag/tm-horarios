// ¿Cuándo salgo? — app web (GitHub Pages). Los viajes viven solo en este celular (localStorage).
import { decodificar } from "./gtfsrt.js";
import { Motor } from "./motor.js";

const CLAVE = "tmh_cfg_v1";
const CADA = 20000;                                   // ms entre lecturas (el feed cambia cada ~26 s)
const VENTANAS = [[5 * 60, 9 * 60], [15 * 60 + 30, 21 * 60]];  // cuándo corre el vigilante (lun–vie)
const NTFY = "https://ntfy.sh";
const $ = (id) => document.getElementById(id);

let cfg = cargarCfg();
let red = null, motor = null, ultima = 0, errorLectura = null, temporizador = null, editando = null;
let salida = null;  // {viaje, veh, eta, desde, sono}

// ---------- configuración ----------
function cargarCfg() {
  const base = { viajes: [], puente: "", tema: "" };
  try { return { ...base, ...JSON.parse(localStorage.getItem(CLAVE) || "{}") }; } catch { return base; }
}
function guardarCfg() {
  try { localStorage.setItem(CLAVE, JSON.stringify(cfg, (k, v) => (k.startsWith("_") ? undefined : v))); } catch {}
}
const margenMin = (v) => (+v.caminata || 0) + (+v.acceso || 0) + (+v.colchon || 0);

// ---------- utilidades ----------
const hora = (seg) => new Date(Date.now() + seg * 1000).toLocaleTimeString("es-CO",
  { hour: "numeric", minute: "2-digit", timeZone: "America/Bogota" });
const nombreRuta = (r) => red?.rutas[r]?.nombre || r;
function enVentana() {
  const d = new Date(Date.now() - 5 * 3600e3), dia = d.getUTCDay(), m = d.getUTCHours() * 60 + d.getUTCMinutes();
  return dia >= 1 && dia <= 5 && VENTANAS.some(([a, b]) => m >= a - 10 && m <= b);
}
let avisoT;
function avisar(texto, ms = 4500) {
  const el = $("aviso"); el.textContent = texto; el.classList.add("visible");
  clearTimeout(avisoT); avisoT = setTimeout(() => el.classList.remove("visible"), ms);
}
function esc(s) { return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }

// ---------- lectura en vivo ----------
async function leer() {
  clearTimeout(temporizador);
  if (!cfg.puente) { errorLectura = "Falta la dirección del puente: ábrela en Ajustes ⚙︎."; pintar(); return; }
  try {
    const r = await fetch(cfg.puente.replace(/\/+$/, "") + "/rt/positions", { cache: "no-store" });
    if (!r.ok) throw new Error(r.status === 403 ? "el puente no acepta este origen (revisa ORIGEN)" : `el puente respondió ${r.status}`);
    motor.procesar(decodificar(await r.arrayBuffer()));
    ultima = Date.now(); errorLectura = null;
  } catch (e) {
    errorLectura = "No pude leer los buses: " + (e.message || e);
  }
  pintar();
  if (document.visibilityState === "visible") temporizador = setTimeout(leer, CADA);
}
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && motor) leer(); });

// ---------- pantalla principal ----------
function alcanzables(v) {
  const m = margenMin(v) * 60;
  return motor.llegadas(v).filter((x) => x.eta - m >= -60).map((x) => ({ ...x, salir: x.eta - m }));
}

function claseSalir(s, v) { return s <= 30 ? "ya" : s <= (+v.aviso || 5) * 60 ? "ya" : "ok"; }
function textoSalir(s) { return s <= 30 ? "Sal ya" : `Sal en ${Math.round(s / 60)} min`; }

function pintar() {
  const est = $("estado");
  if (errorLectura) { est.textContent = errorLectura; est.className = "estado error"; }
  else if (ultima) {
    const n = motor.estado.size;
    est.textContent = `En vivo · ${n} buses de tus rutas · actualizado ${new Date(ultima).toLocaleTimeString("es-CO", { hour: "numeric", minute: "2-digit", second: "2-digit" })}`;
    est.className = "estado";
  }
  const cont = $("viajes");
  if (!cfg.viajes.length) {
    cont.innerHTML = `<div class="tarjeta bienvenida"><h2>Empecemos</h2>
      <p>1. En <b>Ajustes ⚙︎</b> pon la dirección del puente y tu tema de ntfy.</p>
      <p>2. Toca <b>+ Agregar viaje</b>: elige tu estación, las rutas que te sirven y cuánto caminas.</p>
      <p>Verás qué bus alcanzas y a qué hora salir. Para instalarla en el iPhone: Compartir → «Agregar a inicio».</p></div>`;
    return;
  }
  cont.innerHTML = cfg.viajes.map((v, i) => {
    let filas;
    if (!ultima) filas = `<div class="vacio">Buscando buses…</div>`;
    else {
      const ls = alcanzables(v).slice(0, 3);
      filas = ls.length ? ls.map((x) => `
        <div class="fila">
          <span class="ruta">${esc(nombreRuta(x.route))}</span>
          <div><div class="llega">llega ${hora(x.eta)} · en ${Math.max(0, Math.round(x.eta / 60))} min${x.calibrado ? "" : " ≈"}</div>
            <div class="bus">bus ${esc(x.veh)}${x.confirmado ? "" : " · confirmando sentido"}</div></div>
          <span class="salir ${claseSalir(x.salir, v)}">${textoSalir(x.salir)}</span>
        </div>`).join("")
        : `<div class="vacio">Aún no veo un ${esc(v.rutas.map(nombreRuta).join("/"))} que alcances. Sigo buscando.</div>`;
    }
    return `<section class="tarjeta">
      <h2>${esc(v.nombre)}</h2>
      <div class="sub">${esc(v.paradaNombre)} · ${margenMin(v)} min hasta el vagón</div>
      ${filas}
      <div class="acciones">
        <button class="btn" data-accion="alisto" data-i="${i}">Ya me alisto</button>
        <button class="btn2" data-accion="avisame" data-i="${i}">Avísame</button>
        <button class="btn2" data-accion="editar" data-i="${i}" aria-label="Editar">Editar</button>
      </div></section>`;
  }).join("");
  if (salida) pintarSalida();
}

$("viajes").addEventListener("click", (ev) => {
  const b = ev.target.closest("button[data-accion]");
  if (!b) return;
  const v = cfg.viajes[+b.dataset.i];
  if (b.dataset.accion === "editar") abrirViaje(+b.dataset.i);
  else if (b.dataset.accion === "avisame") pedirAviso(v);
  else if (b.dataset.accion === "alisto") abrirSalida(v);
});

// ---------- «Avísame»: pedido al vigilante por el tema de control de ntfy ----------
async function pedirAviso(v) {
  if (!cfg.tema) { avisar("Para avisarte con la app cerrada, pon tu tema de ntfy en Ajustes ⚙︎."); abrirAjustes(); return; }
  const pedido = { cmd: "aviso", nombre: v.nombre, parada: [v.lat, v.lon], rutas: v.rutas,
    margen_min: margenMin(v), aviso_min: +v.aviso || 5, en_min: 0 };
  try {
    const r = await fetch(`${NTFY}/${encodeURIComponent(cfg.tema)}-ctl`, { method: "POST", body: JSON.stringify(pedido) });
    if (!r.ok) throw new Error(r.status);
    avisar(enVentana()
      ? "Listo: te llega una confirmación con el bus y luego «sal en…» y «sal ya», aunque cierres la app."
      : "Pedido enviado, pero el vigilante solo corre lun–vie 5–9 y 15:30–21. Ahora usa «Ya me alisto».", 6500);
  } catch (e) {
    avisar("No pude enviar el pedido a ntfy. Revisa tu conexión.");
  }
}

// ---------- «Ya me alisto»: cuenta regresiva en pantalla ----------
let wakeLock = null;
async function abrirSalida(v) {
  if (!ultima) { avisar("Aún estoy leyendo los buses; prueba en unos segundos."); return; }
  const ls = alcanzables(v);
  if (!ls.length) { avisar("Aún no veo un bus que alcances; te muestro la cuenta apenas aparezca."); }
  salida = { viaje: v, veh: ls[0]?.veh || null, sono: false };
  $("salida").classList.add("visible");
  try { wakeLock = await navigator.wakeLock?.request("screen"); } catch {}
  pintarSalida();
}
function pintarSalida() {
  const v = salida.viaje;
  const ls = alcanzables(v);
  let x = ls.find((q) => q.veh === salida.veh) || ls[0];
  if (x && x.veh !== salida.veh) { salida.veh = x.veh; salida.sono = false; }
  $("salida-titulo").textContent = `${v.nombre} · ${v.paradaNombre}`;
  if (!x) { $("salida-cuenta").textContent = "--:--"; $("salida-detalle").textContent = "Buscando un bus que alcances…"; return; }
  const edad = (Date.now() - ultima) / 1000, s = Math.round(x.salir - edad);
  if (s <= 0) {
    $("salida-cuenta").textContent = "¡Sal ya!";
    if (!salida.sono) { salida.sono = true; pitar(); navigator.vibrate?.([300, 150, 300]); }
  } else {
    $("salida-cuenta").textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }
  $("salida-detalle").textContent = `${nombreRuta(x.route)} · bus ${x.veh} · llega ${hora(x.eta - edad)}`;
}
setInterval(() => { if (salida) pintarSalida(); }, 1000);
$("salida-cerrar").onclick = () => { salida = null; $("salida").classList.remove("visible"); wakeLock?.release?.(); wakeLock = null; };
function pitar() {
  try {
    const ac = new (window.AudioContext || window.webkitAudioContext)();
    [0, 0.35, 0.7].forEach((t0) => {
      const o = ac.createOscillator(), g = ac.createGain();
      o.frequency.value = 880; o.connect(g); g.connect(ac.destination);
      g.gain.setValueAtTime(0.25, ac.currentTime + t0); g.gain.exponentialRampToValueAtTime(0.001, ac.currentTime + t0 + 0.3);
      o.start(ac.currentTime + t0); o.stop(ac.currentTime + t0 + 0.3);
    });
  } catch {}
}

// ---------- formulario de viaje ----------
let porEtiqueta = new Map();
function etiquetaParada(p) { return p.estacion ? p.nombre : `${p.nombre} (paradero ${p.id})`; }
function llenarParadas() {
  porEtiqueta = new Map(red.paradas.map((p) => [etiquetaParada(p), p]));
  $("lista-paradas").innerHTML = [...porEtiqueta.keys()].map((k) => `<option value="${esc(k)}">`).join("");
}
function pintarRutas(p, marcadas = []) {
  const c = $("v-rutas");
  if (!p) { c.innerHTML = `<span class="nota">Elige primero la estación.</span>`; return; }
  c.innerHTML = p.rutas.map((r) => {
    const info = red.rutas[r], hacia = info.hacia || info.largo || "";
    return `<label><input type="checkbox" value="${esc(r)}" ${marcadas.includes(r) ? "checked" : ""}>
      <span><b>${esc(info.nombre)}</b> ${hacia ? "→ " + esc(hacia) : ""}</span></label>`;
  }).join("");
}
$("v-parada").addEventListener("input", () => {
  const p = porEtiqueta.get($("v-parada").value);
  pintarRutas(p);
  if (p && editando === null) $("v-acceso").value = p.estacion ? 2 : 0;
});
function abrirViaje(i = null) {
  editando = i;
  const v = i === null ? { nombre: "", caminata: 8, acceso: 2, colchon: 1, aviso: 5, rutas: [] } : cfg.viajes[i];
  $("titulo-viaje").textContent = i === null ? "Nuevo viaje" : "Editar viaje";
  $("v-nombre").value = v.nombre;
  const p = i === null ? null : red.paradas.find((q) => q.id === v.paradaId);
  $("v-parada").value = p ? etiquetaParada(p) : "";
  pintarRutas(p, v.rutas);
  for (const k of ["caminata", "acceso", "colchon", "aviso"]) $("v-" + k).value = v[k];
  $("v-borrar").style.visibility = i === null ? "hidden" : "visible";
  $("dlg-viaje").showModal();
}
$("btn-nuevo").onclick = () => abrirViaje(null);
$("v-cancelar").onclick = () => $("dlg-viaje").close();
$("v-borrar").onclick = () => {
  if (editando !== null && confirm("¿Borrar este viaje?")) { cfg.viajes.splice(editando, 1); guardarCfg(); $("dlg-viaje").close(); pintar(); }
};
$("form-viaje").addEventListener("submit", (ev) => {
  const p = porEtiqueta.get($("v-parada").value);
  const rutas = [...$("v-rutas").querySelectorAll("input:checked")].map((x) => x.value);
  if (!p) { ev.preventDefault(); avisar("Elige la estación de la lista."); return; }
  if (!rutas.length) { ev.preventDefault(); avisar("Marca al menos una ruta."); return; }
  const v = { nombre: $("v-nombre").value.trim() || "Viaje", paradaId: p.id, paradaNombre: p.nombre, lat: p.lat, lon: p.lon, rutas,
    caminata: +$("v-caminata").value, acceso: +$("v-acceso").value, colchon: +$("v-colchon").value, aviso: +$("v-aviso").value };
  if (editando === null) cfg.viajes.push(v); else cfg.viajes[editando] = v;
  guardarCfg(); pintar();
});

// ---------- ajustes ----------
function abrirAjustes() {
  $("a-puente").value = cfg.puente; $("a-tema").value = cfg.tema;
  $("a-copia").value = JSON.stringify({ viajes: cfg.viajes, tema: cfg.tema, puente: cfg.puente }, (k, v) => (k.startsWith("_") ? undefined : v));
  $("dlg-ajustes").showModal();
}
$("btn-ajustes").onclick = abrirAjustes;
$("form-ajustes").addEventListener("submit", () => {
  cfg.puente = $("a-puente").value.trim().replace(/\/+$/, "");
  cfg.tema = $("a-tema").value.trim();
  guardarCfg(); leer();
});
$("a-restaurar").onclick = () => {
  try {
    const d = JSON.parse($("a-copia").value);
    if (!Array.isArray(d.viajes)) throw 0;
    cfg = { ...cfg, ...d }; guardarCfg(); $("dlg-ajustes").close(); pintar(); leer(); avisar("Copia restaurada.");
  } catch { avisar("Esa copia no es válida."); }
};
$("a-probar").onclick = async () => {
  const tema = $("a-tema").value.trim();
  if (!tema) { avisar("Escribe primero tu tema de ntfy."); return; }
  try {
    const r = await fetch(NTFY, { method: "POST", body: JSON.stringify({ topic: tema, title: "¿Cuándo salgo?: prueba",
      message: "Si ves esto, las notificaciones de la app funcionan.", tags: ["bus"] }) });
    avisar(r.ok ? "Enviada: revisa tu celular." : "ntfy no la aceptó (" + r.status + ").");
  } catch { avisar("No pude conectar con ntfy."); }
};

// ---------- arranque ----------
async function iniciar() {
  try {
    const [r1, r2] = await Promise.all([fetch("datos/red.json"), fetch("datos/calib.json").catch(() => null)]);
    red = await r1.json();
    const calib = r2 && r2.ok ? await r2.json() : {};
    motor = new Motor(red, calib);
    llenarParadas();
  } catch (e) {
    $("estado").textContent = "No pude cargar los datos de la app."; $("estado").className = "estado error"; return;
  }
  pintar();
  leer();
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
}
iniciar();
