"""Registrador para calibrar: en las ventanas de registro, cada ~20 s lee las posiciones en vivo y anota
cuándo cada bus de las rutas de interés cruza cada tramo de 500 m de su recorrido.

Salida (datos públicos, sin nada personal): datos/pasos/AAAA-MM-DD/HHMMSS.csv.gz
columnas: t (epoch s), route, shape, veh, tramo_m, v_ms
"""
import argparse
import csv
import datetime as dt
import gzip
import json
import os
import sys
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
import gtfsrt  # noqa: E402
import recorridos  # noqa: E402

RAIZ = os.path.dirname(AQUI)
BOGOTA = dt.timezone(dt.timedelta(hours=-5))
TRAMO = 500.0          # m
MAX_SEP = 120.0        # m: distancia máxima del bus al recorrido para aceptarlo
MAX_DT = 240           # s: entre dos posiciones del mismo bus
MAX_V = 22.0           # m/s (~80 km/h): por encima, salto de GPS
MAX_EDAD = 600         # s: posiciones más viejas se ignoran (buses "fantasma")
# Ventanas de registro (hora Bogotá, lunes a viernes; el workflow decide los días).
VENTANAS = [((5, 0), (9, 0)), ((15, 30), (21, 0))]
ANTES = 45  # min: se acepta arrancar hasta 45 min antes de la ventana (GitHub a veces arranca tarde o temprano)


def fin_de_corrida(ahora, minutos=None):
    """Hora de terminar: el fin de la ventana actual (o la próxima, si empieza pronto). Si no hay, devuelve `ahora`."""
    if minutos:
        return ahora + dt.timedelta(minutes=minutos)
    hoy = ahora.date()
    for (h0, m0), (h1, m1) in VENTANAS:
        ini = dt.datetime.combine(hoy, dt.time(h0, m0), BOGOTA)
        fin = dt.datetime.combine(hoy, dt.time(h1, m1), BOGOTA)
        if ini - dt.timedelta(minutes=ANTES) <= ahora < fin:
            return min(fin, ahora + dt.timedelta(minutes=345))
    return ahora


def inicio_de_ventana(ahora):
    hoy = ahora.date()
    for (h0, m0), (h1, m1) in VENTANAS:
        ini = dt.datetime.combine(hoy, dt.time(h0, m0), BOGOTA)
        if ini - dt.timedelta(minutes=ANTES) <= ahora < ini:
            return ini
    return ahora


class Registro:
    def __init__(self, red):
        self.red = red
        self.proy = {sid: recorridos.Proyector(sh) for sid, sh in red["shapes"].items()}
        self.prev = {}   # (route, veh, shape) -> (s, t)
        self.filas = []
        self.vistos_ts = {}  # (route, veh) -> último timestamp procesado
        self.estado = {}     # (route, veh) -> {'sid', 's', 't', 'v'}: última posición sobre su recorrido (vigilante)

    def procesar(self, feed):
        ts_feed = feed["ts"] or int(time.time())
        nuevos = 0
        for v in feed["vehiculos"]:
            r = v.get("route_id")
            if r not in self.red["rutas"] or "lat" not in v or not v.get("ts"):
                continue
            veh = v.get("etiqueta") or v.get("vehiculo_id")
            t = int(v["ts"])
            if not veh or ts_feed - t > MAX_EDAD or self.vistos_ts.get((r, veh)) == t:
                continue
            self.vistos_ts[(r, veh)] = t
            x, y = recorridos.a_xy(v["lat"], v["lon"])
            candidatos = []
            s_por_sid = {}
            for sid in self.red["rutas"][r]["shapes"]:
                s, sep = self.proy[sid].proyectar(x, y)
                if sep > MAX_SEP:
                    continue
                s_por_sid[sid] = s
                clave = (r, veh, sid)
                ant = self.prev.get(clave)
                self.prev[clave] = (s, t)
                if ant:
                    ds, dtt = s - ant[0], t - ant[1]
                    if 0 < dtt <= MAX_DT and 0 < ds <= MAX_V * dtt:
                        candidatos.append((sep, sid, ant, s, t))
            if not candidatos:
                e = self.estado.get((r, veh))
                if e and e["sid"] in s_por_sid and abs(s_por_sid[e["sid"]] - e["s"]) <= 40:
                    e.update(t=t, v=0.0)  # detenido (estación, semáforo): sigue en el mismo punto
                continue
            _, sid, (s0, t0), s1, t1 = min(candidatos)  # el recorrido más pegado al bus
            vel = (s1 - s0) / (t1 - t0)
            self.estado[(r, veh)] = {"sid": sid, "s": s1, "t": t1, "v": vel}
            k = int(s0 // TRAMO) + 1
            while k * TRAMO <= s1:
                b = k * TRAMO
                tc = t0 + (b - s0) / (s1 - s0) * (t1 - t0)
                self.filas.append((int(round(tc)), r, sid, veh, int(b), round(vel, 2)))
                nuevos += 1
                k += 1
        return nuevos

    def guardar(self, inicio):
        if not self.filas:
            return None
        carpeta = os.path.join(RAIZ, "datos", "pasos", inicio.strftime("%Y-%m-%d"))
        os.makedirs(carpeta, exist_ok=True)
        ruta = os.path.join(carpeta, inicio.strftime("%H%M%S") + ".csv.gz")
        with gzip.open(ruta, "wt", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["t", "route", "shape", "veh", "tramo_m", "v_ms"])
            w.writerows(sorted(self.filas))
        return ruta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutos", type=float, help="duración fija (pruebas); por defecto, hasta el siguiente turno")
    ap.add_argument("--cada", type=int, default=20, help="segundos entre lecturas")
    ap.add_argument("--feed", default="posiciones", help="URL o archivo .pb (pruebas)")
    ap.add_argument("--gtfs", help="GTFS.zip local (pruebas)")
    args = ap.parse_args()

    with open(os.path.join(AQUI, "rutas.json"), encoding="utf-8") as f:
        rutas = [r["route_id"] for r in json.load(f)["rutas"]]
    cache = os.path.join(RAIZ, "datos", "recorridos.json")
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    if args.gtfs:
        red = recorridos.construir(rutas, args.gtfs)
    else:
        red, renovado = recorridos.cargar_o_construir(rutas, cache)
        print(f"[recorridos] {'actualizados desde GTFS' if renovado else 'desde caché'}: "
              + ", ".join(f"{v['nombre']}({k}):{len(v['shapes'])}" for k, v in red["rutas"].items()))

    inicio = dt.datetime.now(BOGOTA)
    fin = fin_de_corrida(inicio, args.minutos)
    if fin <= inicio:
        print("Fuera del horario de servicio; nada que hacer.")
        return
    if not args.minutos:
        espera = (inicio_de_ventana(inicio) - inicio).total_seconds()
        if espera > 0:
            print(f"Espero {espera / 60:.0f} min al inicio de la ventana")
            time.sleep(espera)
            inicio = dt.datetime.now(BOGOTA)
    print(f"Registro de {inicio:%H:%M} a {fin:%H:%M} (hora Bogotá), cada {args.cada} s")
    reg = Registro(red)
    import vigilante  # aquí para evitar import circular
    vig = vigilante.desde_entorno(reg)
    lecturas = errores = 0
    ultimo_informe = time.time()
    while dt.datetime.now(BOGOTA) < fin:
        t_ini = time.time()
        try:
            feed = gtfsrt.leer(args.feed)
            reg.procesar(feed)
            lecturas += 1
            if vig:
                try:
                    vig.revisar()
                except Exception as e:  # el vigilante nunca frena el registro; sin detalles (log público)
                    print(f"[vigilante] error ({type(e).__name__})")
                    try:
                        vig.diag(f"error {type(e).__name__}")  # al tema de control (privado)
                    except Exception:
                        pass
        except Exception as e:
            errores += 1
            print(f"[error] {type(e).__name__}: {e}")
            if errores > 40 and lecturas == 0:
                print("No se pudo leer el feed en ninguna lectura; termino.")
                break
        if time.time() - ultimo_informe > 1800:
            print(f"{dt.datetime.now(BOGOTA):%H:%M} lecturas={lecturas} errores={errores} pasos={len(reg.filas)}")
            ultimo_informe = time.time()
        if args.feed != "posiciones" and not args.feed.startswith("http"):
            break  # archivo local: una sola lectura
        time.sleep(max(1.0, args.cada - (time.time() - t_ini)))
    ruta = reg.guardar(inicio)
    print(f"Fin: lecturas={lecturas} errores={errores} pasos={len(reg.filas)} -> {ruta}"
          + (f" avisos={vig.av.enviados}" if vig else ""))
    if lecturas == 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
