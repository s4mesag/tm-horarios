"""Decodificador mínimo de GTFS-Realtime (protobuf) sin dependencias.

Solo lee los campos que usa este proyecto: posiciones de vehículos y
actualizaciones de viaje (llegadas por parada). Basado en el esquema oficial
gtfs-realtime.proto (números de campo estables desde la versión 1.0).
"""
import struct
import urllib.request

FEEDS = {
    "posiciones": "https://gtfs.transmilenio.gov.co/positions.pb",
    "viajes": "https://gtfs.transmilenio.gov.co/tripupdates.pb",
    "alertas": "https://gtfs.transmilenio.gov.co/alerts.pb",
}


def _varint(buf, i):
    shift = res = 0
    while True:
        b = buf[i]
        i += 1
        res |= (b & 0x7F) << shift
        if b < 0x80:
            return res, i
        shift += 7


def _campos(buf):
    """Itera (numero_campo, tipo, valor) de un mensaje protobuf."""
    i, n = 0, len(buf)
    while i < n:
        clave, i = _varint(buf, i)
        num, tipo = clave >> 3, clave & 7
        if tipo == 0:
            v, i = _varint(buf, i)
        elif tipo == 1:
            v = buf[i:i + 8]
            i += 8
        elif tipo == 2:
            ln, i = _varint(buf, i)
            v = buf[i:i + ln]
            i += ln
        elif tipo == 5:
            v = buf[i:i + 4]
            i += 4
        else:  # grupos (obsoletos): no deberían aparecer
            raise ValueError(f"tipo protobuf no soportado: {tipo}")
        yield num, tipo, v


def _int64(v):
    return v - (1 << 64) if v >= (1 << 63) else v


def _f32(b):
    return struct.unpack("<f", b)[0]


def _txt(b):
    return bytes(b).decode("utf-8", "replace")


def _trip(buf):
    t = {}
    for num, _, v in _campos(buf):
        if num == 1:
            t["trip_id"] = _txt(v)
        elif num == 2:
            t["start_time"] = _txt(v)
        elif num == 3:
            t["start_date"] = _txt(v)
        elif num == 4:
            t["schedule_relationship"] = v
        elif num == 5:
            t["route_id"] = _txt(v)
        elif num == 6:
            t["direction_id"] = v
    return t


def _vehiculo_desc(buf):
    d = {}
    for num, _, v in _campos(buf):
        if num == 1:
            d["id"] = _txt(v)
        elif num == 2:
            d["label"] = _txt(v)
        elif num == 3:
            d["placa"] = _txt(v)
    return d


def _posicion(buf):
    p = {}
    for num, tipo, v in _campos(buf):
        if num == 1 and tipo == 5:
            p["lat"] = _f32(v)
        elif num == 2 and tipo == 5:
            p["lon"] = _f32(v)
        elif num == 3 and tipo == 5:
            p["rumbo"] = _f32(v)
        elif num == 5 and tipo == 5:
            p["velocidad"] = _f32(v)
    return p


def _vehicle_position(buf):
    out = {}
    for num, _, v in _campos(buf):
        if num == 1:
            out.update(_trip(v))
        elif num == 2:
            out.update(_posicion(v))
        elif num == 3:
            out["stop_sequence"] = v
        elif num == 4:
            out["estado"] = v
        elif num == 5:
            out["ts"] = v
        elif num == 7:
            out["stop_id"] = _txt(v)
        elif num == 8:
            d = _vehiculo_desc(v)
            out["vehiculo_id"] = d.get("id")
            out["etiqueta"] = d.get("label")
            out["placa"] = d.get("placa")
    return out


def _evento(buf):
    e = {}
    for num, _, v in _campos(buf):
        if num == 1:
            e["delay"] = _int64(v)
        elif num == 2:
            e["time"] = _int64(v)
    return e


def _stu(buf):
    s = {}
    for num, _, v in _campos(buf):
        if num == 1:
            s["stop_sequence"] = v
        elif num == 2:
            s["llegada"] = _evento(v)
        elif num == 3:
            s["salida"] = _evento(v)
        elif num == 4:
            s["stop_id"] = _txt(v)
        elif num == 5:
            s["schedule_relationship"] = v
    return s


def _trip_update(buf):
    out = {"paradas": []}
    for num, _, v in _campos(buf):
        if num == 1:
            out.update(_trip(v))
        elif num == 2:
            out["paradas"].append(_stu(v))
        elif num == 3:
            d = _vehiculo_desc(v)
            out["vehiculo_id"] = d.get("id")
            out["placa"] = d.get("placa")
        elif num == 4:
            out["ts"] = v
        elif num == 5:
            out["delay"] = _int64(v)
    return out


def decodificar(buf):
    """Devuelve {'ts': int, 'vehiculos': [...], 'viajes': [...]}."""
    feed = {"ts": None, "vehiculos": [], "viajes": []}
    for num, _, v in _campos(buf):
        if num == 1:
            for n2, _, v2 in _campos(v):
                if n2 == 3:
                    feed["ts"] = v2
        elif num == 2:
            for n2, _, v2 in _campos(v):
                if n2 == 3:
                    feed["viajes"].append(_trip_update(v2))
                elif n2 == 4:
                    feed["vehiculos"].append(_vehicle_position(v2))
    return feed


def descargar(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "tm-horarios/1.0 (+github.com/s4mesag/tm-horarios)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def leer(nombre_o_url, timeout=20):
    """Descarga y decodifica un feed por nombre ('posiciones', 'viajes') o URL.
    También acepta una ruta local a un .pb (útil para pruebas)."""
    fuente = FEEDS.get(nombre_o_url, nombre_o_url)
    if fuente.startswith("http"):
        return decodificar(descargar(fuente, timeout))
    with open(fuente, "rb") as f:
        return decodificar(f.read())
