"""LXMF construction compatible with daemonized plugin lifecycle workers.

LXMF registers process signal handlers from ``LXMRouter.__init__``. Python
permits that only on the main thread, while ReticulumPi intentionally runs
plugin lifecycle calls on daemon workers so a hung plugin cannot prevent
interpreter exit. ReticulumPi owns SIGINT/SIGTERM handling itself, so worker
routers retain LXMF's atexit cleanup without replacing process handlers.

LXMF releases before 1.3.0 also start one thread per delivery announce, and
each thread rewrites the router's whole outbound stamp-cost table. On a busy
network the rewrites cannot keep pace with the announces, the threads queue on
LXMF's file lock, and the process runs out of threads. Routers built here on
those releases save the table at most once per interval instead.
"""

from __future__ import annotations

import importlib
import logging
import threading
import time
from types import ModuleType
from typing import Any

log = logging.getLogger(__name__)

_INSTALL_LOCK = threading.Lock()

# LXMF 1.3.0 batches stamp-cost saves in its own job loop.
_LXMF_BATCHES_STAMP_COSTS_SINCE = (1, 3)

# Stamp costs are relearned from the next announce, so a save that trails the
# update by up to a minute loses nothing that matters.
STAMP_COST_SAVE_INTERVAL = 60.0


class _ThreadAwareSignalProxy:
    """Delegate signal registration only when invoked on the main thread."""

    def __init__(self, signal_module: ModuleType) -> None:
        self._signal_module = signal_module

    def signal(self, signal_number: int, handler: Any) -> Any:
        if threading.current_thread() is threading.main_thread():
            return self._signal_module.signal(signal_number, handler)
        # The application-level handler owns shutdown. Match signal.signal's
        # useful return value without attempting a forbidden worker mutation.
        return self._signal_module.getsignal(signal_number)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._signal_module, name)


def _install_thread_aware_signals() -> None:
    """Patch only LXMF's module-local signal reference, once and atomically."""

    router_module = importlib.import_module("LXMF.LXMRouter")
    with _INSTALL_LOCK:
        current = router_module.signal
        if isinstance(current, _ThreadAwareSignalProxy):
            return
        router_module.signal = _ThreadAwareSignalProxy(current)


class _CoalescedStampCostSaver:
    """Save a router's stamp costs at most once per interval.

    Stands in for LXMF's save-per-announce. Only one save is scheduled at a
    time, so a thread starts at most once per interval however fast announces
    arrive.
    """

    def __init__(self, router: Any, interval: float = STAMP_COST_SAVE_INTERVAL) -> None:
        self._router = router
        self._interval = interval
        self._lock = threading.Lock()
        self._save_pending = False
        self._start_failing = False

    def update_stamp_cost(self, destination_hash: bytes, stamp_cost: Any) -> None:
        self._router.outbound_stamp_costs[destination_hash] = [time.time(), stamp_cost]
        with self._lock:
            if self._save_pending:
                return
            self._save_pending = True

        timer = threading.Timer(self._interval, self._save)
        timer.daemon = True
        timer.name = "lxmf-stamp-cost-save"
        try:
            timer.start()
        except RuntimeError as exc:
            # Out of threads. Stay retryable so the next announce tries again,
            # and report the streak once instead of once per announce.
            with self._lock:
                self._save_pending = False
                first_failure = not self._start_failing
                self._start_failing = True
            if first_failure:
                log.warning("Deferring LXMF stamp-cost save, cannot start a thread: %s", exc)
        else:
            self._start_failing = False

    def _save(self) -> None:
        # Clear the flag before saving: an update that races this save then
        # schedules the next one, so no update is left unsaved.
        with self._lock:
            self._save_pending = False
        self._router.save_outbound_stamp_costs()


def _lxmf_version(lxmf_module: Any) -> tuple[int, int] | None:
    version = getattr(lxmf_module, "__version__", None)
    if not isinstance(version, str):
        return None
    try:
        major, minor = version.split(".")[:2]
        return int(major), int(minor)
    except ValueError:
        return None


def _coalesce_stamp_cost_saves(router: Any, lxmf_version: tuple[int, int] | None) -> None:
    """Replace save-per-announce on the LXMF releases known to do it."""

    if lxmf_version is None or lxmf_version >= _LXMF_BATCHES_STAMP_COSTS_SINCE:
        return
    if not isinstance(getattr(router, "outbound_stamp_costs", None), dict):
        return
    if not callable(getattr(router, "save_outbound_stamp_costs", None)):
        return
    router.update_stamp_cost = _CoalescedStampCostSaver(router).update_stamp_cost


def create_lxm_router(*args: Any, **kwargs: Any) -> Any:
    """Construct an ``LXMF.LXMRouter`` safely from any lifecycle thread."""

    import LXMF

    # Preserve the public factory before importing the implementation module.
    # Besides respecting test/integration wrappers, this avoids importlib
    # replacing a deliberately wrapped package attribute during first use.
    router_factory = LXMF.LXMRouter
    _install_thread_aware_signals()
    router = router_factory(*args, **kwargs)
    _coalesce_stamp_cost_saves(router, _lxmf_version(LXMF))
    return router
