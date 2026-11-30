"""
ml/recommendation_engine.py – Turns process_intelligence's review scores into
persisted, stateful application_recommendation rows (Phase 4 Capability 4),
supporting the 4 user actions the spec names explicitly: Allow Closure,
Keep Open, Remind Me Later, Never Suggest Again.

Mirrors services/pipeline.py's open-vs-update-existing-incident pattern: a
still-pending recommendation for an app is refreshed in place rather than
duplicated on every analysis pass, and a resolved one suppresses
re-suggestion until its cooldown/snooze expires (or forever, for
"Never Suggest Again").

Nothing here closes anything. "accepted" only records that the user
authorized a closure attempt; performing it is Milestone 6's job, behind its
own independent re-validation.
"""

import json
import time
from typing import Optional

from app.database import get_connection
from app.ml import feedback_learning, ml_settings
from app.ml.process_intelligence import (
    build_review_features,
    get_last_foreground_at,
    score_review_candidate,
)

MIN_SCORE_TO_SUGGEST = 20.0
# "Keep Open" suppresses re-suggestion for a while rather than forever -
# "Never Suggest Again" is the permanent option.
KEPT_OPEN_COOLDOWN_SECONDS = 3600

VALID_DECISIONS = ("accepted", "kept_open", "snoozed", "never_suggest")


def _row_to_dict(row) -> Optional[dict]:
    if row is None:
        return None
    d = dict(row)
    d["reasoning"] = json.loads(d.pop("reasoning_json") or "{}")
    return d


def get_latest_recommendation(application_id: str) -> Optional[dict]:
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM application_recommendation WHERE application_id = ? "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        (application_id,),
    ).fetchone()
    return _row_to_dict(row)


def list_pending_recommendations(limit: int = 20) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM application_recommendation WHERE status = 'pending' "
        "ORDER BY review_score DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [_row_to_dict(r) for r in rows]


def _is_suppressed(latest: Optional[dict], now: float) -> bool:
    if latest is None:
        return False
    if latest["status"] == "never_suggest":
        return True
    if latest["status"] in ("snoozed", "kept_open"):
        snooze_until = latest.get("snooze_until")
        return bool(snooze_until and snooze_until > now)
    return False


def build_reasoning(features: dict, scoring: dict) -> dict:
    """Explainable reasoning attached to every recommendation - always
    including the caveat that a review score is not a verdict."""
    idle_seconds = features.get("idle_seconds")
    if idle_seconds is not None:
        what_is_happening = (
            f"{features['display_name']} is classified as '{features['activity_class']}' and has been "
            f"out of the foreground for about {round(idle_seconds / 60.0, 1)} minute(s)."
        )
    else:
        what_is_happening = (
            f"{features['display_name']} is classified as '{features['activity_class']}' with no "
            "recorded foreground activity yet."
        )

    return {
        "what_is_happening": what_is_happening,
        "resource_footprint": (
            f"Memory: {features['memory_mb']:.1f} MB | CPU: {features['cpu_percent']:.1f}% | "
            f"Open connections: {features['open_connections']}"
        ),
        "contributing_factors": scoring["components"],
        "is_anomaly_attributed": features["is_anomaly_attributed"],
        "attributed_events": features["attributed_events"],
        "caution_notes": features["caution_notes"] + [
            "This score indicates suitability for review, not certainty that the application is "
            "unnecessary. Background work, unsaved data, or support for another active workflow "
            "cannot be ruled out from resource telemetry alone."
        ],
    }


def _upsert_pending(features: dict, scoring: dict, existing: Optional[dict], now: float) -> int:
    conn = get_connection()
    reasoning_json = json.dumps(build_reasoning(features, scoring))

    if existing is not None and existing["status"] == "pending":
        conn.execute(
            """UPDATE application_recommendation
               SET pid = ?, process_create_time = ?, display_name = ?, review_score = ?,
                   reasoning_json = ?, safety_tier = ?
               WHERE id = ?""",
            (
                features["pid"],
                features.get("process_create_time"),
                features["display_name"],
                scoring["review_score"],
                reasoning_json,
                features["safety_tier"],
                existing["id"],
            ),
        )
        conn.commit()
        return existing["id"]

    cur = conn.execute(
        """INSERT INTO application_recommendation
           (application_id, pid, process_create_time, display_name, review_score, reasoning_json,
            safety_tier, status, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)""",
        (
            features["application_id"],
            features["pid"],
            features.get("process_create_time"),
            features["display_name"],
            scoring["review_score"],
            reasoning_json,
            features["safety_tier"],
            now,
        ),
    )
    conn.commit()
    return cur.lastrowid


def generate_application_recommendations(profiles: list[dict], now: Optional[float] = None) -> list[dict]:
    """
    One pass over process_analyzer profiles: score each eligible application
    and persist/refresh a pending recommendation for the ones worth
    surfacing. Returns only what was actually surfaced - suppressed,
    ineligible, and below-threshold applications are silently skipped.
    """
    now = now if now is not None else time.time()

    # Score per process, but decide per *application*. A browser can account
    # for twenty-odd processes under one application_id; scoring each one
    # separately would report twenty suggestions for what the user sees as a
    # single app, and would rewrite the same row twenty times. The
    # highest-scoring process represents its application.
    best_per_application: dict[str, tuple[dict, dict]] = {}

    for profile in profiles:
        application_id = profile.get("application_id")
        if not application_id:
            continue

        # Applications the user excluded in ML Settings are never scored.
        if ml_settings.is_application_excluded(application_id):
            continue

        features = build_review_features(profile, now, get_last_foreground_at(application_id))
        if features is None:
            continue

        # Past decisions about this application can only damp the score, so
        # repeatedly-declined applications fall below the surfacing threshold
        # instead of being suggested again and again.
        preference = feedback_learning.get_application_preference(application_id)
        scoring = score_review_candidate(features, preference=preference)

        current = best_per_application.get(application_id)
        if current is None or scoring["review_score"] > current[1]["review_score"]:
            best_per_application[application_id] = (features, scoring)

    surfaced = []
    for application_id, (features, scoring) in best_per_application.items():
        existing = get_latest_recommendation(application_id)
        if _is_suppressed(existing, now):
            continue
        if scoring["review_score"] < MIN_SCORE_TO_SUGGEST:
            continue

        recommendation_id = _upsert_pending(features, scoring, existing, now)
        surfaced.append({
            "id": recommendation_id,
            "application_id": application_id,
            "pid": features["pid"],
            "display_name": features["display_name"],
            "review_score": scoring["review_score"],
            "safety_tier": features["safety_tier"],
            "reasoning": build_reasoning(features, scoring),
        })

    surfaced.sort(key=lambda r: r["review_score"], reverse=True)
    return surfaced


def apply_recommendation_feedback(
    recommendation_id: int,
    decision: str,
    snooze_minutes: int = 60,
    now: Optional[float] = None,
) -> Optional[dict]:
    """
    Record one of the spec's 4 named actions:
      accepted      - "Allow Closure" (authorizes Milestone 6's closure flow;
                       does NOT itself close anything)
      kept_open     - "Keep Open"
      snoozed       - "Remind Me Later"
      never_suggest - "Never Suggest Again"
    Returns the updated row, or None if that recommendation doesn't exist.

    `now` is injectable (as in generate_application_recommendations) so the
    snooze deadline written here is always on the same time base that
    suppression is later checked against.
    """
    if decision not in VALID_DECISIONS:
        raise ValueError(f"Unknown recommendation decision: {decision!r}")

    now = now if now is not None else time.time()
    snooze_until = None
    if decision == "snoozed":
        snooze_until = now + snooze_minutes * 60
    elif decision == "kept_open":
        snooze_until = now + KEPT_OPEN_COOLDOWN_SECONDS

    conn = get_connection()
    conn.execute(
        "UPDATE application_recommendation SET status = ?, resolved_at = ?, snooze_until = ? WHERE id = ?",
        (decision, now, snooze_until, recommendation_id),
    )
    conn.commit()

    row = conn.execute(
        "SELECT * FROM application_recommendation WHERE id = ?", (recommendation_id,)
    ).fetchone()
    if row is None:
        return None

    # Recorded here rather than by the caller, so no decision can bypass the
    # feedback trail. This is preference data only - it never becomes a
    # model-accuracy label (see ml/feedback_learning.py).
    feedback_learning.record_feedback(
        target_type=feedback_learning.TARGET_RECOMMENDATION,
        user_decision=decision,
        target_id=recommendation_id,
        application_id=row["application_id"],
        now=now,
    )
    return _row_to_dict(row)
