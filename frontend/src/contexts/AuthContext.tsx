import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { AuthUser } from '../types';
import { authAPI, clearStoredToken, getStoredToken, setStoredToken } from '../services/api';

interface AuthContextValue {
  user: AuthUser | null;
  authLoading: boolean;
  isAuthenticated: boolean;
  isAdmin: boolean;
  login: (username: string, password: string) => Promise<{ success: boolean; error?: string }>;
  register: (payload: {
    username: string;
    password: string;
    nickname?: string;
    email?: string;
  }) => Promise<{ success: boolean; error?: string }>;
  logout: () => void;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [authLoading, setAuthLoading] = useState<boolean>(true);

  const refreshUser = useCallback(async () => {
    const token = getStoredToken();
    if (!token) {
      setUser(null);
      setAuthLoading(false);
      return;
    }
    try {
      const res = await authAPI.me();
      if (res.success && res.data) {
        setUser(res.data);
      } else {
        clearStoredToken();
        setUser(null);
      }
    } catch {
      clearStoredToken();
      setUser(null);
    } finally {
      setAuthLoading(false);
    }
  }, []);

  useEffect(() => {
    refreshUser();
    const handleUnauthorized = () => {
      clearStoredToken();
      setUser(null);
      setAuthLoading(false);
    };
    window.addEventListener('auth:unauthorized', handleUnauthorized);
    return () => window.removeEventListener('auth:unauthorized', handleUnauthorized);
  }, [refreshUser]);

  const login = useCallback(async (username: string, password: string) => {
    try {
      const res = await authAPI.login(username, password);
      if (res.success && res.data?.access_token && res.data?.user) {
        setStoredToken(res.data.access_token);
        setUser(res.data.user);
        return { success: true };
      }
      return { success: false, error: res.error || res.message || '登录失败' };
    } catch (err: any) {
      const detail = err?.response?.data?.detail || err?.message || '用户名或密码错误';
      return { success: false, error: String(detail) };
    }
  }, []);

  const register = useCallback(
    async (payload: { username: string; password: string; nickname?: string; email?: string }) => {
      try {
        const res = await authAPI.register(payload);
        if (res.success && res.data?.access_token && res.data?.user) {
          setStoredToken(res.data.access_token);
          setUser(res.data.user);
          return { success: true };
        }
        return { success: false, error: res.error || res.message || '注册失败' };
      } catch (err: any) {
        const detail = err?.response?.data?.detail || err?.message || '注册失败，请检查输入';
        return { success: false, error: String(detail) };
      }
    },
    [],
  );

  const logout = useCallback(() => {
    clearStoredToken();
    setUser(null);
  }, []);

  return (
    <AuthContext.Provider
      value={{
        user,
        authLoading,
        isAuthenticated: Boolean(user),
        isAdmin: user?.role === 'admin',
        login,
        register,
        logout,
        refreshUser,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = (): AuthContextValue => {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth 必须在 AuthProvider 内使用');
  }
  return ctx;
};
