const feedPath = '/vacancy-matches';

self.addEventListener('push', event => {
  if (!event.data) return;
  const { title, path, tag } = event.data.json();
  const destination = typeof path === 'string' && /^\/vacancy-matches(?:\?match=[0-9]{1,20})?$/.test(path)
    ? path : feedPath;
  event.waitUntil(self.registration.showNotification(title || 'Foundary', { tag, data: destination }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const path = event.notification.data;
  const destination = typeof path === 'string' && /^\/vacancy-matches(?:\?match=[0-9]{1,20})?$/.test(path)
    ? path : feedPath;
  event.waitUntil(self.clients.openWindow(destination));
});
