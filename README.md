# tm-horarios

Herramienta personal para saber cuándo salir hacia una estación de TransMilenio y no esperar el bus, usando los datos abiertos en tiempo real de TransMilenio S.A. (GTFS y GTFS-Realtime).

Los datos de `datos/` son posiciones de buses derivadas de esos datos abiertos. Datos de TRANSMILENIO S.A.

## Avisos por ntfy (vigilante)

El vigilante estima cuándo llega cada bus a tu parada y te avisa cuándo salir. Tus viajes **no** van en el repositorio: se guardan como GitHub Secrets (Settings → Secrets and variables → Actions).

- `NTFY_TEMA`: un tema de ntfy largo y difícil de adivinar (cualquiera que lo sepa puede leer los avisos). Suscríbete a él en la app ntfy del celular.
- `VIAJES`: JSON con tus viajes, por ejemplo:

```json
{"viajes": [{
  "nombre": "ida", "dias": [1, 2, 3, 4, 5], "desde": "HH:MM", "hasta": "HH:MM",
  "parada": [4.65844, -74.06206], "rutas": ["14053", "14054"],
  "caminata_min": 7, "acceso_min": 2, "colchon_min": 1, "aviso_min": 5,
  "max_avisos": 3, "sal_ya": true
}]}
```

`dias`: 1 = lunes … 7 = domingo. `rutas`: `route_id` que deben estar en `vigia/rutas.json`.

**Cómo avisa (modo `preguntar`, el de siempre):** al empezar tu horario llega **una** pregunta «¿vas hoy?» con tres botones: *Avísame ya*, *En 20 min* y *Hoy no*. Si no tocas nada, no llega nada más (útil los días que no vas). Si pides aviso, llegan como mucho: una confirmación con el bus que alcanzas, «sal en N min» (`aviso_min` antes) y, si `sal_ya` es `true`, «sal ya». Ahí termina ese viaje del día. Con `"modo": "siempre"` vuelve el comportamiento anterior: un aviso por bus durante toda la ventana.

Los botones publican en un tema de control (`NTFY_TEMA` + `-ctl`). Si tu celular no muestra los botones, puedes publicar ahí de otra forma, por ejemplo con un Atajo de iPhone que haga POST a `https://ntfy.sh/<tu tema>-ctl` con el texto `1 ahora`, `1 20` o `1 no` (1 = número del viaje en la lista).

**Cuándo corre:** de lunes a viernes, dentro del workflow `registro` (5:00–9:00 y 15:30–21:00, hora Bogotá); tu ventana `desde`–`hasta` debe caer ahí. En otro momento se lanza a mano el workflow `vigilante` (Actions → vigilante → Run workflow; también desde la app de GitHub): lanzarlo equivale a tocar «Avísame ya». La opción «prueba» envía un aviso de prueba con un botón y confirma si lo tocaste.

Prueba local sin enviar nada: `python vigia/vigilante.py --viajes viajes.local.json --todos --simular --ver` (los archivos `viajes*.json` están en `.gitignore`).

## App «¿Cuándo salgo?» (docs/)

Página web instalable en el celular (GitHub Pages, carpeta `docs/`). Eliges tu estación o paradero, las rutas que te sirven y cuánto caminas; la app muestra los próximos buses que alcanzas, con su código, la hora de llegada y cuándo salir. Los viajes se guardan solo en tu celular.

- **Ya me alisto**: cuenta regresiva en pantalla (la mantiene encendida y pita al momento de salir).
- **Avísame**: te llegan notificaciones de ntfy aunque cierres la app (lun–vie 5:00–9:00 y 15:30–21:00).

Necesita el puente de Cloudflare (`cloudflare/worker.js`), porque el navegador no puede leer el feed de TransMilenio directamente. Las estimaciones usan tiempos calibrados con los datos registrados (`vigia/calibracion.py`); su error se mide con `vigia/evaluar.py`.
