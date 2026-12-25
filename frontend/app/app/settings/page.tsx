'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { useApp } from '@/components/AppProvider';
import {
  ApiError,
  deleteAllHistory,
  getHealth,
  getStorageUsage,
  purgeAllMedia,
} from '@/lib/api';
import type { HealthResponse, StorageUsageResponse } from '@/lib/types';

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

const PR_GUARD_KEY = 'agentswarm-guard-pr-approval';
const STRICT_RAG_KEY = 'agentswarm-guard-strict-rag';

export default function SettingsPage() {
  const {
    theme,
    motion,
    apiUrl,
    user,
    toggleTheme,
    toggleMotion,
    setApiUrl,
    openAuth,
    logout,
    refreshBackendStatus,
    showToast,
  } = useApp();

  const [urlInput, setUrlInput] = useState<string>(apiUrl);
  const [urlError, setUrlError] = useState<string>('');
  const [prGuard, setPrGuard] = useState<boolean>(true);
  const [strictRag, setStrictRag] = useState<boolean>(true);

  const [checkingHealth, setCheckingHealth] = useState<boolean>(false);
  const [storageUsage, setStorageUsage] = useState<StorageUsageResponse | null>(null);
  const [storageLoading, setStorageLoading] = useState<boolean>(false);
  const [storageBusy, setStorageBusy] = useState<'media' | 'history' | null>(null);
  const [healthState, setHealthState] = useState<{
    ok: boolean;
    health?: HealthResponse;
    error?: string;
    checkedUrl: string;
  } | null>(null);

  useEffect(() => {
    setUrlInput(apiUrl);
  }, [apiUrl]);

  const loadStorageUsage = useCallback(async () => {
    if (!user) return;
    setStorageLoading(true);
    try {
      const stats = await getStorageUsage(apiUrl);
      setStorageUsage(stats);
    } catch {
      // Keep prior stats if request fails
    } finally {
      setStorageLoading(false);
    }
  }, [apiUrl, user]);

  useEffect(() => {
    void loadStorageUsage();
  }, [loadStorageUsage]);

  const handlePurgeMedia = async () => {
    if (storageBusy) return;
    setStorageBusy('media');
    try {
      const res = await purgeAllMedia(apiUrl);
      setStorageUsage(res.usage);
      showToast(
        `Cleared ${res.screenshots_removed} screenshot(s) and ${res.videos_removed} video(s); reports preserved.`,
      );
    } catch (err) {
      showToast(err instanceof ApiError ? err.detail : 'Failed to clear screenshots');
    } finally {
      setStorageBusy(null);
    }
  };

  const handleDeleteHistory = async () => {
    if (storageBusy) return;
    setStorageBusy('history');
    try {
      const res = await deleteAllHistory(apiUrl);
      setStorageUsage(res.usage);
      void refreshBackendStatus();
      showToast(
        `Deleted ${res.runs_deleted} run(s) and ${res.findings_deleted} finding(s).`,
      );
    } catch (err) {
      showToast(err instanceof ApiError ? err.detail : 'Failed to delete history');
    } finally {
      setStorageBusy(null);
    }
  };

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

  const handleUseDefaultUrl = () => {
    setUrlError('');
    setApiUrl('');
    showToast('Reset API endpoint to environment default');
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
          : 'Endpoint unreachable from browser';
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
              placeholder="https://api.shazamalsaif.dev"
            />
            {urlError ? <span className="field-err">{urlError}</span> : null}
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
            Require Hybrid + Graph Code RAG match before HealingAgent patch
          </label>

          <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap', marginTop: '6px' }}>
            <button type="submit" className="btn btn-primary">
              Save Preferences
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              disabled={checkingHealth}
              onClick={() => void handleCheckBackend()}
            >
              {checkingHealth ? 'Checking…' : 'Check Backend Status'}
            </button>
            <button type="button" className="btn btn-secondary" onClick={handleUseDefaultUrl}>
              Use Default URL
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
                  {user ? 'Authenticated' : 'Guest'}
                </span>
              </div>
              <div className="mono" style={{ fontSize: '13px', color: 'var(--ink)' }} translate="no">
                {user ? user.email : 'Not signed in'}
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
                <button type="button" className="btn btn-primary" onClick={() => openAuth('/app/settings')}>
                  Sign In
                </button>
              )}
            </div>
          </div>

          <div className="panel" style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
              <h2 style={{ fontSize: '17px' }}>Storage &amp; History Management</h2>
              <button
                type="button"
                className="btn btn-secondary"
                style={{ height: '28px', fontSize: '12px' }}
                disabled={storageLoading}
                onClick={() => void loadStorageUsage()}
              >
                {storageLoading ? 'Refreshing…' : 'Refresh Usage'}
              </button>
            </div>
            <p style={{ fontSize: '13px', color: 'var(--ink-2)' }}>
              Screenshots, DOM snapshots, and videos are automatically deleted after{' '}
              <strong>{storageUsage?.media_ttl_hours ?? 12} hours</strong> to protect server disk space while preserving pass/fail reports and findings.
            </p>
            <div className="info-box" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(140px, 1fr))', gap: '8px', fontSize: '12.5px' }}>
              <div>
                <span style={{ color: 'var(--ink-2)' }}>Test Runs:</span>{' '}
                <strong className="num">{storageUsage?.runs_count ?? '—'}</strong>
              </div>
              <div>
                <span style={{ color: 'var(--ink-2)' }}>Findings:</span>{' '}
                <strong className="num">{storageUsage?.findings_count ?? '—'}</strong>
              </div>
              <div>
                <span style={{ color: 'var(--ink-2)' }}>Screenshots:</span>{' '}
                <strong className="num">{storageUsage?.screenshots_count ?? '—'}</strong>
              </div>
              <div>
                <span style={{ color: 'var(--ink-2)' }}>Videos:</span>{' '}
                <strong className="num">{storageUsage?.videos_count ?? '—'}</strong>
              </div>
              <div>
                <span style={{ color: 'var(--ink-2)' }}>Media Size:</span>{' '}
                <strong className="num">{storageUsage ? formatBytes(storageUsage.estimated_media_bytes) : '—'}</strong>
              </div>
              <div>
                <span style={{ color: 'var(--ink-2)' }}>Total Size:</span>{' '}
                <strong className="num">{storageUsage ? formatBytes(storageUsage.estimated_total_bytes) : '—'}</strong>
              </div>
            </div>
            <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap' }}>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={storageBusy !== null}
                onClick={() => void handlePurgeMedia()}
              >
                {storageBusy === 'media' ? 'Clearing…' : 'Clear All Screenshots & DOM'}
              </button>
              <button
                type="button"
                className="btn btn-danger"
                disabled={storageBusy !== null}
                onClick={() => void handleDeleteHistory()}
              >
                {storageBusy === 'history' ? 'Deleting…' : 'Delete All Run History'}
              </button>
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
