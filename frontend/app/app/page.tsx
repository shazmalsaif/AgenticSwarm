'use client';

import React, { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useApp } from '@/components/AppProvider';
import {
  ApiError,
  listFindings,
  listRepositories,
  listTestRuns,
} from '@/lib/api';
import { PIPELINE_AGENTS } from '@/lib/demo-data';
import type {
  FindingResponse,
  RepositoryResponse,
  SandboxRun,
  TestRunResponse,
  TestRunStatus,
} from '@/lib/types';

function statusBadgeClass(status: TestRunStatus): string {
  if (status === 'passed') return 'badge-ok';
  if (status === 'healed') return 'badge-heal';
  return 'badge-err';
}

function mapLiveRunToRow(run: TestRunResponse): SandboxRun {
  return {
    id: run.id,
    url: run.target_url,
    status: run.status,
    personas: run.personas_count,
    healed: run.healed_count,
    provider: run.provider ?? 'deterministic',
  };
}

export default function ConsoleOverviewPage() {
  const { dataMode, apiUrl, runs, findings, repos, showToast } = useApp();

  const [liveRuns, setLiveRuns] = useState<TestRunResponse[] | null>(null);
  const [liveFindings, setLiveFindings] = useState<FindingResponse[] | null>(null);
  const [liveRepos, setLiveRepos] = useState<RepositoryResponse[] | null>(null);
  const [loadingLive, setLoadingLive] = useState<boolean>(false);
  const [liveFallback, setLiveFallback] = useState<boolean>(false);

  const [activeAgentKey, setActiveAgentKey] = useState<string>(
    PIPELINE_AGENTS[0]?.key ?? 'planner',
  );
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [statusFilter, setStatusFilter] = useState<'all' | TestRunStatus>('all');

  useEffect(() => {
    if (dataMode !== 'live') {
      setLiveRuns(null);
      setLiveFindings(null);
      setLiveRepos(null);
      setLiveFallback(false);
      setLoadingLive(false);
      return;
    }

    let ignore = false;
    setLoadingLive(true);
    setLiveFallback(false);

    Promise.all([
      listTestRuns(undefined, apiUrl),
      listFindings(undefined, apiUrl),
      listRepositories(undefined, apiUrl),
    ])
      .then(([fetchedRuns, fetchedFindings, fetchedRepos]) => {
        if (ignore) return;
        setLiveRuns(fetchedRuns);
        setLiveFindings(fetchedFindings);
        setLiveRepos(fetchedRepos);
        setLiveFallback(false);
      })
      .catch((err) => {
        if (ignore) return;
        setLiveRuns(null);
        setLiveFindings(null);
        setLiveRepos(null);
        setLiveFallback(true);
        const msg =
          err instanceof ApiError
            ? err.detail
            : err instanceof Error
              ? err.message
              : 'FastAPI unreachable';
        showToast(`Live API unavailable (${msg}) — showing sandbox data`);
      })
      .finally(() => {
        if (!ignore) setLoadingLive(false);
      });

    return () => {
      ignore = true;
    };
  }, [apiUrl, dataMode, showToast]);

  const useLivePayload = dataMode === 'live' && !liveFallback && liveRuns !== null;

  const displayRuns = useMemo<SandboxRun[]>(() => {
    if (useLivePayload && liveRuns) {
      return liveRuns.map(mapLiveRunToRow);
    }
    return runs;
  }, [liveRuns, runs, useLivePayload]);

  const healedFindingsCount = useMemo(() => {
    if (useLivePayload && liveFindings) {
      return liveFindings.filter((f) => f.status === 'healed').length;
    }
    return findings.filter((f) => f.status === 'healed').length;
  }, [findings, liveFindings, useLivePayload]);

  const openFindingsCount = useMemo(() => {
    if (useLivePayload && liveFindings) {
      return liveFindings.filter((f) => f.status === 'open').length;
    }
    return findings.filter((f) => f.status === 'open').length;
  }, [findings, liveFindings, useLivePayload]);

  const repoCount = useLivePayload && liveRepos ? liveRepos.length : repos.length;

  const { totalRuns, passedCount, healedCount, failedCount } = useMemo(() => {
    let passed = 0;
    let healed = 0;
    let failed = 0;
    for (const r of displayRuns) {
      if (r.status === 'passed') passed += 1;
      else if (r.status === 'healed') healed += 1;
      else if (r.status === 'failed') failed += 1;
    }
    return {
      totalRuns: displayRuns.length,
      passedCount: passed,
      healedCount: healed,
      failedCount: failed,
    };
  }, [displayRuns]);

  const activeAgent = useMemo(
    () =>
      PIPELINE_AGENTS.find((agent) => agent.key === activeAgentKey) ??
      PIPELINE_AGENTS[0],
    [activeAgentKey],
  );

  const filteredRuns = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return displayRuns.filter((run) => {
      const matchesQuery =
        !q ||
        run.id.toLowerCase().includes(q) ||
        run.url.toLowerCase().includes(q);
      const matchesStatus = statusFilter === 'all' || run.status === statusFilter;
      return matchesQuery && matchesStatus;
    });
  }, [displayRuns, searchQuery, statusFilter]);

  const denom = Math.max(1, totalRuns);
  const breakdownSegments = [
    { key: 'passed', count: passedCount, color: 'var(--ok)', label: 'Passed' },
    { key: 'healed', count: healedCount, color: 'var(--brand)', label: 'Healed' },
    { key: 'failed', count: failedCount, color: 'var(--err)', label: 'Failed' },
  ];

  return (
    <section className="app-section" aria-label="Console overview">
      <div className="kpi-grid">
        <div className="panel">
          <div style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>Recorded Runs</div>
          <div className="kpi-value num">{totalRuns}</div>
          <div className="kpi-foot">
            <span>
              {useLivePayload ? 'Live FastAPI store' : 'Active session store'}
            </span>
          </div>
        </div>

        <div className="panel">
          <div style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>Healed Findings</div>
          <div className="kpi-value num">{healedFindingsCount}</div>
          <div className="kpi-foot">
            <span style={{ color: 'var(--heal)' }}>ARIA role verified</span>
          </div>
        </div>

        <div className="panel">
          <div style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>Open Findings</div>
          <div className="kpi-value num">{openFindingsCount}</div>
          <div className="kpi-foot">
            <span style={{ color: 'var(--err)' }}>Needs human review</span>
          </div>
        </div>

        <div className="panel">
          <div style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>
            Indexed Repositories
          </div>
          <div className="kpi-value num">{repoCount}</div>
          <div className="kpi-foot">
            <span>pgvector chunks synced</span>
          </div>
        </div>
      </div>

      <div className="split-2">
        <div className="panel">
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              gap: '10px',
            }}
          >
            <div>
              <h2 style={{ fontSize: '16px' }}>Run Status Breakdown</h2>
              <p style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>
                Computed directly from recorded runs
              </p>
            </div>
            <span className={`badge ${useLivePayload ? 'badge-ok' : 'badge-brand'}`}>
              {loadingLive
                ? 'Syncing…'
                : useLivePayload
                  ? 'Live API'
                  : 'Sandbox state'}
            </span>
          </div>

          <div className="status-stack-bar" aria-label="Run status breakdown bar">
            {breakdownSegments.map((seg) =>
              seg.count > 0 ? (
                <div
                  key={seg.key}
                  style={{
                    width: `${(seg.count / denom) * 100}%`,
                    background: seg.color,
                  }}
                  title={`${seg.label}: ${seg.count}`}
                />
              ) : null,
            )}
          </div>

          <div
            style={{
              display: 'flex',
              flexWrap: 'wrap',
              gap: '14px',
              marginTop: '12px',
              fontSize: '12.5px',
              color: 'var(--ink-2)',
            }}
          >
            <span>
              <span style={{ color: 'var(--ok)' }}>●</span> Passed:{' '}
              <strong className="num">{passedCount}</strong>
            </span>
            <span>
              <span style={{ color: 'var(--brand)' }}>●</span> Healed:{' '}
              <strong className="num">{healedCount}</strong>
            </span>
            <span>
              <span style={{ color: 'var(--err)' }}>●</span> Failed:{' '}
              <strong className="num">{failedCount}</strong>
            </span>
          </div>
        </div>

        <div className="panel">
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              marginBottom: '10px',
              gap: '10px',
            }}
          >
            <div>
              <h2 style={{ fontSize: '16px' }}>LangGraph 5-Agent Swarm</h2>
              <p style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>
                Click an agent node to inspect role
              </p>
            </div>
            <Link
              href="/app/agents"
              className="btn btn-secondary"
              style={{ height: '28px', fontSize: '12px' }}
            >
              Open Tester
            </Link>
          </div>

          <div className="pill-row" role="group" aria-label="LangGraph agent nodes">
            {PIPELINE_AGENTS.map((agent) => {
              const isActive = agent.key === activeAgent.key;
              return (
                <button
                  key={agent.key}
                  type="button"
                  className={`choice-pill${isActive ? ' active' : ''}`}
                  aria-pressed={isActive}
                  onClick={() => setActiveAgentKey(agent.key)}
                >
                  {agent.title}
                </button>
              );
            })}
          </div>

          <div className="info-box" style={{ marginTop: '12px' }}>
            <strong>{activeAgent.title}:</strong> {activeAgent.summary}
          </div>
        </div>
      </div>

      <div className="panel">
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: '12px',
            marginBottom: '14px',
          }}
        >
          <h2 style={{ fontSize: '16px' }}>Test Runs</h2>
          <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
            <label htmlFor="overview-search" className="sr-only">
              Filter runs
            </label>
            <input
              id="overview-search"
              type="search"
              className="input"
              autoComplete="off"
              placeholder="Filter by run ID or URL…"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              style={{ width: '220px' }}
            />
            <label htmlFor="overview-status-filter" className="sr-only">
              Filter by status
            </label>
            <select
              id="overview-status-filter"
              value={statusFilter}
              onChange={(e) =>
                setStatusFilter(e.target.value as 'all' | TestRunStatus)
              }
            >
              <option value="all">All Statuses</option>
              <option value="passed">Passed</option>
              <option value="healed">Healed</option>
              <option value="failed">Failed</option>
            </select>
            <Link href="/app/run" className="btn btn-primary">
              New Swarm Run
            </Link>
          </div>
        </div>

        <div className="table-wrap" style={{ border: 0 }}>
          <table>
            <thead>
              <tr>
                <th>Run ID</th>
                <th>Target URL</th>
                <th>Status</th>
                <th>Personas</th>
                <th>Healed</th>
                <th>Provider</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {filteredRuns.length === 0 ? (
                <tr>
                  <td
                    colSpan={7}
                    style={{ color: 'var(--ink-2)', textAlign: 'center' }}
                  >
                    No matching runs.
                  </td>
                </tr>
              ) : (
                filteredRuns.map((run) => (
                  <tr key={run.id}>
                    <td className="mono" translate="no">
                      {run.id}
                    </td>
                    <td className="mono" translate="no">
                      {run.url}
                    </td>
                    <td>
                      <span className={`badge ${statusBadgeClass(run.status)}`}>
                        {run.status}
                      </span>
                    </td>
                    <td className="num">{run.personas}</td>
                    <td className="num">{run.healed}</td>
                    <td className="mono" translate="no">
                      {run.provider}
                    </td>
                    <td>
                      <Link
                        href={`/app/trace?runId=${encodeURIComponent(run.id)}&url=${encodeURIComponent(run.url)}`}
                        className="btn btn-secondary"
                        style={{ height: '28px', fontSize: '12px' }}
                      >
                        Inspect
                      </Link>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}
