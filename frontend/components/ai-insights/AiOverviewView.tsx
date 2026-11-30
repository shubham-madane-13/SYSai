"use client";

import { Activity, BrainCircuit, Gauge, Sparkles, TrendingUp } from "lucide-react";
import { useHealthScore, useMlOverview, useOptimizationStatistics } from "@/hooks/useMl";
import {
  CalibratingNotice,
  Card,
  EmptyState,
  ErrorNotice,
  NotMeasured,
  Pill,
  StatTile,
  formatRelative,
} from "./shared";

function bandTone(band?: string | null) {
  switch (band) {
    case "Healthy":
      return "good" as const;
    case "Good":
      return "good" as const;
    case "Moderate":
      return "warn" as const;
    case "Poor":
    case "Critical":
      return "bad" as const;
    default:
      return "neutral" as const;
  }
}

export default function AiOverviewView() {
  const { overview, error, loading } = useMlOverview();
  const { healthScore } = useHealthScore();
  const { statistics } = useOptimizationStatistics();

  if (error) return <ErrorNotice message={error} />;
  if (loading && !overview) {
    return <EmptyState title="Loading AI overview..." />;
  }
  if (!overview) return <EmptyState title="No AI overview available." />;

  const status = overview.ml_status;
  const health = overview.health_score;

  return (
    <div className="space-y-5">
      {!status.ml_enabled && (
        <div className="p-4 rounded-xl border border-[#E5EAF1] bg-[#F8FAFC] text-xs text-[#667085]">
          <span className="font-semibold text-[#475467]">Machine learning is disabled.</span>{" "}
          Statistical monitoring, diagnosis and the existing dashboard continue to run normally. Enable
          it under ML Settings.
        </div>
      )}

      {status.calibrating && status.ml_enabled && (
        <CalibratingNotice minimumWindows={status.minimum_training_windows} />
      )}

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <StatTile
          label="System health"
          value={health.score != null ? health.score : <NotMeasured />}
          hint={health.band ? `Band: ${health.band}` : "No score recorded yet"}
          tone={bandTone(health.band)}
        />
        <StatTile
          label="ML anomalies (1h)"
          value={overview.active_anomalies_last_hour}
          hint="Detected by the ML layer in the last hour"
          tone={overview.active_anomalies_last_hour > 0 ? "warn" : "good"}
        />
        <StatTile
          label="Adaptive thresholds"
          value={`${overview.adaptive_thresholds.approved_count}/${overview.adaptive_thresholds.tracked_metrics.length}`}
          hint={
            overview.adaptive_thresholds.pending_count > 0
              ? `${overview.adaptive_thresholds.pending_count} awaiting your approval`
              : "Approved for tracked metrics"
          }
          tone={overview.adaptive_thresholds.pending_count > 0 ? "warn" : "neutral"}
        />
        <StatTile
          label="Review suggestions"
          value={overview.pending_recommendations}
          hint="Applications awaiting your review"
        />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <Card title="Model status" subtitle="The anomaly detection model for this machine">
          <dl className="space-y-3 text-xs">
            <div className="flex items-center justify-between">
              <dt className="text-[#667085]">Training state</dt>
              <dd>
                {status.anomaly_model.trained ? (
                  <Pill tone="good">
                    <BrainCircuit className="w-3 h-3" /> Trained
                  </Pill>
                ) : (
                  <Pill tone="warn">
                    <Sparkles className="w-3 h-3" /> Calibrating
                  </Pill>
                )}
              </dd>
            </div>
            <div className="flex items-center justify-between">
              <dt className="text-[#667085]">Algorithm</dt>
              <dd className="font-mono text-[#172033]">{status.anomaly_model.algorithm || "—"}</dd>
            </div>
            <div className="flex items-center justify-between">
              <dt className="text-[#667085]">Version</dt>
              <dd className="font-mono text-[#172033]">{status.anomaly_model.version || "—"}</dd>
            </div>
            <div className="flex items-center justify-between">
              <dt className="text-[#667085]">Training samples</dt>
              <dd className="font-mono text-[#172033]">
                {status.anomaly_model.training_sample_count ?? "—"}
              </dd>
            </div>
            <div className="flex items-center justify-between">
              <dt className="text-[#667085]">Last trained</dt>
              <dd className="font-mono text-[#172033]">
                {formatRelative(status.anomaly_model.trained_at)}
              </dd>
            </div>
            {status.training_in_progress && (
              <div className="pt-1">
                <Pill tone="info">
                  <Activity className="w-3 h-3" /> Training in progress
                </Pill>
              </div>
            )}
          </dl>
        </Card>

        <Card title="Health score" subtitle="Why the score is where it is">
          {health.score == null ? (
            <EmptyState
              title="No health score recorded yet"
              detail="The score is computed from learned thresholds, sustained conditions, anomaly evidence, forecasts and trends."
            />
          ) : (
            <div className="space-y-3">
              <div className="flex items-baseline gap-3">
                <span className="font-mono text-4xl font-semibold text-[#172033]">
                  {health.score}
                </span>
                <Pill tone={bandTone(health.band)}>{health.band}</Pill>
              </div>
              {health.reason_for_change && (
                <p className="text-xs text-[#667085] leading-relaxed">{health.reason_for_change}</p>
              )}
              {healthScore?.deductions && (
                <div className="space-y-1.5 pt-1">
                  {Object.entries(healthScore.deductions).map(([name, detail]) => (
                    <div key={name} className="flex items-center justify-between gap-3 text-xs">
                      <span className="text-[#667085] capitalize">{name.replace(/_/g, " ")}</span>
                      <span
                        className={`font-mono ${detail.points > 0 ? "text-[#D97706]" : "text-[#98A2B3]"}`}
                        title={detail.detail}
                      >
                        {detail.points > 0 ? `−${detail.points}` : "0"}
                      </span>
                    </div>
                  ))}
                </div>
              )}
              {healthScore?.note && (
                <p className="text-[11px] text-[#98A2B3] leading-relaxed pt-1 border-t border-[#E5EAF1]">
                  {healthScore.note}
                </p>
              )}
            </div>
          )}
        </Card>
      </div>

      <Card
        title="Optimization statistics"
        subtitle="Only figures that were actually measured are shown"
      >
        {!statistics ? (
          <EmptyState title="Loading statistics..." />
        ) : (
          <>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-x-6 gap-y-4 text-xs">
              {[
                ["Applications reviewed", statistics.applications_reviewed],
                ["Suggestions generated", statistics.suggestions_generated],
                ["Suggestions accepted", statistics.suggestions_accepted],
                ["Suggestions declined", statistics.suggestions_declined],
                ["Applications closed", statistics.applications_successfully_closed],
                ["Resolved anomalies", statistics.resolved_anomalies],
                ["Unresolved problems", statistics.unresolved_performance_problems],
              ].map(([label, value]) => (
                <div key={String(label)}>
                  <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                    {label}
                  </div>
                  <div className="font-mono text-lg text-[#172033] mt-0.5">{String(value)}</div>
                </div>
              ))}
              <div>
                <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                  RAM released
                </div>
                <div className="font-mono text-lg text-[#172033] mt-0.5">
                  {statistics.actual_ram_improvement_mb != null ? (
                    `${statistics.actual_ram_improvement_mb} MB`
                  ) : (
                    <NotMeasured reason="No successful closure with a measured footprint yet" />
                  )}
                </div>
              </div>
            </div>
            <div className="flex items-start gap-2 mt-4 pt-3 border-t border-[#E5EAF1]">
              <TrendingUp className="w-3.5 h-3.5 text-[#98A2B3] mt-0.5 shrink-0" />
              <p className="text-[11px] text-[#98A2B3] leading-relaxed">{statistics.note}</p>
            </div>
          </>
        )}
      </Card>

      <Card title="Predictions" subtitle="Forecast availability">
        <div className="flex items-center gap-2 text-xs text-[#667085]">
          <Gauge className="w-4 h-4 text-[#98A2B3]" />
          {overview.predictions_available > 0 ? (
            <span>
              <span className="font-mono font-semibold text-[#172033]">
                {overview.predictions_available}
              </span>{" "}
              forecast records stored. See Predictive Analytics.
            </span>
          ) : (
            <span>
              No forecasts yet — they appear once enough recent history exists for a metric.
            </span>
          )}
        </div>
      </Card>
    </div>
  );
}
