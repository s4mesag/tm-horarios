"""Vigilante: estima cuándo llega cada bus a la parada de un viaje y avisa por ntfy cuándo salir.

Los viajes son personales y NO van en el repositorio: se leen de la variable de entorno VIAJES
(GitHub Secret) o de un archivo local (--viajes, ignorado por git). El tema de ntfy viene de NTFY_TEMA.
Los registros de GitHub Actions son públicos: por eso aquí solo se imprimen conteos, salvo con --ver.

Formato de VIAJES (JSON; lista o {"viajes": [...]}):
  {"nombre": "ida", "dias": [1,2,3,4,5], "desde": "HH:MM", "hasta": "HH:MM",
   "parada": [lat, lon], "rutas": ["14053", "14054"],
   "caminata_min": 7, "acceso_min": 2, "colchon_min": 1, "aviso_min": 5,
   "max_avisos": 3, "sal_ya": true}
dias: 1 = lunes … 7 = domingo. desde/hasta: ventana en la que interesa salir (hora Bogotá).
"""
import argparse
import datetime as dt
import json
import os
import statistics
import sys
import time
import urllib.request

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
import gtfsrt  # noqa: E402
import recorridos  # noqa: E402
import registrador  # noqa: E402

BOGOTA = registrador.BOGOTA
MAX_SEP_PARADA = 150.0          # m: la parada debe quedar sobre el recorrido
V_MIN, V_MAX, V_DEF = 8 / 3.6, 30 / 3.6, 18 / 3.6   # m/s
AGUAS_ARRIBA = 8000.0           # m antes de la parada para la velocidad mediana
VIGENCIA = 300                  # s: un bus sin posición nueva en 5 min se descarta
VENTANA_V = 900                 # s: muestras de velocidad de los últimos 15 min (estable aunque haya pocos buses)


def _hm(txt):
    h, m = txt.split(":")
    return int(h) * 60 + int(m)


class ViajeInvalido(ValueError):
    pass


def cargar_viajes(texto):
    """Valida y normaliza los viajes. Los errores nombran campos, nunca valores (los registros son públicos)."""
    datos = json.loads(texto)
    lista = datos.get("viajes", []) if isinstance(datos, dict) else datos
    viajes = []
    for i, v in enumerate(lista, 1):
        for campo in ("parada", "rutas"):
            if campo not in v:
                raise ViajeInvalido(f"viaje {i}: falta '{campo}'")
        lat, lon = map(float, v["parada"])
        viajes.append({
            "nombre": str(v.get("nombre", f"viaje {i}")),
            "dias": set(int(d) for d in v.get("dias", [1, 2, 3, 4, 5])),
            "desde": _hm(v.get("desde", "00:00")),
            "hasta": _hm(v.get("hasta", "23:59")),
            "parada": (lat, lon),
            "rutas": [str(r) for r in v["rutas"]],
            "margen": 60 * (float(v.get("caminata_min", 5)) + float(v.get("acceso_min", 2)) + float(v.get("colchon_min", 1))),
            "aviso": 60 * float(v.get("aviso_min", 5)),
            "max_avisos": int(v.get("max_avisos", 3)),
            "sal_ya": bool(v.get("sal_ya", True)),
        })
    return viajes


class Avisador:
    """Publica en ntfy (formato JSON, admite tildes). Sin tema o con simular=True, solo imprime."""

    def __init__(self, tema=None, servidor="https://ntfy.sh", simular=False):
        self.tema, self.servidor, self.simular = tema, servidor.rstrip("/"), simular
        self.enviados = 0

    def enviar(self, titulo, mensaje, prioridad=3):
        if self.simular or not self.tema:
            print(f"[aviso simulado] {titulo} | {mensaje}")
            return True
        cuerpo = json.dumps({"topic": self.tema, "title": titulo, "message": mensaje,
                             "priority": prioridad, "tags": ["bus"]}).encode()
        req = urllib.request.Request(self.servidor, data=cuerpo, method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": "tm-horarios/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=10):
                pass
        except Exception as e:  # sin detalles: la URL lleva el tema
            print(f"[ntfy] no se pudo enviar ({type(e).__name__})")
            return False
        self.enviados += 1
        return True


class Vigilante:
    def __init__(self, registro, viajes, avisador, todos=False, ver=False):
        self.reg, self.viajes, self.av, self.todos, self.ver = registro, viajes, avisador, todos, ver
        self.avisados = {}   # (viaje, fecha, veh) -> "aviso" | "ya"
        self.cuenta = {}     # (viaje, fecha) -> avisos enviados
        self.s_parada = []   # por viaje: {shape: s de la parada}
        self.muestras = {}   # shape -> [(t, s, v)] de buses en movimiento
        self._visto = {}     # (route, veh) -> t de la última muestra tomada
        red = registro.red
        for v in viajes:
            x, y = recorridos.a_xy(*v["parada"])
            sp = {}
            for r in v["rutas"]:
                for sid in red["rutas"].get(r, {}).get("shapes", []):
                    s, sep = registro.proy[sid].proyectar(x, y)
                    if sep <= MAX_SEP_PARADA:
                        sp[sid] = s
            self.s_parada.append(sp)
        faltan = sum(1 for v in viajes for r in v["rutas"] if r not in red["rutas"])
        sin_parada = sum(1 for sp in self.s_parada if not sp)
        print(f"[vigilante] {len(viajes)} viaje(s); rutas fuera de rutas.json: {faltan}; "
              f"viajes cuya parada no queda sobre ninguna ruta: {sin_parada}")

    def activo(self, v, ahora):
        if self.todos:
            return True
        m = ahora.hour * 60 + ahora.minute
        return ahora.isoweekday() in v["dias"] and v["desde"] <= m <= v["hasta"]

    def _acumular(self, t):
        for k, e in self.reg.estado.items():
            if e["v"] > 0 and self._visto.get(k) != e["t"]:
                self._visto[k] = e["t"]
                self.muestras.setdefault(e["sid"], []).append((e["t"], e["s"], e["v"]))
        for sid, lst in self.muestras.items():
            self.muestras[sid] = [m for m in lst if t - m[0] <= VENTANA_V]

    def velocidad(self, sid, s_par, t):
        """Mediana de buses en movimiento aguas arriba de la parada, mismo recorrido, últimos 15 min (8–30 km/h)."""
        vs = [v for _, s, v in self.muestras.get(sid, []) if s_par - AGUAS_ARRIBA <= s <= s_par]
        v = statistics.median(vs) if vs else V_DEF
        return min(V_MAX, max(V_MIN, v))

    def llegadas(self, i, t):
        """[(eta_s, route_id, veh)] de los buses que aún no pasan por la parada, ordenadas."""
        v, sp = self.viajes[i], self.s_parada[i]
        vel = {sid: self.velocidad(sid, s, t) for sid, s in sp.items()}
        out = []
        for (r, veh), e in self.reg.estado.items():
            if r not in v["rutas"] or e["sid"] not in sp or t - e["t"] > VIGENCIA:
                continue
            d = sp[e["sid"]] - e["s"]
            if d < 0:
                continue
            out.append((d / vel[e["sid"]] - (t - e["t"]), r, veh))
        out.sort()
        return out

    def revisar(self, t=None):
        t = t or time.time()
        ahora = dt.datetime.fromtimestamp(t, BOGOTA)
        self._acumular(t)
        for i, v in enumerate(self.viajes):
            if not self.activo(v, ahora):
                continue
            lleg = [x for x in self.llegadas(i, t) if x[0] - v["margen"] >= -60]  # los que aún se alcanzan
            if self.ver:
                print(f"{ahora:%H:%M:%S} {v['nombre']}: " + ", ".join(
                    f"{self._ruta(r)} {eta / 60:.1f} min (salir {(eta - v['margen']) / 60:+.1f})" for eta, r, _ in lleg[:4]))
            if not lleg:
                continue
            eta, r, veh = lleg[0]
            salir = eta - v["margen"]
            clave = (i, ahora.date(), veh)
            hecho = self.avisados.get(clave)
            n = self.cuenta.get((i, ahora.date()), 0)
            if hecho is None and salir <= v["aviso"] and n < v["max_avisos"]:
                tipo = "ya" if salir <= 30 else "aviso"
            elif hecho == "aviso" and v["sal_ya"] and salir <= 30:
                tipo = "ya"
            else:
                continue
            titulo = f"{v['nombre']}: sal ya" if tipo == "ya" else f"{v['nombre']}: sal en {max(1, round(salir / 60))} min"
            llega = ahora + dt.timedelta(seconds=eta)
            msg = f"{self._ruta(r)} llega a la parada ~{llega:%H:%M} (en {round(eta / 60)} min)."
            if len(lleg) > 1:
                eta2, r2, _ = lleg[1]
                msg += f" Siguiente: {self._ruta(r2)} ~{ahora + dt.timedelta(seconds=eta2):%H:%M}."
            if self.av.enviar(titulo, msg, prioridad=4 if tipo == "ya" else 3):
                if hecho is None:
                    self.cuenta[(i, ahora.date())] = n + 1
                self.avisados[clave] = tipo

    def _ruta(self, r):
        return self.reg.red["rutas"].get(r, {}).get("nombre") or r


def desde_entorno(registro, todos=False, ver=False, archivo=None, simular=False):
    """Crea el vigilante con VIAJES/NTFY_TEMA (o un archivo local). Devuelve None si no hay viajes o son inválidos."""
    try:
        if archivo:
            with open(archivo, encoding="utf-8") as f:
                texto = f.read()
        else:
            texto = os.environ.get("VIAJES", "").strip()
        if not texto:
            print("[vigilante] sin viajes configurados (VIAJES vacío)")
            return None
        viajes = cargar_viajes(texto)
    except (ValueError, TypeError, KeyError, OSError) as e:
        # Solo los mensajes propios: los de float()/json pueden citar el contenido del secret.
        print(f"[vigilante] viajes inválidos ({type(e).__name__}{': ' + str(e) if isinstance(e, ViajeInvalido) else ''})")
        return None
    tema = os.environ.get("NTFY_TEMA", "").strip()
    if not tema and not simular:
        print("[vigilante] sin NTFY_TEMA: los avisos solo se imprimen")
    av = Avisador(tema, os.environ.get("NTFY_SERVIDOR", "").strip() or "https://ntfy.sh", simular)
    return Vigilante(registro, viajes, av, todos=todos, ver=ver)


def main():
    ap = argparse.ArgumentParser(description="Vigilante con avisos por ntfy (corrida a mano).")
    ap.add_argument("--minutos", type=float, default=60)
    ap.add_argument("--cada", type=int, default=20, help="segundos entre lecturas")
    ap.add_argument("--viajes", help="archivo JSON local (si no, variable VIAJES)")
    ap.add_argument("--todos", action="store_true", help="vigilar todos los viajes sin mirar día ni horario")
    ap.add_argument("--simular", action="store_true", help="no enviar a ntfy, solo imprimir")
    ap.add_argument("--ver", action="store_true", help="mostrar llegadas estimadas (solo uso local: revela el viaje)")
    ap.add_argument("--probar-aviso", action="store_true", help="enviar un aviso de prueba y salir")
    args = ap.parse_args()

    if args.probar_aviso:
        tema = os.environ.get("NTFY_TEMA", "").strip()
        if not tema and not args.simular:
            print("[prueba] falta NTFY_TEMA: no se envió nada")  # que la corrida falle y se note
            sys.exit(1)
        try:
            n = len(cargar_viajes(os.environ.get("VIAJES", "").strip() or "[]"))
            estado = f"Viajes leídos: {n}." if n else "Ojo: el secreto VIAJES está vacío."
            print(f"[prueba] VIAJES: {'bien' if n else 'vacío'}")
        except Exception as e:
            estado = "Ojo: el secreto VIAJES tiene un error de formato."
            print(f"[prueba] VIAJES inválido ({type(e).__name__})")
        av = Avisador(tema, os.environ.get("NTFY_SERVIDOR", "").strip() or "https://ntfy.sh", args.simular)
        ok = av.enviar("tm-horarios: prueba", "Si ves esto, los avisos funcionan. " + estado)
        sys.exit(0 if ok else 1)

    with open(os.path.join(AQUI, "rutas.json"), encoding="utf-8") as f:
        rutas = [r["route_id"] for r in json.load(f)["rutas"]]
    red, _ = recorridos.cargar_o_construir(rutas, os.path.join(registrador.RAIZ, "datos", "recorridos.json"))
    reg = registrador.Registro(red)
    vig = desde_entorno(reg, todos=args.todos, ver=args.ver, archivo=args.viajes, simular=args.simular)
    if not vig:
        sys.exit(1)
    fin = time.time() + args.minutos * 60
    lecturas = errores = 0
    while time.time() < fin:
        t0 = time.time()
        try:
            reg.procesar(gtfsrt.leer("posiciones"))
            lecturas += 1
            vig.revisar()
        except Exception as e:
            errores += 1
            print(f"[error] {type(e).__name__}")
            if errores > 40 and lecturas == 0:
                break
        time.sleep(max(1.0, args.cada - (time.time() - t0)))
    print(f"Fin: lecturas={lecturas} errores={errores} avisos={vig.av.enviados}")


if __name__ == "__main__":
    main()
