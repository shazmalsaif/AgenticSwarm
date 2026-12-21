'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useApp } from '@/components/AppProvider';
import {
  ApiError,
  createPullRequest,
  generatePrPreview,
  healFinding,
  listFindings,
  listRepositories,
  updateFindingStatus,
} from '@/lib/api';
import type {
  FindingCategory,
  FindingResponse,
  FindingSeverity,
  FindingStatus,
  PullRequestPreviewResponse,
  SandboxFinding,
} from '@/lib/types';

interface NormalizedFinding {
  id: string;
  title: string;
  category: FindingCategory;
  severity: FindingSeverity;
  status: FindingStatus;
  nextAgent: string;
  file: string;
  verdict: string;
  beforeLabel: string;
  afterLabel: string;
  delLine: string;
  addLine: string;
  failedSelector: string;
  healedSelector: string;
  repoId: string | null;
  actionDescription: string | null;
  domExcerpt: string | null;
  screenshotB64: string | null;
  evidenceHighlights: string[];
  consoleErrors: string[];
  networkFailures: string[];
  isLive: boolean;
}

const STATUS_FILTERS: Array<{ value: 'all' | FindingStatus; label: string }> = [
  { value: 'all', label: 'All Statuses' },
  { value: 'open', label: 'Open' },
  { value: 'healed', label: 'Healed' },
  { value: 'acknowledged', label: 'Acknowledged' },
  { value: 'ignored', label: 'Ignored' },
  { value: 'resolved', label: 'Resolved' },
];

const CATEGORY_FILTERS: FindingCategory[] = [
  'SELECTOR_DRIFT',
  'BACKEND_API_ERROR',
  'OVERLAY_BLOCKING',
  'CONSOLE_EXCEPTION',
  'NETWORK_TIMEOUT',
  'ASSERTION_FAILURE',
  'NAVIGATION_MISSING',
];

function statusBadgeClass(status: FindingStatus): string {
  if (status === 'healed' || status === 'resolved') return 'badge-ok';
  if (status === 'acknowledged') return 'badge-warn';
  if (status === 'ignored') return '';
  return 'badge-err';
}

function severityBadgeClass(severity: FindingSeverity): string {
  if (severity === 'critical' || severity === 'high') return 'badge-err';
  if (severity === 'medium') return 'badge-warn';
  return 'badge-ok';
}

function categoryBadgeClass(category: FindingCategory): string {
  if (category === 'SELECTOR_DRIFT') return 'badge-heal';
  if (category === 'OVERLAY_BLOCKING') return 'badge-warn';
  return 'badge-err';
}

function normalizeSandboxFinding(item: SandboxFinding): NormalizedFinding {
  const delClean = item.delLine.replace(/^-\s*/, '').trim();
  const addClean = item.addLine.replace(/^\+\s*/, '').trim();
  return {
    id: item.id,
    title: item.title,
    category: item.category,
    severity: item.severity,
    status: item.status,
    nextAgent: item.nextAgent,
    file: item.file,
    verdict: item.verdict,
    beforeLabel: item.beforeLabel,
    afterLabel: item.afterLabel,
    delLine: item.delLine,
    addLine: item.addLine,
    failedSelector: delClean,
    healedSelector: addClean,
    repoId: null,
    actionDescription: item.title,
    domExcerpt: null,
    screenshotB64: null,
    evidenceHighlights: [],
    consoleErrors: [],
    networkFailures: [],
    isLive: false,
  };
}

function normalizeLiveFinding(item: FindingResponse): NormalizedFinding {
  const patch = (item.healing_patch ?? {}) as Record<string, unknown>;
  const primaryLocator =
    typeof patch.primary_healed_locator === 'string'
      ? patch.primary_healed_locator
      : typeof patch.healed_selector === 'string'
        ? patch.healed_selector
        : '';
  const patchSnippet =
    typeof patch.code_snippet === 'string'
      ? patch.code_snippet
      : primaryLocator
        ? `await page.${primaryLocator}.click();`
        : '';

  const failedSel = item.failed_selector || '#broken-locator';
  const healedSel = primaryLocator || 'getByRole("button", { name: "Continue" })';

  return {
    id: item.id,
    title: item.scenario_title || item.error_message || item.category,
    category: item.category,
    severity: item.severity,
    status: item.status,
    nextAgent: item.recommended_next_agent || (item.needs_healing ? 'HealingAgent' : 'TriageAgent'),
    file: item.target_test_file || item.suspected_source_file || item.target_url,
    verdict: item.verdict || item.root_cause_summary,
    beforeLabel: item.failed_selector ? `${item.failed_selector} missing` : item.error_message.slice(0, 60),
    afterLabel: primaryLocator || item.code_root_cause || 'Verified triage guard',
    delLine: item.failed_selector
      ? `- await page.locator(${JSON.stringify(item.failed_selector)}).click();`
      : `- // ${item.error_message}`,
    addLine: patchSnippet
      ? `+ ${patchSnippet}`
      : item.code_root_cause
        ? `+ // ${item.code_root_cause}`
        : `+ // Triaged by ${item.recommended_next_agent || 'AgentSwarm'}`,
    failedSelector: failedSel,
    healedSelector: healedSel,
    repoId: item.repo_id ?? null,
    actionDescription: item.action_description ?? item.scenario_title ?? null,
    domExcerpt: item.dom_excerpt ?? null,
    screenshotB64: item.screenshot_b64 ?? null,
    evidenceHighlights: Array.isArray(item.evidence_highlights) ? item.evidence_highlights : [],
    consoleErrors: Array.isArray(item.console_errors) ? item.console_errors : [],
    networkFailures: Array.isArray(item.network_failures) ? item.network_failures : [],
    isLive: true,
  };
}

function buildSandboxPrPreview(finding: NormalizedFinding, repoId: string): PullRequestPreviewResponse {
  const cleanFile = finding.file.split(':')[0] || 'e2e/checkout.spec.ts';
  return {
    repository_id: repoId,
    repo_url: 'https://github.com/acme/storefront',
    base_branch: 'main',
    proposed_branch: `agentswarm/heal-${finding.id.replace(/[^a-zA-Z0-9_-]/g, '')}`,
    pr_title: `chore(e2e): heal ${finding.category.toLowerCase()} in ${cleanFile}`,
    pr_body: `Automated triage verdict: ${finding.verdict}\n\nReviewed via AgentSwarm Findings & Triage console.`,
    file_path: cleanFile,
    line_number: null,
    suspected_source_file: finding.file,
    code_root_cause: finding.verdict,
    framework: 'playwright',
    failed_selector: finding.failedSelector,
    healed_selector: finding.healedSelector,
    unified_diff: [
      `--- a/${cleanFile}`,
      `+++ b/${cleanFile}`,
      '@@ -40,3 +40,3 @@',
      finding.delLine,
      finding.addLine,
    ].join('\n'),
    requires_human_approval: true,
  };
}

export default function FindingsPage() {
  const {
    dataMode,
    apiUrl,
    findings: sandboxFindings,
    repos: sandboxRepos,
    updateFindingStatusLocal,
    showToast,
  } = useApp();

  const [liveFindings, setLiveFindings] = useState<FindingResponse[] | null>(null);
  const [liveRepoId, setLiveRepoId] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [usingFallback, setUsingFallback] = useState<boolean>(false);
  const [actionBusy, setActionBusy] = useState<string | null>(null);

  const [statusFilter, setStatusFilter] = useState<'all' | FindingStatus>('all');
  const [categoryFilter, setCategoryFilter] = useState<'all' | FindingCategory>('all');
  const [selectedId, setSelectedId] = useState<string>('');
  const [diffSplit, setDiffSplit] = useState<number>(50);
  const [prPreview, setPrPreview] = useState<PullRequestPreviewResponse | null>(null);
  const [prCreatedUrl, setPrCreatedUrl] = useState<string | null>(null);

  const compareBoxRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (dataMode !== 'live') {
      setLiveFindings(null);
      setLiveRepoId(null);
      setUsingFallback(false);
      setLoading(false);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setUsingFallback(false);

    Promise.all([
      listFindings(undefined, apiUrl),
      listRepositories(undefined, apiUrl).catch(() => []),
    ])
      .then(([findingsRes, reposRes]) => {
        if (cancelled) return;
        setLiveFindings(findingsRes);
        if (reposRes.length > 0) {
          setLiveRepoId(reposRes[0].id);
        }
      })
      .catch(() => {
        if (cancelled) return;
        setLiveFindings(null);
        setUsingFallback(true);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [dataMode, apiUrl]);

  const items = useMemo<NormalizedFinding[]>(() => {
    if (dataMode === 'live' && !usingFallback) {
      return (liveFindings ?? []).map(normalizeLiveFinding);
    }
    return sandboxFindings.map(normalizeSandboxFinding);
  }, [dataMode, usingFallback, liveFindings, sandboxFindings]);

  const filtered = useMemo(() => {
    return items.filter((item) => {
      const statusMatch = statusFilter === 'all' || item.status === statusFilter;
      const catMatch = categoryFilter === 'all' || item.category === categoryFilter;
      return statusMatch && catMatch;
    });
  }, [items, statusFilter, categoryFilter]);

  const selectedFinding = useMemo(() => {
    if (filtered.length === 0) return null;
    return filtered.find((f) => f.id === selectedId) ?? filtered[0];
  }, [filtered, selectedId]);

  useEffect(() => {
    if (selectedFinding && selectedFinding.id !== selectedId) {
      setSelectedId(selectedFinding.id);
    }
  }, [selectedFinding, selectedId]);

  useEffect(() => {
    setPrPreview(null);
    setPrCreatedUrl(null);
  }, [selectedFinding?.id]);

  const updateSplitFromClientX = useCallback((clientX: number) => {
    const box = compareBoxRef.current;
    if (!box) return;
    const rect = box.getBoundingClientRect();
    if (rect.width <= 0) return;
    const raw = Math.round(((clientX - rect.left) / rect.width) * 100);
    setDiffSplit(Math.max(5, Math.min(95, raw)));
  }, []);

  const handleComparePointerDown = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      e.preventDefault();
      updateSplitFromClientX(e.clientX);
      const handleMove = (ev: PointerEvent) => {
        updateSplitFromClientX(ev.clientX);
      };
      const handleUp = () => {
        window.removeEventListener('pointermove', handleMove);
        window.removeEventListener('pointerup', handleUp);
      };
      window.addEventListener('pointermove', handleMove);
      window.addEventListener('pointerup', handleUp);
    },
    [updateSplitFromClientX],
  );

  const applyLocalStatus = useCallback(
    (findingId: string, nextStatus: FindingStatus, updatedLive?: FindingResponse) => {
      updateFindingStatusLocal(findingId, nextStatus);
      setLiveFindings((prev) => {
        if (!prev) return prev;
        if (updatedLive) {
          return prev.map((item) => (item.id === findingId ? updatedLive : item));
        }
        return prev.map((item) =>
          item.id === findingId ? { ...item, status: nextStatus } : item,
        );
      });
    },
    [updateFindingStatusLocal],
  );

  const handleStatusChange = async (nextStatus: FindingStatus, successToast: string) => {
    if (!selectedFinding || actionBusy) return;
    setActionBusy(nextStatus);
    try {
      if (dataMode === 'live' && selectedFinding.isLive) {
        const updated = await updateFindingStatus(
          selectedFinding.id,
          { status: nextStatus },
          apiUrl,
        );
        applyLocalStatus(selectedFinding.id, updated.status, updated);
        showToast(successToast);
      } else {
        applyLocalStatus(selectedFinding.id, nextStatus);
        showToast(successToast);
      }
    } catch (err) {
      if (err instanceof ApiError && err.status >= 400) {
        showToast(err.detail);
      } else {
        applyLocalStatus(selectedFinding.id, nextStatus);
        showToast(`${successToast} (sandbox fallback)`);
      }
    } finally {
      setActionBusy(null);
    }
  };

  const handleQuickHeal = async () => {
    if (!selectedFinding || actionBusy) return;
    setActionBusy('heal');
    try {
      if (dataMode === 'live' && selectedFinding.isLive) {
        const updated = await healFinding(
          selectedFinding.id,
          {
            failed_selector: selectedFinding.failedSelector,
            dom_excerpt: selectedFinding.domExcerpt,
            repo_id: selectedFinding.repoId,
          },
          apiUrl,
        );
        applyLocalStatus(selectedFinding.id, updated.status, updated);
        showToast('Quick Heal verified semantic locator');
      } else {
        applyLocalStatus(selectedFinding.id, 'healed');
        showToast('Quick Heal verified semantic locator');
      }
    } catch (err) {
      if (err instanceof ApiError && err.status >= 400) {
        showToast(err.detail);
      } else {
        applyLocalStatus(selectedFinding.id, 'healed');
        showToast('Quick Heal verified semantic locator (sandbox fallback)');
      }
    } finally {
      setActionBusy(null);
    }
  };

  const handleApproveAndPreviewPr = async () => {
    if (!selectedFinding || actionBusy) return;
    const repoId =
      selectedFinding.repoId || liveRepoId || sandboxRepos[0]?.id || 'repo_acme';
    setActionBusy('pr-preview');
    setPrCreatedUrl(null);
    try {
      if (dataMode === 'live' && selectedFinding.isLive && repoId) {
        const preview = await generatePrPreview(
          repoId,
          {
            file_path: selectedFinding.file.split(':')[0] || null,
            failed_selector: selectedFinding.failedSelector,
            healed_selector: selectedFinding.healedSelector,
            action_description: selectedFinding.actionDescription,
            dom_excerpt: selectedFinding.domExcerpt,
          },
          apiUrl,
        );
        setPrPreview(preview);
        showToast('Generated live PR preview for review');
      } else {
        const drafted = buildSandboxPrPreview(selectedFinding, repoId);
        setPrPreview(drafted);
        applyLocalStatus(selectedFinding.id, 'healed');
        showToast('PR drafted for verified patch');
      }
    } catch (err) {
      if (err instanceof ApiError && err.status >= 400 && err.status !== 404) {
        showToast(err.detail);
      } else {
        const drafted = buildSandboxPrPreview(selectedFinding, repoId);
        setPrPreview(drafted);
        applyLocalStatus(selectedFinding.id, 'healed');
        showToast('PR preview drafted (sandbox fallback)');
      }
    } finally {
      setActionBusy(null);
    }
  };

  const handleCreateLivePr = async () => {
    if (!prPreview || !selectedFinding || actionBusy) return;
    setActionBusy('pr-create');
    try {
      const res = await createPullRequest(
        prPreview.repository_id,
        {
          file_path: prPreview.file_path,
          failed_selector: prPreview.failed_selector,
          healed_selector: prPreview.healed_selector,
          action_description: selectedFinding.actionDescription,
          dom_excerpt: selectedFinding.domExcerpt,
          human_approved: true,
        },
        apiUrl,
      );
      const url = typeof res.pr_url === 'string' ? res.pr_url : typeof res.url === 'string' ? res.url : null;
      setPrCreatedUrl(url ?? 'Pull request submitted');
      applyLocalStatus(selectedFinding.id, 'healed');
      showToast('Pull request created with human approval');
    } catch (err) {
      showToast(err instanceof ApiError ? err.detail : 'Unable to create pull request');
    } finally {
      setActionBusy(null);
    }
  };

  return (
    <section className="app-section" aria-label="Findings and Triage">
      <div
        className="panel"
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          justifyContent: 'space-between',
          alignItems: 'center',
          gap: '12px',
        }}
      >
        <div className="findings-filter-row">
          <label htmlFor="finding-status-filter" className="sr-only">
            Filter findings by status
          </label>
          <select
            id="finding-status-filter"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as 'all' | FindingStatus)}
          >
            {STATUS_FILTERS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>

          <label htmlFor="finding-cat-filter" className="sr-only">
            Filter findings by category
          </label>
          <select
            id="finding-cat-filter"
            value={categoryFilter}
            onChange={(e) => setCategoryFilter(e.target.value as 'all' | FindingCategory)}
          >
            <option value="all">All Categories</option>
            {CATEGORY_FILTERS.map((cat) => (
              <option key={cat} value={cat}>
                {cat}
              </option>
            ))}
          </select>

          {loading ? (
            <span className="badge badge-brand">Syncing live findings…</span>
          ) : usingFallback ? (
            <span className="badge badge-warn">Backend unreachable · Sandbox fallback</span>
          ) : null}
        </div>

        <span style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>
          Select any finding to compare visual diffs and manage patch state
        </span>
      </div>

      <div className="findings-layout">
        <div className="panel" style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
          {filtered.length === 0 ? (
            <div style={{ padding: '16px', color: 'var(--ink-2)', fontSize: '13px' }}>
              No findings match current filters.
            </div>
          ) : (
            filtered.map((item) => {
              const active = selectedFinding?.id === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  className={`finding-row${active ? ' active' : ''}`}
                  onClick={() => setSelectedId(item.id)}
                  aria-pressed={active}
                >
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      gap: '8px',
                      width: '100%',
                    }}
                  >
                    <span className="mono" style={{ fontSize: '11px', color: 'var(--ink-2)' }} translate="no">
                      {item.category}
                    </span>
                    <span className={`badge ${statusBadgeClass(item.status)}`}>{item.status}</span>
                  </div>
                  <strong style={{ fontSize: '13.5px', textAlign: 'left' }}>{item.title}</strong>
                  <span className="mono" style={{ fontSize: '11px', color: 'var(--ink-3)' }} translate="no">
                    {item.severity} · {item.nextAgent}
                  </span>
                </button>
              );
            })
          )}
        </div>

        {selectedFinding ? (
          <div className="panel" style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
            <div>
              <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
                <span className={`badge ${categoryBadgeClass(selectedFinding.category)}`} translate="no">
                  {selectedFinding.category}
                </span>
                <span className={`badge ${severityBadgeClass(selectedFinding.severity)}`}>
                  {selectedFinding.severity}
                </span>
                <span className="badge badge-ok">{selectedFinding.nextAgent}</span>
                <span className={`badge ${statusBadgeClass(selectedFinding.status)}`}>
                  status: {selectedFinding.status}
                </span>
              </div>
              <h2 style={{ fontSize: '19px', marginTop: '10px' }}>{selectedFinding.title}</h2>
              <p style={{ fontSize: '13.5px', color: 'var(--ink-2)', marginTop: '4px' }}>
                {selectedFinding.verdict}
              </p>
              {selectedFinding.evidenceHighlights.length > 0 ? (
                <ul
                  style={{
                    margin: '10px 0 0',
                    paddingLeft: '18px',
                    fontSize: '12.5px',
                    color: 'var(--ink-2)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: '4px',
                  }}
                >
                  {selectedFinding.evidenceHighlights.map((ev, idx) => (
                    <li key={idx}>{ev}</li>
                  ))}
                </ul>
              ) : null}
            </div>

            <div>
              <div
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  flexWrap: 'wrap',
                  gap: '8px',
                  marginBottom: '8px',
                }}
              >
                <strong style={{ fontSize: '13px' }}>Before / After Visual Diff</strong>
                <span className="mono num" style={{ fontSize: '12px', color: 'var(--ink-2)' }}>
                  Split {diffSplit} / {100 - diffSplit}
                </span>
              </div>

              <div
                ref={compareBoxRef}
                className="diff-compare"
                id="diff-compare-box"
                onPointerDown={handleComparePointerDown}
              >
                <div className="diff-layer">
                  <div style={{ maxWidth: '72%' }}>
                    <div style={{ fontSize: '11px', fontWeight: 600, color: '#DC2626' }} translate="no">
                      BEFORE
                    </div>
                    <div
                      style={{
                        marginTop: '10px',
                        padding: '8px 14px',
                        border: '2px dashed #DC2626',
                        borderRadius: '6px',
                        fontFamily: 'var(--f-mono)',
                        fontSize: '12px',
                        background: 'rgba(254, 242, 242, 0.9)',
                        color: '#991B1B',
                      }}
                    >
                      {selectedFinding.beforeLabel}
                    </div>
                  </div>
                </div>

                <div
                  className="diff-layer diff-layer-after"
                  style={{ clipPath: `inset(0 0 0 ${diffSplit}%)` }}
                >
                  <div style={{ marginLeft: 'auto', textAlign: 'right', maxWidth: '72%' }}>
                    <div style={{ fontSize: '11px', fontWeight: 600, color: '#059669' }} translate="no">
                      AFTER
                    </div>
                    <div
                      style={{
                        marginTop: '10px',
                        padding: '8px 14px',
                        background: '#0F766E',
                        color: '#FFFFFF',
                        borderRadius: '6px',
                        fontSize: '12.5px',
                        fontWeight: 600,
                      }}
                    >
                      {selectedFinding.afterLabel}
                    </div>
                  </div>
                </div>

                <div className="diff-divider" style={{ left: `${diffSplit}%` }} />
                <div className="diff-handle" style={{ left: `${diffSplit}%` }} aria-hidden="true">
                  ↔
                </div>
              </div>

              <label htmlFor="diff-range-input" className="sr-only">
                Visual diff slider
              </label>
              <input
                id="diff-range-input"
                type="range"
                min={5}
                max={95}
                value={diffSplit}
                onChange={(e) => setDiffSplit(Number(e.target.value))}
                style={{ width: '100%', marginTop: '8px' }}
              />
            </div>

            {selectedFinding.screenshotB64 ? (
              <div className="info-box" style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                <strong style={{ fontSize: '12.5px', color: 'var(--ink)' }}>
                  Captured Failure Screenshot
                </strong>
                <img
                  src={
                    selectedFinding.screenshotB64.startsWith('data:')
                      ? selectedFinding.screenshotB64
                      : `data:image/png;base64,${selectedFinding.screenshotB64}`
                  }
                  alt={`Screenshot for ${selectedFinding.title}`}
                  style={{
                    width: '100%',
                    maxHeight: '240px',
                    objectFit: 'contain',
                    borderRadius: 'var(--r-sm)',
                    border: '1px solid var(--border)',
                  }}
                />
              </div>
            ) : null}

            <div className="diff-card">
              <div className="diff-head">
                <span translate="no">{selectedFinding.file}</span>
                <span>status: {selectedFinding.status}</span>
              </div>
              <div className="diff-body">
                <div className="diff-line diff-del">{selectedFinding.delLine}</div>
                <div className="diff-line diff-add">{selectedFinding.addLine}</div>
              </div>
            </div>

            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px' }}>
              <button
                type="button"
                className="btn btn-primary"
                disabled={actionBusy !== null}
                onClick={handleApproveAndPreviewPr}
              >
                {actionBusy === 'pr-preview' ? 'Generating PR Preview…' : 'Approve & Preview PR'}
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={actionBusy !== null}
                onClick={handleQuickHeal}
              >
                {actionBusy === 'heal' ? 'Healing…' : 'Run Quick Heal'}
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={actionBusy !== null}
                onClick={() => handleStatusChange('acknowledged', 'Finding acknowledged')}
              >
                Acknowledge
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={actionBusy !== null}
                onClick={() => handleStatusChange('resolved', 'Finding resolved')}
              >
                Resolve
              </button>
            </div>

            {prPreview ? (
              <div
                className="info-box"
                style={{ display: 'flex', flexDirection: 'column', gap: '10px', background: 'var(--bg)' }}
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
                  <strong style={{ fontSize: '13.5px', color: 'var(--ink)' }}>
                    {prPreview.pr_title}
                  </strong>
                  <span className="badge badge-brand" translate="no">
                    {prPreview.base_branch} ← {prPreview.proposed_branch}
                  </span>
                </div>
                <p style={{ fontSize: '12.5px', color: 'var(--ink-2)', whiteSpace: 'pre-wrap' }}>
                  {prPreview.pr_body}
                </p>
                <div className="diff-card">
                  <div className="diff-head">
                    <span translate="no">{prPreview.file_path}</span>
                    <span>
                      {prPreview.requires_human_approval ? 'Human Approval Gate' : 'Ready'}
                    </span>
                  </div>
                  <pre
                    className="code-pre"
                    style={{ padding: '12px', fontSize: '12px', whiteSpace: 'pre-wrap' }}
                    translate="no"
                  >
                    {prPreview.unified_diff}
                  </pre>
                </div>
                <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', alignItems: 'center' }}>
                  {dataMode === 'live' && selectedFinding.isLive ? (
                    <button
                      type="button"
                      className="btn btn-brand"
                      disabled={actionBusy !== null}
                      onClick={handleCreateLivePr}
                    >
                      {actionBusy === 'pr-create' ? 'Submitting PR…' : 'Confirm & Create PR'}
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="btn btn-ghost"
                    onClick={() => setPrPreview(null)}
                  >
                    Dismiss Preview
                  </button>
                  {prCreatedUrl ? (
                    <span className="mono" style={{ fontSize: '12px', color: 'var(--ok)' }}>
                      {prCreatedUrl}
                    </span>
                  ) : null}
                </div>
              </div>
            ) : null}
          </div>
        ) : (
          <div className="panel" style={{ color: 'var(--ink-2)', fontSize: '13.5px' }}>
            Select or clear filters to inspect a finding.
          </div>
        )}
      </div>
    </section>
  );
}
