"use client";

import { useState } from "react";
import { ChevronDown, ChevronRight, ShieldQuestion } from "lucide-react";
import { useMlAnomalies } from "@/hooks/useMl";
import { Card, EmptyState, ErrorNotice, Pill, formatTimestamp, severityTone } from "./shared";

const SOURCE_LABELS: Record<string, string> = {
  ml_anomaly: "ML model",
  statistical_anomaly: "Statistical threshold",
  persistence: "Sustained over time",
  diagnosis_rule: "Diagnosis rule",
  process_attribution: "Process attribution",
};

export default function AnomalyIntelligenceView() {
  const { anomalies, error, loading } = useMlAnomalies();
  const [expanded, setExpanded] = useState<number | null>(null);

  if (error) return <ErrorNotice message={error} />;
  if (loading && anomalies.length === 0) return <EmptyState title="Loading anomalies..." />;

  return (
    <div className="space-y-5">
      <Card
        title="Anomaly intelligence"
        subtitle="ML-detected anomalies, and what else corroborated each one"
      >
        {anomalies.length === 0 ? (
          <EmptyState
            title="No ML anomalies recorded"
            detail="Only anomalous samples are stored, so an empty list means the ML layer has not found this machine's recent behaviour unusual — or the model is still calibrating."
          />
        ) : (
          <div className="space-y-2">
            {anomalies.map((anomaly) => {
              const isOpen = expanded === anomaly.id;
              const uncorroborated =
                anomaly.corroborating_sources.length === 1 &&
                anomaly.corroborating_sources[0] === "ml_anomaly";

              return (
                <div
                  key={anomaly.id}
                  className="rounded-xl border border-[#E5EAF1] bg-white/60 overflow-hidden"
                >
                  <button
                    onClick={() => setExpanded(isOpen ? null : anomaly.id)}
                    className="w-full flex items-center gap-3 p-3.5 text-left hover:bg-[#F8FAFC] transition-colors"
                  >
                    {isOpen ? (
                      <ChevronDown className="w-4 h-4 text-[#98A2B3] shrink-0" />
                    ) : (
                      <ChevronRight className="w-4 h-4 text-[#98A2B3] shrink-0" />
                    )}

                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="text-sm font-medium text-[#172033]">
                          {anomaly.resource || "System"} anomaly
                        </span>
                        <Pill tone={severityTone(anomaly.fused_severity || anomaly.severity)}>
                          {anomaly.fused_severity || anomaly.severity}
                        </Pill>
                        {uncorroborated && (
                          <Pill tone="neutral">
                            <ShieldQuestion className="w-3 h-3" /> Uncorroborated
                          </Pill>
                        )}
                        {anomaly.fused_with_event_id && (
                          <Pill tone="info">Event #{anomaly.fused_with_event_id}</Pill>
                        )}
                      </div>
                      <div className="text-[11px] text-[#667085] mt-0.5 font-mono">
                        {formatTimestamp(anomaly.timestamp)}
                      </div>
                    </div>

                    <div className="text-right shrink-0">
                      <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                        Score
                      </div>
                      <div className="font-mono text-sm font-semibold text-[#172033]">
                        {anomaly.anomaly_score.toFixed(3)}
                      </div>
                    </div>
                  </button>

                  {isOpen && (
                    <div className="px-4 pb-4 pt-1 border-t border-[#E5EAF1] space-y-4">
                      {uncorroborated && (
                        <div className="p-3 rounded-lg border border-[#E5EAF1] bg-[#F8FAFC] text-[11px] text-[#667085] leading-relaxed">
                          The model flagged this pattern, but no statistical threshold was crossed, no
                          sustained condition was detected and no diagnosis rule fired. SYSTEMOS reports
                          it as an uncorroborated signal and does not escalate it on the model&apos;s word
                          alone.
                        </div>
                      )}

                      <div>
                        <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3] mb-2">
                          Corroborating sources ({anomaly.corroborating_sources.length})
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          {anomaly.corroborating_sources.length === 0 ? (
                            <span className="text-[11px] text-[#98A2B3] italic">None recorded</span>
                          ) : (
                            anomaly.corroborating_sources.map((source) => (
                              <Pill key={source} tone="info">
                                {SOURCE_LABELS[source] || source}
                              </Pill>
                            ))
                          )}
                        </div>
                      </div>

                      <div>
                        <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3] mb-2">
                          Contributing features
                        </div>
                        {anomaly.contributing_features.length === 0 ? (
                          <span className="text-[11px] text-[#98A2B3] italic">
                            No feature breakdown recorded for this anomaly.
                          </span>
                        ) : (
                          <div className="space-y-1">
                            {anomaly.contributing_features.map((feature) => (
                              <div
                                key={feature.feature}
                                className="flex items-center justify-between gap-3 text-xs"
                              >
                                <span className="font-mono text-[#475467] truncate">
                                  {feature.feature}
                                </span>
                                <span className="flex items-center gap-3 shrink-0 font-mono">
                                  <span className="text-[#667085]">{feature.value}</span>
                                  <span
                                    className={
                                      Math.abs(feature.z_score) >= 3
                                        ? "text-[#DC2626] font-semibold"
                                        : "text-[#98A2B3]"
                                    }
                                  >
                                    z {feature.z_score > 0 ? "+" : ""}
                                    {feature.z_score}
                                  </span>
                                </span>
                              </div>
                            ))}
                          </div>
                        )}
                        <p className="text-[10px] text-[#98A2B3] mt-2 leading-relaxed">
                          Features are ranked by how far they sit from the training distribution. This
                          is an interpretable supporting statistic, not a causal explanation from the
                          model itself — Isolation Forest does not provide per-sample feature
                          importance.
                        </p>
                      </div>

                      <div className="flex flex-wrap gap-4 pt-2 border-t border-[#E5EAF1] text-[11px] font-mono text-[#667085]">
                        <span>
                          Model version:{" "}
                          <span className="text-[#172033]">{anomaly.model_version || "—"}</span>
                        </span>
                        {anomaly.pid != null && (
                          <span>
                            PID: <span className="text-[#172033]">{anomaly.pid}</span>
                          </span>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </Card>
    </div>
  );
}
