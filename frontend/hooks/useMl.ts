"use client";

import { useCallback, useState } from "react";
import { api } from "@/lib/api";
import { usePolling } from "@/hooks/usePolling";
import type {
  ApplicationRecommendation,
  FeedbackResponse,
  HealthScoreResponse,
  MlAnomaly,
  MlModelMetadata,
  MlOverview,
  MlPredictionsResponse,
  MlSettings,
  OptimizationStatistics,
  ThresholdsResponse,
  TrainingStatus,
} from "@/types";

/**
 * ML views poll more slowly than live telemetry: model output changes on the
 * order of minutes, not every 3-second sample, and several of these endpoints
 * do real work (threshold maths, health scoring) that shouldn't be re-run
 * needlessly.
 */

function useMlResource<T>(
  fetcher: () => Promise<T>,
  intervalMs: number,
  label: string,
) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const fetchData = useCallback(async () => {
    try {
      setData(await fetcher());
      setError(null);
    } catch (e: unknown) {
      setData(null);
      setError(e instanceof Error ? e.message : `${label} unavailable`);
    } finally {
      setLoading(false);
    }
  }, [fetcher, label]);

  const refresh = usePolling(fetchData, intervalMs);
  return { data, error, loading, refresh, reload: fetchData };
}

export function useMlOverview(intervalMs = 15000) {
  const fetcher = useCallback(() => api.getMlOverview(), []);
  const { data, ...rest } = useMlResource<MlOverview>(fetcher, intervalMs, "AI overview");
  return { overview: data, ...rest };
}

export function useMlThresholds(intervalMs = 20000) {
  const fetcher = useCallback(() => api.getMlThresholds(), []);
  const { data, ...rest } = useMlResource<ThresholdsResponse>(
    fetcher, intervalMs, "Adaptive thresholds",
  );
  return { thresholds: data, ...rest };
}

export function useMlAnomalies(intervalMs = 15000, limit = 50) {
  const fetcher = useCallback(() => api.getMlAnomalies(limit), [limit]);
  const { data, ...rest } = useMlResource(fetcher, intervalMs, "ML anomalies");
  const anomalies: MlAnomaly[] = data?.anomalies ?? [];
  return { anomalies, count: data?.count ?? 0, ...rest };
}

export function useMlPredictions(intervalMs = 20000) {
  const fetcher = useCallback(() => api.getMlPredictions(), []);
  const { data, ...rest } = useMlResource<MlPredictionsResponse>(
    fetcher, intervalMs, "Predictions",
  );
  return { predictions: data, ...rest };
}

export function useApplicationRecommendations(intervalMs = 15000, limit = 20) {
  const fetcher = useCallback(() => api.getApplicationRecommendations(limit), [limit]);
  const { data, ...rest } = useMlResource(fetcher, intervalMs, "Application recommendations");
  const recommendations: ApplicationRecommendation[] = data?.recommendations ?? [];
  return { recommendations, ...rest };
}

export function useHealthScore(intervalMs = 20000) {
  const fetcher = useCallback(() => api.getHealthScore(), []);
  const { data, ...rest } = useMlResource<HealthScoreResponse>(
    fetcher, intervalMs, "Health score",
  );
  return { healthScore: data, ...rest };
}

export function useOptimizationStatistics(intervalMs = 30000) {
  const fetcher = useCallback(() => api.getOptimizationStatistics(), []);
  const { data, ...rest } = useMlResource<OptimizationStatistics>(
    fetcher, intervalMs, "Optimization statistics",
  );
  return { statistics: data, ...rest };
}

export function useMlModels(intervalMs = 30000) {
  const fetcher = useCallback(() => api.getMlModels(), []);
  const { data, ...rest } = useMlResource(fetcher, intervalMs, "Models");
  const models: MlModelMetadata[] = data?.models ?? [];
  return { models, ...rest };
}

export function useMlFeedback(intervalMs = 30000) {
  const fetcher = useCallback(() => api.getMlFeedback(), []);
  const { data, ...rest } = useMlResource<FeedbackResponse>(fetcher, intervalMs, "Feedback");
  return { feedback: data, ...rest };
}

export function useTrainingStatus(intervalMs = 5000) {
  const fetcher = useCallback(() => api.getTrainingStatus(), []);
  const { data, ...rest } = useMlResource<TrainingStatus>(
    fetcher, intervalMs, "Training status",
  );
  return { training: data, ...rest };
}

/** Settings are loaded once and saved explicitly, matching the Settings page. */
export function useMlSettings() {
  const [settings, setSettings] = useState<MlSettings | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    try {
      setSettings(await api.getMlSettings());
      setError(null);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "ML settings unavailable");
    } finally {
      setLoading(false);
    }
  }, []);

  const save = useCallback(async (body: Record<string, unknown>) => {
    const res = await api.updateMlSettings(body);
    setSettings(res.current);
    return res.current;
  }, []);

  return { settings, error, loading, load, save, setSettings };
}
