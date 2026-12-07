import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import { useQueryClient } from '@tanstack/react-query';

import { apiRequest, getAdminToken, onUnauthorized, setAdminToken } from '@/lib/api';
import type { AdminLoginResponse, CurrentAdminResponse } from '@/types/api';

interface AuthContextValue {
  admin: CurrentAdminResponse | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  login: (username: string, password: string) => Promise<void>;
  replaceSessionToken: (token: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [admin, setAdmin] = useState<CurrentAdminResponse | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(() => Boolean(getAdminToken()));

  const logout = useCallback(() => {
    setAdminToken(null);
    setAdmin(null);
    queryClient.clear();
  }, [queryClient]);

  useEffect(() => {
    return onUnauthorized(() => {
      setAdmin(null);
      queryClient.clear();
    });
  }, [queryClient]);

  useEffect(() => {
    const token = getAdminToken();
    if (!token) {
      setIsLoading(false);
      return;
    }
    let cancelled = false;
    apiRequest<CurrentAdminResponse>('/api/admin/auth/me')
      .then((me) => {
        if (!cancelled) {
          setAdmin(me);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setAdminToken(null);
          setAdmin(null);
        }
      })
      .finally(() => {
        if (!cancelled) {
          setIsLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const login = useCallback(async (username: string, password: string) => {
    const resp = await apiRequest<AdminLoginResponse>('/api/admin/auth/login', {
      method: 'POST',
      auth: false,
      body: { username, password },
    });
    setAdminToken(resp.access_token);
    const me = await apiRequest<CurrentAdminResponse>('/api/admin/auth/me');
    setAdmin(me);
  }, []);

  const replaceSessionToken = useCallback(async (token: string) => {
    setAdminToken(token);
    const me = await apiRequest<CurrentAdminResponse>('/api/admin/auth/me');
    setAdmin(me);
  }, []);

  const value = useMemo(
    () => ({
      admin,
      isLoading,
      isAuthenticated: Boolean(admin),
      login,
      replaceSessionToken,
      logout,
    }),
    [admin, isLoading, login, replaceSessionToken, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used within AuthProvider');
  }
  return ctx;
}
