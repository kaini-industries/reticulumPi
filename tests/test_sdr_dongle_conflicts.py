"""A dedicated RTL-SDR plugin must not be started on a dongle another plugin uses."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from reticulumpi import events
from reticulumpi.app import ReticulumPiApp
from reticulumpi.plugin_base import PluginBase, PluginState
from reticulumpi.rtlsdr import (
    DONGLE_DEDICATED,
    DONGLE_SHARED,
    DongleAssignment,
    dedicated_dongle_conflicts,
    plugin_dongle_assignment,
)


@pytest.fixture(autouse=True)
def attached_dongles():
    """Stand in for ``rtl_test``; a test sets ``return_value`` to attach dongles."""

    with patch("reticulumpi.rtlsdr.enumerate_devices", return_value=[]) as inventory:
        yield inventory


def _dedicated(name: str, configured: str, selector: str = "serial") -> DongleAssignment:
    return DongleAssignment(name, True, configured, selector)


def _shared(name: str, configured: str, selector: str = "serial") -> DongleAssignment:
    return DongleAssignment(name, False, configured, selector)


class _SdrPlugin(PluginBase):
    """Records whether the application ever started it."""

    def __init__(self, app, config, name, use):
        super().__init__(app, config)
        self.plugin_name = name
        self.sdr_dongle_use = use
        self.started = False

    def start(self):
        self.started = True
        self._active = True

    def stop(self):
        self._active = False


# ── which plugins use which dongle ──────────────────────────────────────


def test_built_in_plugins_declare_how_they_use_a_dongle():
    from reticulumpi.builtin_plugins.adsb_radar import AdsbRadarPlugin
    from reticulumpi.builtin_plugins.ais_receiver import AISReceiver
    from reticulumpi.builtin_plugins.fm_receiver import FMReceiver
    from reticulumpi.builtin_plugins.lora_scanner import LoraScanner
    from reticulumpi.builtin_plugins.message_echo import MessageEcho
    from reticulumpi.builtin_plugins.spectrum_scanner import SpectrumScanner

    serial = {"device_serial": "00001000"}

    for dedicated in (AdsbRadarPlugin, SpectrumScanner, LoraScanner):
        assert plugin_dongle_assignment("p", dedicated, serial).dedicated is True
    for shared in (FMReceiver, AISReceiver):
        assert plugin_dongle_assignment("p", shared, serial).dedicated is False
    assert plugin_dongle_assignment("p", MessageEcho, serial) is None


def test_unconfigured_plugins_fall_back_to_their_own_default_device():
    from reticulumpi.builtin_plugins.adsb_radar import AdsbRadarPlugin
    from reticulumpi.builtin_plugins.ais_receiver import AISReceiver

    adsb = plugin_dongle_assignment("adsb_radar", AdsbRadarPlugin, {})
    assert (adsb.configured, adsb.selector, adsb.explicit) == ("0", "index", False)
    assert adsb.label == "device_index 0 (the default)"
    # A scheduled signal plugin without a device never asks for a dongle.
    assert plugin_dongle_assignment("ais_receiver", AISReceiver, {}) is None


# ── conflict rules ──────────────────────────────────────────────────────


def test_two_dedicated_plugins_on_one_dongle_are_both_in_conflict():
    conflicts = dedicated_dongle_conflicts(
        [_dedicated("adsb_radar", "00001000"), _dedicated("spectrum_scanner", "00001000")]
    )

    assert conflicts == {
        "adsb_radar": (
            "needs its own RTL-SDR dongle, but device_serial 00001000 "
            "is also assigned to spectrum_scanner"
        ),
        "spectrum_scanner": (
            "needs its own RTL-SDR dongle, but device_serial 00001000 "
            "is also assigned to adsb_radar"
        ),
    }


def test_shared_plugin_on_a_dedicated_dongle_is_told_who_owns_it():
    conflicts = dedicated_dongle_conflicts(
        [_dedicated("adsb_radar", "00001000"), _shared("ais_receiver", "00001000")]
    )

    assert conflicts["ais_receiver"] == (
        "device_serial 00001000 is the dedicated RTL-SDR dongle of adsb_radar and cannot be shared"
    )
    assert "also assigned to ais_receiver" in conflicts["adsb_radar"]


def test_scheduled_plugins_may_share_one_dongle():
    assignments = [
        _shared("ais_receiver", "00001000"),
        _shared("acars_decoder", "00001000"),
        _shared("fm_receiver", "00001000"),
    ]

    assert dedicated_dongle_conflicts(assignments) == {}


def test_plugins_on_different_dongles_do_not_conflict():
    assignments = [
        _dedicated("adsb_radar", "00001000"),
        _shared("fm_receiver", "14342860"),
        _dedicated("spectrum_scanner", "2", "index"),
    ]

    assert dedicated_dongle_conflicts(assignments) == {}


def test_serial_and_index_of_one_attached_dongle_conflict(attached_dongles):
    assignments = [
        _dedicated("adsb_radar", "00001000"),
        DongleAssignment("spectrum_scanner", True, "0", "index", explicit=False),
    ]

    # Unattached, nothing ties index 0 to that serial.
    assert dedicated_dongle_conflicts(assignments) == {}

    attached_dongles.return_value = [(0, "00001000"), (1, "14342860")]
    conflicts = dedicated_dongle_conflicts(assignments)

    assert conflicts["adsb_radar"] == (
        "needs its own RTL-SDR dongle, but device_serial 00001000 is also assigned to "
        "spectrum_scanner (device_index 0 (the default))"
    )
    assert set(conflicts) == {"adsb_radar", "spectrum_scanner"}


def test_same_index_written_differently_is_one_dongle():
    conflicts = dedicated_dongle_conflicts(
        [_dedicated("adsb_radar", "0", "index"), _dedicated("spectrum_scanner", "00", "index")]
    )

    assert set(conflicts) == {"adsb_radar", "spectrum_scanner"}


def test_inventory_is_not_read_when_no_conflict_is_possible(attached_dongles):
    assert dedicated_dongle_conflicts([_dedicated("adsb_radar", "00001000")]) == {}
    assert dedicated_dongle_conflicts([_shared("a", "1"), _shared("b", "1")]) == {}

    attached_dongles.assert_not_called()


# ── application start ───────────────────────────────────────────────────


def test_start_blocks_dedicated_plugins_and_leaves_scheduled_ones():
    app = ReticulumPiApp()
    same = {"device_serial": "00001000"}
    app.plugins = {
        "adsb": _SdrPlugin(app, dict(same), "adsb", DONGLE_DEDICATED),
        "ais": _SdrPlugin(app, dict(same), "ais", DONGLE_SHARED),
        "acars": _SdrPlugin(app, dict(same), "acars", DONGLE_SHARED),
        "spectrum": _SdrPlugin(app, {"device_serial": "07143901"}, "spectrum", DONGLE_DEDICATED),
        "echo": _SdrPlugin(app, dict(same), "echo", None),
    }
    blocked: list[dict] = []
    app.event_bus.subscribe(events.PLUGIN_BLOCKED, lambda _event, data: blocked.append(data))

    app._block_dedicated_dongle_conflicts()

    assert app.plugins["adsb"].plugin_state == PluginState.BLOCKED
    for name in ("ais", "acars", "spectrum", "echo"):
        assert app.plugins[name].plugin_state == PluginState.DISCOVERED
    assert [item["name"] for item in blocked] == ["adsb"]
    assert "needs its own RTL-SDR dongle" in blocked[0]["reason"]
    assert app._failed_plugins == [("adsb", blocked[0]["reason"])]


def test_already_blocked_plugin_does_not_take_a_dongle_from_another():
    app = ReticulumPiApp()
    same = {"device_serial": "00001000"}
    app.plugins = {
        "adsb": _SdrPlugin(app, dict(same), "adsb", DONGLE_DEDICATED),
        "spectrum": _SdrPlugin(app, dict(same), "spectrum", DONGLE_DEDICATED),
    }
    app.plugins["spectrum"].mark_blocked("hard dependency cycle")

    app._block_dedicated_dongle_conflicts()

    assert app.plugins["adsb"].plugin_state == PluginState.DISCOVERED


def test_start_never_runs_a_dedicated_plugin_in_conflict(tmp_path):
    config_file = tmp_path / "sdr.yaml"
    config_file.write_text(
        "reticulumpi:\n"
        "  identity_path: {identity}\n"
        "  plugins:\n"
        "    adsb:\n"
        "      enabled: true\n"
        "      required: true\n"
        "    ais:\n"
        "      enabled: true\n".format(identity=tmp_path / "identity")
    )
    app = ReticulumPiApp(config_path=str(config_file))
    app.announce_dispatcher = MagicMock()
    app.sdr_scheduler = MagicMock()
    same = {"device_serial": "00001000"}
    adsb = _SdrPlugin(app, dict(same), "adsb", DONGLE_DEDICATED)
    ais = _SdrPlugin(app, dict(same), "ais", DONGLE_SHARED)

    def load_plugins() -> None:
        app.plugins = {"adsb": adsb, "ais": ais}

    blocked: list[str] = []
    app.event_bus.subscribe(
        events.PLUGIN_BLOCKED,
        lambda _event, data: blocked.append(data["name"]),
    )
    with (
        patch("reticulumpi.app.RNS.Reticulum", return_value=MagicMock()),
        patch("reticulumpi.app.RNS.Transport.exit_handler"),
        patch(
            "reticulumpi.app.identity_manager.load_or_create",
            return_value=MagicMock(hash=b"\x00" * 16),
        ),
        patch("reticulumpi.app.InternetProbe", return_value=MagicMock(is_online=True)),
        patch.object(app, "_load_plugins", side_effect=load_plugins),
        patch("reticulumpi.app.set_readiness_file"),
        patch("reticulumpi.app.systemd_ready") as notify_ready,
        patch("reticulumpi.app.systemd_stopping"),
    ):
        # The blocked plugin is marked required, so the start reports it and returns.
        with pytest.raises(RuntimeError, match="required plugin readiness failed"):
            app.start()

    assert adsb.started is False
    assert ais.started is True
    assert blocked == ["adsb"]
    notify_ready.assert_not_called()


# ── enabling a plugin while the node runs ───────────────────────────────

_PLUGIN_SOURCE = """\
from reticulumpi.plugin_base import PluginBase

class {cls}(PluginBase):
    plugin_name = "{name}"
    plugin_version = "0.1.0"
    sdr_dongle_use = "{use}"

    def start(self):
        self._active = True

    def stop(self):
        self._active = False
"""


def _hot_app(tmp_path):
    (tmp_path / "radar.py").write_text(
        _PLUGIN_SOURCE.format(cls="Radar", name="radar", use=DONGLE_DEDICATED)
    )
    (tmp_path / "decoder.py").write_text(
        _PLUGIN_SOURCE.format(cls="Decoder", name="decoder", use=DONGLE_SHARED)
    )
    config_file = tmp_path / "hot.yaml"
    config_file.write_text(
        "reticulumpi:\n"
        "  identity_path: {identity}\n"
        "  plugin_paths:\n"
        "    - {pdir}\n"
        "  plugins:\n"
        "    radar: {{device_serial: '00001000'}}\n"
        "    decoder: {{device_serial: '00001000'}}\n".format(
            identity=tmp_path / "identity",
            pdir=tmp_path,
        )
    )
    return ReticulumPiApp(config_path=str(config_file))


def test_enabling_a_dedicated_plugin_on_a_dongle_in_use_is_refused(tmp_path):
    app = _hot_app(tmp_path)
    blocked: list[dict] = []
    app.event_bus.subscribe(events.PLUGIN_BLOCKED, lambda _event, data: blocked.append(data))
    app.enable_plugin("decoder")

    with pytest.raises(RuntimeError, match="needs its own RTL-SDR dongle"):
        app.enable_plugin("radar")

    assert "radar" not in app.plugins
    assert app.plugins["decoder"].plugin_state == PluginState.READY
    assert [item["name"] for item in blocked] == ["radar"]

    # Freeing the dongle is enough; nothing stale keeps the plugin out.
    app.disable_plugin("decoder")
    app.enable_plugin("radar")
    assert app.plugins["radar"].plugin_state == PluginState.READY


def test_enabling_a_scheduled_plugin_on_a_dedicated_dongle_is_refused(tmp_path):
    app = _hot_app(tmp_path)
    app.enable_plugin("radar")

    with pytest.raises(RuntimeError, match="dedicated RTL-SDR dongle of radar"):
        app.enable_plugin("decoder")

    assert "decoder" not in app.plugins
    assert app.plugins["radar"].plugin_state == PluginState.READY


# ── reticulumpi --check ─────────────────────────────────────────────────


def test_check_reports_the_plugins_a_start_would_refuse(tmp_path, capsys):
    _hot_app(tmp_path)
    config_file = tmp_path / "check.yaml"
    config_file.write_text(
        "reticulumpi:\n"
        "  plugin_paths:\n"
        "    - {pdir}\n"
        "  plugins:\n"
        "    radar: {{enabled: true, device_serial: '00001000'}}\n"
        "    decoder: {{enabled: true, device_serial: '00001000'}}\n".format(pdir=tmp_path)
    )
    app = ReticulumPiApp(config_path=str(config_file))

    assert app.check() is False

    output = capsys.readouterr().out
    assert "RTL-SDR dongle check:" in output
    assert "radar: CONFLICT — needs its own RTL-SDR dongle" in output
    assert "decoder: CONFLICT" not in output


def test_check_passes_when_each_dedicated_plugin_has_its_own_dongle(tmp_path, capsys):
    _hot_app(tmp_path)
    config_file = tmp_path / "check.yaml"
    config_file.write_text(
        "reticulumpi:\n"
        "  plugin_paths:\n"
        "    - {pdir}\n"
        "  plugins:\n"
        "    radar: {{enabled: true, device_serial: '00001000'}}\n"
        "    decoder: {{enabled: true, device_serial: '14342860'}}\n".format(pdir=tmp_path)
    )
    app = ReticulumPiApp(config_path=str(config_file))

    assert app.check() is True
    assert "RTL-SDR dongle check:" not in capsys.readouterr().out
