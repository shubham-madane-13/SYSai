"use client";

import { useState } from "react";
import { AlertTriangle, Check, RefreshCw, X } from "lucide-react";
import { api } from "@/lib/api";
import { useMlThresholds } from "@/hooks/useMl";
import type { AdaptiveThresholdRow } from "@/types";
import {
  Card,
  EmptyState,
  ErrorNotice,
  Pill,
  formatMetricValue,
  formatRelative,
  metricLabel,
} from "./shared";

function ThresholdColumn({
  heading,
  row,
  metric,
  tone,
}: {
  heading: string;
  row: AdaptiveThresholdRow | null;
  metric: string;
  tone: "neutral" | "info";
}) {
  if (!row) {
    return (
      <div className="flex-1 min-w-[180px]">
        <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3] mb-2">
          {heading}
        </div>
        <div className="text-xs text-[#98A2B3] italic">None</div>
      </div>
    );
  }

  return (
    <div className="flex-1 min-w-[180px]">
      <div className="flex items-center gap-2 mb-2">
        <span className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
          {heading}
        </span>
        {tone === "info" && <Pill tone="info">Proposed</Pill>}
      </div>
      <dl className="space-y-1 text-xs">
        <div className="flex justify-between gap-3">
          <dt className="text-[#667085]">Normal range</dt>
          <dd className="font-mono text-[#172033]">
            {formatMetricValue(metric, row.normal_low)} – {formatMetricValue(metric, row.normal_high)}
          </dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-[#667085]">Warning</dt>
          <dd className="font-mono text-[#D97706]">
            {formatMetricValue(metric, row.warning_threshold)}
          </dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-[#667085]">Critical</dt>
          <dd className="font-mono text-[#DC2626]">
            {formatMetricValue(metric, row.critical_threshold)}
          </dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-[#667085]">Confidence</dt>
          <dd className="font-mono text-[#172033]">
            {row.confidence != null ? `${Math.round(row.confidence * 100)}%` : "—"}
          </dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-[#667085]">Samples used</dt>
          <dd className="font-mono text-[#172033]">{row.sample_count ?? "—"}</dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-[#667085]">Computed</dt>
          <dd className="font-mono text-[#667085]">{formatRelative(row.computed_at)}</dd>
        </div>
      </dl>
    </div>
  );
}

export default function AdaptiveThresholdsView() {
  const { thresholds, error, loading, reload } = useMlThresholds();
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const run = async (label: string, fn: () => Promise<unknown>, successText: string) => {
    setBusy(label);
    setActionError(null);
    setNotice(null);
    try {
      await fn();
      setNotice(successText);
      await reload();
    } catch (e: unknown) {
      setActionError(e instanceof Error ? e.message : "Request failed");
    } finally {
      setBusy(null);
    }
  };

  if (error) return <ErrorNotice message={error} />;
  if (loading && !thresholds) return <EmptyState title="Loading adaptive thresholds..." />;
  if (!thresholds) return <EmptyState title="No threshold data available." />;

  return (
    <div className="space-y-5">
      <Card
        title="Learned thresholds"
        subtitle="Thresholds are learned from this machine's own history. Nothing is applied until you approve it."
        actions={
          <button
            onClick={() =>
              run("recompute", () => api.recommendMlThresholds(), "Recomputed threshold proposals.")
            }
            disabled={busy !== null}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[#E5EAF1] text-xs font-medium text-[#475467] hover:bg-[#F8FAFC] disabled:opacity-50 transition-colors"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${busy === "recompute" ? "animate-spin" : ""}`} />
            Recompute all
          </button>
        }
      >
        {!thresholds.adaptive_thresholds_enabled && (
          <div className="mb-4 p-3 rounded-lg border border-[#E5EAF1] bg-[#F8FAFC] text-xs text-[#667085]">
            Adaptive thresholds are disabled in ML Settings. Existing approved values remain in place.
          </div>
        )}
        {notice && (
          <div className="mb-4 p-3 rounded-lg border border-[#BBF7D0] bg-[#F0FDF4] text-xs text-[#15803D]">
            {notice}
          </div>
        )}
        {actionError && (
          <div className="mb-4">
            <ErrorNotice message={actionError} />
          </div>
        )}

        <div className="space-y-4">
          {thresholds.thresholds.map((pair) => {
            const hasProposal = pair.proposed != null;
            return (
              <div key={pair.metric_name} className="p-4 rounded-xl border border-[#E5EAF1] bg-white/60">
                <div className="flex items-center justify-between gap-3 mb-3">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold text-[#172033]">
                      {metricLabel(pair.metric_name)}
                    </span>
                    <span className="font-mono text-[11px] text-[#98A2B3]">{pair.metric_name}</span>
                    {pair.approved ? (
                      <Pill tone="good">Approved in use</Pill>
                    ) : (
                      <Pill tone="neutral">Not yet approved</Pill>
                    )}
                  </div>
                  {hasProposal && (
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() =>
                          run(
                            `apply-${pair.metric_name}`,
                            () => api.applyMlThreshold(pair.metric_name),
                            `Approved the proposed threshold for ${metricLabel(pair.metric_name)}.`,
                          )
                        }
                        disabled={busy !== null}
                        className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2563EB] text-white text-xs font-semibold hover:bg-[#1D4ED8] disabled:opacity-50 transition-colors"
                      >
                        <Check className="w-3.5 h-3.5" />
                        Approve
                      </button>
                      <button
                        onClick={() =>
                          run(
                            `reject-${pair.metric_name}`,
                            () => api.rejectMlThreshold(pair.metric_name),
                            `Rejected the proposed threshold for ${metricLabel(pair.metric_name)}.`,
                          )
                        }
                        disabled={busy !== null}
                        className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[#E5EAF1] text-xs font-medium text-[#475467] hover:bg-[#F8FAFC] disabled:opacity-50 transition-colors"
                      >
                        <X className="w-3.5 h-3.5" />
                        Reject
                      </button>
                    </div>
                  )}
                </div>

                <div className="flex flex-wrap gap-6">
                  <ThresholdColumn
                    heading="Currently in use"
                    row={pair.approved}
                    metric={pair.metric_name}
                    tone="neutral"
                  />
                  <ThresholdColumn
                    heading="Proposed"
                    row={pair.proposed}
                    metric={pair.metric_name}
                    tone="info"
                  />
                </div>

                {pair.proposed?.shift_warning && (
                  <div className="flex items-start gap-2 mt-3 p-3 rounded-lg border border-[#FDE68A] bg-[#FFFBEB]">
                    <AlertTriangle className="w-3.5 h-3.5 text-[#D97706] mt-0.5 shrink-0" />
                    <p className="text-[11px] text-[#92400E] leading-relaxed">
                      {pair.proposed.shift_warning}
                    </p>
                  </div>
                )}

                {pair.proposed?.supporting_stats &&
                  Object.keys(pair.proposed.supporting_stats).length > 0 && (
                    <div className="mt-3 pt-3 border-t border-[#E5EAF1]">
                      <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3] mb-1.5">
                        Supporting statistics
                      </div>
                      <div className="flex flex-wrap gap-3 text-[11px] font-mono text-[#667085]">
                        {Object.entries(pair.proposed.supporting_stats).map(([key, value]) => (
                          <span key={key}>
                            {key}: <span className="text-[#172033]">{value}</span>
                          </span>
                        ))}
                      </div>
                    </div>
                  )}

                {!hasProposal && !pair.approved && (
                  <p className="text-[11px] text-[#98A2B3] mt-2">
                    No proposal yet. Use Recompute all once this machine has accumulated enough
                    history for this metric.
                  </p>
                )}
              </div>
            );
          })}
        </div>
      </Card>
    </div>
  );
}
