'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useApp } from '@/components/AppProvider';
import {
  ApiError,
  deleteTestRun,
  listFindings,
  listRepositories,
  listTestRuns,
} from '@/lib/api';
import type {
  FindingResponse,
  RepositoryResponse,
  TaskResultSummary,
  TaskStepSummary,
  TestRunResponse,
  TestRunStatus,
} from '@/lib/types';

function statusBadgeClass(status: string): string {
  const s = status.toLowerCase();
  if (s === 'passed' || s === 'done') return 'badge-ok';
  if (s === 'healed') return 'badge-heal';
  if (s === 'failed' || s === 'blocked') return 'badge-err';
  return 'badge-warn';
}

function deriveTaskResults(run: TestRunResponse): TaskResultSummary[] {
  if (Array.isArray(run.task_results) && run.task_results.length > 0) {
    return run.task_results;
  }
  const results: TaskResultSummary[] = [];
  for (const nav of run.navigation_results ?? []) {
    const rawSteps = Array.isArray(nav.steps) ? (nav.steps as Record<string, unknown>[]) : [];
    const steps: TaskStepSummary[] = rawSteps.map((st, idx) => {
      const act = (st.action ?? {}) as Record<string, unknown>;
      return {
        step_number: Number(st.step_number ?? idx + 1),
        action_type: String(act.action_type ?? 'step'),
        description: String(act.description ?? act.action_type ?? `Step ${idx + 1}`),
        selector: String(st.failed_selector ?? act.selector ?? ''),
        status: String(st.status ?? 'passed').toLowerCase(),
        duration_ms: typeof st.duration_ms === 'number' ? st.duration_ms : 0,
        current_url: String(st.current_url ?? ''),
        error_message: st.error_message ? String(st.error_message) : null,
      };
    });
    const passed = steps.filter((s) => s.status === 'passed').length;
    const failed = steps.filter((s) => s.status === 'failed').length;
    const rawStatus = String(nav.overall_status ?? '').toLowerCase();
    results.push({
      id: String(nav.scenario_id ?? `T${results.length + 1}`),
      title: String(nav.scenario_title ?? nav.scenario_id ?? 'Task'),
      status: failed > 0 || rawStatus === 'failed' ? 'failed' : passed > 0 ? 'passed' : rawStatus || 'pending',
      result_note: String(nav.completion_reason ?? ''),
      steps_passed: passed,
      steps_failed: failed,
      steps,
    });
  }
  return results;
}

function deriveStepsTotals(run: TestRunResponse, tasks: TaskResultSummary[]) {
  if (run.steps_summary && typeof run.steps_summary.total_steps === 'number') {
    return {
      total: run.steps_summary.total_steps,
      passed: run.steps_summary.passed_steps ?? 0,
      failed: run.steps_summary.failed_steps ?? 0,
    };
  }
  let passed = 0;
  let failed = 0;
  let total = 0;
  for (const t of tasks) {
    passed += t.steps_passed;
    failed += t.steps_failed;
    total += t.steps.length;
  }
  return { total, passed, failed };
}

export default function ConsoleOverviewPage() {
  const { apiUrl, refreshBackendStatus, showToast } = useApp();

  const [liveRuns, setLiveRuns] = useState<TestRunResponse[]>([]);
  const [liveFindings, setLiveFindings] = useState<FindingResponse[]>([]);
  const [liveRepos, setLiveRepos] = useState<RepositoryResponse[]>([]);
  const [loadingLive, setLoadingLive] = useState<boolean>(true);
  const [deletingRunId, setDeletingRunId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string>('');

  const [selectedRunId, setSelectedRunId] = useState<string>('');
  const [taskFilter, setTaskFilter] = useState<'all' | 'passed' | 'failed'>('all');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [statusFilter, setStatusFilter] = useState<'all' | TestRunStatus>('all');

  const fetchLiveOverview = useCallback(
    async (notifyOnError = false) => {
      setLoadingLive(true);
      setErrorMsg('');
      try {
        const [fetchedRuns, fetchedFindings, fetchedRepos] = await Promise.all([
          listTestRuns({ skipCache: true }, apiUrl),
          listFindings({ skipCache: true }, apiUrl),
          listRepositories(undefined, apiUrl),
        ]);
        setLiveRuns(fetchedRuns);
        setLiveFindings(fetchedFindings);
        setLiveRepos(fetchedRepos);
        setSelectedRunId((prev) =>
          prev && fetchedRuns.some((r) => r.id === prev) ? prev : (fetchedRuns[0]?.id ?? ''),
        );
      } catch (err) {
        setLiveRuns([]);
        setLiveFindings([]);
        setLiveRepos([]);
        const msg =
          err instanceof ApiError
            ? err.detail
            : err instanceof Error
              ? err.message
              : 'FastAPI backend unreachable';
        setErrorMsg(msg);
        if (notifyOnError) {
          showToast(`Live API unavailable (${msg})`);
        }
      } finally {
        setLoadingLive(false);
      }
    },
    [apiUrl, showToast],
  );

  useEffect(() => {
    void fetchLiveOverview(false);
  }, [fetchLiveOverview]);

  const handleDeleteRun = useCallback(
    async (runId: string) => {
      if (deletingRunId) return;
      setDeletingRunId(runId);
      try {
        await deleteTestRun(runId, apiUrl);
        setLiveRuns((prev) => {
          const next = prev.filter((r) => r.id !== runId);
          setSelectedRunId((cur) => (cur === runId ? (next[0]?.id ?? '') : cur));
          return next;
        });
        setLiveFindings((prev) => prev.filter((f) => f.test_run_id !== runId));
        void refreshBackendStatus();
        showToast(`Deleted run ${runId} and its screenshots`);
      } catch (err) {
        showToast(err instanceof ApiError ? err.detail : 'Failed to delete run');
      } finally {
        setDeletingRunId(null);
      }
    },
    [apiUrl, deletingRunId, refreshBackendStatus, showToast],
  );

  const selectedLiveRun = useMemo<TestRunResponse | null>(() => {
    if (liveRuns.length === 0) return null;
    return liveRuns.find((r) => r.id === selectedRunId) ?? liveRuns[0];
  }, [liveRuns, selectedRunId]);

  const selectedTasks = useMemo<TaskResultSummary[]>(() => {
    if (!selectedLiveRun) return [];
    return deriveTaskResults(selectedLiveRun);
  }, [selectedLiveRun]);

  const selectedSteps = useMemo(() => {
    if (!selectedLiveRun) return { total: 0, passed: 0, failed: 0 };
    return deriveStepsTotals(selectedLiveRun, selectedTasks);
  }, [selectedLiveRun, selectedTasks]);

  const selectedTasksPassed = useMemo(
    () => selectedTasks.filter((t) => t.status === 'passed' || t.status === 'done').length,
    [selectedTasks],
  );
  const selectedTasksFailed = useMemo(
    () => selectedTasks.filter((t) => t.status === 'failed' || t.status === 'blocked').length,
    [selectedTasks],
  );

  const filteredTasks = useMemo(() => {
    if (taskFilter === 'all') return selectedTasks;
    if (taskFilter === 'passed') {
      return selectedTasks.filter((t) => t.status === 'passed' || t.status === 'done');
    }
    return selectedTasks.filter((t) => t.status === 'failed' || t.status === 'blocked');
  }, [selectedTasks, taskFilter]);

  const failedFindingsForSelectedRun = useMemo(() => {
    if (!selectedLiveRun) return [];
    return liveFindings.filter((f) => f.test_run_id === selectedLiveRun.id);
  }, [liveFindings, selectedLiveRun]);

  const healedFindingsCount = useMemo(
    () => liveFindings.filter((f) => f.status === 'healed').length,
    [liveFindings],
  );

  const openFindingsCount = useMemo(
    () => liveFindings.filter((f) => f.status === 'open').length,
    [liveFindings],
  );

  const { totalChunks, totalGraphNodes, totalGraphEdges } = useMemo(() => {
    let chunks = 0;
    let nodes = 0;
    let edges = 0;
    for (const r of liveRepos) {
      chunks += r.index_summary?.total_chunks ?? 0;
      nodes += r.index_summary?.graph_nodes_count ?? 0;
      edges += r.index_summary?.graph_edges_count ?? 0;
    }
    return { totalChunks: chunks, totalGraphNodes: nodes, totalGraphEdges: edges };
  }, [liveRepos]);

  const { totalRuns, passedCount, healedCount, failedCount } = useMemo(() => {
    let passed = 0;
    let healed = 0;
    let failed = 0;
    for (const r of liveRuns) {
      if (r.status === 'passed') passed += 1;
      else if (r.status === 'healed') healed += 1;
      else if (r.status === 'failed') failed += 1;
    }
    return {
      totalRuns: liveRuns.length,
      passedCount: passed,
      healedCount: healed,
      failedCount: failed,
    };
  }, [liveRuns]);

  const filteredRuns = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return liveRuns.filter((run) => {
      const matchesQuery =
        !q ||
        run.id.toLowerCase().includes(q) ||
        run.target_url.toLowerCase().includes(q);
      const matchesStatus = statusFilter === 'all' || run.status === statusFilter;
      return matchesQuery && matchesStatus;
    });
  }, [liveRuns, searchQuery, statusFilter]);

  const denom = Math.max(1, totalRuns);
  const breakdownSegments = [
    { key: 'passed', count: passedCount, color: 'var(--ok)', label: 'Passed' },
    { key: 'healed', count: healedCount, color: 'var(--brand)', label: 'Healed' },
    { key: 'failed', count: failedCount, color: 'var(--err)', label: 'Failed' },
  ];

  const covTested = selectedLiveRun?.coverage_summary?.total_tested ?? 0;
  const covDiscovered = selectedLiveRun?.coverage_summary?.total_discovered ?? 0;
  const covExhausted = selectedLiveRun?.coverage_summary?.exhausted_count ?? 0;
  const covPermFailed = selectedLiveRun?.coverage_summary?.permanently_failed_count ?? 0;
  const covPct = covDiscovered > 0 ? Math.min(100, Math.round((covTested / covDiscovered) * 100)) : 0;

  return (
    <section className="app-section" aria-label="Console overview">
      {errorMsg ? (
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
          <span style={{ fontSize: '13px', color: 'var(--err)' }}>{errorMsg}</span>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => void fetchLiveOverview(true)}
          >
            Retry
          </button>
        </div>
      ) : null}

      <div className="kpi-grid">
        <div className="panel">
          <div style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>Recorded Runs</div>
          <div className="kpi-value num">{totalRuns}</div>
          <div className="kpi-foot">
            <span>{loadingLive ? 'Syncing…' : 'Live FastAPI store'}</span>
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
          <div className="kpi-value num">{liveRepos.length}</div>
          <div className="kpi-foot">
            <span>
              {totalChunks > 0 || totalGraphNodes > 0
                ? `${totalChunks} chunks · ${totalGraphNodes} nodes / ${totalGraphEdges} edges`
                : 'Connect a repo in Repositories & Graph RAG'}
            </span>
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
            <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
              <span className={`badge ${errorMsg ? 'badge-err' : loadingLive ? 'badge-brand' : 'badge-ok'}`}>
                {errorMsg ? 'Offline' : loadingLive ? 'Syncing…' : 'Live API'}
              </span>
              <button
                type="button"
                className="btn btn-secondary"
                style={{ height: '28px', fontSize: '12px' }}
                onClick={() => void fetchLiveOverview(true)}
                disabled={loadingLive}
              >
                Refresh
              </button>
            </div>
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

        <div className="panel" style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'flex-start',
              gap: '10px',
              flexWrap: 'wrap',
            }}
          >
            <div style={{ minWidth: 0 }}>
              <h2 style={{ fontSize: '16px' }}>Latest Run Test Report</h2>
              <p
                className="mono"
                style={{ fontSize: '12px', color: 'var(--ink-2)', overflowWrap: 'anywhere' }}
                translate="no"
              >
                {selectedLiveRun
                  ? `${selectedLiveRun.id} · ${selectedLiveRun.target_url}`
                  : loadingLive
                    ? 'Loading runs…'
                    : 'No live run selected yet'}
              </p>
            </div>
            {selectedLiveRun ? (
              <span className={`badge ${statusBadgeClass(selectedLiveRun.status)}`}>
                {selectedLiveRun.status}
              </span>
            ) : null}
          </div>

          {selectedLiveRun ? (
            <>
              <div className="info-box" style={{ fontSize: '12.5px' }}>
                {selectedLiveRun.executive_summary ||
                  String(selectedLiveRun.test_plan?.summary ?? '') ||
                  `${selectedSteps.passed}/${selectedSteps.total} steps passed, ${selectedSteps.failed} failed.`}
              </div>

              <div
                style={{
                  display: 'flex',
                  flexWrap: 'wrap',
                  gap: '14px',
                  fontSize: '12.5px',
                  color: 'var(--ink-2)',
                }}
              >
                <span>
                  Steps:{' '}
                  <strong className="num" style={{ color: 'var(--ok)' }}>
                    {selectedSteps.passed} passed
                  </strong>{' '}
                  /{' '}
                  <strong
                    className="num"
                    style={{ color: selectedSteps.failed > 0 ? 'var(--err)' : 'var(--ink)' }}
                  >
                    {selectedSteps.failed} failed
                  </strong>
                </span>
                <span>
                  Tasks:{' '}
                  <strong className="num">{selectedTasksPassed} passed</strong> /{' '}
                  <strong
                    className="num"
                    style={{ color: selectedTasksFailed > 0 ? 'var(--err)' : 'var(--ink)' }}
                  >
                    {selectedTasksFailed} failed
                  </strong>
                </span>
                <span>
                  Model:{' '}
                  <code translate="no">{selectedLiveRun.model_name || selectedLiveRun.provider || '—'}</code>
                </span>
              </div>

              {covDiscovered > 0 ? (
                <div>
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      fontSize: '12px',
                      color: 'var(--ink-2)',
                      marginBottom: '6px',
                    }}
                  >
                    <span>Interactive Element Coverage</span>
                    <span className="num">
                      {covTested}/{covDiscovered} ({covPct}%)
                      {covPermFailed > 0 ? (
                        <span style={{ color: 'var(--err)' }}> · {covPermFailed} permanently failed</span>
                      ) : covExhausted > 0 ? (
                        <span> · {covExhausted} deferred</span>
                      ) : null}
                    </span>
                  </div>
                  <div className="status-stack-bar" style={{ marginTop: 0 }}>
                    <div style={{ width: `${covPct}%`, background: 'var(--ok)' }} />
                  </div>
                </div>
              ) : null}

              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px' }}>
                <Link
                  href={`/app/trace?runId=${encodeURIComponent(selectedLiveRun.id)}&url=${encodeURIComponent(selectedLiveRun.target_url)}`}
                  className="btn btn-primary"
                  style={{ height: '30px', fontSize: '12px' }}
                >
                  {selectedLiveRun.video_urls?.length ? 'Watch Replay' : 'Inspect Trace'}
                </Link>
                <Link
                  href="/app/findings"
                  className="btn btn-secondary"
                  style={{ height: '30px', fontSize: '12px' }}
                >
                  View Findings ({selectedLiveRun.failures_count})
                </Link>
                <button
                  type="button"
                  className="btn btn-danger"
                  style={{ height: '30px', fontSize: '12px' }}
                  disabled={deletingRunId === selectedLiveRun.id}
                  onClick={() => void handleDeleteRun(selectedLiveRun.id)}
                >
                  {deletingRunId === selectedLiveRun.id ? 'Deleting…' : 'Delete Run'}
                </button>
              </div>
            </>
          ) : (
            <div className="info-box" style={{ fontSize: '13px', color: 'var(--ink-2)' }}>
              {loadingLive
                ? 'Fetching live test runs from backend…'
                : 'Launch a live Swarm Run to see PlannerSupervisor summary, pass/fail task breakdown, coverage, and real defects here.'}
            </div>
          )}
        </div>
      </div>

      {selectedLiveRun ? (
        <div className="panel" style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              flexWrap: 'wrap',
              gap: '10px',
            }}
          >
            <div>
              <h2 style={{ fontSize: '16px' }}>Passed &amp; Failed Test Results</h2>
              <p style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>
                Per-task and per-step outcomes for <code translate="no">{selectedLiveRun.id}</code>
              </p>
            </div>
            <div className="pill-row" role="group" aria-label="Filter task outcomes">
              {(['all', 'passed', 'failed'] as const).map((mode) => {
                const count =
                  mode === 'all'
                    ? selectedTasks.length
                    : mode === 'passed'
                      ? selectedTasksPassed
                      : selectedTasksFailed;
                return (
                  <button
                    key={mode}
                    type="button"
                    className={`choice-pill${taskFilter === mode ? ' active' : ''}`}
                    aria-pressed={taskFilter === mode}
                    onClick={() => setTaskFilter(mode)}
                  >
                    {mode === 'all' ? 'All' : mode === 'passed' ? 'Passed' : 'Failed'} ({count})
                  </button>
                );
              })}
            </div>
          </div>

          {failedFindingsForSelectedRun.length > 0 ? (
            <div
              className="info-box"
              style={{
                borderColor: 'var(--err)',
                display: 'flex',
                flexDirection: 'column',
                gap: '6px',
                fontSize: '12.5px',
              }}
            >
              <strong style={{ color: 'var(--err)' }}>
                {failedFindingsForSelectedRun.length} Finding(s) Caught in This Run
              </strong>
              {failedFindingsForSelectedRun.map((f) => (
                <div key={f.id}>
                  <span className="badge badge-err" style={{ marginRight: '6px' }}>
                    {f.category}
                  </span>
                  <strong>{f.scenario_title || f.scenario_id || f.id}:</strong>{' '}
                  <span style={{ color: 'var(--ink-2)' }}>{f.error_message.slice(0, 180)}</span>
                </div>
              ))}
            </div>
          ) : null}

          {filteredTasks.length === 0 ? (
            <div style={{ fontSize: '13px', color: 'var(--ink-2)', padding: '8px 0' }}>
              No tasks match the selected filter.
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
              {filteredTasks.map((task) => {
                const hasError = task.status === 'failed' || task.steps_failed > 0;
                return (
                  <details
                    key={task.id}
                    open={hasError}
                    className="info-box"
                    style={{
                      borderColor: hasError ? 'var(--err)' : 'var(--border)',
                    }}
                  >
                    <summary
                      style={{
                        cursor: 'pointer',
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        gap: '10px',
                        flexWrap: 'wrap',
                        listStyle: 'none',
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                        <span className={`badge ${statusBadgeClass(task.status)}`}>
                          {task.status.toUpperCase()}
                        </span>
                        <span className="mono" style={{ fontSize: '12px', color: 'var(--ink-3)' }} translate="no">
                          {task.id}
                        </span>
                        <strong style={{ color: 'var(--ink)', fontSize: '13.5px' }}>{task.title}</strong>
                      </div>
                      <span className="mono num" style={{ fontSize: '12px', color: 'var(--ink-2)' }}>
                        {task.steps_passed} pass · {task.steps_failed} fail
                      </span>
                    </summary>

                    {task.result_note ? (
                      <p style={{ marginTop: '8px', fontSize: '12.5px', color: 'var(--ink-2)' }}>
                        {task.result_note}
                      </p>
                    ) : null}

                    {task.steps.length > 0 ? (
                      <div
                        style={{
                          marginTop: '10px',
                          display: 'flex',
                          flexDirection: 'column',
                          gap: '6px',
                        }}
                      >
                        {task.steps.map((st, sIdx) => {
                          const stepFailed = st.status === 'failed';
                          return (
                            <div
                              key={`${task.id}-${st.step_number}-${sIdx}`}
                              style={{
                                display: 'flex',
                                flexDirection: 'column',
                                gap: '2px',
                                padding: '6px 10px',
                                borderRadius: 'var(--r-sm)',
                                background: stepFailed ? 'rgba(220, 38, 38, 0.08)' : 'var(--bg)',
                                border: `1px solid ${stepFailed ? 'rgba(220, 38, 38, 0.35)' : 'var(--border)'}`,
                                fontSize: '12px',
                              }}
                            >
                              <div
                                style={{
                                  display: 'flex',
                                  justifyContent: 'space-between',
                                  alignItems: 'center',
                                  gap: '8px',
                                  flexWrap: 'wrap',
                                }}
                              >
                                <span style={{ color: stepFailed ? 'var(--err)' : 'var(--ink)' }}>
                                  <strong>{st.status.toUpperCase()}</strong> · Step {st.step_number}: {st.description}
                                </span>
                                <span className="mono num" style={{ color: 'var(--ink-3)', fontSize: '11px' }}>
                                  {typeof st.duration_ms === 'number' ? `${Math.round(st.duration_ms)}ms` : ''}
                                </span>
                              </div>
                              {st.error_message ? (
                                <span className="mono" style={{ color: 'var(--err)', fontSize: '11.5px', overflowWrap: 'anywhere' }}>
                                  {st.error_message}
                                </span>
                              ) : null}
                            </div>
                          );
                        })}
                      </div>
                    ) : null}
                  </details>
                );
              })}
            </div>
          )}
        </div>
      ) : null}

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
          <div className="toolbar-filter-group">
            <label htmlFor="overview-search" className="sr-only">
              Filter runs
            </label>
            <input
              id="overview-search"
              type="search"
              className="input toolbar-search-input"
              autoComplete="off"
              placeholder="Filter by run ID or URL…"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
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
          <table className="console-table">
            <thead>
              <tr>
                <th>Run ID</th>
                <th>Target URL</th>
                <th>Status</th>
                <th>Steps (Pass/Fail)</th>
                <th>Coverage</th>
                <th>Findings</th>
                <th>Model</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {filteredRuns.length === 0 ? (
                <tr>
                  <td
                    colSpan={8}
                    style={{ color: 'var(--ink-2)', textAlign: 'center', padding: '18px' }}
                  >
                    {loadingLive
                      ? 'Loading live runs…'
                      : 'No live runs recorded yet — launch a Swarm Run to see real test results.'}
                  </td>
                </tr>
              ) : (
                filteredRuns.map((run) => {
                  const rowTasks = deriveTaskResults(run);
                  const rowSteps = deriveStepsTotals(run, rowTasks);
                  const rowTested = run.coverage_summary?.total_tested ?? null;
                  const rowDisc = run.coverage_summary?.total_discovered ?? null;
                  const isSelected = selectedLiveRun?.id === run.id;
                  return (
                    <tr
                      key={run.id}
                      onClick={() => setSelectedRunId(run.id)}
                      style={{
                        cursor: 'pointer',
                        background: isSelected ? 'var(--bg-soft, rgba(15, 118, 110, 0.06))' : undefined,
                      }}
                    >
                      <td className="mono" translate="no">
                        {run.id}
                      </td>
                      <td className="mono" translate="no">
                        {run.target_url}
                      </td>
                      <td>
                        <span className={`badge ${statusBadgeClass(run.status)}`}>
                          {run.status}
                        </span>
                      </td>
                      <td className="num">
                        {`${rowSteps.passed} / ${rowSteps.failed}`}
                      </td>
                      <td className="num">
                        {rowTested !== null && rowDisc !== null && rowDisc > 0
                          ? `${rowTested}/${rowDisc}`
                          : '—'}
                      </td>
                      <td className="num">
                        {`${run.failures_count} (${run.healed_count} healed)`}
                      </td>
                      <td className="mono" translate="no">
                        {run.model_name || run.provider || '—'}
                      </td>
                      <td>
                        <div style={{ display: 'flex', gap: '6px', flexWrap: 'nowrap' }}>
                          <Link
                            href={`/app/trace?runId=${encodeURIComponent(run.id)}&url=${encodeURIComponent(run.target_url)}`}
                            className="btn btn-secondary"
                            style={{ height: '28px', fontSize: '12px' }}
                            onClick={(e) => e.stopPropagation()}
                          >
                            Inspect
                          </Link>
                          <button
                            type="button"
                            className="btn btn-ghost"
                            style={{ height: '28px', fontSize: '12px', color: 'var(--err)' }}
                            disabled={deletingRunId === run.id}
                            onClick={(e) => {
                              e.stopPropagation();
                              void handleDeleteRun(run.id);
                            }}
                          >
                            {deletingRunId === run.id ? '…' : 'Delete'}
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}
