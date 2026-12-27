// Shows the studio's notifications, also while the app is closed. It keeps no pages or files.
"use strict";

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

// Every message must show something: iPhones stop notifications from an app that stays silent.
self.addEventListener("push", (e) => {
  let note = {};
  try { note = e.data.json(); } catch { /* shown without details */ }
  e.waitUntil(self.registration.showNotification(note.title || "iNK Studio", {
    body: note.body || "", tag: note.tag || "ink", renotify: true,
    icon: "/static/icon-180.png", data: { url: note.url || "/#/home" },
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const { url } = e.notification.data;
  e.waitUntil((async () => {
    const [open] = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    if (!open) return self.clients.openWindow(url);
    open.postMessage({ open: url });  // the page asks first when an edit is not saved
    return open.focus();
  })());
});
