"use strict";

const CACHE_NAME = "central-admin-shell-v10";
const PUBLIC_SHELL = [
  "/",
  "/index.html",
  "/tienda.html",
  "/central.css",
  "/visual-refresh.css",
  "/admin-login.html",
  "/manifest.webmanifest",
  "/icon.svg",
  "/offline.html",
];

function isCacheableResponse(response) {
  return Boolean(response && response.ok && response.type === "basic");
}

async function saveToCache(request, response) {
  if (!isCacheableResponse(response)) return;
  const cache = await caches.open(CACHE_NAME);
  await cache.put(request, response.clone()).catch(() => {});
}

async function networkFirst(request, fallbackUrl) {
  try {
    const response = await fetch(request);
    await saveToCache(request, response);
    return response;
  } catch {
    const cached = await caches.match(request, { ignoreSearch: true });
    if (cached) return cached;

    if (fallbackUrl) {
      const fallback = await caches.match(fallbackUrl, { ignoreSearch: true });
      if (fallback) return fallback;
    }

    return Response.error();
  }
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then(async (cache) => {
      await Promise.allSettled(
        PUBLIC_SHELL.map((url) =>
          cache.add(new Request(url, { cache: "reload" })).catch(() => {})
        )
      );
      return self.skipWaiting();
    })
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith("central-admin-shell-") && key !== CACHE_NAME)
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  const url = new URL(request.url);

  if (request.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) return;

  const isNavigation =
    request.mode === "navigate" ||
    (request.headers.get("accept") || "").includes("text/html");

  if (isNavigation) {
    const fallback = url.pathname.startsWith("/admin") ? "/admin-login.html" : "/offline.html";
    event.respondWith(networkFirst(request, fallback));
    return;
  }

  event.respondWith(networkFirst(request));
});
