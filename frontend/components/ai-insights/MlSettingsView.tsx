"use client";

import { useEffect, useState } from "react";
import { RotateCcw, Save, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { useMlSettings } from "@/hooks/useMl";
import { Card, EmptyState, ErrorNotice } from "./shared";

function Toggle({
  label,
  description,
  checked,
  onChange,
}: {
  label: string;
  description: string;
  checked: boolean;
  onChange: (value: boolean) => void;
}) {
  return (
    <label className="flex items-start justify-between gap-4 cursor-pointer py-3">
      <div className="min-w-0">
        <div className="text-sm font-medium text-[#172033]">{label}</div>
        <div className="text-xs text-[#667085] mt-0.5 leading-relaxed">{description}</div>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        onClick={() => onChange(!checked)}
        className={`relative shrink-0 w-11 h-6 rounded-full transition-colors ${
          checked ? "bg-[#2563EB]" : "bg-[#CBD5E1]"
        }`}
      >
        <span
          className={`absolute top-0.5 left-0.5 w-5 h-5 rounded-full bg-white shadow-sm transition-transform ${
            checked ? "translate-x-5" : ""
          }`}
        />
      </button>
    </label>
  );
}

function NumberField({
  label,
  description,
  value,
  min,
  max,
  suffix,
  onChange,
}: {
  label: string;
  description: string;
  value: number;
  min: number;
  max: number;
  suffix: string;
  onChange: (value: number) => void;
}) {
  return (
    <div className="py-3">
      <label className="block">
        <div className="text-sm font-medium text-[#172033]">{label}</div>
        <div className="text-xs text-[#667085] mt-0.5 mb-2 leading-relaxed">{description}</div>
        <div className="flex items-center gap-2">
          <input
            type="number"
            value={value}
            min={min}
            max={max}
            onChange={(e) => onChange(Number(e.target.value))}
            className="w-28 px-3 py-1.5 rounded-lg border border-[#E5EAF1] bg-white font-mono text-sm text-[#172033] focus:outline-none focus:border-[#2563EB]"
          />
          <span className="text-xs text-[#667085]">{suffix}</span>
          <span className="text-[11px] text-[#98A2B3] font-mono">
            ({min}–{max})
          </span>
        </div>
      </label>
    </div>
  );
}

export default function MlSettingsView() {
  const { settings, error, loading, load, save, setSettings } = useMlSettings();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [exclusionInput, setExclusionInput] = useState("");

  useEffect(() => {
    void load();
  }, [load]);

  const persist = async (body: Record<string, unknown>, successText: string) => {
    setBusy(true);
    setNotice(null);
    setActionError(null);
    try {
      await save(body);
      setNotice(successText);
    } catch (e: unknown) {
      setActionError(e instanceof Error ? e.message : "Could not save settings");
      await load();
    } finally {
      setBusy(false);
    }
  };

  const resetPreferences = async () => {
    setBusy(true);
    setNotice(null);
    setActionError(null);
    try {
      const res = await api.resetMlPreferences();
      setNotice(
        `Cleared ${res.feedback_rows_cleared} recorded decision(s) and ${res.suppressions_cleared} suppression(s). ${res.note}`,
      );
    } catch (e: unknown) {
      setActionError(e instanceof Error ? e.message : "Could not reset preferences");
    } finally {
      setBusy(false);
    }
  };

  if (error) return <ErrorNotice message={error} />;
  if (loading && !settings) return <EmptyState title="Loading ML settings..." />;
  if (!settings) return <EmptyState title="ML settings unavailable." />;

  return (
    <div className="space-y-5">
      {notice && (
        <div className="p-3 rounded-lg border border-[#BBF7D0] bg-[#F0FDF4] text-xs text-[#15803D] leading-relaxed">
          {notice}
        </div>
      )}
      {actionError && <ErrorNotice message={actionError} />}

      <Card title="Machine learning" subtitle="Changes take effect immediately, without a restart">
        <div className="divide-y divide-[#E5EAF1]">
          <Toggle
            label="Enable machine learning"
            description="When disabled, the ML layer stops entirely. Statistical monitoring, diagnosis and the rest of the dashboard keep working exactly as before."
            checked={settings.ml_enabled}
            onChange={(value) =>
              persist({ ml_enabled: value }, value ? "Machine learning enabled." : "Machine learning disabled.")
            }
          />
          <Toggle
            label="Adaptive thresholds"
            description="Learn per-machine normal ranges from history. Proposals still require your approval before they are used."
            checked={settings.ml_adaptive_thresholds_enabled}
            onChange={(value) =>
              persist(
                { ml_adaptive_thresholds_enabled: value },
                value ? "Adaptive thresholds enabled." : "Adaptive thresholds disabled.",
              )
            }
          />
        </div>
      </Card>

      <Card title="Forecasting and training">
        <div className="divide-y divide-[#E5EAF1]">
          <NumberField
            label="Forecast horizon"
            description="How far ahead the Predictive Analytics view looks."
            value={settings.ml_forecast_horizon_minutes}
            min={1}
            max={120}
            suffix="minutes"
            onChange={(value) =>
              setSettings({ ...settings, ml_forecast_horizon_minutes: value })
            }
          />
          <NumberField
            label="Retraining frequency"
            description="How often the model should be refreshed. Training always runs in the background, one job at a time."
            value={settings.ml_retrain_frequency_hours}
            min={0.5}
            max={720}
            suffix="hours"
            onChange={(value) => setSettings({ ...settings, ml_retrain_frequency_hours: value })}
          />
          <NumberField
            label="Idle duration before review"
            description="How long an application must be out of the foreground before it can be suggested for review. This is the same setting used elsewhere in SYSTEMOS, not a separate one."
            value={settings.idle_suggestion_threshold_minutes}
            min={1}
            max={1440}
            suffix="minutes"
            onChange={(value) =>
              setSettings({ ...settings, idle_suggestion_threshold_minutes: value })
            }
          />
        </div>
        <div className="flex justify-end pt-4">
          <button
            onClick={() =>
              persist(
                {
                  ml_forecast_horizon_minutes: settings.ml_forecast_horizon_minutes,
                  ml_retrain_frequency_hours: settings.ml_retrain_frequency_hours,
                  idle_suggestion_threshold_minutes: settings.idle_suggestion_threshold_minutes,
                },
                "Saved.",
              )
            }
            disabled={busy}
            className="flex items-center gap-1.5 px-4 py-2 rounded-lg bg-[#2563EB] text-white text-xs font-semibold hover:bg-[#1D4ED8] disabled:opacity-50 transition-colors"
          >
            <Save className="w-3.5 h-3.5" />
            Save values
          </button>
        </div>
      </Card>

      <Card
        title="Application exclusions"
        subtitle="Excluded applications are never scored or suggested for review"
      >
        {settings.ml_excluded_applications.length === 0 ? (
          <p className="text-xs text-[#667085]">No applications are excluded.</p>
        ) : (
          <div className="space-y-2 mb-3">
            {settings.ml_excluded_applications.map((appId) => (
              <div
                key={appId}
                className="flex items-center justify-between gap-3 p-2.5 rounded-lg border border-[#E5EAF1] bg-white/60"
              >
                <span className="font-mono text-xs text-[#172033] truncate">{appId}</span>
                <button
                  onClick={() =>
                    persist(
                      {
                        ml_excluded_applications: settings.ml_excluded_applications.filter(
                          (a) => a !== appId,
                        ),
                      },
                      `Removed ${appId} from exclusions.`,
                    )
                  }
                  disabled={busy}
                  className="p-1.5 rounded-lg text-[#98A2B3] hover:bg-[#FEF2F2] hover:text-[#DC2626] disabled:opacity-50 transition-colors"
                  title="Remove exclusion"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            ))}
          </div>
        )}

        <div className="flex items-center gap-2 mt-3">
          <input
            type="text"
            value={exclusionInput}
            placeholder="application id (e.g. app:chrome)"
            onChange={(e) => setExclusionInput(e.target.value)}
            className="flex-1 px-3 py-1.5 rounded-lg border border-[#E5EAF1] bg-white font-mono text-xs text-[#172033] focus:outline-none focus:border-[#2563EB]"
          />
          <button
            onClick={() => {
              const value = exclusionInput.trim();
              if (!value) return;
              void persist(
                {
                  ml_excluded_applications: [...settings.ml_excluded_applications, value],
                },
                `Excluded ${value}.`,
              ).then(() => setExclusionInput(""));
            }}
            disabled={busy || exclusionInput.trim() === ""}
            className="px-3 py-1.5 rounded-lg border border-[#E5EAF1] text-xs font-medium text-[#475467] hover:bg-[#F8FAFC] disabled:opacity-50 transition-colors"
          >
            Add exclusion
          </button>
        </div>
      </Card>

      <Card title="Learned preferences" subtitle="Decisions SYSTEMOS has recorded about your applications">
        <p className="text-xs text-[#667085] leading-relaxed mb-4">
          Resetting clears your recorded decisions and lifts any &quot;never suggest again&quot; and
          snooze suppressions, so behaviour returns to default. Trained models, anomaly history and
          measured optimization outcomes are not affected.
        </p>
        <button
          onClick={resetPreferences}
          disabled={busy}
          className="flex items-center gap-1.5 px-4 py-2 rounded-lg border border-[#FECACA] text-xs font-semibold text-[#DC2626] hover:bg-[#FEF2F2] disabled:opacity-50 transition-colors"
        >
          <RotateCcw className="w-3.5 h-3.5" />
          Reset learned preferences
        </button>
      </Card>
    </div>
  );
}
