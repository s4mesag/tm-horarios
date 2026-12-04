# tm-horarios — contexto para Claude

Objetivo: decir **cuándo salir** hacia una estación o paradero de TransMilenio/SITP (Bogotá) para que la espera del bus sea casi cero, y comparar alternativas puerta a puerta (caminata + espera + recorrido + transbordo).

## Reglas del repositorio (es público)
- **Nada personal en el repositorio**: ni direcciones, ni coordenadas de casa u oficina, ni horarios, ni nombres, ni temas de ntfy. Los viajes del usuario viven en GitHub Secrets o en el celular.
- Antes de cada commit: revisar que no haya datos personales ni claves.
- Costo cero: solo runners estándar de GitHub (nunca "larger runners"); Cloudflare Workers en plan gratuito sin tarjeta.
- Workflows solo con `schedule` y `workflow_dispatch` (nunca `pull_request_target` ni `pull_request`); permisos mínimos; solo acciones oficiales de GitHub; entradas del usuario pasan por `env`, nunca interpoladas en `run`.

## Principio: registrar siempre, avisar solo cuando el usuario viaja
- El **registro para calibrar** corre en todas sus ventanas, vaya o no el usuario a la oficina: no depende de la pregunta «¿vas hoy?» ni de nada del vigilante (en `registrador.py` primero se procesa el feed y después, aparte, el vigilante; si este falla, el registro sigue).
- Lo que sí depende de si viaja ese día: los **avisos** (modo `preguntar`) y, más adelante, lo que muestre la **app** (por defecto silencio; opciones cuando él dice que sale).

## Fuentes de datos (abiertas, sin clave)
- GTFS-Realtime (cada ~26 s): `https://gtfs.transmilenio.gov.co/positions.pb`, `tripupdates.pb`, `alerts.pb`.
  - Las posiciones traen `route_id`, lat/lon, timestamp y vehículo (`label`). No traen velocidad, rumbo ni dirección.
  - El `trip_id` del feed (p. ej. `TTC000568.7.14053`) **no coincide** con `trips.txt`.
  - `tripupdates.pb` no trae `stop_time_update` en las rutas troncales probadas: **no hay ETA oficial**; hay que estimarla.
  - Sin CORS: un navegador no puede leerlo desde otra página (de ahí el puente de Cloudflare).
- GTFS estático diario: `https://gtfs.transmilenio.gov.co/GTFS.zip` (~112 MB). Usar `routes.txt`, `trips.txt`, `stops.txt`, `shapes.txt`. `stop_times.txt` pesa ~560 MB: evitar.
- Validaciones (afluencia): `https://validaciones.datosabiertos.transmilenio.gov.co/` (diarias por transacción y mensuales cada 15 min, CC-BY 4.0).

## Rutas e identificadores verificados (nov 2026)
| Ruta | route_id | Nota |
|---|---|---|
| C15 troncal | 14053 | shape `14053`, 28,6 km, un solo sentido (sur → Portal Suba). Hay C15 zonales (12803, 12982): filtrar por id. |
| H15 troncal | 14054 | hacia Portal Tunal |
| 7 troncal | 14047 / 14048 | mismo código en ambos sentidos (Polo / Portal Suba); cada sentido tiene su route_id |
| MC84 dual | 14034 | "M84 KR 7 CLL 72 \|\| C84 Av. Suba K114": troncal Suba + calles; varios shapes, sentido por movimiento |
| D81 dual | 13939 / 14084 | 14083 = variante ciclovía |

Estación Calle 72 – Areandina: stop_id `9122` (4.65844, -74.06206); vagones 74307–74312 y 61354.

## Método de estimación
1. Proyectar cada bus sobre el `shape` de su ruta → distancia recorrida `s`.
2. Sentido y velocidad: comparar `s` entre lecturas sucesivas del mismo vehículo (si una ruta tiene varios shapes, se elige el que muestra avance y queda más pegado al bus). En la app, las rutas de un solo recorrido se muestran desde la primera lectura («confirmando sentido»).
3. **ETA calibrada** (`vigia/calibracion.py`, en uso desde el 4-dic-2026): suma, tramo a tramo de 500 m, la mediana histórica de lo que tardaron los buses en ese tramo a esa hora (±1 h). Donde no hay datos, respaldo con la mediana de velocidad en vivo aguas arriba (8–30 km/h).
4. ETA = tiempo calibrado desde la posición del bus − antigüedad de la posición.
5. Salir en = ETA − (caminata + acceso al vagón + colchón).

Error medido (`vigia/evaluar.py`, 6 días, 4-dic-2026; error = predicho − real):

| Caso | Bus a 5–10 min | 10–20 min | 20–30 min |
|---|---|---|---|
| C15 en Calle 72 — método viejo (velocidad en vivo) | 2,6 min (sesgo −2,6) | 4,2 (−4,2) | 6,9 (−6,9) |
| C15 en Calle 72 — **calibrado por tramos** | **0,7** (9 de 10 < 2,0) | **0,9** (< 2,4) | **1,3** (< 3,5) |
| H15 en una estación de la Av. Suba (a ~6 km del inicio del recorrido) — viejo | 0,8 | 1,4 | — |
| H15 en una estación de la Av. Suba (a ~6 km del inicio del recorrido) — **calibrado** | **0,4** (< 1,4) | **0,7** (< 2,0) | — |

El método viejo sobreestimaba la velocidad (solo veía tramos en movimiento, no las paradas) y decía que el bus llegaba antes. Ojo: «30+ min» tiene valores absurdos (buses que pasan dos veces o se quedan en el portal); no usar esa franja.

## Qué hay en el repositorio
- `vigia/gtfsrt.py`: decodificador GTFS-RT sin dependencias.
- `vigia/recorridos.py`: shapes de las rutas de `vigia/rutas.json` (caché en `datos/recorridos.json`) y proyección de puntos.
- `vigia/registrador.py`: lee posiciones cada 20 s y guarda cada cruce de tramo de 500 m en `datos/pasos/AAAA-MM-DD/HHMMSS.csv.gz` (`t, route, shape, veh, tramo_m, v_ms`). Mantiene `estado` por bus para el vigilante.
- `vigia/calibracion.py`: tiempos por tramo y franja; `eta()` y `exportar()` (tabla para la app).
- `vigia/evaluar.py`: mide el error de la ETA para una ruta y parada pasadas por línea de comandos (nada personal en el repo).
- `vigia/exportar_app.py`: genera `docs/datos/red.json` (rutas, recorridos, 70 estaciones y 284 paraderos sobre esas rutas, del GTFS; correr a mano si cambian las rutas: `--gtfs GTFS.zip`) y `docs/datos/calib.json` (`--solo-calib`; lo corre el workflow de registro al final de cada turno).
- `vigia/vigilante.py`: avisos por ntfy. Viajes en el secret `VIAJES` y tema en `NTFY_TEMA`. Solo imprime conteos (los logs de Actions son públicos); `--ver` y `--simular` para uso local.
  - Modo `preguntar` (por defecto): pregunta «¿vas hoy?» al inicio de la ventana con botones *Avísame ya* / *En 20 min* / *Hoy no*; sin respuesta, silencio. Con respuesta: confirmación + «sal en N min» + «sal ya» (máx. 4) y se cierra el viaje. Si a los 40 s no hay bus alcanzable, manda «recibido, te aviso apenas aparezca».
  - Los mensajes dicen el **código del bus** («H15 (bus T10547)»), que es el `label` del feed.
  - Tema de control `NTFY_TEMA-ctl`: botones → `"<n> ahora"`, `"<n> 20"`, `"<n> no"`; el vigilante anota `"<n> pregunta"`, `"<n> listo"`. Pedidos de la app: JSON `{"cmd":"aviso","nombre","parada":[lat,lon],"rutas":[…],"margen_min","aviso_min","en_min"}` (válido 90 min; al terminar anota `app-listo <t>`) y `{"cmd":"cancelar"}`. **Diagnóstico privado**: `diag …` (errores de ntfy o del vigilante, máx. 1 cada 10 min) — revisar ahí cuando falle algo, porque los logs de Actions no se pueden leer sin sesión.
  - Modo `siempre`: un aviso por bus en toda la ventana. Corrida a mano (`vigilante.yml`) = «Avísame ya».
- `docs/`: **app web** «¿Cuándo salgo?» (GitHub Pages desde `main` /docs; instalable en iPhone). `motor.js` replica el método (calibración incluida), `gtfsrt.js` decodifica el feed, `app.js` la interfaz. Los viajes se guardan solo en el celular (localStorage), con copia de seguridad en Ajustes. Botones: *Ya me alisto* (cuenta regresiva en pantalla, pantalla encendida, pitido al salir) y *Avísame* (pedido JSON al tema de control → avisos de ntfy con la app cerrada, en las ventanas del vigilante).
- `cloudflare/worker.js` (+ `wrangler.toml` opcional): puente `/rt/positions|tripupdates|alerts` con CORS solo para `ORIGEN` y caché de 15 s; Cron Triggers que lanzan `registro.yml` por `workflow_dispatch` (4:35 y 15:20 lun–vie). Variables: `ORIGEN`, `REPO`, secreto `GH_TOKEN`.
- `.github/workflows/registro.yml`: registrador + vigilante lun–vie (5:00–9:00 y 15:30–21:00, hora Bogotá); 12 `schedule` de respaldo; guarda datos y recalibra la app. Se limitó a propósito: los términos de GitHub piden que Actions se use para el proyecto, no como servidor de propósito general.
- `.github/workflows/vigilante.yml`: vigilante a mano (`workflow_dispatch`: minutos, todos, prueba).

## Arquitectura (costo cero)
- **Registro + vigilante**: GitHub Actions en las ventanas; arranque puntual por el Worker de Cloudflare (los `schedule` de GitHub llegan tarde o no llegan) y `schedule` como respaldo (la concurrencia evita duplicados).
- **Puente**: Cloudflare Worker gratuito (`cloudflare/worker.js`).
- **App web**: GitHub Pages (`docs/`); calcula todo en el celular mientras está abierta; para avisos con la app cerrada usa ntfy vía el vigilante.
- Pendiente de evaluar: Web Push propio (PWA en iOS ≥ 16.4) en vez de ntfy, si ntfy sigue fallando en el iPhone.

## Hecho
- GitHub Actions sí lee los feeds de TransMilenio (prueba 28-nov-2026: HTTP 200, 16 lecturas, 228 cruces de las 6 rutas).
- Vigilante probado en local el 28-nov-2026 (sábado, ~22:40, avisos simulados): detecta buses y avisa; con pocos buses la velocidad saltaba, por eso se usa la mediana de 15 min.
- El repositorio se movió a `s4mesag/tm-horarios` (29-nov-2026; User-Agent actualizado).
- Texto para los secrets `NTFY_TEMA` y `VIAJES` entregado al usuario (2 viajes, de lunes a viernes, dentro de las ventanas de registro). Sus valores **no** se escriben aquí.
- Primera corrida de «prueba» del vigilante en Actions: 28-nov-2026 ~23:00. El usuario confirmó (29-nov) que la notificación le llegó a su iPhone: `NTFY_TEMA` está bien puesto.
- El usuario **no va a la oficina todos los días** y no quiere avalancha de avisos → modo `preguntar` (29-nov-2026). Probado con simulación (sin respuesta / ya / en 20 / hoy no / reinicio) y lectura real del tema de control en ntfy.sh con un tema desechable.
- **Botones ntfy (acción `http`) funcionan en el iPhone del usuario** (29-nov-2026, corrida 46294703598: el usuario vio y tocó el botón; la prueba terminó a los 20 s, o sea que recibió «0 prueba» del tema de control). No hace falta el Atajo de iPhone.
- Primeros días reales (revisión del 1-dic-2026):
  - Lun 30-nov mañana: **GitHub no arrancó el registro**. Lun 30-nov tarde: arrancó a las 17:53 (2 h 30 tarde); 9.937 cruces 17:51–20:58.
  - Mar 1-dic mañana: arrancó 4:24, 14.242 cruces 4:59–8:58 de las 7 rutas. A la hora de inicio del viaje se publicó la pregunta «¿vas hoy?» con sus 3 botones (verificado en el tema de ntfy), pero no se tocó ningún botón → no hubo más avisos (comportamiento esperado). El usuario dice que «no funcionan las notificaciones en la mañana»: probablemente la vio en silencio o no la vio (prioridad 3).
  - Cambios: arranques de respaldo en `registro.yml` (4 en la mañana, 4 en la tarde, minutos impares) y prioridad alta: pregunta y «sal en N» = 4, «sal ya» = 5. **Ojo:** la doc de ntfy solo describe el efecto de la prioridad en Android; en iOS no está documentado que cambie algo (no asumir que atraviesa Concentración/Dormir).
  - El usuario confirmó: la pregunta de la mañana **sí estaba en la app ntfy, pero no apareció en la pantalla de bloqueo** (las de pruebas de día sí aparecían). Hipótesis principal: modo Dormir/Concentración del iPhone a esa hora → permitir ntfy en ese modo. Otra posible: entrega por APNs poco confiable (la doc de ntfy reconoce que la app de iOS es «un poco buggy»; arreglo sugerido: quitar y volver a agregar la suscripción).
  - **Mar 1-dic tarde: GitHub no arrancó NINGUNA de las 4 corridas programadas** (15:17, 15:47, 16:17, 16:47; verificado con la API: 0 corridas en cola, en curso ni canceladas). Por eso no llegó la pregunta de la tarde: el vigilante vive dentro de la corrida del registro. No fue el iPhone. Resumen de turnos: lun mañana ✗, lun tarde 2 h 30 tarde, mar mañana ✓ (4:24), mar tarde ✗. Los `schedule` de GitHub son poco confiables aquí.
  - Respuesta: 12 intentos al día (6 por turno, cada 30 min, desde 4:17 y 15:17). Aun así, la solución firme es el disparo desde Cloudflare (siguiente punto), que requiere un token de GitHub (permiso «Actions: read & write» solo sobre este repo) guardado como secret del Worker, nunca en el repositorio. Mientras tanto, plan B a mano: Actions → registro → Run workflow (vacío) ~4:30 y ~15:15 (acepta arrancar hasta 45 min antes de la ventana).
  - **Mié 2-dic mañana: tampoco hubo corrida** (0 de 6 intentos, 4:17–6:47). Desde el cambio de horarios del mar 1-dic 10:35 GitHub no ha lanzado ninguna corrida programada (0 de 10), aunque el YAML es válido (12 crons, verificado con `yaml.safe_load`), el workflow figura `active` y no hay corridas fallidas. Hipótesis: GitHub no re-registró el `schedule` tras el cambio (arreglo conocido: Actions → registro → ··· → *Disable workflow* y luego *Enable*). En cualquier caso, `schedule` no sirve como base: pasar a Cloudflare.
  - Datos que sí hay: lun 30-nov tarde (desde 17:51) y mar 1-dic mañana. Perdidos: lun mañana, mar tarde, mié mañana (salvo corrida manual).
  - Si los retrasos de GitHub siguen: disparar `workflow_dispatch` desde un Cron Trigger de Cloudflare Workers (gratis), que es puntual.
- Para revisar sin `gh` (no está instalado): la API pública `https://api.github.com/repos/s4mesag/tm-horarios/actions/runs` muestra corridas y pasos (los logs piden autenticación). Los temas de ntfy se pueden consultar con `?poll=1&since=<epoch>` (caché de ~12 h).
- Mié 2 – vie 4-dic-2026: tras apagar y prender el workflow, los `schedule` volvieron, pero tarde: jue mañana arrancó 6:41 (perdió 5:00–6:41), jue tarde 15:35, vie mañana 5:26, vie tarde 14:44. Los respaldos que llegan con una corrida en curso quedan en cola y se cancelan solos (bien). Datos: 8 turnos, ~78.000 cruces.
- Vie 4-dic: notificaciones publicadas en ntfy (verificado en el tema): mañana: pregunta; «sal ya» tras tocar *Avísame ya*; **dos toques posteriores de *Avísame ya* sin respuesta** aunque había H15 alcanzables (causa desconocida: sin acceso a los logs; se agregó el diagnóstico privado `diag` en el tema de control). Tarde: pregunta, confirmación y «sal en 5 min». El usuario dice que muchas notificaciones no le llegan: pendiente distinguir «no se publicó» de «iOS no la mostró».
- Vie 4-dic: app v1 probada en Chrome sin ventana con el feed en vivo (servidor local como puente): 119 buses de las rutas, próximos C15 en Calle 72 con código, llegada y «sal en»; coincide con el vigilante de Python con 1–2 min de diferencia.

## Pendientes (en orden)
1. **Usuario (una vez)**: (a) GitHub → Settings → Pages → *Deploy from a branch* → `main` / `/docs`; (b) Cloudflare → Workers → crear `tm-horarios`, pegar `cloudflare/worker.js`, variables `ORIGEN=https://s4mesag.github.io`, `REPO=s4mesag/tm-horarios`, secreto `GH_TOKEN` (token *fine-grained* de la cuenta s4mesag, solo este repo, *Actions: Read and write*), Cron Triggers `35 9 * * 1-5` y `20 20 * * 1-5`; (c) en la app → Ajustes: URL del Worker y tema de ntfy; agregar los dos viajes.
2. Verificar con la API que los turnos arrancan a las 4:35/15:20 por el Worker. Revisar `diag` en el tema de control si un aviso no sale.
3. Preguntarle al usuario qué notificaciones del día vio y cuáles no, y compararlas con lo publicado en ntfy (caché ~12 h). Si ntfy falla en iOS: Web Push propio desde el vigilante a la PWA.
4. La app: transbordos y alternativas puerta a puerta; GPS para la caminata; más rutas en `vigia/rutas.json` (regenerar `red.json`).
5. Recalcular `evaluar.py` cada semana; ampliar a otras estaciones.
