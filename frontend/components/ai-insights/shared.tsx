"use client";

import type { ReactNode } from "react";
import { AlertTriangle, Hourglass, Info } from "lucide-react";

/**
 * Shared primitives for the AI Insights views, using the same light
 * glass-card language as the rest of the dashboard.
 *
 * `CalibratingNotice` and `EmptyState` exist so these views can be honest
 * about having nothing to show. Nothing here renders a placeholder number:
 * if the backend has no value, the UI says so rather than inventing one.
 */

export function Card({
  title,
  subtitle,
  actions,
  children,
  className = "",
}: {
  title?: string;
  subtitle?: string;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={`liquid-glass-card p-5 ${className}`}>
      {(title || actions) && (
        <div className="flex items-start justify-between gap-3 mb-4">
          <div>
            {title && (
              <h3 className="text-sm font-semibold text-[#172033] tracking-tight">{title}</h3>
            )}
            {subtitle && <p className="text-xs text-[#667085] mt-0.5">{subtitle}</p>}
          </div>
          {actions}
        </div>
      )}
      {children}
    </div>
  );
}

export function StatTile({
  label,
  value,
  hint,
  tone = "neutral",
}: {
  label: string;
  value: ReactNode;
  hint?: string;
  tone?: "neutral" | "good" | "warn" | "bad";
}) {
  const toneClass = {
    neutral: "text-[#172033]",
    good: "text-[#16A34A]",
    warn: "text-[#D97706]",
    bad: "text-[#DC2626]",
  }[tone];

  return (
    <div className="liquid-glass-card p-4">
      <div className="text-[10px] font-bold uppercase tracking-wider text-[#98A2B3]">{label}</div>
      <div className={`mt-1.5 font-mono text-2xl font-semibold ${toneClass}`}>{value}</div>
      {hint && <div className="text-[11px] text-[#667085] mt-1 leading-snug">{hint}</div>}
    </div>
  );
}

/** For a value the backend has not measured. Never shows 0 as a stand-in. */
export function NotMeasured({ reason }: { reason?: string }) {
  return (
    <span className="text-[#98A2B3] font-sans text-sm font-normal" title={reason}>
      Not measured
    </span>
  );
}

export function Pill({
  children,
  tone = "neutral",
}: {
  children: ReactNode;
  tone?: "neutral" | "good" | "warn" | "bad" | "info";
}) {
  const classes = {
    neutral: "bg-[#F1F4F8] text-[#667085] border-[#E5EAF1]",
    good: "bg-[#F0FDF4] text-[#16A34A] border-[#BBF7D0]",
    warn: "bg-[#FFFBEB] text-[#D97706] border-[#FDE68A]",
    bad: "bg-[#FEF2F2] text-[#DC2626] border-[#FECACA]",
    info: "bg-[#EFF6FF] text-[#2563EB] border-[#BFDBFE]",
  }[tone];

  return (
    <span
      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md border text-[11px] font-medium font-mono ${classes}`}
    >
      {children}
    </span>
  );
}

export type Tone = "neutral" | "good" | "warn" | "bad" | "info";

export function severityTone(severity?: string | null): Tone {
  switch ((severity || "").toUpperCase()) {
    case "HIGH":
      return "bad";
    case "MEDIUM":
      return "warn";
    case "LOW":
      return "info";
    default:
      return "neutral";
  }
}

export function EmptyState({ title, detail }: { title: string; detail?: string }) {
  return (
    <div className="flex flex-col items-center justify-center text-center py-10 px-4">
      <Info className="w-5 h-5 text-[#98A2B3] mb-2" />
      <div className="text-sm font-medium text-[#475467]">{title}</div>
      {detail && <div className="text-xs text-[#667085] mt-1 max-w-md leading-relaxed">{detail}</div>}
    </div>
  );
}

export function CalibratingNotice({
  minimumWindows,
  detail,
}: {
  minimumWindows?: number;
  detail?: string;
}) {
  return (
    <div className="flex items-start gap-3 p-4 rounded-xl border border-[#BFDBFE] bg-[#EFF6FF]">
      <Hourglass className="w-4 h-4 text-[#2563EB] mt-0.5 shrink-0" />
      <div className="text-xs text-[#1E40AF] leading-relaxed">
        <div className="font-semibold text-[#1D4ED8]">Still calibrating</div>
        {detail ||
          "SYSTEMOS has not yet observed enough of this machine's behaviour to train a model. The existing statistical monitoring continues to run normally in the meantime."}
        {minimumWindows != null && (
          <span>
            {" "}
            A model needs at least{" "}
            <span className="font-mono font-semibold">{minimumWindows}</span> aggregated windows of
            history.
          </span>
        )}
      </div>
    </div>
  );
}

export function ErrorNotice({ message }: { message: string }) {
  return (
    <div className="flex items-start gap-3 p-4 rounded-xl border border-[#FECACA] bg-[#FEF2F2]">
      <AlertTriangle className="w-4 h-4 text-[#DC2626] mt-0.5 shrink-0" />
      <div className="text-xs text-[#991B1B] leading-relaxed">{message}</div>
    </div>
  );
}

export function metricLabel(metric: string): string {
  const labels: Record<string, string> = {
    cpu_percent: "CPU",
    ram_percent: "RAM",
    disk_read_bytes: "Disk read",
    disk_write_bytes: "Disk write",
    network_sent_bytes: "Network sent",
    network_recv_bytes: "Network received",
  };
  return labels[metric] || metric;
}

/** Percent metrics are shown as %, byte-rate metrics as bytes/s. */
export function formatMetricValue(metric: string, value: number | null | undefined): string {
  if (value == null) return "—";
  if (metric.endsWith("_percent")) return `${value.toFixed(1)}%`;
  if (value >= 1024 * 1024) return `${(value / (1024 * 1024)).toFixed(1)} MB/s`;
  if (value >= 1024) return `${(value / 1024).toFixed(1)} KB/s`;
  return `${value.toFixed(0)} B/s`;
}

export function formatTimestamp(ts?: number | null): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString();
}

export function formatRelative(ts?: number | null): string {
  if (!ts) return "—";
  const seconds = Math.max(0, Date.now() / 1000 - ts);
  if (seconds < 60) return `${Math.round(seconds)}s ago`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)}h ago`;
  return `${Math.round(seconds / 86400)}d ago`;
}
