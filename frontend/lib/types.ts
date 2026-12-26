export type ThemeMode = 'light' | 'dark';
export type MotionMode = 'running' | 'paused';

export interface UserLogin {
  email: string;
  password: string;
}

export interface UserSignup {
  email: string;
  password: string;
  full_name?: string | null;
}

export interface UserResponse {
  id: number;
  email: string;
  full_name?: string | null;
  is_active: boolean;
  email_verified?: boolean;
  created_at?: string | null;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  user: UserResponse;
}

export interface SignupResponse {
  message: string;
  email: string;
  requires_verification: boolean;
  access_token?: string | null;
  token_type?: string;
  user?: UserResponse | null;
}

export interface MessageResponse {
  message: string;
}

export interface HealthResponse {
  status: string;
  database: string;
  version: string;
}

export type ProjectEnvironment = 'staging' | 'preview' | 'local' | 'production';
export type TestFramework = 'playwright' | 'cypress' | 'selenium';
export type ProjectStatus = 'active' | 'paused' | 'archived';

export interface ProjectCreate {
  name: string;
  target_url: string;
  description?: string | null;
  environment?: ProjectEnvironment;
  default_framework?: TestFramework;
}

export interface ProjectUpdate {
  name?: string | null;
  target_url?: string | null;
  description?: string | null;
  environment?: ProjectEnvironment | null;
  default_framework?: TestFramework | null;
  status?: ProjectStatus | null;
}

export interface ProjectResponse {
  id: string;
  name: string;
  target_url: string;
  description?: string | null;
  environment: ProjectEnvironment;
  default_framework: TestFramework;
  status: ProjectStatus;
  created_at: string;
  updated_at: string;
}

export type TestRunStatus = 'passed' | 'healed' | 'failed';

export interface TestRunCreateRequest {
  project_id?: string | null;
  repo_id?: string | null;
  target_url?: string | null;
  dom_summary?: string | null;
  dom_snapshot?: string | null;
  objectives?: string[];
  persona_count?: number;
  max_turns?: number;
  max_duration_seconds?: number;
  raw_failures?: Record<string, unknown>[];
  provider?: string | null;
  model_name?: string | null;
  use_live_browser?: boolean;
  record_traces?: boolean;
  stream_id?: string | null;
}

export interface TaskStepSummary {
  step_number: number;
  action_type: string;
  description: string;
  selector?: string;
  status: string;
  duration_ms?: number;
  current_url?: string;
  error_message?: string | null;
}

export interface TaskResultSummary {
  id: string;
  title: string;
  status: string;
  result_note?: string;
  steps_passed: number;
  steps_failed: number;
  steps: TaskStepSummary[];
}

export interface StepsSummary {
  total_steps: number;
  passed_steps: number;
  failed_steps: number;
  skipped_steps?: number;
}

export interface CoverageSummary {
  total_tested: number;
  total_discovered: number;
  untested_samples?: string[];
  exhausted_count?: number;
  recheck_count?: number;
  permanently_failed_count?: number;
  visited_urls?: string[];
}

export interface TestRunResponse {
  id: string;
  project_id?: string | null;
  target_url: string;
  status: TestRunStatus;
  provider?: string | null;
  model_name?: string | null;
  scenarios_count: number;
  personas_count: number;
  failures_count: number;
  healed_count: number;
  finding_ids: string[];
  test_plan: Record<string, unknown>;
  personas: Record<string, unknown>;
  navigation_results: Record<string, unknown>[];
  trace_artifacts: Record<string, unknown>[];
  video_urls: string[];
  triage_report: Record<string, unknown>;
  healing_report?: Record<string, unknown> | null;
  has_media?: boolean;
  executive_summary?: string;
  coverage_summary?: CoverageSummary;
  steps_summary?: StepsSummary;
  task_results?: TaskResultSummary[];
  config_snapshot: Record<string, unknown>;
  created_at: string;
}

export interface TestRunStartResponse {
  stream_id: string;
  status: 'running';
  target_url: string;
  provider: string;
  model_name: string;
}

export interface QuickHealRequest {
  failed_selector: string;
  action_description?: string | null;
  element_role?: string | null;
  accessible_name?: string | null;
  element_text?: string | null;
  dom_excerpt?: string | null;
  target_url?: string;
  error_message?: string | null;
  provider?: string | null;
  model_name?: string | null;
}

export interface FrameworkPatch {
  framework: TestFramework;
  healed_selector: string;
  code_snippet: string;
  explanation: string;
}

export interface QuickHealResponse {
  failure_id: string;
  failed_selector: string;
  primary_healed_locator: string;
  locator_strategy: string;
  confidence: number;
  rationale: string;
  playwright: FrameworkPatch;
  cypress: FrameworkPatch;
  selenium: FrameworkPatch;
  target_test_file?: string | null;
  suspected_source_file?: string | null;
}

export interface ModelOption {
  id: string;
  provider: string;
  model_name: string;
  label: string;
  configured?: boolean;
}

export interface ModelsCatalogResponse {
  default_provider: string;
  default_model: string;
  configured_providers: Record<string, boolean>;
  models: ModelOption[];
}

export type FindingCategory =
  | 'NAVIGATION_MISSING'
  | 'OVERLAY_BLOCKING'
  | 'SELECTOR_DRIFT'
  | 'BACKEND_API_ERROR'
  | 'NETWORK_TIMEOUT'
  | 'ASSERTION_FAILURE'
  | 'CONSOLE_EXCEPTION';

export type FindingSeverity = 'critical' | 'high' | 'medium' | 'low';
export type FindingStatus = 'open' | 'healed' | 'acknowledged' | 'ignored' | 'resolved';

export interface FindingResponse {
  id: string;
  project_id?: string | null;
  repo_id?: string | null;
  test_run_id?: string | null;
  scenario_id?: string | null;
  scenario_title?: string | null;
  step_number?: number | null;
  target_url: string;
  error_message: string;
  failed_selector?: string | null;
  http_status?: number | null;
  category: FindingCategory;
  severity: FindingSeverity;
  confidence: number;
  root_cause_summary: string;
  verdict: string;
  needs_healing: boolean;
  recommended_next_agent: string;
  evidence_highlights: string[];
  target_test_file?: string | null;
  suspected_source_file?: string | null;
  code_root_cause?: string | null;
  console_errors: string[];
  network_failures: string[];
  dom_excerpt?: string | null;
  screenshot_b64?: string | null;
  has_screenshot?: boolean;
  blocking_overlay?: string | null;
  action_description?: string | null;
  healing_patch?: Record<string, unknown> | null;
  status: FindingStatus;
  resolution_notes?: string | null;
  created_at: string;
  updated_at: string;
}

export interface FindingHealRequest {
  failed_selector?: string | null;
  dom_excerpt?: string | null;
  element_role?: string | null;
  accessible_name?: string | null;
  element_text?: string | null;
  repo_id?: string | null;
}

export interface FindingStatusUpdate {
  status: FindingStatus;
  resolution_notes?: string | null;
}

export interface RepositoryIndexSummary {
  indexed: boolean;
  last_indexed_at?: string | null;
  test_files_count: number;
  total_chunks: number;
  indexed_files: string[];
  detected_selectors: string[];
  detected_selectors_count: number;
  graph_nodes_count?: number;
  graph_edges_count?: number;
  storage_backend: string;
  index_notes: string;
}

export interface RepositoryResponse {
  id: string;
  project_id?: string | null;
  repo_url: string;
  branch: string;
  framework: TestFramework;
  test_directory: string;
  auto_pr_enabled: boolean;
  index_summary: RepositoryIndexSummary;
  created_at: string;
  updated_at: string;
}

export interface RepositoryConnectRequest {
  project_id?: string | null;
  repo_url: string;
  branch?: string;
  framework?: TestFramework;
  test_directory?: string;
  auto_pr_enabled?: boolean;
}

export interface RepositoryUpdateRequest {
  branch?: string;
  framework?: TestFramework;
  test_directory?: string;
  auto_pr_enabled?: boolean;
}

export interface SourceFileInput {
  file_path: string;
  content: string;
}

export interface RepositoryIndexRequest {
  inline_files?: SourceFileInput[] | null;
  test_files?: string[] | null;
  selectors_hint?: string[] | null;
  max_files?: number;
}

export type ChunkType = 'test_spec' | 'ui_component' | 'api_route' | 'source';

export interface RetrievedCodeChunk {
  chunk_id: string;
  file_path: string;
  language: string;
  chunk_type: ChunkType;
  start_line: number;
  end_line: number;
  score: number;
  vector_score: number;
  lexical_score: number;
  graph_score?: number;
  graph_hops?: number | null;
  graph_path?: string[];
  matched_terms: string[];
  selectors: string[];
  symbols: string[];
  snippet: string;
}

export interface CodeRetrieveRequest {
  query?: string;
  failed_selector?: string | null;
  target_url?: string | null;
  action_description?: string | null;
  error_message?: string | null;
  chunk_types?: ChunkType[] | null;
  top_k?: number;
  use_graph_expansion?: boolean;
  max_graph_hops?: number;
}

export interface RepositoryDiagnoseRequest {
  failure_id?: string | null;
  failed_selector?: string | null;
  target_url?: string | null;
  action_description?: string | null;
  error_message?: string;
  http_status?: number | null;
  top_k?: number;
}

export interface CodeAwareDiagnosis {
  failure_id: string;
  repo_id: string;
  target_test_file?: string | null;
  test_file_path?: string | null;
  test_line_number?: number | null;
  suspected_source_file?: string | null;
  inferred_aria_role?: string | null;
  inferred_accessible_name?: string | null;
  code_root_cause: string;
  recommended_fix: string;
  graph_hops_used?: number;
  graph_trace?: string[];
  retrieved_chunks: RetrievedCodeChunk[];
}

export interface PullRequestPreviewRequest {
  file_path?: string | null;
  failed_selector: string;
  healed_selector?: string | null;
  action_description?: string | null;
  dom_excerpt?: string | null;
  provider?: string | null;
  model_name?: string | null;
}

export interface PullRequestPreviewResponse {
  repository_id: string;
  repo_url: string;
  base_branch: string;
  proposed_branch: string;
  pr_title: string;
  pr_body: string;
  file_path: string;
  line_number?: number | null;
  suspected_source_file?: string | null;
  code_root_cause?: string | null;
  framework: TestFramework;
  failed_selector: string;
  healed_selector: string;
  unified_diff: string;
  requires_human_approval: boolean;
}

export interface CreatePullRequestRequest extends PullRequestPreviewRequest {
  human_approved: boolean;
}

export interface StreamStateResponse {
  stream_id: string;
  run_id?: string | null;
  status: string;
  current_stage: string;
  stage_index: number;
  stage_message: string;
  frames: Record<string, unknown>[];
  logs: Array<
    | string
    | {
        index?: number;
        agent?: string;
        message?: string;
        status?: string;
        timestamp?: string;
      }
  >;
  partial_results: Record<string, unknown>;
  video_urls: string[];
}

export interface StorageUsageResponse {
  runs_count: number;
  findings_count: number;
  repositories_count: number;
  screenshots_count: number;
  videos_count: number;
  estimated_media_bytes: number;
  estimated_total_bytes: number;
  media_ttl_hours: number;
  ram_cached_runs: number;
  ram_cached_findings: number;
}

export interface ToastItem {
  id: string;
  message: string;
}
