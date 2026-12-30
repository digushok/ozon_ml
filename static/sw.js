// Оболочка приложения: страница, стили, скрипт и иконки. Данные (/api) всегда с сервера, не кешируются.
const CACHE='ozonml-shell-v4'
const SHELL=['/','/style.css','/strict.css','/duo.css','/duo.js','/app.js','/adalerts.js','/manifest.webmanifest','/icons/icon-192.png','/icons/icon-512.png','/icons/favicon.ico']
self.addEventListener('install',e=>{e.waitUntil(caches.open(CACHE).then(c=>c.addAll(SHELL)).then(()=>self.skipWaiting()))})
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k!==CACHE).map(k=>caches.delete(k)))).then(()=>self.clients.claim()))})
self.addEventListener('fetch',e=>{
 const url=new URL(e.request.url)
 if(e.request.method!=='GET'||url.origin!==location.origin||url.pathname.startsWith('/api/'))return
 // Сначала сеть: после обновления сервера сразу новая версия; без сети — последняя сохранённая.
 const key=e.request.mode==='navigate'?'/':url.pathname
 e.respondWith(fetch(e.request).then(r=>{if(r.ok){const copy=r.clone();caches.open(CACHE).then(c=>c.put(key,copy))}return r})
  .catch(()=>caches.match(key).then(r=>r||new Response('Нет связи с сервером «Аналитики Ozon».',{status:503,headers:{'Content-Type':'text/plain; charset=utf-8'}}))))
})
