// Service worker — makes Willow Village installable and delivers Web Push.
self.addEventListener("install", function (e) { self.skipWaiting(); });
self.addEventListener("activate", function (e) { self.clients.claim(); });
self.addEventListener("fetch", function (e) { /* pass through to network */ });

// Out-of-app + lock-screen notifications.
self.addEventListener("push", function (e) {
  var d = {};
  try { d = e.data ? e.data.json() : {}; } catch (err) { d = { body: (e.data && e.data.text()) || "" }; }
  var title = d.title || "Willow Village";
  e.waitUntil(self.registration.showNotification(title, {
    body: d.body || "",
    icon: "/static/icons/apple-touch-icon.png",
    badge: "/static/icons/favicon.png",
    data: { url: d.url || "/app/" },
    tag: d.tag || undefined
  }));
});

// Tapping a notification focuses the app (or opens it) at the right page.
self.addEventListener("notificationclick", function (e) {
  e.notification.close();
  var url = (e.notification.data && e.notification.data.url) || "/app/";
  e.waitUntil(clients.matchAll({ type: "window", includeUncontrolled: true }).then(function (list) {
    for (var i = 0; i < list.length; i++) {
      if ("focus" in list[i]) { list[i].navigate(url); return list[i].focus(); }
    }
    if (clients.openWindow) return clients.openWindow(url);
  }));
});
