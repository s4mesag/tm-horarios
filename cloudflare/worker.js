// tm-horarios — Cloudflare Worker (plan gratuito).
//
// 1) Puente: GET /rt/positions | /rt/tripupdates | /rt/alerts → reenvía el feed GTFS-Realtime de
//    TransMilenio con CORS solo para el origen de la app (el navegador no puede leerlo directo).
//    Caché de 15 s en el borde: muchos usuarios no multiplican las consultas a TransMilenio.
// 2) Despertador: Cron Triggers que lanzan el workflow «registro» de GitHub a la hora exacta
//    (los `schedule` de GitHub llegaron con horas de retraso o no llegaron).
//
// Variables (Settings → Variables and Secrets del Worker; nada de esto va en el repositorio):
//   ORIGEN    (texto)   p. ej. https://s4mesag.github.io   — quién puede usar el puente
//   REPO      (texto)   p. ej. s4mesag/tm-horarios
//   GH_TOKEN  (secreto) token «fine-grained» de GitHub, solo este repo, permiso Actions: Read and write

const FEEDS = {
  positions: "https://gtfs.transmilenio.gov.co/positions.pb",
  tripupdates: "https://gtfs.transmilenio.gov.co/tripupdates.pb",
  alerts: "https://gtfs.transmilenio.gov.co/alerts.pb",
};

function cors(env, req) {
  const origen = req.headers.get("Origin") || "";
  const permitido = (env.ORIGEN || "").split(",").map((s) => s.trim()).filter(Boolean);
  const ok = permitido.includes(origen) || origen.startsWith("http://localhost") || origen.startsWith("http://127.0.0.1");
  return ok
    ? { "Access-Control-Allow-Origin": origen, "Access-Control-Allow-Methods": "GET, OPTIONS", "Vary": "Origin" }
    : null;
}

async function puente(req, env, ctx, nombre) {
  const h = cors(env, req);
  if (!h) return new Response("origen no permitido", { status: 403 });
  if (req.method === "OPTIONS") return new Response(null, { headers: h });
  const cache = caches.default;
  const clave = new Request(`https://cache.tm-horarios/${nombre}`);
  let resp = await cache.match(clave);
  if (!resp) {
    const r = await fetch(FEEDS[nombre], { headers: { "User-Agent": "tm-horarios/1.0 (Cloudflare Worker)" } });
    if (!r.ok) return new Response(`TransMilenio respondió ${r.status}`, { status: 502, headers: h });
    resp = new Response(await r.arrayBuffer(), {
      headers: { "Content-Type": "application/x-protobuf", "Cache-Control": "public, max-age=15" },
    });
    ctx.waitUntil(cache.put(clave, resp.clone()));
  }
  const out = new Response(resp.body, resp);
  for (const [k, v] of Object.entries(h)) out.headers.set(k, v);
  out.headers.set("Cache-Control", "no-store");
  return out;
}

async function lanzarRegistro(env) {
  if (!env.GH_TOKEN || !env.REPO) return "faltan GH_TOKEN o REPO";
  const r = await fetch(`https://api.github.com/repos/${env.REPO}/actions/workflows/registro.yml/dispatches`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_TOKEN}`,
      Accept: "application/vnd.github+json",
      "User-Agent": "tm-horarios-worker",
      "X-GitHub-Api-Version": "2022-11-28",
    },
    body: JSON.stringify({ ref: "main" }),
  });
  return r.status === 204 ? "ok" : `GitHub respondió ${r.status}: ${(await r.text()).slice(0, 200)}`;
}

export default {
  async fetch(req, env, ctx) {
    const url = new URL(req.url);
    const m = url.pathname.match(/^\/rt\/(positions|tripupdates|alerts)$/);
    if (m) return puente(req, env, ctx, m[1]);
    if (url.pathname === "/") return new Response("tm-horarios: puente activo", { headers: { "Content-Type": "text/plain; charset=utf-8" } });
    return new Response("no encontrado", { status: 404 });
  },

  // Cron Triggers (UTC; Bogotá = UTC-5). Configurados en wrangler.toml o en el panel:
  //   "35 9 * * 1-5"  → 4:35 (ventana 5:00–9:00)
  //   "20 20 * * 1-5" → 15:20 (ventana 15:30–21:00)
  async scheduled(evento, env, ctx) {
    const res = await lanzarRegistro(env);
    console.log(`registro (${evento.cron}): ${res}`);
  },
};
