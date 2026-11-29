"""Recorridos (shapes) de las rutas de interés, leídos del GTFS estático de TransMilenio.

Cada recorrido se guarda en coordenadas planas (metros) para proyectar buses rápido.
El resultado se cachea en datos/recorridos.json (datos públicos de TransMilenio).
"""
import csv
import io
import json
import math
import os
import urllib.request
import zipfile

GTFS_URL = "https://gtfs.transmilenio.gov.co/GTFS.zip"
LAT0, LON0 = 4.65, -74.08  # origen de la proyección local (Bogotá)
KX = 111320.0 * math.cos(math.radians(LAT0))
KY = 110574.0


def a_xy(lat, lon):
    return (lon - LON0) * KX, (lat - LAT0) * KY


def _filas(z, nombre):
    with z.open(nombre) as f:
        yield from csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"))


def construir(rutas, fuente=GTFS_URL):
    """Devuelve {'rutas': {route_id: {'nombre','largo','shapes':[...]}}, 'shapes': {shape_id: {'x','y','s'}}}."""
    if fuente.startswith("http"):
        req = urllib.request.Request(fuente, headers={"User-Agent": "tm-horarios/1.0"})
        with urllib.request.urlopen(req, timeout=180) as r:
            datos = r.read()
        z = zipfile.ZipFile(io.BytesIO(datos))
    else:
        z = zipfile.ZipFile(fuente)
    rutas = set(rutas)
    info = {}
    for r in _filas(z, "routes.txt"):
        if r["route_id"] in rutas:
            info[r["route_id"]] = {"nombre": r.get("route_short_name", ""), "largo": r.get("route_long_name", ""), "shapes": set()}
    for t in _filas(z, "trips.txt"):
        if t["route_id"] in info and t.get("shape_id"):
            info[t["route_id"]]["shapes"].add(t["shape_id"])
    queridos = set().union(*(v["shapes"] for v in info.values())) if info else set()
    pts = {}
    for p in _filas(z, "shapes.txt"):
        if p["shape_id"] in queridos:
            pts.setdefault(p["shape_id"], []).append((int(p["shape_pt_sequence"]), float(p["shape_pt_lat"]), float(p["shape_pt_lon"])))
    shapes = {}
    for sid, lista in pts.items():
        lista.sort()
        xs, ys, ss = [], [], []
        acum = 0.0
        for i, (_, la, lo) in enumerate(lista):
            x, y = a_xy(la, lo)
            if i:
                acum += math.hypot(x - xs[-1], y - ys[-1])
            xs.append(round(x, 1)); ys.append(round(y, 1)); ss.append(round(acum, 1))
        shapes[sid] = {"x": xs, "y": ys, "s": ss}
    for v in info.values():
        v["shapes"] = sorted(s for s in v["shapes"] if s in shapes)
    return {"rutas": info, "shapes": shapes}


def cargar_o_construir(rutas, ruta_cache, max_dias=1):
    """Usa la caché si es reciente y cubre las rutas; si no, la reconstruye. Si falla la descarga, usa la caché vieja."""
    import time
    if os.path.exists(ruta_cache):
        with open(ruta_cache, encoding="utf-8") as f:
            cache = json.load(f)
        fresca = time.time() - os.path.getmtime(ruta_cache) < max_dias * 86400 and set(rutas) <= set(cache["rutas"])
        if fresca:
            return cache, False
    else:
        cache = None
    try:
        nuevo = construir(rutas)
    except Exception as e:  # sin GTFS: seguir con la caché vieja si existe
        if cache:
            print(f"[recorridos] no se pudo descargar el GTFS ({e}); uso la caché anterior")
            return cache, False
        raise
    with open(ruta_cache, "w", encoding="utf-8") as f:
        json.dump(nuevo, f, separators=(",", ":"))
    return nuevo, True


class Proyector:
    """Proyecta un punto sobre un recorrido: distancia recorrida s (m) y separación (m)."""

    def __init__(self, shape):
        self.x, self.y, self.s = shape["x"], shape["y"], shape["s"]
        self.n = len(self.x)

    def proyectar(self, x, y):
        mejor = (1e18, 0.0)
        X, Y, S = self.x, self.y, self.s
        for i in range(self.n - 1):
            ax, ay, bx, by = X[i], Y[i], X[i + 1], Y[i + 1]
            dx, dy = bx - ax, by - ay
            l2 = dx * dx + dy * dy
            t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / l2))
            px, py = ax + t * dx, ay + t * dy
            d2 = (x - px) ** 2 + (y - py) ** 2
            if d2 < mejor[0]:
                mejor = (d2, S[i] + t * (S[i + 1] - S[i]))
        return mejor[1], math.sqrt(mejor[0])
