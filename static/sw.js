/* malaeb service worker.
   Caches ONLY the app shell: the offline page and files under /static/.
   Everything else (every page, every booking read or write, every POST) goes straight to the
   network and is never stored. If the network is down, a page navigation shows /offline. */
"use strict";
var VERSION = "v1";
var SHELL = "malaeb-shell-" + VERSION;
var PRECACHE = [
  "/offline", "/static/app.css", "/static/app.js", "/static/theme.js", "/static/pwa.js", "/static/logo.svg",
  "/static/icon-192.png", "/static/NotoSansArabic-Regular.woff", "/static/NotoSansArabic-Medium.woff",
  "/static/NotoSansArabic-SemiBold.woff", "/static/NotoSansArabic-Bold.woff", "/static/NotoSansArabic-ExtraBold.woff"
];

self.addEventListener("install", function (e) {
  e.waitUntil(caches.open(SHELL).then(function (c) {
    return Promise.all(PRECACHE.map(function (u) {
      return fetch(u, { cache: "reload", credentials: "same-origin" }).then(function (r) {
        if (!r.ok) throw new Error(u + " " + r.status);
        return c.put(u, r);
      });
    }));
  }).then(function () { return self.skipWaiting(); }));
});

self.addEventListener("activate", function (e) {
  e.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k.indexOf("malaeb-shell-") === 0 && k !== SHELL; })
      .map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});

self.addEventListener("fetch", function (e) {
  var req = e.request;
  if (req.method !== "GET") return;                      // bookings and every other write: network only
  var url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (req.mode === "navigate") {                         // pages (incl. all booking data): network only
    e.respondWith(fetch(req).catch(function () {
      return caches.match("/offline").then(function (r) {
        return r || new Response("لا يوجد اتصال بالإنترنت.", { status: 503, headers: { "Content-Type": "text/plain; charset=utf-8" } });
      });
    }));
    return;
  }
  if (url.pathname.indexOf("/static/") === 0) {          // shell assets: fresh when online, cached copy when offline
    e.respondWith(fetch(req).then(function (r) {
      if (r.ok) { var copy = r.clone(); caches.open(SHELL).then(function (c) { c.put(req, copy); }); }
      return r;
    }).catch(function () {
      return caches.match(req).then(function (r) { return r || Response.error(); });
    }));
  }
  // anything else: not intercepted
});
