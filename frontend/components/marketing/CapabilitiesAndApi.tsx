'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { useApp } from '@/components/AppProvider';
import { CAT_POLICY, CODE_SNIPPETS, PROV_PAYLOADS, TRACE_PREVIEW } from '@/lib/demo-data';
import type { FindingCategory } from '@/lib/types';

const FINDING_CATEGORIES: FindingCategory[] = [
  'SELECTOR_DRIFT',
  'BACKEND_API_ERROR',
  'OVERLAY_BLOCKING',
  'CONSOLE_EXCEPTION',
  'NETWORK_TIMEOUT',
  'ASSERTION_FAILURE',
  'NAVIGATION_MISSING',
];

const PROVIDERS = Object.keys(PROV_PAYLOADS);

const TRACE_STEP_LABELS = [
  '1. Navigate',
  '2. Interact',
  '3. Capture DOM',
  '4. Verify',
] as const;

type CodeTabKey = keyof typeof CODE_SNIPPETS;

const CODE_TABS: { key: CodeTabKey; label: string }[] = [
  { key: 'launch', label: 'POST /api/test-runs' },
  { key: 'repo', label: 'POST /api/repositories' },
  { key: 'rag', label: 'POST /api/repositories/{id}/retrieve' },
  { key: 'heal', label: 'POST /api/test-runs/heal-locator' },
];

const BRAND_MARK_SVG = (
  <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
    <path d="M8 1.5L14 5V11L8 14.5L2 11V5L8 1.5Z" stroke="white" strokeWidth="1.5" />
    <circle cx="8" cy="8" r="2.1" fill="white" />
  </svg>
);

export function CapabilitiesAndApi() {
  const { showToast, user, openAuth } = useApp();

  const guardNav = (href: string) => (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (!user) {
      e.preventDefault();
      openAuth(href);
    }
  };

  const [selectedCat, setSelectedCat] = useState<FindingCategory>('SELECTOR_DRIFT');
  const [selectedProv, setSelectedProv] = useState<string>('google_genai');
  const [selectedTraceIdx, setSelectedTraceIdx] = useState<number>(0);
  const [autoPrEnabled, setAutoPrEnabled] = useState<boolean>(false);
  const [activeCodeTab, setActiveCodeTab] = useState<CodeTabKey>('launch');

  const handleCopySnippet = async () => {
    const snippet = CODE_SNIPPETS[activeCodeTab];
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(snippet);
      }
      showToast('Endpoint snippet copied to clipboard');
    } catch {
      showToast('Unable to access clipboard in this browser context');
    }
  };

  return (
    <>
      <section className="section section-alt" aria-label="Core capabilities">
        <div className="container">
          <div className="section-head">
            <h2 className="scroll-shade-text">Built for deterministic failure diagnosis</h2>
          </div>

          <div className="bento-2x2">
            <article className="cap-card reveal-block">
              <div>
                <h3>7-Category Finding Taxonomy</h3>
                <p>
                  Click any category to see whether HealingAgent synthesizes a selector patch or preserves the failure as a real defect.
                </p>
              </div>
              <div className="pill-row" id="cap-cat-pills" translate="no">
                {FINDING_CATEGORIES.map((category) => (
                  <button
                    key={category}
                    type="button"
                    className={selectedCat === category ? 'choice-pill active' : 'choice-pill'}
                    data-capcat={category}
                    onClick={() => setSelectedCat(category)}
                  >
                    {category}
                  </button>
                ))}
              </div>
              <div className="info-box" id="cap-cat-readout">
                {CAT_POLICY[selectedCat]}
              </div>
            </article>

            <article className="cap-card reveal-block">
              <div>
                <h3>Multi-Provider LLM Routing</h3>
                <p>
                  Select a runtime provider to inspect the exact configuration passed in{' '}
                  <code translate="no">TestRunCreateRequest</code>.
                </p>
              </div>
              <div className="pill-row" id="cap-provider-pills" translate="no">
                {PROVIDERS.map((provider) => (
                  <button
                    key={provider}
                    type="button"
                    className={selectedProv === provider ? 'choice-pill active' : 'choice-pill'}
                    data-capprov={provider}
                    onClick={() => setSelectedProv(provider)}
                  >
                    {provider}
                  </button>
                ))}
              </div>
              <div className="info-box mono" translate="no" id="cap-provider-readout">
                {PROV_PAYLOADS[selectedProv]}
              </div>
            </article>

            <article className="cap-card reveal-block">
              <div>
                <h3>Playwright Trace &amp; SSE Timeline</h3>
                <p>Scrub through synchronized DOM captures, console events, and HTTP responses.</p>
              </div>
              <div className="pill-row" id="cap-trace-pills">
                {TRACE_STEP_LABELS.map((label, idx) => (
                  <button
                    key={label}
                    type="button"
                    className={selectedTraceIdx === idx ? 'choice-pill active' : 'choice-pill'}
                    data-captrace={idx}
                    onClick={() => setSelectedTraceIdx(idx)}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <div className="info-box mono" translate="no" id="cap-trace-readout">
                {TRACE_PREVIEW[selectedTraceIdx]}
              </div>
            </article>

            <article className="cap-card reveal-block">
              <div>
                <h3>Human-Reviewed Auto-PR Guard</h3>
                <p>
                  Repository settings require human review on generated locator patches unless explicitly unlocked.
                </p>
              </div>
              <label
                className="check-row"
                style={{
                  padding: '10px 12px',
                  borderRadius: 'var(--r-sm)',
                  border: '1px solid var(--border)',
                  background: 'var(--bg-subtle)',
                }}
              >
                <input
                  type="checkbox"
                  id="cap-autopr-toggle"
                  checked={autoPrEnabled}
                  onChange={(e) => setAutoPrEnabled(e.target.checked)}
                />
                <span translate="no">auto_pr_enabled</span>
              </label>
              <div className="info-box" id="cap-autopr-readout">
                {autoPrEnabled
                  ? 'Enabled: verified SELECTOR_DRIFT patches automatically open a GitHub PR with the tested getByRole locator.'
                  : 'Disabled (safe default): healed locators queue for human review in Findings before creating a GitHub PR.'}
              </div>
            </article>
          </div>
        </div>
      </section>

      <section className="section" id="api-setup">
        <div className="container">
          <div className="section-head">
            <h2 className="scroll-shade-text">
              Ready for local dev, Render + Vercel, and CI workflows
            </h2>
            <p>Connect your FastAPI backend directly via documented REST contracts.</p>
          </div>

          <div className="code-shell reveal-block">
            <div className="code-tabs-bar">
              <div className="code-tabs" role="tablist" aria-label="Backend REST endpoints">
                {CODE_TABS.map((tab) => {
                  const isActive = activeCodeTab === tab.key;
                  return (
                    <button
                      key={tab.key}
                      type="button"
                      role="tab"
                      className={isActive ? 'code-tab active' : 'code-tab'}
                      data-codetab={tab.key}
                      aria-selected={isActive}
                      onClick={() => setActiveCodeTab(tab.key)}
                    >
                      {tab.label}
                    </button>
                  );
                })}
              </div>
              <button
                type="button"
                className="btn btn-secondary"
                id="btn-copy-code"
                style={{ height: '28px', fontSize: '12px' }}
                onClick={handleCopySnippet}
              >
                Copy
              </button>
            </div>
            <pre className="code-pre" id="dev-code-output" translate="no">
              {CODE_SNIPPETS[activeCodeTab]}
            </pre>
          </div>

          <div className="deploy-grid">
            <div className="deploy-card reveal-block">
              <strong>Local Development</strong>
              <p style={{ fontSize: '13.5px', color: 'var(--ink-2)' }}>
                Run Uvicorn locally with PostgreSQL + pgvector and local Playwright Chromium.
              </p>
              <code className="kbd-chip" translate="no">
                uvicorn app.main:app --reload
              </code>
            </div>

            <div className="deploy-card reveal-block">
              <strong>Render API + Vercel UI</strong>
              <p style={{ fontSize: '13.5px', color: 'var(--ink-2)' }}>
                Dockerized FastAPI worker with Playwright deps on Render paired with Vercel frontend.
              </p>
              <code className="kbd-chip" translate="no">
                https://agenticswarm.onrender.com
              </code>
            </div>

            <div className="deploy-card reveal-block">
              <strong>GitHub Actions CI</strong>
              <p style={{ fontSize: '13.5px', color: 'var(--ink-2)' }}>
                Trigger autonomous persona runs on pull requests and block merges on 5xx findings.
              </p>
              <code className="kbd-chip" translate="no">
                on: [pull_request]
              </code>
            </div>
          </div>
        </div>
      </section>

      <section className="closing-section">
        <div className="container">
          <div className="closing-card reveal-block">
            <div className="closing-aura-warm" aria-hidden="true" />
            <div className="closing-aura-teal" aria-hidden="true" />
            <h2 className="scroll-shade-text">
              Ready to connect your repository and staging URL?
            </h2>
            <p>
              Launch the interactive workspace to configure test runs, scrub through traces, query Hybrid Code RAG, and review locator patches.
            </p>
            <div className="hero-cta-row">
              <Link href="/app" className="btn btn-brand btn-pill" onClick={guardNav('/app')}>
                Launch Workspace
              </Link>
              <Link
                href="/app/settings"
                className="btn btn-secondary btn-pill"
                onClick={guardNav('/app/settings')}
                style={{
                  background: 'transparent',
                  color: '#FFFFFF',
                  borderColor: 'rgba(255,255,255,0.28)',
                }}
              >
                Configure Backend URL
              </Link>
            </div>
          </div>
        </div>
      </section>
    </>
  );
}

export function MarketingFooter() {
  const { backendOnline, apiUrl, user, openAuth } = useApp();

  const guardNav = (href: string) => (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (!user) {
      e.preventDefault();
      openAuth(href);
    }
  };

  return (
    <footer className="site-footer">
      <div className="container">
        <div className="footer-grid">
          <div>
            <a href="#home" className="brand" translate="no">
              <span className="brand-mark" aria-hidden="true">
                {BRAND_MARK_SVG}
              </span>
              <span>AgentSwarm</span>
            </a>
            <p style={{ marginTop: '10px', fontSize: '13px', color: 'var(--ink-2)', maxWidth: '240px' }}>
              Autonomous 5-agent browser testing and code-aware self-healing platform.
            </p>
          </div>

          <div className="footer-col">
            <h4>Product</h4>
            <ul>
              <li>
                <a href="#home">Overview</a>
              </li>
              <li>
                <a href="#pipeline">5-Agent Pipeline</a>
              </li>
              <li>
                <a href="#rag-showcase">Hybrid Code RAG</a>
              </li>
            </ul>
          </div>

          <div className="footer-col">
            <h4>Workspace</h4>
            <ul>
              <li>
                <Link href="/app" onClick={guardNav('/app')}>Dashboard</Link>
              </li>
              <li>
                <Link href="/app/run" onClick={guardNav('/app/run')}>Launch Run</Link>
              </li>
              <li>
                <Link href="/app/trace" onClick={guardNav('/app/trace')}>Live Trace Studio</Link>
              </li>
              <li>
                <Link href="/app/findings" onClick={guardNav('/app/findings')}>Findings &amp; Triage</Link>
              </li>
            </ul>
          </div>

          <div className="footer-col">
            <h4>Endpoints</h4>
            <ul>
              <li>
                <a href="#api-setup">Test Runs API</a>
              </li>
              <li>
                <Link href="/app/repos" onClick={guardNav('/app/repos')}>Repositories RAG</Link>
              </li>
              <li>
                <Link href="/app/agents" onClick={guardNav('/app/agents')}>Quick Heal</Link>
              </li>
            </ul>
          </div>

          <div className="footer-col">
            <h4>Stack</h4>
            <ul>
              <li>
                <a href="#api-setup">FastAPI + LangGraph</a>
              </li>
              <li>
                <a href="#api-setup">Playwright + pgvector</a>
              </li>
              <li>
                <Link href="/app/settings" onClick={guardNav('/app/settings')}>Guardrails</Link>
              </li>
            </ul>
          </div>
        </div>

        <div className="footer-bottom">
          <span>© 2026 AgentSwarm. Code-grounded autonomous browser QA.</span>
          <span
            className={backendOnline ? 'badge badge-heal' : 'badge badge-ok'}
            id="footer-backend-badge"
          >
            <span className="badge-dot" aria-hidden="true" />
            {backendOnline ? `Live FastAPI · ${apiUrl}` : `FastAPI · ${apiUrl}`}
          </span>
        </div>
      </div>
    </footer>
  );
}
