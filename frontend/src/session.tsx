import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import type { Session, User } from './api';

const storageKey = 'gymflow.session';
const SessionContext = createContext<{
  session: Session | null;
  setSession: (session: Session | null) => void;
  updateUser: (fields: Partial<User>) => void;
} | null>(null);

function savedSession(): Session | null {
  try {
    return JSON.parse(sessionStorage.getItem(storageKey) ?? 'null');
  } catch {
    return null;
  }
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [session, setState] = useState(savedSession);
  useEffect(() => {
    if (session) sessionStorage.setItem(storageKey, JSON.stringify(session));
    else sessionStorage.removeItem(storageKey);
  }, [session]);
  useEffect(() => {
    const expire = () => setState(null);
    window.addEventListener('gymflow:expired', expire);
    return () => window.removeEventListener('gymflow:expired', expire);
  }, []);
  return <SessionContext.Provider value={{ session, setSession: setState, updateUser: (fields) => {
    setState(current => current && { ...current, user: { ...current.user, ...fields } });
  } }}>{children}</SessionContext.Provider>;
}

export function useSession() {
  const context = useContext(SessionContext);
  if (!context) throw new Error('SessionProvider is required');
  return context;
}
