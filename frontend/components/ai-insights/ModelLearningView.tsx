"use client";

import { useState } from "react";
import { BrainCircuit, Play } from "lucide-react";
import { api } from "@/lib/api";
import { useMlFeedback, useMlModels, useTrainingStatus } from "@/hooks/useMl";
import { Card, EmptyState, ErrorNotice, Pill, formatTimestamp } from "./shared";

export default function ModelLearningView() {
  const { models, error, loading, reload } = useMlModels();
  const { training } = useTrainingStatus();
  const { feedback } = useMlFeedback();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const retrain = async () => {
    setBusy(true);
    setNotice(null);
    setActionError(null);
    try {
      const res = await api.retrainMlModel();
      setNotice(res.detail);
      await reload();
    } catch (e: unknown) {
      setActionError(e instanceof Error ? e.message : "Could not start training");
    } finally {
      setBusy(false);
    }
  };

  if (error) return <ErrorNotice message={error} />;

  return (
    <div className="space-y-5">
      <Card
        title="Model learning"
        subtitle="Trained models and their provenance"
        actions={
          <button
            onClick={retrain}
            disabled={busy || training?.running}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2563EB] text-white text-xs font-semibold hover:bg-[#1D4ED8] disabled:opacity-50 transition-colors"
          >
            <Play className="w-3.5 h-3.5" />
            {training?.running ? "Training..." : "Retrain now"}
          </button>
        }
      >
        {notice && (
          <div className="mb-4 p-3 rounded-lg border border-[#BFDBFE] bg-[#EFF6FF] text-xs text-[#1E40AF]">
            {notice}
          </div>
        )}
        {actionError && (
          <div className="mb-4">
            <ErrorNotice message={actionError} />
          </div>
        )}

        {training && (
          <div className="mb-4 p-3 rounded-lg border border-[#E5EAF1] bg-[#F8FAFC] text-xs space-y-1">
            <div className="flex items-center gap-2">
              <span className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                Training
              </span>
              {training.running ? (
                <Pill tone="info">Running</Pill>
              ) : (
                <Pill tone="neutral">Idle</Pill>
              )}
            </div>
            {training.last_result && (
              <div className="font-mono text-[11px] text-[#475467]">
                Last run: {training.last_result.status}
                {training.last_result.windows_used != null && (
                  <> · {training.last_result.windows_used} windows used</>
                )}
                {training.last_result.required != null && (
                  <> · {training.last_result.required} required</>
                )}
              </div>
            )}
            {training.last_result?.status === "insufficient_data" && (
              <p className="text-[11px] text-[#667085] leading-relaxed">
                Not enough history has accumulated yet, so no model was created. SYSTEMOS reports this
                rather than training on data too thin to learn from.
              </p>
            )}
            {training.last_error && (
              <div className="text-[11px] text-[#DC2626] font-mono">{training.last_error}</div>
            )}
          </div>
        )}

        {loading && models.length === 0 ? (
          <EmptyState title="Loading models..." />
        ) : models.length === 0 ? (
          <EmptyState
            title="No model has been trained yet"
            detail="Use Retrain now once this machine has accumulated enough telemetry. Until then, the statistical layer continues to run on its own."
          />
        ) : (
          <div className="space-y-3">
            {models.map((model) => (
              <div key={model.model_name} className="p-4 rounded-xl border border-[#E5EAF1] bg-white/60">
                <div className="flex items-center gap-2 mb-3">
                  <BrainCircuit className="w-4 h-4 text-[#2563EB]" />
                  <span className="text-sm font-semibold text-[#172033] font-mono">
                    {model.model_name}
                  </span>
                  <Pill tone={model.status === "active" ? "good" : "warn"}>{model.status}</Pill>
                </div>
                <dl className="grid grid-cols-2 sm:grid-cols-4 gap-x-6 gap-y-2 text-xs">
                  <div>
                    <dt className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                      Algorithm
                    </dt>
                    <dd className="font-mono text-[#172033]">{model.algorithm}</dd>
                  </div>
                  <div>
                    <dt className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                      Version
                    </dt>
                    <dd className="font-mono text-[#172033]">{model.version}</dd>
                  </div>
                  <div>
                    <dt className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                      Training samples
                    </dt>
                    <dd className="font-mono text-[#172033]">
                      {model.training_sample_count ?? "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                      Trained at
                    </dt>
                    <dd className="font-mono text-[#172033]">{formatTimestamp(model.trained_at)}</dd>
                  </div>
                </dl>
                <div className="mt-3 pt-3 border-t border-[#E5EAF1]">
                  <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3] mb-1">
                    Features ({model.feature_list.length})
                  </div>
                  <div className="text-[11px] font-mono text-[#667085] leading-relaxed max-h-24 overflow-y-auto">
                    {model.feature_list.join(", ")}
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>

      <Card
        title="Feedback statistics"
        subtitle="Your decisions are kept separate from model accuracy — declining a suggestion does not mark a prediction wrong"
      >
        {!feedback ? (
          <EmptyState title="Loading feedback..." />
        ) : feedback.statistics.total_decisions === 0 ? (
          <EmptyState
            title="No decisions recorded yet"
            detail="Accepting, keeping open, snoozing or dismissing a suggestion is recorded here and used to stop repeating unwanted suggestions."
          />
        ) : (
          <>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-x-6 gap-y-4 text-xs">
              {[
                ["Total decisions", feedback.statistics.total_decisions],
                ["Accepted", feedback.statistics.accepted],
                ["Declined", feedback.statistics.declined],
                ["Applications", feedback.statistics.applications_with_feedback],
                ["Recommendation decisions", feedback.statistics.recommendation_decisions],
                ["Threshold decisions", feedback.statistics.threshold_decisions],
              ].map(([label, value]) => (
                <div key={String(label)}>
                  <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                    {label}
                  </div>
                  <div className="font-mono text-lg text-[#172033] mt-0.5">{String(value)}</div>
                </div>
              ))}
            </div>

            {Object.keys(feedback.statistics.by_decision).length > 0 && (
              <div className="mt-4 pt-3 border-t border-[#E5EAF1]">
                <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3] mb-2">
                  By decision
                </div>
                <div className="flex flex-wrap gap-2">
                  {Object.entries(feedback.statistics.by_decision).map(([decision, count]) => (
                    <Pill key={decision} tone="neutral">
                      {decision.replace(/_/g, " ")}: {count}
                    </Pill>
                  ))}
                </div>
              </div>
            )}
          </>
        )}
      </Card>
    </div>
  );
}
