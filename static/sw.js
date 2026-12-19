const CACHE_NAME = "uob-proctor-pwa-v5";
const STATIC_ASSETS = [
  "/",
  "/static/css/style.css?v=14",
  "/static/js/app.js?v=14",
  "/static/images/icon-192.png",
  "/static/images/icon-512.png",
  "/static/images/apple-touch-icon.png",
  "/static/images/athena-code-logo.jpg?v=7",
  "/manifest.webmanifest"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      return Promise.allSettled(STATIC_ASSETS.map((url) => cache.add(url)));
    })
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);

  // Never cache API calls so schedules, auth, and notifications are always live
  if (url.pathname.startsWith("/api/")) {
    return;
  }

  // Network-first for navigation & static assets, fallback to cache if offline
  event.respondWith(
    fetch(req)
      .then((res) => {
        if (res && res.status === 200 && url.origin === self.location.origin) {
          const clone = res.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(req, clone));
        }
        return res;
      })
      .catch(() => caches.match(req))
  );
});

// Receive Web Push Notifications from server (even when app is closed!)
self.addEventListener("push", (event) => {
  let payload = {
    title: "إشعار اللجنة الامتحانية",
    body: "لديك تحديث جديد في جدول المراقبات الامتحانية.",
    url: "/"
  };
  if (event.data) {
    try {
      payload = { ...payload, ...event.data.json() };
    } catch (_) {
      payload.body = event.data.text();
    }
  }

  event.waitUntil(
    self.registration.showNotification(payload.title, {
      body: payload.body,
      icon: "/static/images/icon-192.png",
      badge: "/static/images/icon-192.png",
      dir: "rtl",
      lang: "ar",
      vibrate: [200, 100, 200],
      tag: payload.tag || "uob-exam-notif",
      renotify: true,
      data: { url: payload.url || "/" }
    })
  );
});

// Handle notification click: focus open app window or open it
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const targetUrl = (event.notification.data && event.notification.data.url) || "/";
  event.waitUntil(
    clients.matchAll({ type: "window", includeUncontrolled: true }).then((windowClients) => {
      for (const client of windowClients) {
        if ("focus" in client) {
          return client.focus();
        }
      }
      if (clients.openWindow) {
        return clients.openWindow(targetUrl);
      }
    })
  );
});
