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
- Datos de calibración hasta ahora: solo `datos/pasos/2026-11-28` (228 cruces, un sábado de noche): no alcanza para calibrar.

## Pendientes (en orden)
1. Usuario: correr «prueba» otra vez para ver «Viajes leídos: 2» y, sobre todo, **si los botones de ntfy aparecen y funcionan en iPhone** (la doc de ntfy no lo aclara). Si no funcionan: alternativa con un Atajo de iPhone que publique en `NTFY_TEMA-ctl`.
2. Lunes 30-nov-2026: primer día real (registro 5:00–9:00 y 15:30–21:00). Revisar que las corridas terminen bien (`avisos=N` en el log), que llegue la pregunta y que, al tocar un botón, los avisos coincidan con el bus real.
3. Tras ~1 semana de lunes a viernes: tablas de calibración por tramo de 500 m, día y franja a partir de `datos/pasos`; medir el error de la ETA (predecir con la posición de un bus y comparar con su cruce real por la parada); usarlas en el vigilante.
4. Puente Cloudflare, app web, transbordos y alternativas. La app también debe partir de «hoy voy / hoy no» (el usuario no viaja todos los días): por defecto silencio, y opciones solo cuando él dice que sale.
