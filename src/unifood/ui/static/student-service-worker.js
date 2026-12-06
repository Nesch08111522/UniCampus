const CACHE_NAME = "unifood-student-shell-v9";
const SHELL_ASSETS = [
  "/estudiantes/",
  "/estudiantes/manifest.webmanifest",
  "/static/app.css",
  "/static/app.js",
  "/static/student-pwa.js",
  "/static/assets/campus-food-hero.jpg",
  "/static/assets/campus-lunch.png",
  "/static/assets/unifood-pwa-192.png",
  "/static/assets/unifood-pwa-512.png",
];
const STATIC_ASSETS = new Set(SHELL_ASSETS.filter((path) => path.startsWith("/static/")));

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(SHELL_ASSETS))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys.filter((key) => key.startsWith("unifood-student-shell-") && key !== CACHE_NAME)
          .map((key) => caches.delete(key)),
      ))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin) return;

  if (request.mode === "navigate" && url.pathname === "/estudiantes/") {
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response.ok && response.type === "basic") {
            const copy = response.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put("/estudiantes/", copy));
          }
          return response;
        })
        .catch(() => caches.match("/estudiantes/")),
    );
    return;
  }

  if (STATIC_ASSETS.has(url.pathname) || url.pathname === "/estudiantes/manifest.webmanifest") {
    event.respondWith(
      caches.match(request).then((cached) => {
        if (cached) return cached;
        return fetch(request).then((response) => {
          if (response.ok && response.type === "basic") {
            const copy = response.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));
          }
          return response;
        });
      }),
    );
  }
  // API, identidad, pedidos, credenciales QR y páginas privadas quedan siempre en red.
});
