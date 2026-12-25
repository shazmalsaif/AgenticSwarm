'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { ApiError, forgotPassword, resendVerification } from '@/lib/api';
import { useApp } from './AppProvider';

interface NavRoute {
  href: string;
  label: string;
  breadcrumb: string;
  shortcut?: string;
  badge?: string;
}

const CONSOLE_ROUTES: NavRoute[] = [
  { href: '/app', label: 'Overview', breadcrumb: 'Overview', shortcut: '1' },
  { href: '/app/run', label: 'Launch Swarm Run', breadcrumb: 'Launch Swarm Run', shortcut: '2' },
  { href: '/app/trace', label: 'Live Trace Studio', breadcrumb: 'Live Trace Studio', badge: 'SSE' },
  { href: '/app/findings', label: 'Findings & Triage', breadcrumb: 'Findings & Triage' },
  { href: '/app/repos', label: 'Repositories & Graph RAG', breadcrumb: 'Repositories & Graph RAG' },
  { href: '/app/agents', label: 'Agents & Models', breadcrumb: 'Agents & Models' },
  { href: '/app/settings', label: 'Settings', breadcrumb: 'Settings' },
];

export function ConsoleShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() || '/app';
  const router = useRouter();
  const [pendingHref, setPendingHref] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState<boolean>(false);
  const {
    apiUrl,
    backendOnline,
    liveFindingsCount,
    user,
    authLoading,
    refreshBackendStatus,
    showToast,
    openCmdk,
    toggleTheme,
    openAuth,
    loginWithApi,
    signupWithApi,
    logout,
  } = useApp();

  const [gateMode, setGateMode] = useState<'login' | 'signup' | 'forgot'>('login');
  const [gateEmail, setGateEmail] = useState<string>('');
  const [gatePassword, setGatePassword] = useState<string>('');
  const [gateFullName, setGateFullName] = useState<string>('');
  const [gateError, setGateError] = useState<string>('');
  const [gateNotice, setGateNotice] = useState<string>('');
  const [gateNeedsResend, setGateNeedsResend] = useState<boolean>(false);
  const [gateResendBusy, setGateResendBusy] = useState<boolean>(false);
  const [gateBusy, setGateBusy] = useState<boolean>(false);

  const handleGateResend = async () => {
    const cleanEmail = gateEmail.trim();
    if (!cleanEmail || !cleanEmail.includes('@')) {
      setGateError('Enter your email address above first.');
      return;
    }
    setGateError('');
    setGateResendBusy(true);
    try {
      const res = await resendVerification(cleanEmail, apiUrl);
      setGateNotice(res.message);
      showToast('Confirmation email sent');
    } catch (err) {
      setGateError(err instanceof ApiError ? err.detail : 'Failed to resend confirmation email');
    } finally {
      setGateResendBusy(false);
    }
  };

  const handleGateSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const cleanEmail = gateEmail.trim();
    if (!cleanEmail || !cleanEmail.includes('@')) {
      setGateError('Enter a valid email address.');
      return;
    }
    if (gateMode !== 'forgot' && gatePassword.length < 4) {
      setGateError('Password must be at least 4 characters.');
      return;
    }
    setGateError('');
    setGateNotice('');
    setGateNeedsResend(false);
    setGateBusy(true);
    try {
      if (gateMode === 'forgot') {
        const res = await forgotPassword(cleanEmail, apiUrl);
        setGateNotice(res.message);
        showToast('Password reset link sent');
        return;
      }

      if (gateMode === 'login') {
        const signedIn = await loginWithApi({ email: cleanEmail, password: gatePassword });
        setGatePassword('');
        showToast(`Signed in as ${signedIn.email}`);
        return;
      }

      const signupRes = await signupWithApi({
        email: cleanEmail,
        password: gatePassword,
        full_name: gateFullName.trim() || null,
      });
      setGatePassword('');
      if (signupRes.requires_verification || !signupRes.user) {
        setGateNotice(signupRes.message);
        setGateNeedsResend(true);
        showToast('Confirmation link sent — check your inbox');
        return;
      }
      showToast(`Signed in as ${signupRes.user.email}`);
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : 'Authentication failed';
      setGateError(msg);
      if (err instanceof ApiError && err.status === 403 && msg.toLowerCase().includes('verif')) {
        setGateNeedsResend(true);
      }
    } finally {
      setGateBusy(false);
    }
  };

  useEffect(() => {
    setPendingHref(null);
    setSidebarOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (!sidebarOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setSidebarOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [sidebarOpen]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      for (const route of CONSOLE_ROUTES) {
        if (route.href !== pathname) {
          router.prefetch(route.href);
        }
      }
      router.prefetch('/');
    }, 150);
    return () => window.clearTimeout(timer);
  }, [pathname, router]);

  const isActiveRoute = (href: string) => {
    if (href === '/app') {
      return pathname === '/app' || pathname === '/app/';
    }
    return pathname === href || pathname.startsWith(`${href}/`);
  };

  const activeRoute =
    CONSOLE_ROUTES.find((r) => (pendingHref ? r.href === pendingHref : isActiveRoute(r.href))) ??
    CONSOLE_ROUTES[0];

  return (
    <div className="app-shell">
      {sidebarOpen ? (
        <div
          className="app-sidebar-backdrop open"
          aria-hidden="true"
          onClick={() => setSidebarOpen(false)}
        />
      ) : null}

      <aside
        id="app-sidebar-drawer"
        className={sidebarOpen ? 'app-sidebar open' : 'app-sidebar'}
        aria-label="Console navigation"
      >
        <div>
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              padding: '4px 6px',
            }}
          >
            <Link href="/" className="brand" translate="no" onClick={() => setSidebarOpen(false)}>
              <span className="brand-mark" aria-hidden="true">
                <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
                  <path
                    d="M8 1.5L14 5V11L8 14.5L2 11V5L8 1.5Z"
                    stroke="white"
                    strokeWidth="1.5"
                  />
                  <circle cx="8" cy="8" r="2.1" fill="white" />
                </svg>
              </span>
              <span>AgentSwarm</span>
            </Link>
            <button
              type="button"
              className="btn btn-icon app-sidebar-close"
              aria-label="Close navigation drawer"
              onClick={() => setSidebarOpen(false)}
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                <path d="M18 6L6 18M6 6l12 12" />
              </svg>
            </button>
          </div>

          <nav className="sidebar-nav" aria-label="Workspace views">
            {CONSOLE_ROUTES.map((route) => {
              const current = isActiveRoute(route.href);
              const optimisticActive = pendingHref ? pendingHref === route.href : current;
              const isFindings = route.href === '/app/findings';
              return (
                <Link
                  key={route.href}
                  href={route.href}
                  prefetch={true}
                  className={`side-link${optimisticActive ? ' active' : ''}`}
                  aria-current={current ? 'page' : undefined}
                  onMouseEnter={() => router.prefetch(route.href)}
                  onFocus={() => router.prefetch(route.href)}
                  onClick={() => {
                    if (!current) setPendingHref(route.href);
                    setSidebarOpen(false);
                  }}
                >
                  <span>{route.label}</span>
                  {isFindings ? (
                    <span className="kbd-chip num">{liveFindingsCount ?? 0}</span>
                  ) : route.badge ? (
                    <span
                      className="badge badge-brand"
                      style={{ padding: '1px 6px', fontSize: '10.5px' }}
                    >
                      {route.badge}
                    </span>
                  ) : route.shortcut ? (
                    <span className="kbd-chip">{route.shortcut}</span>
                  ) : null}
                </Link>
              );
            })}
          </nav>
        </div>

        <div
          style={{
            padding: '10px',
            borderRadius: 'var(--r-sm)',
            background: 'var(--bg-subtle)',
            border: '1px solid var(--border)',
            fontSize: '12px',
            display: 'flex',
            flexDirection: 'column',
            gap: '6px',
          }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', color: 'var(--ink-2)', gap: '6px' }}>
            <span>Backend</span>
            <button
              type="button"
              className={`badge ${
                backendOnline === true
                  ? 'badge-ok'
                  : backendOnline === false
                    ? 'badge-err'
                    : 'badge-brand'
              }`}
              style={{ cursor: 'pointer', border: 0 }}
              title="Click to re-check FastAPI backend health"
              onClick={() => {
                void refreshBackendStatus().then((ok) => {
                  showToast(ok ? 'Backend is online' : 'Backend unreachable');
                });
              }}
            >
              <span className="badge-dot" aria-hidden="true" />
              {backendOnline === true ? 'Online' : backendOnline === false ? 'Offline' : 'Checking…'}
            </button>
          </div>
          <div
            style={{
              fontWeight: 500,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
            translate="no"
            title={user?.email ?? 'Not signed in'}
          >
            {user?.email ?? 'Not signed in'}
          </div>
          <div style={{ display: 'flex', gap: '6px', marginTop: '2px' }}>
            {user ? (
              <button
                type="button"
                className="btn btn-secondary"
                style={{ minHeight: '32px', fontSize: '11.5px', flex: 1 }}
                onClick={() => {
                  setSidebarOpen(false);
                  logout();
                }}
              >
                Sign out
              </button>
            ) : (
              <button
                type="button"
                className="btn btn-secondary"
                style={{ minHeight: '32px', fontSize: '11.5px', flex: 1 }}
                onClick={() => {
                  setSidebarOpen(false);
                  openAuth();
                }}
              >
                Sign in
              </button>
            )}
          </div>
        </div>
      </aside>

      <div className="app-main-wrap">
        <header className="app-topbar">
          <div className="app-topbar-left">
            <button
              type="button"
              className="btn btn-icon app-menu-btn"
              aria-label="Open navigation drawer"
              aria-expanded={sidebarOpen}
              aria-controls="app-sidebar-drawer"
              onClick={() => setSidebarOpen(true)}
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                <path d="M4 7h16M4 12h16M4 17h16" />
              </svg>
            </button>
            <span className="mono topbar-project-prefix" style={{ fontSize: '12px', color: 'var(--ink-3)' }} translate="no">
              AgentSwarm /
            </span>
            <strong className="topbar-breadcrumb">
              {activeRoute.breadcrumb}
            </strong>
          </div>

          <div className="app-topbar-right">
            <button
              type="button"
              className="btn btn-secondary topbar-search-btn"
              onClick={openCmdk}
              aria-label="Open command palette"
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                <circle cx="11" cy="11" r="7" />
                <path d="M20 20l-3.5-3.5" />
              </svg>
              <span className="topbar-search-label">Search</span>
              <span className="kbd-chip topbar-cmdk-chip" translate="no">
                ⌘&nbsp;K
              </span>
            </button>
            <button
              type="button"
              className="btn btn-icon"
              onClick={toggleTheme}
              aria-label="Toggle color theme"
            >
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                aria-hidden="true"
              >
                <circle cx="12" cy="12" r="4" />
                <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41" />
              </svg>
            </button>
            <Link
              href="/"
              prefetch={true}
              className="btn btn-secondary topbar-back-btn"
              onMouseEnter={() => router.prefetch('/')}
              onFocus={() => router.prefetch('/')}
              onClick={() => setPendingHref('/')}
            >
              <span className="topbar-back-full">Back to </span>Website
            </Link>
          </div>
          {pendingHref ? <div className="route-loading-bar" aria-hidden="true" /> : null}
        </header>

        <main key={pathname} className="app-content app-page-enter" id="main-content">
          {authLoading ? (
            <div
              className="panel"
              style={{
                maxWidth: '460px',
                margin: '48px auto',
                textAlign: 'center',
                padding: '28px',
                color: 'var(--ink-2)',
              }}
            >
              Verifying your AgentSwarm session…
            </div>
          ) : !user ? (
            <form
              className="panel"
              style={{
                maxWidth: '460px',
                margin: '32px auto',
                display: 'flex',
                flexDirection: 'column',
                gap: '14px',
                padding: '28px',
              }}
              onSubmit={handleGateSubmit}
              noValidate
            >
              <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                <h1 style={{ fontSize: '20px' }}>
                  {gateMode === 'login'
                    ? 'Sign in to AgentSwarm'
                    : gateMode === 'signup'
                      ? 'Create your AgentSwarm account'
                      : 'Reset your password'}
                </h1>
                <p style={{ fontSize: '13px', color: 'var(--ink-2)' }}>
                  {gateMode === 'forgot'
                    ? 'Enter your account email and we will send a 30-minute reset link.'
                    : 'A verified email account is required to run tests, view your isolated history, and manage screenshots.'}
                </p>
              </div>

              <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
                <button
                  type="button"
                  className={`choice-pill${gateMode === 'login' ? ' active' : ''}`}
                  onClick={() => {
                    setGateMode('login');
                    setGateError('');
                    setGateNotice('');
                    setGateNeedsResend(false);
                  }}
                >
                  Sign In
                </button>
                <button
                  type="button"
                  className={`choice-pill${gateMode === 'signup' ? ' active' : ''}`}
                  onClick={() => {
                    setGateMode('signup');
                    setGateError('');
                    setGateNotice('');
                    setGateNeedsResend(false);
                  }}
                >
                  Sign Up
                </button>
                {gateMode === 'forgot' ? (
                  <span className="choice-pill active">Reset Password</span>
                ) : null}
              </div>

              {gateMode === 'signup' ? (
                <div className="field-group">
                  <label htmlFor="gate-fullname">Full Name (optional)</label>
                  <input
                    id="gate-fullname"
                    type="text"
                    className="input"
                    autoComplete="name"
                    value={gateFullName}
                    onChange={(e) => setGateFullName(e.target.value)}
                    placeholder="QA Engineer"
                  />
                </div>
              ) : null}

              <div className="field-group">
                <label htmlFor="gate-email">Email</label>
                <input
                  id="gate-email"
                  type="email"
                  className="input"
                  autoComplete="email"
                  spellCheck={false}
                  value={gateEmail}
                  onChange={(e) => setGateEmail(e.target.value)}
                  placeholder="you@company.com"
                />
              </div>

              {gateMode !== 'forgot' ? (
                <div className="field-group">
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <label htmlFor="gate-password">Password</label>
                    {gateMode === 'login' ? (
                      <button
                        type="button"
                        className="btn btn-ghost"
                        style={{ height: 'auto', padding: '0 4px', fontSize: '12px', color: 'var(--brand)' }}
                        onClick={() => {
                          setGateMode('forgot');
                          setGateError('');
                          setGateNotice('');
                          setGateNeedsResend(false);
                        }}
                      >
                        Forgot password?
                      </button>
                    ) : null}
                  </div>
                  <input
                    id="gate-password"
                    type="password"
                    className="input"
                    autoComplete={gateMode === 'login' ? 'current-password' : 'new-password'}
                    value={gatePassword}
                    onChange={(e) => setGatePassword(e.target.value)}
                    placeholder="Enter password"
                  />
                </div>
              ) : null}

              {gateNotice ? (
                <div
                  className="info-box"
                  role="status"
                  style={{ fontSize: '12.5px', borderColor: 'var(--brand-border)', color: 'var(--ok)' }}
                >
                  {gateNotice}
                </div>
              ) : null}

              {gateError ? (
                <div className="field-err" aria-live="polite">
                  {gateError}
                </div>
              ) : null}

              {gateNeedsResend ? (
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={gateResendBusy}
                  onClick={() => void handleGateResend()}
                >
                  {gateResendBusy ? 'Sending confirmation…' : 'Resend confirmation email'}
                </button>
              ) : null}

              <button type="submit" className="btn btn-primary btn-pill" disabled={gateBusy}>
                {gateBusy
                  ? gateMode === 'forgot'
                    ? 'Sending link…'
                    : 'Authenticating…'
                  : gateMode === 'login'
                    ? 'Sign in to Console'
                    : gateMode === 'signup'
                      ? 'Create Account & Send Link'
                      : 'Send Password Reset Link'}
              </button>

              <div style={{ fontSize: '11.5px', color: 'var(--ink-3)', textAlign: 'center' }}>
                Backend status:{' '}
                <strong style={{ color: backendOnline === true ? 'var(--ok)' : backendOnline === false ? 'var(--err)' : 'var(--ink-2)' }}>
                  {backendOnline === true ? 'Online' : backendOnline === false ? 'Offline' : 'Checking…'}
                </strong>
                {' · '}Screenshots auto-expire after 12 hours
              </div>
            </form>
          ) : (
            children
          )}
        </main>
      </div>
    </div>
  );
}
