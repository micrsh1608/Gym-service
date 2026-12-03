/* GymFlow 2.0 Service Worker — strictly caches static UI shell assets ONLY.
 * NEVER caches /api/*, webhooks, email-token routes, QR codes, private avatars, or user data.
 */

const CACHE_VERSION = 'gymflow-static-v2.0.1';
const STATIC_PRECACHE = [
  '/manifest.webmanifest',
  '/icons/icon-192.png',
  '/icons/icon-512.png',
  '/icons/icon-maskable-512.png',
];

const NEVER_CACHE_PREFIXES = [
  '/api/',
  '/internal/',
  '/verify-email',
  '/reset-password',
];

function isCacheableStaticRequest(request) {
  if (request.method !== 'GET') return false;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return false;
  for (const prefix of NEVER_CACHE_PREFIXES) {
    if (url.pathname === prefix.replace(/\/$/, '') || url.pathname.startsWith(prefix)) {
      return false;
    }
  }
  if (
    url.pathname.startsWith('/assets/')
    || url.pathname.startsWith('/icons/')
    || url.pathname === '/manifest.webmanifest'
    || /^\/gym-[a-z0-9-]+\.(webp|png|jpg|jpeg|svg)$/i.test(url.pathname)
  ) {
    return true;
  }
  return false;
}

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_VERSION)
      .then((cache) => cache.addAll(STATIC_PRECACHE))
      .catch(() => undefined),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys.filter((key) => key !== CACHE_VERSION).map((key) => caches.delete(key)),
      ))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SKIP_WAITING') {
    self.skipWaiting();
  }
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (!isCacheableStaticRequest(request)) {
    // Always bypass Cache Storage for API, auth, QR, avatars, HTML navigations, and mutations.
    return;
  }

  event.respondWith(
    caches.open(CACHE_VERSION).then(async (cache) => {
      const cached = await cache.match(request);
      if (cached) return cached;
      const response = await fetch(request);
      if (response.ok && response.type === 'basic') {
        const cc = (response.headers.get('Cache-Control') || '').toLowerCase();
        if (!cc.includes('no-store') && !cc.includes('private')) {
          cache.put(request, response.clone()).catch(() => undefined);
        }
      }
      return response;
    }),
  );
});
