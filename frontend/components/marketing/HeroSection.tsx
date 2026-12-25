'use client';

import React, { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useApp } from '@/components/AppProvider';
import { HERO_SCENARIOS, type HeroScenario } from '@/lib/demo-data';

const SCENARIO_KEYS: HeroScenario['key'][] = ['drift', 'regression', 'overlay'];

const CURSOR_ARROW_PATH = 'M2 1l11 7-4.5 1.4L6 14 2 1z';

const HeroBackdrop = React.memo(function HeroBackdrop() {
  return (
    <>
      <div className="hero-ambient" aria-hidden="true">
        <div className="hero-grid-mesh" />
        <div className="ambient-aura aura-warm" />
        <div className="ambient-aura aura-teal" />
        <div className="ambient-aura aura-peach" />
        <span className="hero-grid-beam beam-h-1" />
        <span className="hero-grid-beam beam-h-2" />
        <span className="hero-grid-beam beam-v-1" />
        <span className="hero-signal-dot warm" />
        <span className="hero-signal-dot teal" />
      </div>

      <svg className="hero-wave-bg" viewBox="0 0 1440 520" preserveAspectRatio="none" aria-hidden="true">
        <path
          d="M-40 420 C 320 260, 620 480, 980 280 C 1200 160, 1340 190, 1480 90"
          fill="none"
          stroke="var(--wave-stroke)"
          strokeWidth="1.5"
        />
        <path
          d="M-40 450 C 340 290, 640 500, 1000 310 C 1220 190, 1360 220, 1480 120"
          fill="none"
          stroke="var(--wave-stroke)"
          strokeWidth="1.2"
        />
        <path
          d="M-40 480 C 360 320, 660 520, 1020 340 C 1240 220, 1380 250, 1480 150"
          fill="none"
          stroke="var(--pulse-teal)"
          strokeWidth="1"
          opacity="0.22"
        />
        <path
          className="hero-wave-pulse pulse-1"
          d="M-40 420 C 320 260, 620 480, 980 280 C 1200 160, 1340 190, 1480 90"
          fill="none"
          stroke="var(--pulse-teal)"
          strokeWidth="2"
          strokeLinecap="round"
          pathLength={1000}
          strokeDasharray="85 915"
        />
        <path
          className="hero-wave-pulse pulse-2"
          d="M-40 450 C 340 290, 640 500, 1000 310 C 1220 190, 1360 220, 1480 120"
          fill="none"
          stroke="var(--pulse-warm)"
          strokeWidth="1.8"
          strokeLinecap="round"
          pathLength={1000}
          strokeDasharray="85 915"
        />
        <path
          className="hero-wave-pulse pulse-3"
          d="M-40 480 C 360 320, 660 520, 1020 340 C 1240 220, 1380 250, 1480 150"
          fill="none"
          stroke="var(--pulse-teal)"
          strokeWidth="1.6"
          strokeLinecap="round"
          pathLength={1000}
          strokeDasharray="85 915"
        />
      </svg>
    </>
  );
});

export function HeroSection() {
  const router = useRouter();
  const { user, openAuth } = useApp();

  const guardNav = (href: string) => (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (!user) {
      e.preventDefault();
      openAuth(href);
    }
  };

  const [targetUrl, setTargetUrl] = useState('https://staging.acme.dev/checkout');
  const [urlError, setUrlError] = useState('');
  const urlInputRef = useRef<HTMLInputElement | null>(null);
  const sectionRef = useRef<HTMLElement | null>(null);

  const [activeScenario, setActiveScenario] = useState<HeroScenario['key']>('drift');
  const [stageStep, setStageStep] = useState(2);
  const [stagePlaying, setStagePlaying] = useState(true);
  const [inView, setInView] = useState(true);

  useEffect(() => {
    const el = sectionRef.current;
    if (!el || typeof IntersectionObserver === 'undefined') return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries[0]) setInView(entries[0].isIntersecting);
      },
      { threshold: 0.05 },
    );
    io.observe(el);
    return () => io.disconnect();
  }, []);

  useEffect(() => {
    if (!stagePlaying || !inView) return;
    const timer = window.setInterval(() => {
      if (!document.hidden) {
        setStageStep((prev) => (prev + 1) % 5);
      }
    }, 2600);
    return () => window.clearInterval(timer);
  }, [stagePlaying, inView]);

  const handleQuickLaunch = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const val = targetUrl.trim();
    if (!/^https?:\/\/.+/.test(val)) {
      setUrlError('Enter a valid http:// or https:// URL.');
      urlInputRef.current?.focus();
      return;
    }

    setUrlError('');
    const target = `/app/run?url=${encodeURIComponent(val)}`;
    if (!user) {
      openAuth(target);
      return;
    }
    router.push(target);
  };

  const sc = HERO_SCENARIOS[activeScenario];
  const coords = sc.cursors[stageStep] ?? sc.cursors[0];

  return (
    <section ref={sectionRef} className={inView ? 'hero-section' : 'hero-section offscreen'} id="home">
      <HeroBackdrop />

      <div className="container hero-grid">
        <div className="hero-copy">
          <span className="badge badge-brand" translate="no">
            FastAPI · LangGraph · Playwright · pgvector
          </span>
          <h1>Autonomous QA agents grounded in your codebase.</h1>
          <p className="hero-sub">
            AgentSwarm dispatches five coordinated LangGraph agents inside headless Chromium. It distinguishes genuine backend defects from UI selector drift using Hybrid Code-Aware RAG before drafting locator pull requests.
          </p>

          <div className="hero-cta-row">
            <Link href="/app" className="btn btn-primary btn-pill" onClick={guardNav('/app')}>
              Launch Workspace
            </Link>
            <Link href="/app/trace" className="btn btn-secondary btn-pill" onClick={guardNav('/app/trace')}>
              Explore Live Trace
            </Link>
          </div>

          <form className="quick-launch-bar" id="hero-quick-form" noValidate onSubmit={handleQuickLaunch}>
            <label htmlFor="hero-url-input" className="sr-only">
              Staging URL to test
            </label>
            <input
              ref={urlInputRef}
              id="hero-url-input"
              name="heroTargetUrl"
              type="url"
              autoComplete="off"
              spellCheck={false}
              placeholder="https://staging.example.com/checkout…"
              value={targetUrl}
              aria-invalid={urlError ? 'true' : undefined}
              onChange={(e) => {
                setTargetUrl(e.target.value);
                if (urlError) setUrlError('');
              }}
            />
            <button type="submit" className="btn btn-brand btn-pill" style={{ height: '34px' }}>
              Run Swarm
            </button>
          </form>
          <div id="hero-url-error" className="quick-launch-error" aria-live="polite">
            {urlError}
          </div>

          <div className="hero-facts">
            <span>
              <strong>5</strong> LangGraph Agents
            </span>
            <span>
              <strong>7</strong> Triage Categories
            </span>
            <span>
              <strong>1–8</strong> Exploratory Personas
            </span>
          </div>
        </div>

        <div className="product-well" aria-label="Interactive browser and multi-agent simulation">
          <div className="well-head">
            <div className="stage-tabs" role="tablist" aria-label="Failure scenarios">
              {SCENARIO_KEYS.map((key) => {
                const scenario = HERO_SCENARIOS[key];
                const isActive = activeScenario === key;
                return (
                  <button
                    key={key}
                    type="button"
                    role="tab"
                    className={isActive ? 'stage-tab active' : 'stage-tab'}
                    data-scenario={key}
                    aria-selected={isActive}
                    onClick={() => {
                      setActiveScenario(key);
                      setStageStep(2);
                    }}
                  >
                    {scenario.label}
                  </button>
                );
              })}
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
              <button
                type="button"
                className="btn btn-secondary"
                id="stage-play-btn"
                style={{ height: '28px', fontSize: '12px' }}
                onClick={() => setStagePlaying((prev) => !prev)}
              >
                {stagePlaying ? 'Pause' : 'Play'}
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                id="stage-replay-btn"
                style={{ height: '28px', fontSize: '12px' }}
                onClick={() => {
                  setStageStep(0);
                  setStagePlaying(true);
                }}
              >
                Replay
              </button>
            </div>
          </div>

          <div className="browser-sim">
            <div className="browser-url-bar">
              <span translate="no" id="stage-browser-url">
                {sc.url}
              </span>
              <span id="stage-http-pill" className="mono">
                {sc.http}
              </span>
            </div>

            <div className="browser-canvas">
              <div
                className={sc.errBanner ? 'sim-banner-err' : 'sim-banner-err hidden'}
                id="stage-err-banner"
              >
                POST /api/orders -&gt; HTTP 500 · backend/orders.py:88
              </div>

              <div className="sim-box">
                <div className="sim-title">Shipping &amp; Payment</div>
                <div className="sim-row">
                  <span>Region</span>
                  <span className="mono">US-TX</span>
                </div>
                <div className="sim-row">
                  <span>Shipping</span>
                  <span>Standard</span>
                </div>
                <div className="sim-row">
                  <span>Method</span>
                  <span>Card</span>
                </div>
              </div>

              <div className="sim-box">
                <div className="sim-title">Checkout</div>
                <div className="sim-row">
                  <span>Line Items</span>
                  <span className="mono">2 items</span>
                </div>
                <div className="sim-row">
                  <span>Tax Rule</span>
                  <span>Regional</span>
                </div>
                <div className={sc.btnClass} id="stage-cta-btn">
                  Checkout
                </div>
              </div>

              <div
                className={sc.cookieBanner ? 'sim-overlay-modal' : 'sim-overlay-modal hidden'}
                id="stage-cookie-banner"
              >
                <span>Consent banner overlays footer CTA</span>
                <span
                  style={{
                    padding: '3px 8px',
                    borderRadius: '4px',
                    background: '#0F766E',
                    color: '#FFF',
                    fontSize: '11px',
                  }}
                >
                  Accept
                </span>
              </div>

              <div
                className="agent-cursor-tag"
                id="cursor-planner"
                style={{ transform: `translate(${coords[0][0]}px, ${coords[0][1]}px)` }}
                aria-hidden="true"
              >
                <svg width="14" height="14" viewBox="0 0 16 16">
                  <path d={CURSOR_ARROW_PATH} fill="#0F766E" stroke="#FFFFFF" strokeWidth="1.2" />
                </svg>
                <span className="cursor-pill" style={{ background: '#0F766E' }} translate="no">
                  Planner
                </span>
              </div>

              <div
                className="agent-cursor-tag"
                id="cursor-navigator"
                style={{ transform: `translate(${coords[1][0]}px, ${coords[1][1]}px)` }}
                aria-hidden="true"
              >
                <svg width="14" height="14" viewBox="0 0 16 16">
                  <path d={CURSOR_ARROW_PATH} fill="#0A0F1C" stroke="#FFFFFF" strokeWidth="1.2" />
                </svg>
                <span className="cursor-pill" style={{ background: '#0A0F1C' }} translate="no">
                  Navigator
                </span>
              </div>

              <div
                className="agent-cursor-tag"
                id="cursor-triage"
                style={{ transform: `translate(${coords[2][0]}px, ${coords[2][1]}px)` }}
                aria-hidden="true"
              >
                <svg width="14" height="14" viewBox="0 0 16 16">
                  <path d={CURSOR_ARROW_PATH} fill="#2563EB" stroke="#FFFFFF" strokeWidth="1.2" />
                </svg>
                <span className="cursor-pill" style={{ background: '#2563EB' }} translate="no">
                  Triage RAG
                </span>
              </div>
            </div>
          </div>

          <div className="verdict-strip">
            <div
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                justifyContent: 'space-between',
                alignItems: 'center',
                gap: '8px',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                <span className={`badge ${sc.badgeClass}`} id="stage-verdict-badge">
                  {sc.verdict}
                </span>
                <span className="mono num" style={{ fontSize: '12px', color: 'var(--ink-2)' }} id="stage-step-label">
                  {`Step ${stageStep + 1} of 5 · ${sc.stepLabels[stageStep]}`}
                </span>
              </div>
              <Link href="/app/findings" onClick={guardNav('/app/findings')} style={{ fontSize: '12.5px', fontWeight: 500, color: 'var(--brand)' }}>
                Inspect in Workspace →
              </Link>
            </div>

            <div className="diff-card">
              <div className="diff-head">
                <span translate="no" id="stage-diff-file">
                  {sc.file}
                </span>
                <span id="stage-diff-verdict-note">{sc.note}</span>
              </div>
              <div className="diff-body" id="stage-diff-lines">
                <div className="diff-line diff-del">{sc.del}</div>
                <div className="diff-line diff-add">{sc.add}</div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
