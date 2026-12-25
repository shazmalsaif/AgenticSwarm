'use client';

import React, { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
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
  const signingOutRef = useRef<boolean>(false);
  const [pendingHref, setPendingHref] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState<boolean>(false);
  const {
    backendOnline,
    liveFindingsCount,
    user,
    authLoading,
    refreshBackendStatus,
    showToast,
    openCmdk,
    toggleTheme,
    logout,
  } = useApp();

  useEffect(() => {
    setPendingHref(null);
    setSidebarOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (authLoading || user || signingOutRef.current) return;
    const next = pathname.startsWith('/app') ? pathname : '/app';
    router.replace(`/?auth=1&next=${encodeURIComponent(next)}`);
  }, [authLoading, pathname, router, user]);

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
    if (!user) return;
    const timer = window.setTimeout(() => {
      for (const route of CONSOLE_ROUTES) {
        if (route.href !== pathname) {
          router.prefetch(route.href);
        }
      }
      router.prefetch('/');
    }, 150);
    return () => window.clearTimeout(timer);
  }, [pathname, router, user]);

  if (authLoading || !user) {
    return (
      <main
        id="main-content"
        style={{
          minHeight: '100vh',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          padding: '24px',
        }}
      >
        <div
          className="panel"
          style={{
            maxWidth: '420px',
            width: '100%',
            padding: '28px',
            textAlign: 'center',
            color: 'var(--ink-2)',
            fontSize: '13.5px',
          }}
        >
          {authLoading ? 'Verifying your AgentSwarm session…' : 'Redirecting to sign in…'}
        </div>
      </main>
    );
  }

  const isActiveRoute = (href: string) => {
    if (href === '/app') {
      return pathname === '/app' || pathname === '/app/';
    }
    return pathname === href || pathname.startsWith(`${href}/`);
  };

  const activeRoute =
    CONSOLE_ROUTES.find((r) => (pendingHref ? r.href === pendingHref : isActiveRoute(r.href))) ??
    CONSOLE_ROUTES[0];

  const handleSignOut = () => {
    signingOutRef.current = true;
    setSidebarOpen(false);
    logout();
    router.replace('/');
  };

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
            title={user.email}
          >
            {user.email}
          </div>
          <div style={{ display: 'flex', gap: '6px', marginTop: '2px' }}>
            <button
              type="button"
              className="btn btn-secondary"
              style={{ minHeight: '32px', fontSize: '11.5px', flex: 1 }}
              onClick={handleSignOut}
            >
              Sign out
            </button>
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
          {children}
        </main>
      </div>
    </div>
  );
}
