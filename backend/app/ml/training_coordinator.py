"""
ml/training_coordinator.py – Runs model training in the background, one job at
a time.

Two spec requirements drive this: "Background model training" and "No duplicate
concurrent training jobs". Training walks historical telemetry and fits a
model, which is far too expensive to do on the collector's 3-second tick, and
running two at once would waste CPU on the very machine SYSTEMOS is supposed
to be looking after.

A second request while a job is in flight is *rejected*, not queued - queueing
would let a user pile up redundant jobs by clicking twice. The non-blocking
lock acquire is what makes that rejection immediate rather than stalling the
request thread.

Daemon thread, like the collector and the demo simulator, so it can never hold
backend shutdown open.
"""

import logging
import threading
import time
from typing import Callable, Optional

from app.ml import anomaly_model
from app.ml.data_preparation import DEFAULT_TRAINING_LOOKBACK_SECONDS

logger = logging.getLogger("systemos.ml.training")

_lock = threading.Lock()
_state_lock = threading.Lock()
_state: dict = {
    "running": False,
    "started_at": None,
    "finished_at": None,
    "last_result": None,
    "last_error": None,
}


def get_training_status() -> dict:
    with _state_lock:
        return dict(_state)


def _set_state(**changes) -> None:
    with _state_lock:
        _state.update(changes)


def _run(trainer: Callable[[], dict]) -> None:
    try:
        result = trainer()
        _set_state(last_result=result, last_error=None)
        logger.info("Model training finished: %s", result.get("status"))
    except Exception as e:
        _set_state(last_result=None, last_error=str(e))
        logger.warning("Model training failed: %s", e)
    finally:
        _set_state(running=False, finished_at=time.time())
        _lock.release()


def start_training(
    lookback_seconds: float = DEFAULT_TRAINING_LOOKBACK_SECONDS,
    now: Optional[float] = None,
    trainer: Optional[Callable[[], dict]] = None,
    wait: bool = False,
) -> dict:
    """
    Kick off a training run in the background.

    Returns immediately with {"started": False, "already_running": True} if a
    job is in flight. `wait=True` runs synchronously instead of spawning a
    thread - used by tests so they don't have to sleep on a daemon thread.
    """
    if not _lock.acquire(blocking=False):
        status = get_training_status()
        return {
            "started": False,
            "already_running": True,
            "detail": "A training run is already in progress; this request was not queued.",
            "started_at": status.get("started_at"),
        }

    started_at = now if now is not None else time.time()
    _set_state(running=True, started_at=started_at, finished_at=None)

    if trainer is None:
        end = started_at
        start = end - lookback_seconds

        def trainer():  # noqa: F811 - intentional local default
            return anomaly_model.train(start, end)

    if wait:
        _run(trainer)
        status = get_training_status()
        return {
            "started": True,
            "already_running": False,
            "detail": "Training completed.",
            "result": status.get("last_result"),
            "error": status.get("last_error"),
        }

    thread = threading.Thread(
        target=_run, args=(trainer,), name="systemos-ml-training", daemon=True
    )
    thread.start()
    return {
        "started": True,
        "already_running": False,
        "detail": "Training started in the background.",
        "started_at": started_at,
    }


def reset_for_tests() -> None:
    """Clear coordinator state between tests. Only safe when no job is running."""
    global _lock
    if _lock.locked():
        try:
            _lock.release()
        except RuntimeError:
            pass
    _set_state(running=False, started_at=None, finished_at=None, last_result=None, last_error=None)
