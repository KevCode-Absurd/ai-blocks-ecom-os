/* AI Blocks D2C OS service worker: makes the console installable and lets the shell open without a network.
   It caches the app shell only: the page at "/", the content-named bundles at /b/<hash>.css|js, the icons, the
   manifest and any /static/ font. It never caches /api/, a POST or any other method, /login, /logout, /guide, a
   redirect or an error, so numbers, sign-in and actions always come from the server.
   Navigation to "/" is network first (the cached page is the offline fallback). Bundles are cache first: their name
   is their content hash. Change VERSION to drop every cached file on the next visit. */
const VERSION = "d2c-os-shell-1";
const STATIC = new Set(["/manifest.webmanifest", "/icon-192.png", "/icon-512.png", "/icon-maskable-512.png",
  "/apple-touch-icon.png", "/static/favicon.svg"]);
const BUNDLE = /^\/b\/[0-9a-f]+\.(?:css|js)$/;

const cacheable = (res) => res && res.ok && res.type === "basic" && !res.redirected;

/** Keep only the bundles the newest cached page names (old builds do not pile up), and fetch any it names that are
    not cached yet, so the shell opens offline after the first visit. */
async function prune(cache, html) {
  const keep = new Set((html.match(/\/b\/[0-9a-f]+\.(?:css|js)/g) || []));
  const have = new Set();
  for (const req of await cache.keys()) {
    const p = new URL(req.url).pathname;
    if (!BUNDLE.test(p)) continue;
    if (keep.has(p)) have.add(p); else await cache.delete(req);
  }
  for (const p of keep) {
    if (have.has(p)) continue;
    try { const res = await fetch(p, { credentials: "same-origin" }); if (cacheable(res)) await cache.put(p, res); } catch (e) { /* next visit */ }
  }
}

async function savePage(res) {
  const cache = await caches.open(VERSION);
  await cache.put("/", res.clone());
  await prune(cache, await res.text());
}

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    try {
      const res = await fetch("/", { credentials: "same-origin", cache: "no-store" });
      if (cacheable(res)) await savePage(res);
    } catch (e) { /* offline or signed out: the first online visit fills the cache */ }
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    for (const k of await caches.keys()) if (k !== VERSION) await caches.delete(k);
    await self.clients.claim();
  })());
});

async function networkFirstPage(request) {
  try {
    const res = await fetch(request);
    if (cacheable(res)) savePage(res.clone()).catch(() => {});
    return res;
  } catch (e) {
    const hit = await caches.match("/", { cacheName: VERSION });
    if (hit) return hit;
    throw e;
  }
}

async function cacheFirst(request) {
  const cache = await caches.open(VERSION);
  const hit = await cache.match(request);
  if (hit) return hit;
  const res = await fetch(request);
  if (cacheable(res)) cache.put(request, res.clone()).catch(() => {});
  return res;
}

async function staleWhileRevalidate(event) {
  const cache = await caches.open(VERSION);
  const hit = await cache.match(event.request);
  const fresh = fetch(event.request).then((res) => {
    if (cacheable(res)) cache.put(event.request, res.clone()).catch(() => {});
    return res;
  });
  if (hit) { event.waitUntil(fresh.catch(() => {})); return hit; }
  return fresh;
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  const p = url.pathname;
  if (p.startsWith("/api/")) return;
  if (p === "/logout") { event.waitUntil(caches.delete(VERSION)); return; }
  if (req.mode === "navigate") {
    if ((p === "/" || p === "/index.html") && !url.search) event.respondWith(networkFirstPage(req));
    return;
  }
  if (url.search) return;
  if (BUNDLE.test(p)) { event.respondWith(cacheFirst(req)); return; }
  if (STATIC.has(p) || (p.startsWith("/static/") && p.endsWith(".woff2"))) event.respondWith(staleWhileRevalidate(event));
});
