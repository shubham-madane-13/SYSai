"""
services/closure_policy.py – The single authoritative protected-process
policy for permission-based closure (Phase 4 Capability 5).

Design stance: this is an ALLOW-LIST, not a deny-list. A process is eligible
for a graceful close request only if it affirmatively passes every check;
anything unknown, unreadable, or ambiguous is refused. That ordering matters,
because the spec's protected list ends with "Unknown processes" and
"Applications with insufficient identity information" - i.e. absence of
evidence must refuse, not permit.

Reuses the existing Phase 3 safety primitives (process_analyzer's
SYSTEM_CORE_NAMES and get_safety_tier, app_identity's role vocabulary and
exe_path resolution) rather than introducing a parallel notion of "protected".

Every evaluation returns the full per-check audit trail, which the caller
persists into application_action_request.revalidation_json - so a refusal (or
an approval) can always be explained after the fact.
"""

import os
from typing import Optional

import psutil

from app.collector.app_identity import resolve_process_identity
from app.diagnosis.process_analyzer import SYSTEM_CORE_NAMES, get_safety_tier

# Only genuine user-facing applications may ever be closed. Everything else in
# app_identity's role vocabulary (background | service | helper | system |
# monitor_runtime | unknown) is refused, which is what satisfies the spec's
# "never suggest closure of Windows system processes / SYSTEMOS processes /
# essential system services / unknown processes" in one rule.
ALLOWED_IDENTITY_ROLES = frozenset({"user_app"})

# A fallback/low-confidence label means SYSTEMOS could not establish what the
# application actually is - "insufficient identity information" in the spec.
MIN_IDENTITY_CONFIDENCE = 0.6

# PID reuse guard: the same tolerance app_identity already uses when deciding
# whether a cached identity still refers to the same process.
CREATE_TIME_TOLERANCE_SECONDS = 1.0

# Essential security software is called out separately by the spec. Kept
# deliberately conservative and additive to SYSTEM_CORE_NAMES.
SECURITY_SOFTWARE_NAMES = frozenset({
    "msmpeng.exe", "mssense.exe", "nissrv.exe", "securityhealthservice.exe",
    "securityhealthsystray.exe", "windefend", "smartscreen.exe",
    "avp.exe", "avpui.exe", "avgui.exe", "avastui.exe", "avastsvc.exe",
    "mcshield.exe", "ccsvchst.exe", "nortonsecurity.exe", "bdagent.exe",
    "vsserv.exe", "egui.exe", "ekrn.exe", "sophosui.exe", "savservice.exe",
    "cbdefense.exe", "csfalconservice.exe", "sentinelagent.exe",
})

SYSTEMOS_APPLICATION_ID = "systemos-monitor"


def _refuse(code: str, reason: str, checks: dict) -> dict:
    return {"eligible": False, "refusal_code": code, "refusal_reason": reason, "checks": checks}


def evaluate_closure_eligibility(
    pid: int,
    expected_create_time: Optional[float] = None,
    expected_application_id: Optional[str] = None,
) -> dict:
    """
    Decide whether `pid` may receive a graceful close request right now.

    expected_create_time / expected_application_id come from the recommendation
    the user approved; they are re-verified here so that a PID recycled into a
    different process between approval and action is refused rather than acted
    upon.
    """
    checks: dict = {}

    # 1. The process must still exist and be inspectable.
    try:
        proc = psutil.Process(pid)
        with proc.oneshot():
            name = proc.name()
            create_time = proc.create_time()
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        checks["process_exists"] = False
        return _refuse(
            "process_not_found",
            f"No running process with PID {pid}; it may have already exited.",
            checks,
        )
    except psutil.AccessDenied:
        checks["process_exists"] = True
        checks["process_inspectable"] = False
        return _refuse(
            "process_not_inspectable",
            f"PID {pid} cannot be inspected, so its identity cannot be verified. "
            "Please close this application manually.",
            checks,
        )

    checks["process_exists"] = True
    checks["process_inspectable"] = True
    checks["process_name"] = name
    checks["create_time"] = create_time

    # 2. PID reuse guard.
    if expected_create_time is not None:
        matches = abs(create_time - expected_create_time) <= CREATE_TIME_TOLERANCE_SECONDS
        checks["create_time_matches"] = matches
        if not matches:
            return _refuse(
                "pid_reused",
                f"PID {pid} no longer refers to the approved application "
                "(its creation time differs), so the request was not acted on.",
                checks,
            )

    # 3. Never touch low/system PIDs.
    checks["not_system_pid"] = pid > 4
    if pid <= 4:
        return _refuse("protected_system_pid", f"PID {pid} is an operating-system process.", checks)

    name_lower = (name or "").lower()

    # 4. Core OS process names.
    checks["name_not_system_core"] = name_lower not in SYSTEM_CORE_NAMES
    if not checks["name_not_system_core"]:
        return _refuse(
            "protected_system_process",
            f"{name} is a protected Windows system process.",
            checks,
        )

    # 5. Security software.
    checks["name_not_security_software"] = name_lower not in SECURITY_SOFTWARE_NAMES
    if not checks["name_not_security_software"]:
        return _refuse(
            "protected_security_software",
            f"{name} appears to be security software and is never closed by SYSTEMOS.",
            checks,
        )

    # 6. The existing Phase 3 safety tier must not mark it protected.
    safety_tier = get_safety_tier(name, pid)
    checks["safety_tier"] = safety_tier
    checks["safety_tier_not_protected"] = safety_tier != "protected_system"
    if not checks["safety_tier_not_protected"]:
        return _refuse(
            "protected_system_process",
            f"{name} is classified as a protected system process.",
            checks,
        )

    # 7-8. Identity must be a confident, genuine user application.
    identity = resolve_process_identity(pid, proc=proc)
    checks["identity_role"] = identity.role
    checks["identity_confidence"] = identity.confidence
    checks["identity_is_fallback_label"] = identity.is_fallback_label
    checks["application_id"] = identity.application_id

    checks["not_systemos_process"] = (
        identity.application_id != SYSTEMOS_APPLICATION_ID and identity.role != "monitor_runtime"
    )
    if not checks["not_systemos_process"]:
        return _refuse(
            "protected_systemos_process",
            "This process belongs to SYSTEMOS itself and is never closed.",
            checks,
        )

    checks["identity_role_allowed"] = identity.role in ALLOWED_IDENTITY_ROLES
    if not checks["identity_role_allowed"]:
        return _refuse(
            "not_a_user_application",
            f"{identity.display_name} is identified as a '{identity.role}' process, not a user "
            "application. Only user applications are eligible for a close request.",
            checks,
        )

    checks["identity_is_confident"] = (
        not identity.is_fallback_label and identity.confidence >= MIN_IDENTITY_CONFIDENCE
    )
    if not checks["identity_is_confident"]:
        return _refuse(
            "insufficient_identity_information",
            f"SYSTEMOS cannot confidently identify PID {pid}, so it will not request its closure. "
            "Please close this application manually if you no longer need it.",
            checks,
        )

    # 9. The approved application must still be the one we're about to close.
    if expected_application_id is not None:
        matches = identity.application_id == expected_application_id
        checks["application_id_matches"] = matches
        if not matches:
            return _refuse(
                "application_mismatch",
                f"PID {pid} now belongs to a different application than the one approved.",
                checks,
            )

    # 10. Executable identity must be known and must not live under %SystemRoot%.
    exe_path = identity.exe_path
    checks["exe_path"] = exe_path
    checks["exe_path_known"] = bool(exe_path)
    if not exe_path:
        return _refuse(
            "insufficient_identity_information",
            f"The executable backing PID {pid} could not be determined, so closure was refused.",
            checks,
        )

    system_root = os.path.normcase(os.path.abspath(os.environ.get("SystemRoot", r"C:\Windows")))
    normalized_exe = os.path.normcase(os.path.abspath(exe_path))
    in_system_root = normalized_exe == system_root or normalized_exe.startswith(
        system_root.rstrip(os.sep) + os.sep
    )
    checks["exe_not_in_system_root"] = not in_system_root
    if in_system_root:
        return _refuse(
            "protected_system_process",
            f"{identity.display_name} runs from the Windows system directory and is treated as a "
            "system component.",
            checks,
        )

    # 11. Ownership: never act on another user's process.
    try:
        target_user = proc.username()
    except (psutil.AccessDenied, psutil.NoSuchProcess, OSError):
        target_user = None
    try:
        current_user = psutil.Process().username()
    except Exception:
        current_user = None

    checks["target_username"] = target_user
    checks["owned_by_current_user"] = bool(
        target_user and current_user and target_user == current_user
    )
    if not checks["owned_by_current_user"]:
        return _refuse(
            "different_user",
            f"PID {pid} does not belong to the current user, so SYSTEMOS will not act on it.",
            checks,
        )

    return {
        "eligible": True,
        "refusal_code": None,
        "refusal_reason": None,
        "checks": checks,
        "process_name": name,
        "create_time": create_time,
        "application_id": identity.application_id,
        "display_name": identity.display_name,
    }
