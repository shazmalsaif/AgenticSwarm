'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useApp } from '@/components/AppProvider';
import {
  ApiError,
  createPullRequest,
  deleteFinding,
  deleteFindingMedia,
  generatePrPreview,
  getFinding,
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
} from '@/lib/types';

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

function getPatchMeta(item: FindingResponse) {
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

  return {
    primaryLocator,
    delLine: item.failed_selector
      ? `- await page.locator(${JSON.stringify(item.failed_selector)}).click();`
      : `- // ${item.error_message}`,
    addLine: patchSnippet
      ? `+ ${patchSnippet}`
      : item.code_root_cause
        ? `+ // ${item.code_root_cause}`
        : `+ // Triaged by ${item.recommended_next_agent || 'AgentSwarm'}`,
  };
}

export default function FindingsPage() {
  const { apiUrl, refreshBackendStatus, showToast } = useApp();

  const [items, setItems] = useState<FindingResponse[]>([]);
  const [liveRepoId, setLiveRepoId] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [errorMsg, setErrorMsg] = useState<string>('');
  const [actionBusy, setActionBusy] = useState<string | null>(null);

  const [statusFilter, setStatusFilter] = useState<'all' | FindingStatus>('all');
  const [categoryFilter, setCategoryFilter] = useState<'all' | FindingCategory>('all');
  const [selectedId, setSelectedId] = useState<string>('');
  const [diffSplit, setDiffSplit] = useState<number>(50);
  const [detailLoading, setDetailLoading] = useState<boolean>(false);
  const [prPreview, setPrPreview] = useState<PullRequestPreviewResponse | null>(null);
  const [prCreatedUrl, setPrCreatedUrl] = useState<string | null>(null);

  const compareBoxRef = useRef<HTMLDivElement | null>(null);

  const fetchData = useCallback(async () => {
    setLoading(true);
    setErrorMsg('');
    try {
      const [findingsRes, reposRes] = await Promise.all([
        listFindings({ skipCache: true }, apiUrl),
        listRepositories(undefined, apiUrl).catch(() => []),
      ]);
      setItems(findingsRes);
      setLiveRepoId(reposRes[0]?.id ?? null);
    } catch (err) {
      setItems([]);
      setErrorMsg(
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : 'Unable to load findings from backend',
      );
    } finally {
      setLoading(false);
    }
  }, [apiUrl]);

  useEffect(() => {
    void fetchData();
  }, [fetchData]);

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

  // Lazy-load full screenshot & DOM excerpt only when a finding is selected
  useEffect(() => {
    if (!selectedFinding?.id) return;
    if (selectedFinding.screenshot_b64 || !selectedFinding.has_screenshot) return;
    let ignore = false;
    setDetailLoading(true);
    getFinding(selectedFinding.id, apiUrl)
      .then((full) => {
        if (ignore) return;
        setItems((prev) => prev.map((item) => (item.id === full.id ? full : item)));
      })
      .catch(() => {})
      .finally(() => {
        if (!ignore) setDetailLoading(false);
      });
    return () => {
      ignore = true;
    };
  }, [apiUrl, selectedFinding?.has_screenshot, selectedFinding?.id, selectedFinding?.screenshot_b64]);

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

  const handleStatusChange = async (nextStatus: FindingStatus, successToast: string) => {
    if (!selectedFinding || actionBusy) return;
    setActionBusy(nextStatus);
    try {
      const updated = await updateFindingStatus(
        selectedFinding.id,
        { status: nextStatus },
        apiUrl,
      );
      setItems((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      showToast(successToast);
    } catch (err) {
      showToast(err instanceof ApiError ? err.detail : 'Failed to update finding status');
    } finally {
      setActionBusy(null);
    }
  };

  const handleQuickHeal = async () => {
    if (!selectedFinding || actionBusy) return;
    setActionBusy('heal');
    try {
      const updated = await healFinding(
        selectedFinding.id,
        {
          failed_selector: selectedFinding.failed_selector ?? null,
          dom_excerpt: selectedFinding.dom_excerpt ?? null,
          repo_id: selectedFinding.repo_id ?? null,
        },
        apiUrl,
      );
      setItems((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      showToast('Quick Heal verified semantic locator');
    } catch (err) {
      showToast(err instanceof ApiError ? err.detail : 'Failed to heal finding');
    } finally {
      setActionBusy(null);
    }
  };

  const handleApproveAndPreviewPr = async () => {
    if (!selectedFinding || actionBusy) return;
    const repoId = selectedFinding.repo_id || liveRepoId;
    if (!repoId) {
      showToast('Connect a repository in Repositories & Graph RAG first to generate a PR preview.');
      return;
    }
    const failedSel = selectedFinding.failed_selector;
    if (!failedSel) {
      showToast('This finding has no failed selector to patch.');
      return;
    }
    const { primaryLocator } = getPatchMeta(selectedFinding);
    const filePath = (selectedFinding.target_test_file || selectedFinding.suspected_source_file || '').split(':')[0] || null;

    setActionBusy('pr-preview');
    setPrCreatedUrl(null);
    try {
      const preview = await generatePrPreview(
        repoId,
        {
          file_path: filePath,
          failed_selector: failedSel,
          healed_selector: primaryLocator || null,
          action_description: selectedFinding.action_description ?? selectedFinding.scenario_title ?? null,
          dom_excerpt: selectedFinding.dom_excerpt ?? null,
        },
        apiUrl,
      );
      setPrPreview(preview);
      showToast('Generated live PR preview for review');
    } catch (err) {
      showToast(err instanceof ApiError ? err.detail : 'Failed to generate PR preview');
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
          action_description: selectedFinding.action_description ?? selectedFinding.scenario_title ?? null,
          dom_excerpt: selectedFinding.dom_excerpt ?? null,
          human_approved: true,
        },
        apiUrl,
      );
      const url = typeof res.pr_url === 'string' ? res.pr_url : typeof res.url === 'string' ? res.url : null;
      setPrCreatedUrl(url ?? 'Pull request submitted');
      setItems((prev) =>
        prev.map((item) => (item.id === selectedFinding.id ? { ...item, status: 'healed' } : item)),
      );
      showToast('Pull request created with human approval');
    } catch (err) {
      showToast(err instanceof ApiError ? err.detail : 'Unable to create pull request');
    } finally {
      setActionBusy(null);
    }
  };

  const handleDeleteFindingMedia = async () => {
    if (!selectedFinding || actionBusy) return;
    setActionBusy('delete-media');
    try {
      await deleteFindingMedia(selectedFinding.id, apiUrl);
      setItems((prev) =>
        prev.map((item) =>
          item.id === selectedFinding.id
            ? { ...item, screenshot_b64: null, dom_excerpt: null, has_screenshot: false }
            : item,
        ),
      );
      showToast('Deleted screenshot & DOM excerpt from finding');
    } catch (err) {
      showToast(err instanceof ApiError ? err.detail : 'Failed to delete screenshot');
    } finally {
      setActionBusy(null);
    }
  };

  const handleDeleteFinding = async () => {
    if (!selectedFinding || actionBusy) return;
    setActionBusy('delete');
    try {
      await deleteFinding(selectedFinding.id, apiUrl);
      setItems((prev) => prev.filter((item) => item.id !== selectedFinding.id));
      setSelectedId('');
      void refreshBackendStatus();
      showToast('Finding deleted');
    } catch (err) {
      showToast(err instanceof ApiError ? err.detail : 'Failed to delete finding');
    } finally {
      setActionBusy(null);
    }
  };

  const patchMeta = selectedFinding ? getPatchMeta(selectedFinding) : null;
  const selectedTitle = selectedFinding
    ? selectedFinding.scenario_title || selectedFinding.error_message || selectedFinding.category
    : '';
  const selectedFile = selectedFinding
    ? selectedFinding.target_test_file || selectedFinding.suspected_source_file || selectedFinding.target_url
    : '';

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

          {loading ? <span className="badge badge-brand">Syncing live findings…</span> : null}
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
          <span style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>
            Select any finding to compare visual diffs and manage patch state
          </span>
          <button
            type="button"
            className="btn btn-secondary"
            style={{ height: '30px', fontSize: '12px' }}
            disabled={loading}
            onClick={() => void fetchData()}
          >
            Refresh
          </button>
        </div>
      </div>

      {errorMsg ? (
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
          <span style={{ fontSize: '13px', color: 'var(--err)' }}>{errorMsg}</span>
          <button type="button" className="btn btn-secondary" onClick={() => void fetchData()}>
            Retry
          </button>
        </div>
      ) : null}

      <div className="findings-layout">
        <div className="panel" style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
          {!loading && items.length === 0 ? (
            <div style={{ padding: '16px', color: 'var(--ink-2)', fontSize: '13px' }}>
              No findings recorded yet.
            </div>
          ) : filtered.length === 0 ? (
            <div style={{ padding: '16px', color: 'var(--ink-2)', fontSize: '13px' }}>
              {loading ? 'Loading findings…' : 'No findings match current filters.'}
            </div>
          ) : (
            filtered.map((item) => {
              const active = selectedFinding?.id === item.id;
              const title = item.scenario_title || item.error_message || item.category;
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
                  <strong style={{ fontSize: '13.5px', textAlign: 'left' }}>{title}</strong>
                  <span className="mono" style={{ fontSize: '11px', color: 'var(--ink-3)' }} translate="no">
                    {item.severity} · {item.recommended_next_agent || (item.needs_healing ? 'HealingAgent' : 'TriageAgent')}
                  </span>
                </button>
              );
            })
          )}
        </div>

        {selectedFinding && patchMeta ? (
          <div className="panel" style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
            <div>
              <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
                <span className={`badge ${categoryBadgeClass(selectedFinding.category)}`} translate="no">
                  {selectedFinding.category}
                </span>
                <span className={`badge ${severityBadgeClass(selectedFinding.severity)}`}>
                  {selectedFinding.severity}
                </span>
                <span className="badge badge-ok">
                  {selectedFinding.recommended_next_agent || (selectedFinding.needs_healing ? 'HealingAgent' : 'TriageAgent')}
                </span>
                <span className={`badge ${statusBadgeClass(selectedFinding.status)}`}>
                  status: {selectedFinding.status}
                </span>
              </div>
              <h2 style={{ fontSize: '19px', marginTop: '10px' }}>{selectedTitle}</h2>
              <p style={{ fontSize: '13.5px', color: 'var(--ink-2)', marginTop: '4px' }}>
                {selectedFinding.verdict || selectedFinding.root_cause_summary}
              </p>

              {(selectedFinding.target_test_file ||
                selectedFinding.suspected_source_file ||
                selectedFinding.code_root_cause) ? (
                <div
                  className="info-box"
                  style={{
                    marginTop: '10px',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: '4px',
                    fontSize: '12.5px',
                  }}
                >
                  {selectedFinding.code_root_cause ? (
                    <div>
                      <strong>Code RAG Root Cause:</strong> {selectedFinding.code_root_cause}
                    </div>
                  ) : null}
                  <div className="mono" style={{ fontSize: '11.5px', color: 'var(--ink-2)', display: 'flex', gap: '14px', flexWrap: 'wrap' }}>
                    {selectedFinding.target_test_file ? (
                      <span>test: {selectedFinding.target_test_file}</span>
                    ) : null}
                    {selectedFinding.suspected_source_file ? (
                      <span>source: {selectedFinding.suspected_source_file}</span>
                    ) : null}
                  </div>
                </div>
              ) : null}

              {selectedFinding.evidence_highlights?.length > 0 ? (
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
                  {selectedFinding.evidence_highlights.map((ev, idx) => (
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
                      {selectedFinding.failed_selector
                        ? `${selectedFinding.failed_selector} missing`
                        : selectedFinding.error_message.slice(0, 60)}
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
                      {patchMeta.primaryLocator || selectedFinding.code_root_cause || 'Verified triage guard'}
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

            {selectedFinding.screenshot_b64 ? (
              <div className="info-box" style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px' }}>
                  <strong style={{ fontSize: '12.5px', color: 'var(--ink)' }}>
                    Captured Failure Screenshot
                  </strong>
                  <button
                    type="button"
                    className="btn btn-ghost"
                    style={{ height: '26px', fontSize: '11.5px', color: 'var(--err)' }}
                    disabled={actionBusy !== null}
                    onClick={() => void handleDeleteFindingMedia()}
                  >
                    {actionBusy === 'delete-media' ? 'Deleting…' : 'Delete Screenshot'}
                  </button>
                </div>
                <img
                  src={
                    selectedFinding.screenshot_b64.startsWith('data:')
                      ? selectedFinding.screenshot_b64
                      : `data:image/png;base64,${selectedFinding.screenshot_b64}`
                  }
                  alt={`Screenshot for ${selectedTitle}`}
                  style={{
                    width: '100%',
                    maxHeight: '240px',
                    objectFit: 'contain',
                    borderRadius: 'var(--r-sm)',
                    border: '1px solid var(--border)',
                  }}
                />
              </div>
            ) : detailLoading && selectedFinding.has_screenshot ? (
              <div className="info-box" style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>
                Loading failure screenshot…
              </div>
            ) : null}

            <div className="diff-card">
              <div className="diff-head">
                <span translate="no">{selectedFile}</span>
                <span>status: {selectedFinding.status}</span>
              </div>
              <div className="diff-body">
                <div className="diff-line diff-del">{patchMeta.delLine}</div>
                <div className="diff-line diff-add">{patchMeta.addLine}</div>
              </div>
            </div>

            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px' }}>
              <button
                type="button"
                className="btn btn-primary"
                disabled={actionBusy !== null}
                onClick={() => void handleApproveAndPreviewPr()}
              >
                {actionBusy === 'pr-preview' ? 'Generating PR Preview…' : 'Approve & Preview PR'}
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={actionBusy !== null}
                onClick={() => void handleQuickHeal()}
              >
                {actionBusy === 'heal' ? 'Healing…' : 'Run Quick Heal'}
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={actionBusy !== null}
                onClick={() => void handleStatusChange('acknowledged', 'Finding acknowledged')}
              >
                Acknowledge
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={actionBusy !== null}
                onClick={() => void handleStatusChange('resolved', 'Finding resolved')}
              >
                Resolve
              </button>
              <button
                type="button"
                className="btn btn-ghost"
                disabled={actionBusy !== null}
                onClick={() => void handleDeleteFinding()}
              >
                {actionBusy === 'delete' ? 'Deleting…' : 'Delete'}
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
                  <button
                    type="button"
                    className="btn btn-brand"
                    disabled={actionBusy !== null}
                    onClick={() => void handleCreateLivePr()}
                  >
                    {actionBusy === 'pr-create' ? 'Submitting PR…' : 'Confirm & Create PR'}
                  </button>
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
            {loading ? 'Loading finding details…' : 'Select or clear filters to inspect a finding.'}
          </div>
        )}
      </div>
    </section>
  );
}
