'use client';

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import {
  clearApiCache,
  getHealth,
  getMe,
  getStoredToken,
  listFindings,
  login as apiLogin,
  resolveApiBaseUrl,
  setStoredApiUrl,
  setStoredToken,
  signup as apiSignup,
} from '@/lib/api';
import type {
  HealthResponse,
  MotionMode,
  SignupResponse,
  ThemeMode,
  ToastItem,
  TokenResponse,
  UserLogin,
  UserResponse,
  UserSignup,
} from '@/lib/types';

export const THEME_STORAGE_KEY = 'agentswarm-saas-v4-theme';
export const MOTION_STORAGE_KEY = 'agentswarm-saas-v4-motion';

export interface AppContextValue {
  theme: ThemeMode;
  motion: MotionMode;
  apiUrl: string;
  backendOnline: boolean | null;
  backendHealth: HealthResponse | null;
  liveFindingsCount: number | null;
  user: UserResponse | null;
  token: string | null;
  authLoading: boolean;
  toasts: ToastItem[];
  cmdkOpen: boolean;
  authOpen: boolean;
  authRedirectTo: string;
  objectives: string[];
  toggleTheme: () => void;
  setTheme: (next: ThemeMode) => void;
  toggleMotion: () => void;
  setApiUrl: (next: string) => void;
  refreshBackendStatus: () => Promise<boolean>;
  showToast: (message: string) => void;
  openCmdk: () => void;
  closeCmdk: () => void;
  openAuth: (nextPath?: string) => void;
  closeAuth: () => void;
  loginWithApi: (credentials: UserLogin) => Promise<UserResponse>;
  signupWithApi: (payload: UserSignup) => Promise<SignupResponse>;
  completeAuthSession: (res: TokenResponse) => UserResponse;
  logout: () => void;
  addObjective: (objective: string) => void;
  removeObjective: (index: number) => void;
  setObjectives: (next: string[]) => void;
}

const AppContext = createContext<AppContextValue | null>(null);

function syncThemeToDom(theme: ThemeMode): void {
  if (typeof document === 'undefined') return;
  document.documentElement.setAttribute('data-theme', theme);
  document.documentElement.style.colorScheme = theme;
  const meta = document.getElementById('meta-theme-color');
  if (meta) {
    meta.setAttribute('content', theme === 'dark' ? '#0A0B0E' : '#FBF9F6');
  }
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Ignore storage errors
  }
}

function syncMotionToDom(motion: MotionMode): void {
  if (typeof document === 'undefined') return;
  document.documentElement.setAttribute('data-motion', motion);
  try {
    window.localStorage.setItem(MOTION_STORAGE_KEY, motion);
  } catch {
    // Ignore storage errors
  }
}

export function AppProvider({ children }: { children: React.ReactNode }) {
  const [theme, setThemeState] = useState<ThemeMode>('light');
  const [motion, setMotionState] = useState<MotionMode>('running');
  const [apiUrl, setApiUrlState] = useState<string>('http://localhost:8000');
  const [backendOnline, setBackendOnline] = useState<boolean | null>(null);
  const [backendHealth, setBackendHealth] = useState<HealthResponse | null>(null);
  const [liveFindingsCount, setLiveFindingsCount] = useState<number | null>(null);
  const [user, setUser] = useState<UserResponse | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [authLoading, setAuthLoading] = useState<boolean>(true);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [cmdkOpen, setCmdkOpen] = useState<boolean>(false);
  const [authOpen, setAuthOpen] = useState<boolean>(false);
  const [authRedirectTo, setAuthRedirectTo] = useState<string>('/app');
  const [objectives, setObjectivesState] = useState<string[]>([]);

  const toastTimersRef = useRef<Map<string, ReturnType<typeof setTimeout>>>(new Map());

  const showToast = useCallback((message: string) => {
    const id = `toast-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    setToasts((prev) => [...prev, { id, message }]);
    const timer = setTimeout(() => {
      setToasts((prev) => prev.filter((item) => item.id !== id));
      toastTimersRef.current.delete(id);
    }, 3200);
    toastTimersRef.current.set(id, timer);
  }, []);

  useEffect(() => {
    const timers = toastTimersRef.current;
    return () => {
      timers.forEach((timer) => clearTimeout(timer));
      timers.clear();
    };
  }, []);

  const syncLiveFindingsCount = useCallback(async (targetUrl: string) => {
    try {
      const list = await listFindings({ skipCache: true }, targetUrl);
      setLiveFindingsCount(Array.isArray(list) ? list.length : 0);
    } catch {
      // Keep prior count when findings fetch fails
    }
  }, []);

  const probeBackend = useCallback(async (targetUrl: string): Promise<boolean> => {
    try {
      const health = await getHealth(targetUrl);
      setBackendOnline(true);
      setBackendHealth(health);
      return true;
    } catch {
      setBackendOnline(false);
      setBackendHealth(null);
      return false;
    }
  }, []);

  const refreshBackendStatus = useCallback(async (): Promise<boolean> => {
    const ok = await probeBackend(apiUrl);
    if (ok && (token || getStoredToken())) {
      void syncLiveFindingsCount(apiUrl);
    }
    return ok;
  }, [apiUrl, probeBackend, syncLiveFindingsCount, token]);

  useEffect(() => {
    const onUnauthorized = () => {
      setStoredToken(null);
      setToken(null);
      setUser(null);
      setLiveFindingsCount(null);
      clearApiCache();
      showToast('Session expired — please sign in again');
    };
    window.addEventListener('agentswarm:unauthorized', onUnauthorized);
    return () => window.removeEventListener('agentswarm:unauthorized', onUnauthorized);
  }, [showToast]);

  useEffect(() => {
    let initialTheme: ThemeMode = 'light';
    let initialMotion: MotionMode = 'running';
    try {
      const savedTheme = window.localStorage.getItem(THEME_STORAGE_KEY);
      if (savedTheme === 'dark' || savedTheme === 'light') {
        initialTheme = savedTheme;
      } else if (document.documentElement.getAttribute('data-theme') === 'dark') {
        initialTheme = 'dark';
      }
      const savedMotion = window.localStorage.getItem(MOTION_STORAGE_KEY);
      if (savedMotion === 'paused' || savedMotion === 'running') {
        initialMotion = savedMotion;
      } else if (document.documentElement.getAttribute('data-motion') === 'paused') {
        initialMotion = 'paused';
      }
    } catch {
      // Ignore storage read errors
    }

    setThemeState(initialTheme);
    setMotionState(initialMotion);
    syncThemeToDom(initialTheme);
    syncMotionToDom(initialMotion);

    const resolvedUrl = resolveApiBaseUrl();
    setApiUrlState(resolvedUrl);

    let cancelled = false;

    void getHealth(resolvedUrl)
      .then((health) => {
        if (cancelled) return;
        setBackendOnline(true);
        setBackendHealth(health);
      })
      .catch(() => {
        if (cancelled) return;
        setBackendOnline(false);
        setBackendHealth(null);
      });

    const storedToken = getStoredToken();
    if (storedToken) {
      setToken(storedToken);
      getMe(resolvedUrl)
        .then((me) => {
          if (cancelled) return;
          setUser(me);
          void syncLiveFindingsCount(resolvedUrl);
        })
        .catch(() => {
          if (cancelled) return;
          setStoredToken(null);
          setToken(null);
          setUser(null);
          setLiveFindingsCount(null);
        })
        .finally(() => {
          if (!cancelled) setAuthLoading(false);
        });
    } else {
      setAuthLoading(false);
    }

    return () => {
      cancelled = true;
    };
  }, [syncLiveFindingsCount]);

  const setTheme = useCallback((next: ThemeMode) => {
    const clean: ThemeMode = next === 'dark' ? 'dark' : 'light';
    setThemeState(clean);
    syncThemeToDom(clean);
  }, []);

  const toggleTheme = useCallback(() => {
    setThemeState((prev) => {
      const next: ThemeMode = prev === 'light' ? 'dark' : 'light';
      syncThemeToDom(next);
      showToast(`Theme switched to ${next === 'light' ? 'Warm Porcelain Light' : 'Warm Obsidian Dark'}`);
      return next;
    });
  }, [showToast]);

  const toggleMotion = useCallback(() => {
    setMotionState((prev) => {
      const next: MotionMode = prev === 'running' ? 'paused' : 'running';
      syncMotionToDom(next);
      return next;
    });
  }, []);

  const setApiUrl = useCallback(
    (next: string) => {
      const cleaned = next.trim().replace(/\/+$/, '');
      setStoredApiUrl(cleaned || null);
      const targetUrl = cleaned || resolveApiBaseUrl();
      setApiUrlState(targetUrl);
      clearApiCache();
      void probeBackend(targetUrl).then((ok) => {
        if (ok && getStoredToken()) void syncLiveFindingsCount(targetUrl);
      });
    },
    [probeBackend, syncLiveFindingsCount],
  );

  const openCmdk = useCallback(() => setCmdkOpen(true), []);
  const closeCmdk = useCallback(() => setCmdkOpen(false), []);
  const openAuth = useCallback((nextPath?: string) => {
    const safeNext =
      typeof nextPath === 'string' && nextPath.startsWith('/app') ? nextPath : '/app';
    setAuthRedirectTo(safeNext);
    setAuthOpen(true);
  }, []);
  const closeAuth = useCallback(() => setAuthOpen(false), []);

  const completeAuthSession = useCallback(
    (res: TokenResponse): UserResponse => {
      clearApiCache();
      setStoredToken(res.access_token);
      setToken(res.access_token);
      setUser(res.user);
      void syncLiveFindingsCount(apiUrl);
      return res.user;
    },
    [apiUrl, syncLiveFindingsCount],
  );

  const loginWithApi = useCallback(
    async (credentials: UserLogin): Promise<UserResponse> => {
      const res = await apiLogin(credentials, apiUrl);
      return completeAuthSession(res);
    },
    [apiUrl, completeAuthSession],
  );

  const signupWithApi = useCallback(
    async (payload: UserSignup): Promise<SignupResponse> => {
      const res = await apiSignup(payload, apiUrl);
      if (res.access_token && res.user) {
        completeAuthSession({
          access_token: res.access_token,
          token_type: res.token_type ?? 'bearer',
          user: res.user,
        });
      }
      return res;
    },
    [apiUrl, completeAuthSession],
  );

  const logout = useCallback(() => {
    clearApiCache();
    setStoredToken(null);
    setToken(null);
    setUser(null);
    setLiveFindingsCount(null);
    showToast('Signed out of AgentSwarm');
  }, [showToast]);

  const addObjective = useCallback((objective: string) => {
    const trimmed = objective.trim();
    if (!trimmed) return;
    setObjectivesState((prev) => [...prev, trimmed]);
  }, []);

  const removeObjective = useCallback((index: number) => {
    setObjectivesState((prev) => prev.filter((_, idx) => idx !== index));
  }, []);

  const setObjectives = useCallback((next: string[]) => {
    setObjectivesState([...next]);
  }, []);

  const value = useMemo<AppContextValue>(
    () => ({
      theme,
      motion,
      apiUrl,
      backendOnline,
      backendHealth,
      liveFindingsCount,
      user,
      token,
      authLoading,
      toasts,
      cmdkOpen,
      authOpen,
      authRedirectTo,
      objectives,
      toggleTheme,
      setTheme,
      toggleMotion,
      setApiUrl,
      refreshBackendStatus,
      showToast,
      openCmdk,
      closeCmdk,
      openAuth,
      closeAuth,
      loginWithApi,
      signupWithApi,
      completeAuthSession,
      logout,
      addObjective,
      removeObjective,
      setObjectives,
    }),
    [
      theme,
      motion,
      apiUrl,
      backendOnline,
      backendHealth,
      liveFindingsCount,
      user,
      token,
      authLoading,
      toasts,
      cmdkOpen,
      authOpen,
      authRedirectTo,
      objectives,
      toggleTheme,
      setTheme,
      toggleMotion,
      setApiUrl,
      refreshBackendStatus,
      showToast,
      openCmdk,
      closeCmdk,
      openAuth,
      closeAuth,
      loginWithApi,
      signupWithApi,
      completeAuthSession,
      logout,
      addObjective,
      removeObjective,
      setObjectives,
    ],
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) {
    throw new Error('useApp must be used within AppProvider');
  }
  return ctx;
}
