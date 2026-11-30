"""
services/window_closer.py – The only place in SYSTEMOS that asks an
application to close, and it asks the same way clicking the window's X does:
by posting WM_CLOSE to its verified top-level windows.

Deliberately absent from this module (and the whole codebase): Process.kill(),
Process.terminate(), os.kill, taskkill, TerminateProcess. If WM_CLOSE doesn't
result in an exit - because the app is busy, or is showing its own "Save
changes?" prompt - this module reports that and stops. It never escalates.

WM_CLOSE is also precisely what satisfies the spec's unsaved-work constraint:
it hands control to the application's own save/close workflow instead of
deciding on the user's behalf. That is why the timeout path must report
"still running" rather than trying harder - an app sitting on a save prompt
is the system working correctly, not a failure to overcome.

PostMessageW (asynchronous) is used rather than SendMessageW (synchronous) so
that an application showing a modal dialog cannot block the caller.
"""

import logging
import time
from typing import Optional

import psutil

logger = logging.getLogger("systemos.window_closer")

WM_CLOSE = 0x0010
GW_OWNER = 4

DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_POLL_INTERVAL_SECONDS = 0.25


def _win32():
    """Return (user32, wintypes) or None when not on Windows / unavailable."""
    try:
        import ctypes
        from ctypes import wintypes

        if not hasattr(ctypes, "windll"):
            return None
        return ctypes, wintypes
    except Exception:
        return None


def find_closable_windows(pid: int) -> list[dict]:
    """
    Visible, top-level (unowned) windows belonging to `pid`.

    Owned popups are excluded so WM_CLOSE goes to a real application window
    rather than a transient dialog, which is what "verified top-level windows"
    means in the spec. Returns [] on non-Windows or on any failure - callers
    treat an empty list as "graceful close unavailable", never as a licence to
    escalate.
    """
    win32 = _win32()
    if win32 is None:
        return []
    ctypes, wintypes = win32

    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = ctypes.c_bool
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
        user32.GetWindow.restype = wintypes.HWND
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int

        enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows.argtypes = [enum_proc_type, wintypes.LPARAM]
        user32.EnumWindows.restype = ctypes.c_bool

        found: list[dict] = []

        def _callback(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                if user32.GetWindow(hwnd, GW_OWNER):
                    return True  # owned popup/dialog, not a top-level app window
                window_pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
                if window_pid.value != pid:
                    return True

                title = None
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buff = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buff, length + 1)
                    title = buff.value
                found.append({"hwnd": int(hwnd), "title": title})
            except Exception:
                pass
            return True

        user32.EnumWindows(enum_proc_type(_callback), 0)
        return found
    except Exception as e:
        logger.warning("Window enumeration failed for PID %s: %s", pid, e)
        return []


def _still_running(pid: int, create_time: Optional[float]) -> bool:
    """True only if the same process is still alive - a PID that got recycled
    during the wait must not be mistaken for the original still running."""
    try:
        proc = psutil.Process(pid)
        if create_time is not None and abs(proc.create_time() - create_time) > 1.0:
            return False
        return proc.status() != psutil.STATUS_ZOMBIE
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        return False
    except psutil.AccessDenied:
        return True


def request_graceful_close(
    pid: int,
    create_time: Optional[float] = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
) -> dict:
    """
    Post WM_CLOSE to each of `pid`'s verified top-level windows and wait up to
    `timeout_seconds` for it to exit of its own accord.

    Returns a result dict with method/windows_signaled/exited/elapsed_seconds
    and a human-readable detail. Never raises for the ordinary failure modes,
    and never escalates to a forceful termination.
    """
    windows = find_closable_windows(pid)
    if not windows:
        return {
            "method": "none",
            "windows_signaled": 0,
            "window_titles": [],
            "exited": False,
            "elapsed_seconds": 0.0,
            "graceful_close_available": False,
            "detail": (
                "This application has no visible top-level window to send a close request to, so "
                "SYSTEMOS cannot ask it to close gracefully. Please close it manually."
            ),
        }

    win32 = _win32()
    if win32 is None:
        return {
            "method": "none",
            "windows_signaled": 0,
            "window_titles": [w.get("title") for w in windows],
            "exited": False,
            "elapsed_seconds": 0.0,
            "graceful_close_available": False,
            "detail": "Graceful window close is only supported on Windows.",
        }
    ctypes, wintypes = win32

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.PostMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = ctypes.c_bool

    signaled = 0
    for window in windows:
        try:
            if user32.PostMessageW(window["hwnd"], WM_CLOSE, 0, 0):
                signaled += 1
        except Exception as e:
            logger.warning("PostMessage(WM_CLOSE) failed for hwnd %s: %s", window.get("hwnd"), e)

    started = time.monotonic()
    exited = False
    while time.monotonic() - started < timeout_seconds:
        if not _still_running(pid, create_time):
            exited = True
            break
        time.sleep(poll_interval)

    elapsed = round(time.monotonic() - started, 2)
    if exited:
        detail = f"The application closed gracefully after {elapsed:.2f}s."
    else:
        detail = (
            f"A close request was delivered, but the application was still running after "
            f"{elapsed:.2f}s. It may be prompting to save work or finishing a task. SYSTEMOS does "
            "not force applications to close - please finish closing it manually if you still want it closed."
        )

    return {
        "method": "wm_close",
        "windows_signaled": signaled,
        "window_titles": [w.get("title") for w in windows],
        "exited": exited,
        "elapsed_seconds": elapsed,
        "graceful_close_available": True,
        "detail": detail,
    }
