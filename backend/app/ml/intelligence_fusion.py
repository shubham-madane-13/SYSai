"""
ml/intelligence_fusion.py – Combines the ML and statistical intelligence
layers into one corroborated verdict (Phase 4 Capability 2).

The governing rule is the spec's: "Do not make critical alerts depend on a
single isolated model prediction." So severity here is driven by *how many
independent sources agree*, not by how confident any one of them is. An
Isolation Forest score on its own - however extreme - can never produce a
high-severity alert; it is reported as an uncorroborated signal until the
statistical layer, persistence, a diagnosis rule, or process attribution
backs it up.

Five sources are considered, matching the spec's list:
  * ML anomaly score            (ml/anomaly_model.py)
  * statistical anomaly evidence (diagnosis/anomaly.py)
  * persistence                  (diagnosis/persistence.py)
  * process attribution          (diagnosis/attribution.py)
  * root-cause diagnosis         (diagnosis/rules.py)

Pure functions only: the caller gathers the inputs and persists the result.
"""

from typing import Optional

SEVERITY_NONE = "none"
SEVERITY_LOW = "LOW"
SEVERITY_MEDIUM = "MEDIUM"
SEVERITY_HIGH = "HIGH"

SOURCE_ML = "ml_anomaly"
SOURCE_STATISTICAL = "statistical_anomaly"
SOURCE_PERSISTENCE = "persistence"
SOURCE_DIAGNOSIS_RULE = "diagnosis_rule"
SOURCE_ATTRIBUTION = "process_attribution"


def fuse(ml_result: Optional[dict], statistical_context: Optional[dict] = None) -> dict:
    """
    Fuse one cycle's ML result with that cycle's statistical context.

    `ml_result` is ml/anomaly_model.score()'s output, or None when the model
    isn't trained yet. `statistical_context` carries what services/pipeline.py
    already computed this cycle:
        anomalous_metrics: list[str]
        sustained_metrics: list[str]
        fired_rule_ids:    list[str]
        fired_event_ids:   list[int]
        attributed_process: str | None
    """
    context = statistical_context or {}
    anomalous_metrics = list(context.get("anomalous_metrics") or [])
    sustained_metrics = list(context.get("sustained_metrics") or [])
    fired_rule_ids = list(context.get("fired_rule_ids") or [])
    fired_event_ids = list(context.get("fired_event_ids") or [])
    attributed_process = context.get("attributed_process")

    ml_is_anomaly = bool(ml_result and ml_result.get("is_anomaly"))
    ml_score = ml_result.get("anomaly_score") if ml_result else None

    sources = []
    if ml_is_anomaly:
        sources.append(SOURCE_ML)
    if anomalous_metrics:
        sources.append(SOURCE_STATISTICAL)
    if sustained_metrics:
        sources.append(SOURCE_PERSISTENCE)
    if fired_rule_ids:
        sources.append(SOURCE_DIAGNOSIS_RULE)
    if attributed_process:
        sources.append(SOURCE_ATTRIBUTION)

    count = len(sources)
    ml_only = sources == [SOURCE_ML]

    if count == 0:
        severity = SEVERITY_NONE
    elif ml_only:
        # Deliberately capped: an isolated model prediction is informational.
        severity = SEVERITY_LOW
    elif count == 1:
        severity = SEVERITY_LOW
    elif count == 2:
        severity = SEVERITY_MEDIUM
    else:
        severity = SEVERITY_HIGH

    return {
        "fused_severity": severity,
        "corroborating_sources": sources,
        "corroboration_count": count,
        "ml_only_signal": ml_only,
        "ml_is_anomaly": ml_is_anomaly,
        "ml_anomaly_score": ml_score,
        "anomalous_metrics": anomalous_metrics,
        "sustained_metrics": sustained_metrics,
        "fired_rule_ids": fired_rule_ids,
        "fused_with_event_id": fired_event_ids[0] if fired_event_ids else None,
        "attributed_process": attributed_process,
        "explanation": _explain(
            severity, sources, ml_only, ml_score, anomalous_metrics,
            sustained_metrics, fired_rule_ids, attributed_process,
        ),
    }


def _explain(
    severity: str,
    sources: list,
    ml_only: bool,
    ml_score: Optional[float],
    anomalous_metrics: list,
    sustained_metrics: list,
    fired_rule_ids: list,
    attributed_process: Optional[str],
) -> str:
    if not sources:
        return "No anomaly evidence from either the statistical or ML layer this cycle."

    if ml_only:
        score_text = f" (score {ml_score:.2f})" if ml_score is not None else ""
        return (
            f"The ML model flagged this resource pattern as unusual{score_text}, but nothing else "
            "corroborates it yet - no statistical threshold was crossed, no sustained condition "
            "was detected and no diagnosis rule fired. Reported as an uncorroborated signal only."
        )

    parts = []
    if anomalous_metrics:
        parts.append(f"statistical anomaly on {', '.join(anomalous_metrics)}")
    if sustained_metrics:
        parts.append(f"sustained across {len(sustained_metrics)} metric(s)")
    if fired_rule_ids:
        parts.append(f"diagnosis rule {', '.join(fired_rule_ids)} fired")
    if attributed_process:
        parts.append(f"attributed to {attributed_process}")
    if SOURCE_ML in sources:
        score_text = f" (score {ml_score:.2f})" if ml_score is not None else ""
        parts.append(f"ML model agrees{score_text}")

    return (
        f"{severity} severity from {len(sources)} corroborating sources: " + "; ".join(parts) + "."
    )
