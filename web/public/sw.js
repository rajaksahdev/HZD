// HazardLens service worker (Stage 18): shows alert notifications sent by web push.
// Served at /sw.js so its scope is the whole map. The payload comes from delivery/channels.py
// (push_payload): title, body, tag (the alert id, so an update or cancel replaces the earlier
// notification), sequence, lang, url and test.

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (e) {
    data = { title: "HazardLens", body: event.data ? event.data.text() : "" };
  }
  const title = data.title || "HazardLens";
  const options = {
    body: data.body || "",
    tag: data.tag || "hazardlens",
    renotify: true,
    lang: data.lang || "en",
    data: { url: data.url || "/", sequence: data.sequence || 0, test: !!data.test },
  };
  event.waitUntil(
    (async () => {
      // A message older than the one already shown for this alert is dropped (Stage 13 rule).
      const shown = await self.registration.getNotifications({ tag: options.tag });
      if (shown.some((n) => (n.data?.sequence || 0) > options.data.sequence)) return;
      await self.registration.showNotification(title, options);
      for (const client of await self.clients.matchAll({ type: "window" })) {
        client.postMessage({ type: "hazardlens-push", title, ...data });
      }
    })(),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = event.notification.data?.url || "/";
  event.waitUntil(
    (async () => {
      const open = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      for (const client of open) {
        if ("focus" in client) {
          client.navigate(url);
          return client.focus();
        }
      }
      return self.clients.openWindow(url);
    })(),
  );
});
