import { API_ROUTES } from './demo-data';
import type {
  CodeAwareDiagnosis,
  CodeRetrieveRequest,
  CreatePullRequestRequest,
  FindingCategory,
  FindingHealRequest,
  FindingResponse,
  FindingSeverity,
  FindingStatus,
  FindingStatusUpdate,
  HealthResponse,
  MessageResponse,
  ModelsCatalogResponse,
  ProjectCreate,
  ProjectEnvironment,
  ProjectResponse,
  ProjectStatus,
  ProjectUpdate,
  PullRequestPreviewRequest,
  PullRequestPreviewResponse,
  QuickHealRequest,
  QuickHealResponse,
  RepositoryConnectRequest,
  RepositoryDiagnoseRequest,
  RepositoryIndexRequest,
  RepositoryResponse,
  RepositoryUpdateRequest,
  RetrievedCodeChunk,
  SignupResponse,
  StorageUsageResponse,
  StreamStateResponse,
  TestRunCreateRequest,
  TestRunResponse,
  TestRunStartResponse,
  TestRunStatus,
  TokenResponse,
  UserLogin,
  UserResponse,
  UserSignup,
} from './types';

export const API_URL_STORAGE_KEY = 'agentswarm-api-url';
export const TOKEN_STORAGE_KEY = 'agentswarm_token';
export const DEFAULT_PROD_API_URL = 'https://api.shazamalsaif.dev';

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

export function normalizeApiUrl(raw: string): string {
  return raw.trim().replace(/\/+$/, '');
}

export function getStoredApiUrl(): string | null {
  if (typeof window === 'undefined') return null;
  try {
    const saved = window.localStorage.getItem(API_URL_STORAGE_KEY);
    return saved && saved.trim() ? normalizeApiUrl(saved) : null;
  } catch {
    return null;
  }
}

export function setStoredApiUrl(url: string | null): void {
  if (typeof window === 'undefined') return;
  try {
    if (!url || !url.trim()) {
      window.localStorage.removeItem(API_URL_STORAGE_KEY);
    } else {
      window.localStorage.setItem(API_URL_STORAGE_KEY, normalizeApiUrl(url));
    }
  } catch {
    // Ignore storage quota or sandbox errors
  }
}

export function getStoredToken(): string | null {
  if (typeof window === 'undefined') return null;
  try {
    const token = window.localStorage.getItem(TOKEN_STORAGE_KEY);
    return token && token.trim() ? token.trim() : null;
  } catch {
    return null;
  }
}

export function setStoredToken(token: string | null): void {
  if (typeof window === 'undefined') return;
  try {
    if (!token || !token.trim()) {
      window.localStorage.removeItem(TOKEN_STORAGE_KEY);
    } else {
      window.localStorage.setItem(TOKEN_STORAGE_KEY, token.trim());
    }
  } catch {
    // Ignore storage errors
  }
}

export function resolveApiBaseUrl(overrideUrl?: string | null): string {
  if (overrideUrl && overrideUrl.trim()) {
    return normalizeApiUrl(overrideUrl);
  }
  const stored = getStoredApiUrl();
  if (stored) {
    return stored;
  }
  const envUrl = process.env.NEXT_PUBLIC_API_URL;
  if (envUrl && envUrl.trim()) {
    return normalizeApiUrl(envUrl);
  }
  if (typeof window !== 'undefined') {
    const host = window.location?.hostname || '';
    const isLocal = !host || host === 'localhost' || host === '127.0.0.1';
    return isLocal ? 'http://localhost:8000' : DEFAULT_PROD_API_URL;
  }
  return 'http://localhost:8000';
}

interface ValidationErrorItem {
  loc?: Array<string | number>;
  msg?: string;
}

function formatFastApiErrorDetail(payload: unknown, fallbackStatus: number): string {
  if (!payload || typeof payload !== 'object') {
    return typeof payload === 'string' && payload.trim()
      ? payload.trim()
      : `Request failed with HTTP ${fallbackStatus}`;
  }
  const data = payload as { detail?: unknown; message?: unknown };
  const detail = data.detail ?? data.message;
  if (typeof detail === 'string' && detail.trim()) {
    return detail.trim();
  }
  if (Array.isArray(detail)) {
    const formatted = detail
      .map((item) => {
        if (typeof item === 'string') return item;
        if (item && typeof item === 'object') {
          const err = item as ValidationErrorItem;
          const loc = Array.isArray(err.loc) ? err.loc : [];
          const field = loc.length > 0 ? String(loc[loc.length - 1]) : '';
          const rawMsg = typeof err.msg === 'string' ? err.msg.replace('Value error, ', '') : 'Invalid input';
          return field && field !== 'body' ? `${field}: ${rawMsg}` : rawMsg;
        }
        return '';
      })
      .filter(Boolean);
    if (formatted.length > 0) {
      return formatted.join(' • ');
    }
  }
  return `Request failed with HTTP ${fallbackStatus}`;
}

interface CacheEntry {
  expiresAt: number;
  data: unknown;
}

const CACHE_TTL_MS = 25_000;
const GET_TIMEOUT_MS = 6_500;
const MUTATION_TIMEOUT_MS = 30_000;

const getCache = new Map<string, CacheEntry>();
const inFlightGets = new Map<string, Promise<unknown>>();

export function clearApiCache(prefix?: string): void {
  if (!prefix) {
    getCache.clear();
    return;
  }
  for (const key of getCache.keys()) {
    if (key.includes(prefix)) {
      getCache.delete(key);
    }
  }
}

interface RequestOptions extends RequestInit {
  timeoutMs?: number;
  cacheTtlMs?: number;
  skipCache?: boolean;
}

async function requestJson<T>(
  path: string,
  init: RequestOptions = {},
  baseUrlOverride?: string | null,
): Promise<T> {
  const baseUrl = resolveApiBaseUrl(baseUrlOverride);
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  const url = `${baseUrl}${normalizedPath}`;
  const method = (init.method || 'GET').toUpperCase();
  const isGet = method === 'GET';
  const ttl = init.cacheTtlMs ?? (isGet ? CACHE_TTL_MS : 0);
  const cacheKey = `${baseUrl}:${normalizedPath}`;

  if (isGet && !init.skipCache && ttl > 0) {
    const cached = getCache.get(cacheKey);
    if (cached && cached.expiresAt > Date.now()) {
      return cached.data as T;
    }
    const existingFlight = inFlightGets.get(cacheKey);
    if (existingFlight) {
      return existingFlight as Promise<T>;
    }
  }

  const headers = new Headers(init.headers);

  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  if (!headers.has('Authorization')) {
    const token = getStoredToken();
    if (token) {
      headers.set('Authorization', `Bearer ${token}`);
    }
  }

  const execute = async (): Promise<T> => {
    const timeoutMs = init.timeoutMs ?? (isGet ? GET_TIMEOUT_MS : MUTATION_TIMEOUT_MS);
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    const timeoutId =
      controller && timeoutMs > 0
        ? globalThis.setTimeout(() => controller.abort(), timeoutMs)
        : null;

    let response: Response;
    try {
      response = await fetch(url, {
        ...init,
        headers,
        signal: init.signal ?? controller?.signal,
      });
    } catch (err) {
      if (timeoutId !== null) globalThis.clearTimeout(timeoutId);
      const isAbort = err instanceof Error && err.name === 'AbortError';
      const msg = isAbort
        ? `Timed out after ${timeoutMs}ms`
        : err instanceof Error
          ? err.message
          : 'Network error';
      throw new ApiError(0, `Unable to reach FastAPI backend at ${baseUrl} (${msg})`);
    } finally {
      if (timeoutId !== null) globalThis.clearTimeout(timeoutId);
    }

    const contentType = response.headers.get('content-type') || '';
    let parsed: unknown = null;
    if (contentType.includes('application/json')) {
      parsed = await response.json().catch(() => null);
    } else {
      const text = await response.text().catch(() => '');
      parsed = text || null;
    }

    if (!response.ok) {
      if (
        response.status === 401 &&
        typeof window !== 'undefined' &&
        !normalizedPath.startsWith('/api/auth/login') &&
        !normalizedPath.startsWith('/api/auth/signup')
      ) {
        window.dispatchEvent(new CustomEvent('agentswarm:unauthorized'));
      }
      throw new ApiError(response.status, formatFastApiErrorDetail(parsed, response.status));
    }

    if (isGet && ttl > 0) {
      getCache.set(cacheKey, { expiresAt: Date.now() + ttl, data: parsed });
    }
    return parsed as T;
  };

  if (isGet && !init.skipCache && ttl > 0) {
    const flight = execute().finally(() => {
      inFlightGets.delete(cacheKey);
    });
    inFlightGets.set(cacheKey, flight);
    return flight;
  }

  return execute();
}

function buildQuery(params: Record<string, string | boolean | undefined | null>): string {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') {
      qs.set(key, String(value));
    }
  }
  const str = qs.toString();
  return str ? `?${str}` : '';
}

/* ---------------- Health & Auth ---------------- */

export function getHealth(baseUrlOverride?: string | null): Promise<HealthResponse> {
  return requestJson<HealthResponse>(
    API_ROUTES.health,
    { method: 'GET', skipCache: true, cacheTtlMs: 0 },
    baseUrlOverride,
  );
}

export function login(payload: UserLogin, baseUrlOverride?: string | null): Promise<TokenResponse> {
  return requestJson<TokenResponse>(
    API_ROUTES.login,
    { method: 'POST', body: JSON.stringify(payload) },
    baseUrlOverride,
  );
}

export function signup(payload: UserSignup, baseUrlOverride?: string | null): Promise<SignupResponse> {
  return requestJson<SignupResponse>(
    API_ROUTES.signup,
    { method: 'POST', body: JSON.stringify(payload) },
    baseUrlOverride,
  );
}

export function verifyEmail(token: string, baseUrlOverride?: string | null): Promise<TokenResponse> {
  return requestJson<TokenResponse>(
    API_ROUTES.verifyEmail,
    { method: 'POST', body: JSON.stringify({ token }) },
    baseUrlOverride,
  );
}

export function resendVerification(email: string, baseUrlOverride?: string | null): Promise<MessageResponse> {
  return requestJson<MessageResponse>(
    API_ROUTES.resendVerification,
    { method: 'POST', body: JSON.stringify({ email }) },
    baseUrlOverride,
  );
}

export function forgotPassword(email: string, baseUrlOverride?: string | null): Promise<MessageResponse> {
  return requestJson<MessageResponse>(
    API_ROUTES.forgotPassword,
    { method: 'POST', body: JSON.stringify({ email }) },
    baseUrlOverride,
  );
}

export function resetPassword(
  token: string,
  newPassword: string,
  baseUrlOverride?: string | null,
): Promise<MessageResponse> {
  return requestJson<MessageResponse>(
    API_ROUTES.resetPassword,
    { method: 'POST', body: JSON.stringify({ token, new_password: newPassword }) },
    baseUrlOverride,
  );
}

export function getMe(baseUrlOverride?: string | null): Promise<UserResponse> {
  return requestJson<UserResponse>(API_ROUTES.me, { method: 'GET' }, baseUrlOverride);
}

/* ---------------- Projects ---------------- */

export function listProjects(
  params?: { environment?: ProjectEnvironment; status?: ProjectStatus },
  baseUrlOverride?: string | null,
): Promise<ProjectResponse[]> {
  const query = buildQuery({
    environment: params?.environment,
    status: params?.status,
  });
  return requestJson<ProjectResponse[]>(`${API_ROUTES.projects}${query}`, { method: 'GET' }, baseUrlOverride);
}

export function createProject(
  payload: ProjectCreate,
  baseUrlOverride?: string | null,
): Promise<ProjectResponse> {
  return requestJson<ProjectResponse>(
    API_ROUTES.projects,
    { method: 'POST', body: JSON.stringify(payload) },
    baseUrlOverride,
  );
}

export function updateProject(
  projectId: string,
  payload: ProjectUpdate,
  baseUrlOverride?: string | null,
): Promise<ProjectResponse> {
  return requestJson<ProjectResponse>(
    `${API_ROUTES.projects}/${encodeURIComponent(projectId)}`,
    { method: 'PATCH', body: JSON.stringify(payload) },
    baseUrlOverride,
  );
}

export function deleteProject(
  projectId: string,
  baseUrlOverride?: string | null,
): Promise<{ deleted: boolean; project_id: string }> {
  return requestJson<{ deleted: boolean; project_id: string }>(
    `${API_ROUTES.projects}/${encodeURIComponent(projectId)}`,
    { method: 'DELETE' },
    baseUrlOverride,
  );
}

/* ---------------- Test Runs, Models & Locator Healing ---------------- */

export function listTestRuns(
  params?: { project_id?: string; status?: TestRunStatus; skipCache?: boolean },
  baseUrlOverride?: string | null,
): Promise<TestRunResponse[]> {
  const query = buildQuery({
    project_id: params?.project_id,
    status: params?.status,
  });
  return requestJson<TestRunResponse[]>(
    `${API_ROUTES.testRuns}${query}`,
    { method: 'GET', skipCache: params?.skipCache },
    baseUrlOverride,
  );
}

export function getTestRun(runId: string, baseUrlOverride?: string | null): Promise<TestRunResponse> {
  return requestJson<TestRunResponse>(
    `${API_ROUTES.testRuns}/${encodeURIComponent(runId)}`,
    { method: 'GET' },
    baseUrlOverride,
  );
}

export function startTestRun(
  payload: TestRunCreateRequest,
  baseUrlOverride?: string | null,
): Promise<TestRunStartResponse> {
  clearApiCache(API_ROUTES.testRuns);
  clearApiCache(API_ROUTES.findings);
  return requestJson<TestRunStartResponse>(
    API_ROUTES.startTestRun,
    { method: 'POST', body: JSON.stringify(payload) },
    baseUrlOverride,
  );
}

export function createTestRun(
  payload: TestRunCreateRequest,
  baseUrlOverride?: string | null,
): Promise<TestRunResponse> {
  clearApiCache(API_ROUTES.testRuns);
  clearApiCache(API_ROUTES.findings);
  return requestJson<TestRunResponse>(
    API_ROUTES.testRuns,
    { method: 'POST', body: JSON.stringify(payload), timeoutMs: 180_000 },
    baseUrlOverride,
  );
}

export function rerunTestRun(runId: string, baseUrlOverride?: string | null): Promise<TestRunResponse> {
  clearApiCache(API_ROUTES.testRuns);
  clearApiCache(API_ROUTES.findings);
  return requestJson<TestRunResponse>(
    `${API_ROUTES.testRuns}/${encodeURIComponent(runId)}/rerun`,
    { method: 'POST', timeoutMs: 180_000 },
    baseUrlOverride,
  );
}

export function deleteTestRun(
  runId: string,
  baseUrlOverride?: string | null,
): Promise<{ deleted: boolean; test_run_id: string }> {
  clearApiCache(API_ROUTES.testRuns);
  return requestJson<{ deleted: boolean; test_run_id: string }>(
    `${API_ROUTES.testRuns}/${encodeURIComponent(runId)}`,
    { method: 'DELETE' },
    baseUrlOverride,
  );
}

export function getAvailableModels(baseUrlOverride?: string | null): Promise<ModelsCatalogResponse> {
  return requestJson<ModelsCatalogResponse>(API_ROUTES.models, { method: 'GET' }, baseUrlOverride);
}

export function healLocator(
  payload: QuickHealRequest,
  baseUrlOverride?: string | null,
): Promise<QuickHealResponse> {
  return requestJson<QuickHealResponse>(
    API_ROUTES.healLocator,
    { method: 'POST', body: JSON.stringify(payload) },
    baseUrlOverride,
  );
}

export function getStreamState(
  streamId: string,
  baseUrlOverride?: string | null,
): Promise<StreamStateResponse> {
  return requestJson<StreamStateResponse>(
    API_ROUTES.streamState(streamId),
    { method: 'GET' },
    baseUrlOverride,
  );
}

export function stopTestRunStream(
  streamId: string,
  baseUrlOverride?: string | null,
): Promise<{ stream_id: string; stop_requested: boolean }> {
  return requestJson<{ stream_id: string; stop_requested: boolean }>(
    API_ROUTES.stopStream(streamId),
    { method: 'POST', skipCache: true, cacheTtlMs: 0 },
    baseUrlOverride,
  );
}

function appendAuthTokenParam(url: string): string {
  const token = getStoredToken();
  if (!token) return url;
  const sep = url.includes('?') ? '&' : '?';
  if (url.includes('token=')) return url;
  return `${url}${sep}token=${encodeURIComponent(token)}`;
}

export function getTestRunStreamUrl(streamId: string, baseUrlOverride?: string | null): string {
  const base = `${resolveApiBaseUrl(baseUrlOverride)}${API_ROUTES.stream(streamId)}`;
  return appendAuthTokenParam(base);
}

export function resolveMediaUrl(path: string, baseUrlOverride?: string | null): string {
  if (!path) return path;
  const full = /^https?:\/\//i.test(path)
    ? path
    : `${resolveApiBaseUrl(baseUrlOverride)}${path.startsWith('/') ? path : `/${path}`}`;
  if (full.includes('/api/test-runs/videos/') || full.includes('/api/test-runs/stream/')) {
    return appendAuthTokenParam(full);
  }
  return full;
}

/* ---------------- Findings ---------------- */

export function listFindings(
  params?: {
    test_run_id?: string;
    project_id?: string;
    severity?: FindingSeverity;
    category?: FindingCategory;
    status?: FindingStatus;
    needs_healing?: boolean;
    skipCache?: boolean;
  },
  baseUrlOverride?: string | null,
): Promise<FindingResponse[]> {
  const query = buildQuery({
    test_run_id: params?.test_run_id,
    project_id: params?.project_id,
    severity: params?.severity,
    category: params?.category,
    status: params?.status,
    needs_healing: params?.needs_healing,
  });
  return requestJson<FindingResponse[]>(
    `${API_ROUTES.findings}${query}`,
    { method: 'GET', skipCache: params?.skipCache },
    baseUrlOverride,
  );
}

export function getFinding(findingId: string, baseUrlOverride?: string | null): Promise<FindingResponse> {
  return requestJson<FindingResponse>(
    `${API_ROUTES.findings}/${encodeURIComponent(findingId)}`,
    { method: 'GET' },
    baseUrlOverride,
  );
}

export function updateFindingStatus(
  findingId: string,
  payload: FindingStatusUpdate,
  baseUrlOverride?: string | null,
): Promise<FindingResponse> {
  clearApiCache(API_ROUTES.findings);
  return requestJson<FindingResponse>(
    `${API_ROUTES.findings}/${encodeURIComponent(findingId)}`,
    { method: 'PATCH', body: JSON.stringify(payload) },
    baseUrlOverride,
  );
}

export function healFinding(
  findingId: string,
  payload?: FindingHealRequest,
  baseUrlOverride?: string | null,
): Promise<FindingResponse> {
  clearApiCache(API_ROUTES.findings);
  return requestJson<FindingResponse>(
    `${API_ROUTES.findings}/${encodeURIComponent(findingId)}/heal`,
    { method: 'POST', body: JSON.stringify(payload ?? {}) },
    baseUrlOverride,
  );
}

export function deleteFinding(
  findingId: string,
  baseUrlOverride?: string | null,
): Promise<{ deleted: boolean; finding_id: string }> {
  clearApiCache(API_ROUTES.findings);
  return requestJson<{ deleted: boolean; finding_id: string }>(
    `${API_ROUTES.findings}/${encodeURIComponent(findingId)}`,
    { method: 'DELETE' },
    baseUrlOverride,
  );
}

/* ---------------- Repositories & Hybrid RAG ---------------- */

export function listRepositories(
  projectId?: string,
  baseUrlOverride?: string | null,
): Promise<RepositoryResponse[]> {
  const query = buildQuery({ project_id: projectId });
  return requestJson<RepositoryResponse[]>(`${API_ROUTES.repositories}${query}`, { method: 'GET' }, baseUrlOverride);
}

export function connectRepository(
  payload: RepositoryConnectRequest,
  baseUrlOverride?: string | null,
): Promise<RepositoryResponse> {
  clearApiCache(API_ROUTES.repositories);
  return requestJson<RepositoryResponse>(
    API_ROUTES.repositories,
    { method: 'POST', body: JSON.stringify(payload) },
    baseUrlOverride,
  );
}

export function updateRepository(
  repoId: string,
  payload: RepositoryUpdateRequest,
  baseUrlOverride?: string | null,
): Promise<RepositoryResponse> {
  clearApiCache(API_ROUTES.repositories);
  return requestJson<RepositoryResponse>(
    `${API_ROUTES.repositories}/${encodeURIComponent(repoId)}`,
    { method: 'PATCH', body: JSON.stringify(payload) },
    baseUrlOverride,
  );
}

export function disconnectRepository(
  repoId: string,
  baseUrlOverride?: string | null,
): Promise<{ deleted: boolean; repository_id: string }> {
  clearApiCache(API_ROUTES.repositories);
  return requestJson<{ deleted: boolean; repository_id: string }>(
    `${API_ROUTES.repositories}/${encodeURIComponent(repoId)}`,
    { method: 'DELETE' },
    baseUrlOverride,
  );
}

export function indexRepository(
  repoId: string,
  payload?: RepositoryIndexRequest,
  baseUrlOverride?: string | null,
): Promise<RepositoryResponse> {
  clearApiCache(API_ROUTES.repositories);
  return requestJson<RepositoryResponse>(
    API_ROUTES.repositoryIndex(repoId),
    { method: 'POST', body: JSON.stringify(payload ?? {}) },
    baseUrlOverride,
  );
}

export function retrieveRepositoryCode(
  repoId: string,
  payload: CodeRetrieveRequest,
  baseUrlOverride?: string | null,
): Promise<RetrievedCodeChunk[]> {
  return requestJson<RetrievedCodeChunk[]>(
    API_ROUTES.repositoryRetrieve(repoId),
    { method: 'POST', body: JSON.stringify(payload) },
    baseUrlOverride,
  );
}

export function diagnoseRepository(
  repoId: string,
  payload: RepositoryDiagnoseRequest,
  baseUrlOverride?: string | null,
): Promise<CodeAwareDiagnosis> {
  return requestJson<CodeAwareDiagnosis>(
    API_ROUTES.repositoryDiagnose(repoId),
    { method: 'POST', body: JSON.stringify(payload) },
    baseUrlOverride,
  );
}

export function generatePrPreview(
  repoId: string,
  payload: PullRequestPreviewRequest,
  baseUrlOverride?: string | null,
): Promise<PullRequestPreviewResponse> {
  return requestJson<PullRequestPreviewResponse>(
    API_ROUTES.repositoryPrPreview(repoId),
    { method: 'POST', body: JSON.stringify(payload) },
    baseUrlOverride,
  );
}

export function createPullRequest(
  repoId: string,
  payload: CreatePullRequestRequest,
  baseUrlOverride?: string | null,
): Promise<Record<string, unknown>> {
  return requestJson<Record<string, unknown>>(
    API_ROUTES.repositoryPullRequests(repoId),
    { method: 'POST', body: JSON.stringify(payload) },
    baseUrlOverride,
  );
}

/* ---------------- Storage & Media Cleanup ---------------- */

export function getStorageUsage(baseUrlOverride?: string | null): Promise<StorageUsageResponse> {
  return requestJson<StorageUsageResponse>(
    API_ROUTES.storageUsage,
    { method: 'GET', skipCache: true, cacheTtlMs: 0 },
    baseUrlOverride,
  );
}

export function purgeAllMedia(
  baseUrlOverride?: string | null,
): Promise<{
  runs_cleaned: number;
  findings_cleaned: number;
  screenshots_removed: number;
  videos_removed: number;
  usage: StorageUsageResponse;
}> {
  clearApiCache(API_ROUTES.testRuns);
  clearApiCache(API_ROUTES.findings);
  return requestJson(API_ROUTES.storageMedia, { method: 'DELETE' }, baseUrlOverride);
}

export function deleteAllHistory(
  baseUrlOverride?: string | null,
): Promise<{
  runs_deleted: number;
  findings_deleted: number;
  videos_removed: number;
  usage: StorageUsageResponse;
}> {
  clearApiCache(API_ROUTES.testRuns);
  clearApiCache(API_ROUTES.findings);
  return requestJson(API_ROUTES.storageHistory, { method: 'DELETE' }, baseUrlOverride);
}

export function deleteRunMedia(
  runId: string,
  baseUrlOverride?: string | null,
): Promise<{
  test_run_id: string;
  runs_cleaned: number;
  screenshots_removed: number;
  videos_removed: number;
}> {
  clearApiCache(API_ROUTES.testRuns);
  return requestJson(API_ROUTES.testRunMedia(runId), { method: 'DELETE' }, baseUrlOverride);
}

export function deleteFindingMedia(
  findingId: string,
  baseUrlOverride?: string | null,
): Promise<{
  finding_id: string;
  findings_cleaned: number;
  screenshots_removed: number;
}> {
  clearApiCache(API_ROUTES.findings);
  return requestJson(API_ROUTES.findingMedia(findingId), { method: 'DELETE' }, baseUrlOverride);
}
