'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { useApp } from '@/components/AppProvider';
import {
  ApiError,
  connectRepository,
  diagnoseRepository,
  disconnectRepository,
  indexRepository,
  listRepositories,
  retrieveRepositoryCode,
  updateRepository,
} from '@/lib/api';
import type {
  ChunkType,
  CodeAwareDiagnosis,
  RepositoryResponse,
  RetrievedCodeChunk,
  TestFramework,
} from '@/lib/types';

type PlaygroundMode = 'retrieve' | 'diagnose';

const CHUNK_FILTER_OPTIONS: Array<{ value: 'all' | ChunkType; label: string }> = [
  { value: 'all', label: 'All types' },
  { value: 'ui_component', label: 'ui_component' },
  { value: 'test_spec', label: 'test_spec' },
  { value: 'api_route', label: 'api_route' },
  { value: 'source', label: 'source' },
];

export default function ReposPage() {
  const { apiUrl, showToast } = useApp();

  const [repos, setRepos] = useState<RepositoryResponse[]>([]);
  const [loadingRepos, setLoadingRepos] = useState<boolean>(true);
  const [reposError, setReposError] = useState<string>('');
  const [busyRepoId, setBusyRepoId] = useState<string | null>(null);

  // Connect Repository form state
  const [repoUrl, setRepoUrl] = useState<string>('');
  const [branch, setBranch] = useState<string>('main');
  const [framework, setFramework] = useState<TestFramework>('playwright');
  const [testDirectory, setTestDirectory] = useState<string>('e2e');
  const [autoPrEnabled, setAutoPrEnabled] = useState<boolean>(false);
  const [connectError, setConnectError] = useState<string>('');
  const [connecting, setConnecting] = useState<boolean>(false);

  // Hybrid + Graph RAG Playground state
  const [playgroundMode, setPlaygroundMode] = useState<PlaygroundMode>('retrieve');
  const [selectedRepoId, setSelectedRepoId] = useState<string>('');
  const [ragQuery, setRagQuery] = useState<string>('');
  const [failedSelector, setFailedSelector] = useState<string>('');
  const [targetUrl, setTargetUrl] = useState<string>('');
  const [chunkTypeFilter, setChunkTypeFilter] = useState<'all' | ChunkType>('all');
  const [useGraphExpansion, setUseGraphExpansion] = useState<boolean>(true);
  const [maxGraphHops, setMaxGraphHops] = useState<number>(3);
  const [ragLoading, setRagLoading] = useState<boolean>(false);
  const [ragError, setRagError] = useState<string>('');
  const [ragSearched, setRagSearched] = useState<boolean>(false);
  const [ragResults, setRagResults] = useState<RetrievedCodeChunk[]>([]);

  // Diagnose Failure state
  const [diagErrorMsg, setDiagErrorMsg] = useState<string>('');
  const [diagHttpStatus, setDiagHttpStatus] = useState<string>('');
  const [diagnosis, setDiagnosis] = useState<CodeAwareDiagnosis | null>(null);

  const loadRepositories = useCallback(async () => {
    setLoadingRepos(true);
    setReposError('');
    try {
      const res = await listRepositories(undefined, apiUrl);
      setRepos(res);
      setSelectedRepoId((prev) =>
        prev && res.some((r) => r.id === prev) ? prev : (res[0]?.id ?? ''),
      );
    } catch (err) {
      setRepos([]);
      setReposError(
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : 'Unable to load repositories from backend',
      );
    } finally {
      setLoadingRepos(false);
    }
  }, [apiUrl]);

  useEffect(() => {
    void loadRepositories();
  }, [loadRepositories]);

  const handleConnectSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const cleanedUrl = repoUrl.trim();
    if (!/^https?:\/\/.+/.test(cleanedUrl) && !/^git@.+:.+/.test(cleanedUrl)) {
      setConnectError('Enter a valid repository URL starting with https://, http://, or git@');
      return;
    }
    setConnectError('');
    setConnecting(true);

    try {
      const created = await connectRepository(
        {
          repo_url: cleanedUrl,
          branch: branch.trim() || 'main',
          framework,
          test_directory: testDirectory.trim() || 'e2e',
          auto_pr_enabled: autoPrEnabled,
        },
        apiUrl,
      );
      setRepos((prev) => [created, ...prev]);
      setSelectedRepoId(created.id);
      setRepoUrl('');
      showToast(`Connected repository ${created.repo_url}`);
    } catch (err) {
      const msg = err instanceof ApiError ? err.detail : 'Failed to connect repository';
      setConnectError(msg);
      showToast(msg);
    } finally {
      setConnecting(false);
    }
  };

  const handleToggleAutoPr = async (repo: RepositoryResponse, nextChecked: boolean) => {
    setBusyRepoId(repo.id);
    try {
      const updated = await updateRepository(
        repo.id,
        { auto_pr_enabled: nextChecked },
        apiUrl,
      );
      setRepos((prev) => prev.map((item) => (item.id === repo.id ? updated : item)));
      showToast(`${nextChecked ? 'Enabled' : 'Disabled'} auto_pr_enabled for ${repo.id}`);
    } catch (err) {
      showToast(err instanceof ApiError ? err.detail : 'Failed to update repository');
    } finally {
      setBusyRepoId(null);
    }
  };

  const handleReindex = async (repo: RepositoryResponse) => {
    setBusyRepoId(repo.id);
    try {
      const updated = await indexRepository(repo.id, {}, apiUrl);
      setRepos((prev) => prev.map((item) => (item.id === repo.id ? updated : item)));
      const chunks = updated.index_summary?.total_chunks ?? 0;
      const gNodes = updated.index_summary?.graph_nodes_count ?? 0;
      const gEdges = updated.index_summary?.graph_edges_count ?? 0;
      showToast(`Indexed ${repo.repo_url} (${chunks} chunks · ${gNodes} nodes / ${gEdges} edges)`);
    } catch (err) {
      showToast(err instanceof ApiError ? err.detail : 'Failed to index repository');
    } finally {
      setBusyRepoId(null);
    }
  };

  const handleDisconnect = async (repo: RepositoryResponse) => {
    setBusyRepoId(repo.id);
    try {
      await disconnectRepository(repo.id, apiUrl);
      setRepos((prev) => {
        const next = prev.filter((item) => item.id !== repo.id);
        setSelectedRepoId((curr) => (curr === repo.id ? (next[0]?.id ?? '') : curr));
        return next;
      });
      showToast(`Disconnected ${repo.repo_url}`);
    } catch (err) {
      showToast(err instanceof ApiError ? err.detail : 'Failed to disconnect repository');
    } finally {
      setBusyRepoId(null);
    }
  };

  const handleRetrieve = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!selectedRepoId) {
      setRagError('Connect and index a repository first.');
      return;
    }
    setRagError('');
    setRagLoading(true);
    setRagSearched(true);
    try {
      const chunks = await retrieveRepositoryCode(
        selectedRepoId,
        {
          query: ragQuery.trim(),
          failed_selector: failedSelector.trim() || null,
          target_url: targetUrl.trim() || null,
          chunk_types: chunkTypeFilter === 'all' ? undefined : [chunkTypeFilter],
          top_k: 8,
          use_graph_expansion: useGraphExpansion,
          max_graph_hops: maxGraphHops,
        },
        apiUrl,
      );
      setRagResults(chunks);
    } catch (err) {
      setRagResults([]);
      setRagError(err instanceof ApiError ? err.detail : 'Failed to retrieve code chunks');
    } finally {
      setRagLoading(false);
    }
  };

  const handleDiagnose = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!selectedRepoId) {
      setRagError('Connect and index a repository first.');
      return;
    }
    setRagError('');
    setRagLoading(true);
    try {
      const parsedStatus = diagHttpStatus.trim() ? Number(diagHttpStatus.trim()) : null;
      const result = await diagnoseRepository(
        selectedRepoId,
        {
          failed_selector: failedSelector.trim() || null,
          target_url: targetUrl.trim() || null,
          error_message: diagErrorMsg.trim() || 'Locator failed to resolve',
          http_status: parsedStatus && Number.isFinite(parsedStatus) ? parsedStatus : null,
          top_k: 6,
        },
        apiUrl,
      );
      setDiagnosis(result);
    } catch (err) {
      setDiagnosis(null);
      setRagError(err instanceof ApiError ? err.detail : 'Failed to diagnose failure');
    } finally {
      setRagLoading(false);
    }
  };

  const renderChunkCard = (chunk: RetrievedCodeChunk) => {
    const details: string[] = [
      `score ${chunk.score.toFixed(3)}`,
      `vector ${chunk.vector_score.toFixed(3)}`,
      `lexical ${chunk.lexical_score.toFixed(3)}`,
    ];
    if (chunk.matched_terms.length > 0) {
      details.push(`terms: ${chunk.matched_terms.join(', ')}`);
    }
    if (chunk.selectors.length > 0) {
      details.push(`selectors: ${chunk.selectors.join(', ')}`);
    }
    const hasGraph = chunk.graph_hops !== null && chunk.graph_hops !== undefined;

    return (
      <div key={chunk.chunk_id} className="diff-card">
        <div className="diff-head" style={{ flexWrap: 'wrap', gap: '8px' }}>
          <span translate="no">
            {chunk.file_path}:{chunk.start_line}-{chunk.end_line} · {chunk.language}
          </span>
          <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap', alignItems: 'center' }}>
            {hasGraph ? (
              <span className="badge badge-heal" translate="no">
                {chunk.graph_hops}-hop · graph {(chunk.graph_score ?? 0).toFixed(2)}
              </span>
            ) : null}
            <span className="badge badge-brand" translate="no">
              {chunk.chunk_type}
            </span>
          </div>
        </div>
        <pre
          className="code-pre"
          style={{ padding: '10px 12px', fontSize: '12px', whiteSpace: 'pre-wrap' }}
          translate="no"
        >
          {chunk.snippet}
        </pre>
        <div
          style={{
            padding: '6px 12px',
            borderTop: '1px solid rgba(255, 255, 255, 0.08)',
            fontSize: '11.5px',
            color: '#94A3B8',
            display: 'flex',
            flexDirection: 'column',
            gap: '4px',
          }}
        >
          <span>{details.join(' · ')}</span>
          {hasGraph && chunk.graph_path && chunk.graph_path.length > 0 ? (
            <span className="mono" style={{ color: '#5EEAD4' }} translate="no">
              path: {chunk.graph_path.join(' → ')}
            </span>
          ) : null}
        </div>
      </div>
    );
  };

  return (
    <section className="app-section" aria-label="Repositories and Graph Code RAG">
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
              Register a source or E2E repository for Hybrid + Graph Code RAG indexing and human-approved PR drafts.
            </p>
          </div>
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
            {loadingRepos ? <span className="badge badge-brand">Loading repositories…</span> : null}
            <button
              type="button"
              className="btn btn-secondary"
              style={{ height: '30px', fontSize: '12px' }}
              disabled={loadingRepos}
              onClick={() => void loadRepositories()}
            >
              Refresh
            </button>
          </div>
        </div>

        <form onSubmit={handleConnectSubmit} noValidate className="repo-connect-grid">
          <div className="field-group">
            <label htmlFor="connect-repo-url">Repository URL</label>
            <input
              id="connect-repo-url"
              type="url"
              className="input mono"
              value={repoUrl}
              onChange={(e) => setRepoUrl(e.target.value)}
              placeholder="https://github.com/org/repository"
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

          <div
            style={{
              gridColumn: '1 / -1',
              display: 'flex',
              justifyContent: 'space-between',
              flexWrap: 'wrap',
              gap: '8px',
              alignItems: 'center',
            }}
          >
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

      {reposError ? (
        <div
          className="panel"
          style={{
            borderColor: 'rgba(220, 38, 38, 0.35)',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: '10px',
          }}
        >
          <span style={{ fontSize: '13px', color: 'var(--err)' }}>{reposError}</span>
          <button type="button" className="btn btn-secondary" onClick={() => void loadRepositories()}>
            Retry
          </button>
        </div>
      ) : null}

      {!loadingRepos && !reposError && repos.length === 0 ? (
        <div className="panel">
          <div className="info-box" style={{ fontSize: '13px', color: 'var(--ink-2)' }}>
            No repositories connected yet. Connect a GitHub repository above and click{' '}
            <strong>Re-index Repo</strong> to build pgvector chunks and the Code Knowledge Graph.
          </div>
        </div>
      ) : (
        <div className="split-2">
          {repos.map((repo) => {
            const isBusy = busyRepoId === repo.id;
            const summary = repo.index_summary;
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
                  <span
                    className={`badge ${summary?.indexed ? 'badge-ok' : 'badge-warn'}`}
                    translate="no"
                  >
                    {summary?.indexed ? summary.storage_backend || 'indexed' : 'not indexed'}
                  </span>
                </div>

                <div className="repo-meta-grid">
                  <div>
                    Branch: <strong className="mono">{repo.branch}</strong>
                  </div>
                  <div>
                    Files: <strong className="num">{summary?.indexed_files?.length ?? summary?.test_files_count ?? 0}</strong>
                  </div>
                  <div>
                    Chunks: <strong className="num">{summary?.total_chunks ?? 0}</strong>
                  </div>
                  <div>
                    Selectors: <strong className="num">{summary?.detected_selectors_count ?? 0}</strong>
                  </div>
                  <div>
                    Graph Nodes: <strong className="num">{summary?.graph_nodes_count ?? 0}</strong>
                  </div>
                  <div>
                    Graph Edges: <strong className="num">{summary?.graph_edges_count ?? 0}</strong>
                  </div>
                </div>

                <div
                  style={{
                    display: 'flex',
                    gap: '8px',
                    alignItems: 'center',
                    flexWrap: 'wrap',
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
                  {summary?.index_notes ? (
                    <span style={{ overflowWrap: 'anywhere' }}>{summary.index_notes}</span>
                  ) : null}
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
                      onChange={(e) => void handleToggleAutoPr(repo, e.target.checked)}
                    />
                    auto_pr_enabled
                  </label>

                  <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      className="btn btn-secondary"
                      disabled={isBusy}
                      onClick={() => void handleReindex(repo)}
                    >
                      {isBusy ? 'Working…' : 'Re-index Repo'}
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost"
                      disabled={isBusy}
                      onClick={() => void handleDisconnect(repo)}
                    >
                      Disconnect
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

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
            <h2 style={{ fontSize: '16px' }}>Hybrid + Graph Code RAG Playground</h2>
            <p style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>
              Retrieve ranked chunks with 1–3 hop CodeGraph traversal or diagnose a real failure against indexed source files.
            </p>
          </div>
          <span
            className="mono"
            style={{ fontSize: '12px', color: 'var(--ink-3)', overflowWrap: 'anywhere' }}
            translate="no"
          >
            POST /api/repositories/{selectedRepoId || '{repo_id}'}/
            {playgroundMode === 'retrieve' ? 'retrieve' : 'diagnose'}
          </span>
        </div>

        <div className="pill-row" role="tablist" aria-label="RAG playground mode">
          <button
            type="button"
            role="tab"
            aria-selected={playgroundMode === 'retrieve'}
            className={`choice-pill${playgroundMode === 'retrieve' ? ' active' : ''}`}
            onClick={() => {
              setPlaygroundMode('retrieve');
              setRagError('');
            }}
          >
            Retrieve Chunks
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={playgroundMode === 'diagnose'}
            className={`choice-pill${playgroundMode === 'diagnose' ? ' active' : ''}`}
            onClick={() => {
              setPlaygroundMode('diagnose');
              setRagError('');
            }}
          >
            Diagnose Failure
          </button>
        </div>

        {playgroundMode === 'retrieve' ? (
          <form onSubmit={handleRetrieve} style={{ display: 'flex', flexDirection: 'column', gap: '10px' }} noValidate>
            <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
              <label htmlFor="rag-repo-select" className="sr-only">
                Target repository for retrieval
              </label>
              <select
                id="rag-repo-select"
                value={selectedRepoId}
                disabled={repos.length === 0}
                onChange={(e) => setSelectedRepoId(e.target.value)}
              >
                {repos.length === 0 ? (
                  <option value="">No repositories connected</option>
                ) : (
                  repos.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.id} ({r.branch})
                    </option>
                  ))
                )}
              </select>

              <label htmlFor="rag-query-input" className="sr-only">
                Hybrid RAG query
              </label>
              <input
                id="rag-query-input"
                type="text"
                className="input rag-query-input"
                autoComplete="off"
                spellCheck={false}
                value={ragQuery}
                onChange={(e) => setRagQuery(e.target.value)}
                placeholder="Search selector, component, or API route…"
              />

              <button type="submit" className="btn btn-primary" disabled={ragLoading || !selectedRepoId}>
                {ragLoading ? 'Retrieving…' : 'Retrieve Chunks'}
              </button>
            </div>

            <div className="split-2">
              <div className="field-group">
                <label htmlFor="rag-failed-selector">Failed Selector (optional)</label>
                <input
                  id="rag-failed-selector"
                  type="text"
                  className="input mono"
                  value={failedSelector}
                  onChange={(e) => setFailedSelector(e.target.value)}
                  placeholder="#legacy_pay_v1"
                  spellCheck={false}
                />
              </div>
              <div className="field-group">
                <label htmlFor="rag-target-url">Target URL / Route (optional)</label>
                <input
                  id="rag-target-url"
                  type="text"
                  className="input mono"
                  value={targetUrl}
                  onChange={(e) => setTargetUrl(e.target.value)}
                  placeholder="https://example.com/checkout"
                  spellCheck={false}
                />
              </div>
            </div>

            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                flexWrap: 'wrap',
                gap: '10px',
              }}
            >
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

              <div style={{ display: 'flex', gap: '12px', alignItems: 'center', flexWrap: 'wrap' }}>
                <label className="check-row" style={{ fontSize: '12.5px' }}>
                  <input
                    type="checkbox"
                    checked={useGraphExpansion}
                    onChange={(e) => setUseGraphExpansion(e.target.checked)}
                  />
                  Graph RAG expansion
                </label>
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: '12.5px' }}>
                  <span>Max hops</span>
                  <select
                    aria-label="Max graph traversal hops"
                    value={String(maxGraphHops)}
                    disabled={!useGraphExpansion}
                    onChange={(e) => setMaxGraphHops(Number(e.target.value))}
                  >
                    <option value="1">1</option>
                    <option value="2">2</option>
                    <option value="3">3</option>
                  </select>
                </label>
              </div>
            </div>
          </form>
        ) : (
          <form onSubmit={handleDiagnose} style={{ display: 'flex', flexDirection: 'column', gap: '10px' }} noValidate>
            <div className="split-2">
              <div className="field-group">
                <label htmlFor="diag-repo-select">Repository</label>
                <select
                  id="diag-repo-select"
                  value={selectedRepoId}
                  disabled={repos.length === 0}
                  onChange={(e) => setSelectedRepoId(e.target.value)}
                >
                  {repos.length === 0 ? (
                    <option value="">No repositories connected</option>
                  ) : (
                    repos.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.id} ({r.branch})
                      </option>
                    ))
                  )}
                </select>
              </div>
              <div className="field-group">
                <label htmlFor="diag-http-status">HTTP Status (optional)</label>
                <input
                  id="diag-http-status"
                  type="number"
                  className="input mono"
                  value={diagHttpStatus}
                  onChange={(e) => setDiagHttpStatus(e.target.value)}
                  placeholder="500"
                />
              </div>
              <div className="field-group">
                <label htmlFor="diag-failed-selector">Failed Selector (optional)</label>
                <input
                  id="diag-failed-selector"
                  type="text"
                  className="input mono"
                  value={failedSelector}
                  onChange={(e) => setFailedSelector(e.target.value)}
                  placeholder="#legacy_pay_v1"
                  spellCheck={false}
                />
              </div>
              <div className="field-group">
                <label htmlFor="diag-target-url">Target URL (optional)</label>
                <input
                  id="diag-target-url"
                  type="text"
                  className="input mono"
                  value={targetUrl}
                  onChange={(e) => setTargetUrl(e.target.value)}
                  placeholder="https://example.com/checkout"
                  spellCheck={false}
                />
              </div>
            </div>

            <div className="field-group">
              <label htmlFor="diag-error-msg">Error Message</label>
              <input
                id="diag-error-msg"
                type="text"
                className="input"
                value={diagErrorMsg}
                onChange={(e) => setDiagErrorMsg(e.target.value)}
                placeholder="Timeout waiting for locator to become visible"
              />
            </div>

            <div>
              <button type="submit" className="btn btn-primary" disabled={ragLoading || !selectedRepoId}>
                {ragLoading ? 'Diagnosing…' : 'Run Failure Diagnosis'}
              </button>
            </div>
          </form>
        )}

        {ragError ? (
          <div className="info-box" style={{ color: 'var(--err)', borderColor: 'rgba(220, 38, 38, 0.35)' }}>
            {ragError}
          </div>
        ) : null}

        {playgroundMode === 'retrieve' ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
            {!ragSearched ? (
              <div className="info-box" style={{ fontSize: '13px', color: 'var(--ink-2)' }}>
                Enter a query, failed selector, or URL and click <strong>Retrieve Chunks</strong> to inspect live hybrid + CodeGraph ranking.
              </div>
            ) : ragResults.length === 0 && !ragLoading && !ragError ? (
              <div className="info-box">No code chunks matched the current query and filter.</div>
            ) : (
              ragResults.map(renderChunkCard)
            )}
          </div>
        ) : diagnosis ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
            <div className="info-box" style={{ display: 'flex', flexDirection: 'column', gap: '8px', fontSize: '13px' }}>
              <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', alignItems: 'center' }}>
                <span className="badge badge-ok">Diagnosis Ready</span>
                <span className="badge badge-heal">
                  graph hops used: {diagnosis.graph_hops_used ?? 0}
                </span>
              </div>
              <div>
                <strong>Root Cause:</strong> {diagnosis.code_root_cause}
              </div>
              <div>
                <strong>Recommended Fix:</strong> {diagnosis.recommended_fix}
              </div>
              <div className="mono" style={{ fontSize: '12px', color: 'var(--ink-2)', display: 'flex', gap: '14px', flexWrap: 'wrap' }}>
                <span>test: {diagnosis.target_test_file || 'N/A'}</span>
                <span>source: {diagnosis.suspected_source_file || 'N/A'}</span>
                {diagnosis.inferred_aria_role || diagnosis.inferred_accessible_name ? (
                  <span>
                    ARIA: {diagnosis.inferred_aria_role || 'N/A'} &ldquo;{diagnosis.inferred_accessible_name || 'N/A'}&rdquo;
                  </span>
                ) : null}
              </div>
              {diagnosis.graph_trace && diagnosis.graph_trace.length > 0 ? (
                <div className="mono" style={{ fontSize: '11.5px', color: 'var(--brand)', overflowWrap: 'anywhere' }}>
                  Graph Traversal: {diagnosis.graph_trace.join(' | ')}
                </div>
              ) : null}
            </div>
            {diagnosis.retrieved_chunks.map(renderChunkCard)}
          </div>
        ) : (
          <div className="info-box" style={{ fontSize: '13px', color: 'var(--ink-2)' }}>
            Provide a selector, URL, error message, or HTTP status and click <strong>Run Failure Diagnosis</strong> to trace root cause across specs, components, and API handlers.
          </div>
        )}
      </div>
    </section>
  );
}
