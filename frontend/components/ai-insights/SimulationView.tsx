"use client";

import { useEffect, useState } from "react";
import { FlaskConical, Play } from "lucide-react";
import { api } from "@/lib/api";
import type { SimulationResult, SimulationScenario } from "@/types";
import {
  Card,
  EmptyState,
  ErrorNotice,
  Pill,
  formatMetricValue,
  metricLabel,
  severityTone,
} from "./shared";

/**
 * Simulation mode. Everything shown here is explicitly badged as simulated:
 * the analysis is real, but the data is synthetic and describes nothing about
 * this machine. The backend persists none of it.
 */
export default function SimulationView() {
  const [scenarios, setScenarios] = useState<SimulationScenario[]>([]);
  const [selected, setSelected] = useState<string>("");
  const [result, setResult] = useState<SimulationResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .getSimulationScenarios()
      .then((res) => {
        setScenarios(res.scenarios);
        setSelected((current) => current || res.scenarios[0]?.key || "");
      })
      .catch((e: unknown) =>
        setError(e instanceof Error ? e.message : "Could not load simulation scenarios"),
      );
  }, []);

  const run = async () => {
    if (!selected) return;
    setBusy(true);
    setError(null);
    try {
      setResult(await api.runSimulation(selected));
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Simulation failed");
    } finally {
      setBusy(false);
    }
  };

  const active = scenarios.find((s) => s.key === selected);

  return (
    <div className="space-y-5">
      <div className="flex items-start gap-3 p-4 rounded-xl border border-[#FDE68A] bg-[#FFFBEB]">
        <FlaskConical className="w-4 h-4 text-[#D97706] mt-0.5 shrink-0" />
        <div className="text-xs text-[#92400E] leading-relaxed">
          <span className="font-semibold">Simulation mode.</span> Scenarios below run synthetic
          telemetry through the real analysis so you can see the ML behave when this machine is
          calm. Nothing here describes your computer, nothing is saved, and no model is trained on
          it.
        </div>
      </div>

      {error && <ErrorNotice message={error} />}

      <Card title="Scenario" subtitle="Pick a situation to demonstrate">
        {scenarios.length === 0 ? (
          <EmptyState title="Loading scenarios..." />
        ) : (
          <>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {scenarios.map((scenario) => {
                const isActive = scenario.key === selected;
                return (
                  <button
                    key={scenario.key}
                    onClick={() => setSelected(scenario.key)}
                    className={`text-left p-3 rounded-xl border transition-colors ${
                      isActive
                        ? "border-[#BFDBFE] bg-[#EFF6FF]"
                        : "border-[#E5EAF1] bg-white/60 hover:bg-[#F8FAFC]"
                    }`}
                  >
                    <div
                      className={`text-xs font-semibold ${isActive ? "text-[#2563EB]" : "text-[#172033]"}`}
                    >
                      {scenario.label}
                    </div>
                    <div className="text-[11px] text-[#667085] mt-0.5 leading-relaxed">
                      {scenario.description}
                    </div>
                  </button>
                );
              })}
            </div>

            <div className="flex items-center gap-3 mt-4">
              <button
                onClick={run}
                disabled={busy || !selected}
                className="flex items-center gap-1.5 px-4 py-2 rounded-lg bg-[#2563EB] text-white text-xs font-semibold hover:bg-[#1D4ED8] disabled:opacity-50 transition-colors"
              >
                <Play className="w-3.5 h-3.5" />
                {busy ? "Running..." : "Run simulation"}
              </button>
              {active && <span className="text-[11px] text-[#667085]">{active.label}</span>}
            </div>
          </>
        )}
      </Card>

      {result && (
        <>
          <Card
            title={`Result — ${result.scenario.label}`}
            subtitle={result.disclaimer}
            actions={<Pill tone="warn">Simulated</Pill>}
          >
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-x-6 gap-y-3 text-xs">
              <div>
                <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                  Primary metric
                </div>
                <div className="font-mono text-[#172033] mt-0.5">
                  {metricLabel(result.primary_metric)}
                </div>
              </div>
              <div>
                <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                  Baseline samples
                </div>
                <div className="font-mono text-[#172033] mt-0.5">{result.samples.baseline}</div>
              </div>
              <div>
                <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                  Event samples
                </div>
                <div className="font-mono text-[#172033] mt-0.5">{result.samples.event}</div>
              </div>
              <div>
                <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                  Stored
                </div>
                <div className="font-mono text-[#16A34A] mt-0.5">Nothing</div>
              </div>
            </div>
          </Card>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            <Card title="Threshold adaptation" subtitle="Learned from the calm phase only">
              {result.adaptive_threshold.status !== "proposed" ? (
                <EmptyState title="Not enough synthetic baseline to learn a threshold." />
              ) : (
                <dl className="space-y-1.5 text-xs">
                  <div className="flex justify-between gap-3">
                    <dt className="text-[#667085]">Normal range</dt>
                    <dd className="font-mono text-[#172033]">
                      {formatMetricValue(result.primary_metric, result.adaptive_threshold.normal_low)}
                      {" – "}
                      {formatMetricValue(result.primary_metric, result.adaptive_threshold.normal_high)}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-3">
                    <dt className="text-[#667085]">Warning</dt>
                    <dd className="font-mono text-[#D97706]">
                      {formatMetricValue(
                        result.primary_metric,
                        result.adaptive_threshold.warning_threshold,
                      )}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-3">
                    <dt className="text-[#667085]">Critical</dt>
                    <dd className="font-mono text-[#DC2626]">
                      {formatMetricValue(
                        result.primary_metric,
                        result.adaptive_threshold.critical_threshold,
                      )}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-3">
                    <dt className="text-[#667085]">Samples used</dt>
                    <dd className="font-mono text-[#172033]">
                      {result.adaptive_threshold.sample_count}
                    </dd>
                  </div>
                </dl>
              )}
            </Card>

            <Card title="Anomaly detection" subtitle="A throwaway model fitted on the calm phase">
              {!result.anomaly_detection.available ? (
                <EmptyState title={result.anomaly_detection.detail} />
              ) : (
                <div className="space-y-2 text-xs">
                  <p className="text-[#475467] leading-relaxed">
                    {result.anomaly_detection.detail}
                  </p>
                  <div className="flex flex-wrap gap-2">
                    <Pill tone="neutral">
                      Baseline flagged {result.anomaly_detection.baseline_windows_flagged}/
                      {result.anomaly_detection.baseline_windows}
                    </Pill>
                    <Pill
                      tone={
                        (result.anomaly_detection.event_windows_flagged ?? 0) > 0 ? "bad" : "good"
                      }
                    >
                      Event flagged {result.anomaly_detection.event_windows_flagged}/
                      {result.anomaly_detection.event_windows}
                    </Pill>
                  </div>
                  <p className="text-[10px] text-[#98A2B3]">{result.anomaly_detection.model}</p>
                </div>
              )}
            </Card>

            <Card title="Forecast" subtitle="From the event phase">
              {result.forecast.status !== "forecasted" ? (
                <EmptyState title="Not enough synthetic data to forecast." />
              ) : (
                <div className="space-y-2">
                  <Pill tone={result.forecast.trend === "increasing" ? "warn" : "neutral"}>
                    Trend: {result.forecast.trend}
                  </Pill>
                  <div className="grid grid-cols-3 gap-2 mt-2">
                    {result.forecast.predictions?.map((p) => (
                      <div
                        key={p.horizon_minutes}
                        className="p-2.5 rounded-lg bg-[#F8FAFC] border border-[#E5EAF1]"
                      >
                        <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                          +{p.horizon_minutes}m
                        </div>
                        <div className="font-mono text-sm text-[#172033] mt-0.5">
                          {formatMetricValue(result.primary_metric, p.predicted_value)}
                        </div>
                        <div className="text-[10px] text-[#667085] font-mono">
                          {formatMetricValue(result.primary_metric, p.confidence_low)} –{" "}
                          {formatMetricValue(result.primary_metric, p.confidence_high)}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </Card>

            <Card title="Intelligence fusion" subtitle="Severity after corroboration">
              <div className="space-y-2 text-xs">
                <Pill tone={severityTone(result.fusion.fused_severity)}>
                  {result.fusion.fused_severity}
                </Pill>
                <p className="text-[#475467] leading-relaxed">{result.fusion.explanation}</p>
                <div className="flex flex-wrap gap-1.5">
                  {result.fusion.corroborating_sources.map((source) => (
                    <Pill key={source} tone="info">
                      {source.replace(/_/g, " ")}
                    </Pill>
                  ))}
                </div>
              </div>
            </Card>
          </div>

          {result.application_review.length > 0 && (
            <Card
              title="Application review scoring"
              subtitle="Simulated applications, scored by the real review logic"
            >
              <div className="space-y-2">
                {result.application_review.map((app) => (
                  <div
                    key={app.application_id}
                    className="flex items-start justify-between gap-4 p-3 rounded-xl border border-[#E5EAF1] bg-white/60"
                  >
                    <div className="min-w-0">
                      <div className="text-xs font-semibold text-[#172033]">{app.display_name}</div>
                      <div className="text-[11px] font-mono text-[#667085] mt-0.5">
                        {app.memory_mb.toFixed(1)} MB · {app.cpu_percent.toFixed(1)}% CPU
                      </div>
                      {app.caution_notes.length > 0 && (
                        <ul className="mt-1.5 text-[11px] text-[#92400E] list-disc pl-4 leading-relaxed">
                          {app.caution_notes.map((note, i) => (
                            <li key={i}>{note}</li>
                          ))}
                        </ul>
                      )}
                    </div>
                    <div className="text-right shrink-0">
                      <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                        Review score
                      </div>
                      <div className="font-mono text-xl font-semibold text-[#172033]">
                        {app.review_score}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </Card>
          )}
        </>
      )}
    </div>
  );
}
