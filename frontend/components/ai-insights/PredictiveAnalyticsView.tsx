"use client";

import { useState } from "react";
import { ArrowDownRight, ArrowRight, ArrowUpRight, RefreshCw } from "lucide-react";
import { api } from "@/lib/api";
import { useMlPredictions } from "@/hooks/useMl";
import {
  Card,
  EmptyState,
  ErrorNotice,
  Pill,
  formatMetricValue,
  formatRelative,
  metricLabel,
} from "./shared";

export default function PredictiveAnalyticsView() {
  const { predictions, error, loading, reload } = useMlPredictions();
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const refresh = async () => {
    setBusy(true);
    setActionError(null);
    try {
      await api.refreshMlPredictions();
      await reload();
    } catch (e: unknown) {
      setActionError(e instanceof Error ? e.message : "Could not recompute forecasts");
    } finally {
      setBusy(false);
    }
  };

  if (error) return <ErrorNotice message={error} />;
  if (loading && !predictions) return <EmptyState title="Loading forecasts..." />;

  const metrics = Object.entries(predictions?.predictions ?? {});

  return (
    <div className="space-y-5">
      <Card
        title="Predictive analytics"
        subtitle="Short-term forecasts with uncertainty ranges"
        actions={
          <button
            onClick={refresh}
            disabled={busy}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[#E5EAF1] text-xs font-medium text-[#475467] hover:bg-[#F8FAFC] disabled:opacity-50 transition-colors"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${busy ? "animate-spin" : ""}`} />
            Recompute forecasts
          </button>
        }
      >
        {actionError && (
          <div className="mb-4">
            <ErrorNotice message={actionError} />
          </div>
        )}

        {metrics.length === 0 ? (
          <EmptyState
            title="No forecasts available yet"
            detail="A metric only appears here once it has enough recent history to fit a trend. SYSTEMOS does not display a prediction it cannot support with data."
          />
        ) : (
          <div className="space-y-4">
            {metrics.map(([metric, rows]) => {
              const sorted = [...rows].sort((a, b) => a.horizon_minutes - b.horizon_minutes);
              const newest = sorted[0];

              return (
                <div key={metric} className="p-4 rounded-xl border border-[#E5EAF1] bg-white/60">
                  <div className="flex items-center justify-between gap-3 mb-3">
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-semibold text-[#172033]">
                        {metricLabel(metric)}
                      </span>
                      <span className="font-mono text-[11px] text-[#98A2B3]">{metric}</span>
                    </div>
                    <span className="font-mono text-[11px] text-[#667085]">
                      computed {formatRelative(newest?.timestamp)}
                    </span>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                    {sorted.map((row) => {
                      const hasBand = row.confidence_low != null && row.confidence_high != null;
                      return (
                        <div
                          key={`${row.metric_name}-${row.horizon_minutes}-${row.id}`}
                          className="p-3 rounded-lg bg-[#F8FAFC] border border-[#E5EAF1]"
                        >
                          <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                            In {row.horizon_minutes} min
                          </div>
                          <div className="font-mono text-lg font-semibold text-[#172033] mt-1">
                            {formatMetricValue(metric, row.predicted_value)}
                          </div>
                          {hasBand && (
                            <div className="text-[11px] text-[#667085] font-mono mt-0.5">
                              range {formatMetricValue(metric, row.confidence_low)} –{" "}
                              {formatMetricValue(metric, row.confidence_high)}
                            </div>
                          )}
                          {row.actual_value != null && (
                            <div className="flex items-center gap-1.5 mt-2 pt-2 border-t border-[#E5EAF1]">
                              <span className="text-[10px] text-[#98A2B3] uppercase tracking-wider font-bold">
                                Actual
                              </span>
                              <span className="font-mono text-[11px] text-[#172033]">
                                {formatMetricValue(metric, row.actual_value)}
                              </span>
                              {(() => {
                                const delta = row.actual_value - row.predicted_value;
                                const Icon =
                                  Math.abs(delta) < 0.01
                                    ? ArrowRight
                                    : delta > 0
                                      ? ArrowUpRight
                                      : ArrowDownRight;
                                return (
                                  <span className="flex items-center gap-0.5 text-[11px] font-mono text-[#667085]">
                                    <Icon className="w-3 h-3" />
                                    {delta > 0 ? "+" : ""}
                                    {delta.toFixed(1)}
                                  </span>
                                );
                              })()}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {predictions?.disclaimer && (
          <div className="mt-4 pt-3 border-t border-[#E5EAF1] flex items-center gap-2">
            <Pill tone="neutral">Forecast horizon {predictions.forecast_horizon_minutes} min</Pill>
            <p className="text-[11px] text-[#98A2B3]">{predictions.disclaimer}</p>
          </div>
        )}
      </Card>
    </div>
  );
}
