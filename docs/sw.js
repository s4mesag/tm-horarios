// Service worker: permite instalar la app y abrirla sin conexión (los buses en vivo sí necesitan red).
const VERSION = "tmh-v1";
const BASE = ["./", "index.html", "app.js", "motor.js", "gtfsrt.js", "manifest.webmanifest", "icono.svg", "icono-180.png", "icono-512.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(VERSION).then((c) => c.addAll(BASE)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;  // puente y ntfy: siempre a la red
  // Red primero (para tener la última versión y la calibración del día); caché si no hay conexión.
  e.respondWith(fetch(e.request).then((r) => {
    const copia = r.clone();
    caches.open(VERSION).then((c) => c.put(e.request, copia));
    return r;
  }).catch(() => caches.match(e.request)));
});
