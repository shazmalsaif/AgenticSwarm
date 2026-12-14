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
  getMe,
  getStoredToken,
  login as apiLogin,
  resolveApiBaseUrl,
  setStoredApiUrl,
  setStoredToken,
  signup as apiSignup,
} from '@/lib/api';
import {
  INITIAL_OBJECTIVES,
  INITIAL_SANDBOX_FINDINGS,
  INITIAL_SANDBOX_REPOS,
  INITIAL_SANDBOX_RUNS,
} from '@/lib/demo-data';
import type {
  DataMode,
  FindingStatus,
  MotionMode,
  SandboxFinding,
  SandboxRepo,
  SandboxRun,
  ThemeMode,
  ToastItem,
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
  dataMode: DataMode;
  user: UserResponse | null;
  token: string | null;
  toasts: ToastItem[];
  cmdkOpen: boolean;
  authOpen: boolean;
  runs: SandboxRun[];
  findings: SandboxFinding[];
  repos: SandboxRepo[];
  objectives: string[];
  toggleTheme: () => void;
  setTheme: (next: ThemeMode) => void;
  toggleMotion: () => void;
  setApiUrl: (next: string) => void;
  setDataMode: (next: DataMode) => void;
  showToast: (message: string) => void;
  openCmdk: () => void;
  closeCmdk: () => void;
  openAuth: () => void;
  closeAuth: () => void;
  loginWithApi: (credentials: UserLogin) => Promise<UserResponse>;
  signupWithApi: (payload: UserSignup) => Promise<UserResponse>;
  logout: () => void;
  addRun: (run: SandboxRun) => void;
  addObjective: (objective: string) => void;
  removeObjective: (index: number) => void;
  setObjectives: (next: string[]) => void;
  updateFindingStatusLocal: (findingId: string, nextStatus: FindingStatus) => void;
  updateRepoLocal: (repoId: string, patch: Partial<SandboxRepo>) => void;
  resetDemoState: () => void;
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
  const [dataMode, setDataModeState] = useState<DataMode>('sandbox');
  const [user, setUser] = useState<UserResponse | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [cmdkOpen, setCmdkOpen] = useState<boolean>(false);
  const [authOpen, setAuthOpen] = useState<boolean>(false);

  const [runs, setRuns] = useState<SandboxRun[]>(() => INITIAL_SANDBOX_RUNS.map((r) => ({ ...r })));
  const [findings, setFindings] = useState<SandboxFinding[]>(() =>
    INITIAL_SANDBOX_FINDINGS.map((f) => ({ ...f })),
  );
  const [repos, setRepos] = useState<SandboxRepo[]>(() => INITIAL_SANDBOX_REPOS.map((r) => ({ ...r })));
  const [objectives, setObjectivesState] = useState<string[]>(() => [...INITIAL_OBJECTIVES]);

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

    const storedToken = getStoredToken();
    if (storedToken) {
      setToken(storedToken);
      getMe(resolvedUrl)
        .then((me) => {
          setUser(me);
        })
        .catch(() => {
          // Keep stored token inactive if backend unreachable or expired
        });
    }
  }, []);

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

  const setApiUrl = useCallback((next: string) => {
    const cleaned = next.trim().replace(/\/+$/, '');
    setStoredApiUrl(cleaned || null);
    setApiUrlState(cleaned || resolveApiBaseUrl());
  }, []);

  const setDataMode = useCallback((next: DataMode) => {
    setDataModeState(next);
  }, []);

  const openCmdk = useCallback(() => setCmdkOpen(true), []);
  const closeCmdk = useCallback(() => setCmdkOpen(false), []);
  const openAuth = useCallback(() => setAuthOpen(true), []);
  const closeAuth = useCallback(() => setAuthOpen(false), []);

  const loginWithApi = useCallback(
    async (credentials: UserLogin): Promise<UserResponse> => {
      const res = await apiLogin(credentials, apiUrl);
      setStoredToken(res.access_token);
      setToken(res.access_token);
      setUser(res.user);
      setDataModeState('live');
      return res.user;
    },
    [apiUrl],
  );

  const signupWithApi = useCallback(
    async (payload: UserSignup): Promise<UserResponse> => {
      const res = await apiSignup(payload, apiUrl);
      setStoredToken(res.access_token);
      setToken(res.access_token);
      setUser(res.user);
      setDataModeState('live');
      return res.user;
    },
    [apiUrl],
  );

  const logout = useCallback(() => {
    setStoredToken(null);
    setToken(null);
    setUser(null);
    showToast('Signed out of AgentSwarm');
  }, [showToast]);

  const addRun = useCallback((run: SandboxRun) => {
    setRuns((prev) => [run, ...prev]);
  }, []);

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

  const updateFindingStatusLocal = useCallback((findingId: string, nextStatus: FindingStatus) => {
    setFindings((prev) =>
      prev.map((item) => (item.id === findingId ? { ...item, status: nextStatus } : item)),
    );
  }, []);

  const updateRepoLocal = useCallback((repoId: string, patch: Partial<SandboxRepo>) => {
    setRepos((prev) =>
      prev.map((repo) => (repo.id === repoId ? { ...repo, ...patch } : repo)),
    );
  }, []);

  const resetDemoState = useCallback(() => {
    setRuns(INITIAL_SANDBOX_RUNS.map((r) => ({ ...r })));
    setFindings(INITIAL_SANDBOX_FINDINGS.map((f) => ({ ...f })));
    setRepos(INITIAL_SANDBOX_REPOS.map((r) => ({ ...r })));
    setObjectivesState([...INITIAL_OBJECTIVES]);
    showToast('Demo state restored');
  }, [showToast]);

  const value = useMemo<AppContextValue>(
    () => ({
      theme,
      motion,
      apiUrl,
      dataMode,
      user,
      token,
      toasts,
      cmdkOpen,
      authOpen,
      runs,
      findings,
      repos,
      objectives,
      toggleTheme,
      setTheme,
      toggleMotion,
      setApiUrl,
      setDataMode,
      showToast,
      openCmdk,
      closeCmdk,
      openAuth,
      closeAuth,
      loginWithApi,
      signupWithApi,
      logout,
      addRun,
      addObjective,
      removeObjective,
      setObjectives,
      updateFindingStatusLocal,
      updateRepoLocal,
      resetDemoState,
    }),
    [
      theme,
      motion,
      apiUrl,
      dataMode,
      user,
      token,
      toasts,
      cmdkOpen,
      authOpen,
      runs,
      findings,
      repos,
      objectives,
      toggleTheme,
      setTheme,
      toggleMotion,
      setApiUrl,
      setDataMode,
      showToast,
      openCmdk,
      closeCmdk,
      openAuth,
      closeAuth,
      loginWithApi,
      signupWithApi,
      logout,
      addRun,
      addObjective,
      removeObjective,
      setObjectives,
      updateFindingStatusLocal,
      updateRepoLocal,
      resetDemoState,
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
