"""
ml/feedback_learning.py – Continuous feedback learning (Phase 4 Capability 6).

Three things the spec insists stay separate, and do:

  * model predictions   -> ml_anomaly / ml_prediction (never written here)
  * user preferences    -> ml_feedback (this module's only writable table)
  * actual outcomes     -> application_action_request (read-only here)

The consequence worth stating plainly: a declined suggestion is recorded as a
*preference*, never as a label asserting the underlying anomaly prediction was
wrong. The user declining to close a browser does not make the memory-pressure
detection incorrect. So nothing in this module feeds model training, and
nothing here triggers a retrain - "do not retrain models blindly on every
feedback record" is enforced structurally, by this module having no dependency
on anomaly_model at all.

What feedback *does* influence is whether a suggestion is surfaced again: an
application the user has repeatedly declined gets its review score damped, so
SYSTEMOS stops nagging. Dampening is bounded and never reaches zero -
"Never Suggest Again" remains the explicit, permanent mechanism for that.

This module deliberately depends only on app.database, so the modules that
record decisions (recommendation_engine, threshold_optimizer) can all import
it without creating a cycle.
"""

import json
import logging
import time
from typing import Optional

from app.database import get_connection

logger = logging.getLogger("systemos.ml.feedback_learning")

TARGET_RECOMMENDATION = "recommendation"
TARGET_THRESHOLD = "threshold"

# Native decision vocabularies from the two decision points, kept as-is
# rather than flattened into a lossy shared enum.
DECLINE_DECISIONS = frozenset({"kept_open", "snoozed", "never_suggest", "rejected"})
ACCEPT_DECISIONS = frozenset({"accepted", "approved"})

# Below this many recorded decisions, no dampening is applied - one decision
# should not reshape how an application is treated.
MIN_DECISIONS_FOR_PREFERENCE = 2
# The most a preference may reduce a review score. Bounded on purpose: a soft
# signal must not silently become a permanent block.
MAX_DAMPENING = 0.6


def record_feedback(
    target_type: str,
    user_decision: str,
    target_id: Optional[int] = None,
    application_id: Optional[str] = None,
    metric_name: Optional[str] = None,
    note: Optional[str] = None,
    now: Optional[float] = None,
) -> int:
    """Append one user decision. Called automatically from the decision
    points themselves, so no decision can bypass the trail."""
    now = now if now is not None else time.time()
    conn = get_connection()
    cur = conn.execute(
        """INSERT INTO ml_feedback
           (timestamp, target_type, target_id, application_id, metric_name, user_decision, note)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (now, target_type, target_id, application_id, metric_name, user_decision, note),
    )
    conn.commit()
    return cur.lastrowid


def list_feedback(limit: int = 100, application_id: Optional[str] = None) -> list[dict]:
    conn = get_connection()
    if application_id:
        rows = conn.execute(
            "SELECT * FROM ml_feedback WHERE application_id = ? ORDER BY timestamp DESC LIMIT ?",
            (application_id, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM ml_feedback ORDER BY timestamp DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


# ── Per-application preferences ─────────────────────────────────────────────

def get_application_preference(application_id: str) -> dict:
    """
    How much to damp this application's review score, based on how often the
    user has declined suggestions about it.

    Only affects whether a suggestion is surfaced. It is not a model-accuracy
    signal and is never used as a training label.
    """
    conn = get_connection()
    rows = conn.execute(
        "SELECT user_decision FROM ml_feedback WHERE application_id = ? AND target_type = ?",
        (application_id, TARGET_RECOMMENDATION),
    ).fetchall()

    decisions = [r["user_decision"] for r in rows]
    total = len(decisions)
    declines = sum(1 for d in decisions if d in DECLINE_DECISIONS)
    accepts = sum(1 for d in decisions if d in ACCEPT_DECISIONS)

    if total < MIN_DECISIONS_FOR_PREFERENCE:
        return {
            "application_id": application_id,
            "total_decisions": total,
            "declines": declines,
            "accepts": accepts,
            "decline_ratio": round(declines / total, 3) if total else 0.0,
            "suggestion_dampening": 1.0,
            "explanation": (
                "Not enough recorded decisions for this application yet, so its review score is "
                "not adjusted."
            ),
        }

    decline_ratio = declines / total
    dampening = round(1.0 - decline_ratio * MAX_DAMPENING, 3)

    if declines == 0:
        explanation = (
            f"No declined suggestions out of {total} recorded decisions, so no reduction is applied."
        )
    else:
        explanation = (
            f"You have declined {declines} of {total} suggestions for this application, so its "
            f"review score is reduced to {int(dampening * 100)}% to avoid repeating unwanted "
            "suggestions. This does not change anomaly detection or model accuracy."
        )

    return {
        "application_id": application_id,
        "total_decisions": total,
        "declines": declines,
        "accepts": accepts,
        "decline_ratio": round(decline_ratio, 3),
        "suggestion_dampening": dampening,
        "explanation": explanation,
    }


def reset_learned_preferences(application_id: Optional[str] = None) -> dict:
    """
    Clear learned preferences - for one application, or all of them.

    Destructive by design: these are the user's own recorded decisions, and a
    "reset" that quietly kept them would be dishonest. Hard suppression state
    on recommendations (never_suggest / snooze cooldowns) is cleared too,
    otherwise behaviour would not actually return to default.

    Model artifacts, anomaly history and measured outcomes are untouched -
    they are not preferences.
    """
    conn = get_connection()

    if application_id:
        feedback_cleared = conn.execute(
            "DELETE FROM ml_feedback WHERE application_id = ?", (application_id,)
        ).rowcount
        suppressions_cleared = conn.execute(
            "UPDATE application_recommendation SET status = 'pending', resolved_at = NULL, "
            "snooze_until = NULL WHERE application_id = ? AND status IN "
            "('never_suggest', 'snoozed', 'kept_open')",
            (application_id,),
        ).rowcount
    else:
        feedback_cleared = conn.execute("DELETE FROM ml_feedback").rowcount
        suppressions_cleared = conn.execute(
            "UPDATE application_recommendation SET status = 'pending', resolved_at = NULL, "
            "snooze_until = NULL WHERE status IN ('never_suggest', 'snoozed', 'kept_open')"
        ).rowcount

    conn.commit()
    logger.info(
        "Reset learned preferences (scope=%s): %d feedback rows, %d suppressions",
        application_id or "all", feedback_cleared, suppressions_cleared,
    )
    return {
        "scope": application_id or "all",
        "feedback_rows_cleared": feedback_cleared,
        "suppressions_cleared": suppressions_cleared,
        "note": (
            "Learned preferences were cleared. Model artifacts, anomaly history and measured "
            "optimization outcomes were not affected."
        ),
    }


# ── Statistics ──────────────────────────────────────────────────────────────

def get_feedback_statistics() -> dict:
    conn = get_connection()
    rows = conn.execute("SELECT target_type, user_decision, application_id FROM ml_feedback").fetchall()

    by_decision: dict[str, int] = {}
    recommendation_decisions = 0
    threshold_decisions = 0
    applications: set[str] = set()

    for row in rows:
        decision = row["user_decision"]
        by_decision[decision] = by_decision.get(decision, 0) + 1
        if row["target_type"] == TARGET_RECOMMENDATION:
            recommendation_decisions += 1
        elif row["target_type"] == TARGET_THRESHOLD:
            threshold_decisions += 1
        if row["application_id"]:
            applications.add(row["application_id"])

    accepted = sum(count for d, count in by_decision.items() if d in ACCEPT_DECISIONS)
    declined = sum(count for d, count in by_decision.items() if d in DECLINE_DECISIONS)

    return {
        "total_decisions": len(rows),
        "by_decision": by_decision,
        "accepted": accepted,
        "declined": declined,
        "recommendation_decisions": recommendation_decisions,
        "threshold_decisions": threshold_decisions,
        "applications_with_feedback": len(applications),
    }


def summarize_optimization_outcomes() -> dict:
    """
    What optimization actually achieved, read from the closure audit trail.

    Reports only figures that were really measured. A closure that did not
    result in an exit contributes nothing to the released-memory total, and
    when no measurement exists the value is None rather than zero - "only
    claim improvements supported by actual measurements."
    """
    conn = get_connection()
    rows = conn.execute(
        "SELECT result, resource_before_json, resource_after_json FROM application_action_request"
    ).fetchall()

    counts: dict[str, int] = {}
    released_mb = 0.0
    measured_closures = 0

    for row in rows:
        result = row["result"]
        counts[result] = counts.get(result, 0) + 1
        if result != "closed":
            continue
        try:
            before = json.loads(row["resource_before_json"] or "{}")
        except (TypeError, ValueError):
            continue
        target_memory = before.get("target_memory_mb")
        if target_memory:
            released_mb += float(target_memory)
            measured_closures += 1

    succeeded = counts.get("closed", 0)
    return {
        "closure_requests": len(rows),
        "by_result": counts,
        "closures_succeeded": succeeded,
        "closures_still_running": counts.get("still_running_after_timeout", 0),
        "closures_refused": (
            counts.get("refused_policy", 0)
            + counts.get("refused_not_authorized", 0)
            + counts.get("graceful_close_unavailable", 0)
        ),
        "measured_closures": measured_closures,
        "measured_memory_released_mb": round(released_mb, 1) if measured_closures else None,
        "note": (
            "Memory released counts only applications that actually exited and had a measured "
            "footprint beforehand. System-wide memory also moves for unrelated reasons and is not "
            "attributed to these actions."
        ),
    }
