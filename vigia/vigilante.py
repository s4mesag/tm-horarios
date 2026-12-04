"""Vigilante: estima cuándo llega cada bus a la parada de un viaje y avisa por ntfy cuándo salir.

Los viajes son personales y NO van en el repositorio: se leen de la variable de entorno VIAJES
(GitHub Secret) o de un archivo local (--viajes, ignorado por git). El tema de ntfy viene de NTFY_TEMA.
Los registros de GitHub Actions son públicos: por eso aquí solo se imprimen conteos, salvo con --ver.

Formato de VIAJES (JSON; lista o {"viajes": [...]}):
  {"nombre": "ida", "dias": [1,2,3,4,5], "desde": "HH:MM", "hasta": "HH:MM",
   "parada": [lat, lon], "rutas": ["14053", "14054"],
   "caminata_min": 7, "acceso_min": 2, "colchon_min": 1, "aviso_min": 5,
   "modo": "preguntar", "sal_ya": true, "max_avisos": 3}
dias: 1 = lunes … 7 = domingo. desde/hasta: ventana en la que interesa salir (hora Bogotá).

Modos:
- "preguntar" (por defecto): al empezar la ventana llega UNA pregunta con botones
  [Avísame ya] [En 20 min] [Hoy no]. Sin respuesta, silencio. Con respuesta, como mucho:
  confirmación + «sal en N min» + «sal ya», y se acaba el viaje del día.
- "siempre": un aviso por bus durante toda la ventana (hasta max_avisos).

Los botones publican en un tema de control (NTFY_TEMA + "-ctl"); el vigilante lo consulta cada 30 s.
Sin botones (si el celular no los muestra) se puede publicar ahí de otra forma, p. ej. con un Atajo
de iPhone: POST a https://ntfy.sh/<tema>-ctl con el texto "1 ahora", "1 20" o "1 no" (1 = número del viaje).

Pedidos desde la app (docs/): JSON en el tema de control, con el viaje completo (no hace falta que esté en VIAJES):
  {"cmd": "aviso", "nombre": "Ida", "parada": [lat, lon], "rutas": ["14054"], "margen_min": 13,
   "aviso_min": 5, "en_min": 0}
  {"cmd": "cancelar"}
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
import calibracion  # noqa: E402
import gtfsrt  # noqa: E402
import recorridos  # noqa: E402
import registrador  # noqa: E402

BOGOTA = registrador.BOGOTA
MAX_SEP_PARADA = 150.0          # m: la parada debe quedar sobre el recorrido
V_MIN, V_MAX, V_DEF = 8 / 3.6, 30 / 3.6, 18 / 3.6   # m/s
AGUAS_ARRIBA = 8000.0           # m antes de la parada para la velocidad mediana
VIGENCIA = 300                  # s: un bus sin posición nueva en 5 min se descarta
VENTANA_V = 900                 # s: muestras de velocidad de los últimos 15 min (estable aunque haya pocos buses)
CADA_CTL = 30                   # s: cada cuánto se consulta el tema de control
EXTRA_FIN = 45                  # min: tras pedir aviso se sigue vigilando hasta 45 min después de `hasta`
MAX_POR_VIAJE = 4               # avisos como máximo cada vez que se pide aviso
VIGENCIA_APP = 90 * 60          # s: un pedido desde la app vale 90 min (más el «en_min»)
ESPERA_RECIBIDO = 40            # s: si tras pedir aviso no hay bus alcanzable, se confirma «recibido»
CADA_DIAG = 600                 # s: como mucho un diagnóstico al tema de control cada 10 min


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
            "modo": "siempre" if v.get("modo") == "siempre" else "preguntar",
        })
    return viajes


class Avisador:
    """Publica en ntfy (formato JSON, admite tildes). Sin tema o con simular=True, solo imprime."""

    def __init__(self, tema=None, servidor="https://ntfy.sh", simular=False):
        self.tema, self.servidor, self.simular = tema, servidor.rstrip("/"), simular
        self.enviados = 0
        self.ctl_local = []  # tema de control en memoria (simulación)
        self.errores = []    # tipos de error de ntfy (para el diagnóstico privado)

    @property
    def local(self):
        return self.simular or not self.tema

    @property
    def url_ctl(self):
        return f"{self.servidor}/{self.tema}-ctl"

    def _post(self, url, datos, es_json=True):
        req = urllib.request.Request(url, data=datos, method="POST", headers={
            "Content-Type": "application/json" if es_json else "text/plain; charset=utf-8",
            "User-Agent": "tm-horarios/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=10):
                return True
        except Exception as e:  # sin detalles: la URL lleva el tema
            print(f"[ntfy] no se pudo publicar ({type(e).__name__})")
            self.errores.append(f"publicar:{type(e).__name__}")
            return False

    def enviar(self, titulo, mensaje, prioridad=3, botones=None):
        """botones: [(etiqueta, texto que se publica en el tema de control)], máximo 3."""
        if self.local:
            extra = f" [{' | '.join(b[0] for b in botones)}]" if botones else ""
            print(f"[aviso simulado] {titulo} | {mensaje}{extra}")
            return True
        datos = {"topic": self.tema, "title": titulo, "message": mensaje, "priority": prioridad, "tags": ["bus"]}
        if botones:
            datos["actions"] = [{"action": "http", "label": et, "url": self.url_ctl, "method": "POST",
                                 "body": cuerpo, "clear": True} for et, cuerpo in botones[:3]]
        ok = self._post(self.servidor, json.dumps(datos).encode())
        self.enviados += ok
        return ok

    def control(self, texto):
        """Anota algo en el tema de control (p. ej. «1 pregunta»), para no repetir si el proceso se reinicia."""
        if self.local:
            self.ctl_local.append((time.time(), texto))
            return True
        return self._post(self.url_ctl, texto.encode(), es_json=False)

    def leer_control(self, desde):
        """[(t, texto)] publicados en el tema de control desde `desde` (epoch s); None si falla."""
        if self.local:
            return [m for m in self.ctl_local if m[0] >= desde]
        req = urllib.request.Request(f"{self.url_ctl}/json?poll=1&since={int(desde)}",
                                     headers={"User-Agent": "tm-horarios/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                lineas = r.read().decode("utf-8", "replace").splitlines()
        except Exception as e:
            print(f"[ntfy] no se pudo leer el control ({type(e).__name__})")
            self.errores.append(f"leer:{type(e).__name__}")
            return None
        out = []
        for ln in lineas:
            try:
                m = json.loads(ln)
            except ValueError:
                continue
            if m.get("event") == "message" and "message" in m:
                out.append((int(m.get("time", 0)), str(m["message"]).strip()))
        return sorted(out)


class Vigilante:
    def __init__(self, registro, viajes, avisador, todos=False, ver=False, manual=False):
        """manual=True (corrida lanzada a mano): cuenta como «Avísame ya» desde el inicio, sin preguntar."""
        self.reg, self.viajes, self.av, self.todos, self.ver = registro, viajes, avisador, todos, ver
        self.inicio = time.time() if manual else None
        self.avisados = {}   # modo siempre: (viaje, fecha, veh) -> "aviso" | "ya"
        self.cuenta = {}     # modo siempre: (viaje, fecha) -> avisos enviados
        self.cmds, self._ult_ctl = [], 0.0
        self.pregunta_local = set()   # (viaje, fecha): pregunta ya enviada en esta corrida
        self.envios = {}              # (viaje, id de activación) -> {'conf', 'aviso', 'n', 'fin'}
        self.app = {}                 # índice de viaje creado desde la app -> {'T', 'id', 'hasta'}
        self._app_vistos = set()      # tiempos de pedidos de la app ya procesados
        self.s_parada = []   # por viaje: {shape: s de la parada}
        self.muestras = {}   # shape -> [(t, s, v)] de buses en movimiento
        self._visto = {}     # (route, veh) -> t de la última muestra tomada
        self._ult_diag = 0.0
        red = registro.red
        rutas = {r for v in viajes for r in v["rutas"]} | set(red["rutas"])
        self.cal = calibracion.Calibracion.desde_pasos(os.path.join(registrador.RAIZ, "datos", "pasos"), rutas=rutas)
        print(f"[vigilante] calibración: {len(self.cal.m)} tramos con datos")
        for v in viajes:
            self.s_parada.append(self._s_parada(v))
        faltan = sum(1 for v in viajes for r in v["rutas"] if r not in red["rutas"])
        sin_parada = sum(1 for sp in self.s_parada if not sp)
        print(f"[vigilante] {len(viajes)} viaje(s); rutas fuera de rutas.json: {faltan}; "
              f"viajes cuya parada no queda sobre ninguna ruta: {sin_parada}")

    def _s_parada(self, v):
        x, y = recorridos.a_xy(*v["parada"])
        sp = {}
        for r in v["rutas"]:
            for sid in self.reg.red["rutas"].get(r, {}).get("shapes", []):
                s, sep = self.reg.proy[sid].proyectar(x, y)
                if sep <= MAX_SEP_PARADA:
                    sp[sid] = s
        return sp

    def _pedidos_app(self, t):
        """Crea o cancela viajes pedidos desde la app (JSON en el tema de control, solo de hoy)."""
        hoy = dt.datetime.fromtimestamp(t, BOGOTA).date()
        listos = {txt.split()[1] for _, txt in self.cmds if txt.startswith("app-listo ") and len(txt.split()) == 2}
        for tc, txt in self.cmds:
            if not txt.startswith("{") or tc in self._app_vistos or dt.datetime.fromtimestamp(tc, BOGOTA).date() != hoy:
                continue
            self._app_vistos.add(tc)
            try:
                d = json.loads(txt)
                if d.get("cmd") == "cancelar":
                    for e in self.app.values():
                        if e["id"] < tc:
                            e["hasta"] = 0
                    continue
                if d.get("cmd") != "aviso" or str(tc) in listos:
                    continue
                lat, lon = map(float, d["parada"])
                v = {"nombre": str(d.get("nombre") or "Viaje")[:40], "dias": set(range(1, 8)), "desde": 0, "hasta": 1439,
                     "parada": (lat, lon), "rutas": [str(r) for r in d["rutas"]][:6],
                     "margen": 60 * float(d.get("margen_min", 8)), "aviso": 60 * float(d.get("aviso_min", 5)),
                     "max_avisos": 3, "sal_ya": True, "modo": "app"}
                T = tc + 60 * float(d.get("en_min", 0))
            except (ValueError, KeyError, TypeError):
                self.diag("pedido de la app inválido", t)
                continue
            self.viajes.append(v)
            self.s_parada.append(self._s_parada(v))
            self.app[len(self.viajes) - 1] = {"T": T, "id": tc, "hasta": T + VIGENCIA_APP}
            print("[vigilante] pedido de aviso desde la app")

    def activo(self, v, ahora, extra=0):
        if self.todos:
            return True
        m = ahora.hour * 60 + ahora.minute
        return ahora.isoweekday() in v["dias"] and v["desde"] <= m <= v["hasta"] + extra

    # --- velocidad y llegadas -------------------------------------------------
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
            seg, _ = self.cal.eta(e["sid"], e["s"], sp[e["sid"]], e["t"], vel[e["sid"]])
            out.append((seg - (t - e["t"]), r, veh))
        out.sort()
        return out

    def _alcanzables(self, i, t, ahora):
        v = self.viajes[i]
        lleg = [x for x in self.llegadas(i, t) if x[0] - v["margen"] >= -60]  # los que aún se alcanzan
        if self.ver:
            print(f"{ahora:%H:%M:%S} {v['nombre']}: " + ", ".join(
                f"{self._ruta(r)} {eta / 60:.1f} min (salir {(eta - v['margen']) / 60:+.1f})" for eta, r, _ in lleg[:4]))
        return lleg

    # --- tema de control ------------------------------------------------------
    def _leer_ctl(self, t):
        if t - self._ult_ctl < CADA_CTL:
            return
        self._ult_ctl = t
        hoy = dt.datetime.fromtimestamp(t, BOGOTA).date()
        cmds = self.av.leer_control(dt.datetime.combine(hoy, dt.time(0), BOGOTA).timestamp())
        if cmds is not None:
            self.cmds = cmds

    def estado_ctl(self, i, t):
        """Estado del viaje i hoy: si ya se preguntó y si hay un pedido de aviso vigente (estado/T/id)."""
        fecha = dt.datetime.fromtimestamp(t, BOGOTA).date()
        e = {"pregunta": (i, fecha) in self.pregunta_local, "estado": None, "T": None, "id": None}
        if self.inicio:
            e.update(estado="activo", T=self.inicio, id=self.inicio)
        for tc, txt in self.cmds:
            partes = txt.lower().split()
            if len(partes) != 2 or partes[0] != str(i + 1) or dt.datetime.fromtimestamp(tc, BOGOTA).date() != fecha:
                continue
            cmd = partes[1]
            if cmd == "pregunta":
                e["pregunta"] = True
            elif cmd in ("ahora", "ya"):
                e.update(estado="activo", T=tc, id=tc)
            elif cmd.isdigit():
                e.update(estado="activo", T=tc + 60 * int(cmd), id=tc)
            elif cmd == "no":
                e["estado"] = "no"
            elif cmd == "listo" and e["estado"] == "activo":
                e["estado"] = "listo"
        st = self.envios.get((i, e["id"]))
        if e["estado"] == "activo" and st and st["fin"]:  # terminado en esta corrida, aunque falle el control
            e["estado"] = "listo"
        return e

    def diag(self, texto, t=None):
        """Anota un problema en el tema de control (privado); los registros de GitHub son públicos."""
        t = t or time.time()
        if t - self._ult_diag >= CADA_DIAG:
            self._ult_diag = t
            self.av.control(f"diag {texto}"[:200])

    # --- revisión en cada lectura ---------------------------------------------
    def revisar(self, t=None):
        t = t or time.time()
        if self.av.errores:
            errs, self.av.errores = self.av.errores, []
            self.diag("ntfy " + ",".join(sorted(set(errs))), t)
        ahora = dt.datetime.fromtimestamp(t, BOGOTA)
        self._acumular(t)
        self._leer_ctl(t)
        self._pedidos_app(t)
        for i, v in enumerate(self.viajes):
            if v["modo"] == "app":
                e = self.app[i]
                if t <= e["hasta"]:
                    self._avisar(i, v, t, ahora, dict(estado="activo", T=e["T"], id=e["id"]), en_ventana=True)
            elif v["modo"] == "preguntar":
                self._revisar_preguntar(i, v, t, ahora)
            elif self.activo(v, ahora):
                self._revisar_siempre(i, v, t, ahora)

    def _revisar_preguntar(self, i, v, t, ahora):
        e = self.estado_ctl(i, t)
        if e["estado"] is None and not e["pregunta"]:
            if not self.activo(v, ahora):
                return
            self.pregunta_local.add((i, ahora.date()))
            n = i + 1
            self.av.enviar(f"{v['nombre']}: ¿vas hoy?",
                           "Toca un botón cuando vayas a salir y te digo a qué hora salir. Si no tocas nada, no te aviso.",
                           prioridad=4, botones=[("Avísame ya", f"{n} ahora"), ("En 20 min", f"{n} 20"), ("Hoy no", f"{n} no")])
            self.av.control(f"{n} pregunta")
            return
        if e["estado"] != "activo":
            return
        self._avisar(i, v, t, ahora, e, en_ventana=self.activo(v, ahora, extra=EXTRA_FIN))

    def _avisar(self, i, v, t, ahora, e, en_ventana):
        """Con un pedido de aviso vigente (e: T, id): confirma, «sal en N min» y «sal ya»."""
        if not en_ventana:
            return
        st = self.envios.setdefault((i, e["id"]), {"conf": False, "aviso": set(), "n": 0, "fin": False, "recibido": False})
        if st["fin"] or st["n"] >= MAX_POR_VIAJE:
            return
        cands = [x for x in self._alcanzables(i, t, ahora) if t + x[0] - v["margen"] >= e["T"] - 60]
        if not cands:
            if not st["conf"] and not st["recibido"] and t - e["id"] >= ESPERA_RECIBIDO:
                rutas = "/".join(sorted({self._ruta(r) for r in v["rutas"]}))
                if self.av.enviar(f"{v['nombre']}: recibido",
                                  f"Aún no veo un {rutas} que alcances. Te aviso apenas aparezca uno."):
                    st["recibido"] = True
                    st["n"] += 1
            return
        eta, r, veh = cands[0]
        salir = eta - v["margen"]
        if salir <= 30 and (v["sal_ya"] or not st["aviso"]):
            tipo = "ya"
        elif salir <= v["aviso"] and veh not in st["aviso"]:
            tipo = "aviso"
        elif not st["conf"]:
            tipo = "conf"
        else:
            return
        llega = ahora + dt.timedelta(seconds=eta)
        if tipo == "conf":
            titulo = f"{v['nombre']}: listo, te aviso"
            msg = (f"Próximo que alcanzas: {self._bus(r, veh)} ~{llega:%H:%M}. "
                   f"Saldrías ~{ahora + dt.timedelta(seconds=salir):%H:%M}; te aviso {round(v['aviso'] / 60)} min antes.")
        else:
            titulo = f"{v['nombre']}: sal ya" if tipo == "ya" else f"{v['nombre']}: sal en {max(1, round(salir / 60))} min"
            msg = f"{self._bus(r, veh)} llega a la parada ~{llega:%H:%M} (en {round(eta / 60)} min)."
            if len(cands) > 1:
                msg += f" Siguiente: {self._ruta(cands[1][1])} ~{ahora + dt.timedelta(seconds=cands[1][0]):%H:%M}."
        if not self.av.enviar(titulo, msg, prioridad={"ya": 5, "aviso": 4}.get(tipo, 3)):
            return
        st["n"] += 1
        st["conf"] = True
        if tipo == "aviso":
            st["aviso"].add(veh)
        if tipo == "ya" or (tipo == "aviso" and not v["sal_ya"]):
            st["fin"] = True
            if v["modo"] == "app":
                self.app[i]["hasta"] = 0
                self.av.control(f"app-listo {e['id']}")
            elif not self.inicio:
                self.av.control(f"{i + 1} listo")

    def _revisar_siempre(self, i, v, t, ahora):
        lleg = self._alcanzables(i, t, ahora)
        if not lleg:
            return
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
            return
        titulo = f"{v['nombre']}: sal ya" if tipo == "ya" else f"{v['nombre']}: sal en {max(1, round(salir / 60))} min"
        msg = f"{self._bus(r, veh)} llega a la parada ~{ahora + dt.timedelta(seconds=eta):%H:%M} (en {round(eta / 60)} min)."
        if len(lleg) > 1:
            msg += f" Siguiente: {self._ruta(lleg[1][1])} ~{ahora + dt.timedelta(seconds=lleg[1][0]):%H:%M}."
        if self.av.enviar(titulo, msg, prioridad=4 if tipo == "ya" else 3):
            if hecho is None:
                self.cuenta[(i, ahora.date())] = n + 1
            self.avisados[clave] = tipo

    def _ruta(self, r):
        return self.reg.red["rutas"].get(r, {}).get("nombre") or r

    def _bus(self, r, veh):
        """«H15 (bus T10547)»: el código pintado en el bus, para reconocerlo en la estación."""
        return f"{self._ruta(r)} (bus {veh})" if veh else self._ruta(r)


def _avisador(simular=False):
    return Avisador(os.environ.get("NTFY_TEMA", "").strip(),
                    os.environ.get("NTFY_SERVIDOR", "").strip() or "https://ntfy.sh", simular)


def desde_entorno(registro, todos=False, ver=False, archivo=None, simular=False, manual=False):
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
    av = _avisador(simular)
    if not av.tema and not simular:
        print("[vigilante] sin NTFY_TEMA: los avisos solo se imprimen")
    return Vigilante(registro, viajes, av, todos=todos, ver=ver, manual=manual)


def probar(simular=False, espera_min=3):
    """Aviso de prueba con un botón; espera unos minutos a que se toque y confirma. Sale con código de error si falla."""
    av = _avisador(simular)
    if not av.tema and not simular:
        print("[prueba] falta NTFY_TEMA: no se envió nada")  # que la corrida falle y se note
        return 1
    try:
        n = len(cargar_viajes(os.environ.get("VIAJES", "").strip() or "[]"))
        estado = f"Viajes leídos: {n}." if n else "Ojo: el secreto VIAJES está vacío."
        print(f"[prueba] VIAJES: {'bien' if n else 'vacío'}")
    except Exception as e:
        estado = "Ojo: el secreto VIAJES tiene un error de formato."
        print(f"[prueba] VIAJES inválido ({type(e).__name__})")
    t0 = time.time()
    if not av.enviar("tm-horarios: prueba", f"Si ves esto, los avisos funcionan. {estado} "
                     f"Toca «Probar botón» en los próximos {espera_min} min.", botones=[("Probar botón", "0 prueba")]):
        return 1
    if simular:
        return 0
    while time.time() - t0 < espera_min * 60:
        time.sleep(10)
        cmds = av.leer_control(t0 - 5) or []
        if any(txt == "0 prueba" for _, txt in cmds):
            print("[prueba] botón: recibido")
            av.enviar("tm-horarios: botón recibido", "Los botones funcionan en tu celular.")
            return 0
    print("[prueba] botón: no se recibió")
    av.enviar("tm-horarios: no llegó el botón", "No recibí el botón. Avísale a Claude; hay otra forma de responder.")
    return 0


def main():
    ap = argparse.ArgumentParser(description="Vigilante con avisos por ntfy (corrida a mano).")
    ap.add_argument("--minutos", type=float, default=60)
    ap.add_argument("--cada", type=int, default=20, help="segundos entre lecturas")
    ap.add_argument("--viajes", help="archivo JSON local (si no, variable VIAJES)")
    ap.add_argument("--todos", action="store_true", help="vigilar todos los viajes sin mirar día ni horario")
    ap.add_argument("--simular", action="store_true", help="no enviar a ntfy, solo imprimir")
    ap.add_argument("--ver", action="store_true", help="mostrar llegadas estimadas (solo uso local: revela el viaje)")
    ap.add_argument("--probar-aviso", action="store_true", help="enviar un aviso de prueba con botón y salir")
    args = ap.parse_args()

    if args.probar_aviso:
        sys.exit(probar(args.simular))

    with open(os.path.join(AQUI, "rutas.json"), encoding="utf-8") as f:
        rutas = [r["route_id"] for r in json.load(f)["rutas"]]
    red, _ = recorridos.cargar_o_construir(rutas, os.path.join(registrador.RAIZ, "datos", "recorridos.json"))
    reg = registrador.Registro(red)
    # Lanzado a mano = «Avísame ya»: no pregunta, avisa para el próximo bus que se alcance.
    vig = desde_entorno(reg, todos=args.todos, ver=args.ver, archivo=args.viajes, simular=args.simular, manual=True)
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
