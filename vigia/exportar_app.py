"""Genera los datos públicos que usa la app web (docs/datos/):

- red.json: rutas de vigia/rutas.json, sus recorridos (en metros, como datos/recorridos.json) y las
  estaciones/paraderos que quedan sobre ellos (nombre, coordenadas, rutas que pasan).
  Necesita el GTFS estático (--gtfs GTFS.zip o lo descarga). Se corre a mano cuando cambian las rutas.
- calib.json: tiempos calibrados por tramo de 500 m y franja de 30 min (de datos/pasos).
  Lo regenera el workflow de registro al final de cada turno (--solo-calib).

Todo es información pública de TransMilenio; nada personal.
"""
import argparse
import csv
import io
import json
import os
import sys
import zipfile

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
import calibracion  # noqa: E402
import recorridos  # noqa: E402

RAIZ = os.path.dirname(AQUI)
SALIDA = os.path.join(RAIZ, "docs", "datos")
SEP_ESTACION = 150.0   # m: estaciones troncales (el recorrido pasa por el centro)
SEP_PARADERO = 60.0    # m: paraderos de calle (a un lado de la vía)


def _filas(z, nombre):
    with z.open(nombre) as f:
        yield from csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"))


def exportar_red(gtfs):
    with open(os.path.join(AQUI, "rutas.json"), encoding="utf-8") as f:
        rutas_cfg = json.load(f)["rutas"]
    ids = [r["route_id"] for r in rutas_cfg]
    red, _ = recorridos.cargar_o_construir(ids, os.path.join(RAIZ, "datos", "recorridos.json"))
    proy = {sid: recorridos.Proyector(sh) for sid, sh in red["shapes"].items()}

    z = zipfile.ZipFile(gtfs) if not gtfs.startswith("http") else None
    if z is None:
        import urllib.request
        req = urllib.request.Request(gtfs, headers={"User-Agent": "tm-horarios/1.0"})
        with urllib.request.urlopen(req, timeout=300) as r:
            z = zipfile.ZipFile(io.BytesIO(r.read()))
    paradas = []
    for p in _filas(z, "stops.txt"):
        if p.get("parent_station"):
            continue  # vagones y accesos: se usa la estación madre
        estacion = p.get("location_type") == "1"
        try:
            lat, lon = float(p["stop_lat"]), float(p["stop_lon"])
        except ValueError:
            continue
        x, y = recorridos.a_xy(lat, lon)
        lim = SEP_ESTACION if estacion else SEP_PARADERO
        pasan = []
        for r in ids:
            for sid in red["rutas"][r]["shapes"]:
                s, sep = proy[sid].proyectar(x, y)
                if sep <= lim:
                    pasan.append(r)
                    break
        if pasan:
            paradas.append({"id": p["stop_id"], "nombre": p["stop_name"].strip(), "lat": round(lat, 6),
                            "lon": round(lon, 6), "estacion": estacion, "rutas": pasan})
    paradas.sort(key=lambda q: (not q["estacion"], q["nombre"]))
    out = {
        "rutas": {r["route_id"]: {"nombre": r["nombre"], "tipo": r.get("tipo", ""), "hacia": r.get("hacia", ""),
                                  "largo": red["rutas"][r["route_id"]].get("largo", ""),
                                  "shapes": red["rutas"][r["route_id"]]["shapes"]} for r in rutas_cfg},
        "shapes": red["shapes"],
        "paradas": paradas,
        "origen": recorridos.LAT0, "origen_lon": recorridos.LON0,
    }
    os.makedirs(SALIDA, exist_ok=True)
    with open(os.path.join(SALIDA, "red.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"red.json: {len(out['rutas'])} rutas, {len(out['shapes'])} recorridos, "
          f"{sum(q['estacion'] for q in paradas)} estaciones y {sum(not q['estacion'] for q in paradas)} paraderos")


def exportar_calib():
    with open(os.path.join(AQUI, "rutas.json"), encoding="utf-8") as f:
        ids = {r["route_id"] for r in json.load(f)["rutas"]}
    cal = calibracion.Calibracion.desde_pasos(os.path.join(RAIZ, "datos", "pasos"), rutas=ids)
    os.makedirs(SALIDA, exist_ok=True)
    tabla = cal.exportar(os.path.join(SALIDA, "calib.json"))
    print(f"calib.json: {sum(len(v) for v in tabla.values())} tramos calibrados en {len(tabla)} recorridos")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gtfs", default=recorridos.GTFS_URL, help="GTFS.zip local o URL")
    ap.add_argument("--solo-calib", action="store_true")
    args = ap.parse_args()
    if not args.solo_calib:
        exportar_red(args.gtfs)
    exportar_calib()


if __name__ == "__main__":
    main()
