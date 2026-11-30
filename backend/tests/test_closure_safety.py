"""
tests/test_closure_safety.py - Safety invariants for permission-based
graceful closure (Phase 4 Capability 5).

Covers the spec's explicit closure-safety checklist:
  * No approval means no action
  * Approved action uses graceful close only
  * PID reuse is rejected
  * Invalid identity is rejected
  * Protected processes are rejected
  * Failed closure is reported
  * No forceful termination is performed

No test here closes a real application: the policy and the Win32 layer are
both substituted, so what's under test is the orchestration and the refusal
logic, never the host's actual processes.
"""

import os
import sqlite3

import pytest

from app.services import application_closure, browser_tab_closure, closure_policy, window_closer


def _make_connection():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE application_recommendation (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id      TEXT NOT NULL,
            pid                 INTEGER,
            process_create_time REAL,
            display_name        TEXT,
            review_score        REAL NOT NULL,
            reasoning_json      TEXT NOT NULL,
            safety_tier         TEXT,
            status              TEXT NOT NULL DEFAULT 'pending',
            created_at          REAL NOT NULL,
            resolved_at         REAL,
            snooze_until        REAL
        );
        CREATE TABLE application_action_request (
            id                   INTEGER PRIMARY KEY AUTOINCREMENT,
            recommendation_id    INTEGER,
            application_id       TEXT,
            pid                  INTEGER,
            process_name         TEXT,
            display_name         TEXT,
            requested_at         REAL NOT NULL,
            approved_at          REAL,
            approval_source      TEXT,
            revalidation_json    TEXT,
            method               TEXT,
            result               TEXT NOT NULL,
            detail               TEXT,
            resource_before_json TEXT,
            resource_after_json  TEXT,
            completed_at         REAL
        );
        CREATE TABLE browser_tab_close_request (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            tab_id        INTEGER NOT NULL,
            browser       TEXT,
            title         TEXT,
            requested_at  REAL NOT NULL,
            status        TEXT NOT NULL DEFAULT 'pending',
            detail        TEXT,
            completed_at  REAL
        );
        """
    )
    return conn


@pytest.fixture
def db(monkeypatch):
    conn = _make_connection()
    monkeypatch.setattr(application_closure, "get_connection", lambda: conn)
    monkeypatch.setattr(browser_tab_closure, "get_connection", lambda: conn)
    yield conn
    conn.close()


def _insert_recommendation(conn, status="accepted", pid=4242, create_time=1000.0,
                           application_id="app-some", display_name="Some App"):
    cur = conn.execute(
        """INSERT INTO application_recommendation
           (application_id, pid, process_create_time, display_name, review_score,
            reasoning_json, safety_tier, status, created_at, resolved_at)
           VALUES (?, ?, ?, ?, 65.0, '{}', 'safe_to_review', ?, 1.0, 2.0)""",
        (application_id, pid, create_time, display_name, status),
    )
    conn.commit()
    return cur.lastrowid


def _allow_policy(monkeypatch, **overrides):
    decision = {
        "eligible": True,
        "refusal_code": None,
        "refusal_reason": None,
        "checks": {"process_name": "someapp.exe"},
        "process_name": "someapp.exe",
        "create_time": 1000.0,
        "application_id": "app-some",
        "display_name": "Some App",
    }
    decision.update(overrides)
    monkeypatch.setattr(
        application_closure.closure_policy, "evaluate_closure_eligibility",
        lambda *a, **k: decision,
    )
    return decision


def _fake_close(monkeypatch, **overrides):
    result = {
        "method": "wm_close",
        "windows_signaled": 1,
        "window_titles": ["Some App"],
        "exited": True,
        "elapsed_seconds": 0.5,
        "graceful_close_available": True,
        "detail": "The application closed gracefully after 0.50s.",
    }
    result.update(overrides)
    calls = []

    def _spy(pid, create_time=None, timeout_seconds=None, **kwargs):
        calls.append({"pid": pid, "create_time": create_time})
        return result

    monkeypatch.setattr(application_closure.window_closer, "request_graceful_close", _spy)
    return calls


# ── No approval means no action ─────────────────────────────────────────────

@pytest.mark.parametrize("status", ["pending", "kept_open", "snoozed", "never_suggest"])
def test_closure_refused_unless_recommendation_is_accepted(db, monkeypatch, status):
    recommendation_id = _insert_recommendation(db, status=status)
    calls = _fake_close(monkeypatch)
    _allow_policy(monkeypatch)

    outcome = application_closure.request_application_closure(recommendation_id)

    assert outcome["result"] == application_closure.RESULT_NOT_AUTHORIZED
    assert outcome["closed"] is False
    assert calls == [], "no close request may be sent without approval"


def test_closure_refused_for_unknown_recommendation(db, monkeypatch):
    calls = _fake_close(monkeypatch)
    outcome = application_closure.request_application_closure(9999)

    assert outcome["result"] == application_closure.RESULT_NOT_AUTHORIZED
    assert calls == []


def test_unauthorized_attempt_is_still_recorded_for_audit(db, monkeypatch):
    recommendation_id = _insert_recommendation(db, status="pending")
    _fake_close(monkeypatch)
    _allow_policy(monkeypatch)

    application_closure.request_application_closure(recommendation_id)

    row = db.execute("SELECT * FROM application_action_request").fetchone()
    assert row["result"] == application_closure.RESULT_NOT_AUTHORIZED


# ── Approved action uses graceful close only ────────────────────────────────

def test_approved_closure_uses_wm_close_and_reports_success(db, monkeypatch):
    recommendation_id = _insert_recommendation(db)
    calls = _fake_close(monkeypatch)
    _allow_policy(monkeypatch)

    outcome = application_closure.request_application_closure(recommendation_id)

    assert outcome["result"] == application_closure.RESULT_CLOSED
    assert outcome["closed"] is True
    assert outcome["method"] == "wm_close"
    assert len(calls) == 1 and calls[0]["pid"] == 4242
    row = db.execute("SELECT * FROM application_action_request").fetchone()
    assert row["method"] == "wm_close"
    assert row["result"] == application_closure.RESULT_CLOSED


def test_closure_passes_create_time_so_pid_reuse_cannot_be_mistaken_for_success(db, monkeypatch):
    recommendation_id = _insert_recommendation(db, create_time=1234.5)
    calls = _fake_close(monkeypatch)
    _allow_policy(monkeypatch, create_time=1234.5)

    application_closure.request_application_closure(recommendation_id)

    assert calls[0]["create_time"] == 1234.5


# ── Failed closure is reported, never escalated ─────────────────────────────

def test_application_that_ignores_close_request_is_reported_not_forced(db, monkeypatch):
    recommendation_id = _insert_recommendation(db)
    _allow_policy(monkeypatch)
    _fake_close(
        monkeypatch,
        exited=False,
        elapsed_seconds=10.0,
        detail="A close request was delivered, but the application was still running after 10.00s.",
    )

    outcome = application_closure.request_application_closure(recommendation_id)

    assert outcome["result"] == application_closure.RESULT_STILL_RUNNING
    assert outcome["closed"] is False
    assert "still running" in outcome["detail"].lower()
    assert outcome["measured_outcome"]["application_exited"] is False
    assert "no memory was released" in outcome["measured_outcome"]["note"].lower()


def test_application_with_no_window_reports_unavailable_rather_than_escalating(db, monkeypatch):
    recommendation_id = _insert_recommendation(db)
    _allow_policy(monkeypatch)
    _fake_close(
        monkeypatch,
        graceful_close_available=False,
        exited=False,
        windows_signaled=0,
        method="none",
        detail="This application has no visible top-level window to send a close request to.",
    )

    outcome = application_closure.request_application_closure(recommendation_id)

    assert outcome["result"] == application_closure.RESULT_UNAVAILABLE
    assert outcome["closed"] is False


# ── Policy refusals ─────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "refusal_code",
    [
        "protected_system_process",
        "protected_security_software",
        "protected_systemos_process",
        "insufficient_identity_information",
        "different_user",
        "pid_reused",
        "not_a_user_application",
    ],
)
def test_policy_refusal_blocks_the_close_request(db, monkeypatch, refusal_code):
    recommendation_id = _insert_recommendation(db)
    calls = _fake_close(monkeypatch)
    monkeypatch.setattr(
        application_closure.closure_policy, "evaluate_closure_eligibility",
        lambda *a, **k: {
            "eligible": False,
            "refusal_code": refusal_code,
            "refusal_reason": f"refused: {refusal_code}",
            "checks": {"process_name": "something.exe"},
        },
    )

    outcome = application_closure.request_application_closure(recommendation_id)

    assert outcome["result"] == application_closure.RESULT_REFUSED_POLICY
    assert outcome["refusal_code"] == refusal_code
    assert calls == [], "a policy refusal must prevent any close request"
    row = db.execute("SELECT * FROM application_action_request").fetchone()
    assert row["result"] == application_closure.RESULT_REFUSED_POLICY
    assert row["revalidation_json"] is not None, "refusals must record their audit trail"


# ── Central policy: real evaluation against real processes ──────────────────

def test_policy_refuses_system_pids():
    decision = closure_policy.evaluate_closure_eligibility(4)
    assert decision["eligible"] is False
    assert decision["refusal_code"] in ("protected_system_pid", "protected_system_process",
                                        "process_not_found", "process_not_inspectable")


def test_policy_refuses_nonexistent_pid():
    decision = closure_policy.evaluate_closure_eligibility(2_147_483_600)
    assert decision["eligible"] is False
    assert decision["refusal_code"] == "process_not_found"


def test_policy_refuses_systemos_own_process():
    """The test process is this Python interpreter - a runtime, never a
    user application, so it must never be eligible."""
    decision = closure_policy.evaluate_closure_eligibility(os.getpid())
    assert decision["eligible"] is False
    assert decision["refusal_code"] in (
        "not_a_user_application", "protected_systemos_process",
        "insufficient_identity_information", "protected_system_process",
    )


def test_policy_refuses_pid_reuse_via_create_time_mismatch():
    decision = closure_policy.evaluate_closure_eligibility(
        os.getpid(), expected_create_time=1.0
    )
    assert decision["eligible"] is False
    assert decision["refusal_code"] == "pid_reused"


def test_policy_records_every_check_it_performed():
    decision = closure_policy.evaluate_closure_eligibility(os.getpid())
    assert "checks" in decision
    assert decision["checks"]["process_exists"] is True


def test_only_user_app_role_is_ever_allowed():
    assert closure_policy.ALLOWED_IDENTITY_ROLES == frozenset({"user_app"})
    for role in ("background", "service", "helper", "system", "monitor_runtime", "unknown"):
        assert role not in closure_policy.ALLOWED_IDENTITY_ROLES


# ── No forceful termination anywhere in the closure path ────────────────────

def _called_names(module) -> set:
    """Every function/attribute actually *called* in a module, as bare and
    dotted names. AST-based on purpose: these modules document the forbidden
    calls by name in their prose, so a raw text scan would flag the very
    comments that promise the calls are absent."""
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(module))
    names = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name):
            names.add(func.id)
        elif isinstance(func, ast.Attribute):
            names.add(func.attr)
            parts, cursor = [], func
            while isinstance(cursor, ast.Attribute):
                parts.append(cursor.attr)
                cursor = cursor.value
            if isinstance(cursor, ast.Name):
                parts.append(cursor.id)
                names.add(".".join(reversed(parts)))
    return names


@pytest.mark.parametrize(
    "module",
    [application_closure, closure_policy, window_closer, browser_tab_closure],
)
def test_no_forceful_termination_call_in_any_closure_module(module):
    """Extends the Phase 3 guarantee to the new closure path: these modules
    may ask an application to close, and may never make it."""
    called = _called_names(module)
    for forbidden in (
        "kill", "terminate", "os.kill", "os.system", "TerminateProcess", "EndTask",
        "subprocess.run", "subprocess.Popen", "subprocess.call",
    ):
        assert forbidden not in called, f"{module.__name__} must not call {forbidden!r}"


@pytest.mark.parametrize(
    "module",
    [application_closure, closure_policy, window_closer, browser_tab_closure],
)
def test_closure_modules_never_shell_out(module):
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(module))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert "subprocess" not in imported


def test_window_closer_only_sends_wm_close():
    called = _called_names(window_closer)
    # PostMessage (async) rather than SendMessage, so an application showing a
    # modal save prompt cannot block the caller.
    assert "PostMessageW" in called
    assert "SendMessageW" not in called
    assert window_closer.WM_CLOSE == 0x0010
    # No destructive window messages are defined at all.
    for destructive in ("WM_QUIT", "WM_DESTROY", "WM_ENDSESSION"):
        assert not hasattr(window_closer, destructive)


def test_closure_entry_point_takes_a_recommendation_not_a_bare_pid():
    """There is deliberately no API here for closing an arbitrary PID."""
    import inspect

    signature = inspect.signature(application_closure.request_application_closure)
    assert "recommendation_id" in signature.parameters
    assert "pid" not in signature.parameters


# ── Browser tab closure stays separate and still needs approval ─────────────

def test_tab_closure_requires_approval(db):
    result = browser_tab_closure.request_tab_closure(tab_id=7, approved=False)

    assert result["queued"] is False
    assert db.execute("SELECT COUNT(*) AS c FROM browser_tab_close_request").fetchone()["c"] == 0


def test_approved_tab_closure_is_queued_for_the_extension(db):
    result = browser_tab_closure.request_tab_closure(
        tab_id=7, approved=True, browser="Google Chrome", title="Some Tab", now=100.0
    )

    assert result["queued"] is True
    pending = browser_tab_closure.list_pending_tab_closures()
    assert len(pending) == 1
    assert pending[0]["tab_id"] == 7
    assert pending[0]["status"] == browser_tab_closure.STATUS_PENDING


def test_tab_closure_result_is_recorded(db):
    queued = browser_tab_closure.request_tab_closure(tab_id=7, approved=True, now=100.0)

    updated = browser_tab_closure.mark_tab_closure_result(
        queued["request_id"], succeeded=True, detail="closed by extension", now=200.0
    )

    assert updated["status"] == browser_tab_closure.STATUS_COMPLETED
    assert updated["completed_at"] == 200.0
    assert browser_tab_closure.list_pending_tab_closures() == []


def test_failed_tab_closure_is_recorded_as_failed(db):
    queued = browser_tab_closure.request_tab_closure(tab_id=7, approved=True, now=100.0)

    updated = browser_tab_closure.mark_tab_closure_result(
        queued["request_id"], succeeded=False, detail="tab no longer exists", now=200.0
    )

    assert updated["status"] == browser_tab_closure.STATUS_FAILED
