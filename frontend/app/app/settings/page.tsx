'use client';

import React, { useEffect, useState } from 'react';
import { useApp } from '@/components/AppProvider';
import { ApiError, getHealth } from '@/lib/api';
import type { DataMode, HealthResponse } from '@/lib/types';

const PR_GUARD_KEY = 'agentswarm-guard-pr-approval';
const STRICT_RAG_KEY = 'agentswarm-guard-strict-rag';

export default function SettingsPage() {
  const {
    theme,
    motion,
    apiUrl,
    dataMode,
    user,
    toggleTheme,
    toggleMotion,
    setApiUrl,
    setDataMode,
    openAuth,
    logout,
    resetDemoState,
    showToast,
  } = useApp();

  const [urlInput, setUrlInput] = useState<string>(apiUrl);
  const [urlError, setUrlError] = useState<string>('');
  const [prGuard, setPrGuard] = useState<boolean>(true);
  const [strictRag, setStrictRag] = useState<boolean>(true);

  const [checkingHealth, setCheckingHealth] = useState<boolean>(false);
  const [healthState, setHealthState] = useState<{
    ok: boolean;
    health?: HealthResponse;
    error?: string;
    checkedUrl: string;
  } | null>(null);

  useEffect(() => {
    setUrlInput(apiUrl);
  }, [apiUrl]);

  useEffect(() => {
    try {
      const savedPr = window.localStorage.getItem(PR_GUARD_KEY);
      if (savedPr === 'false') setPrGuard(false);
      const savedRag = window.localStorage.getItem(STRICT_RAG_KEY);
      if (savedRag === 'false') setStrictRag(false);
    } catch {
      // Ignore storage read errors
    }
  }, []);

  const persistGuardrail = (key: string, nextVal: boolean) => {
    try {
      window.localStorage.setItem(key, String(nextVal));
    } catch {
      // Ignore storage errors
    }
  };

  const handleSavePreferences = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const trimmed = urlInput.trim();
    if (!/^https?:\/\/.+/.test(trimmed)) {
      setUrlError('FastAPI endpoint URL must begin with http:// or https://');
      return;
    }
    setUrlError('');
    setApiUrl(trimmed);
    persistGuardrail(PR_GUARD_KEY, prGuard);
    persistGuardrail(STRICT_RAG_KEY, strictRag);
    showToast('Saved FastAPI endpoint & guardrails');
  };

  const handleCheckBackend = async () => {
    const targetUrl = urlInput.trim().replace(/\/+$/, '') || apiUrl;
    if (!/^https?:\/\/.+/.test(targetUrl)) {
      setUrlError('Enter a valid http:// or https:// URL before checking backend status');
      return;
    }
    setUrlError('');
    setCheckingHealth(true);
    try {
      const res = await getHealth(targetUrl);
      setHealthState({
        ok: true,
        health: res,
        checkedUrl: targetUrl,
      });
      showToast(`Backend healthy (${res.status} · v${res.version})`);
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.detail
          : 'Endpoint unreachable from browser (using Sandbox mode)';
      setHealthState({
        ok: false,
        error: msg,
        checkedUrl: targetUrl,
      });
      showToast(msg);
    } finally {
      setCheckingHealth(false);
    }
  };

  return (
    <section className="app-section" aria-label="Settings">
      <div className="split-2">
        <form
          className="panel"
          style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}
          onSubmit={handleSavePreferences}
          noValidate
        >
          <h2 style={{ fontSize: '17px' }}>FastAPI Backend &amp; Guardrails</h2>

          <div className="field-group">
            <label htmlFor="settings-api-url">FastAPI Endpoint URL</label>
            <input
              id="settings-api-url"
              type="url"
              className="input mono"
              autoComplete="off"
              spellCheck={false}
              value={urlInput}
              onChange={(e) => setUrlInput(e.target.value)}
              aria-invalid={urlError ? 'true' : undefined}
              placeholder="https://agenticswarm.onrender.com"
            />
            {urlError ? <span className="field-err">{urlError}</span> : null}
          </div>

          <div className="field-group">
            <label htmlFor="settings-data-mode">Workspace Data Source</label>
            <select
              id="settings-data-mode"
              value={dataMode}
              onChange={(e) => {
                const next = e.target.value as DataMode;
                setDataMode(next);
                showToast(
                  next === 'live'
                    ? 'Switched to Live FastAPI Backend mode'
                    : 'Switched to Demo Sandbox mode',
                );
              }}
            >
              <option value="sandbox">Demo Sandbox (Local State)</option>
              <option value="live">Live FastAPI Backend</option>
            </select>
          </div>

          <label className="check-row">
            <input
              type="checkbox"
              id="settings-pr-guard"
              checked={prGuard}
              onChange={(e) => {
                const next = e.target.checked;
                setPrGuard(next);
                persistGuardrail(PR_GUARD_KEY, next);
              }}
            />
            Require human approval before opening automated PRs
          </label>

          <label className="check-row">
            <input
              type="checkbox"
              id="settings-strict-rag"
              checked={strictRag}
              onChange={(e) => {
                const next = e.target.checked;
                setStrictRag(next);
                persistGuardrail(STRICT_RAG_KEY, next);
              }}
            />
            Require Hybrid Code RAG match before HealingAgent patch
          </label>

          <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap', marginTop: '6px' }}>
            <button type="submit" className="btn btn-primary">
              Save Preferences
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              disabled={checkingHealth}
              onClick={handleCheckBackend}
            >
              {checkingHealth ? 'Checking…' : 'Check Backend Status'}
            </button>
            <button type="button" className="btn btn-secondary" onClick={resetDemoState}>
              Reset Demo State
            </button>
          </div>

          {healthState ? (
            <div
              className="info-box"
              style={{
                display: 'flex',
                flexDirection: 'column',
                gap: '6px',
                borderColor: healthState.ok ? 'var(--brand-border)' : 'rgba(220, 38, 38, 0.28)',
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '8px' }}>
                <strong style={{ fontSize: '12.5px', color: 'var(--ink)', overflowWrap: 'anywhere' }}>
                  Health Probe ({healthState.checkedUrl})
                </strong>
                <span className={`badge ${healthState.ok ? 'badge-ok' : 'badge-err'}`}>
                  {healthState.ok ? 'HTTP 200 OK' : 'Unreachable / Error'}
                </span>
              </div>
              {healthState.health ? (
                <div
                  className="mono"
                  style={{ fontSize: '12px', color: 'var(--ink-2)', display: 'flex', gap: '14px', flexWrap: 'wrap' }}
                  translate="no"
                >
                  <span>status: {healthState.health.status}</span>
                  <span>database: {healthState.health.database}</span>
                  <span>version: {healthState.health.version}</span>
                </div>
              ) : (
                <div style={{ fontSize: '12px', color: 'var(--err)' }}>{healthState.error}</div>
              )}
            </div>
          ) : null}
        </form>

        <div style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
          <div className="panel" style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
            <h2 style={{ fontSize: '17px' }}>Account &amp; Session</h2>
            <p style={{ fontSize: '13.5px', color: 'var(--ink-2)' }}>
              Authenticate with the FastAPI JWT session to run live Playwright sessions and guarded repository actions.
            </p>
            <div className="info-box" style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '8px' }}>
                <span style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>Current Identity</span>
                <span className={`badge ${user ? 'badge-ok' : ''}`}>
                  {user ? 'Authenticated' : 'Sandbox Guest'}
                </span>
              </div>
              <div className="mono" style={{ fontSize: '13px', color: 'var(--ink)' }} translate="no">
                {user ? user.email : 'demo@agentswarm.dev (sandbox)'}
              </div>
              {user?.full_name ? (
                <div style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>{user.full_name}</div>
              ) : null}
            </div>
            <div>
              {user ? (
                <button type="button" className="btn btn-secondary" onClick={logout}>
                  Sign Out
                </button>
              ) : (
                <button type="button" className="btn btn-primary" onClick={openAuth}>
                  Sign In
                </button>
              )}
            </div>
          </div>

          <div className="panel" style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
            <h2 style={{ fontSize: '17px' }}>Appearance &amp; Motion</h2>
            <p style={{ fontSize: '13.5px', color: 'var(--ink-2)' }}>
              Switch between Warm Porcelain Light mode and Warm Obsidian Dark mode, or pause ambient motion. Preferences persist locally.
            </p>
            <div className="info-box" style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: '6px', fontSize: '12.5px' }}>
                <span>Active Theme</span>
                <strong className="mono">
                  {theme === 'light' ? 'Warm Porcelain Light' : 'Warm Obsidian Dark'}
                </strong>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: '6px', fontSize: '12.5px' }}>
                <span>Ambient Motion</span>
                <strong className="mono">{motion === 'running' ? 'Running' : 'Paused'}</strong>
              </div>
            </div>
            <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap' }}>
              <button type="button" className="btn btn-secondary" onClick={toggleTheme}>
                Switch Theme
              </button>
              <button type="button" className="btn btn-secondary" onClick={toggleMotion}>
                {motion === 'running' ? 'Pause Motion' : 'Resume Motion'}
              </button>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
