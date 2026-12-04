// Minimal PWA service worker for installability (always passes network API calls through)
self.addEventListener("install", (event) => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("fetch", (event) => {
  // Pass through directly so SSE, portal previews, and live API calls stay fresh
});
