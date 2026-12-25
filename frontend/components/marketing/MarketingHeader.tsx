'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useApp } from '@/components/AppProvider';

const BRAND_MARK_SVG = (
  <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
    <path d="M8 1.5L14 5V11L8 14.5L2 11V5L8 1.5Z" stroke="white" strokeWidth="1.5" />
    <circle cx="8" cy="8" r="2.1" fill="white" />
  </svg>
);

const SUN_ICON_SVG = (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
    <circle cx="12" cy="12" r="4" />
    <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41" />
  </svg>
);

const MENU_ICON_SVG = (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
    <path d="M4 7h16M4 12h16M4 17h16" />
  </svg>
);

export function MarketingHeader() {
  const router = useRouter();
  const { motion, user, openCmdk, toggleMotion, toggleTheme, openAuth } = useApp();
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => {
    if (!mobileOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setMobileOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [mobileOpen]);

  const closeMobile = () => setMobileOpen(false);

  return (
    <>
      <header className="site-header">
        <div className="container header-inner">
          <div className="header-left">
            <a href="#home" className="brand" translate="no">
              <span className="brand-mark" aria-hidden="true">
                {BRAND_MARK_SVG}
              </span>
              <span>AgentSwarm</span>
            </a>

            <nav className="nav-links" aria-label="Primary navigation">
              <a href="#home">Product</a>
              <a href="#pipeline">Pipeline</a>
              <a href="#rag-showcase">Code RAG</a>
              <a href="#api-setup">API &amp; Setup</a>
            </nav>
          </div>

          <div className="header-actions">
            <button
              type="button"
              className="btn btn-ghost header-desktop-only"
              id="btn-open-cmdk-home"
              aria-label="Open command palette"
              onClick={openCmdk}
            >
              <span className="kbd-chip" translate="no">
                ⌘&nbsp;K
              </span>
            </button>

            <button
              type="button"
              className="btn btn-ghost header-desktop-only"
              id="btn-motion-toggle"
              aria-pressed={motion === 'running'}
              aria-label="Toggle background ambient motion"
              style={{ fontSize: '12px' }}
              onClick={toggleMotion}
            >
              {motion === 'running' ? 'Motion: On' : 'Motion: Off'}
            </button>

            <button
              type="button"
              className="btn btn-icon"
              id="theme-toggle-home"
              aria-label="Toggle color theme"
              onClick={toggleTheme}
            >
              {SUN_ICON_SVG}
            </button>

            <button
              type="button"
              className="btn btn-ghost header-desktop-only"
              id="btn-open-signin"
              onClick={() => {
                if (user) {
                  router.push('/app');
                } else {
                  openAuth('/app');
                }
              }}
            >
              {user ? user.email : 'Sign in'}
            </button>

            <Link
              href="/app"
              prefetch={true}
              className="btn btn-primary btn-pill header-workspace-cta"
              onMouseEnter={() => router.prefetch('/app')}
              onFocus={() => router.prefetch('/app')}
              onClick={(e) => {
                if (!user) {
                  e.preventDefault();
                  openAuth('/app');
                }
              }}
            >
              Open Workspace
            </Link>

            <button
              type="button"
              className="btn btn-icon mobile-menu-btn"
              id="btn-mobile-menu"
              aria-label={mobileOpen ? 'Close navigation menu' : 'Open navigation menu'}
              aria-expanded={mobileOpen}
              aria-controls="mobile-drawer"
              onClick={() => setMobileOpen((prev) => !prev)}
            >
              {mobileOpen ? (
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                  <path d="M18 6L6 18M6 6l12 12" />
                </svg>
              ) : (
                MENU_ICON_SVG
              )}
            </button>
          </div>
        </div>
      </header>

      <div id="scroll-progress-bar" className="scroll-progress-bar booting" aria-hidden="true" />

      {mobileOpen ? (
        <div
          className="mobile-drawer-backdrop"
          aria-hidden="true"
          onClick={closeMobile}
        />
      ) : null}

      <div
        id="mobile-drawer"
        className={mobileOpen ? 'mobile-drawer open' : 'mobile-drawer'}
        aria-label="Mobile navigation"
      >
        <a href="#home" onClick={closeMobile}>
          Product
        </a>
        <a href="#pipeline" onClick={closeMobile}>
          Pipeline
        </a>
        <a href="#rag-showcase" onClick={closeMobile}>
          Code RAG
        </a>
        <a href="#api-setup" onClick={closeMobile}>
          API &amp; Setup
        </a>

        <div className="mobile-drawer-divider" aria-hidden="true" />

        <button
          type="button"
          onClick={() => {
            closeMobile();
            openCmdk();
          }}
        >
          <span>Command Palette</span>
          <span className="kbd-chip" translate="no">
            ⌘&nbsp;K
          </span>
        </button>

        <button
          type="button"
          aria-pressed={motion === 'running'}
          onClick={() => {
            toggleMotion();
            closeMobile();
          }}
        >
          <span>Ambient Motion</span>
          <span className="kbd-chip">{motion === 'running' ? 'On' : 'Off'}</span>
        </button>

        <button
          type="button"
          onClick={() => {
            closeMobile();
            if (user) {
              router.push('/app');
            } else {
              openAuth('/app');
            }
          }}
        >
          <span>{user ? user.email : 'Sign in'}</span>
          <span className="mono" style={{ fontSize: '12px', color: 'var(--ink-3)' }}>
            {user ? 'Account' : 'Auth'}
          </span>
        </button>

        <Link
          href="/app"
          className="btn btn-primary btn-pill mobile-drawer-cta"
          onClick={(e) => {
            closeMobile();
            if (!user) {
              e.preventDefault();
              openAuth('/app');
            }
          }}
        >
          Open Workspace
        </Link>
      </div>
    </>
  );
}
