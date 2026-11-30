"""
ml/process_intelligence.py – Builds an explainable "review score" per
application (Phase 4 Capability 4), on top of diagnosis/process_analyzer.py's
existing classification/safety-tier work and services/applications.py's
idle-tracking table, rather than inventing a second process vocabulary
(Stage A found three overlapping ones already: app_identity's role,
process_analyzer's activity_class, and its safety_tier - this module reuses
all three, it doesn't add a fourth).

A high score means "worth a human looking at", never "safe to close" -
foreground inactivity alone never proves an app is unused (spec), so this
module only ever produces a score + explicit reasoning, never a verdict.

Note on scope: the spec also lists "historical usage patterns" as a signal.
Without real acceptance/rejection history yet (that's Milestone 7, feedback
learning), including a "historical pattern" term here would just be a
constant pretending to be informative - so it's intentionally left out of
score_review_candidate() for now rather than faked, and Milestone 7 is where
a genuine history-based factor gets added.
"""

from typing import Optional

from app.database import get_connection
from app.diagnosis.process_analyzer import CLASS_INSUFFICIENT_INFO, CLASS_PROTECTED_SYSTEM

# Reference ceilings the review-score factors normalize against. Chosen to
# match process_analyzer.py's own existing thresholds (its idle-high-memory
# sub-rule already treats >=350MB as notable; its high-resource-consumer rule
# treats >=15% CPU as notable) rather than inventing unrelated numbers.
IDLE_DURATION_REFERENCE_SECONDS = 30 * 60  # 30 minutes idle fully saturates the duration factor
MEMORY_REFERENCE_MB = 1500.0
BACKGROUND_CPU_REFERENCE_PERCENT = 15.0

# Named, documented weighted sum - mirrors diagnosis/evidence.py's style
# rather than being a black box. Sums to 1.0.
WEIGHT_DURATION = 0.35
WEIGHT_MEMORY = 0.30
WEIGHT_CPU_WASTE = 0.15
WEIGHT_ANOMALY_ATTRIBUTION = 0.20


def _norm(value: float, reference: float) -> float:
    if reference <= 0:
        return 0.0
    return min(abs(value) / reference, 1.0)


def get_last_foreground_at(application_id: str) -> Optional[float]:
    conn = get_connection()
    row = conn.execute(
        "SELECT last_foreground_at FROM application_activity WHERE application_id = ?",
        (application_id,),
    ).fetchone()
    return row["last_foreground_at"] if row else None


def build_review_features(profile: dict, now: float, last_foreground_at: Optional[float] = None) -> Optional[dict]:
    """
    One process_analyzer profile -> review-score input features, or None if
    this profile is categorically out of scope for review: protected/system,
    insufficient telemetry, or currently the foreground app (by definition
    not idle/background right now).
    """
    activity_class = profile.get("activity_class")
    safety_tier = profile.get("safety_tier")
    if activity_class in (CLASS_PROTECTED_SYSTEM, CLASS_INSUFFICIENT_INFO) or safety_tier == "protected_system":
        return None
    if profile.get("is_foreground"):
        return None

    idle_seconds = (now - last_foreground_at) if last_foreground_at else None
    memory_mb = profile.get("memory_mb") or 0.0
    cpu_percent = profile.get("cpu_percent") or 0.0
    attributed_events = profile.get("attributed_events") or []
    open_connections = profile.get("open_connections") or 0

    caution_notes = []
    if idle_seconds is None:
        caution_notes.append(
            "No foreground observation on record for this application yet - idle duration is "
            "unknown, not necessarily zero."
        )
    if open_connections > 0:
        caution_notes.append(
            f"Holds {open_connections} open network connection(s); may be performing background "
            "work such as syncing or downloading."
        )

    return {
        "application_id": profile.get("application_id"),
        "pid": profile.get("pid"),
        # Carried through so a later closure request can refuse a PID that has
        # been recycled into a different process since this was scored.
        "process_create_time": profile.get("create_time"),
        "display_name": profile.get("display_name") or profile.get("name"),
        "activity_class": activity_class,
        "safety_tier": safety_tier,
        "memory_mb": memory_mb,
        "cpu_percent": cpu_percent,
        "idle_seconds": idle_seconds,
        "open_connections": open_connections,
        "is_anomaly_attributed": bool(attributed_events),
        "attributed_events": attributed_events,
        "caution_notes": caution_notes,
    }


def score_review_candidate(features: dict, preference: Optional[dict] = None) -> dict:
    """
    Turn build_review_features()'s output into a 0-100 review score with
    named, explainable components.

    `preference` is the optional per-application feedback preference from
    ml/feedback_learning.py. It can only ever *reduce* the score, so that
    repeatedly-declined applications stop being suggested as insistently.
    Both the pre- and post-dampening score are returned, so the effect of
    past decisions is visible rather than hidden.
    """
    duration_factor = _norm(features["idle_seconds"] or 0.0, IDLE_DURATION_REFERENCE_SECONDS)
    memory_factor = _norm(features["memory_mb"], MEMORY_REFERENCE_MB)
    cpu_waste_factor = _norm(features["cpu_percent"], BACKGROUND_CPU_REFERENCE_PERCENT)
    anomaly_factor = 1.0 if features["is_anomaly_attributed"] else 0.0

    raw_score = (
        WEIGHT_DURATION * duration_factor
        + WEIGHT_MEMORY * memory_factor
        + WEIGHT_CPU_WASTE * cpu_waste_factor
        + WEIGHT_ANOMALY_ATTRIBUTION * anomaly_factor
    )
    base_score = round(min(raw_score, 1.0) * 100, 1)

    dampening = 1.0
    if preference:
        dampening = min(max(float(preference.get("suggestion_dampening", 1.0)), 0.0), 1.0)

    return {
        "review_score": round(base_score * dampening, 1),
        "base_review_score": base_score,
        "preference_dampening": dampening,
        "preference_explanation": (preference or {}).get("explanation"),
        "components": {
            "duration_factor": round(duration_factor, 3),
            "memory_factor": round(memory_factor, 3),
            "cpu_waste_factor": round(cpu_waste_factor, 3),
            "anomaly_attribution_factor": anomaly_factor,
        },
    }
