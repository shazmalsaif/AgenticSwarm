'use client';

import React, { useEffect, useState } from 'react';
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
  { href: '/app/repos', label: 'Repositories & RAG', breadcrumb: 'Repositories & RAG' },
  { href: '/app/agents', label: 'Agents & Models', breadcrumb: 'Agents & Models' },
  { href: '/app/settings', label: 'Settings', breadcrumb: 'Settings' },
];

export function ConsoleShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() || '/app';
  const router = useRouter();
  const [pendingHref, setPendingHref] = useState<string | null>(null);
  const {
    dataMode,
    user,
    findings,
    openCmdk,
    toggleTheme,
    openAuth,
    logout,
  } = useApp();

  useEffect(() => {
    setPendingHref(null);
  }, [pathname]);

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
      <aside className="app-sidebar" aria-label="Console navigation">
        <div>
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              padding: '4px 6px',
            }}
          >
            <Link href="/" className="brand" translate="no">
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
                  }}
                >
                  <span>{route.label}</span>
                  {isFindings ? (
                    <span className="kbd-chip num">{findings.length}</span>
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
          <div style={{ display: 'flex', justifyContent: 'space-between', color: 'var(--ink-2)' }}>
            <span>Data Mode</span>
            <span className="mono">{dataMode === 'live' ? 'Live API' : 'Sandbox'}</span>
          </div>
          <div
            style={{
              fontWeight: 500,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
            translate="no"
            title={user?.email ?? 'demo@agentswarm.dev'}
          >
            {user?.email ?? 'demo@agentswarm.dev'}
          </div>
          <div style={{ display: 'flex', gap: '6px', marginTop: '2px' }}>
            {user ? (
              <button
                type="button"
                className="btn btn-secondary"
                style={{ height: '26px', fontSize: '11.5px', flex: 1 }}
                onClick={logout}
              >
                Sign out
              </button>
            ) : (
              <button
                type="button"
                className="btn btn-secondary"
                style={{ height: '26px', fontSize: '11.5px', flex: 1 }}
                onClick={openAuth}
              >
                Sign in
              </button>
            )}
          </div>
        </div>
      </aside>

      <div className="app-main-wrap">
        <header className="app-topbar">
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px', minWidth: 0 }}>
            <span className="mono" style={{ fontSize: '12px', color: 'var(--ink-3)' }} translate="no">
              proj-staging-demo /
            </span>
            <strong style={{ fontFamily: 'var(--f-display)', fontSize: '15px' }}>
              {activeRoute.breadcrumb}
            </strong>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <button
              type="button"
              className="btn btn-secondary"
              style={{ height: '32px' }}
              onClick={openCmdk}
              aria-label="Open command palette"
            >
              <span>Search</span>
              <span className="kbd-chip" translate="no">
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
              className="btn btn-secondary"
              style={{ height: '32px' }}
              onMouseEnter={() => router.prefetch('/')}
              onFocus={() => router.prefetch('/')}
              onClick={() => setPendingHref('/')}
            >
              Back to Website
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
