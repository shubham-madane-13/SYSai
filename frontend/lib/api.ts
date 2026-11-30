// lib/api.ts – Typed fetch wrappers for SYSTEMOS backend

import type {
  ApplicationsResponse,
  AppSettings,
  CurrentMetricsResponse,
  DiagnosisEvent,
  EventsResponse,
  HealthResponse,
  MetricHistoryResponse,
  ProcessHistoryResponse,
  ProcessListResponse,
  ProcessAnalyzerResponse,
  ProcessRecommendationsResponse,
  SingleProcessAnalysisResponse,
  // Phase 4 (ML / AI Insights)
  AdaptiveThresholdRow,
  ApplicationRecommendation,
  ApplicationRecommendationsResponse,
  ClosureOutcome,
  FeedbackResponse,
  HealthScoreResponse,
  MlAnomaliesResponse,
  MlModelMetadata,
  MlOverview,
  MlPredictionsResponse,
  MlSettings,
  MlStatus,
  OptimizationStatistics,
  RecommendationDecision,
  SimulationResult,
  SimulationScenario,
  ThresholdProposal,
  ThresholdsResponse,
  TrainingStatus,
} from "@/types";

const BASE = process.env.NEXT_PUBLIC_API_URL?.replace(/\/+$/, "") || "/api";

let healthRequest: Promise<HealthResponse> | null = null;
let cachedHealth: HealthResponse | null = null;
let cachedHealthAt = 0;

async function apiFetch<T>(path: string, options?: RequestInit, timeoutMs = 10000): Promise<T> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  const abortFromCaller = () => controller.abort();
  options?.signal?.addEventListener("abort", abortFromCaller, { once: true });
  try {
    const res = await fetch(`${BASE}${path}`, {
      ...options,
      signal: controller.signal,
      headers: { "Content-Type": "application/json", ...options?.headers },
    });
    if (!res.ok) {
      throw new Error(`API ${path} → ${res.status} ${res.statusText}`);
    }
    return res.json() as Promise<T>;
  } catch (error: unknown) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new Error(`API ${path} timed out after ${timeoutMs / 1000} seconds or was cancelled`);
    }
    throw error;
  } finally {
    clearTimeout(timeout);
    options?.signal?.removeEventListener("abort", abortFromCaller);
  }
}

function getHealth(): Promise<HealthResponse> {
  if (cachedHealth && Date.now() - cachedHealthAt < 2000) {
    return Promise.resolve(cachedHealth);
  }
  if (healthRequest) return healthRequest;

  healthRequest = apiFetch<HealthResponse>("/health")
    .then((health) => {
      cachedHealth = health;
      cachedHealthAt = Date.now();
      return health;
    })
    .finally(() => {
      healthRequest = null;
    });
  return healthRequest;
}

// ── Metrics ──────────────────────────────────────────────────────────────────
export const api = {
  getCurrentMetrics: () =>
    apiFetch<CurrentMetricsResponse>("/metrics/current"),

  getMetricHistory: (metric: string, start?: number, end?: number, limit = 500) => {
    const params = new URLSearchParams({ metric, limit: String(limit) });
    if (start) params.set("start", String(start));
    if (end)   params.set("end",   String(end));
    return apiFetch<MetricHistoryResponse>(`/metrics/history?${params}`);
  },

  getMetricStats: (metric: string) =>
    apiFetch<Record<string, unknown>>(`/metrics/stats/${metric}`),

  // ── Processes ──────────────────────────────────────────────────────────────
  getProcesses: (sortBy = "cpu_percent") =>
    apiFetch<ProcessListResponse>(`/processes?sort_by=${sortBy}`),

  getProcessHistory: (pid: number, start?: number, end?: number) => {
    const params = new URLSearchParams({ limit: "200" });
    if (start) params.set("start", String(start));
    if (end)   params.set("end",   String(end));
    return apiFetch<ProcessHistoryResponse>(`/processes/${pid}/history?${params}`);
  },

  getProcessAnalyzer: (options?: {
    sortBy?: string;
    limit?: number;
    category?: string;
    safety?: string;
    search?: string;
  }) => {
    const params = new URLSearchParams();
    if (options?.sortBy) params.set("sort_by", options.sortBy);
    if (options?.limit) params.set("limit", String(options.limit));
    if (options?.category) params.set("category", options.category);
    if (options?.safety) params.set("safety", options.safety);
    if (options?.search) params.set("search", options.search);
    const qs = params.toString();
    return apiFetch<ProcessAnalyzerResponse>(
      `/processes/analyzer${qs ? `?${qs}` : ""}`,
      undefined,
      60000,
    );
  },

  getProcessRecommendations: (limit = 20) =>
    apiFetch<ProcessRecommendationsResponse>(
      `/processes/recommendations?limit=${limit}`,
      undefined,
      60000,
    ),

  getProcessCategories: () =>
    apiFetch<Record<string, unknown>>("/processes/categories"),

  getSingleProcessAnalysis: (pid: number) =>
    apiFetch<SingleProcessAnalysisResponse>(`/processes/${pid}/analysis`),

  getApplications: (options?: {
    sortBy?: string;
    limit?: number;
    role?: string;
    search?: string;
    includeSystem?: boolean;
    nocache?: boolean;
  }) => {
    const params = new URLSearchParams();
    if (options?.sortBy) params.set("sort_by", options.sortBy);
    if (options?.limit) params.set("limit", String(options.limit));
    if (options?.role) params.set("role", options.role);
    if (options?.search) params.set("search", options.search);
    if (options?.includeSystem === false) params.set("include_system", "false");
    if (options?.nocache) params.set("nocache", "true");
    const qs = params.toString();
    return apiFetch<ApplicationsResponse>(`/applications${qs ? `?${qs}` : ""}`);
  },

  triggerCollection: () =>
    apiFetch<{ ok: boolean; timestamp: number; process_count: number }>(
      "/health/collect",
      { method: "POST" },
      60000,
    ),

  // ── Events ─────────────────────────────────────────────────────────────────
  getEvents: (options?: { status?: string; liveOnly?: boolean; includeApplications?: boolean }) => {
    const params = new URLSearchParams();
    if (options?.status) params.set("status", options.status);
    if (options?.liveOnly) params.set("live_only", "true");
    if (options?.includeApplications) params.set("include_applications", "true");
    const qs = params.toString();
    return apiFetch<EventsResponse>(`/events${qs ? `?${qs}` : ""}`);
  },

  getEvent: (id: number) =>
    apiFetch<DiagnosisEvent>(`/events/${id}`),

  // ── Health ─────────────────────────────────────────────────────────────────
  getHealth,

  // ── Settings ───────────────────────────────────────────────────────────────
  getSettings: () =>
    apiFetch<AppSettings>("/settings"),

  updateSettings: (body: Record<string, unknown>) =>
    apiFetch<{ updated: Record<string, number>; current: AppSettings }>("/settings", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  // ── Phase 4: ML / AI Insights ──────────────────────────────────────────────
  getMlStatus: () => apiFetch<MlStatus>("/ml/status"),

  getMlOverview: () => apiFetch<MlOverview>("/ml/overview", undefined, 30000),

  getMlModels: () => apiFetch<{ models: MlModelMetadata[] }>("/ml/models"),

  getMlThresholds: () => apiFetch<ThresholdsResponse>("/ml/thresholds"),

  recommendMlThresholds: (metric?: string, lookbackHours = 24) =>
    apiFetch<{ proposals: Record<string, ThresholdProposal> }>(
      "/ml/thresholds/recommend",
      { method: "POST", body: JSON.stringify({ metric, lookback_hours: lookbackHours }) },
      60000,
    ),

  applyMlThreshold: (metric: string) =>
    apiFetch<{ applied: AdaptiveThresholdRow }>(`/ml/thresholds/${metric}/apply`, {
      method: "POST",
    }),

  rejectMlThreshold: (metric: string) =>
    apiFetch<{ rejected: boolean; metric_name: string }>(`/ml/thresholds/${metric}/reject`, {
      method: "POST",
    }),

  getMlAnomalies: (limit = 50) =>
    apiFetch<MlAnomaliesResponse>(`/ml/anomalies?limit=${limit}`),

  getMlPredictions: () => apiFetch<MlPredictionsResponse>("/ml/predictions"),

  refreshMlPredictions: () =>
    apiFetch<{ forecasts: Record<string, unknown> }>(
      "/ml/predictions/refresh",
      { method: "POST" },
      60000,
    ),

  getApplicationRecommendations: (limit = 20) =>
    apiFetch<ApplicationRecommendationsResponse>(
      `/ml/application-recommendations?limit=${limit}`,
    ),

  submitRecommendationFeedback: (
    id: number,
    decision: RecommendationDecision,
    snoozeMinutes = 60,
  ) =>
    apiFetch<{ recommendation: ApplicationRecommendation }>(
      `/ml/application-recommendations/${id}/feedback`,
      { method: "POST", body: JSON.stringify({ decision, snooze_minutes: snoozeMinutes }) },
    ),

  requestApplicationClose: (id: number, timeoutSeconds = 10) =>
    apiFetch<ClosureOutcome>(
      `/ml/application-recommendations/${id}/request-close`,
      { method: "POST", body: JSON.stringify({ timeout_seconds: timeoutSeconds }) },
      // Generous: the backend waits for the application to close of its own accord.
      90000,
    ),

  getMlActions: (limit = 50) =>
    apiFetch<{ actions: Array<Record<string, unknown>> }>(`/ml/actions?limit=${limit}`),

  getHealthScore: (recompute = false) =>
    apiFetch<HealthScoreResponse>(`/ml/health-score${recompute ? "?recompute=true" : ""}`),

  getOptimizationStatistics: () =>
    apiFetch<OptimizationStatistics>("/ml/optimization-statistics"),

  getMlFeedback: (limit = 100) => apiFetch<FeedbackResponse>(`/ml/feedback?limit=${limit}`),

  resetMlPreferences: (applicationId?: string) =>
    apiFetch<{ scope: string; feedback_rows_cleared: number; suppressions_cleared: number; note: string }>(
      "/ml/feedback/reset",
      { method: "POST", body: JSON.stringify({ application_id: applicationId ?? null }) },
    ),

  retrainMlModel: (lookbackHours = 24) =>
    apiFetch<{ started: boolean; already_running: boolean; detail: string }>(
      "/ml/retrain",
      { method: "POST", body: JSON.stringify({ lookback_hours: lookbackHours }) },
    ),

  getTrainingStatus: () => apiFetch<TrainingStatus>("/ml/retrain/status"),

  getSimulationScenarios: () =>
    apiFetch<{ scenarios: SimulationScenario[]; simulated: boolean }>("/ml/simulation/scenarios"),

  runSimulation: (scenario: string, baselineSamples = 120, eventSamples = 120) =>
    apiFetch<SimulationResult>(
      "/ml/simulation/run",
      {
        method: "POST",
        body: JSON.stringify({
          scenario,
          baseline_samples: baselineSamples,
          event_samples: eventSamples,
        }),
      },
      60000,
    ),

  getMlSettings: () => apiFetch<MlSettings>("/ml/settings"),

  updateMlSettings: (body: Record<string, unknown>) =>
    apiFetch<{ updated: Record<string, unknown>; current: MlSettings }>("/ml/settings", {
      method: "POST",
      body: JSON.stringify(body),
    }),
};
