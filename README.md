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

`dias`: 1 = lunes … 7 = domingo. `rutas`: `route_id` que deben estar en `vigia/rutas.json`. Llega un aviso «sal en N min» cuando falten `aviso_min` minutos para salir y, si `sal_ya` es `true`, otro «sal ya» en el momento de salir.

**Cuándo corre:** de lunes a viernes, dentro del workflow `registro` (5:00–9:00 y 15:30–21:00, hora Bogotá); tu ventana `desde`–`hasta` debe caer ahí. En otro momento se lanza a mano el workflow `vigilante` (Actions → vigilante → Run workflow; también desde la app de GitHub). La opción «prueba» solo envía un aviso de prueba.

Prueba local sin enviar nada: `python vigia/vigilante.py --viajes viajes.local.json --todos --simular --ver` (los archivos `viajes*.json` están en `.gitignore`).
