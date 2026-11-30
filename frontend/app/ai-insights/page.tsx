"use client";

import { useState } from "react";
import {
  BrainCircuit,
  FlaskConical,
  Gauge,
  LayoutDashboard,
  Settings2,
  Sliders,
  Sparkles,
  TrendingUp,
} from "lucide-react";
import TopBar from "@/components/layout/TopBar";
import AdaptiveThresholdsView from "@/components/ai-insights/AdaptiveThresholdsView";
import AiOverviewView from "@/components/ai-insights/AiOverviewView";
import AnomalyIntelligenceView from "@/components/ai-insights/AnomalyIntelligenceView";
import ApplicationOptimizationView from "@/components/ai-insights/ApplicationOptimizationView";
import ModelLearningView from "@/components/ai-insights/ModelLearningView";
import MlSettingsView from "@/components/ai-insights/MlSettingsView";
import PredictiveAnalyticsView from "@/components/ai-insights/PredictiveAnalyticsView";
import SimulationView from "@/components/ai-insights/SimulationView";

const TABS = [
  { key: "overview", label: "AI Overview", icon: LayoutDashboard, Component: AiOverviewView },
  { key: "thresholds", label: "Adaptive Thresholds", icon: Sliders, Component: AdaptiveThresholdsView },
  { key: "anomalies", label: "Anomaly Intelligence", icon: Sparkles, Component: AnomalyIntelligenceView },
  { key: "predictions", label: "Predictive Analytics", icon: TrendingUp, Component: PredictiveAnalyticsView },
  { key: "applications", label: "Application Optimization", icon: Gauge, Component: ApplicationOptimizationView },
  { key: "models", label: "Model Learning", icon: BrainCircuit, Component: ModelLearningView },
  { key: "simulation", label: "Simulation", icon: FlaskConical, Component: SimulationView },
  { key: "settings", label: "ML Settings", icon: Settings2, Component: MlSettingsView },
] as const;

export default function AiInsightsPage() {
  const [active, setActive] = useState<string>(TABS[0].key);
  const ActiveView = (TABS.find((t) => t.key === active) ?? TABS[0]).Component;

  return (
    <div className="flex-1 flex flex-col min-w-0 bg-[#FAFCFF]">
      <TopBar title="AI Insights" subtitle="Adaptive Machine Intelligence" />

      <main className="flex-1 px-6 sm:px-8 lg:px-10 py-8 max-w-[1440px] w-full mx-auto space-y-6 animate-fade-in-up">
        <nav className="flex flex-wrap gap-1.5" aria-label="AI Insights sections">
          {TABS.map(({ key, label, icon: Icon }) => {
            const isActive = key === active;
            return (
              <button
                key={key}
                onClick={() => setActive(key)}
                aria-current={isActive ? "page" : undefined}
                className={`flex items-center gap-2 px-3 py-2 rounded-xl text-xs font-medium transition-all duration-200 border ${
                  isActive
                    ? "bg-[#EFF6FF] text-[#2563EB] font-semibold border-[#BFDBFE]/80 shadow-xs"
                    : "text-[#667085] hover:text-[#172033] hover:bg-[#F8FAFC] border-transparent"
                }`}
              >
                <Icon className={`w-3.5 h-3.5 ${isActive ? "text-[#2563EB]" : "text-[#98A2B3]"}`} />
                {label}
              </button>
            );
          })}
        </nav>

        <ActiveView />
      </main>
    </div>
  );
}
