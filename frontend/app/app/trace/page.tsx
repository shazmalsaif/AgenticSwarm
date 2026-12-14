'use client';

import React, {
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useApp } from '@/components/AppProvider';
import {
  getTestRun,
  getTestRunStreamUrl,
  listTestRuns,
} from '@/lib/api';
import { TRACE_STEPS } from '@/lib/demo-data';
import type { TestRunResponse } from '@/lib/types';

type InspectorTab = 'network' | 'dom' | 'rag';

interface DisplayTraceStep {
  id: string;
  agent: string;
  action: string;
  url: string;
  http: string;
  cursor: [number, number];
  locator: string;
  net: string;
  dom: string;
  rag: string;
  screenshotB64?: string | null;
  statusLabel?: string;
}

interface RawTraceEvent {
  step_number?: number;
  action_type?: string;
  selector?: string | null;
  value?: string | null;
  description?: string;
  status?: string;
  duration_ms?: number;
  current_url?: string;
  error_message?: string | null;
  screenshot_b64?: string | null;
}

interface RawTraceArtifact {
  trace_id?: string;
  scenario_id?: string;
  scenario_title?: string;
  target_url?: string;
  events?: RawTraceEvent[];
}

interface StreamFramePayload {
  frame_index?: number;
  scenario_id?: string;
  scenario_title?: string;
  step_number?: number;
  total_steps?: number;
  action_type?: string;
  selector?: string | null;
  value?: string | null;
  description?: string;
  status?: string;
  duration_ms?: number;
  current_url?: string;
  error_message?: string | null;
  screenshot_b64?: string | null;
}

function formatScreenshotSrc(raw: string): string {
  if (raw.startsWith('data:image/')) return raw;
  return `data:image/png;base64,${raw}`;
}

function mapRunArtifactsToSteps(
  run: TestRunResponse,
  fallbackUrl: string,
): DisplayTraceStep[] {
  const steps: DisplayTraceStep[] = [];
  const artifacts = (run.trace_artifacts ?? []) as RawTraceArtifact[];

  artifacts.forEach((artifact, aIdx) => {
    const events = Array.isArray(artifact.events) ? artifact.events : [];
    events.forEach((ev, eIdx) => {
      const actionType = ev.action_type ?? 'step';
      const target = ev.selector || ev.value || ev.description || actionType;
      const status = ev.status ?? 'passed';
      const url = ev.current_url || artifact.target_url || run.target_url || fallbackUrl;
      const duration = typeof ev.duration_ms === 'number' ? `${ev.duration_ms.toFixed(0)}ms` : '0ms';
      steps.push({
        id: `${artifact.trace_id ?? aIdx}-${ev.step_number ?? eIdx}`,
        agent: 'NavigatorAgent',
        action: ev.description || `${actionType.toUpperCase()} ${target}`,
        url,
        http: status === 'failed' ? 'STEP FAILED' : 'HTTP 200',
        cursor: [220 + ((eIdx * 28) % 100), 110 + ((eIdx * 14) % 45)],
        locator: ev.selector || target,
        net: [
          `Scenario: ${artifact.scenario_title ?? artifact.scenario_id ?? 'Trace'}`,
          `Action: ${actionType} -> ${status.toUpperCase()} (${duration})`,
          ev.error_message ? `Error: ${ev.error_message}` : `URL: ${url}`,
        ].join('\n'),
        dom: ev.selector
          ? `<!-- Target selector -->\n${ev.selector}`
          : `<!-- Step ${ev.step_number ?? eIdx + 1}: ${actionType} -->`,
        rag: run.triage_report && Object.keys(run.triage_report).length > 0
          ? JSON.stringify(run.triage_report, null, 2)
          : `Recorded in trace artifact ${artifact.trace_id ?? aIdx}`,
        screenshotB64: ev.screenshot_b64 ?? null,
        statusLabel: status,
      });
    });
  });

  if (steps.length > 0) return steps;

  const navResults = Array.isArray(run.navigation_results) ? run.navigation_results : [];
  navResults.forEach((nav, idx) => {
    const scenarioTitle =
      typeof nav.scenario_title === 'string' ? nav.scenario_title : `Scenario ${idx + 1}`;
    const status = typeof nav.status === 'string' ? nav.status : run.status;
    const url =
      typeof nav.current_url === 'string' ? nav.current_url : run.target_url || fallbackUrl;
    steps.push({
      id: `nav-${idx}`,
      agent: 'NavigatorAgent',
      action: scenarioTitle,
      url,
      http: status === 'failed' ? 'FAILED' : 'HTTP 200',
      cursor: [200 + ((idx * 30) % 120), 120],
      locator: typeof nav.failed_selector === 'string' ? nav.failed_selector : scenarioTitle,
      net: JSON.stringify(nav, null, 2),
      dom: `<main data-run="${run.id}">\n  <section>${scenarioTitle}</section>\n</main>`,
      rag:
        run.healing_report && Object.keys(run.healing_report).length > 0
          ? JSON.stringify(run.healing_report, null, 2)
          : JSON.stringify(run.triage_report ?? {}, null, 2),
      screenshotB64: typeof nav.screenshot_b64 === 'string' ? nav.screenshot_b64 : null,
      statusLabel: status,
    });
  });

  return steps;
}

function TraceStudioContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { dataMode, apiUrl, runs, showToast } = useApp();

  const paramRunId = searchParams.get('runId') ?? '';
  const paramStreamId = searchParams.get('streamId') ?? '';
  const paramUrl = searchParams.get('url') ?? '';

  const [liveRunList, setLiveRunList] = useState<TestRunResponse[]>([]);
  const [loadedRun, setLoadedRun] = useState<TestRunResponse | null>(null);
  const [streamFrames, setStreamFrames] = useState<StreamFramePayload[]>([]);
  const [streamLogs, setStreamLogs] = useState<string[]>([]);
  const [sseStage, setSseStage] = useState<string>('');
  const [sseStatus, setSseStatus] = useState<
    'idle' | 'streaming' | 'completed' | 'paused' | 'error'
  >('idle');

  const [traceStep, setTraceStep] = useState<number>(0);
  const [tracePlaying, setTracePlaying] = useState<boolean>(true);
  const [traceSpeed, setTraceSpeed] = useState<number>(1);
  const [traceTab, setTraceTab] = useState<InspectorTab>('network');
  const [stopDialogOpen, setStopDialogOpen] = useState<boolean>(false);

  const eventSourceRef = useRef<EventSource | null>(null);
  const stopDialogRef = useRef<HTMLDialogElement | null>(null);

  const sessionOptions = useMemo(() => {
    const map = new Map<string, { id: string; url: string }>();
    for (const r of liveRunList) {
      map.set(r.id, { id: r.id, url: r.target_url });
    }
    for (const r of runs) {
      if (!map.has(r.id)) {
        map.set(r.id, { id: r.id, url: r.url });
      }
    }
    if (loadedRun && !map.has(loadedRun.id)) {
      map.set(loadedRun.id, { id: loadedRun.id, url: loadedRun.target_url });
    }
    if (paramRunId && !map.has(paramRunId)) {
      map.set(paramRunId, {
        id: paramRunId,
        url: paramUrl || 'https://staging.acme.dev/checkout',
      });
    }
    return Array.from(map.values());
  }, [liveRunList, loadedRun, paramRunId, paramUrl, runs]);

  const activeRunId = paramRunId || sessionOptions[0]?.id || 'run_84f2';
  const activeRunUrl =
    paramUrl ||
    loadedRun?.target_url ||
    sessionOptions.find((s) => s.id === activeRunId)?.url ||
    'https://staging.acme.dev/checkout';

  useEffect(() => {
    if (dataMode !== 'live') {
      setLiveRunList([]);
      return;
    }
    let ignore = false;
    listTestRuns(undefined, apiUrl)
      .then((list) => {
        if (!ignore) setLiveRunList(list);
      })
      .catch(() => {
        // Fallback silently to context runs
      });
    return () => {
      ignore = true;
    };
  }, [apiUrl, dataMode]);

  useEffect(() => {
    if (dataMode !== 'live' || !activeRunId) {
      setLoadedRun(null);
      return;
    }
    let ignore = false;
    getTestRun(activeRunId, apiUrl)
      .then((res) => {
        if (!ignore) setLoadedRun(res);
      })
      .catch(() => {
        if (!ignore) setLoadedRun(null);
      });
    return () => {
      ignore = true;
    };
  }, [activeRunId, apiUrl, dataMode]);

  useEffect(() => {
    setStreamFrames([]);
    setStreamLogs([]);
    setSseStage('');

    if (!paramStreamId || dataMode !== 'live') {
      setSseStatus('idle');
      return;
    }

    const streamUrl = getTestRunStreamUrl(paramStreamId, apiUrl);
    const es = new EventSource(streamUrl);
    eventSourceRef.current = es;
    setSseStatus('streaming');

    const handleStage = (ev: MessageEvent) => {
      try {
        const data = JSON.parse(ev.data) as { stage?: string; message?: string };
        if (data.stage || data.message) {
          setSseStage(
            `${data.stage ? `${data.stage}: ` : ''}${data.message ?? ''}`,
          );
        }
      } catch {
        // Ignore malformed stage payload
      }
    };

    const handleFrame = (ev: MessageEvent) => {
      try {
        const frame = JSON.parse(ev.data) as StreamFramePayload;
        setStreamFrames((prev) => {
          const next = [...prev, frame];
          setTraceStep(next.length - 1);
          return next;
        });
      } catch {
        // Ignore malformed frame payload
      }
    };

    const handleLog = (ev: MessageEvent) => {
      try {
        const entry = JSON.parse(ev.data) as {
          agent?: string;
          message?: string;
          status?: string;
        };
        const line = `[${entry.agent ?? 'Swarm'}] ${entry.message ?? ''}`;
        setStreamLogs((prev) => [...prev, line]);
      } catch {
        // Ignore malformed log payload
      }
    };

    const handleComplete = (ev: MessageEvent) => {
      setSseStatus('completed');
      setTracePlaying(false);
      try {
        const payload = JSON.parse(ev.data) as { run_id?: string };
        if (payload.run_id) {
          getTestRun(payload.run_id, apiUrl)
            .then((res) => setLoadedRun(res))
            .catch(() => {});
        }
      } catch {
        // Ignore malformed complete payload
      }
      es.close();
    };

    const handleError = () => {
      setSseStatus((prev) => (prev === 'completed' || prev === 'paused' ? prev : 'error'));
      es.close();
    };

    es.addEventListener('stage', handleStage);
    es.addEventListener('frame', handleFrame);
    es.addEventListener('agent_log', handleLog);
    es.addEventListener('complete', handleComplete);
    es.onerror = handleError;

    return () => {
      es.removeEventListener('stage', handleStage);
      es.removeEventListener('frame', handleFrame);
      es.removeEventListener('agent_log', handleLog);
      es.removeEventListener('complete', handleComplete);
      es.close();
      if (eventSourceRef.current === es) {
        eventSourceRef.current = null;
      }
    };
  }, [apiUrl, dataMode, paramStreamId]);

  const steps = useMemo<DisplayTraceStep[]>(() => {
    if (streamFrames.length > 0) {
      return streamFrames.map((frame, idx) => {
        const actionType = frame.action_type ?? 'step';
        const target =
          frame.selector || frame.value || frame.description || actionType;
        const status = frame.status ?? 'passed';
        const url = frame.current_url || activeRunUrl;
        const duration =
          typeof frame.duration_ms === 'number'
            ? `${frame.duration_ms.toFixed(0)}ms`
            : '0ms';
        return {
          id: `sse-${frame.frame_index ?? idx}`,
          agent: 'NavigatorAgent',
          action: frame.description || `${actionType.toUpperCase()} ${target}`,
          url,
          http: status === 'failed' ? 'STEP FAILED' : 'HTTP 200',
          cursor: [220 + ((idx * 26) % 100), 116 + ((idx * 12) % 42)],
          locator: frame.selector || target,
          net: [
            `Stream: ${paramStreamId}`,
            `Scenario: ${frame.scenario_title ?? frame.scenario_id ?? 'Live Run'}`,
            `Step ${frame.step_number ?? idx + 1}: ${actionType} -> ${status.toUpperCase()} (${duration})`,
            frame.error_message ? `Error: ${frame.error_message}` : '',
            ...streamLogs.slice(-6),
          ]
            .filter(Boolean)
            .join('\n'),
          dom: frame.selector
            ? `<!-- Live target locator -->\n${frame.selector}`
            : `<!-- URL: ${url} -->`,
          rag: sseStage || 'Streaming live LangGraph execution frames…',
          screenshotB64: frame.screenshot_b64 ?? null,
          statusLabel: status,
        };
      });
    }

    if (loadedRun) {
      const fromRun = mapRunArtifactsToSteps(loadedRun, activeRunUrl);
      if (fromRun.length > 0) {
        return fromRun;
      }
    }

    return TRACE_STEPS.map((st, idx) => ({
      id: `demo-${idx}`,
      agent: st.agent,
      action: st.action,
      url: paramUrl || st.url,
      http: st.http,
      cursor: st.cursor,
      locator: st.locator,
      net: st.net,
      dom: st.dom,
      rag: st.rag,
      screenshotB64: null,
    }));
  }, [activeRunUrl, loadedRun, paramStreamId, paramUrl, sseStage, streamFrames, streamLogs]);

  const clampedStep = steps.length > 0 ? Math.min(traceStep, steps.length - 1) : 0;
  const activeStep = steps[clampedStep] ?? steps[0];

  useEffect(() => {
    if (!tracePlaying || steps.length <= 1 || sseStatus === 'streaming') {
      return;
    }
    const intervalMs = Math.max(400, Math.round(2600 / traceSpeed));
    const timer = setInterval(() => {
      setTraceStep((prev) => (prev + 1) % steps.length);
    }, intervalMs);
    return () => clearInterval(timer);
  }, [sseStatus, steps.length, tracePlaying, traceSpeed]);

  useEffect(() => {
    const dlg = stopDialogRef.current;
    if (!dlg) return;
    if (stopDialogOpen) {
      if (!dlg.open) dlg.showModal();
    } else if (dlg.open) {
      dlg.close();
    }
  }, [stopDialogOpen]);

  const handleSessionChange = useCallback(
    (nextRunId: string) => {
      const target = sessionOptions.find((s) => s.id === nextRunId);
      const nextUrl = target?.url ?? activeRunUrl;
      setTraceStep(0);
      router.push(
        `/app/trace?runId=${encodeURIComponent(nextRunId)}&url=${encodeURIComponent(nextUrl)}`,
      );
    },
    [activeRunUrl, router, sessionOptions],
  );

  const handleConfirmStop = () => {
    setTracePlaying(false);
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
      setSseStatus('paused');
    }
    setStopDialogOpen(false);
    showToast('Swarm session paused cleanly');
  };

  const sseBadge = useMemo(() => {
    if (sseStatus === 'streaming') {
      return { cls: 'badge-ok', text: sseStage || 'SSE Streaming' };
    }
    if (sseStatus === 'completed') {
      return { cls: 'badge-heal', text: 'SSE Completed' };
    }
    if (sseStatus === 'paused') {
      return { cls: 'badge-warn', text: 'SSE Paused' };
    }
    if (sseStatus === 'error') {
      return { cls: 'badge-err', text: 'SSE Reconnect Needed' };
    }
    return { cls: 'badge-ok', text: 'SSE Ready' };
  }, [sseStage, sseStatus]);

  const inspectorText =
    traceTab === 'network'
      ? activeStep.net
      : traceTab === 'dom'
        ? activeStep.dom
        : activeStep.rag;

  return (
    <section className="app-section" aria-label="Live Trace Studio">
      <div
        className="panel"
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: '12px',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
          <label htmlFor="trace-session-select" className="sr-only">
            Active trace session
          </label>
          <select
            id="trace-session-select"
            value={activeRunId}
            onChange={(e) => handleSessionChange(e.target.value)}
          >
            {sessionOptions.map((item) => (
              <option key={item.id} value={item.id}>
                {item.id} · {item.url.replace(/^https?:\/\//, '')}
              </option>
            ))}
          </select>
          <span className={`badge ${sseBadge.cls}`}>
            <span className="badge-dot" aria-hidden="true" />
            {sseBadge.text}
          </span>
        </div>

        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '8px' }}>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => {
              setTracePlaying(false);
              setTraceStep((prev) => (prev - 1 + steps.length) % steps.length);
            }}
          >
            Prev
          </button>
          <button
            type="button"
            className="btn btn-brand"
            onClick={() => setTracePlaying((prev) => !prev)}
          >
            {tracePlaying ? 'Pause' : 'Play'}
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => {
              setTracePlaying(false);
              setTraceStep((prev) => (prev + 1) % steps.length);
            }}
          >
            Next
          </button>
          <label htmlFor="trace-speed-select" className="sr-only">
            Playback speed
          </label>
          <select
            id="trace-speed-select"
            value={String(traceSpeed)}
            onChange={(e) => setTraceSpeed(Number(e.target.value))}
          >
            <option value="0.5">0.5x</option>
            <option value="1">1x</option>
            <option value="2">2x</option>
          </select>
          <button
            type="button"
            className="btn btn-danger"
            onClick={() => setStopDialogOpen(true)}
          >
            Stop Run
          </button>
        </div>
      </div>

      <div className="trace-layout">
        <div className="panel">
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              marginBottom: '10px',
              fontSize: '12px',
              fontWeight: 600,
              color: 'var(--ink-2)',
            }}
          >
            <span>Step Timeline</span>
            <span className="mono num">
              {clampedStep + 1} / {steps.length}
            </span>
          </div>

          <div className="step-log">
            {steps.map((item, idx) => (
              <button
                key={item.id}
                type="button"
                className={`trace-step-btn${idx === clampedStep ? ' active' : ''}`}
                onClick={() => {
                  setTraceStep(idx);
                  setTracePlaying(false);
                }}
              >
                <div>
                  <strong>{item.agent}</strong>
                </div>
                <div style={{ color: 'var(--ink-2)', marginTop: '2px' }}>
                  {item.action}
                </div>
              </button>
            ))}
          </div>
        </div>

        <div
          className="panel"
          style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}
        >
          <div className="browser-sim" style={{ minHeight: '360px' }}>
            <div className="browser-url-bar">
              <span translate="no">{activeStep.url}</span>
              <span className="mono">{activeStep.http}</span>
            </div>

            {activeStep.screenshotB64 ? (
              <div
                style={{
                  position: 'relative',
                  flex: 1,
                  background: '#0A0F1C',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  overflow: 'hidden',
                }}
              >
                <img
                  src={formatScreenshotSrc(activeStep.screenshotB64)}
                  alt={`${activeStep.agent}: ${activeStep.action}`}
                  style={{
                    width: '100%',
                    height: '100%',
                    maxHeight: '340px',
                    objectFit: 'contain',
                    display: 'block',
                  }}
                />
                <span
                  className="badge badge-brand"
                  style={{
                    position: 'absolute',
                    left: '10px',
                    bottom: '10px',
                    background: 'rgba(10, 15, 28, 0.85)',
                    color: '#FFFFFF',
                  }}
                >
                  {activeStep.agent} · {activeStep.action}
                </span>
              </div>
            ) : (
              <div className="browser-canvas">
                <div className="sim-box">
                  <div className="sim-title">Active Route Inspection</div>
                  <div className="sim-row">
                    <span>Persona</span>
                    <span>Guest Mobile Shopper</span>
                  </div>
                  <div className="sim-row">
                    <span>Agent</span>
                    <span className="mono">{activeStep.agent}</span>
                  </div>
                  <div className="sim-row">
                    <span>Action</span>
                    <span>{activeStep.action}</span>
                  </div>
                </div>

                <div className="sim-box">
                  <div className="sim-title">Target Element</div>
                  <div className="sim-row">
                    <span>Role</span>
                    <span className="mono">button</span>
                  </div>
                  <div className="sim-row">
                    <span>Name</span>
                    <span className="mono">Checkout</span>
                  </div>
                  <div className="sim-btn targeted">Checkout</div>
                </div>

                <div
                  className="agent-cursor-tag"
                  style={{
                    transform: `translate(${activeStep.cursor[0]}px, ${activeStep.cursor[1]}px)`,
                  }}
                  aria-hidden="true"
                >
                  <svg width="14" height="14" viewBox="0 0 16 16">
                    <path
                      d="M2 1l11 7-4.5 1.4L6 14 2 1z"
                      fill="#0F766E"
                      stroke="#FFFFFF"
                      strokeWidth="1.2"
                    />
                  </svg>
                  <span
                    className="cursor-pill"
                    style={{ background: '#0F766E' }}
                    translate="no"
                  >
                    Swarm
                  </span>
                </div>
              </div>
            )}
          </div>

          <div className="trace-scrubber-row">
            <label htmlFor="trace-scrubber" className="sr-only">
              Trace frame scrubber
            </label>
            <input
              id="trace-scrubber"
              type="range"
              min={0}
              max={Math.max(0, steps.length - 1)}
              value={clampedStep}
              onChange={(e) => {
                setTraceStep(Number(e.target.value));
                setTracePlaying(false);
              }}
              style={{ flex: '1 1 160px', minWidth: 0 }}
            />
            <span
              className="mono"
              style={{ fontSize: '12px', color: 'var(--ink-2)', overflowWrap: 'anywhere' }}
              translate="no"
            >
              {activeStep.locator}
            </span>
          </div>
        </div>

        <div className="panel" style={{ display: 'flex', flexDirection: 'column' }}>
          <div className="tab-strip" role="tablist" aria-label="Trace inspector tabs">
            <button
              type="button"
              role="tab"
              className={`tab-pill${traceTab === 'network' ? ' active' : ''}`}
              aria-selected={traceTab === 'network'}
              onClick={() => setTraceTab('network')}
            >
              Network
            </button>
            <button
              type="button"
              role="tab"
              className={`tab-pill${traceTab === 'dom' ? ' active' : ''}`}
              aria-selected={traceTab === 'dom'}
              onClick={() => setTraceTab('dom')}
            >
              DOM
            </button>
            <button
              type="button"
              role="tab"
              className={`tab-pill${traceTab === 'rag' ? ' active' : ''}`}
              aria-selected={traceTab === 'rag'}
              onClick={() => setTraceTab('rag')}
            >
              Code RAG
            </button>
          </div>
          <pre
            className="code-pre"
            translate="no"
            style={{
              background: 'var(--code-bg)',
              borderRadius: 'var(--r-sm)',
              border: '1px solid var(--border)',
              flex: 1,
              padding: '12px',
              fontSize: '12px',
              whiteSpace: 'pre-wrap',
              wordBreak: 'break-word',
            }}
          >
            {inspectorText}
          </pre>
        </div>
      </div>

      <dialog
        ref={stopDialogRef}
        id="stop-run-dialog"
        aria-labelledby="stop-title"
        onClose={() => setStopDialogOpen(false)}
        onClick={(e) => {
          if (e.target === stopDialogRef.current) setStopDialogOpen(false);
        }}
      >
        <div className="dialog-head">
          <strong id="stop-title" style={{ fontSize: '15px' }}>
            Stop Active Swarm Run?
          </strong>
          <button
            type="button"
            className="btn btn-ghost"
            onClick={() => setStopDialogOpen(false)}
            aria-label="Close confirmation"
          >
            ✕
          </button>
        </div>
        <div
          className="dialog-body"
          style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}
        >
          <p style={{ fontSize: '13.5px', color: 'var(--ink-2)' }}>
            Stopping pauses the active trace replay session cleanly while keeping
            already captured steps intact.
          </p>
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '8px' }}>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => setStopDialogOpen(false)}
            >
              Keep Running
            </button>
            <button
              type="button"
              className="btn btn-danger"
              onClick={handleConfirmStop}
            >
              Pause Session
            </button>
          </div>
        </div>
      </dialog>
    </section>
  );
}

export default function TraceStudioPage() {
  return (
    <Suspense fallback={<div className="panel">Loading trace studio…</div>}>
      <TraceStudioContent />
    </Suspense>
  );
}
