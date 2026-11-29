"""Registrador continuo para calibrar: cada ~30 s lee las posiciones en vivo y anota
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
# Turnos del día (hora local). Cada corrida termina antes del siguiente turno.
TURNOS = [(4, 50), (10, 20), (15, 50), (21, 20)]
FIN_DIA = (23, 40)


def fin_de_corrida(ahora, minutos=None):
    if minutos:
        return ahora + dt.timedelta(minutes=minutos)
    if ahora.time() < dt.time(4, 0):
        return ahora  # antes del servicio
    hoy = ahora.date()
    marcas = [dt.datetime.combine(hoy, dt.time(h, m), BOGOTA) for h, m in TURNOS[1:] + [FIN_DIA]]
    for m in marcas:
        if m - dt.timedelta(minutes=10) > ahora:
            return min(m - dt.timedelta(minutes=3), ahora + dt.timedelta(minutes=345))
    return ahora  # fuera de servicio


class Registro:
    def __init__(self, red):
        self.red = red
        self.proy = {sid: recorridos.Proyector(sh) for sid, sh in red["shapes"].items()}
        self.prev = {}   # (route, veh, shape) -> (s, t)
        self.filas = []
        self.vistos_ts = {}  # (route, veh) -> último timestamp procesado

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
            for sid in self.red["rutas"][r]["shapes"]:
                s, sep = self.proy[sid].proyectar(x, y)
                if sep > MAX_SEP:
                    continue
                clave = (r, veh, sid)
                ant = self.prev.get(clave)
                self.prev[clave] = (s, t)
                if ant:
                    ds, dtt = s - ant[0], t - ant[1]
                    if 0 < dtt <= MAX_DT and 0 < ds <= MAX_V * dtt:
                        candidatos.append((sep, sid, ant, s, t))
            if not candidatos:
                continue
            _, sid, (s0, t0), s1, t1 = min(candidatos)  # el recorrido más pegado al bus
            vel = (s1 - s0) / (t1 - t0)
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
    ap.add_argument("--cada", type=int, default=30, help="segundos entre lecturas")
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
    print(f"Registro de {inicio:%H:%M} a {fin:%H:%M} (hora Bogotá), cada {args.cada} s")
    reg = Registro(red)
    lecturas = errores = 0
    ultimo_informe = time.time()
    while dt.datetime.now(BOGOTA) < fin:
        t_ini = time.time()
        try:
            feed = gtfsrt.leer(args.feed)
            reg.procesar(feed)
            lecturas += 1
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
    print(f"Fin: lecturas={lecturas} errores={errores} pasos={len(reg.filas)} -> {ruta}")
    if lecturas == 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
