/* GLUTEN service worker.
 *
 * Scope is deliberately narrow: only same-origin GET requests under /static/
 * are cached. Chat pages, /api/* and every authenticated response are passed
 * straight through, because a cached page or API body would be readable by the
 * next person who opens the app on a shared phone.
 */

const CACHE = 'gluten-static-v1';
const SHELL = [
  '/static/css/app.css',
  '/static/css/stitch.css',
  '/static/css/cinematic.css',
  '/static/img/genesis-mark.svg',
  '/static/img/icon-192.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

function isCacheableAsset(url) {
  return url.origin === self.location.origin && url.pathname.startsWith('/static/');
}

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (!isCacheableAsset(url)) return;

  event.respondWith(
    caches.match(req).then((hit) => hit || fetch(req).then((res) => {
      if (res && res.ok) {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(req, copy));
      }
      return res;
    })),
  );
});
