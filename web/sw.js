// Bump ?v= here, in index.html and in app.js (sw register) with CACHE: Cloudflare edge-caches JS for 4 h.
// App shell cached for offline start; /api is always network (the page falls back to its saved timetables).
const CACHE = "yeg-v146";
const SHELL = ["./", "index.html", "style.css?v=146", "app.js?v=146", "manifest.webmanifest", "icon.svg", "cookie.svg"];

self.addEventListener("install", (e) => e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting())));
self.addEventListener("activate", (e) => e.waitUntil(
  caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/") || url.pathname === "/donate") return;
  // Network first so updates land. The saved copy when offline, when the site answers an error (a 5xx while online must
  // still open the saved timetables and the 31100 button), or after 3 s without an answer: the new copy then loads behind it.
  // A ?v= file never changes under its name, so its saved copy opens at once. A page with a ?query falls back to the saved app.
  const saved = () => caches.match(e.request).then((c) => c || (e.request.mode === "navigate" ? caches.match("./") : undefined));
  let stored;
  const net = fetch(e.request).then((r) => {
    if (r.ok) { const copy = r.clone(); stored = caches.open(CACHE).then((c) => c.put(e.request, copy)); } // an error page must not replace the offline copy
    return r;
  });
  e.waitUntil(net.then(() => stored).catch(() => {})); // keeps the worker alive until a late answer is saved
  const online = net.then((r) => (r.status >= 500 ? saved().then((c) => c || r) : r), () => saved().then((c) => c || Response.error()));
  const wait = new Promise((ok) => setTimeout(ok, url.searchParams.has("v") ? 0 : 3000));
  e.respondWith(Promise.race([online, wait.then(saved).then((c) => c || online)]));
});
