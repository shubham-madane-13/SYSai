// types/index.ts – Shared TypeScript types matching backend API

export interface MetricContext {
  has_baseline: boolean;
  mean?: number | null;
  std?: number | null;
  zscore?: number | null;
  percentile_50?: number | null;
  percentile_90?: number | null;
  percentile_95?: number | null;
  percentile_99?: number | null;
  trend_slope?: number | null;
  is_anomaly?: boolean;
  anomaly_reason?: string | null;
  history_samples?: number;
  consecutive_anomalies?: number;
  is_sustained?: boolean;
}

export interface ProcessInfo {
  pid: number;
  name: string;
  display_name?: string | null;
  application_id?: string | null;
  cpu_percent: number | null;
  memory_percent: number | null;
  memory_bytes: number | null;
  threads: number | null;
  io_read_bytes: number | null;
  io_write_bytes: number | null;
}

export interface ProcessHistoryPoint {
  timestamp: number;
  pid: number;
  name: string;
  display_name?: string | null;
  cpu_percent: number | null;
  memory_percent: number | null;
  memory_bytes: number | null;
  threads: number | null;
  io_read_bytes: number | null;
  io_write_bytes: number | null;
}

export interface SystemMetric {
  timestamp: number;
  collector_age_seconds?: number | null;
  overall_status: "healthy" | "warning" | "critical";
  cpu_percent: number | null;
  cpu_user: number | null;
  cpu_system: number | null;
  cpu_iowait: number | null;
  ram_used: number | null;
  ram_available: number | null;
  ram_percent: number | null;
  disk_read_bytes: number | null;
  disk_write_bytes: number | null;
  network_sent_bytes: number | null;
  network_recv_bytes: number | null;
  cpu_context: MetricContext | null;
  ram_context: MetricContext | null;
  disk_read_context: MetricContext | null;
  net_context: MetricContext | null;
  top_processes: ProcessInfo[];
  baseline_sample_count: number;
  persistence_n: number;
}

export type CurrentMetricsResponse =
  | (SystemMetric & { status: "ok" })
  | { status: "no_data"; metrics: null };

export interface HistoryPoint {
  timestamp: number;
  value: number | null;
}

export interface HealthResponse {
  status: "healthy" | "warning";
  backend_status: "ok";
  collector_running: boolean;
  database_ok: boolean;
  last_collection_time: number | null;
  collector_age_seconds: number | null;
  pipeline_health: {
    overall_status: "operational" | "degraded";
    components: Record<string, {
      name: string;
      status: "operational" | "degraded" | "down" | "initializing" | "stopped" | "unknown";
      details: string;
    }>;
  };
}

export interface MetricHistoryResponse {
  data: HistoryPoint[];
}

export type MetricKey =
  | "cpu_percent" | "cpu_user" | "cpu_system" | "cpu_iowait"
  | "ram_used" | "ram_available" | "ram_percent"
  | "disk_read_bytes" | "disk_write_bytes"
  | "network_sent_bytes" | "network_recv_bytes";

export interface EvidenceStrength {
  score: number;
  A?: number;
  P?: number;
  C?: number;
  R?: number;
  T?: number;
  components?: Record<string, string>;
}

export interface DiagnosisEvent {
  id: number | string;
  event_type?: "diagnostic" | "application_started" | "browser_tab_activity";
  start_time: number;
  end_time: number | null;
  severity: "HIGH" | "MEDIUM" | "LOW";
  probable_cause: string;
  primary_process: string | null;
  primary_display_name?: string | null;
  primary_process_name?: string | null;
  primary_pid?: number | null;
  application_id?: string | null;
  category?: string | null;
  incident_key?: string | null;
  status: "active" | "resolved" | "recorded";
  created_at: number;
  is_demo: boolean;
  evidence?: {
    evidence_items: string[];
    evidence_strength: EvidenceStrength | null;
    raw_stats: Record<string, number | string | null>;
  };
}

export interface ApplicationProcessMember {
  pid: number;
  process_name: string;
  display_name: string;
  cpu_percent: number;
  memory_bytes: number;
  memory_percent: number;
  status?: string;
  is_foreground?: boolean;
  ppid?: number | null;
  parent_name?: string | null;
  parent_pid?: number | null;
  role?: string;
  display_source?: string;
  confidence?: number;
  package_family?: string | null;
  publisher?: string | null;
  exe_path?: string | null;
}

export interface ApplicationGroup {
  application_id: string;
  display_name: string;
  role: string;
  is_foreground: boolean;
  last_foreground_at?: number | null;
  process_count: number;
  cpu_percent: number;
  memory_bytes: number;
  memory_percent: number;
  confidence: number;
  is_fallback_label: boolean;
  processes: ApplicationProcessMember[];
}

export interface IdleApplicationSuggestion {
  application_id: string;
  display_name: string;
  last_foreground_at: number;
  idle_seconds: number;
  memory_bytes: number;
  process_count: number;
}

export interface IdleBrowserTabSuggestion {
  tab_id: number;
  browser: string;
  title: string;
  last_active_at: number;
  idle_seconds: number;
}

export interface ApplicationsResponse {
  timestamp: number | null;
  collector_age_seconds?: number | null;
  cpu_core_count: number;
  cpu_percent_note: string;
  total_applications: number;
  total_processes_enumerated: number;
  idle_suggestion_threshold_seconds: number;
  idle_suggestions: IdleApplicationSuggestion[];
  idle_tab_suggestions: IdleBrowserTabSuggestion[];
  applications: ApplicationGroup[];
}

export interface AppSettings {
  sampling_interval: string;
  rolling_window: string;
  zscore_threshold: string;
  persistence_n: string;
  percentile_threshold: string;
  idle_suggestion_threshold_minutes: string;
}

// ── Phase 3 Process Analyzer & Recommendation Types ────────────────────────────

export type ProcessActivityClass =
  | "Active application"
  | "High resource consumer"
  | "Background process"
  | "Protected/system process"
  | "Review candidate"
  | "Insufficient information";

export type ProcessSafetyTier =
  | "protected_system"
  | "review_with_caution"
  | "safe_to_review"
  | "uncertain";

export interface ProcessRecommendation {
  id: string;
  pid: number;
  name: string;
  display_name?: string;
  category: string;
  classification: string;
  severity: "HIGH" | "MEDIUM" | "LOW";
  safety_tier: ProcessSafetyTier;
  reclaimable_memory_mb: number;
  reclaimable_cpu_percent: number;
  what_process_is_doing: string;
  activity_description: string;
  resources_consumed: string;
  is_usage_unusual: string;
  classification_reason: string;
  should_investigate: string;
  investigation_advice: string;
  manual_closure_considered: string;
  manual_closure_guidance: string;
  safety_and_uncertainty: string;
  evidence: string[];
}

export interface ProcessProfile {
  pid: number;
  name: string;
  display_name?: string;
  application_id?: string;
  role?: string;
  confidence?: number;
  is_fallback_label?: boolean;
  identity?: Record<string, unknown>;
  ppid: number | null;
  parent_name: string | null;
  status: string;
  create_time: number | null;
  runtime_seconds: number;
  cpu_percent: number | null;
  cpu_percent_raw: number | null;
  memory_percent: number | null;
  memory_bytes: number | null;
  memory_vms_bytes: number | null;
  memory_mb: number;
  threads: number;
  io_read_bytes: number | null;
  io_write_bytes: number | null;
  open_connections: number;
  established_connections: number;
  listening_ports: number;
  is_foreground: boolean;
  foreground_window_title: string | null;
  activity_class: ProcessActivityClass;
  activity_label: string;
  activity_key: string;
  safety_tier: ProcessSafetyTier;
  is_system: boolean;
  attributed_events: Array<{
    id: number;
    severity: string;
    probable_cause: string;
    start_time: number;
  }>;
  trends: ProcessTrends;
  is_accessible: boolean;
}

export interface ProcessAnalyzerSummary {
  total_analyzed: number;
  total_system_processes: number;
  active_application_count: number;
  high_resource_consumer_count: number;
  background_process_count: number;
  protected_system_count: number;
  review_candidate_count: number;
  insufficient_information_count: number;
  total_memory_tracked_mb: number;
  idle_memory_mb: number;
  potential_reclaimable_memory_mb: number;
  recommendations_count: number;
  cpu_core_count: number;
  network_metrics_supported: boolean;
  network_metrics_description: string;
}

export interface ProcessTrends {
  cpu_slope?: number | null;
  memory_trend?: string | null;
  [key: string]: number | string | null | undefined;
}

export interface ProcessCategoryBreakdown {
  label: string;
  count: number;
  memory_mb: number;
  avg_cpu: number;
}

export interface ProcessAnalyzerResponse {
  summary: ProcessAnalyzerSummary;
  recommendations: ProcessRecommendation[];
  processes: ProcessProfile[];
  categories_breakdown: Record<string, ProcessCategoryBreakdown>;
}

export interface ProcessListResponse {
  timestamp?: number;
  processes: ProcessInfo[];
}

export interface ProcessHistoryResponse {
  pid: number;
  history: ProcessHistoryPoint[];
}

export interface ProcessRecommendationsResponse {
  count: number;
  potential_reclaimable_memory_mb: number;
  recommendations: ProcessRecommendation[];
}

export interface SingleProcessAnalysisResponse {
  profile: ProcessProfile;
  recommendations: ProcessRecommendation[];
}

export interface EventsResponse {
  events: DiagnosisEvent[];
}

// ── Phase 4: ML / AI Insights ────────────────────────────────────────────────

export interface MlModelStatus {
  trained: boolean;
  status: string;
  version: string | null;
  algorithm: string | null;
  training_sample_count: number | null;
  trained_at: number | null;
}

export interface MlStatus {
  ml_enabled: boolean;
  anomaly_model: MlModelStatus;
  training_in_progress: boolean;
  minimum_training_windows: number;
  calibrating: boolean;
}

export interface MlOverview {
  ml_status: MlStatus;
  health_score: {
    score: number | null;
    band: string | null;
    reason_for_change: string | null;
    computed_at: number | null;
  };
  active_anomalies_last_hour: number;
  adaptive_thresholds: {
    approved_count: number;
    pending_count: number;
    tracked_metrics: string[];
  };
  predictions_available: number;
  pending_recommendations: number;
}

export interface AdaptiveThresholdRow {
  id: number;
  metric_name: string;
  computed_at: number;
  normal_low: number | null;
  normal_high: number | null;
  warning_threshold: number | null;
  critical_threshold: number | null;
  confidence: number | null;
  sample_count: number | null;
  supporting_stats: Record<string, number>;
  shift_warning: string | null;
  status: string;
  applied_at: number | null;
}

export interface ThresholdPair {
  metric_name: string;
  approved: AdaptiveThresholdRow | null;
  proposed: AdaptiveThresholdRow | null;
}

export interface ThresholdsResponse {
  thresholds: ThresholdPair[];
  adaptive_thresholds_enabled: boolean;
}

export interface ThresholdProposal {
  status: "proposed" | "insufficient_data";
  metric_name: string;
  normal_low?: number;
  normal_high?: number;
  warning_threshold?: number;
  critical_threshold?: number;
  confidence?: number;
  sample_count: number;
  required?: number;
  supporting_stats?: Record<string, number>;
  shift_warning?: string | null;
}

export interface MlContributingFeature {
  feature: string;
  value: number;
  z_score: number;
}

export interface MlAnomaly {
  id: number;
  timestamp: number;
  is_demo: number;
  anomaly_score: number;
  severity: string;
  resource: string | null;
  pid: number | null;
  model_version: string | null;
  fused_with_event_id: number | null;
  fused_severity: string | null;
  contributing_features: MlContributingFeature[];
  corroborating_sources: string[];
}

export interface MlAnomaliesResponse {
  count: number;
  anomalies: MlAnomaly[];
}

export interface MlPrediction {
  id: number;
  timestamp: number;
  metric_name: string;
  horizon_minutes: number;
  predicted_value: number;
  confidence_low: number | null;
  confidence_high: number | null;
  actual_value: number | null;
}

export interface MlPredictionsResponse {
  predictions: Record<string, MlPrediction[]>;
  forecast_horizon_minutes: number;
  disclaimer: string;
}

export interface ApplicationRecommendation {
  id: number;
  application_id: string;
  pid: number | null;
  process_create_time: number | null;
  display_name: string | null;
  review_score: number;
  safety_tier: string | null;
  status: string;
  created_at: number;
  resolved_at: number | null;
  snooze_until: number | null;
  reasoning: {
    what_is_happening?: string;
    resource_footprint?: string;
    contributing_factors?: Record<string, number>;
    is_anomaly_attributed?: boolean;
    caution_notes?: string[];
  };
}

export interface ApplicationRecommendationsResponse {
  recommendations: ApplicationRecommendation[];
}

export type RecommendationDecision =
  | "accepted"
  | "kept_open"
  | "snoozed"
  | "never_suggest";

export interface ClosureOutcome {
  action_id: number;
  result: string;
  closed: boolean;
  detail: string;
  refusal_code?: string;
  method?: string;
  windows_signaled?: number;
  elapsed_seconds?: number;
  revalidation?: Record<string, unknown>;
  measured_outcome?: {
    available: boolean;
    application_exited?: boolean;
    ram_percent_before?: number;
    ram_percent_after?: number;
    ram_percent_change?: number;
    application_memory_released_mb?: number;
    note: string;
  };
}

export interface HealthScoreResponse {
  score: number;
  band: string;
  reason_for_change: string | null;
  computed_at?: number | null;
  previous_score?: number | null;
  previous_band?: string | null;
  total_deduction?: number;
  deductions: Record<
    string,
    { fraction: number; points: number; driver: string | null; detail: string }
  >;
  contributing_resources?: Array<Record<string, unknown>>;
  weights: Record<string, number>;
  note?: string;
}

export interface OptimizationStatistics {
  applications_reviewed: number;
  suggestions_generated: number;
  suggestions_accepted: number;
  suggestions_declined: number;
  applications_successfully_closed: number;
  actual_ram_improvement_mb: number | null;
  actual_cpu_improvement_percent: number | null;
  resolved_anomalies: number;
  unresolved_performance_problems: number;
  closure_outcomes: Record<string, number>;
  note: string;
}

export interface MlModelMetadata {
  model_name: string;
  version: string;
  algorithm: string;
  trained_at: number;
  training_sample_count: number | null;
  status: string;
  artifact_path: string;
  feature_list: string[];
  extra: Record<string, unknown>;
}

export interface FeedbackStatistics {
  total_decisions: number;
  by_decision: Record<string, number>;
  accepted: number;
  declined: number;
  recommendation_decisions: number;
  threshold_decisions: number;
  applications_with_feedback: number;
}

export interface FeedbackRecord {
  id: number;
  timestamp: number;
  target_type: string;
  target_id: number | null;
  application_id: string | null;
  metric_name: string | null;
  user_decision: string;
  note: string | null;
}

export interface FeedbackResponse {
  statistics: FeedbackStatistics;
  feedback: FeedbackRecord[];
}

export interface MlSettings {
  ml_enabled: boolean;
  ml_adaptive_thresholds_enabled: boolean;
  ml_forecast_horizon_minutes: number;
  ml_retrain_frequency_hours: number;
  ml_excluded_applications: string[];
  idle_suggestion_threshold_minutes: number;
}

export interface TrainingStatus {
  running: boolean;
  started_at: number | null;
  finished_at: number | null;
  last_result: { status: string; windows_used?: number; required?: number } | null;
  last_error: string | null;
}

export interface SimulationScenario {
  key: string;
  label: string;
  description: string;
}

export interface SimulationResult {
  simulated: true;
  persisted: false;
  disclaimer: string;
  scenario: SimulationScenario;
  samples: { baseline: number; event: number; interval_seconds: number };
  primary_metric: string;
  series: { baseline: number[]; event: number[] };
  adaptive_threshold: ThresholdProposal;
  forecast: {
    status: string;
    trend?: string;
    current_value?: number;
    predictions?: Array<{
      horizon_minutes: number;
      predicted_value: number;
      confidence_low: number;
      confidence_high: number;
    }>;
    disclaimer?: string;
  };
  anomaly_detection: {
    available: boolean;
    model?: string;
    baseline_windows?: number;
    event_windows?: number;
    event_windows_flagged?: number;
    baseline_windows_flagged?: number;
    detail: string;
  };
  fusion: {
    fused_severity: string;
    corroborating_sources: string[];
    explanation: string;
  };
  application_review: Array<{
    display_name: string;
    application_id: string;
    memory_mb: number;
    cpu_percent: number;
    review_score: number;
    components: Record<string, number>;
    caution_notes: string[];
  }>;
}
