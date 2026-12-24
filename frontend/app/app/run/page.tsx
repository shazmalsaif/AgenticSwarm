'use client';

import React, { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useApp } from '@/components/AppProvider';
import {
  ApiError,
  getAvailableModels,
  listRepositories,
  startTestRun,
} from '@/lib/api';
import type {
  ModelOption,
  RepositoryResponse,
  TestRunCreateRequest,
} from '@/lib/types';

function parseModelSelection(selection: string): {
  provider: string;
  modelName: string;
} {
  const idx = selection.indexOf(':');
  if (idx <= 0) {
    return { provider: '', modelName: '' };
  }
  return {
    provider: selection.slice(0, idx),
    modelName: selection.slice(idx + 1),
  };
}

function formatRepoLabel(repo: RepositoryResponse): string {
  const shortName = repo.repo_url.replace(/^https?:\/\/github\.com\//i, '');
  const chunks = repo.index_summary?.total_chunks ?? 0;
  const gNodes = repo.index_summary?.graph_nodes_count ?? 0;
  return `${shortName} (${repo.branch} · ${repo.framework} · ${chunks} chunks · ${gNodes} graph nodes)`;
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
    apiUrl,
    objectives,
    addObjective,
    removeObjective,
    showToast,
  } = useApp();

  const urlInputRef = useRef<HTMLInputElement | null>(null);

  const initialUrlParam = searchParams.get('url');
  const [targetUrl, setTargetUrl] = useState<string>(
    initialUrlParam && initialUrlParam.trim() ? initialUrlParam.trim() : '',
  );
  const [urlError, setUrlError] = useState<string>('');
  const [submitError, setSubmitError] = useState<string>('');
  const [catalogError, setCatalogError] = useState<string>('');
  const [loadingConfig, setLoadingConfig] = useState<boolean>(true);
  const [selectedRepoId, setSelectedRepoId] = useState<string>('');
  const [modelOptions, setModelOptions] = useState<ModelOption[]>([]);
  const [selectedModelId, setSelectedModelId] = useState<string>('');
  const [liveRepos, setLiveRepos] = useState<RepositoryResponse[]>([]);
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

  const loadConfig = useCallback(async () => {
    setLoadingConfig(true);
    setCatalogError('');
    try {
      const [catalog, fetchedRepos] = await Promise.all([
        getAvailableModels(apiUrl),
        listRepositories(undefined, apiUrl),
      ]);
      const models = Array.isArray(catalog.models) ? catalog.models : [];
      setModelOptions(models);
      const preferred =
        catalog.default_provider && catalog.default_model
          ? `${catalog.default_provider}:${catalog.default_model}`
          : '';
      if (preferred && models.some((m) => `${m.provider}:${m.model_name}` === preferred)) {
        setSelectedModelId(preferred);
      } else if (models[0]) {
        setSelectedModelId(`${models[0].provider}:${models[0].model_name}`);
      } else {
        setSelectedModelId('');
      }
      setLiveRepos(fetchedRepos);
      setSelectedRepoId((prev) =>
        prev && fetchedRepos.some((r) => r.id === prev) ? prev : (fetchedRepos[0]?.id ?? ''),
      );
    } catch (err) {
      setModelOptions([]);
      setLiveRepos([]);
      setCatalogError(
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : 'Unable to reach FastAPI backend',
      );
    } finally {
      setLoadingConfig(false);
    }
  }, [apiUrl]);

  useEffect(() => {
    void loadConfig();
  }, [loadConfig]);

  const { provider, modelName } = useMemo(
    () => parseModelSelection(selectedModelId),
    [selectedModelId],
  );

  const previewPayload = useMemo<TestRunCreateRequest>(() => ({
    project_id: null,
    target_url: targetUrl.trim(),
    repo_id: selectedRepoId || null,
    persona_count: personaCount,
    max_turns: maxTurns,
    objectives,
    provider: provider || null,
    model_name: modelName || null,
    use_live_browser: useLiveBrowser,
    record_traces: recordTraces,
  }), [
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

  const handleAddObjective = () => {
    const trimmed = objectiveInput.trim();
    if (!trimmed) return;
    addObjective(trimmed);
    setObjectiveInput('');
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
    setSubmitError('');

    const streamId = generateStreamId();
    const requestBody: TestRunCreateRequest = {
      ...previewPayload,
      target_url: cleanUrl,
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
      const msg =
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : 'Failed to launch swarm run';
      setSubmitError(msg);
      showToast(msg);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section className="app-section" aria-label="Launch Swarm Run">
      {catalogError ? (
        <div
          className="panel"
          style={{
            borderColor: 'rgba(220, 38, 38, 0.35)',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: '10px',
            flexWrap: 'wrap',
          }}
        >
          <span style={{ fontSize: '13px', color: 'var(--err)' }}>{catalogError}</span>
          <button type="button" className="btn btn-secondary" onClick={() => void loadConfig()}>
            Retry
          </button>
        </div>
      ) : null}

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
            {loadingConfig ? <span className="badge badge-brand">Loading config…</span> : null}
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
                {liveRepos.map((repo) => (
                  <option key={repo.id} value={repo.id}>
                    {formatRepoLabel(repo)}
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
                disabled={modelOptions.length === 0}
                onChange={(e) => setSelectedModelId(e.target.value)}
              >
                {modelOptions.length === 0 ? (
                  <option value="">
                    {loadingConfig ? 'Loading models…' : 'No models loaded'}
                  </option>
                ) : (
                  modelOptions.map((model) => {
                    const value = `${model.provider}:${model.model_name}`;
                    return (
                      <option key={model.id || value} value={value}>
                        {model.provider} / {model.model_name}
                      </option>
                    );
                  })
                )}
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
                placeholder="Add objective e.g. Verify signup validation…"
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
            {objectives.length > 0 ? (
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
            ) : null}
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

          {submitError ? (
            <div className="field-err" aria-live="polite">
              {submitError}
            </div>
          ) : null}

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
              POST /api/test-runs/start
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
