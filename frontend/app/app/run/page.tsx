'use client';

import React, { Suspense, useEffect, useMemo, useRef, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useApp } from '@/components/AppProvider';
import {
  ApiError,
  getAvailableModels,
  listRepositories,
  startTestRun,
} from '@/lib/api';
import { DEFAULT_MODELS } from '@/lib/demo-data';
import type {
  ModelOption,
  RepositoryResponse,
  TestRunCreateRequest,
} from '@/lib/types';

interface RepoChoice {
  id: string;
  label: string;
}

const PRESETS: Record<
  'checkout' | 'auth' | 'docs',
  { url: string; objectives: string[] }
> = {
  checkout: {
    url: 'https://staging.acme.dev/checkout',
    objectives: ['Complete checkout flow', 'Verify tax computation'],
  },
  auth: {
    url: 'https://staging.acme.dev/auth/login',
    objectives: ['Verify email + JWT login', 'Check expired session redirect'],
  },
  docs: {
    url: 'https://staging.acme.dev/docs',
    objectives: ['Verify search keyboard shortcuts', 'Check documentation links'],
  },
};

function parseModelSelection(selection: string): {
  provider: string;
  modelName: string;
} {
  const idx = selection.indexOf(':');
  if (idx <= 0) {
    return { provider: 'google_genai', modelName: 'gemini-helium' };
  }
  return {
    provider: selection.slice(0, idx),
    modelName: selection.slice(idx + 1),
  };
}

function formatRepoLabel(repo: RepositoryResponse): string {
  const shortName = repo.repo_url.replace(/^https?:\/\/github\.com\//i, '');
  return `${shortName} (${repo.branch} · ${repo.framework})`;
}

function generateStreamId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `stream_${crypto.randomUUID().replace(/-/g, '').slice(0, 12)}`;
  }
  return `stream_${Math.random().toString(36).slice(2, 12)}`;
}

function LaunchRunContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const {
    dataMode,
    apiUrl,
    repos,
    objectives,
    addRun,
    addObjective,
    removeObjective,
    setObjectives,
    showToast,
  } = useApp();

  const urlInputRef = useRef<HTMLInputElement | null>(null);

  const initialUrlParam = searchParams.get('url');
  const [targetUrl, setTargetUrl] = useState<string>(
    initialUrlParam && initialUrlParam.trim()
      ? initialUrlParam.trim()
      : dataMode === 'live'
        ? ''
        : 'https://staging.acme.dev/checkout',
  );
  const [urlError, setUrlError] = useState<string>('');
  const [selectedRepoId, setSelectedRepoId] = useState<string>(
    dataMode === 'live' ? '' : (repos[0]?.id ?? 'repo_acme'),
  );
  const [modelOptions, setModelOptions] = useState<ModelOption[]>(DEFAULT_MODELS);
  const [selectedModelId, setSelectedModelId] = useState<string>(
    `${DEFAULT_MODELS[0]?.provider ?? 'google_genai'}:${DEFAULT_MODELS[0]?.model_name ?? 'gemini-helium'}`,
  );
  const [liveRepos, setLiveRepos] = useState<RepositoryResponse[] | null>(null);
  const [personaCount, setPersonaCount] = useState<number>(3);
  const [maxTurns, setMaxTurns] = useState<number>(60);
  const [objectiveInput, setObjectiveInput] = useState<string>('');
  const [useLiveBrowser, setUseLiveBrowser] = useState<boolean>(true);
  const [recordTraces, setRecordTraces] = useState<boolean>(true);
  const [submitting, setSubmitting] = useState<boolean>(false);

  useEffect(() => {
    if (initialUrlParam && initialUrlParam.trim()) {
      setTargetUrl(initialUrlParam.trim());
    }
  }, [initialUrlParam]);

  useEffect(() => {
    if (dataMode !== 'live') {
      setModelOptions(DEFAULT_MODELS);
      setLiveRepos(null);
      return;
    }

    setSelectedRepoId((prev) => (prev === 'repo_acme' || prev === 'repo_api' ? '' : prev));
    if (!initialUrlParam) {
      setTargetUrl((prev) => (prev === 'https://staging.acme.dev/checkout' ? '' : prev));
    }

    let ignore = false;
    Promise.all([getAvailableModels(apiUrl), listRepositories(undefined, apiUrl)])
      .then(([catalog, fetchedRepos]) => {
        if (ignore) return;
        const models = catalog.models?.length ? catalog.models : DEFAULT_MODELS;
        setModelOptions(models);
        const preferred = `${catalog.default_provider}:${catalog.default_model}`;
        const hasPreferred = models.some(
          (m) => `${m.provider}:${m.model_name}` === preferred,
        );
        if (hasPreferred) {
          setSelectedModelId(preferred);
        } else if (models[0]) {
          setSelectedModelId(`${models[0].provider}:${models[0].model_name}`);
        }
        setLiveRepos(fetchedRepos);
        setSelectedRepoId((prev) =>
          fetchedRepos.length > 0 && fetchedRepos.some((r) => r.id === prev)
            ? prev
            : fetchedRepos[0]?.id ?? '',
        );
      })
      .catch(() => {
        if (ignore) return;
        setModelOptions(DEFAULT_MODELS);
        setLiveRepos(null);
      });

    return () => {
      ignore = true;
    };
  }, [apiUrl, dataMode, initialUrlParam]);

  const repoChoices = useMemo<RepoChoice[]>(() => {
    if (dataMode === 'live') {
      return (liveRepos ?? []).map((r) => ({ id: r.id, label: formatRepoLabel(r) }));
    }
    return repos.map((r) => ({
      id: r.id,
      label: `${r.repo_url.replace(/^https?:\/\/github\.com\//i, '')} (${r.branch} · ${r.framework})`,
    }));
  }, [dataMode, liveRepos, repos]);

  const { provider, modelName } = useMemo(
    () => parseModelSelection(selectedModelId),
    [selectedModelId],
  );

  const previewPayload = useMemo(() => {
    const payload: TestRunCreateRequest & { repo_id?: string | null } = {
      project_id: 'proj-staging-demo',
      target_url: targetUrl.trim(),
      repo_id: selectedRepoId || null,
      persona_count: personaCount,
      max_turns: maxTurns,
      objectives,
      provider,
      model_name: modelName,
      use_live_browser: useLiveBrowser,
      record_traces: recordTraces,
    };
    return payload;
  }, [
    modelName,
    objectives,
    personaCount,
    maxTurns,
    provider,
    recordTraces,
    selectedRepoId,
    targetUrl,
    useLiveBrowser,
  ]);

  const applyPreset = (key: keyof typeof PRESETS) => {
    const preset = PRESETS[key];
    setTargetUrl(preset.url);
    setUrlError('');
    setObjectives(preset.objectives);
  };

  const handleAddObjective = () => {
    const trimmed = objectiveInput.trim();
    if (!trimmed) return;
    addObjective(trimmed);
    setObjectiveInput('');
  };

  const launchSandboxFallback = (cleanUrl: string, reason?: string) => {
    const fallbackId = `run_${Math.floor(1000 + Math.random() * 9000)}`;
    addRun({
      id: fallbackId,
      url: cleanUrl,
      status: 'healed',
      personas: personaCount,
      healed: 1,
      provider,
    });
    showToast(
      reason
        ? `Live API unavailable (${reason}) — started sandbox run ${fallbackId}`
        : `Launched swarm run ${fallbackId}`,
    );
    router.push(
      `/app/trace?runId=${encodeURIComponent(fallbackId)}&url=${encodeURIComponent(cleanUrl)}`,
    );
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanUrl = targetUrl.trim();
    if (!/^https?:\/\/.+/.test(cleanUrl)) {
      setUrlError('Target URL must begin with http:// or https://');
      urlInputRef.current?.focus();
      return;
    }
    setUrlError('');

    if (dataMode !== 'live') {
      launchSandboxFallback(cleanUrl);
      return;
    }

    const streamId = generateStreamId();
    const requestBody: TestRunCreateRequest = {
      project_id: 'proj-staging-demo',
      repo_id: selectedRepoId || null,
      target_url: cleanUrl,
      objectives,
      persona_count: personaCount,
      max_turns: maxTurns,
      provider,
      model_name: modelName,
      use_live_browser: useLiveBrowser,
      record_traces: recordTraces,
      stream_id: streamId,
    };

    setSubmitting(true);
    try {
      const started = await startTestRun(requestBody, apiUrl);
      showToast('Swarm started — streaming live trace');
      const params = new URLSearchParams({
        streamId: started.stream_id,
        url: started.target_url,
      });
      router.push(`/app/trace?${params.toString()}`);
    } catch (err) {
      if (err instanceof ApiError && err.status !== 0) {
        showToast(err.detail);
      } else {
        const msg =
          err instanceof ApiError
            ? err.detail
            : err instanceof Error
              ? err.message
              : 'Request failed';
        launchSandboxFallback(cleanUrl, msg);
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section className="app-section" aria-label="Launch Swarm Run">
      <div className="split-2">
        <form
          className="panel"
          onSubmit={handleSubmit}
          noValidate
          style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}
        >
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              gap: '10px',
              flexWrap: 'wrap',
            }}
          >
            <h2 style={{ fontSize: '18px' }}>Configure Swarm Run</h2>
            <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
              <button
                type="button"
                className="btn btn-secondary"
                style={{ height: '28px', fontSize: '12px' }}
                onClick={() => applyPreset('checkout')}
              >
                Checkout
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                style={{ height: '28px', fontSize: '12px' }}
                onClick={() => applyPreset('auth')}
              >
                Auth
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                style={{ height: '28px', fontSize: '12px' }}
                onClick={() => applyPreset('docs')}
              >
                Docs
              </button>
            </div>
          </div>

          <div className="field-group">
            <label htmlFor="run-target-url">Target URL</label>
            <input
              ref={urlInputRef}
              id="run-target-url"
              name="target_url"
              type="url"
              className="input"
              autoComplete="off"
              spellCheck={false}
              placeholder="https://your-app.com"
              aria-invalid={urlError ? 'true' : undefined}
              value={targetUrl}
              onChange={(e) => {
                setTargetUrl(e.target.value);
                if (urlError) setUrlError('');
              }}
            />
            <div className="field-err" aria-live="polite">
              {urlError}
            </div>
          </div>

          <div className="split-2">
            <div className="field-group">
              <label htmlFor="run-repo-select">Connected Repository</label>
              <select
                id="run-repo-select"
                name="repo_id"
                value={selectedRepoId}
                onChange={(e) => setSelectedRepoId(e.target.value)}
              >
                {repoChoices.map((repo) => (
                  <option key={repo.id} value={repo.id}>
                    {repo.label}
                  </option>
                ))}
                <option value="">None (Browser-only mode)</option>
              </select>
            </div>

            <div className="field-group">
              <label htmlFor="run-provider-select">LLM Provider &amp; Model</label>
              <select
                id="run-provider-select"
                name="provider"
                value={selectedModelId}
                onChange={(e) => setSelectedModelId(e.target.value)}
              >
                {modelOptions.map((model) => {
                  const value = `${model.provider}:${model.model_name}`;
                  return (
                    <option key={model.id || value} value={value}>
                      {model.provider} / {model.model_name}
                    </option>
                  );
                })}
              </select>
            </div>
          </div>

          <div className="split-2">
            <div className="field-group">
              <label htmlFor="run-persona-range">
                Synthetic QA Personas (<span className="num">{personaCount}</span>)
              </label>
              <input
                id="run-persona-range"
                name="persona_count"
                type="range"
                min={1}
                max={8}
                value={personaCount}
                onChange={(e) => setPersonaCount(Number(e.target.value))}
              />
            </div>

            <div className="field-group">
              <label htmlFor="run-max-turns-range">
                Max ReAct Turns (<span className="num">{maxTurns}</span>)
              </label>
              <input
                id="run-max-turns-range"
                name="max_turns"
                type="range"
                min={10}
                max={250}
                step={5}
                value={maxTurns}
                onChange={(e) => setMaxTurns(Number(e.target.value))}
              />
            </div>
          </div>

          <div className="field-group">
            <label htmlFor="run-objective-input">QA Objectives</label>
            <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
              <input
                id="run-objective-input"
                type="text"
                className="input"
                style={{ flex: '1 1 180px', minWidth: 0 }}
                autoComplete="off"
                placeholder="Add objective e.g. Verify promo code edge cases…"
                value={objectiveInput}
                onChange={(e) => setObjectiveInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    handleAddObjective();
                  }
                }}
              />
              <button
                type="button"
                className="btn btn-secondary"
                onClick={handleAddObjective}
              >
                Add
              </button>
            </div>
            <div
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                gap: '6px',
                marginTop: '6px',
              }}
            >
              {objectives.map((obj, idx) => (
                <button
                  key={`${obj}-${idx}`}
                  type="button"
                  className="badge badge-wrap"
                  onClick={() => removeObjective(idx)}
                  aria-label={`Remove objective ${obj}`}
                >
                  {obj} ×
                </button>
              ))}
            </div>
          </div>

          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '18px' }}>
            <label className="check-row">
              <input
                type="checkbox"
                checked={useLiveBrowser}
                onChange={(e) => setUseLiveBrowser(e.target.checked)}
              />
              Use live Chromium browser
            </label>
            <label className="check-row">
              <input
                type="checkbox"
                checked={recordTraces}
                onChange={(e) => setRecordTraces(e.target.checked)}
              />
              Record execution traces &amp; SSE frames
            </label>
          </div>

          <button
            type="submit"
            className="btn btn-primary btn-pill"
            disabled={submitting}
          >
            {submitting ? 'Launching Swarm Run…' : 'Start Autonomous Run'}
          </button>
        </form>

        <div
          className="panel"
          style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}
        >
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              flexWrap: 'wrap',
              gap: '8px',
            }}
          >
            <h2 style={{ fontSize: '16px' }}>TestRunCreateRequest Payload</h2>
            <span
              className="mono"
              style={{ fontSize: '12px', color: 'var(--ink-3)' }}
              translate="no"
            >
              POST /api/test-runs
            </span>
          </div>
          <pre
            className="code-pre"
            translate="no"
            style={{
              background: 'var(--code-bg)',
              borderRadius: 'var(--r-sm)',
              border: '1px solid var(--border)',
              flex: 1,
            }}
          >
            {JSON.stringify(previewPayload, null, 2)}
          </pre>
        </div>
      </div>
    </section>
  );
}

export default function LaunchRunPage() {
  return (
    <Suspense fallback={<div className="panel">Loading swarm launcher…</div>}>
      <LaunchRunContent />
    </Suspense>
  );
}
