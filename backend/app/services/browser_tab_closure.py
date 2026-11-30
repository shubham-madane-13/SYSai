"""
services/browser_tab_closure.py – Approved browser tab closures.

Kept in a separate module and a separate table from OS process closure
because the spec requires browser tab management to stay separate from
operating-system process management. The two have different mechanisms,
different risk profiles, and must not share a code path.

The backend cannot close a tab itself. All it does here is record an approved
request; the Chrome extension picks it up and performs the close via
chrome.tabs.remove(), which requires no permission beyond the "tabs"
permission the extension already declares - so this adds no new access to
page content or URLs.

As with OS processes, nothing is queued without explicit approval.
"""

import time
from typing import Optional

from app.database import get_connection

STATUS_PENDING = "pending"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
RESULT_NOT_APPROVED = "not_approved"


def request_tab_closure(
    tab_id: int,
    approved: bool,
    browser: Optional[str] = None,
    title: Optional[str] = None,
    now: Optional[float] = None,
) -> dict:
    """
    Queue an approved tab closure. `approved` must be explicitly True - an
    unapproved call records nothing and returns a refusal, mirroring the
    "no approval, no action" rule on the OS process side.
    """
    if not approved:
        return {
            "queued": False,
            "status": RESULT_NOT_APPROVED,
            "detail": "Tab closure requires explicit user approval; nothing was queued.",
        }

    now = now if now is not None else time.time()
    conn = get_connection()
    cur = conn.execute(
        """INSERT INTO browser_tab_close_request (tab_id, browser, title, requested_at, status)
           VALUES (?, ?, ?, ?, ?)""",
        (tab_id, browser, title, now, STATUS_PENDING),
    )
    conn.commit()
    return {
        "queued": True,
        "request_id": cur.lastrowid,
        "tab_id": tab_id,
        "status": STATUS_PENDING,
        "detail": "Close request queued for the browser extension to perform.",
    }


def list_pending_tab_closures(limit: int = 20) -> list[dict]:
    """What the extension polls for. Oldest first, so requests are performed
    in the order the user approved them."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM browser_tab_close_request WHERE status = ? ORDER BY requested_at ASC LIMIT ?",
        (STATUS_PENDING, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def mark_tab_closure_result(
    request_id: int,
    succeeded: bool,
    detail: Optional[str] = None,
    now: Optional[float] = None,
) -> Optional[dict]:
    """Record what the extension reported back. Returns the updated row, or
    None if that request id doesn't exist."""
    now = now if now is not None else time.time()
    conn = get_connection()
    conn.execute(
        "UPDATE browser_tab_close_request SET status = ?, detail = ?, completed_at = ? WHERE id = ?",
        (STATUS_COMPLETED if succeeded else STATUS_FAILED, detail, now, request_id),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM browser_tab_close_request WHERE id = ?", (request_id,)
    ).fetchone()
    return dict(row) if row else None
