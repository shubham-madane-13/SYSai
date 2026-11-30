"""
services/application_closure.py – The permission-based graceful closure flow
(Phase 4 Capability 5), implementing the spec's 10 steps in order:

  1-2. revalidate the target and verify the PID
  3.   verify process creation time (PID-reuse guard)
  4.   verify executable identity
  5.   check process ownership
  6.   check the central safety policy
  7.   attempt a graceful close request (WM_CLOSE only)
  8.   wait for the result
  9.   report whether closure succeeded
  10.  measure resource usage after the action

Two invariants hold unconditionally:

  * No approval, no action. A close is only attempted when the caller supplies
    a recommendation the user explicitly moved to 'accepted' ("Allow Closure").
    This function takes a recommendation id, never a bare PID - there is no
    code path here that will close an arbitrary process on request.

  * Every outcome - including every refusal - is written to
    application_action_request with the full policy audit, so what happened
    and why can always be reconstructed.

Nothing in this module can force a process to exit; see window_closer.py.
"""

import json
import logging
import time
from typing import Optional

import psutil

from app.database import get_connection
from app.services import closure_policy, window_closer

logger = logging.getLogger("systemos.application_closure")

# Results that mean "we did not even ask the application to close".
RESULT_NOT_AUTHORIZED = "refused_not_authorized"
RESULT_REFUSED_POLICY = "refused_policy"
RESULT_UNAVAILABLE = "graceful_close_unavailable"
# Results that mean "we asked, politely, once".
RESULT_CLOSED = "closed"
RESULT_STILL_RUNNING = "still_running_after_timeout"


def _measure_system_resources(target_pid: Optional[int] = None) -> dict:
    """System RAM/CPU plus, when still available, the target's own footprint.
    CPU is sampled over a real short interval so the number means something."""
    measurement = {"timestamp": time.time()}
    try:
        vm = psutil.virtual_memory()
        measurement["ram_percent"] = vm.percent
        measurement["ram_used_bytes"] = vm.used
        measurement["ram_available_bytes"] = vm.available
    except Exception:
        pass
    try:
        measurement["cpu_percent"] = psutil.cpu_percent(interval=0.3)
    except Exception:
        pass
    if target_pid is not None:
        try:
            measurement["target_memory_mb"] = round(
                psutil.Process(target_pid).memory_info().rss / (1024 * 1024), 1
            )
        except Exception:
            measurement["target_memory_mb"] = None
    return measurement


def _record_action(
    *,
    recommendation_id: Optional[int],
    application_id: Optional[str],
    pid: Optional[int],
    process_name: Optional[str],
    display_name: Optional[str],
    requested_at: float,
    approved_at: Optional[float],
    revalidation: Optional[dict],
    method: Optional[str],
    result: str,
    detail: Optional[str],
    resource_before: Optional[dict] = None,
    resource_after: Optional[dict] = None,
) -> int:
    conn = get_connection()
    cur = conn.execute(
        """INSERT INTO application_action_request
           (recommendation_id, application_id, pid, process_name, display_name, requested_at,
            approved_at, approval_source, revalidation_json, method, result, detail,
            resource_before_json, resource_after_json, completed_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, 'user', ?, ?, ?, ?, ?, ?, ?)""",
        (
            recommendation_id,
            application_id,
            pid,
            process_name,
            display_name,
            requested_at,
            approved_at,
            json.dumps(revalidation) if revalidation is not None else None,
            method,
            result,
            detail,
            json.dumps(resource_before) if resource_before is not None else None,
            json.dumps(resource_after) if resource_after is not None else None,
            time.time(),
        ),
    )
    conn.commit()
    return cur.lastrowid


def _outcome(action_id: int, result: str, detail: str, **extra) -> dict:
    payload = {
        "action_id": action_id,
        "result": result,
        "closed": result == RESULT_CLOSED,
        "detail": detail,
    }
    payload.update(extra)
    return payload


def request_application_closure(
    recommendation_id: int,
    timeout_seconds: float = window_closer.DEFAULT_TIMEOUT_SECONDS,
) -> dict:
    """
    Attempt a graceful close of the application named by an *accepted*
    recommendation. Returns a structured outcome; never raises for the
    ordinary refusal/failure paths, and never escalates past WM_CLOSE.
    """
    requested_at = time.time()

    # ── Step 0: authorization. No approval means no action. ──
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM application_recommendation WHERE id = ?", (recommendation_id,)
    ).fetchone()

    if row is None:
        action_id = _record_action(
            recommendation_id=recommendation_id,
            application_id=None, pid=None, process_name=None, display_name=None,
            requested_at=requested_at, approved_at=None, revalidation=None, method=None,
            result=RESULT_NOT_AUTHORIZED,
            detail=f"No recommendation with id {recommendation_id} exists.",
        )
        return _outcome(
            action_id, RESULT_NOT_AUTHORIZED,
            f"No recommendation with id {recommendation_id} exists, so no action was taken.",
        )

    recommendation = dict(row)
    if recommendation["status"] != "accepted":
        detail = (
            f"Recommendation {recommendation_id} is '{recommendation['status']}', not 'accepted'. "
            "SYSTEMOS only requests closure after explicit approval, so no action was taken."
        )
        action_id = _record_action(
            recommendation_id=recommendation_id,
            application_id=recommendation.get("application_id"),
            pid=recommendation.get("pid"),
            process_name=None,
            display_name=recommendation.get("display_name"),
            requested_at=requested_at, approved_at=None, revalidation=None, method=None,
            result=RESULT_NOT_AUTHORIZED, detail=detail,
        )
        return _outcome(action_id, RESULT_NOT_AUTHORIZED, detail)

    pid = recommendation.get("pid")
    approved_at = recommendation.get("resolved_at")

    # ── Steps 1-6: independent revalidation against the central policy. ──
    # Deliberately re-derived from the live process, not trusted from the
    # recommendation row, which may be seconds or hours old.
    decision = closure_policy.evaluate_closure_eligibility(
        pid,
        expected_create_time=recommendation.get("process_create_time"),
        expected_application_id=recommendation.get("application_id"),
    )

    if not decision["eligible"]:
        action_id = _record_action(
            recommendation_id=recommendation_id,
            application_id=recommendation.get("application_id"),
            pid=pid,
            process_name=decision["checks"].get("process_name"),
            display_name=recommendation.get("display_name"),
            requested_at=requested_at, approved_at=approved_at,
            revalidation=decision, method=None,
            result=RESULT_REFUSED_POLICY, detail=decision["refusal_reason"],
        )
        return _outcome(
            action_id, RESULT_REFUSED_POLICY, decision["refusal_reason"],
            refusal_code=decision["refusal_code"], revalidation=decision["checks"],
        )

    # ── Step 10 (before half): measure the starting point. ──
    resource_before = _measure_system_resources(pid)

    # ── Step 7: ask the application to close. WM_CLOSE only. ──
    close_result = window_closer.request_graceful_close(
        pid,
        create_time=decision.get("create_time"),
        timeout_seconds=timeout_seconds,
    )

    if not close_result["graceful_close_available"]:
        action_id = _record_action(
            recommendation_id=recommendation_id,
            application_id=decision.get("application_id"),
            pid=pid,
            process_name=decision.get("process_name"),
            display_name=decision.get("display_name"),
            requested_at=requested_at, approved_at=approved_at,
            revalidation=decision, method=close_result["method"],
            result=RESULT_UNAVAILABLE, detail=close_result["detail"],
            resource_before=resource_before,
        )
        return _outcome(
            action_id, RESULT_UNAVAILABLE, close_result["detail"],
            revalidation=decision["checks"],
        )

    # ── Steps 8-10: result + after-measurement. ──
    resource_after = _measure_system_resources(pid if not close_result["exited"] else None)
    result = RESULT_CLOSED if close_result["exited"] else RESULT_STILL_RUNNING

    action_id = _record_action(
        recommendation_id=recommendation_id,
        application_id=decision.get("application_id"),
        pid=pid,
        process_name=decision.get("process_name"),
        display_name=decision.get("display_name"),
        requested_at=requested_at, approved_at=approved_at,
        revalidation=decision, method=close_result["method"],
        result=result, detail=close_result["detail"],
        resource_before=resource_before, resource_after=resource_after,
    )

    logger.info(
        "[Closure] %s (PID %s): %s after %.2fs",
        decision.get("display_name"), pid, result, close_result["elapsed_seconds"],
    )

    return _outcome(
        action_id, result, close_result["detail"],
        method=close_result["method"],
        windows_signaled=close_result["windows_signaled"],
        elapsed_seconds=close_result["elapsed_seconds"],
        resource_before=resource_before,
        resource_after=resource_after,
        measured_outcome=summarize_measured_outcome(resource_before, resource_after, close_result["exited"]),
    )


def summarize_measured_outcome(
    resource_before: Optional[dict],
    resource_after: Optional[dict],
    exited: bool,
) -> dict:
    """
    Honest before/after accounting. Only reports a figure that was actually
    measured, and states plainly that a system-wide RAM change cannot be
    attributed solely to this action (other activity moves it too).
    """
    if not resource_before or not resource_after:
        return {"available": False, "note": "No after-measurement was taken."}

    summary: dict = {"available": True, "application_exited": exited}

    before_ram = resource_before.get("ram_percent")
    after_ram = resource_after.get("ram_percent")
    if before_ram is not None and after_ram is not None:
        summary["ram_percent_before"] = before_ram
        summary["ram_percent_after"] = after_ram
        summary["ram_percent_change"] = round(after_ram - before_ram, 2)

    target_before = resource_before.get("target_memory_mb")
    if exited and target_before:
        summary["application_memory_released_mb"] = target_before

    summary["note"] = (
        "System-wide memory and CPU figures are measured, but change on a live system for many "
        "reasons; they are not attributed solely to this action."
        if exited
        else "The application did not exit, so no memory was released by this action."
    )
    return summary


def list_action_requests(limit: int = 50, application_id: Optional[str] = None) -> list[dict]:
    """Closure audit trail, newest first."""
    conn = get_connection()
    if application_id:
        rows = conn.execute(
            "SELECT * FROM application_action_request WHERE application_id = ? "
            "ORDER BY requested_at DESC LIMIT ?",
            (application_id, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM application_action_request ORDER BY requested_at DESC LIMIT ?",
            (limit,),
        ).fetchall()

    out = []
    for row in rows:
        d = dict(row)
        for field in ("revalidation_json", "resource_before_json", "resource_after_json"):
            raw = d.pop(field)
            d[field.replace("_json", "")] = json.loads(raw) if raw else None
        out.append(d)
    return out


def get_action_request(action_id: int) -> Optional[dict]:
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM application_action_request WHERE id = ?", (action_id,)
    ).fetchone()
    if row is None:
        return None
    d = dict(row)
    for field in ("revalidation_json", "resource_before_json", "resource_after_json"):
        raw = d.pop(field)
        d[field.replace("_json", "")] = json.loads(raw) if raw else None
    return d
