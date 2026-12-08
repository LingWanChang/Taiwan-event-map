// Service Worker：讓網頁可以「加到主畫面」當 APP 用，並在沒網路時顯示上次看過的畫面
// 策略：網路優先（每次都拿最新資料），連不上網才用快取
const CACHE = 'event-map-v1';

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  // 只快取自己網站的檔案和 Leaflet 程式庫；地圖圖磚、活動圖片不快取（太多）
  const cacheable = url.origin === location.origin || url.hostname === 'cdnjs.cloudflare.com';
  if (!cacheable) return;
  e.respondWith(
    fetch(req)
      .then(res => {
        if (res.ok) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(req, copy)); }
        return res;
      })
      .catch(() => caches.match(req))
  );
});
