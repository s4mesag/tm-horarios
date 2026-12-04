"""Tiempos calibrados por tramo de 500 m a partir de datos/pasos.

Para cada recorrido (shape) y tramo, guarda cuánto tardaron los buses en recorrer los 500 m
siguientes, con la hora del día. La ETA de un bus hasta una parada es la suma de las medianas
de los tramos que le faltan, en la franja de ±1 h de la hora en que va a pasar por cada tramo.

Medido con 6 días (evaluar.py, dic-2026): error típico < 1 min para buses a 5–20 min,
frente a 1,4–4,2 min del método «en vivo» (que sobreestima la velocidad porque ignora las paradas).
"""
import csv
import datetime as dt
import glob
import gzip
import json
import os
import statistics

BOGOTA = dt.timezone(dt.timedelta(hours=-5))
TRAMO = 500
MIN_MUESTRAS = 3
FRANJA_H = 1


class Calibracion:
    def __init__(self, muestras=None):
        # (shape, tramo_ini) -> [(fecha, hora, segundos, dia_semana)]
        self.m = muestras or {}

    @classmethod
    def desde_pasos(cls, carpeta, rutas=None, excluir_fecha=None, max_dias=60):
        m = {}
        archivos = sorted(glob.glob(os.path.join(carpeta, "*", "*.csv.gz")))
        fechas = sorted({os.path.basename(os.path.dirname(f)) for f in archivos})[-max_dias:]
        for f in archivos:
            fecha = os.path.basename(os.path.dirname(f))
            if fecha not in fechas or fecha == excluir_fecha:
                continue
            seqs = {}
            with gzip.open(f, "rt", encoding="utf-8") as fh:
                for r in csv.DictReader(fh):
                    if rutas and r["route"] not in rutas:
                        continue
                    seqs.setdefault((r["veh"], r["shape"]), []).append((int(r["t"]), int(r["tramo_m"])))
            for (_, sid), seq in seqs.items():
                seq.sort()
                for (t0, s0), (t1, s1) in zip(seq, seq[1:]):
                    if s1 - s0 == TRAMO and 0 < t1 - t0 < 900:
                        d = dt.datetime.fromtimestamp(t0, BOGOTA)
                        m.setdefault((sid, s0), []).append((fecha, d.hour + d.minute / 60, t1 - t0, d.isoweekday()))
        return cls(m)

    def tramo(self, sid, s0, hora, excluir_fecha=None):
        """Mediana de segundos para recorrer el tramo que empieza en s0, cerca de `hora` (decimal)."""
        lst = self.m.get((sid, s0))
        if not lst:
            return None
        xs = [x for (f, h, x, _) in lst if abs(h - hora) <= FRANJA_H and f != excluir_fecha]
        if len(xs) < MIN_MUESTRAS:
            return None
        return statistics.median(xs)

    def eta(self, sid, s_bus, s_par, t, v_respaldo, excluir_fecha=None):
        """Segundos que le faltan al bus (en s_bus) para llegar a s_par. Usa v_respaldo (m/s) donde no hay datos.
        Devuelve (segundos, fracción del camino cubierta por datos calibrados)."""
        if s_par <= s_bus:
            return 0.0, 1.0
        total = cubierto = 0.0
        reloj = t
        k = int(s_bus // TRAMO) * TRAMO
        while k < s_par:
            ini, fin = max(k, s_bus), min(k + TRAMO, s_par)
            frac = (fin - ini) / TRAMO
            d = dt.datetime.fromtimestamp(reloj, BOGOTA)
            seg = self.tramo(sid, k, d.hour + d.minute / 60, excluir_fecha)
            if seg is None:
                seg_t = (fin - ini) / v_respaldo
            else:
                seg_t = seg * frac
                cubierto += fin - ini
            total += seg_t
            reloj += seg_t
            k += TRAMO
        return total, cubierto / (s_par - s_bus)

    def exportar(self, ruta, sids=None):
        """Tabla compacta para la app: {shape: {tramo: [[hora, mediana_s], ...]}} por franjas de 30 min."""
        out = {}
        for (sid, s0), lst in self.m.items():
            if sids and sid not in sids:
                continue
            filas = []
            for media_h in range(0, 48):
                h = media_h / 2
                xs = [x for (_, hh, x, _) in lst if abs(hh - h) <= FRANJA_H]
                if len(xs) >= MIN_MUESTRAS:
                    filas.append([h, round(statistics.median(xs))])
            if filas:
                out.setdefault(sid, {})[str(s0)] = filas
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(out, f, separators=(",", ":"))
        return out
