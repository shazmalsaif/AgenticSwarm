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
  ApiError,
  clearApiCache,
  deleteRunMedia,
  deleteTestRun,
  getStreamState,
  getTestRun,
  getTestRunStreamUrl,
  listTestRuns,
  resolveMediaUrl,
  stopTestRunStream,
} from '@/lib/api';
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
  const { apiUrl, refreshBackendStatus, showToast } = useApp();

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
  const [viewMode, setViewMode] = useState<'frames' | 'video'>('frames');
  const [stopDialogOpen, setStopDialogOpen] = useState<boolean>(false);
  const [cleanupBusy, setCleanupBusy] = useState<'media' | 'run' | null>(null);

  const eventSourceRef = useRef<EventSource | null>(null);
  const stopDialogRef = useRef<HTMLDialogElement | null>(null);
  const logPreRef = useRef<HTMLPreElement | null>(null);

  useEffect(() => {
    if (traceTab === 'network' && sseStatus === 'streaming' && logPreRef.current) {
      logPreRef.current.scrollTop = logPreRef.current.scrollHeight;
    }
  }, [sseStatus, streamLogs.length, traceTab]);

  const sessionOptions = useMemo(() => {
    const map = new Map<string, { id: string; url: string; label?: string }>();
    if (paramStreamId && !loadedRun) {
      const streamKey = `stream:${paramStreamId}`;
      const rawUrl = paramUrl || 'Live stream';
      const host = rawUrl.replace(/^https?:\/\//, '');
      map.set(streamKey, {
        id: streamKey,
        url: rawUrl,
        label: `LIVE · ${host}`,
      });
    }
    for (const r of liveRunList) {
      map.set(r.id, { id: r.id, url: r.target_url });
    }
    if (loadedRun && !map.has(loadedRun.id)) {
      map.set(loadedRun.id, { id: loadedRun.id, url: loadedRun.target_url });
    }
    if (paramRunId && !map.has(paramRunId)) {
      map.set(paramRunId, {
        id: paramRunId,
        url: paramUrl || '',
      });
    }
    return Array.from(map.values());
  }, [liveRunList, loadedRun, paramRunId, paramStreamId, paramUrl]);

  const activeRunId = paramRunId
    ? paramRunId
    : paramStreamId && !loadedRun
      ? `stream:${paramStreamId}`
      : loadedRun?.id || sessionOptions[0]?.id || '';

  const activeRunUrl =
    paramUrl ||
    loadedRun?.target_url ||
    sessionOptions.find((s) => s.id === activeRunId)?.url ||
    '';

  useEffect(() => {
    let ignore = false;
    listTestRuns({ skipCache: true }, apiUrl)
      .then((list) => {
        if (!ignore) setLiveRunList(list);
      })
      .catch(() => {
        if (!ignore) setLiveRunList([]);
      });
    return () => {
      ignore = true;
    };
  }, [apiUrl]);

  useEffect(() => {
    if (!activeRunId || activeRunId.startsWith('stream:')) {
      if (!paramStreamId) {
        setLoadedRun(null);
      }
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
  }, [activeRunId, apiUrl, paramStreamId]);

  useEffect(() => {
    setStreamFrames([]);
    setStreamLogs([]);
    setSseStage('');

    if (!paramStreamId) {
      setSseStatus('idle');
      return;
    }

    const streamUrl = getTestRunStreamUrl(paramStreamId, apiUrl);
    const es = new EventSource(streamUrl);
    eventSourceRef.current = es;
    setSseStatus('streaming');

    getStreamState(paramStreamId, apiUrl)
      .then((state) => {
        if (Array.isArray(state.frames) && state.frames.length > 0) {
          const restored = state.frames as StreamFramePayload[];
          setStreamFrames(restored);
          setTraceStep(restored.length - 1);
        }
        if (Array.isArray(state.logs) && state.logs.length > 0) {
          setStreamLogs(
            state.logs.map((entry) =>
              typeof entry === 'string'
                ? entry
                : `[${entry.agent ?? 'Swarm'}] ${entry.message ?? ''}`,
            ),
          );
        }
        if (state.stage_message) {
          setSseStage(
            `${state.current_stage ? `${state.current_stage}: ` : ''}${state.stage_message}`,
          );
        }
        if (state.status === 'completed' || state.status === 'failed') {
          setSseStatus(state.status === 'completed' ? 'completed' : 'error');
          setTraceStep(0);
          setTracePlaying(true);
          es.close();
          if (state.run_id) {
            clearApiCache('/api/test-runs');
            clearApiCache('/api/findings');
            getTestRun(state.run_id, apiUrl)
              .then((res) => {
                setLoadedRun(res);
                setLiveRunList((prev) => [res, ...prev.filter((r) => r.id !== res.id)]);
              })
              .catch(() => {});
          }
        }
      })
      .catch(() => {});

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
      setTraceStep(0);
      setTracePlaying(true);
      clearApiCache('/api/test-runs');
      clearApiCache('/api/findings');
      void refreshBackendStatus();
      try {
        const payload = JSON.parse(ev.data) as { run_id?: string };
        if (payload.run_id) {
          getTestRun(payload.run_id, apiUrl)
            .then((res) => {
              setLoadedRun(res);
              setLiveRunList((prev) => [res, ...prev.filter((r) => r.id !== res.id)]);
            })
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
  }, [apiUrl, paramStreamId, refreshBackendStatus]);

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
            ...streamLogs.slice(-120),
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

    if (paramStreamId) {
      return [
        {
          id: `live-init-${paramStreamId}`,
          agent: 'PlannerSupervisor',
          action: sseStage || 'Starting Chromium & Planner Supervisor…',
          url: activeRunUrl,
          http: sseStatus === 'error' ? 'ERROR' : 'LIVE SSE',
          cursor: [220, 116],
          locator: paramStreamId,
          net:
            streamLogs.length > 0
              ? streamLogs.join('\n')
              : 'Waiting for first live browser step and agent logs…',
          dom: `<!-- Live stream ${paramStreamId} initializing for ${activeRunUrl} -->`,
          rag: sseStage || 'Streaming live LangGraph execution…',
          screenshotB64: null,
          statusLabel: sseStatus,
        },
      ];
    }

    return [];
  }, [activeRunUrl, loadedRun, paramStreamId, sseStage, sseStatus, streamFrames, streamLogs]);

  const clampedStep = steps.length > 0 ? Math.min(traceStep, steps.length - 1) : 0;
  const activeStep: DisplayTraceStep | null = steps[clampedStep] ?? steps[0] ?? null;

  useEffect(() => {
    if (loadedRun?.video_urls && loadedRun.video_urls.length > 0) {
      setViewMode('video');
    } else {
      setViewMode('frames');
    }
  }, [loadedRun?.id, loadedRun?.video_urls]);

  useEffect(() => {
    if (!tracePlaying || steps.length <= 1 || sseStatus === 'streaming') {
      return;
    }
    const intervalMs = Math.max(220, Math.round(900 / traceSpeed));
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
      if (!nextRunId || nextRunId.startsWith('stream:')) return;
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
    if (paramStreamId) {
      stopTestRunStream(paramStreamId, apiUrl).catch(() => {});
    }
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
      setSseStatus('paused');
    }
    setStopDialogOpen(false);
    showToast(
      paramStreamId
        ? 'Stop requested — wrapping up swarm session cleanly'
        : 'Swarm session paused cleanly',
    );
  };

  const handleDeleteRunMedia = async () => {
    if (!loadedRun || cleanupBusy) return;
    setCleanupBusy('media');
    try {
      await deleteRunMedia(loadedRun.id, apiUrl);
      const refreshed = await getTestRun(loadedRun.id, apiUrl);
      setLoadedRun(refreshed);
      setLiveRunList((prev) => prev.map((r) => (r.id === refreshed.id ? refreshed : r)));
      showToast('Deleted screenshots & video for this run (report preserved)');
    } catch (err) {
      showToast(err instanceof ApiError ? err.detail : 'Failed to delete run screenshots');
    } finally {
      setCleanupBusy(null);
    }
  };

  const handleDeleteSavedRun = async () => {
    if (!loadedRun || cleanupBusy) return;
    setCleanupBusy('run');
    try {
      const deletedId = loadedRun.id;
      await deleteTestRun(deletedId, apiUrl);
      const remaining = liveRunList.filter((r) => r.id !== deletedId);
      setLiveRunList(remaining);
      setLoadedRun(null);
      setTraceStep(0);
      void refreshBackendStatus();
      showToast(`Deleted run ${deletedId}`);
      if (remaining[0]) {
        router.push(
          `/app/trace?runId=${encodeURIComponent(remaining[0].id)}&url=${encodeURIComponent(remaining[0].target_url)}`,
        );
      } else {
        router.push('/app/trace');
      }
    } catch (err) {
      showToast(err instanceof ApiError ? err.detail : 'Failed to delete run');
    } finally {
      setCleanupBusy(null);
    }
  };

  const sseBadge = useMemo(() => {
    if (sseStatus === 'streaming') {
      return { cls: 'badge-ok', text: sseStage || 'SSE Streaming' };
    }
    if (sseStatus === 'completed') {
      return { cls: 'badge-heal', text: 'Run Completed' };
    }
    if (sseStatus === 'paused') {
      return { cls: 'badge-warn', text: 'Paused' };
    }
    if (sseStatus === 'error') {
      return { cls: 'badge-err', text: 'SSE Reconnect Needed' };
    }
    if (loadedRun) {
      return { cls: 'badge-brand', text: 'Saved Replay' };
    }
    return { cls: '', text: 'Idle' };
  }, [loadedRun, sseStage, sseStatus]);

  const inspectorText = !activeStep
    ? 'No live trace selected yet. Launch a run to inspect Network, DOM, and Code RAG details.'
    : traceTab === 'network'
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
            disabled={sessionOptions.length === 0}
            onChange={(e) => handleSessionChange(e.target.value)}
          >
            {sessionOptions.length === 0 ? (
              <option value="">No live runs yet</option>
            ) : (
              sessionOptions.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.label || `${item.id} · ${item.url.replace(/^https?:\/\//, '')}`}
                </option>
              ))
            )}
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
            disabled={steps.length === 0}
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
            disabled={steps.length === 0}
            onClick={() => setTracePlaying((prev) => !prev)}
          >
            {tracePlaying ? 'Pause' : 'Play'}
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            disabled={steps.length === 0}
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
            <option value="4">4x</option>
          </select>
          {loadedRun?.video_urls && loadedRun.video_urls.length > 0 ? (
            <div style={{ display: 'inline-flex', gap: '4px' }}>
              <button
                type="button"
                className={`choice-pill${viewMode === 'video' ? ' active' : ''}`}
                onClick={() => setViewMode('video')}
              >
                Video Replay
              </button>
              <button
                type="button"
                className={`choice-pill${viewMode === 'frames' ? ' active' : ''}`}
                onClick={() => setViewMode('frames')}
              >
                Step Frames
              </button>
            </div>
          ) : null}
          {sseStatus === 'streaming' ? (
            <button
              type="button"
              className="btn btn-danger"
              onClick={() => setStopDialogOpen(true)}
            >
              Stop Run
            </button>
          ) : loadedRun ? (
            <>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={cleanupBusy !== null}
                onClick={() => void handleDeleteRunMedia()}
              >
                {cleanupBusy === 'media' ? 'Clearing…' : 'Delete Screenshots'}
              </button>
              <button
                type="button"
                className="btn btn-danger"
                disabled={cleanupBusy !== null}
                onClick={() => void handleDeleteSavedRun()}
              >
                {cleanupBusy === 'run' ? 'Deleting…' : 'Delete Run'}
              </button>
            </>
          ) : null}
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
              {steps.length === 0 ? '0 / 0' : `${clampedStep + 1} / ${steps.length}`}
            </span>
          </div>

          <div className="step-log">
            {steps.length === 0 ? (
              <div style={{ fontSize: '12.5px', color: 'var(--ink-2)', padding: '8px 4px' }}>
                No live trace selected yet.
              </div>
            ) : (
              steps.map((item, idx) => (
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
              ))
            )}
          </div>
        </div>

        <div
          className="panel"
          style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}
        >
          {!activeStep ? (
            <div
              className="info-box"
              style={{
                minHeight: '320px',
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                justifyContent: 'center',
                textAlign: 'center',
                gap: '10px',
                padding: '28px',
              }}
            >
              <strong style={{ fontSize: '15px', color: 'var(--ink)' }}>
                No live trace selected yet
              </strong>
              <p style={{ fontSize: '13px', color: 'var(--ink-2)', maxWidth: '380px' }}>
                Launch a run from <strong>Launch Swarm Run</strong> to stream live Playwright steps here.
              </p>
              <button
                type="button"
                className="btn btn-primary btn-pill"
                onClick={() => router.push('/app/run')}
              >
                Launch Swarm Run
              </button>
            </div>
          ) : (
            <>
              <div className="browser-sim" style={{ minHeight: '360px' }}>
                <div className="browser-url-bar">
                  <span translate="no">{activeStep.url}</span>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: '8px' }}>
                    {sseStatus === 'streaming' ? (
                      <span className="badge badge-ok" style={{ padding: '1px 7px', fontSize: '10px' }}>
                        <span className="badge-dot" aria-hidden="true" />
                        LIVE
                      </span>
                    ) : null}
                    <span className="mono">{activeStep.http}</span>
                  </span>
                </div>

                {viewMode === 'video' && loadedRun?.video_urls && loadedRun.video_urls.length > 0 ? (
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
                    <video
                      controls
                      autoPlay
                      loop
                      muted
                      playsInline
                      src={resolveMediaUrl(loadedRun.video_urls[0], apiUrl)}
                      style={{
                        width: '100%',
                        height: '100%',
                        maxHeight: '360px',
                        objectFit: 'contain',
                        display: 'block',
                      }}
                    />
                  </div>
                ) : activeStep.screenshotB64 ? (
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
                      <div className="sim-title">Active Step Telemetry</div>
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
                      <div className="sim-title">Target Locator</div>
                      <div className="sim-row">
                        <span>Selector</span>
                        <span className="mono">{activeStep.locator}</span>
                      </div>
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
            </>
          )}
        </div>

        <div className="panel" style={{ display: 'flex', flexDirection: 'column', minWidth: 0 }}>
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
            ref={logPreRef}
            className="code-pre"
            translate="no"
            style={{
              background: 'var(--code-bg)',
              borderRadius: 'var(--r-sm)',
              border: '1px solid var(--border)',
              height: '440px',
              maxHeight: '440px',
              overflowY: 'auto',
              overflowX: 'auto',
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
