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
2. Sentido y velocidad: comparar `s` entre lecturas sucesivas del mismo vehículo (si una ruta tiene varios shapes, se elige el que muestra avance y queda más pegado al bus).
3. Velocidad: al principio, mediana de buses en movimiento aguas arriba (8–30 km/h); luego, tiempos calibrados por tramo de 500 m, día y franja horaria (ver `datos/pasos`).
4. ETA = (s_parada − s_bus) / v − antigüedad de la posición.
5. Salir en = ETA − (caminata + acceso al vagón + colchón). La caminata la calcula el celular (GPS + ritmo propio).

Prueba en vivo (27-nov-2026, ~19:43): predicción a 23 min con error ≈ 1 min.

## Qué hay en el repositorio
- `vigia/gtfsrt.py`: decodificador GTFS-RT sin dependencias.
- `vigia/recorridos.py`: shapes de las rutas de `vigia/rutas.json` (caché en `datos/recorridos.json`) y proyección de puntos.
- `vigia/registrador.py`: lee posiciones cada 20 s (el feed se actualiza cada ~26 s) y guarda cada cruce de tramo de 500 m en `datos/pasos/AAAA-MM-DD/HHMMSS.csv.gz` (`t, route, shape, veh, tramo_m, v_ms`).
- `vigia/vigilante.py`: vigilante con avisos por ntfy. Viajes en el secret `VIAJES` (JSON) y tema en `NTFY_TEMA`. Velocidad = mediana de las muestras de los últimos 15 min aguas arriba (8–30 km/h). Solo imprime conteos (los logs de Actions son públicos); `--ver` y `--simular` son para uso local.
  - Modo `preguntar` (por defecto): una pregunta «¿vas hoy?» al inicio de la ventana con botones ntfy (acción `http`) *Avísame ya* / *En 20 min* / *Hoy no*; sin respuesta, silencio. Con respuesta: confirmación + «sal en N min» + «sal ya» (máx. 4) y se cierra el viaje del día.
  - Tema de control `NTFY_TEMA-ctl`: los botones publican ahí `"<n> ahora"`, `"<n> 20"`, `"<n> no"` (n = número del viaje, 1…); el vigilante anota `"<n> pregunta"` y `"<n> listo"` y lo consulta cada 30 s (`?poll=1&since=<medianoche>`), así sobrevive a reinicios. `"0 prueba"` es el botón de la prueba.
  - Modo `siempre`: el comportamiento anterior (un aviso por bus en toda la ventana).
  - Corrida a mano (`vigilante.yml`) = «Avísame ya» sin preguntar.
- `.github/workflows/vigilante.yml`: vigilante a mano (`workflow_dispatch`: minutos, todos, prueba). «prueba» envía un aviso con un botón, dice cuántos viajes leyó de `VIAJES`, espera 3 min a que se toque el botón y confirma; falla si falta `NTFY_TEMA`.
- `.github/workflows/registro.yml`: corre el registrador de lunes a viernes en dos ventanas (5:00–9:00 y 15:30–21:00, hora Bogotá) y guarda los datos. Se limitó a propósito: los términos de GitHub piden que Actions se use para el proyecto, no como servidor de propósito general.

## Arquitectura prevista (costo cero)
- **Registro** (hecho): GitHub Actions, ventanas de lunes a viernes.
- **Vigilante con avisos** (hecho): corre dentro del registro de lunes a viernes (reutiliza la misma lectura del feed) o a mano con `vigilante.yml`.
- **Puente**: Cloudflare Worker gratuito que solo reenvía los 3 `.pb`, con CORS restringido al origen de la app.
- **App web** (GitHub Pages, instalable en iPhone): opciones con tiempos; GPS para la caminata.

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
  - Mar 1-dic mañana: arrancó 4:24, 14.242 cruces 4:59–8:58 de las 7 rutas. A las 6:20:00 se publicó la pregunta «¿vas hoy?» con sus 3 botones (verificado en el tema de ntfy), pero no se tocó ningún botón → no hubo más avisos (comportamiento esperado). El usuario dice que «no funcionan las notificaciones en la mañana»: probablemente la vio en silencio o no la vio (prioridad 3).
  - Cambios: arranques de respaldo en `registro.yml` (4 en la mañana, 4 en la tarde, minutos impares) y prioridad alta: pregunta y «sal en N» = 4, «sal ya» = 5. **Ojo:** la doc de ntfy solo describe el efecto de la prioridad en Android; en iOS no está documentado que cambie algo (no asumir que atraviesa Concentración/Dormir).
  - El usuario confirmó: la pregunta de las 6:20 **sí estaba en la app ntfy, pero no apareció en la pantalla de bloqueo** (las de pruebas de día sí aparecían). Hipótesis principal: modo Dormir/Concentración del iPhone a esa hora → permitir ntfy en ese modo. Otra posible: entrega por APNs poco confiable (la doc de ntfy reconoce que la app de iOS es «un poco buggy»; arreglo sugerido: quitar y volver a agregar la suscripción).
  - **Mar 1-dic tarde: GitHub no arrancó NINGUNA de las 4 corridas programadas** (15:17, 15:47, 16:17, 16:47; verificado con la API: 0 corridas en cola, en curso ni canceladas). Por eso no llegó la pregunta de la tarde: el vigilante vive dentro de la corrida del registro. No fue el iPhone. Resumen de turnos: lun mañana ✗, lun tarde 2 h 30 tarde, mar mañana ✓ (4:24), mar tarde ✗. Los `schedule` de GitHub son poco confiables aquí.
  - Respuesta: 12 intentos al día (6 por turno, cada 30 min, desde 4:17 y 15:17). Aun así, la solución firme es el disparo desde Cloudflare (siguiente punto), que requiere un token de GitHub (permiso «Actions: read & write» solo sobre este repo) guardado como secret del Worker, nunca en el repositorio. Mientras tanto, plan B a mano: Actions → registro → Run workflow (vacío) ~4:30 y ~15:15 (acepta arrancar hasta 45 min antes de la ventana).
  - **Mié 2-dic mañana: tampoco hubo corrida** (0 de 6 intentos, 4:17–6:47). Desde el cambio de horarios del mar 1-dic 10:35 GitHub no ha lanzado ninguna corrida programada (0 de 10), aunque el YAML es válido (12 crons, verificado con `yaml.safe_load`), el workflow figura `active` y no hay corridas fallidas. Hipótesis: GitHub no re-registró el `schedule` tras el cambio (arreglo conocido: Actions → registro → ··· → *Disable workflow* y luego *Enable*). En cualquier caso, `schedule` no sirve como base: pasar a Cloudflare.
  - Datos que sí hay: lun 30-nov tarde (desde 17:51) y mar 1-dic mañana. Perdidos: lun mañana, mar tarde, mié mañana (salvo corrida manual).
  - Si los retrasos de GitHub siguen: disparar `workflow_dispatch` desde un Cron Trigger de Cloudflare Workers (gratis), que es puntual.
- Para revisar sin `gh` (no está instalado): la API pública `https://api.github.com/repos/s4mesag/tm-horarios/actions/runs` muestra corridas y pasos (los logs piden autenticación). Los temas de ntfy se pueden consultar con `?poll=1&since=<epoch>` (caché de ~12 h).

## Pendientes (en orden)
1. **Ya (2-dic): Cloudflare Worker con Cron Trigger** que llame a `workflow_dispatch` de `registro.yml` a las ~4:30 y ~15:15 (lun–vie, hora Bogotá = UTC-5). El usuario debe crear: cuenta Cloudflare gratis (sin tarjeta) y un token *fine-grained* de GitHub solo para este repo con permiso «Actions: read and write», guardado como secret del Worker. Mantener los `schedule` de GitHub como respaldo (la concurrencia evita duplicados). Mientras tanto, el usuario puede apagar y prender el workflow y lanzarlo a mano.
1b. Confirmar con el usuario si ve la pregunta de las 6:20 / 16:40 (ahora con prioridad alta) y si entiende que hay que tocar un botón. Verificar que los arranques de respaldo funcionen (cada turno debe empezar antes de la ventana) y que, al tocar un botón, los avisos coincidan con el bus real.
2. Tras ~1 semana de lunes a viernes: tablas de calibración por tramo de 500 m, día y franja a partir de `datos/pasos`; medir el error de la ETA (predecir con la posición de un bus y comparar con su cruce real por la parada); usarlas en el vigilante.
3. Puente Cloudflare, app web, transbordos y alternativas. La app también debe partir de «hoy voy / hoy no» (el usuario no viaja todos los días): por defecto silencio, y opciones solo cuando él dice que sale.
