import { useEffect, useState } from 'react';

type UpdateListener = (waiting: ServiceWorker | null) => void;

let waitingWorker: ServiceWorker | null = null;
const listeners = new Set<UpdateListener>();

function notifyListeners() {
  for (const listener of listeners) listener(waitingWorker);
}

export function initPwa(): void {
  if (typeof window === 'undefined' || !('serviceWorker' in navigator)) return;
  if (import.meta.env.DEV) return;

  window.addEventListener('load', () => {
    navigator.serviceWorker
      .register('/sw.js', { scope: '/' })
      .then((registration) => {
        if (registration.waiting) {
          waitingWorker = registration.waiting;
          notifyListeners();
        }
        registration.addEventListener('updatefound', () => {
          const installing = registration.installing;
          if (!installing) return;
          installing.addEventListener('statechange', () => {
            if (installing.state === 'installed' && navigator.serviceWorker.controller) {
              waitingWorker = registration.waiting ?? installing;
              notifyListeners();
            }
          });
        });
      })
      .catch(() => {
        // Ignore registration error in unsupported/insecure contexts.
      });

    let refreshing = false;
    navigator.serviceWorker.addEventListener('controllerchange', () => {
      if (refreshing) return;
      refreshing = true;
      window.location.reload();
    });
  });
}

export function applyPwaUpdate(): void {
  if (waitingWorker) {
    waitingWorker.postMessage({ type: 'SKIP_WAITING' });
  } else {
    window.location.reload();
  }
}

export function usePwaStatus() {
  const [online, setOnline] = useState(() => (typeof navigator === 'undefined' ? true : navigator.onLine));
  const [updateAvailable, setUpdateAvailable] = useState(() => waitingWorker !== null);

  useEffect(() => {
    const onOnline = () => setOnline(true);
    const onOffline = () => setOnline(false);
    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);

    const listener: UpdateListener = (worker) => setUpdateAvailable(worker !== null);
    listeners.add(listener);
    listener(waitingWorker);

    return () => {
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
      listeners.delete(listener);
    };
  }, []);

  return { online, updateAvailable, applyUpdate: applyPwaUpdate };
}
