'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { useApp } from '@/components/AppProvider';
import { ApiError, getAvailableModels, healLocator } from '@/lib/api';
import { PIPELINE_AGENTS } from '@/lib/demo-data';
import type { ModelOption, ModelsCatalogResponse, QuickHealResponse } from '@/lib/types';

function formatLiveHealOutput(res: QuickHealResponse) {
  return {
    failure_id: res.failure_id,
    failed_selector: res.failed_selector,
    primary_healed_locator: res.primary_healed_locator,
    locator_strategy: res.locator_strategy,
    confidence: res.confidence,
    rationale: res.rationale,
    target_test_file: res.target_test_file ?? null,
    suspected_source_file: res.suspected_source_file ?? null,
    playwright: res.playwright,
    cypress: res.cypress,
    selenium: res.selenium,
  };
}

export default function AgentsPage() {
  const { apiUrl, showToast } = useApp();

  const [models, setModels] = useState<ModelOption[]>([]);
  const [defaultModelLabel, setDefaultModelLabel] = useState<string>('');
  const [modelsLoading, setModelsLoading] = useState<boolean>(true);
  const [modelsError, setModelsError] = useState<string>('');

  const [failedSelector, setFailedSelector] = useState<string>('');
  const [accessibleName, setAccessibleName] = useState<string>('');
  const [elementRole, setElementRole] = useState<string>('button');
  const [healing, setHealing] = useState<boolean>(false);
  const [healError, setHealError] = useState<string>('');
  const [healOutput, setHealOutput] = useState<string>('');

  const loadModels = useCallback(async () => {
    setModelsLoading(true);
    setModelsError('');
    try {
      const catalog: ModelsCatalogResponse = await getAvailableModels(apiUrl);
      setModels(Array.isArray(catalog.models) ? catalog.models : []);
      if (catalog.default_provider && catalog.default_model) {
        setDefaultModelLabel(`${catalog.default_provider} / ${catalog.default_model}`);
      } else {
        setDefaultModelLabel('');
      }
    } catch (err) {
      setModels([]);
      setDefaultModelLabel('');
      setModelsError(
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : 'Unable to fetch model catalog from backend',
      );
    } finally {
      setModelsLoading(false);
    }
  }, [apiUrl]);

  useEffect(() => {
    void loadModels();
  }, [loadModels]);

  const handleSynthesize = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const sel = failedSelector.trim();
    if (!sel) {
      setHealError('Enter a failed selector to synthesize.');
      return;
    }
    setHealError('');
    setHealing(true);
    try {
      const res = await healLocator(
        {
          failed_selector: sel,
          accessible_name: accessibleName.trim() || null,
          element_role: elementRole.trim() || null,
        },
        apiUrl,
      );
      setHealOutput(JSON.stringify(formatLiveHealOutput(res), null, 2));
      showToast('Synthesized live healed locator');
    } catch (err) {
      setHealOutput('');
      const msg = err instanceof ApiError ? err.detail : 'Failed to reach HealingAgent endpoint';
      setHealError(msg);
      showToast(msg);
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
                <span className="badge badge-ok">Stage {agent.stepNumber}</span>
              </div>
              <div style={{ fontSize: '12px', color: 'var(--brand)', fontWeight: 500, marginTop: '4px' }}>
                {agent.subtitle}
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
              Live catalog from <code translate="no">GET /api/test-runs/models</code>.
            </p>
          </div>
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
            {modelsLoading ? <span className="badge badge-brand">Loading models…</span> : null}
            {defaultModelLabel ? (
              <span className="kbd-chip" translate="no">
                default: {defaultModelLabel}
              </span>
            ) : null}
            <button
              type="button"
              className="btn btn-secondary"
              style={{ height: '30px', fontSize: '12px' }}
              disabled={modelsLoading}
              onClick={() => void loadModels()}
            >
              Refresh
            </button>
          </div>
        </div>

        {modelsError ? (
          <div className="info-box" style={{ color: 'var(--err)', borderColor: 'rgba(220, 38, 38, 0.35)' }}>
            {modelsError}
          </div>
        ) : !modelsLoading && models.length === 0 ? (
          <div className="info-box" style={{ fontSize: '13px', color: 'var(--ink-2)' }}>
            No models returned by the backend.
          </div>
        ) : (
          <div className="split-2">
            {models.map((m) => (
              <div
                key={m.id}
                className="info-box"
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  flexWrap: 'wrap',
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
        )}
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
              Invoke the live <code translate="no">HealingAgent</code> endpoint for a broken selector.
            </p>
          </div>
          <span className="mono" style={{ fontSize: '12px', color: 'var(--ink-3)' }} translate="no">
            POST /api/test-runs/heal-locator
          </span>
        </div>

        <form onSubmit={handleSynthesize} noValidate className="quick-heal-grid">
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
            <label htmlFor="qh-name">Accessible name (optional)</label>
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
            <label htmlFor="qh-role">Element role (optional)</label>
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

        {healError ? (
          <div className="info-box" style={{ color: 'var(--err)', borderColor: 'rgba(220, 38, 38, 0.35)' }}>
            {healError}
          </div>
        ) : healOutput ? (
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
        ) : (
          <div className="info-box" style={{ fontSize: '13px', color: 'var(--ink-2)' }}>
            Enter a selector and click <strong>Synthesize Locator</strong> to call the live HealingAgent endpoint.
          </div>
        )}
      </div>
    </section>
  );
}
