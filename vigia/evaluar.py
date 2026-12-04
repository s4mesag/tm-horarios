"""Mide el error de la ETA con los datos registrados (datos/pasos), para una parada y una ruta.

Para cada cruce de tramo de un bus antes de la parada, predice cuánto le falta y lo compara con
la hora real en que cruzó la parada (interpolada entre sus tramos). Dos métodos:
  A) «en vivo» (el del vigilante): mediana de velocidades de los últimos 15 min aguas arriba.
  B) «calibrado»: mediana histórica del tiempo de ese tramo a la parada, misma franja de ±1 h,
     usando SOLO los otros días (para no hacer trampa).

La parada se pasa por línea de comandos: no queda nada personal en el repositorio.
Uso: python vigia/evaluar.py --ruta 14053 --parada 4.65844 -74.06206
"""
import argparse
import csv
import datetime as dt
import glob
import gzip
import json
import os
import statistics
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
import calibracion  # noqa: E402
import recorridos  # noqa: E402

RAIZ = os.path.dirname(AQUI)
BOGOTA = dt.timezone(dt.timedelta(hours=-5))
V_MIN, V_MAX = 8 / 3.6, 30 / 3.6


def cargar(ruta_id):
    """{fecha: {(veh, shape): [(t, tramo_m, v)]}}"""
    dias = {}
    for f in sorted(glob.glob(os.path.join(RAIZ, "datos", "pasos", "*", "*.csv.gz"))):
        fecha = os.path.basename(os.path.dirname(f))
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                if r["route"] != ruta_id:
                    continue
                dias.setdefault(fecha, {}).setdefault((r["veh"], r["shape"]), []).append(
                    (int(r["t"]), int(r["tramo_m"]), float(r["v_ms"])))
    for d in dias.values():
        for k in d:
            d[k].sort()
    return dias


def llegada(seq, s_par):
    """Hora interpolada en que la secuencia cruza s_par (None si no la cruza)."""
    for (t0, s0, _), (t1, s1, _) in zip(seq, seq[1:]):
        if s0 <= s_par <= s1 and s1 > s0 and 0 < t1 - t0 < 900:
            return t0 + (s_par - s0) / (s1 - s0) * (t1 - t0)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ruta", required=True)
    ap.add_argument("--parada", nargs=2, type=float, required=True, metavar=("LAT", "LON"))
    ap.add_argument("--max-km", type=float, default=12)
    args = ap.parse_args()

    with open(os.path.join(RAIZ, "datos", "recorridos.json"), encoding="utf-8") as f:
        red = json.load(f)
    x, y = recorridos.a_xy(*args.parada)
    s_par = {}
    for sid in red["rutas"][args.ruta]["shapes"]:
        s, sep = recorridos.Proyector(red["shapes"][sid]).proyectar(x, y)
        if sep <= 150:
            s_par[sid] = s
    if not s_par:
        sys.exit("La parada no queda sobre ningún recorrido de esa ruta.")
    dias = cargar(args.ruta)

    # Viajes completos: (fecha, sid, seq, t_llegada)
    viajes = []
    for fecha, d in dias.items():
        for (veh, sid), seq in d.items():
            if sid in s_par:
                tl = llegada(seq, s_par[sid])
                if tl:
                    viajes.append((fecha, sid, seq, tl))

    # Tabla histórica: (fecha, sid, tramo, hora) -> [segundos hasta la parada]
    hist = {}
    for fecha, sid, seq, tl in viajes:
        for t, s, _ in seq:
            if s < s_par[sid]:
                h = dt.datetime.fromtimestamp(t, BOGOTA).hour
                hist.setdefault((sid, s), []).append((fecha, h, tl - t))

    # Velocidades por día y recorrido para el método A
    vel = {}
    for fecha, d in dias.items():
        for (veh, sid), seq in d.items():
            for t, s, v in seq:
                vel.setdefault((fecha, sid), []).append((t, s, v))

    cals = {}  # método C: suma de tramos calibrados, dejando fuera el día evaluado
    errores = {"A": {}, "B": {}, "C": {}}
    for fecha, sid, seq, tl in viajes:
        sp = s_par[sid]
        for t, s, _ in seq:
            dist = sp - s
            if not (500 <= dist <= args.max_km * 1000):
                continue
            real = tl - t
            banda = "5-10" if real < 600 else "10-20" if real < 1200 else "20-30" if real < 1800 else "30+"
            if real < 300:
                continue
            vs = [v for (tv, sv, v) in vel.get((fecha, sid), []) if t - 900 <= tv <= t and sp - 8000 <= sv <= sp]
            if vs:
                va = min(V_MAX, max(V_MIN, statistics.median(vs)))
                errores["A"].setdefault(banda, []).append(dist / va - real)
            h = dt.datetime.fromtimestamp(t, BOGOTA).hour
            otros = [x for (f2, h2, x) in hist.get((sid, s), []) if f2 != fecha and abs(h2 - h) <= 1]
            if len(otros) >= 3:
                errores["B"].setdefault(banda, []).append(statistics.median(otros) - real)
            if fecha not in cals:
                cals[fecha] = calibracion.Calibracion.desde_pasos(
                    os.path.join(RAIZ, "datos", "pasos"), rutas={args.ruta}, excluir_fecha=fecha)
            if vs:
                pc, cub = cals[fecha].eta(sid, s, sp, t, va)
                if cub >= 0.8:
                    errores["C"].setdefault(banda, []).append(pc - real)

    print(f"Ruta {args.ruta}: {len(viajes)} pasos completos por la parada en {len(dias)} día(s) con datos.")
    print("Error = predicho − real, en minutos (positivo = el bus llegó antes de lo dicho).")
    for m, nombre in (("A", "en vivo (actual)"), ("B", "calibrado por franja"),
                      ("C", "suma de tramos calibrados (el nuevo)")):
        print(f"\n{nombre}:")
        for banda in ("5-10", "10-20", "20-30", "30+"):
            e = errores[m].get(banda)
            if not e:
                continue
            ab = sorted(abs(x) / 60 for x in e)
            print(f"  llegada en {banda:>5} min: n={len(e):4d}  error típico {statistics.median(ab):4.1f}  "
                  f"9 de cada 10 dentro de {ab[int(0.9 * (len(ab) - 1))]:4.1f}  sesgo {statistics.median(e) / 60:+4.1f}")


if __name__ == "__main__":
    main()
