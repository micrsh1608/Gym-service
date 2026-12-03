import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { registerSessionRefresher, type Session, type User } from './api';

type AuthBroadcast =
  | { type: 'session'; session: Session; syncedAt: number }
  | { type: 'logout'; syncedAt: number };

const CHANNEL_NAME = 'gymflow-auth-sync';
const LOCK_NAME = 'gymflow-refresh-lock';
const RECENT_SYNC_MS = 4000;

let inFlightRefresh: Promise<Session | null> | null = null;
let lastBroadcastSession: { session: Session; syncedAt: number } | null = null;

function createChannel(): BroadcastChannel | null {
  try {
    return typeof BroadcastChannel !== 'undefined' ? new BroadcastChannel(CHANNEL_NAME) : null;
  } catch {
    return null;
  }
}

async function withRefreshLock<T>(task: () => Promise<T>): Promise<T> {
  const locks = typeof navigator !== 'undefined' ? navigator.locks : undefined;
  if (locks && typeof locks.request === 'function') {
    return locks.request(LOCK_NAME, task);
  }
  return task();
}

const SessionContext = createContext<{
  session: Session | null;
  ready: boolean;
  setSession: (session: Session | null) => void;
  updateUser: (fields: Partial<User>) => void;
  refreshNow: () => Promise<Session | null>;
  logout: () => Promise<void>;
  logoutAll: () => Promise<void>;
} | null>(null);

function clearPrivateClientState() {
  try {
    const keysToDelete: string[] = [];
    for (let i = 0; i < sessionStorage.length; i += 1) {
      const k = sessionStorage.key(i);
      if (k && k.startsWith('gymflow.')) keysToDelete.push(k);
    }
    for (const k of keysToDelete) sessionStorage.removeItem(k);
  } catch {
    // Ignore storage access restrictions.
  }
}

export function SessionProvider({ children }: { children: ReactNode }) {
  // Access tokens stay strictly in memory (never sessionStorage or localStorage).
  const [session, setState] = useState<Session | null>(null);
  const [ready, setReady] = useState(false);
  const channelRef = useRef<BroadcastChannel | null>(null);
  const sessionRef = useRef<Session | null>(null);
  sessionRef.current = session;

  const broadcast = useCallback((message: AuthBroadcast) => {
    try {
      channelRef.current?.postMessage(message);
    } catch {
      // Ignore BroadcastChannel errors in restricted contexts.
    }
  }, []);

  const setSession = useCallback((next: Session | null) => {
    setState(next);
    const now = Date.now();
    if (next) {
      lastBroadcastSession = { session: next, syncedAt: now };
      broadcast({ type: 'session', session: next, syncedAt: now });
    } else {
      lastBroadcastSession = null;
      broadcast({ type: 'logout', syncedAt: now });
    }
  }, [broadcast]);

  const refreshNow = useCallback(async (): Promise<Session | null> => {
    if (inFlightRefresh) return inFlightRefresh;
    inFlightRefresh = withRefreshLock(async () => {
      // If another tab just refreshed and broadcast the rotated token, reuse it instead of replaying!
      if (lastBroadcastSession && Date.now() - lastBroadcastSession.syncedAt < RECENT_SYNC_MS) {
        const synced = lastBroadcastSession.session;
        setState(synced);
        return synced;
      }
      try {
        const response = await fetch('/api/auth/refresh', {
          method: 'POST',
          credentials: 'include',
          headers: { Accept: 'application/json' },
        });
        if (!response.ok) {
          setState(null);
          lastBroadcastSession = null;
          return null;
        }
        const next: Session = await response.json();
        const now = Date.now();
        lastBroadcastSession = { session: next, syncedAt: now };
        setState(next);
        broadcast({ type: 'session', session: next, syncedAt: now });
        return next;
      } catch {
        return null;
      }
    }).finally(() => {
      inFlightRefresh = null;
    });
    return inFlightRefresh;
  }, [broadcast]);

  const logout = useCallback(async () => {
    const token = sessionRef.current?.access_token;
    clearPrivateClientState();
    try {
      await fetch('/api/auth/logout', {
        method: 'POST',
        credentials: 'include',
        keepalive: true,
        headers: token ? { Authorization: `Bearer ${token}` } : undefined,
      });
    } catch {
      // Clear local memory state even if offline.
    }
    setSession(null);
  }, [setSession]);

  const logoutAll = useCallback(async () => {
    const token = sessionRef.current?.access_token;
    clearPrivateClientState();
    if (token) {
      await fetch('/api/auth/logout-all', {
        method: 'POST',
        credentials: 'include',
        headers: { Authorization: `Bearer ${token}` },
      });
    }
    setSession(null);
  }, [setSession]);

  useEffect(() => {
    // Clean up any legacy v1.0.1 sessionStorage item so tokens never linger in storage.
    try {
      sessionStorage.removeItem('gymflow.session');
    } catch {
      // Ignore storage access errors.
    }

    const channel = createChannel();
    channelRef.current = channel;
    if (channel) {
      channel.onmessage = (event: MessageEvent<AuthBroadcast>) => {
        const payload = event.data;
        if (!payload) return;
        if (payload.type === 'session') {
          lastBroadcastSession = { session: payload.session, syncedAt: payload.syncedAt };
          setState(payload.session);
        } else if (payload.type === 'logout') {
          lastBroadcastSession = null;
          setState(null);
        }
      };
    }

    registerSessionRefresher(refreshNow);
    const expire = () => {
      lastBroadcastSession = null;
      setState(null);
    };
    window.addEventListener('gymflow:expired', expire);

    // Silent bootstrap from HttpOnly refresh cookie (skip only on email-token or public Kiosk terminal routes).
    const path = window.location.pathname;
    if (path.startsWith('/verify-email') || path.startsWith('/reset-password') || path === '/kiosk/gym' || path === '/kiosk/class') {
      setReady(true);
    } else {
      refreshNow().finally(() => setReady(true));
    }

    return () => {
      registerSessionRefresher(null);
      window.removeEventListener('gymflow:expired', expire);
      channel?.close();
      channelRef.current = null;
    };
  }, [refreshNow]);

  const updateUser = useCallback((fields: Partial<User>) => {
    setState(current => current && { ...current, user: { ...current.user, ...fields } });
  }, []);

  return (
    <SessionContext.Provider value={{ session, ready, setSession, updateUser, refreshNow, logout, logoutAll }}>
      {children}
    </SessionContext.Provider>
  );
}

export function useSession() {
  const context = useContext(SessionContext);
  if (!context) throw new Error('SessionProvider is required');
  return context;
}
