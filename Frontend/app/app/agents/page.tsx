'use client';

import React, { useEffect, useState } from 'react';
import { useApp } from '@/components/AppProvider';
import { ApiError, getAvailableModels, healLocator } from '@/lib/api';
import { DEFAULT_MODELS, PIPELINE_AGENTS } from '@/lib/demo-data';
import type { ModelOption, ModelsCatalogResponse, QuickHealResponse } from '@/lib/types';

function buildFallbackHealOutput(
  failedSelector: string,
  accessibleName: string,
  elementRole: string,
) {
  const role = elementRole.trim() || 'button';
  const name = accessibleName.trim() || 'Complete Checkout';
  const selector = failedSelector.trim() || '#checkout-button';
  const primary = `getByRole(${JSON.stringify(role)}, { name: ${JSON.stringify(name)} })`;
  return {
    failed_selector: selector,
    element_role: role,
    accessible_name: name,
    primary_healed_locator: primary,
    locator_strategy: 'aria_role_and_accessible_name',
    fallbacks: [
      `getByText(${JSON.stringify(name)})`,
      `[role=${JSON.stringify(role)}][aria-label=${JSON.stringify(name)}]`,
    ],
    playwright: {
      framework: 'playwright',
      healed_selector: primary,
      code_snippet: `await page.${primary}.click();`,
    },
    cypress: {
      framework: 'cypress',
      healed_selector: `cy.contains(${JSON.stringify(role)}, ${JSON.stringify(name)})`,
      code_snippet: `cy.contains(${JSON.stringify(role)}, ${JSON.stringify(name)}).click();`,
    },
    selenium: {
      framework: 'selenium',
      healed_selector: `//${role}[normalize-space(.)=${JSON.stringify(name)}]`,
      code_snippet: `driver.find_element(By.XPATH, "//${role}[normalize-space(.)='${name}']").click()`,
    },
  };
}

function formatLiveHealOutput(res: QuickHealResponse) {
  return {
    failure_id: res.failure_id,
    failed_selector: res.failed_selector,
    primary_healed_locator: res.primary_healed_locator,
    locator_strategy: res.locator_strategy,
    rationale: res.rationale,
    target_test_file: res.target_test_file ?? null,
    suspected_source_file: res.suspected_source_file ?? null,
    playwright: res.playwright,
    cypress: res.cypress,
    selenium: res.selenium,
  };
}

export default function AgentsPage() {
  const { dataMode, apiUrl, showToast } = useApp();

  const [models, setModels] = useState<ModelOption[]>(DEFAULT_MODELS);
  const [defaultModelLabel, setDefaultModelLabel] = useState<string>('google_genai / gemini-2.5-flash');
  const [modelsLoading, setModelsLoading] = useState<boolean>(false);
  const [modelsFallback, setModelsFallback] = useState<boolean>(false);

  const [failedSelector, setFailedSelector] = useState<string>('#checkout-button');
  const [accessibleName, setAccessibleName] = useState<string>('Complete Checkout');
  const [elementRole, setElementRole] = useState<string>('button');
  const [healing, setHealing] = useState<boolean>(false);
  const [healOutput, setHealOutput] = useState<string>(() =>
    JSON.stringify(buildFallbackHealOutput('#checkout-button', 'Complete Checkout', 'button'), null, 2),
  );
  const [healSourceNote, setHealSourceNote] = useState<string>('Deterministic sandbox synthesis');

  useEffect(() => {
    if (dataMode !== 'live') {
      setModels(DEFAULT_MODELS);
      setDefaultModelLabel('google_genai / gemini-2.5-flash');
      setModelsFallback(false);
      setModelsLoading(false);
      return;
    }

    let cancelled = false;
    setModelsLoading(true);
    setModelsFallback(false);

    getAvailableModels(apiUrl)
      .then((catalog: ModelsCatalogResponse) => {
        if (cancelled) return;
        if (Array.isArray(catalog.models) && catalog.models.length > 0) {
          setModels(catalog.models);
        }
        if (catalog.default_provider && catalog.default_model) {
          setDefaultModelLabel(`${catalog.default_provider} / ${catalog.default_model}`);
        }
      })
      .catch(() => {
        if (cancelled) return;
        setModels(DEFAULT_MODELS);
        setModelsFallback(true);
      })
      .finally(() => {
        if (!cancelled) setModelsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [dataMode, apiUrl]);

  const handleSynthesize = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const sel = failedSelector.trim() || '#checkout-button';
    const name = accessibleName.trim() || 'Complete Checkout';
    const role = elementRole.trim() || 'button';

    if (dataMode !== 'live') {
      setHealOutput(JSON.stringify(buildFallbackHealOutput(sel, name, role), null, 2));
      setHealSourceNote('Deterministic sandbox synthesis');
      showToast('Synthesized resilient Playwright locator chain');
      return;
    }

    setHealing(true);
    try {
      const res = await healLocator(
        {
          failed_selector: sel,
          accessible_name: name,
          element_role: role,
        },
        apiUrl,
      );
      setHealOutput(JSON.stringify(formatLiveHealOutput(res), null, 2));
      setHealSourceNote('Live FastAPI /api/test-runs/heal-locator');
      showToast('Synthesized live healed locator');
    } catch (err) {
      setHealOutput(JSON.stringify(buildFallbackHealOutput(sel, name, role), null, 2));
      setHealSourceNote('Sandbox fallback synthesis');
      showToast(
        err instanceof ApiError
          ? `${err.detail} · using fallback synthesis`
          : 'Backend unreachable · using fallback synthesis',
      );
    } finally {
      setHealing(false);
    }
  };

  return (
    <section className="app-section" aria-label="Agents and Models">
      <div className="agents-roster">
        {PIPELINE_AGENTS.map((agent) => (
          <div
            key={agent.key}
            className="panel"
            style={{
              display: 'flex',
              flexDirection: 'column',
              justifyContent: 'space-between',
              gap: '12px',
            }}
          >
            <div>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px' }}>
                <h2 style={{ fontSize: '16px' }}>{agent.title}</h2>
                <span className="badge badge-ok">Ready</span>
              </div>
              <div style={{ fontSize: '12px', color: 'var(--brand)', fontWeight: 500, marginTop: '4px' }}>
                Stage {agent.stepNumber} · {agent.subtitle}
              </div>
              <p style={{ fontSize: '13px', color: 'var(--ink-2)', marginTop: '8px' }}>
                {agent.summary}
              </p>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: '4px', fontSize: '12px', color: 'var(--ink-2)' }}>
              <div>
                <strong style={{ color: 'var(--ink)' }}>In:</strong> {agent.input}
              </div>
              <div>
                <strong style={{ color: 'var(--ink)' }}>Out:</strong> {agent.output}
              </div>
              <div className="mono" style={{ fontSize: '11.5px', color: 'var(--ink-3)', marginTop: '4px' }} translate="no">
                {agent.module}
              </div>
            </div>
          </div>
        ))}
      </div>

      <div className="panel" style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: '8px',
          }}
        >
          <div>
            <h2 style={{ fontSize: '16px' }}>LLM Provider &amp; Model Catalog</h2>
            <p style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>
              Active catalog from <code translate="no">GET /api/test-runs/models</code> with offline rule-engine fallback.
            </p>
          </div>
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
            {modelsLoading ? <span className="badge badge-brand">Refreshing models…</span> : null}
            {modelsFallback ? (
              <span className="badge badge-warn">Backend unreachable · Default catalog</span>
            ) : null}
            <span className="kbd-chip" translate="no">
              default: {defaultModelLabel}
            </span>
          </div>
        </div>

        <div className="split-2">
          {models.map((m) => (
            <div
              key={m.id}
              className="info-box"
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                gap: '10px',
              }}
            >
              <div style={{ minWidth: 0 }}>
                <div style={{ fontWeight: 500, color: 'var(--ink)', fontSize: '13.5px' }}>{m.label}</div>
                <div className="mono" style={{ fontSize: '11.5px', color: 'var(--ink-3)', marginTop: '2px' }} translate="no">
                  {m.provider} · {m.model_name}
                </div>
              </div>
              <span className={`badge ${m.configured === false ? 'badge-warn' : 'badge-ok'}`}>
                {m.configured === false ? 'Unconfigured' : 'Available'}
              </span>
            </div>
          ))}
        </div>
      </div>

      <div className="panel" style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: '10px',
            flexWrap: 'wrap',
          }}
        >
          <div>
            <h2 style={{ fontSize: '16px' }}>Standalone Quick Heal Tester</h2>
            <p style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>
              Preview the <code translate="no">QuickHealRequest</code> synthesis output for a broken selector.
            </p>
          </div>
          <span className="mono" style={{ fontSize: '12px', color: 'var(--ink-3)' }} translate="no">
            POST /api/test-runs/heal-locator
          </span>
        </div>

        <form
          onSubmit={handleSynthesize}
          noValidate
          style={{
            display: 'grid',
            gridTemplateColumns: 'minmax(160px, 1fr) minmax(160px, 1fr) minmax(130px, 0.7fr) auto',
            gap: '10px',
            alignItems: 'end',
          }}
        >
          <div className="field-group">
            <label htmlFor="qh-selector">Failed selector</label>
            <input
              id="qh-selector"
              type="text"
              className="input mono"
              autoComplete="off"
              spellCheck={false}
              value={failedSelector}
              onChange={(e) => setFailedSelector(e.target.value)}
              placeholder="#broken-selector"
            />
          </div>

          <div className="field-group">
            <label htmlFor="qh-name">Accessible name</label>
            <input
              id="qh-name"
              type="text"
              className="input"
              autoComplete="off"
              value={accessibleName}
              onChange={(e) => setAccessibleName(e.target.value)}
              placeholder="Complete Checkout"
            />
          </div>

          <div className="field-group">
            <label htmlFor="qh-role">Element role</label>
            <input
              id="qh-role"
              type="text"
              className="input mono"
              autoComplete="off"
              spellCheck={false}
              value={elementRole}
              onChange={(e) => setElementRole(e.target.value)}
              placeholder="button"
            />
          </div>

          <button type="submit" className="btn btn-primary" disabled={healing}>
            {healing ? 'Synthesizing…' : 'Synthesize Locator'}
          </button>
        </form>

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <span style={{ fontSize: '12px', color: 'var(--ink-3)' }}>Locator synthesis output</span>
          <span className="mono" style={{ fontSize: '11.5px', color: 'var(--ink-3)' }}>
            {healSourceNote}
          </span>
        </div>

        <pre
          className="code-pre"
          translate="no"
          style={{
            background: 'var(--code-bg)',
            borderRadius: 'var(--r-sm)',
            border: '1px solid var(--border)',
            padding: '12px',
          }}
        >
          {healOutput}
        </pre>
      </div>
    </section>
  );
}
