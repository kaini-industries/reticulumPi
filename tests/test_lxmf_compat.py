"""Regression tests for LXMF construction on daemon lifecycle workers."""

from __future__ import annotations

import logging
import signal
import sys
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from reticulumpi import lxmf_compat


class _LegacyRouter:
    """Shape of an LXMF < 1.3 router, whose own update saves from a new thread."""

    def __init__(self, **_kwargs):
        self.outbound_stamp_costs = {}
        self.saved = []
        self.legacy_updates = 0

    def update_stamp_cost(self, destination_hash, stamp_cost):
        self.legacy_updates += 1

    def save_outbound_stamp_costs(self):
        self.saved.append(dict(self.outbound_stamp_costs))


@pytest.fixture
def timers(monkeypatch):
    """Replace ``threading.Timer`` with one that fires only when a test calls it."""

    created = []

    class ManualTimer:
        def __init__(self, interval, function):
            self.interval = interval
            self.function = function
            self.daemon = False
            self.name = ""
            self.started = False
            created.append(self)

        def start(self):
            self.started = True

    monkeypatch.setattr(lxmf_compat.threading, "Timer", ManualTimer)
    return created


def _create_router(lxmf_version, router_factory=_LegacyRouter):
    router_module = SimpleNamespace(signal=MagicMock())
    fake_lxmf = SimpleNamespace(LXMRouter=router_factory)
    if lxmf_version is not None:
        fake_lxmf.__version__ = lxmf_version
    with (
        patch.object(lxmf_compat.importlib, "import_module", return_value=router_module),
        patch.dict(sys.modules, {"LXMF": fake_lxmf}),
    ):
        return lxmf_compat.create_lxm_router(storagepath="/data/lxmf")


def test_signal_proxy_delegates_registration_on_main_thread():
    signal_module = MagicMock()
    signal_module.signal.return_value = "previous"
    proxy = lxmf_compat._ThreadAwareSignalProxy(signal_module)
    handler = MagicMock()

    assert proxy.signal(signal.SIGTERM, handler) == "previous"
    signal_module.signal.assert_called_once_with(signal.SIGTERM, handler)
    signal_module.getsignal.assert_not_called()
    signal_module.SIGTERM = signal.SIGTERM
    assert proxy.SIGTERM == signal.SIGTERM


def test_signal_proxy_preserves_application_handler_on_worker_thread():
    signal_module = MagicMock()
    signal_module.getsignal.return_value = "application-handler"
    proxy = lxmf_compat._ThreadAwareSignalProxy(signal_module)
    result = []

    worker = threading.Thread(
        target=lambda: result.append(proxy.signal(signal.SIGTERM, MagicMock())),
        daemon=True,
    )
    worker.start()
    worker.join(timeout=1)

    assert result == ["application-handler"]
    signal_module.signal.assert_not_called()
    signal_module.getsignal.assert_called_once_with(signal.SIGTERM)


def test_install_is_idempotent_and_scoped_to_lxmf_router_module():
    signal_module = MagicMock()
    router_module = SimpleNamespace(signal=signal_module)
    with patch.object(lxmf_compat.importlib, "import_module", return_value=router_module) as load:
        lxmf_compat._install_thread_aware_signals()
        installed = router_module.signal
        lxmf_compat._install_thread_aware_signals()

    assert isinstance(installed, lxmf_compat._ThreadAwareSignalProxy)
    assert router_module.signal is installed
    assert load.call_args_list[0].args == ("LXMF.LXMRouter",)


def test_create_router_is_safe_from_worker_and_forwards_arguments():
    signal_module = MagicMock()
    signal_module.SIGTERM = signal.SIGTERM
    signal_module.getsignal.return_value = "application-handler"
    router_module = SimpleNamespace(signal=signal_module)
    created = object()
    factory = MagicMock(return_value=created)
    fake_lxmf = SimpleNamespace(LXMRouter=factory)
    results = []

    def construct():
        results.append(lxmf_compat.create_lxm_router(storagepath="/data/lxmf", autopeer=False))
        router_module.signal.signal(signal.SIGTERM, MagicMock())

    with (
        patch.object(lxmf_compat.importlib, "import_module", return_value=router_module),
        patch.dict(sys.modules, {"LXMF": fake_lxmf}),
    ):
        worker = threading.Thread(target=construct, daemon=True)
        worker.start()
        worker.join(timeout=1)

    assert not worker.is_alive()
    assert results == [created]
    factory.assert_called_once_with(storagepath="/data/lxmf", autopeer=False)
    signal_module.signal.assert_not_called()
    signal_module.getsignal.assert_called_once_with(signal.SIGTERM)


def test_announce_burst_schedules_a_single_save(timers):
    router = _LegacyRouter()
    saver = lxmf_compat._CoalescedStampCostSaver(router)

    for i in range(500):
        saver.update_stamp_cost(i.to_bytes(2, "big"), i)

    assert len(router.outbound_stamp_costs) == 500
    recorded_at, cost = router.outbound_stamp_costs[(7).to_bytes(2, "big")]
    assert isinstance(recorded_at, float)
    assert cost == 7
    assert len(timers) == 1
    assert timers[0].interval == lxmf_compat.STAMP_COST_SAVE_INTERVAL
    assert timers[0].daemon is True
    assert timers[0].started is True
    assert router.saved == []

    timers[0].function()

    assert len(router.saved) == 1
    assert len(router.saved[0]) == 500


def test_update_after_a_save_schedules_the_next_one(timers):
    router = _LegacyRouter()
    saver = lxmf_compat._CoalescedStampCostSaver(router)

    saver.update_stamp_cost(b"first", 1)
    timers[0].function()
    saver.update_stamp_cost(b"second", 2)

    assert len(timers) == 2
    timers[1].function()
    assert set(router.saved[-1]) == {b"first", b"second"}


def test_update_that_races_a_save_is_saved_by_the_next_one(timers):
    saver = None

    class RouterUpdatedMidSave(_LegacyRouter):
        def save_outbound_stamp_costs(self):
            # The table has been copied; an announce lands before the save returns.
            snapshot = dict(self.outbound_stamp_costs)
            if not self.saved:
                saver.update_stamp_cost(b"late", 9)
            self.saved.append(snapshot)

    router = RouterUpdatedMidSave()
    saver = lxmf_compat._CoalescedStampCostSaver(router)

    saver.update_stamp_cost(b"early", 1)
    timers[0].function()

    assert b"late" not in router.saved[0]
    assert len(timers) == 2
    timers[1].function()
    assert set(router.saved[1]) == {b"early", b"late"}


def test_thread_exhaustion_leaves_the_saver_retryable(monkeypatch, caplog):
    started = []
    failures_left = [2]

    class ExhaustedThenFineTimer:
        def __init__(self, interval, function):
            self.function = function

        def start(self):
            if failures_left[0]:
                failures_left[0] -= 1
                raise RuntimeError("can't start new thread")
            started.append(self)

    monkeypatch.setattr(lxmf_compat.threading, "Timer", ExhaustedThenFineTimer)
    router = _LegacyRouter()
    saver = lxmf_compat._CoalescedStampCostSaver(router)

    with caplog.at_level(logging.WARNING, logger=lxmf_compat.__name__):
        saver.update_stamp_cost(b"one", 1)
        saver.update_stamp_cost(b"two", 2)
        saver.update_stamp_cost(b"three", 3)

    assert set(router.outbound_stamp_costs) == {b"one", b"two", b"three"}
    assert len(caplog.records) == 1
    assert len(started) == 1
    started[0].function()
    assert set(router.saved[0]) == {b"one", b"two", b"three"}


def test_concurrent_announces_start_exactly_one_save_thread():
    router = _LegacyRouter()
    saver = lxmf_compat._CoalescedStampCostSaver(router, interval=300)
    lined_up = threading.Barrier(8)

    def announce(worker):
        lined_up.wait(timeout=5)
        for i in range(250):
            saver.update_stamp_cost(bytes([worker, i]), i)

    workers = [threading.Thread(target=announce, args=(n,), daemon=True) for n in range(8)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=5)

    save_threads = [t for t in threading.enumerate() if t.name == "lxmf-stamp-cost-save"]
    try:
        assert not any(worker.is_alive() for worker in workers)
        assert len(save_threads) == 1
        assert len(router.outbound_stamp_costs) == 2000
    finally:
        for thread in save_threads:
            thread.cancel()
            thread.join(timeout=5)


@pytest.mark.parametrize("lxmf_version", ["0.9.4", "0.9.8", "1.0.1", "1.2.0"])
def test_create_router_coalesces_saves_on_affected_lxmf(timers, lxmf_version):
    router = _create_router(lxmf_version)

    router.update_stamp_cost(b"destination", 4)
    router.update_stamp_cost(b"destination", 5)

    assert router.legacy_updates == 0
    assert router.outbound_stamp_costs[b"destination"][1] == 5
    assert len(timers) == 1


@pytest.mark.parametrize("lxmf_version", ["1.3.0", "1.3.1", "2.0.0", "unreleased", "1", None])
def test_create_router_leaves_other_lxmf_releases_alone(timers, lxmf_version):
    router = _create_router(lxmf_version)

    router.update_stamp_cost(b"destination", 4)

    assert router.legacy_updates == 1
    assert router.outbound_stamp_costs == {}
    assert timers == []


def test_create_router_leaves_a_router_without_a_stamp_cost_table_alone(timers):
    mocked_router = MagicMock()
    original_update = mocked_router.update_stamp_cost

    router = _create_router("0.9.8", router_factory=MagicMock(return_value=mocked_router))

    assert router is mocked_router
    assert router.update_stamp_cost is original_update
    assert timers == []
