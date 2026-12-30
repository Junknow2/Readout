const CACHE_NAME = 'readout-v23';
const inFlightAudioCaches = new Set();
const STATIC_ASSETS = [
  '/',
  '/manifest.json',
  '/static/icon.svg',
  '/static/css/style.css',
  '/static/js/app.js',
  '/static/manifest.json',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png'
];

// Install: Cache critical static assets
self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      console.log('[SW] Pre-caching static assets');
      return cache.addAll(STATIC_ASSETS);
    }).then(() => self.skipWaiting())
  );
});

// Activate: Clean up old caches
self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) => {
      return Promise.all(
        keys.map((key) => {
          if (key !== CACHE_NAME) {
            console.log('[SW] Deleting old cache:', key);
            return caches.delete(key);
          }
        })
      );
    }).then(() => self.clients.claim())
  );
});

// Helper: Handle HTTP Range requests for cached audio files using Blob slicing (low memory)
async function handleAudioRangeRequest(request, cache) {
  // Check if we have the full file in cache
  const cleanUrl = request.url.split('#')[0];
  const cachedResponse = await cache.match(cleanUrl);

  if (cachedResponse && cachedResponse.status === 200) {
    const rangeHeader = request.headers.get('range');
    const contentType = cachedResponse.headers.get('content-type') || 'audio/mpeg';
    if (!rangeHeader) {
      if (cachedResponse.headers.get('accept-ranges') === 'bytes') {
        return cachedResponse;
      }
      const headers = new Headers(cachedResponse.headers);
      headers.set('Accept-Ranges', 'bytes');
      return new Response(cachedResponse.body, {
        status: cachedResponse.status,
        statusText: cachedResponse.statusText,
        headers,
      });
    }

    const blob = await cachedResponse.blob();
    const totalBytes = blob.size;
    const match = /^bytes=(\d*)-(\d*)$/i.exec(rangeHeader.trim());
    if (!match) {
      return new Response(blob, {
        status: 200,
        statusText: 'OK',
        headers: {
          'Content-Type': contentType,
          'Content-Length': totalBytes.toString(),
          'Accept-Ranges': 'bytes',
        },
      });
    }

    const startStr = match[1];
    const endStr = match[2];
    let start;
    let end;
    if (startStr === '' && endStr !== '') {
      // Suffix byte range (e.g. bytes=-500)
      const suffixLen = parseInt(endStr, 10);
      start = Math.max(0, totalBytes - suffixLen);
      end = totalBytes - 1;
    } else {
      start = startStr === '' ? 0 : parseInt(startStr, 10);
      end = endStr ? Math.min(parseInt(endStr, 10), totalBytes - 1) : totalBytes - 1;
    }

    if (Number.isNaN(start) || Number.isNaN(end) || start < 0 || start >= totalBytes || end < start) {
      return new Response('', {
        status: 416,
        statusText: 'Requested Range Not Satisfiable',
        headers: { 'Content-Range': `bytes */${totalBytes}` }
      });
    }

    const slicedBlob = blob.slice(start, end + 1, contentType);
    return new Response(slicedBlob, {
      status: 206,
      statusText: 'Partial Content',
      headers: {
        'Content-Type': contentType,
        'Content-Range': `bytes ${start}-${end}/${totalBytes}`,
        'Content-Length': slicedBlob.size.toString(),
        'Accept-Ranges': 'bytes'
      }
    });
  }

  // Not in cache, try network and cache full 200 responses for next time
  try {
    const networkResponse = await fetch(request);
    if (networkResponse.status === 200) {
      cache.put(cleanUrl, networkResponse.clone()).catch(() => {});
    }
    return networkResponse;
  } catch (err) {
    console.error('[SW] Network fetch failed for audio and not in cache:', request.url, err);
    throw err;
  }
}

// Fetch routing
self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);

  // 1. Audio file requests (/audio/* and /api/radar/audio/*)
  // Online: bypass Service Worker so the browser uses native HTTP Range streaming directly.
  // Offline: fall back to CacheStorage Range handler.
  if (url.pathname.startsWith('/audio/') || url.pathname.startsWith('/api/radar/audio/')) {
    const isOffline = Boolean(self.navigator && self.navigator.onLine === false);
    if (!isOffline) {
      return;
    }
    event.respondWith(
      caches.open(CACHE_NAME).then((cache) => handleAudioRangeRequest(event.request, cache))
    );
    return;
  }

  // 2. API requests: Never cache non-GET or Curator APIs
  if (event.request.method !== 'GET') {
    return;
  }

  if (url.pathname.startsWith('/api/queue')) {
    event.respondWith(
      fetch(event.request)
        .then((networkResponse) => {
          if (networkResponse.ok) {
            const clone = networkResponse.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone));
          }
          return networkResponse;
        })
        .catch(() => {
          // Return cached queue when offline
          return caches.match(event.request);
        })
    );
    return;
  }

  if (url.pathname.startsWith('/api/')) {
    event.respondWith(fetch(event.request));
    return;
  }

  // 3. HTML navigation ('/'): Network First, fallback to Cache so asset version bumps apply immediately
  if (event.request.mode === 'navigate' || url.pathname === '/') {
    event.respondWith(
      fetch(event.request)
        .then((networkResponse) => {
          if (networkResponse.ok) {
            const clone = networkResponse.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone));
          }
          return networkResponse;
        })
        .catch(() => caches.match(event.request).then((res) => res || caches.match('/')))
    );
    return;
  }

  // 4. Static assets: Cache First, fallback to Network
  event.respondWith(
    caches.match(event.request).then((cachedResponse) => {
      if (cachedResponse) {
        // Fetch in background to update cache for next time (Stale-While-Revalidate)
        fetch(event.request)
          .then((networkResponse) => {
            if (networkResponse.ok) {
              caches.open(CACHE_NAME).then((cache) => cache.put(event.request, networkResponse));
            }
          })
          .catch(() => {});
        return cachedResponse;
      }
      return fetch(event.request);
    })
  );
});

// Listen for messages from client (e.g. pre-cache audio command)
self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'CACHE_AUDIO') {
    const audioUrl = event.data.url;
    if (!audioUrl || inFlightAudioCaches.has(audioUrl)) return;
    inFlightAudioCaches.add(audioUrl);
    caches.open(CACHE_NAME).then(async (cache) => {
      try {
        const match = await cache.match(audioUrl);
        if (match) {
          if (event.source) {
            event.source.postMessage({ type: 'AUDIO_CACHED', url: audioUrl });
          }
          return;
        }
        console.log('[SW] Pre-caching audio:', audioUrl);
        const resp = await fetch(audioUrl);
        if (resp.status === 200) {
          await cache.put(audioUrl, resp);
          // Notify client that caching succeeded
          if (event.source) {
            event.source.postMessage({ type: 'AUDIO_CACHED', url: audioUrl });
          }
        }
      } catch (err) {
        console.warn('[SW] Failed to pre-cache audio:', audioUrl, err);
      } finally {
        inFlightAudioCaches.delete(audioUrl);
      }
    });
  }
});
