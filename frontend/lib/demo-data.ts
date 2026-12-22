import type {
  ChunkType,
  FindingCategory,
  ModelOption,
  SandboxFinding,
  SandboxRepo,
  SandboxRun,
} from './types';

export interface HeroScenario {
  key: 'drift' | 'regression' | 'overlay';
  label: string;
  url: string;
  http: string;
  verdict: FindingCategory;
  badgeClass: string;
  file: string;
  note: string;
  errBanner: boolean;
  cookieBanner: boolean;
  btnClass: string;
  stepLabels: string[];
  cursors: [[number, number], [number, number], [number, number]][];
  del: string;
  add: string;
}

export const HERO_SCENARIOS: Record<HeroScenario['key'], HeroScenario> = {
  drift: {
    key: 'drift',
    label: 'Selector Drift',
    url: 'https://shop.acme.dev/checkout',
    http: 'HTTP 200',
    verdict: 'SELECTOR_DRIFT',
    badgeClass: 'badge-heal',
    file: 'src/components/CartFooter.tsx:42',
    note: 'ARIA locator verified',
    errBanner: false,
    cookieBanner: false,
    btnClass: 'sim-btn targeted',
    stepLabels: [
      'PlannerAgent · Routes mapped',
      'PersonaAgent · Guest buyer ready',
      'NavigatorAgent · #checkout-btn missing',
      'TriageAgent · Code RAG matched',
      'HealingAgent · ARIA locator verified',
    ],
    cursors: [
      [[24, 168], [310, 152], [160, 174]],
      [[36, 170], [332, 162], [174, 178]],
      [[24, 168], [344, 162], [186, 176]],
      [[24, 168], [344, 162], [206, 174]],
      [[24, 168], [344, 162], [210, 172]],
    ],
    del: '- await page.locator("#checkout-btn").click();',
    add: '+ await page.getByRole("button", { name: "Checkout" }).click();',
  },
  regression: {
    key: 'regression',
    label: 'Backend 500 Defect',
    url: 'https://shop.acme.dev/api/orders',
    http: 'HTTP 500',
    verdict: 'BACKEND_API_ERROR',
    badgeClass: 'badge-err',
    file: 'backend/orders.py:88',
    note: 'Healing blocked — real defect',
    errBanner: true,
    cookieBanner: false,
    btnClass: 'sim-btn errored',
    stepLabels: [
      'PlannerAgent · Promo flow queued',
      'PersonaAgent · Promo code active',
      'NavigatorAgent · POST returned 500',
      'TriageAgent · API failure isolated',
      'HealingAgent · Skipped cleanly',
    ],
    cursors: [
      [[24, 186], [300, 164], [156, 188]],
      [[24, 186], [326, 174], [166, 190]],
      [[24, 186], [342, 180], [208, 190]],
      [[24, 186], [342, 180], [218, 188]],
      [[24, 186], [342, 180], [218, 188]],
    ],
    del: '- total = subtotal * tax_table[region]',
    add: '+ total = subtotal * tax_table.get(region, 0.0)',
  },
  overlay: {
    key: 'overlay',
    label: 'Blocking Overlay',
    url: 'https://shop.acme.dev/cart',
    http: 'HTTP 200',
    verdict: 'OVERLAY_BLOCKING',
    badgeClass: 'badge-warn',
    file: 'src/components/CookieBanner.tsx:18',
    note: 'Overlay dismissed',
    errBanner: false,
    cookieBanner: true,
    btnClass: 'sim-btn',
    stepLabels: [
      'PlannerAgent · Mobile viewport scan',
      'PersonaAgent · First-visit shopper',
      'NavigatorAgent · Intercepted by banner',
      'TriageAgent · z-index drawer matched',
      'HealingAgent · Added pre-click dismiss',
    ],
    cursors: [
      [[24, 166], [285, 162], [155, 174]],
      [[24, 166], [312, 164], [168, 174]],
      [[24, 166], [338, 184], [184, 176]],
      [[24, 166], [342, 184], [198, 176]],
      [[24, 166], [344, 162], [208, 174]],
    ],
    del: '- await page.getByRole("button", { name: "Checkout" }).click();',
    add: '+ await page.locator("[data-cmp-accept]").click();',
  },
};

export interface PipelineAgentContract {
  key: 'planner' | 'persona' | 'navigator' | 'triage' | 'healing';
  stepNumber: number;
  title: string;
  subtitle: string;
  module: string;
  summary: string;
  input: string;
  output: string;
  schema: string;
}

export const PIPELINE_AGENTS: PipelineAgentContract[] = [
  {
    key: 'planner',
    stepNumber: 1,
    title: 'PlannerAgent',
    subtitle: 'Route discovery & objective slicing',
    module: 'backend/app/agent/planner_agent.py',
    summary:
      'Inspects entry routes, DOM landmarks, and user-provided QA objectives to produce structured test scenarios without brittle selectors.',
    input: 'Target URL, DOM summary, optional QA objectives',
    output: 'Ordered scenario steps, target routes, persona allocation',
    schema:
      '{\n  "agent": "PlannerAgent",\n  "scenarios_count": 4,\n  "objectives": ["Verify guest checkout completion", "Detect 5xx regressions"]\n}',
  },
  {
    key: 'persona',
    stepNumber: 2,
    title: 'PersonaAgent',
    subtitle: 'Synthetic user goal synthesis',
    module: 'backend/app/agent/persona_agent.py',
    summary:
      'Synthesizes 1–8 realistic user personas (first-time buyer, mobile guest, promo shopper) so journeys explore edge conditions beyond happy paths.',
    input: 'Test plan scenarios, persona_count (1–8)',
    output: 'Persona constraints, input payloads, viewport profiles',
    schema:
      '{\n  "agent": "PersonaAgent",\n  "personas_count": 3,\n  "active_profile": { "role": "guest_shopper", "viewport": "mobile_390x844" }\n}',
  },
  {
    key: 'navigator',
    stepNumber: 3,
    title: 'NavigatorAgent',
    subtitle: 'Headless Chromium execution',
    module: 'backend/app/browser/playwright_runner.py',
    summary:
      'Drives headless Playwright Chromium sessions step-by-step while capturing DOM snapshots, network statuses, console errors, and SSE trace frames.',
    input: 'Scenario actions, persona state, live Chromium browser',
    output: 'Step telemetry, HTTP status codes, raw failure context',
    schema:
      '{\n  "agent": "NavigatorAgent",\n  "step": "click_checkout",\n  "http_status": 200,\n  "error": "Timeout waiting for #checkout-btn"\n}',
  },
  {
    key: 'triage',
    stepNumber: 4,
    title: 'TriageAgent',
    subtitle: 'Hybrid Code RAG root-cause split',
    module: 'backend/app/agent/triage_agent.py',
    summary:
      'Correlates runtime failure evidence with Hybrid Code-Aware RAG chunks to distinguish real backend/overlay bugs from drifted selectors.',
    input: 'FailureEvidence, pgvector + lexical CodeRetriever chunks',
    output: 'FindingCategory classification, root_cause_summary, needs_healing',
    schema:
      '{\n  "agent": "TriageAgent",\n  "category": "SELECTOR_DRIFT",\n  "needs_healing": true,\n  "matched_file": "src/components/CartFooter.tsx:42"\n}',
  },
  {
    key: 'healing',
    stepNumber: 5,
    title: 'HealingAgent',
    subtitle: 'Role-based locator patch & PR guard',
    module: 'backend/app/agent/healing_agent.py',
    summary:
      'Synthesizes resilient role-based Playwright locators and verification fallbacks only when TriageAgent confirms selector drift, respecting Auto-PR review gates.',
    input: 'BrokenLocatorContext, accessible DOM snapshot, RAG file chunk',
    output: 'Verified getByRole patch, fallback locators, PR draft payload',
    schema:
      '{\n  "agent": "HealingAgent",\n  "primary_locator": "getByRole(\\"button\\", { name: \\"Checkout\\" })",\n  "auto_pr_guard": "human_review_required"\n}',
  },
];

export interface RagCorpusEntry {
  file: string;
  lines: string;
  type: ChunkType;
  keywords: string;
  method: string;
  decision: string;
  text: string;
}

export const RAG_CORPUS: RagCorpusEntry[] = [
  {
    file: 'src/components/CartFooter.tsx',
    lines: '36-54',
    type: 'ui_component',
    keywords: '#checkout-btn checkout cartfooter button drift',
    method: 'Lexical selector + pgvector',
    decision: 'SELECTOR_DRIFT -> Heal with getByRole("button", { name: "Checkout" })',
    text: 'export function CartFooter() {\n  return <button type="submit">Checkout</button>;\n}',
  },
  {
    file: 'e2e/checkout.spec.ts',
    lines: '15-28',
    type: 'test_spec',
    keywords: '#checkout-btn checkout spec playwright',
    method: 'Lexical test spec match',
    decision: 'Target test spec file for guarded HealingAgent patch PR',
    text: 'test("guest completes checkout", async ({ page }) => {\n  await page.locator("#checkout-btn").click();\n});',
  },
  {
    file: 'backend/orders.py',
    lines: '82-96',
    type: 'api_route',
    keywords: 'post /api/orders 500 tax error backend',
    method: 'Route path + stack trace match',
    decision: 'BACKEND_API_ERROR -> Block selector healing, report app defect',
    text: '@router.post("/api/orders")\ndef create_order(payload: OrderPayload):\n    return compute_tax(payload)',
  },
  {
    file: 'src/components/CookieBanner.tsx',
    lines: '12-27',
    type: 'ui_component',
    keywords: 'cookie overlay z-index cmp banner',
    method: 'Overlay attribute + pgvector',
    decision: 'OVERLAY_BLOCKING -> Auto-dismiss [data-cmp-accept] before CTA',
    text: '<aside data-cmp-accept className="fixed bottom-0 z-90">Accept</aside>',
  },
];

export function queryRagCorpus(rawQuery: string): { item: RagCorpusEntry; hits: number }[] {
  const q = (rawQuery || '').toLowerCase();
  const terms = q.split(/\s+/).filter(Boolean);
  return RAG_CORPUS.map((item) => {
    const hay = `${item.file} ${item.keywords} ${item.text}`.toLowerCase();
    const hits = terms.filter((t) => hay.includes(t)).length;
    return { item, hits };
  }).sort((a, b) => b.hits - a.hits);
}

export const CAT_POLICY: Record<FindingCategory, string> = {
  SELECTOR_DRIFT:
    'Triggers HealingAgent: old locator missing while matching accessible UI element remains present.',
  BACKEND_API_ERROR:
    'Blocks HealingAgent: HTTP 5xx response indicates a server defect rather than a UI change.',
  OVERLAY_BLOCKING:
    'NavigatorAgent dismisses blocking dialog/cookie drawer and retries the step.',
  CONSOLE_EXCEPTION:
    'Preserves uncaught client runtime exception as an open engineering defect.',
  NETWORK_TIMEOUT:
    'Retries transient request within budget before classifying upstream latency failure.',
  ASSERTION_FAILURE:
    'Reports mismatched visible state as a functional regression without rewriting test intent.',
  NAVIGATION_MISSING:
    'Flags broken route or 404 redirect directly to engineering triage.',
};

export const PROV_PAYLOADS: Record<string, string> = {
  google_genai: '{ "provider": "google_genai", "model_name": "gemini-helium" }',
  openai: '{ "provider": "openai", "model_name": "gpt-4o-mini" }',
  openrouter: '{ "provider": "openrouter", "model_name": "openrouter/free" }',
  deterministic: '{ "provider": "deterministic", "model_name": "rule-engine" }',
};

export const TRACE_PREVIEW: string[] = [
  'Step 1 · NavigatorAgent -> page.goto("https://staging.acme.dev/checkout") [HTTP 200]',
  'Step 2 · NavigatorAgent -> probe("#checkout-btn") [DOM element missing]',
  'Step 3 · TriageAgent    -> CodeRetriever matched CartFooter.tsx:42 [SELECTOR_DRIFT]',
  'Step 4 · HealingAgent   -> verify getByRole("button", { name: "Checkout" }) [Passed]',
];

export const CODE_SNIPPETS: Record<'launch' | 'repo' | 'rag' | 'heal', string> = {
  launch: [
    'curl -X POST https://agenticswarm.onrender.com/api/test-runs \\',
    '  -H "Content-Type: application/json" \\',
    "  -d '{",
    '    "project_id": "proj-staging-demo",',
    '    "target_url": "https://staging.acme.dev/checkout",',
    '    "persona_count": 3,',
    '    "provider": "google_genai",',
    '    "use_live_browser": true,',
    '    "record_traces": true',
    "  }'",
  ].join('\n'),
  repo: [
    'curl -X POST https://agenticswarm.onrender.com/api/repositories \\',
    '  -H "Content-Type: application/json" \\',
    "  -d '{",
    '    "project_id": "proj-staging-demo",',
    '    "repo_url": "https://github.com/acme/storefront",',
    '    "branch": "main",',
    '    "framework": "playwright",',
    '    "auto_pr_enabled": false',
    "  }'",
  ].join('\n'),
  rag: [
    'curl -X POST https://agenticswarm.onrender.com/api/repositories/repo_acme/retrieve \\',
    '  -H "Content-Type: application/json" \\',
    "  -d '{",
    '    "query": "Checkout footer CTA",',
    '    "failed_selector": "#checkout-btn",',
    '    "chunk_types": ["ui_component", "test_spec"],',
    '    "top_k": 6',
    "  }'",
  ].join('\n'),
  heal: [
    'curl -X POST https://agenticswarm.onrender.com/api/test-runs/heal-locator \\',
    '  -H "Content-Type: application/json" \\',
    "  -d '{",
    '    "failed_selector": "#checkout-btn",',
    '    "element_role": "button",',
    '    "accessible_name": "Checkout",',
    '    "target_url": "https://staging.acme.dev/checkout"',
    "  }'",
  ].join('\n'),
};

export const API_ROUTES = {
  health: '/api/health',
  login: '/api/auth/login',
  signup: '/api/auth/signup',
  me: '/api/auth/me',
  projects: '/api/projects',
  testRuns: '/api/test-runs',
  startTestRun: '/api/test-runs/start',
  models: '/api/test-runs/models',
  healLocator: '/api/test-runs/heal-locator',
  stream: (streamId: string) => `/api/test-runs/stream/${encodeURIComponent(streamId)}`,
  streamState: (streamId: string) => `/api/test-runs/stream-state/${encodeURIComponent(streamId)}`,
  stopStream: (streamId: string) => `/api/test-runs/stop/${encodeURIComponent(streamId)}`,
  findings: '/api/findings',
  repositories: '/api/repositories',
  repositoryIndex: (repoId: string) => `/api/repositories/${encodeURIComponent(repoId)}/index`,
  repositoryRetrieve: (repoId: string) => `/api/repositories/${encodeURIComponent(repoId)}/retrieve`,
  repositoryPrPreview: (repoId: string) => `/api/repositories/${encodeURIComponent(repoId)}/pr-preview`,
  repositoryPullRequests: (repoId: string) => `/api/repositories/${encodeURIComponent(repoId)}/pull-requests`,
} as const;

export interface TraceStepItem {
  agent: string;
  action: string;
  url: string;
  http: string;
  cursor: [number, number];
  locator: string;
  net: string;
  dom: string;
  rag: string;
}

export const TRACE_STEPS: TraceStepItem[] = [
  {
    agent: 'PlannerAgent',
    action: 'Map routes & forms',
    url: 'https://staging.acme.dev/checkout',
    http: 'HTTP 200',
    cursor: [170, 88],
    locator: 'page.goto("/checkout")',
    net: 'GET /checkout -> 200 OK',
    dom: '<main id="checkout-root">\n  <button>Checkout</button>\n</main>',
    rag: 'Matched e2e/checkout.spec.ts:15',
  },
  {
    agent: 'PersonaAgent',
    action: 'Hydrate guest buyer',
    url: 'https://staging.acme.dev/checkout',
    http: 'HTTP 200',
    cursor: [210, 124],
    locator: 'persona: guest_shopper',
    net: 'POST /api/session/guest -> 201 Created',
    dom: '<input name="postal_code" value="78701" />',
    rag: 'Matched src/components/CartFooter.tsx:36',
  },
  {
    agent: 'NavigatorAgent',
    action: 'Probe legacy #checkout-btn',
    url: 'https://staging.acme.dev/checkout',
    http: 'HTTP 200',
    cursor: [310, 146],
    locator: 'Selector missing: #checkout-btn',
    net: 'Console WARN: #checkout-btn missing',
    dom: '<!-- candidate button text="Checkout" -->',
    rag: 'Mismatch vs CartFooter.tsx:42',
  },
  {
    agent: 'TriageAgent',
    action: 'Hybrid Code RAG split',
    url: 'https://staging.acme.dev/checkout',
    http: 'HTTP 200',
    cursor: [310, 146],
    locator: 'Category: SELECTOR_DRIFT',
    net: 'POST /api/repositories/repo_acme/retrieve -> 200 OK',
    dom: '<button type="submit">Checkout</button>',
    rag: 'Top chunk: src/components/CartFooter.tsx:42',
  },
  {
    agent: 'HealingAgent',
    action: 'Verify ARIA role locator',
    url: 'https://staging.acme.dev/order-confirmed',
    http: 'HTTP 201',
    cursor: [315, 152],
    locator: 'getByRole("button", { name: "Checkout" })',
    net: 'POST /api/orders -> 201 Created',
    dom: '<h1>Order Confirmed</h1>',
    rag: 'Patched locator verified on live DOM.',
  },
];

export const DEFAULT_MODELS: ModelOption[] = [
  {
    id: 'bedrock:global.amazon.nova-2-lite-v1:0',
    provider: 'bedrock',
    model_name: 'global.amazon.nova-2-lite-v1:0',
    label: 'Amazon Nova 2 Lite • AWS Bedrock Global (Recommended)',
    configured: true,
  },
  {
    id: 'google_genai:gemini-helium',
    provider: 'google_genai',
    model_name: 'gemini-helium',
    label: 'Gemini Helium • Google AI Studio Free (Recommended)',
    configured: true,
  },
  {
    id: 'openrouter:openrouter/free',
    provider: 'openrouter',
    model_name: 'openrouter/free',
    label: 'OpenRouter Free • Auto Free Router',
    configured: true,
  },
  {
    id: 'openai:gpt-4o-mini',
    provider: 'openai',
    model_name: 'gpt-4o-mini',
    label: 'OpenAI • GPT-4o Mini',
    configured: true,
  },
  {
    id: 'deterministic:rule-engine',
    provider: 'deterministic',
    model_name: 'rule-engine',
    label: 'Deterministic Rule Engine (Offline)',
    configured: true,
  },
];

export const INITIAL_SANDBOX_RUNS: SandboxRun[] = [
  {
    id: 'run_84f2',
    url: 'https://staging.acme.dev/checkout',
    status: 'healed',
    personas: 3,
    healed: 1,
    provider: 'google_genai',
  },
  {
    id: 'run_84e9',
    url: 'https://staging.acme.dev/orders',
    status: 'failed',
    personas: 4,
    healed: 0,
    provider: 'openai',
  },
  {
    id: 'run_84d1',
    url: 'https://staging.acme.dev/pricing',
    status: 'passed',
    personas: 2,
    healed: 0,
    provider: 'google_genai',
  },
  {
    id: 'run_84c4',
    url: 'https://staging.acme.dev/auth/login',
    status: 'healed',
    personas: 3,
    healed: 1,
    provider: 'deterministic',
  },
];

export const INITIAL_SANDBOX_FINDINGS: SandboxFinding[] = [
  {
    id: 'find-drift-1',
    title: 'Checkout CTA selector drifted after CartFooter update',
    category: 'SELECTOR_DRIFT',
    severity: 'high',
    status: 'healed',
    nextAgent: 'HealingAgent',
    file: 'src/components/CartFooter.tsx:42',
    verdict:
      'Legacy selector #checkout-btn is missing after design refactor. Semantic button "Checkout" exists and completes the checkout request.',
    beforeLabel: '#checkout-btn missing',
    afterLabel: 'Checkout (ARIA button)',
    delLine: '- await page.locator("#checkout-btn").click();',
    addLine: '+ await page.getByRole("button", { name: "Checkout" }).click();',
  },
  {
    id: 'find-bug-2',
    title: 'POST /api/orders returns HTTP 500 on zero-tax SKU',
    category: 'BACKEND_API_ERROR',
    severity: 'critical',
    status: 'open',
    nextAgent: 'None (Defect)',
    file: 'backend/orders.py:88',
    verdict:
      'Backend raised KeyError inside compute_tax when discount code skips line subtotal. Locator healing intentionally suppressed.',
    beforeLabel: 'POST /api/orders -> 500',
    afterLabel: 'Guard None discount branch',
    delLine: '- total = subtotal * tax_table[region]',
    addLine: '+ total = subtotal * tax_table.get(region, 0.0)',
  },
  {
    id: 'find-overlay-3',
    title: 'Cookie consent banner intercepts Express Checkout click',
    category: 'OVERLAY_BLOCKING',
    severity: 'medium',
    status: 'open',
    nextAgent: 'NavigatorAgent',
    file: 'src/components/CookieBanner.tsx:18',
    verdict:
      'Fixed bottom consent drawer overlays footer CTA on narrow mobile viewports. Overlay dismissal resolves interaction.',
    beforeLabel: 'Click intercepted by #cmp-banner',
    afterLabel: 'Dismiss overlay before CTA',
    delLine: '- await page.getByRole("button", { name: "Checkout" }).click();',
    addLine: '+ await page.locator("[data-cmp-accept]").click();',
  },
  {
    id: 'find-console-4',
    title: 'Unhandled TypeError in AuthCallback hydration hook',
    category: 'CONSOLE_EXCEPTION',
    severity: 'medium',
    status: 'acknowledged',
    nextAgent: 'Engineering Triage',
    file: 'src/app/auth/callback.tsx:31',
    verdict:
      'Client console threw TypeError when expired query state redirected before session hydration completed.',
    beforeLabel: 'TypeError: user.email undefined',
    afterLabel: 'Optional chaining guard',
    delLine: '- const domain = user.email.split("@")[1];',
    addLine: '+ const domain = user?.email?.split("@")[1] ?? "";',
  },
];

export const INITIAL_SANDBOX_REPOS: SandboxRepo[] = [
  {
    id: 'repo_acme',
    repo_url: 'https://github.com/acme/storefront',
    branch: 'main',
    framework: 'playwright',
    auto_pr_enabled: false,
    total_chunks: 218,
    detected_selectors_count: 94,
  },
  {
    id: 'repo_api',
    repo_url: 'https://github.com/acme/orders-api',
    branch: 'main',
    framework: 'playwright',
    auto_pr_enabled: false,
    total_chunks: 142,
    detected_selectors_count: 37,
  },
];

export const INITIAL_OBJECTIVES: string[] = [
  'Verify guest checkout completion',
  'Detect payment 5xx regressions',
  'Validate mobile cookie dismissal',
];
