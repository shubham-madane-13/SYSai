"use client";

import { useState } from "react";
import {
  AlertTriangle,
  BellOff,
  Clock,
  ShieldCheck,
  ShieldAlert,
  X,
  XCircle,
} from "lucide-react";
import { api } from "@/lib/api";
import { useApplicationRecommendations } from "@/hooks/useMl";
import type { ApplicationRecommendation, ClosureOutcome, RecommendationDecision } from "@/types";
import { Card, EmptyState, ErrorNotice, Pill, formatRelative } from "./shared";

function safetyPill(tier?: string | null) {
  switch (tier) {
    case "safe_to_review":
      return (
        <Pill tone="good">
          <ShieldCheck className="w-3 h-3" /> Safe to review
        </Pill>
      );
    case "review_with_caution":
      return (
        <Pill tone="warn">
          <ShieldAlert className="w-3 h-3" /> Review with caution
        </Pill>
      );
    case "protected_system":
      return (
        <Pill tone="bad">
          <ShieldAlert className="w-3 h-3" /> Protected
        </Pill>
      );
    default:
      return (
        <Pill tone="neutral">
          <ShieldAlert className="w-3 h-3" /> {tier || "Uncertain"}
        </Pill>
      );
  }
}

/**
 * Permission confirmation modal. Closure is never one click from the list:
 * the user has to see the safety tier, the caveats and what SYSTEMOS will
 * actually do (ask the application to close, not force it) before approving.
 */
function CloseConfirmModal({
  recommendation,
  onCancel,
  onConfirm,
  busy,
}: {
  recommendation: ApplicationRecommendation;
  onCancel: () => void;
  onConfirm: () => void;
  busy: boolean;
}) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-[#0F172A]/40 backdrop-blur-sm">
      <div className="liquid-glass-card max-w-lg w-full p-6 bg-white">
        <div className="flex items-start justify-between gap-4 mb-4">
          <div>
            <h3 className="text-base font-semibold text-[#172033]">
              Ask {recommendation.display_name || recommendation.application_id} to close?
            </h3>
            <p className="text-xs text-[#667085] mt-1">
              SYSTEMOS will send a normal close request, exactly like clicking the window&apos;s close
              button.
            </p>
          </div>
          <button
            onClick={onCancel}
            disabled={busy}
            className="p-1 rounded-lg text-[#98A2B3] hover:bg-[#F1F4F8] disabled:opacity-50"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="space-y-3 text-xs">
          <div className="flex items-center gap-2">
            {safetyPill(recommendation.safety_tier)}
            <Pill tone="neutral">PID {recommendation.pid ?? "—"}</Pill>
            <Pill tone="info">Review score {recommendation.review_score}</Pill>
          </div>

          <div className="p-3 rounded-lg bg-[#F8FAFC] border border-[#E5EAF1] space-y-2">
            <p className="text-[#475467] leading-relaxed">
              The application decides what happens next. If it has unsaved work it can show its own
              save prompt, and if it stays open SYSTEMOS reports that and stops —{" "}
              <span className="font-semibold">it will never force the application to quit.</span>
            </p>
          </div>

          {(recommendation.reasoning?.caution_notes?.length ?? 0) > 0 && (
            <div className="p-3 rounded-lg border border-[#FDE68A] bg-[#FFFBEB]">
              <div className="flex items-center gap-1.5 text-[11px] font-semibold text-[#92400E] mb-1.5">
                <AlertTriangle className="w-3.5 h-3.5" />
                Before you confirm
              </div>
              <ul className="space-y-1 text-[11px] text-[#92400E] leading-relaxed list-disc pl-4">
                {recommendation.reasoning.caution_notes!.map((note, i) => (
                  <li key={i}>{note}</li>
                ))}
              </ul>
            </div>
          )}
        </div>

        <div className="flex items-center justify-end gap-2 mt-5">
          <button
            onClick={onCancel}
            disabled={busy}
            className="px-4 py-2 rounded-lg border border-[#E5EAF1] text-xs font-medium text-[#475467] hover:bg-[#F8FAFC] disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            onClick={onConfirm}
            disabled={busy}
            className="px-4 py-2 rounded-lg bg-[#2563EB] text-white text-xs font-semibold hover:bg-[#1D4ED8] disabled:opacity-50"
          >
            {busy ? "Requesting..." : "Approve and request close"}
          </button>
        </div>
      </div>
    </div>
  );
}

function OutcomeBanner({ outcome }: { outcome: ClosureOutcome }) {
  const tone = outcome.closed
    ? "border-[#BBF7D0] bg-[#F0FDF4] text-[#15803D]"
    : outcome.result.startsWith("refused")
      ? "border-[#FECACA] bg-[#FEF2F2] text-[#991B1B]"
      : "border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]";

  return (
    <div className={`p-4 rounded-xl border text-xs leading-relaxed ${tone}`}>
      <div className="font-semibold mb-1">
        {outcome.closed ? "Application closed" : "Not closed"}
        {outcome.refusal_code && (
          <span className="font-mono font-normal"> ({outcome.refusal_code})</span>
        )}
      </div>
      <p>{outcome.detail}</p>
      {outcome.measured_outcome?.available && (
        <div className="mt-2 pt-2 border-t border-current/20 space-y-0.5 font-mono text-[11px]">
          {outcome.measured_outcome.application_memory_released_mb != null && (
            <div>
              Application footprint released:{" "}
              {outcome.measured_outcome.application_memory_released_mb} MB
            </div>
          )}
          {outcome.measured_outcome.ram_percent_change != null && (
            <div>
              System RAM change: {outcome.measured_outcome.ram_percent_change > 0 ? "+" : ""}
              {outcome.measured_outcome.ram_percent_change}%
            </div>
          )}
          <div className="font-sans opacity-80">{outcome.measured_outcome.note}</div>
        </div>
      )}
    </div>
  );
}

export default function ApplicationOptimizationView() {
  const { recommendations, error, loading, reload } = useApplicationRecommendations();
  const [confirming, setConfirming] = useState<ApplicationRecommendation | null>(null);
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<ClosureOutcome | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const decide = async (id: number, decision: RecommendationDecision) => {
    setBusy(true);
    setActionError(null);
    try {
      await api.submitRecommendationFeedback(id, decision);
      await reload();
    } catch (e: unknown) {
      setActionError(e instanceof Error ? e.message : "Could not record your decision");
    } finally {
      setBusy(false);
    }
  };

  const confirmClose = async () => {
    if (!confirming) return;
    setBusy(true);
    setActionError(null);
    try {
      // Approval is recorded first; the closure endpoint refuses to act on
      // anything that is not an accepted recommendation.
      await api.submitRecommendationFeedback(confirming.id, "accepted");
      setOutcome(await api.requestApplicationClose(confirming.id));
      setConfirming(null);
      await reload();
    } catch (e: unknown) {
      setActionError(e instanceof Error ? e.message : "Close request failed");
    } finally {
      setBusy(false);
    }
  };

  if (error) return <ErrorNotice message={error} />;

  return (
    <div className="space-y-5">
      {outcome && <OutcomeBanner outcome={outcome} />}
      {actionError && <ErrorNotice message={actionError} />}

      <Card
        title="Application optimization"
        subtitle="Suggestions for review, scored from idle time, footprint and anomaly attribution"
      >
        {loading && recommendations.length === 0 ? (
          <EmptyState title="Loading suggestions..." />
        ) : recommendations.length === 0 ? (
          <EmptyState
            title="No applications currently suggested for review"
            detail="Applications appear here when they have been out of the foreground for a while while holding significant resources. Protected and system processes are never suggested."
          />
        ) : (
          <div className="space-y-3">
            {recommendations.map((rec) => (
              <div key={rec.id} className="p-4 rounded-xl border border-[#E5EAF1] bg-white/60">
                <div className="flex items-start justify-between gap-4 flex-wrap">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-sm font-semibold text-[#172033]">
                        {rec.display_name || rec.application_id}
                      </span>
                      {safetyPill(rec.safety_tier)}
                      {rec.reasoning?.is_anomaly_attributed && (
                        <Pill tone="bad">Linked to an active anomaly</Pill>
                      )}
                    </div>
                    {rec.reasoning?.what_is_happening && (
                      <p className="text-xs text-[#667085] mt-1.5 leading-relaxed">
                        {rec.reasoning.what_is_happening}
                      </p>
                    )}
                    {rec.reasoning?.resource_footprint && (
                      <p className="text-[11px] font-mono text-[#475467] mt-1">
                        {rec.reasoning.resource_footprint}
                      </p>
                    )}
                  </div>

                  <div className="text-right shrink-0">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">
                      Review score
                    </div>
                    <div className="font-mono text-2xl font-semibold text-[#172033]">
                      {rec.review_score}
                    </div>
                    <div className="text-[10px] text-[#98A2B3]">suitability, not certainty</div>
                  </div>
                </div>

                {rec.reasoning?.contributing_factors && (
                  <div className="mt-3 pt-3 border-t border-[#E5EAF1]">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3] mb-1.5">
                      Why this score
                    </div>
                    <div className="flex flex-wrap gap-3 text-[11px] font-mono text-[#667085]">
                      {Object.entries(rec.reasoning.contributing_factors).map(([key, value]) => (
                        <span key={key}>
                          {key.replace(/_/g, " ")}:{" "}
                          <span className="text-[#172033]">{value}</span>
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                {(rec.reasoning?.caution_notes?.length ?? 0) > 0 && (
                  <ul className="mt-3 space-y-1 text-[11px] text-[#92400E] leading-relaxed list-disc pl-4">
                    {rec.reasoning.caution_notes!.map((note, i) => (
                      <li key={i}>{note}</li>
                    ))}
                  </ul>
                )}

                <div className="flex items-center gap-2 mt-4 flex-wrap">
                  <button
                    onClick={() => {
                      setOutcome(null);
                      setConfirming(rec);
                    }}
                    disabled={busy}
                    className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2563EB] text-white text-xs font-semibold hover:bg-[#1D4ED8] disabled:opacity-50 transition-colors"
                  >
                    <XCircle className="w-3.5 h-3.5" />
                    Allow closure
                  </button>
                  <button
                    onClick={() => decide(rec.id, "kept_open")}
                    disabled={busy}
                    className="px-3 py-1.5 rounded-lg border border-[#E5EAF1] text-xs font-medium text-[#475467] hover:bg-[#F8FAFC] disabled:opacity-50 transition-colors"
                  >
                    Keep open
                  </button>
                  <button
                    onClick={() => decide(rec.id, "snoozed")}
                    disabled={busy}
                    className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[#E5EAF1] text-xs font-medium text-[#475467] hover:bg-[#F8FAFC] disabled:opacity-50 transition-colors"
                  >
                    <Clock className="w-3.5 h-3.5" />
                    Remind me later
                  </button>
                  <button
                    onClick={() => decide(rec.id, "never_suggest")}
                    disabled={busy}
                    className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[#E5EAF1] text-xs font-medium text-[#475467] hover:bg-[#F8FAFC] disabled:opacity-50 transition-colors"
                  >
                    <BellOff className="w-3.5 h-3.5" />
                    Never suggest again
                  </button>
                  <span className="text-[11px] text-[#98A2B3] font-mono ml-auto">
                    suggested {formatRelative(rec.created_at)}
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>

      {confirming && (
        <CloseConfirmModal
          recommendation={confirming}
          busy={busy}
          onCancel={() => setConfirming(null)}
          onConfirm={confirmClose}
        />
      )}
    </div>
  );
}
