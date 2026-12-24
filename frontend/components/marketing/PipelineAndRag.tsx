'use client';

import React, { useState } from 'react';
import { useApp } from '@/components/AppProvider';
import { listRepositories, retrieveRepositoryCode } from '@/lib/api';
import { PIPELINE_AGENTS, queryRagCorpus, type PipelineAgentContract } from '@/lib/demo-data';
import type { ChunkType } from '@/lib/types';

const RAG_PRESETS = [
  '#checkout-btn missing',
  'POST /api/orders 500',
  'Cookie overlay z-index',
] as const;

interface DisplayedRagResult {
  key: string;
  header: string;
  chunkType: ChunkType;
  snippet: string;
}

function buildFallbackState(rawQuery: string): {
  decision: string;
  method: string;
  results: DisplayedRagResult[];
} {
  const ranked = queryRagCorpus(rawQuery);
  const top = ranked[0].item;
  return {
    decision: top.decision,
    method: top.method,
    results: ranked.slice(0, 2).map((entry) => ({
      key: `${entry.item.file}:${entry.item.lines}`,
      header: `${entry.item.file}:${entry.item.lines}`,
      chunkType: entry.item.type,
      snippet: entry.item.text,
    })),
  };
}

export function PipelineAndRag() {
  const { backendOnline, apiUrl, user } = useApp();

  const [activeAgentKey, setActiveAgentKey] = useState<PipelineAgentContract['key']>('planner');

  const [ragQuery, setRagQuery] = useState<string>(RAG_PRESETS[0]);
  const [activePreset, setActivePreset] = useState<string>(RAG_PRESETS[0]);
  const [ragState, setRagState] = useState(() => buildFallbackState(RAG_PRESETS[0]));
  const [ragLoading, setRagLoading] = useState(false);

  const activeAgent =
    PIPELINE_AGENTS.find((agent) => agent.key === activeAgentKey) ?? PIPELINE_AGENTS[0];

  const runRagSearch = async (rawQuery: string) => {
    const trimmed = rawQuery.trim();
    const fallback = buildFallbackState(trimmed || RAG_PRESETS[0]);

    if (!backendOnline || !user) {
      setRagState(fallback);
      return;
    }

    setRagLoading(true);
    try {
      const repoList = await listRepositories(undefined, apiUrl);
      const indexedRepo = repoList.find((r) => r.index_summary?.indexed);
      if (!indexedRepo) {
        setRagState(fallback);
        return;
      }

      const chunks = await retrieveRepositoryCode(
        indexedRepo.id,
        {
          query: trimmed || RAG_PRESETS[0],
          top_k: 2,
          use_graph_expansion: true,
        },
        apiUrl,
      );

      if (chunks.length > 0) {
        const top = chunks[0];
        const matched =
          top.matched_terms.length > 0 ? ` · terms: ${top.matched_terms.join(', ')}` : '';
        const hops = top.graph_hops ? ` · ${top.graph_hops}-hop graph` : '';
        setRagState({
          decision: `Matched ${top.file_path}:${top.start_line}-${top.end_line} (score ${top.score.toFixed(2)})${hops}${matched}`,
          method: `Live pgvector + lexical + CodeGraph · ${indexedRepo.id}`,
          results: chunks.slice(0, 2).map((chunk) => ({
            key: chunk.chunk_id,
            header: `${chunk.file_path}:${chunk.start_line}-${chunk.end_line}`,
            chunkType: chunk.chunk_type,
            snippet: chunk.snippet,
          })),
        });
      } else {
        setRagState(fallback);
      }
    } catch {
      setRagState(fallback);
    } finally {
      setRagLoading(false);
    }
  };

  return (
    <>
      <section className="section section-alt" id="pipeline">
        <div className="container">
          <div className="section-head">
            <h2 className="scroll-shade-text">
              Five coordinated LangGraph agents with explicit state contracts
            </h2>
            <p>
              Select any stage in the graph to inspect its input telemetry, execution step, output schema, and backend module.
            </p>
          </div>

          <div className="pipeline-grid reveal-block">
            <div className="pipeline-list" role="tablist" aria-label="LangGraph swarm agents" id="pipeline-nodes">
              {PIPELINE_AGENTS.map((agent) => {
                const isActive = agent.key === activeAgent.key;
                return (
                  <button
                    key={agent.key}
                    type="button"
                    role="tab"
                    className={isActive ? 'pipeline-node-btn active' : 'pipeline-node-btn'}
                    data-pnode={agent.key}
                    aria-selected={isActive}
                    onClick={() => setActiveAgentKey(agent.key)}
                  >
                    <div>
                      <strong>
                        {agent.stepNumber}. {agent.title}
                      </strong>
                      <div style={{ fontSize: '12px', color: 'var(--ink-2)' }}>{agent.subtitle}</div>
                    </div>
                    <span className="mono" style={{ fontSize: '11px', color: 'var(--ink-3)' }}>
                      →
                    </span>
                  </button>
                );
              })}
            </div>

            <div className="pipeline-detail" id="pipeline-detail" role="tabpanel">
              <div
                style={{
                  display: 'flex',
                  flexWrap: 'wrap',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  gap: '10px',
                }}
              >
                <h3 style={{ fontSize: '20px' }} id="pd-title">
                  {activeAgent.title}
                </h3>
                <code className="badge" translate="no" id="pd-module">
                  {activeAgent.module}
                </code>
              </div>

              <p style={{ fontSize: '14.5px', color: 'var(--ink-2)' }} id="pd-summary">
                {activeAgent.summary}
              </p>

              <div className="contract-grid">
                <div className="contract-card">
                  <strong style={{ fontSize: '12px', color: 'var(--ink-3)' }}>Consumes Input</strong>
                  <div style={{ marginTop: '6px' }} id="pd-input">
                    {activeAgent.input}
                  </div>
                </div>
                <div className="contract-card">
                  <strong style={{ fontSize: '12px', color: 'var(--ink-3)' }}>Emits State</strong>
                  <div style={{ marginTop: '6px' }} id="pd-output">
                    {activeAgent.output}
                  </div>
                </div>
              </div>

              <pre
                className="code-pre"
                id="pd-schema"
                translate="no"
                style={{
                  background: 'var(--code-bg)',
                  borderRadius: 'var(--r-sm)',
                  padding: '14px',
                  fontSize: '12px',
                }}
              >
                {activeAgent.schema}
              </pre>
            </div>
          </div>
        </div>
      </section>

      <section className="section" id="rag-showcase">
        <div className="container">
          <div className="section-head">
            <h2 className="scroll-shade-text">
              Query Hybrid Code-Aware RAG directly from the landing page
            </h2>
            <p>
              AgentSwarm combines dense vector embeddings with lexical selector boosting across test specs, UI components, and backend routes.
            </p>
          </div>

          <div className="rag-sandbox-box reveal-block">
            <div className="preset-row">
              {RAG_PRESETS.map((preset) => (
                <button
                  key={preset}
                  type="button"
                  className={activePreset === preset ? 'choice-pill active' : 'choice-pill'}
                  data-home-rag={preset}
                  onClick={() => {
                    setActivePreset(preset);
                    setRagQuery(preset);
                    void runRagSearch(preset);
                  }}
                >
                  {preset}
                </button>
              ))}
            </div>

            <form
              id="home-rag-form"
              style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}
              noValidate
              onSubmit={(e) => {
                e.preventDefault();
                setActivePreset('');
                void runRagSearch(ragQuery);
              }}
            >
              <label htmlFor="home-rag-input" className="sr-only">
                Search repository chunks
              </label>
              <input
                id="home-rag-input"
                type="text"
                className="input mono rag-query-input"
                autoComplete="off"
                spellCheck={false}
                value={ragQuery}
                onChange={(e) => setRagQuery(e.target.value)}
                placeholder="Query broken selector, route, or component…"
              />
              <button type="submit" className="btn btn-primary" disabled={ragLoading}>
                {ragLoading ? 'Searching…' : 'Search Index'}
              </button>
            </form>

            <div className="info-box" id="home-rag-decision">
              <strong>Healing Decision:</strong> {ragState.decision}{' '}
              <span className="mono" style={{ color: 'var(--ink-3)' }}>
                ({ragState.method})
              </span>
            </div>

            <div
              id="home-rag-results"
              className="rag-results-grid"
            >
              {ragState.results.map((entry) => (
                <div key={entry.key} className="diff-card">
                  <div className="diff-head">
                    <span translate="no">{entry.header}</span>
                    <span className="badge badge-brand">{entry.chunkType}</span>
                  </div>
                  <pre
                    className="code-pre"
                    style={{ padding: '10px 12px', fontSize: '12px', whiteSpace: 'pre-wrap' }}
                    translate="no"
                  >
                    {entry.snippet}
                  </pre>
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>
    </>
  );
}
