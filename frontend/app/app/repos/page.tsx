'use client';

import React, { useEffect, useMemo, useState } from 'react';
import { useApp } from '@/components/AppProvider';
import {
  ApiError,
  connectRepository,
  indexRepository,
  listRepositories,
  retrieveRepositoryCode,
  updateRepository,
} from '@/lib/api';
import { queryRagCorpus } from '@/lib/demo-data';
import type {
  ChunkType,
  RepositoryResponse,
  RetrievedCodeChunk,
  SandboxRepo,
  TestFramework,
} from '@/lib/types';

interface NormalizedRepo {
  id: string;
  repo_url: string;
  branch: string;
  framework: TestFramework;
  test_directory: string;
  auto_pr_enabled: boolean;
  total_chunks: number;
  detected_selectors_count: number;
  storage_backend: string;
  isLive: boolean;
}

interface NormalizedChunkResult {
  id: string;
  header: string;
  badge: string;
  snippet: string;
  details: string[];
}

const CHUNK_FILTER_OPTIONS: Array<{ value: 'all' | ChunkType; label: string }> = [
  { value: 'all', label: 'All types' },
  { value: 'ui_component', label: 'ui_component' },
  { value: 'test_spec', label: 'test_spec' },
  { value: 'api_route', label: 'api_route' },
  { value: 'source', label: 'source' },
];

function normalizeSandboxRepo(repo: SandboxRepo): NormalizedRepo {
  return {
    id: repo.id,
    repo_url: repo.repo_url,
    branch: repo.branch,
    framework: repo.framework,
    test_directory: 'e2e',
    auto_pr_enabled: repo.auto_pr_enabled,
    total_chunks: repo.total_chunks,
    detected_selectors_count: repo.detected_selectors_count,
    storage_backend: 'pgvector',
    isLive: false,
  };
}

function normalizeLiveRepo(repo: RepositoryResponse): NormalizedRepo {
  return {
    id: repo.id,
    repo_url: repo.repo_url,
    branch: repo.branch,
    framework: repo.framework,
    test_directory: repo.test_directory || 'tests',
    auto_pr_enabled: repo.auto_pr_enabled,
    total_chunks: repo.index_summary?.total_chunks ?? 0,
    detected_selectors_count: repo.index_summary?.detected_selectors_count ?? 0,
    storage_backend: repo.index_summary?.storage_backend || 'pgvector',
    isLive: true,
  };
}

function normalizeLiveChunk(chunk: RetrievedCodeChunk): NormalizedChunkResult {
  const details: string[] = [];
  if (chunk.matched_terms.length > 0) {
    details.push(`terms: ${chunk.matched_terms.join(', ')}`);
  }
  if (chunk.selectors.length > 0) {
    details.push(`selectors: ${chunk.selectors.join(', ')}`);
  }
  return {
    id: chunk.chunk_id,
    header: `${chunk.file_path}:${chunk.start_line}-${chunk.end_line} · ${chunk.language}`,
    badge: chunk.chunk_type,
    snippet: chunk.snippet,
    details,
  };
}

export default function ReposPage() {
  const { dataMode, apiUrl, repos: sandboxRepos, updateRepoLocal, showToast } = useApp();

  const [liveRepos, setLiveRepos] = useState<RepositoryResponse[] | null>(null);
  const [addedSandboxRepos, setAddedSandboxRepos] = useState<SandboxRepo[]>([]);
  const [loadingRepos, setLoadingRepos] = useState<boolean>(false);
  const [usingFallback, setUsingFallback] = useState<boolean>(false);
  const [busyRepoId, setBusyRepoId] = useState<string | null>(null);

  // Connect Repository form state
  const [repoUrl, setRepoUrl] = useState<string>('');
  const [branch, setBranch] = useState<string>('main');
  const [framework, setFramework] = useState<TestFramework>('playwright');
  const [testDirectory, setTestDirectory] = useState<string>('e2e');
  const [autoPrEnabled, setAutoPrEnabled] = useState<boolean>(false);
  const [connectError, setConnectError] = useState<string>('');
  const [connecting, setConnecting] = useState<boolean>(false);

  // Hybrid RAG Playground state
  const [selectedRepoId, setSelectedRepoId] = useState<string>('repo_acme');
  const [ragQuery, setRagQuery] = useState<string>('#checkout-btn Checkout CartFooter');
  const [chunkTypeFilter, setChunkTypeFilter] = useState<'all' | ChunkType>('all');
  const [ragLoading, setRagLoading] = useState<boolean>(false);
  const [ragModeNote, setRagModeNote] = useState<string>('Local Hybrid RAG corpus');
  const [ragResults, setRagResults] = useState<NormalizedChunkResult[]>(() =>
    queryRagCorpus('#checkout-btn Checkout CartFooter').map((r, idx) => ({
      id: `sandbox-chunk-${idx}`,
      header: `${r.item.file}:${r.item.lines} · ${r.item.method}`,
      badge: r.item.type,
      snippet: r.item.text,
      details: [r.item.decision],
    })),
  );

  useEffect(() => {
    setAddedSandboxRepos([]);
  }, [sandboxRepos]);

  useEffect(() => {
    if (dataMode !== 'live') {
      setLiveRepos(null);
      setUsingFallback(false);
      setLoadingRepos(false);
      return;
    }

    let cancelled = false;
    setLoadingRepos(true);
    setUsingFallback(false);

    listRepositories(undefined, apiUrl)
      .then((res) => {
        if (cancelled) return;
        setLiveRepos(res);
      })
      .catch(() => {
        if (cancelled) return;
        setLiveRepos(null);
        setUsingFallback(true);
      })
      .finally(() => {
        if (!cancelled) setLoadingRepos(false);
      });

    return () => {
      cancelled = true;
    };
  }, [dataMode, apiUrl]);

  const repos = useMemo<NormalizedRepo[]>(() => {
    if (dataMode === 'live' && liveRepos !== null) {
      return liveRepos.map(normalizeLiveRepo);
    }
    return [...sandboxRepos, ...addedSandboxRepos].map(normalizeSandboxRepo);
  }, [dataMode, liveRepos, sandboxRepos, addedSandboxRepos]);

  useEffect(() => {
    if (repos.length > 0 && !repos.some((r) => r.id === selectedRepoId)) {
      setSelectedRepoId(repos[0].id);
    }
  }, [repos, selectedRepoId]);

  const handleConnectSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const cleanedUrl = repoUrl.trim();
    if (!/^https?:\/\/.+/.test(cleanedUrl) && !/^git@.+:.+/.test(cleanedUrl)) {
      setConnectError('Enter a valid repository URL starting with https://, http://, or git@');
      return;
    }
    setConnectError('');
    setConnecting(true);

    const payload = {
      repo_url: cleanedUrl,
      branch: branch.trim() || 'main',
      framework,
      test_directory: testDirectory.trim() || 'tests',
      auto_pr_enabled: autoPrEnabled,
    };

    try {
      if (dataMode === 'live') {
        const created = await connectRepository(payload, apiUrl);
        setLiveRepos((prev) => (prev ? [created, ...prev] : [created]));
        setSelectedRepoId(created.id);
        setRepoUrl('');
        showToast(`Connected repository ${created.repo_url}`);
      } else {
        const localRepo: SandboxRepo = {
          id: `repo_${Math.random().toString(36).slice(2, 6)}`,
          repo_url: payload.repo_url,
          branch: payload.branch,
          framework: payload.framework,
          auto_pr_enabled: payload.auto_pr_enabled,
          total_chunks: 48,
          detected_selectors_count: 16,
        };
        setAddedSandboxRepos((prev) => [localRepo, ...prev]);
        setSelectedRepoId(localRepo.id);
        setRepoUrl('');
        showToast(`Connected repository ${localRepo.repo_url} (sandbox)`);
      }
    } catch (err) {
      if (err instanceof ApiError && err.status >= 400) {
        setConnectError(err.detail);
        showToast(err.detail);
      } else {
        const fallbackRepo: SandboxRepo = {
          id: `repo_${Math.random().toString(36).slice(2, 6)}`,
          repo_url: payload.repo_url,
          branch: payload.branch,
          framework: payload.framework,
          auto_pr_enabled: payload.auto_pr_enabled,
          total_chunks: 48,
          detected_selectors_count: 16,
        };
        setAddedSandboxRepos((prev) => [fallbackRepo, ...prev]);
        setSelectedRepoId(fallbackRepo.id);
        setRepoUrl('');
        showToast(`Connected repository ${fallbackRepo.repo_url} (sandbox fallback)`);
      }
    } finally {
      setConnecting(false);
    }
  };

  const handleToggleAutoPr = async (repo: NormalizedRepo, nextChecked: boolean) => {
    setBusyRepoId(repo.id);
    try {
      if (dataMode === 'live' && repo.isLive) {
        const updated = await updateRepository(
          repo.id,
          { auto_pr_enabled: nextChecked },
          apiUrl,
        );
        setLiveRepos((prev) =>
          prev ? prev.map((item) => (item.id === repo.id ? updated : item)) : prev,
        );
      } else {
        updateRepoLocal(repo.id, { auto_pr_enabled: nextChecked });
        setAddedSandboxRepos((prev) =>
          prev.map((item) =>
            item.id === repo.id ? { ...item, auto_pr_enabled: nextChecked } : item,
          ),
        );
      }
      showToast(`${nextChecked ? 'Enabled' : 'Disabled'} auto_pr_enabled for ${repo.id}`);
    } catch (err) {
      if (err instanceof ApiError && err.status >= 400) {
        showToast(err.detail);
      } else {
        updateRepoLocal(repo.id, { auto_pr_enabled: nextChecked });
        showToast(`${nextChecked ? 'Enabled' : 'Disabled'} auto_pr_enabled (sandbox fallback)`);
      }
    } finally {
      setBusyRepoId(null);
    }
  };

  const handleReindex = async (repo: NormalizedRepo) => {
    setBusyRepoId(repo.id);
    try {
      if (dataMode === 'live' && repo.isLive) {
        const updated = await indexRepository(repo.id, {}, apiUrl);
        setLiveRepos((prev) =>
          prev ? prev.map((item) => (item.id === repo.id ? updated : item)) : prev,
        );
        const count = updated.index_summary?.total_chunks ?? repo.total_chunks;
        showToast(`Re-indexed ${repo.repo_url} (${count} chunks)`);
      } else {
        const nextChunks = repo.total_chunks + 4;
        updateRepoLocal(repo.id, { total_chunks: nextChunks });
        setAddedSandboxRepos((prev) =>
          prev.map((item) =>
            item.id === repo.id ? { ...item, total_chunks: nextChunks } : item,
          ),
        );
        showToast(`Re-indexed ${repo.repo_url} (${nextChunks} chunks)`);
      }
    } catch (err) {
      if (err instanceof ApiError && err.status >= 400) {
        showToast(err.detail);
      } else {
        const nextChunks = repo.total_chunks + 4;
        updateRepoLocal(repo.id, { total_chunks: nextChunks });
        showToast(`Re-indexed ${repo.repo_url} (${nextChunks} chunks)`);
      }
    } finally {
      setBusyRepoId(null);
    }
  };

  const runSandboxRag = (queryText: string, filterType: 'all' | ChunkType) => {
    const ranked = queryRagCorpus(queryText).filter(
      (entry) => filterType === 'all' || entry.item.type === filterType,
    );
    setRagResults(
      ranked.map((r, idx) => ({
        id: `sandbox-chunk-${idx}`,
        header: `${r.item.file}:${r.item.lines} · ${r.item.method}`,
        badge: r.item.type,
        snippet: r.item.text,
        details: [r.item.decision],
      })),
    );
    setRagModeNote('Local Hybrid RAG corpus');
  };

  const handleRagSearch = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const cleaned = ragQuery.trim();
    const targetRepo = repos.find((r) => r.id === selectedRepoId) ?? repos[0];

    if (dataMode === 'live' && targetRepo?.isLive) {
      setRagLoading(true);
      try {
        const chunks = await retrieveRepositoryCode(
          targetRepo.id,
          {
            query: cleaned,
            chunk_types: chunkTypeFilter === 'all' ? undefined : [chunkTypeFilter],
            top_k: 6,
          },
          apiUrl,
        );
        setRagResults(chunks.map(normalizeLiveChunk));
        setRagModeNote(`Live pgvector + lexical index (${targetRepo.id})`);
      } catch (err) {
        runSandboxRag(cleaned, chunkTypeFilter);
        setRagModeNote('Sandbox fallback corpus');
        if (err instanceof ApiError && err.status >= 400) {
          showToast(`${err.detail} · showing sandbox corpus`);
        }
      } finally {
        setRagLoading(false);
      }
      return;
    }

    runSandboxRag(cleaned, chunkTypeFilter);
  };

  const activeRepoForEndpoint = repos.find((r) => r.id === selectedRepoId) ?? repos[0];

  return (
    <section className="app-section" aria-label="Repositories and Hybrid RAG">
      <div className="panel" style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: '8px',
          }}
        >
          <div>
            <h2 style={{ fontSize: '16px' }}>Connect Repository</h2>
            <p style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>
              Register a source or E2E repository for Hybrid Code-Aware RAG indexing and guarded PR drafts.
            </p>
          </div>
          {loadingRepos ? (
            <span className="badge badge-brand">Loading repositories…</span>
          ) : usingFallback ? (
            <span className="badge badge-warn">Backend unreachable · Sandbox fallback</span>
          ) : null}
        </div>

        <form
          onSubmit={handleConnectSubmit}
          noValidate
          style={{
            display: 'grid',
            gridTemplateColumns: 'minmax(220px, 2fr) minmax(110px, 0.8fr) minmax(120px, 0.8fr) minmax(110px, 0.8fr) auto',
            gap: '10px',
            alignItems: 'end',
          }}
        >
          <div className="field-group">
            <label htmlFor="connect-repo-url">Repository URL</label>
            <input
              id="connect-repo-url"
              type="url"
              className="input mono"
              value={repoUrl}
              onChange={(e) => setRepoUrl(e.target.value)}
              placeholder="https://github.com/acme/storefront"
              aria-invalid={connectError ? 'true' : undefined}
              spellCheck={false}
              autoComplete="off"
            />
          </div>

          <div className="field-group">
            <label htmlFor="connect-repo-branch">Branch</label>
            <input
              id="connect-repo-branch"
              type="text"
              className="input mono"
              value={branch}
              onChange={(e) => setBranch(e.target.value)}
              placeholder="main"
            />
          </div>

          <div className="field-group">
            <label htmlFor="connect-repo-framework">Framework</label>
            <select
              id="connect-repo-framework"
              value={framework}
              onChange={(e) => setFramework(e.target.value as TestFramework)}
            >
              <option value="playwright">playwright</option>
              <option value="cypress">cypress</option>
              <option value="selenium">selenium</option>
            </select>
          </div>

          <div className="field-group">
            <label htmlFor="connect-repo-test-dir">Test directory</label>
            <input
              id="connect-repo-test-dir"
              type="text"
              className="input mono"
              value={testDirectory}
              onChange={(e) => setTestDirectory(e.target.value)}
              placeholder="e2e"
            />
          </div>

          <button type="submit" className="btn btn-primary" disabled={connecting}>
            {connecting ? 'Connecting…' : 'Connect Repo'}
          </button>

          <div style={{ gridColumn: '1 / -1', display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px', alignItems: 'center' }}>
            <label className="check-row">
              <input
                type="checkbox"
                checked={autoPrEnabled}
                onChange={(e) => setAutoPrEnabled(e.target.checked)}
              />
              Enable <code translate="no">auto_pr_enabled</code> (requires human approval before PR creation)
            </label>
            {connectError ? <span className="field-err">{connectError}</span> : null}
          </div>
        </form>
      </div>

      <div className="split-2">
        {repos.map((repo) => {
          const isBusy = busyRepoId === repo.id;
          return (
            <div
              key={repo.id}
              className="panel"
              style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}
            >
              <div
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  gap: '8px',
                }}
              >
                <strong
                  className="mono"
                  style={{
                    fontSize: '13.5px',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                  translate="no"
                  title={repo.repo_url}
                >
                  {repo.repo_url}
                </strong>
                <span className="badge badge-ok" translate="no">
                  {repo.storage_backend}
                </span>
              </div>

              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(3, minmax(0, 1fr))',
                  gap: '8px',
                  fontSize: '12.5px',
                  color: 'var(--ink-2)',
                }}
              >
                <div>
                  Branch: <strong className="mono">{repo.branch}</strong>
                </div>
                <div>
                  Chunks: <strong className="num">{repo.total_chunks}</strong>
                </div>
                <div>
                  Selectors: <strong className="num">{repo.detected_selectors_count}</strong>
                </div>
              </div>

              <div
                style={{
                  display: 'flex',
                  gap: '8px',
                  alignItems: 'center',
                  fontSize: '12px',
                  color: 'var(--ink-3)',
                }}
              >
                <span className="kbd-chip" translate="no">
                  {repo.framework}
                </span>
                <span className="mono" translate="no">
                  dir: {repo.test_directory}
                </span>
              </div>

              <div
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  gap: '10px',
                  flexWrap: 'wrap',
                }}
              >
                <label className="check-row">
                  <input
                    type="checkbox"
                    checked={repo.auto_pr_enabled}
                    disabled={isBusy}
                    onChange={(e) => handleToggleAutoPr(repo, e.target.checked)}
                  />
                  auto_pr_enabled
                </label>

                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={isBusy}
                  onClick={() => handleReindex(repo)}
                >
                  {isBusy ? 'Working…' : 'Re-index Repo'}
                </button>
              </div>
            </div>
          );
        })}
      </div>

      <div className="panel" style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: '10px',
          }}
        >
          <div>
            <h2 style={{ fontSize: '16px' }}>Hybrid Code-Aware RAG Playground</h2>
            <p style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>
              Query indexed specs, components, and API routes by broken selector or symbol.
            </p>
          </div>
          <span className="mono" style={{ fontSize: '12px', color: 'var(--ink-3)' }} translate="no">
            POST /api/repositories/{activeRepoForEndpoint?.id || 'repo_acme'}/retrieve
          </span>
        </div>

        <form onSubmit={handleRagSearch} style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }} noValidate>
          <label htmlFor="rag-repo-select" className="sr-only">
            Target repository for retrieval
          </label>
          <select
            id="rag-repo-select"
            value={selectedRepoId}
            onChange={(e) => setSelectedRepoId(e.target.value)}
          >
            {repos.map((r) => (
              <option key={r.id} value={r.id}>
                {r.id} ({r.branch})
              </option>
            ))}
          </select>

          <label htmlFor="rag-query-input" className="sr-only">
            Hybrid RAG query
          </label>
          <input
            id="rag-query-input"
            type="text"
            className="input"
            autoComplete="off"
            spellCheck={false}
            style={{ flex: 1, minWidth: '220px' }}
            value={ragQuery}
            onChange={(e) => setRagQuery(e.target.value)}
            placeholder="Search selector, component, or API route…"
          />

          <button type="submit" className="btn btn-primary" disabled={ragLoading}>
            {ragLoading ? 'Retrieving…' : 'Retrieve Chunks'}
          </button>
        </form>

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '8px' }}>
          <div className="pill-row">
            {CHUNK_FILTER_OPTIONS.map((opt) => (
              <button
                key={opt.value}
                type="button"
                className={`choice-pill${chunkTypeFilter === opt.value ? ' active' : ''}`}
                onClick={() => setChunkTypeFilter(opt.value)}
              >
                {opt.label}
              </button>
            ))}
          </div>
          <span className="mono" style={{ fontSize: '11.5px', color: 'var(--ink-3)' }}>
            {ragModeNote}
          </span>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
          {ragResults.length === 0 ? (
            <div className="info-box">No code chunks matched the current query and filter.</div>
          ) : (
            ragResults.map((chunk) => (
              <div key={chunk.id} className="diff-card">
                <div className="diff-head">
                  <span translate="no">{chunk.header}</span>
                  <span className="badge badge-brand">{chunk.badge}</span>
                </div>
                <pre
                  className="code-pre"
                  style={{ padding: '10px 12px', fontSize: '12px', whiteSpace: 'pre-wrap' }}
                  translate="no"
                >
                  {chunk.snippet}
                </pre>
                {chunk.details.length > 0 ? (
                  <div
                    style={{
                      padding: '6px 12px',
                      borderTop: '1px solid rgba(255, 255, 255, 0.08)',
                      fontSize: '11.5px',
                      color: '#94A3B8',
                    }}
                  >
                    {chunk.details.join(' · ')}
                  </div>
                ) : null}
              </div>
            ))
          )}
        </div>
      </div>
    </section>
  );
}
