// Motor de estimación (mismo método que vigia/registrador.py + vigia/calibracion.py):
// proyecta cada bus sobre el recorrido de su ruta, deduce sentido y velocidad entre lecturas,
// y calcula la ETA a la parada sumando tiempos calibrados por tramo de 500 m (respaldo: velocidad en vivo).

const LAT0 = 4.65, LON0 = -74.08;
const KX = 111320 * Math.cos((LAT0 * Math.PI) / 180), KY = 110574;
export const aXY = (lat, lon) => [(lon - LON0) * KX, (lat - LAT0) * KY];

const MAX_SEP = 120, MAX_DT = 240, MAX_V = 22, MAX_EDAD = 600;
const SEP_PARADA = 150, VIGENCIA = 300, VENTANA_V = 900, AGUAS_ARRIBA = 8000, TRAMO = 500;
const V_MIN = 8 / 3.6, V_MAX = 30 / 3.6, V_DEF = 18 / 3.6;

class Proyector {
  constructor(sh) { this.x = sh.x; this.y = sh.y; this.s = sh.s; }
  proyectar(px, py) {
    let mejor = 1e18, sMejor = 0;
    const X = this.x, Y = this.y, S = this.s;
    for (let i = 0; i < X.length - 1; i++) {
      const ax = X[i], ay = Y[i], dx = X[i + 1] - ax, dy = Y[i + 1] - ay;
      const l2 = dx * dx + dy * dy;
      const t = l2 === 0 ? 0 : Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / l2));
      const qx = ax + t * dx - px, qy = ay + t * dy - py, d2 = qx * qx + qy * qy;
      if (d2 < mejor) { mejor = d2; sMejor = S[i] + t * (S[i + 1] - S[i]); }
    }
    return [sMejor, Math.sqrt(mejor)];
  }
}

const mediana = (xs) => {
  if (!xs.length) return null;
  const a = [...xs].sort((p, q) => p - q), m = a.length >> 1;
  return a.length % 2 ? a[m] : (a[m - 1] + a[m]) / 2;
};

function horaBogota(t) {
  const d = new Date((t - 5 * 3600) * 1000);
  return d.getUTCHours() + d.getUTCMinutes() / 60;
}

export class Motor {
  constructor(red, calib) {
    this.red = red;
    this.calib = calib || {};
    this.proy = {};
    for (const [sid, sh] of Object.entries(red.shapes)) this.proy[sid] = new Proyector(sh);
    this.prev = new Map();     // route|veh|sid -> [s, t]
    this.estado = new Map();   // route|veh -> {route, veh, sid, s, t, v, confirmado}
    this.vistoTs = new Map();
    this.muestras = new Map(); // sid -> [[t, s, v]]
    this.feedTs = 0;
  }

  procesar(feed) {
    const tsFeed = feed.ts || Date.now() / 1000;
    this.feedTs = tsFeed;
    for (const v of feed.vehiculos) {
      const ruta = this.red.rutas[v.route];
      if (!ruta || v.lat == null || !v.ts) continue;
      const veh = v.label || v.id;
      const t = v.ts, clave = v.route + "|" + veh;
      if (!veh || tsFeed - t > MAX_EDAD || this.vistoTs.get(clave) === t) continue;
      this.vistoTs.set(clave, t);
      const [x, y] = aXY(v.lat, v.lon);
      const cands = [], sPorSid = {};
      for (const sid of ruta.shapes) {
        const [s, sep] = this.proy[sid].proyectar(x, y);
        if (sep > MAX_SEP) continue;
        sPorSid[sid] = [s, sep];
        const k = clave + "|" + sid, ant = this.prev.get(k);
        this.prev.set(k, [s, t]);
        if (ant) {
          const ds = s - ant[0], dt = t - ant[1];
          if (dt > 0 && dt <= MAX_DT && ds > 0 && ds <= MAX_V * dt) cands.push([sep, sid, ds / dt, s]);
        }
      }
      const e = this.estado.get(clave);
      if (cands.length) {
        cands.sort((a, b) => a[0] - b[0]);
        const [, sid, vel, s] = cands[0];
        this.estado.set(clave, { route: v.route, veh, sid, s, t, v: vel, confirmado: true });
        const m = this.muestras.get(sid) || [];
        m.push([t, s, vel]);
        this.muestras.set(sid, m);
      } else if (e && sPorSid[e.sid] && Math.abs(sPorSid[e.sid][0] - e.s) <= 40) {
        e.t = t; e.v = 0;  // detenido en el mismo punto
      } else if (!e && ruta.shapes.length === 1 && sPorSid[ruta.shapes[0]]) {
        // Rutas de un solo recorrido y sentido: se muestran desde la primera lectura (sin confirmar movimiento).
        const sid = ruta.shapes[0];
        this.estado.set(clave, { route: v.route, veh, sid, s: sPorSid[sid][0], t, v: 0, confirmado: false });
      }
    }
    for (const [sid, m] of this.muestras) this.muestras.set(sid, m.filter((q) => tsFeed - q[0] <= VENTANA_V));
  }

  sParada(lat, lon, rutas) {
    const [x, y] = aXY(lat, lon), sp = {};
    for (const r of rutas) for (const sid of this.red.rutas[r]?.shapes || []) {
      const [s, sep] = this.proy[sid].proyectar(x, y);
      if (sep <= SEP_PARADA) sp[sid] = s;
    }
    return sp;
  }

  velocidad(sid, sPar) {
    const vs = (this.muestras.get(sid) || []).filter(([, s]) => s >= sPar - AGUAS_ARRIBA && s <= sPar).map((q) => q[2]);
    return Math.min(V_MAX, Math.max(V_MIN, mediana(vs) ?? V_DEF));
  }

  tramo(sid, k, hora) {
    const filas = this.calib[sid]?.[String(k)];
    if (!filas) return null;
    const h = Math.round(hora * 2) / 2;
    const f = filas.find((q) => q[0] === h);
    return f ? f[1] : null;
  }

  eta(sid, sBus, sPar, t, vResp) {
    let total = 0, cubierto = 0, reloj = t;
    for (let k = Math.floor(sBus / TRAMO) * TRAMO; k < sPar; k += TRAMO) {
      const ini = Math.max(k, sBus), fin = Math.min(k + TRAMO, sPar);
      const seg = this.tramo(sid, k, horaBogota(reloj));
      const dt = seg == null ? (fin - ini) / vResp : (seg * (fin - ini)) / TRAMO;
      if (seg != null) cubierto += fin - ini;
      total += dt; reloj += dt;
    }
    return [total, sPar > sBus ? cubierto / (sPar - sBus) : 1];
  }

  /** Llegadas a la parada de un viaje: [{eta (s desde ahora), route, veh, sid, confirmado, calibrado}] */
  llegadas(viaje, ahora = Date.now() / 1000) {
    if (!viaje._sp) viaje._sp = this.sParada(viaje.lat, viaje.lon, viaje.rutas);
    const sp = viaje._sp, out = [];
    for (const e of this.estado.values()) {
      if (!viaje.rutas.includes(e.route) || !(e.sid in sp) || ahora - e.t > VIGENCIA) continue;
      const d = sp[e.sid] - e.s;
      if (d < 0) continue;
      const [seg, cub] = this.eta(e.sid, e.s, sp[e.sid], e.t, this.velocidad(e.sid, sp[e.sid]));
      out.push({ eta: seg - (ahora - e.t), route: e.route, veh: e.veh, sid: e.sid, confirmado: e.confirmado, calibrado: cub >= 0.8, dist: d });
    }
    return out.sort((a, b) => a.eta - b.eta);
  }
}
