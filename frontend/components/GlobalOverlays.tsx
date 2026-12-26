'use client';

import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { ApiError, forgotPassword, resendVerification } from '@/lib/api';
import { useApp } from './AppProvider';

interface CmdItem {
  id: string;
  label: string;
  hint: string;
  action: () => void;
}

export function GlobalOverlays() {
  const router = useRouter();
  const {
    theme,
    motion,
    apiUrl,
    user,
    authLoading,
    authRedirectTo,
    toasts,
    cmdkOpen,
    authOpen,
    openCmdk,
    closeCmdk,
    openAuth,
    closeAuth,
    toggleTheme,
    toggleMotion,
    loginWithApi,
    signupWithApi,
    showToast,
  } = useApp();

  const cmdDialogRef = useRef<HTMLDialogElement | null>(null);
  const cmdInputRef = useRef<HTMLInputElement | null>(null);
  const authDialogRef = useRef<HTMLDialogElement | null>(null);

  const [cmdQuery, setCmdQuery] = useState('');
  const [cmdSelected, setCmdSelected] = useState(0);

  const [authMode, setAuthMode] = useState<'login' | 'signup' | 'forgot'>('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [fullName, setFullName] = useState('');
  const [authError, setAuthError] = useState('');
  const [authNotice, setAuthNotice] = useState('');
  const [needsResend, setNeedsResend] = useState(false);
  const [resendBusy, setResendBusy] = useState(false);
  const [authSubmitting, setAuthSubmitting] = useState(false);

  const commands = useMemo<CmdItem[]>(() => {
    const go = (route: string) => () => {
      if (route.startsWith('/app') && !user) {
        openAuth(route);
        return;
      }
      router.push(route);
    };
    return [
      { id: 'overview', label: 'Go to Overview', hint: '/app', action: go('/app') },
      { id: 'run', label: 'Launch New Swarm Run', hint: '/app/run', action: go('/app/run') },
      { id: 'trace', label: 'Open Live Trace Studio', hint: '/app/trace', action: go('/app/trace') },
      { id: 'findings', label: 'Inspect Findings & Triage', hint: '/app/findings', action: go('/app/findings') },
      { id: 'repos', label: 'Query Hybrid & Graph Code RAG', hint: '/app/repos', action: go('/app/repos') },
      { id: 'agents', label: 'Agents & Locator Healing', hint: '/app/agents', action: go('/app/agents') },
      { id: 'settings', label: 'Backend & Guardrails Settings', hint: '/app/settings', action: go('/app/settings') },
      { id: 'home', label: 'Back to Marketing Website', hint: '/', action: () => router.push('/') },
      {
        id: 'theme',
        label: `Switch to ${theme === 'light' ? 'Dark' : 'Light'} Theme`,
        hint: 'Theme',
        action: toggleTheme,
      },
      {
        id: 'motion',
        label: motion === 'running' ? 'Pause Ambient Motion' : 'Resume Ambient Motion',
        hint: 'Motion',
        action: toggleMotion,
      },
    ];
  }, [motion, openAuth, router, theme, toggleMotion, toggleTheme, user]);

  const filteredCommands = useMemo(() => {
    const q = cmdQuery.trim().toLowerCase();
    if (!q) return commands;
    return commands.filter(
      (item) =>
        item.label.toLowerCase().includes(q) || item.hint.toLowerCase().includes(q),
    );
  }, [cmdQuery, commands]);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        if (cmdkOpen) {
          closeCmdk();
        } else {
          openCmdk();
        }
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [cmdkOpen, closeCmdk, openCmdk]);

  useEffect(() => {
    const dlg = cmdDialogRef.current;
    if (!dlg) return;
    if (cmdkOpen) {
      setCmdQuery('');
      setCmdSelected(0);
      if (!dlg.open) {
        dlg.showModal();
      }
      requestAnimationFrame(() => cmdInputRef.current?.focus());
    } else if (dlg.open) {
      dlg.close();
    }
  }, [cmdkOpen]);

  useEffect(() => {
    if (authLoading || user || typeof window === 'undefined') return;
    if (window.location.pathname !== '/') return;
    const params = new URLSearchParams(window.location.search);
    if (params.get('auth') === '1') {
      const next = params.get('next');
      const safeNext = next && next.startsWith('/app') ? next : '/app';
      openAuth(safeNext);
      window.history.replaceState({}, '', '/');
    }
  }, [authLoading, openAuth, user]);

  useEffect(() => {
    const dlg = authDialogRef.current;
    if (!dlg) return;
    if (authOpen) {
      setAuthError('');
      setAuthNotice('');
      setNeedsResend(false);
      setShowPassword(false);
      if (!dlg.open) {
        dlg.showModal();
      }
    } else if (dlg.open) {
      setShowPassword(false);
      dlg.close();
    }
  }, [authOpen]);

  useEffect(() => {
    if (cmdSelected >= filteredCommands.length) {
      setCmdSelected(Math.max(0, filteredCommands.length - 1));
    }
  }, [cmdSelected, filteredCommands.length]);

  const executeCommand = (item: CmdItem) => {
    closeCmdk();
    item.action();
  };

  const handleCmdKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (!filteredCommands.length) return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setCmdSelected((prev) => (prev + 1) % filteredCommands.length);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setCmdSelected((prev) => (prev - 1 + filteredCommands.length) % filteredCommands.length);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const target = filteredCommands[cmdSelected];
      if (target) executeCommand(target);
    }
  };

  const handleResend = async () => {
    const cleanEmail = email.trim();
    if (!cleanEmail || !cleanEmail.includes('@')) {
      setAuthError('Enter your email address above first.');
      return;
    }
    setAuthError('');
    setResendBusy(true);
    try {
      const res = await resendVerification(cleanEmail, apiUrl);
      setAuthNotice(res.message);
      showToast('Confirmation email sent');
    } catch (err) {
      setAuthError(err instanceof ApiError ? err.detail : 'Failed to resend confirmation email');
    } finally {
      setResendBusy(false);
    }
  };

  const handleAuthSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanEmail = email.trim();
    if (!cleanEmail || !cleanEmail.includes('@')) {
      setAuthError('Enter a valid email address.');
      return;
    }
    if (authMode !== 'forgot' && password.length < 4) {
      setAuthError('Password must be at least 4 characters.');
      return;
    }

    setAuthError('');
    setAuthNotice('');
    setNeedsResend(false);
    setAuthSubmitting(true);
    try {
      if (authMode === 'forgot') {
        const res = await forgotPassword(cleanEmail, apiUrl);
        setAuthNotice(res.message);
        showToast('Password reset link sent');
        return;
      }

      if (authMode === 'login') {
        const signedInUser = await loginWithApi({ email: cleanEmail, password });
        closeAuth();
        showToast(`Signed in as ${signedInUser.email}`);
        router.push(authRedirectTo || '/app');
        return;
      }

      const signupRes = await signupWithApi({
        email: cleanEmail,
        password,
        full_name: fullName.trim() || null,
      });
      if (signupRes.requires_verification || !signupRes.user) {
        setAuthNotice(signupRes.message);
        setNeedsResend(true);
        setPassword('');
        showToast('Confirmation link sent — check your inbox');
        return;
      }
      closeAuth();
      showToast(`Signed in as ${signupRes.user.email}`);
      router.push(authRedirectTo || '/app');
    } catch (err) {
      const message =
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : 'Authentication request failed';
      setAuthError(message);
      if (err instanceof ApiError && err.status === 403 && message.toLowerCase().includes('verif')) {
        setNeedsResend(true);
      }
    } finally {
      setAuthSubmitting(false);
    }
  };

  return (
    <>
      <dialog
        ref={cmdDialogRef}
        id="cmdk-dialog"
        className="cmdk-modal"
        aria-labelledby="cmdk-title"
        onClose={closeCmdk}
        onClick={(e) => {
          if (e.target === cmdDialogRef.current) closeCmdk();
        }}
      >
        <div className="dialog-head">
          <strong id="cmdk-title" style={{ fontSize: '14px' }}>
            Command Palette
          </strong>
          <button
            type="button"
            className="btn btn-ghost"
            onClick={closeCmdk}
            aria-label="Close command palette"
          >
            Esc
          </button>
        </div>
        <div className="dialog-body">
          <label htmlFor="cmdk-input" className="sr-only">
            Filter commands
          </label>
          <input
            ref={cmdInputRef}
            id="cmdk-input"
            type="text"
            className="input"
            autoComplete="off"
            value={cmdQuery}
            onChange={(e) => {
              setCmdQuery(e.target.value);
              setCmdSelected(0);
            }}
            onKeyDown={handleCmdKeyDown}
            placeholder="Jump to view, toggle theme, or launch run…"
          />
          <div className="cmd-list" role="listbox" aria-label="Available commands">
            {filteredCommands.length === 0 ? (
              <div style={{ padding: '12px', fontSize: '13px', color: 'var(--ink-2)' }}>
                No matching commands.
              </div>
            ) : (
              filteredCommands.map((item, idx) => (
                <button
                  key={item.id}
                  type="button"
                  role="option"
                  aria-selected={idx === cmdSelected}
                  className={`cmd-item${idx === cmdSelected ? ' selected' : ''}`}
                  onClick={() => executeCommand(item)}
                >
                  <span>{item.label}</span>
                  <span className="kbd-chip" translate="no">
                    {item.hint}
                  </span>
                </button>
              ))
            )}
          </div>
        </div>
      </dialog>

      <dialog
        ref={authDialogRef}
        id="auth-dialog"
        className="auth-modal"
        aria-labelledby="auth-title"
        onClose={closeAuth}
        onClick={(e) => {
          if (e.target === authDialogRef.current) closeAuth();
        }}
      >
        <div className="dialog-head">
          <strong id="auth-title" style={{ fontSize: '15px' }}>
            {authMode === 'login'
              ? 'Sign in to AgentSwarm'
              : authMode === 'signup'
                ? 'Create AgentSwarm Account'
                : 'Reset Your Password'}
          </strong>
          <button
            type="button"
            className="btn btn-ghost"
            onClick={closeAuth}
            aria-label="Close authentication modal"
          >
            ✕
          </button>
        </div>
        <form
          className="dialog-body"
          onSubmit={handleAuthSubmit}
          style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}
          noValidate
        >
          <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
            <button
              type="button"
              className={`choice-pill${authMode === 'login' ? ' active' : ''}`}
              onClick={() => {
                setAuthMode('login');
                setAuthError('');
                setAuthNotice('');
                setNeedsResend(false);
                setShowPassword(false);
              }}
            >
              Sign In
            </button>
            <button
              type="button"
              className={`choice-pill${authMode === 'signup' ? ' active' : ''}`}
              onClick={() => {
                setAuthMode('signup');
                setAuthError('');
                setAuthNotice('');
                setNeedsResend(false);
                setShowPassword(false);
              }}
            >
              Sign Up
            </button>
            {authMode === 'forgot' ? (
              <span className="choice-pill active">Reset Password</span>
            ) : null}
          </div>

          <p style={{ fontSize: '13px', color: 'var(--ink-2)' }}>
            {authMode === 'forgot'
              ? 'Enter your account email and we will send a 30-minute password reset link.'
              : authMode === 'signup'
                ? 'Create an account — we will email a confirmation link to activate it.'
                : 'Sign in with your verified AgentSwarm email account.'}
          </p>

          {authMode === 'signup' ? (
            <div className="field-group">
              <label htmlFor="auth-fullname">Full Name (optional)</label>
              <input
                id="auth-fullname"
                name="full_name"
                type="text"
                autoComplete="name"
                className="input"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Lead QA Engineer"
              />
            </div>
          ) : null}

          <div className="field-group">
            <label htmlFor="auth-email">Email</label>
            <input
              id="auth-email"
              name="email"
              type="email"
              autoComplete="email"
              spellCheck={false}
              className="input"
              aria-invalid={authError ? 'true' : undefined}
              placeholder="you@company.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>

          {authMode !== 'forgot' ? (
            <div className="field-group">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <label htmlFor="auth-password">Password</label>
                {authMode === 'login' ? (
                  <button
                    type="button"
                    className="btn btn-ghost"
                    style={{ height: 'auto', padding: '0 4px', fontSize: '12px', color: 'var(--brand)' }}
                    onClick={() => {
                      setAuthMode('forgot');
                      setAuthError('');
                      setAuthNotice('');
                      setNeedsResend(false);
                      setShowPassword(false);
                    }}
                  >
                    Forgot password?
                  </button>
                ) : null}
              </div>
              <div className="password-field">
                <input
                  id="auth-password"
                  name="password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete={authMode === 'login' ? 'current-password' : 'new-password'}
                  className="input"
                  placeholder="Enter password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
                <button
                  type="button"
                  className="password-toggle"
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  aria-pressed={showPassword}
                  onClick={() => setShowPassword((prev) => !prev)}
                >
                  {showPassword ? (
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                      <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94" />
                      <path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19" />
                      <path d="M14.12 14.12a3 3 0 1 1-4.24-4.24" />
                      <line x1="1" y1="1" x2="23" y2="23" />
                    </svg>
                  ) : (
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                      <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
                      <circle cx="12" cy="12" r="3" />
                    </svg>
                  )}
                </button>
              </div>
            </div>
          ) : null}

          {authNotice ? (
            <div
              className="info-box"
              role="status"
              style={{ fontSize: '12.5px', borderColor: 'var(--brand-border)', color: 'var(--ok)' }}
            >
              {authNotice}
            </div>
          ) : null}

          <div className="field-err" aria-live="polite">
            {authError}
          </div>

          {needsResend ? (
            <button
              type="button"
              className="btn btn-secondary"
              disabled={resendBusy}
              onClick={() => void handleResend()}
            >
              {resendBusy ? 'Sending confirmation…' : 'Resend confirmation email'}
            </button>
          ) : null}

          <button type="submit" className="btn btn-primary btn-pill" disabled={authSubmitting}>
            {authSubmitting
              ? authMode === 'forgot'
                ? 'Sending link…'
                : 'Authenticating…'
              : authMode === 'login'
                ? 'Sign in & Open Workspace'
                : authMode === 'signup'
                  ? 'Create Account & Send Link'
                  : 'Send Password Reset Link'}
          </button>
        </form>
      </dialog>

      <div className="toast-region" id="toast-region" aria-live="polite">
        {toasts.map((toast) => (
          <div key={toast.id} className="toast">
            {toast.message}
          </div>
        ))}
      </div>
    </>
  );
}
