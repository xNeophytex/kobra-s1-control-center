/* KOBRA S1 Control Center – Service Worker (Welle 5)
 * Cacht nur die App-Shell (HTML/CSS/JS/Icons). Keine API-Daten, keine
 * WebSocket-Verbindungen. Offline zeigt die App den letzten bekannten
 * Stand, klar als solcher gekennzeichnet.
 */
"use strict";

var CACHE_NAME = "kobra-shell-v1";

var PRECACHE = [
  "/",
  "/index.html",
  "/manifest.webmanifest",
  "/assets/styles.css",
  "/assets/camera.css",
  "/assets/filament.css",
  "/assets/library.css",
  "/assets/history.css",
  "/assets/comfort.css",
  "/assets/templates.css",
  "/assets/diag.css",
  "/assets/api.js",
  "/assets/app.js",
  "/assets/views/manifest.js",
  "/assets/views/placeholder.js",
  "/assets/views/dashboard.js",
  "/assets/views/control.js",
  "/assets/views/camera.js",
  "/assets/views/filament.js",
  "/assets/views/ace.js",
  "/assets/views/files.js",
  "/assets/views/queue.js",
  "/assets/views/settings.js",
  "/assets/views/diagnostics.js",
  "/assets/views/history.js",
  "/assets/views/stats.js",
  "/assets/views/maintenance.js",
  "/assets/views/notifications.js",
  "/assets/views/templates.js",
  "/assets/views/profiles.js",
  "/assets/icons/icon-192.png",
  "/assets/icons/icon-512.png",
  "/assets/icons/icon.svg"
];

self.addEventListener("install", function (event) {
  event.waitUntil(
    caches.open(CACHE_NAME).then(function (cache) {
      return cache.addAll(PRECACHE).catch(function () {
        // Fehlt eine einzelne Datei, werden die übrigen trotzdem gecacht.
        return Promise.all(PRECACHE.map(function (url) {
          return cache.add(url).catch(function () { return null; });
        }));
      });
    }).then(function () {
      return self.skipWaiting();
    })
  );
});

self.addEventListener("activate", function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(keys.map(function (key) {
        if (key.indexOf("kobra-") === 0 && key !== CACHE_NAME) {
          return caches.delete(key);
        }
        return null;
      }));
    }).then(function () {
      return self.clients.claim();
    })
  );
});

function isStaticAsset(pathname) {
  return /\.(?:js|css|png|svg|ico|webmanifest)$/.test(pathname);
}

self.addEventListener("fetch", function (event) {
  var req = event.request;
  if (req.method !== "GET") return;
  var url;
  try {
    url = new URL(req.url);
  } catch (e) {
    return;
  }
  if (url.origin !== self.location.origin) return;
  // API und WebSocket nie abfangen oder cachen.
  if (url.pathname === "/api" || url.pathname.indexOf("/api/") === 0) return;
  if (url.pathname === "/ws" || url.pathname.indexOf("/ws/") === 0) return;
  if (url.pathname === "/sw.js") return;

  if (req.mode === "navigate") {
    // Network-first: frische Seite, offline die zuletzt gecachte Hülle.
    event.respondWith(
      fetch(req).then(function (res) {
        if (res && res.ok) {
          var copy = res.clone();
          caches.open(CACHE_NAME).then(function (cache) {
            cache.put("/index.html", copy).catch(function () { /* egal */ });
          });
        }
        return res;
      }).catch(function () {
        return caches.match("/index.html").then(function (hit) {
          return hit || caches.match("/");
        });
      })
    );
    return;
  }

  if (!isStaticAsset(url.pathname)) return;

  // Statische Dateien: network-first mit Cache-Fallback.
  event.respondWith(
    fetch(req).then(function (res) {
      if (res && res.ok && res.type === "basic") {
        var copy = res.clone();
        caches.open(CACHE_NAME).then(function (cache) {
          cache.put(req, copy).catch(function () { /* egal */ });
        });
      }
      return res;
    }).catch(function () {
      return caches.match(req).then(function (hit) {
        return hit || Response.error();
      });
    })
  );
});
