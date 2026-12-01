"""Spectrum scanner plugin — RTL-SDR sweep-based waterfall feed.

Runs ``rtl_power`` as a long-lived subprocess that repeatedly sweeps a
configured frequency range and writes FFT power rows to stdout in CSV
form.  This plugin parses each row, assembles complete sweeps (a sweep
may be split across multiple ``rtl_power`` CSV lines when the span is
wider than the tuner's stable bandwidth, ~2 MHz), and maintains an
in-memory rolling waterfall that the web dashboard reads via
``get_snapshot()``.

Example config (under ``plugins:`` in ``/etc/reticulumpi/config.yaml``):

    spectrum_scanner:
      enabled: true
      freq_start_mhz: 88.0
      freq_stop_mhz: 108.0
      bin_khz: 25.0
      sweep_seconds: 2         # float; 0.1-60 (sub-second needs rtl_power_fftw)
      gain_db: 40.0            # null = auto
      ppm: 0
      waterfall_rows: 512
      device_index: 0
      power_command: rtl_power  # or rtl_power_fftw for faster sweeps

Requirements:
    * ``rtl_power`` available on PATH (package: ``rtl-sdr``).
    * Kernel DVB-T driver blacklisted so userspace tools can claim the
      device (see ``/etc/modprobe.d/blacklist-rtlsdr.conf``).
    * Plugin user must have udev access to the SDR (membership in the
      ``plugdev`` group satisfies the default rtl-sdr udev rule).

If ``rtl_power`` is missing or the device is unreachable, the plugin
logs a warning and stays idle rather than crashing the node.  It
auto-restarts the subprocess on unexpected exit with an exponential
back-off up to ``max_restarts`` attempts.
"""

from __future__ import annotations

import functools
import math
import select
import shutil
import subprocess
import threading
import time
from array import array
from collections import deque
from typing import Any

from reticulumpi import events
from reticulumpi.builtin_plugins.lora_analysis import LoraChannelAnalyzer
from reticulumpi.plugin_base import PluginBase
from reticulumpi.process_supervisor import (
    ManagedProcessGroup,
    ProcessFailure,
    ProcessSpec,
    RestartPolicy,
)
from reticulumpi.rtlsdr import DONGLE_DEDICATED


EVENT_SPECTRUM_SWEEP = events.SPECTRUM_SWEEP
EVENT_SPECTRUM_STATUS = events.SPECTRUM_STATUS

_BUILTIN_PRESETS: dict[str, dict[str, Any]] = {
    "full_sweep": {
        "freq_start_mhz": 52.0,
        "freq_stop_mhz": 2200.0,
        "bin_khz": 100.0,
        "sweep_seconds": 1,
    },
    "fm_broadcast": {
        "freq_start_mhz": 88.0,
        "freq_stop_mhz": 108.0,
        "bin_khz": 25.0,
        "sweep_seconds": 2,
    },
    "lora_us915": {
        "freq_start_mhz": 902.0,
        "freq_stop_mhz": 928.0,
        "bin_khz": 12.5,
        "sweep_seconds": 1,
        "gain_db": 34.0,
        "analysis": "lora_us915",
        "threshold_db": 6.0,
    },
    "aviation": {
        "freq_start_mhz": 118.0,
        "freq_stop_mhz": 137.0,
        "bin_khz": 25.0,
        "sweep_seconds": 2,
    },
}


# E4000 (and most RTL-SDR tuners) support a discrete set of LNA gain
# steps.  rtl_power snaps requested gains to the nearest supported value
# internally, so we don't strictly need to — but we warn the user if the
# request is far off a known step for documentation's sake.
_COMMON_GAIN_STEPS_DB = (
    -1.0,
    1.5,
    4.0,
    6.5,
    9.0,
    11.5,
    14.0,
    16.5,
    19.0,
    21.5,
    24.0,
    29.0,
    34.0,
    42.0,
)

# Elonics E4000 tuner has a local-oscillator dead zone in L-band; sweeps
# that overlap this range produce garbage.  R820T2 has no equivalent
# gap.  We warn (not reject) so the config works unchanged across tuner
# variants — other tuners simply won't report this range as invalid.
_E4000_LO_GAP_MHZ = (1101.0, 1234.0)

# The waterfall keeps every row packed at 2 bytes per bin.  A list of Python
# floats costs about 32 bytes per bin, which for a 52-2200 MHz sweep (24k+
# bins) is close to 1 MB per row and several hundred MB for the default 512
# rows.  Powers are already rounded to 0.1 dB on ingest, so storing tenths of
# a dB loses nothing.  A bin is stored as tenths + _TENTHS_OFFSET, and 0 marks
# a bin rtl_power could not sample.
_TENTHS_OFFSET = 32768
_MAX_TENTHS = 32767


def _pack_row(powers: list[float | None]) -> array[int]:
    """Pack one sweep of 0.1 dB powers; ``None`` marks an unsampled bin."""
    return array(
        "H",
        [
            0
            if power is None
            else _TENTHS_OFFSET + max(-_MAX_TENTHS, min(_MAX_TENTHS, round(power * 10)))
            for power in powers
        ],
    )


@functools.lru_cache(maxsize=1)
def _power_table() -> tuple[float | None, ...]:
    """Every power a packed bin can hold, indexed by its stored value.

    Built on first use (about 2 MB).  Unpacking through it hands out shared
    float objects, so reading the whole waterfall for the dashboard allocates
    lists only, not millions of floats.
    """
    return (None, *((stored - _TENTHS_OFFSET) / 10 for stored in range(1, 65536)))


def _unpack_row(row: array[int]) -> list[float | None]:
    """Return a packed sweep as the powers it was built from."""
    return list(map(_power_table().__getitem__, row))


class SpectrumScanner(PluginBase):
    """Continuous ``rtl_power`` sweep feed for the web dashboard."""

    plugin_name = "spectrum_scanner"
    plugin_version = "0.1.0"
    plugin_description = "RTL-SDR spectrum sweep + waterfall feed"
    sdr_dongle_use = DONGLE_DEDICATED
    broadcast_tier = None
    broadcast_keys = "spectrum"
    _PRESET_SWITCH_COOLDOWN = 3.0

    # --- config validation ---------------------------------------------------

    @staticmethod
    def _validate_freq_params(
        freq_start: float,
        freq_stop: float,
        bin_khz: float,
        sweep_seconds: float,
        gain_db: float | None,
    ) -> None:
        if freq_stop <= freq_start:
            raise ValueError(
                f"freq_stop_mhz ({freq_stop}) must be greater than freq_start_mhz ({freq_start})"
            )
        if not 1.0 <= bin_khz <= 1000.0:
            raise ValueError(f"bin_khz must be 1-1000, got {bin_khz}")
        if not 0.1 <= sweep_seconds <= 60:
            raise ValueError(f"sweep_seconds must be 0.1-60, got {sweep_seconds}")
        if gain_db is not None and not -10.0 <= gain_db <= 60.0:
            raise ValueError(f"gain_db must be -10..60 or null (auto), got {gain_db}")

    def validate_config(self) -> None:
        cfg = self.config

        self._freq_start_mhz = float(cfg.get("freq_start_mhz", 88.0))
        self._freq_stop_mhz = float(cfg.get("freq_stop_mhz", 108.0))

        bin_khz = float(cfg.get("bin_khz", 25.0))
        self._bin_khz = bin_khz

        sweep_seconds = float(cfg.get("sweep_seconds", 2))
        self._sweep_seconds = sweep_seconds

        gain_db = cfg.get("gain_db", 40.0)
        if gain_db is not None:
            gain_db = float(gain_db)
        self._gain_db = gain_db
        self._base_gain_db = self._gain_db

        self._validate_freq_params(
            self._freq_start_mhz,
            self._freq_stop_mhz,
            self._bin_khz,
            self._sweep_seconds,
            self._gain_db,
        )

        self._ppm = int(cfg.get("ppm", 0))

        wf_rows = int(cfg.get("waterfall_rows", 512))
        if not 8 <= wf_rows <= 2048:
            raise ValueError(f"waterfall_rows must be 8-2048, got {wf_rows}")
        self._waterfall_rows = wf_rows

        nf_pct = int(cfg.get("noise_floor_percentile", 25))
        if not 5 <= nf_pct <= 50:
            raise ValueError(f"noise_floor_percentile must be 5-50, got {nf_pct}")
        self._noise_floor_percentile = nf_pct

        self._peak_threshold_db = float(cfg.get("peak_threshold_db", 10.0))
        if not 1.0 <= self._peak_threshold_db <= 30.0:
            raise ValueError(f"peak_threshold_db must be 1.0-30.0, got {self._peak_threshold_db}")

        from reticulumpi.rtlsdr import configured_device

        self._device_id, self._device_selector = configured_device(cfg)
        self._power_command = str(cfg.get("power_command", "rtl_power"))
        self._max_restarts = int(cfg.get("max_restarts", 5))
        self._restart_limit = min(5, max(0, self._max_restarts))
        self._health_interval = float(cfg.get("health_check_interval", 5.0))

        self._snapshot_cache: tuple[int, dict[str, Any]] | None = None
        self._snapshot_bins_version = -1
        self._bins_version = 0
        self._session_id = 0

        # --- Preset system ---
        self._presets: dict[str, dict[str, Any]] = dict(_BUILTIN_PRESETS)
        user_presets = cfg.get("presets")
        if isinstance(user_presets, dict):
            self._presets.update(user_presets)

        default_preset = cfg.get("default_preset")
        if default_preset and default_preset in self._presets:
            self._active_preset: str | None = default_preset
            self._apply_preset_values(self._presets[default_preset])
        elif not user_presets and not default_preset:
            self._active_preset = None
        else:
            self._active_preset = default_preset

        self._switching = False
        self._last_preset_switch: float = 0.0
        self._analyzer: LoraChannelAnalyzer | None = None
        self._supervisor_lock = threading.Lock()
        self._supervisor_alive = False

    # --- presets -------------------------------------------------------------

    def _apply_preset_values(self, preset: dict[str, Any]) -> None:
        """Apply frequency/gain/analysis values from a preset dict."""
        if "freq_start_mhz" in preset:
            self._freq_start_mhz = float(preset["freq_start_mhz"])
        if "freq_stop_mhz" in preset:
            self._freq_stop_mhz = float(preset["freq_stop_mhz"])
        if "bin_khz" in preset:
            self._bin_khz = float(preset["bin_khz"])
        if "sweep_seconds" in preset:
            self._sweep_seconds = float(preset["sweep_seconds"])
        if "gain_db" in preset:
            self._gain_db = float(preset["gain_db"])
        else:
            self._gain_db = self._base_gain_db
        self._validate_freq_params(
            self._freq_start_mhz,
            self._freq_stop_mhz,
            self._bin_khz,
            self._sweep_seconds,
            self._gain_db,
        )

    def _activate_analyzer_for_preset(self, preset: dict[str, Any]) -> None:
        """Instantiate or tear down the LoRa analyzer based on preset analysis key."""
        analysis = preset.get("analysis")
        if analysis and analysis.startswith("lora"):
            region = analysis.replace("lora_", "").upper()
            self._analyzer = LoraChannelAnalyzer(
                region=region,
                threshold_db=float(preset.get("threshold_db", 6.0)),
            )
        else:
            self._analyzer = None

    def switch_preset(self, name: str) -> dict[str, Any]:
        """Switch the active frequency preset at runtime.

        Kills the current rtl_power subprocess, reconfigures frequency
        parameters, clears state, and lets the supervisor relaunch.
        Returns a summary dict suitable for WS response.
        """
        now = time.monotonic()
        if now - self._last_preset_switch < self._PRESET_SWITCH_COOLDOWN:
            raise ValueError(
                f"Preset switch cooldown ({self._PRESET_SWITCH_COOLDOWN}s) — try again shortly"
            )
        if name not in self._presets:
            available = list(self._presets.keys())
            raise ValueError(f"Unknown preset '{name}'. Available: {available}")

        with self._supervisor_lock:
            self._last_preset_switch = now
            preset = self._presets[name]
            self._switching = True
            self._set_status("switching", f"switching to {name}")
            try:
                self.event_bus.publish(events.SPECTRUM_PRESET_SWITCHING, {"preset": name})
            except Exception:
                self.log.debug("event_bus publish failed", exc_info=True)
            try:
                self._terminate_process()

                self._analyzer = None
                self._apply_preset_values(preset)
                self._reset_sweep_state()
                self._activate_analyzer_for_preset(preset)

                self._active_preset = name
                self._restart_count = 0
                self._preset_list_cache = None
            except Exception:
                self._set_status("error", f"preset switch failed: {name}")
                raise
            finally:
                self._switching = False

            if not self._supervisor_alive:
                self._start_thread(self._supervisor_loop, name="spectrum-supervisor")

        try:
            self.event_bus.publish(
                events.SPECTRUM_PRESET_ACTIVE,
                {
                    "preset": name,
                    "freq_start_mhz": self._freq_start_mhz,
                    "freq_stop_mhz": self._freq_stop_mhz,
                    "has_analysis": self._analyzer is not None,
                },
            )
        except Exception:
            self.log.debug("event_bus publish failed", exc_info=True)

        self.log.info(
            "Preset switched to '%s': %.2f-%.2f MHz, %.1f kHz bins",
            name,
            self._freq_start_mhz,
            self._freq_stop_mhz,
            self._bin_khz,
        )
        return {
            "preset": name,
            "freq_start_mhz": self._freq_start_mhz,
            "freq_stop_mhz": self._freq_stop_mhz,
            "has_analysis": self._analyzer is not None,
        }

    def _reset_sweep_state(self) -> None:
        """Clear all rolling sweep state (waterfall, bins, caches)."""
        with self._state_lock:
            self._bins_hz = []
            self._bins_version += 1
            self._session_id += 1
            self._latest_powers_db = []
            self._waterfall.clear()
            self._sweep_count = 0
            self._last_sweep_at = None
            self._snapshot_cache = None
            self._snapshot_bins_version = self._bins_version
            self._segments = {}
            self._current_ts = None
            self._detected_peaks = []
            self._sweep_intervals.clear()
            self._last_sweep_mono = None

    def get_presets(self) -> dict[str, Any]:
        """Return available presets with metadata for the dashboard."""
        presets = []
        for name, p in self._presets.items():
            presets.append(
                {
                    "name": name,
                    "freq_start_mhz": p.get("freq_start_mhz"),
                    "freq_stop_mhz": p.get("freq_stop_mhz"),
                    "has_analysis": bool(p.get("analysis")),
                }
            )
        return {
            "active_preset": self._active_preset,
            "presets": presets,
        }

    # --- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        self._state_lock = threading.Lock()
        self._supervisor_lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._process_group: ManagedProcessGroup | None = None
        self._pid: int | None = None
        self._restart_count = 0
        self._sweep_count = 0
        self._last_sweep_at: float | None = None
        self._rtl_power_path: str | None = None
        self._last_error: str | None = None
        self._status = "starting"
        self._resolved_index: int | None = None
        self._device_lease = None
        self._event_sweep_topic = EVENT_SPECTRUM_SWEEP
        self._event_status_topic = EVENT_SPECTRUM_STATUS

        # Rolling in-memory state the dashboard reads via get_snapshot().
        self._bins_hz: list[int] = []
        self._bins_version = 0
        self._latest_powers_db: list[float | None] = []
        # Rows are packed (see _pack_row); read them through _unpack_row.
        self._waterfall: deque[tuple[float, array[int]]] = deque(maxlen=self._waterfall_rows)

        # Snapshot cache — avoids re-rounding and re-copying on every
        # broadcast cycle when the sweep hasn't changed.
        self._snapshot_cache: tuple[int, dict[str, Any]] | None = None
        self._snapshot_bins_version = -1

        # Peak detection + sweep timing
        self._detected_peaks: list[dict[str, Any]] = []
        self._sweep_intervals: deque[float] = deque(maxlen=60)
        self._last_sweep_mono: float | None = None

        # Parser-local accumulator (flushed per sweep).  Maps
        # segment_start_hz -> (bin_step_hz, [power_db, ...]).
        self._segments: dict[int, tuple[int, list[float | None]]] = {}
        self._current_ts: str | None = None

        try:
            from reticulumpi.rtlsdr import refresh_device_lease

            self._device_lease = refresh_device_lease(
                self._device_lease,
                self._device_id,
                self.plugin_name,
                selector=self._device_selector,
            )
            self._resolved_index = self._device_lease.index
        except (RuntimeError, ValueError) as exc:
            self.log.error("RTL-SDR device resolution failed: %s", exc)
            self._set_status("error", str(exc))

        self._active = True
        self._supervisor_alive = True
        self._start_thread(self._supervisor_loop, name="spectrum-supervisor")

        # E4000 gap warning — informational only.
        gap_lo, gap_hi = _E4000_LO_GAP_MHZ
        if self._freq_start_mhz < gap_hi and self._freq_stop_mhz > gap_lo:
            self.log.warning(
                "Configured span %.2f-%.2f MHz overlaps the E4000 L-band LO "
                "gap (%.0f-%.0f MHz); expect garbage bins in that range if "
                "your tuner is an Elonics E4000.",
                self._freq_start_mhz,
                self._freq_stop_mhz,
                gap_lo,
                gap_hi,
            )

        # Snap-to-step diagnostic.
        if self._gain_db is not None:
            nearest = min(_COMMON_GAIN_STEPS_DB, key=lambda s: abs(s - self._gain_db))
            if abs(nearest - self._gain_db) > 0.6:
                self.log.info(
                    "Requested gain %.1f dB is far from the nearest typical "
                    "tuner step (%.1f dB); rtl_power will snap it internally.",
                    self._gain_db,
                    nearest,
                )

        # Activate LoRa analyzer if the active preset requests it.
        if self._active_preset and self._active_preset in self._presets:
            self._activate_analyzer_for_preset(self._presets[self._active_preset])

        self.log.info(
            "%s started: %.2f-%.2f MHz, %.1f kHz bins, %.1fs sweep%s%s",
            self.plugin_name,
            self._freq_start_mhz,
            self._freq_stop_mhz,
            self._bin_khz,
            self._sweep_seconds,
            f", gain {self._gain_db:.1f} dB" if self._gain_db is not None else ", auto gain",
            f", preset={self._active_preset}" if self._active_preset else "",
        )

    def stop(self) -> None:
        self._active = False
        self._terminate_process()
        self._release_device_lease()
        self._join_threads(timeout=5.0)
        self._set_status("stopped")

    # --- public API (dashboard / monitoring) ---------------------------------

    def get_status(self) -> dict[str, Any]:
        running = self._process is not None and self._process.poll() is None
        return {
            "active": self._active,
            "running": running,
            "pid": self._pid,
            "status": self._status,
            "sweep_count": self._sweep_count,
            "last_sweep_at": self._last_sweep_at,
            "restart_count": self._restart_count,
            "rtl_power_path": self._rtl_power_path,
            "error": self._last_error,
        }

    # How many recent sweeps to include in the snapshot's ``waterfall_tail``.
    # The client maintains its own scrolling canvas history; this tail only
    # carries "new sweeps since last broadcast" (plus a small buffer for
    # reconnects / bursts).  Keeping this small keeps the WebSocket
    # broadcast compact even when the plugin retains hundreds of sweeps
    # internally.
    _SNAPSHOT_TAIL_ROWS = 8

    def get_snapshot(self) -> dict[str, Any]:
        """Return a WebSocket-ready snapshot of the current sweep state.

        Cached on ``_sweep_count`` — repeat calls within the same sweep
        return the cached dict in ~0 ms.  Powers are pre-rounded on
        ingest so no per-call rounding is needed.  ``bins_hz`` is only
        included when the bin grid changes (tracked via ``bins_version``).
        """
        with self._state_lock:
            cached = self._snapshot_cache
            if cached is not None and cached[0] == self._sweep_count:
                return cached[1]

            start = max(0, len(self._waterfall) - self._SNAPSHOT_TAIL_ROWS)
            tail = [self._waterfall[i] for i in range(start, len(self._waterfall))]
            snap: dict[str, Any] = {
                "session_id": self._session_id,
                "status": self._status,
                "error": self._last_error,
                "freq_start_hz": int(self._freq_start_mhz * 1_000_000),
                "freq_stop_hz": int(self._freq_stop_mhz * 1_000_000),
                "bin_hz_requested": int(self._bin_khz * 1000),
                "sweep_seconds": self._sweep_seconds,
                "gain_db": self._gain_db,
                "ppm": self._ppm,
                "sweep_count": self._sweep_count,
                "last_sweep_at": self._last_sweep_at,
                "waterfall_rows": self._waterfall_rows,
                "bins_version": self._bins_version,
                "latest_powers_db": list(self._latest_powers_db),
                "waterfall_tail": [_unpack_row(row) for _, row in tail],
                "waterfall_tail_times": [round(ts, 3) for ts, _ in tail],
            }
            if self._bins_version != self._snapshot_bins_version:
                snap["bins_hz"] = list(self._bins_hz)
                self._snapshot_bins_version = self._bins_version

            # Peak detection
            snap["detected_peaks"] = list(self._detected_peaks)

            # Sweep rate
            intervals = self._sweep_intervals
            if intervals:
                avg_interval = sum(intervals) / len(intervals)
                snap["sweep_rate_hz"] = round(1.0 / avg_interval, 3) if avg_interval > 0 else None
            else:
                snap["sweep_rate_hz"] = None

            # Preset metadata
            snap["active_preset"] = self._active_preset
            snap["switching"] = self._switching
            if self._presets:
                if not hasattr(self, "_preset_list_cache") or self._preset_list_cache is None:
                    self._preset_list_cache = [
                        {
                            "name": n,
                            "freq_start_mhz": p.get("freq_start_mhz"),
                            "freq_stop_mhz": p.get("freq_stop_mhz"),
                            "has_analysis": bool(p.get("analysis")),
                        }
                        for n, p in self._presets.items()
                    ]
                snap["available_presets"] = self._preset_list_cache

            # LoRa channel analysis (when active preset has analysis and bins populated)
            if self._analyzer is not None and self._bins_hz:
                snap["channel_analysis"] = self._analyzer.get_channel_analysis(
                    bins_hz=self._bins_hz,
                )

            self._snapshot_cache = (self._sweep_count, snap)
            return snap

    _HISTORY_MAX_JSON_BYTES = 32_000_000
    _DOWNSAMPLE_BIN_THRESHOLD = 500

    def get_history(self) -> dict[str, Any]:
        """Return the in-memory waterfall buffer for one-shot backfill.

        ``get_snapshot()`` deliberately ships only the last few sweeps to
        keep every WebSocket broadcast small. This method returns the
        rolling buffer so the dashboard can backfill its waterfall canvas
        on first load.

        The number of rows is capped so the serialised JSON stays under
        ``_HISTORY_MAX_JSON_BYTES`` — wide spans (e.g. 52–2200 MHz)
        produce 24k+ bins per row, and an uncapped history would exceed
        browser WebSocket message limits.
        """
        with self._state_lock:
            n_bins = len(self._bins_hz) if self._bins_hz else 0
            bins_hz = list(self._bins_hz) if self._bins_hz else []
            bins_version = self._bins_version
            sweep_count = self._sweep_count
            waterfall_rows = self._waterfall_rows
            wf = list(self._waterfall)
            analyzer = self._analyzer

        downsample = n_bins > self._DOWNSAMPLE_BIN_THRESHOLD

        if n_bins > 0:
            bytes_full = n_bins * 7
            if downsample:
                bytes_half = bytes_full // 2
                avg_bytes = int(0.25 * bytes_full + 0.75 * bytes_half)
            else:
                avg_bytes = bytes_full
            max_rows = max(16, self._HISTORY_MAX_JSON_BYTES // avg_bytes)
        else:
            max_rows = waterfall_rows

        if len(wf) > max_rows:
            wf = wf[-max_rows:]

        full_res_start = max(0, len(wf) - len(wf) // 4) if downsample else 0

        rows_out = []
        for i, (_, row) in enumerate(wf):
            if downsample and i < full_res_start:
                rows_out.append(_unpack_row(row[::2]))
            else:
                rows_out.append(_unpack_row(row))

        hist: dict[str, Any] = {
            "available": True,
            "sweep_count": sweep_count,
            "bins_version": bins_version,
            "waterfall_rows": waterfall_rows,
            "rows": rows_out,
            "row_timestamps": [round(ts, 3) for ts, _ in wf],
        }
        if downsample and full_res_start > 0:
            hist["downsample_factor"] = 2
            hist["full_res_start_idx"] = full_res_start
        if bins_hz:
            hist["bin_count"] = len(bins_hz)
            hist["bins_hz"] = bins_hz
            if downsample and full_res_start > 0:
                hist["bins_hz_half"] = bins_hz[::2]
        if analyzer is not None:
            hist["channel_power_history"] = analyzer.get_channel_power_history()
        return hist

    # --- supervisor ----------------------------------------------------------

    def _supervisor_loop(self) -> None:
        """Launch rtl_power once; on exit, back off and retry up to max_restarts."""
        self._supervisor_alive = True
        try:
            self._supervisor_loop_inner()
        finally:
            self._supervisor_alive = False

    def _supervisor_loop_inner(self) -> None:
        self._rtl_power_path = shutil.which(self._power_command)
        if not self._rtl_power_path:
            self._set_status(
                "unavailable",
                f"{self._power_command} not found on PATH",
            )
            self.log.warning(
                "%s binary not found; %s will stay idle.",
                self._power_command,
                self.plugin_name,
            )
            self.mark_degraded(self._last_error or f"{self._power_command} unavailable")
            self._release_device_lease()
            return
        try:
            if self._device_lease is None:
                self._refresh_device_lease()
            self._launch_rtl_power()
        except Exception as exc:
            self._set_status("error", f"launch failed: {exc}")
            self.mark_degraded(str(exc))
            self._release_device_lease()
            self.log.exception("Failed to launch rtl_power")

    def _launch_rtl_power(self) -> None:
        cmd = self._build_cmd()
        self.log.debug("Launching: %s", " ".join(cmd))
        group: ManagedProcessGroup
        group = ManagedProcessGroup(
            [self._rtl_power_spec(cmd)],
            restart_policy=RestartPolicy(max_restarts=self._restart_limit),
            on_started=lambda processes, restarted: self._on_process_started(
                group,
                processes,
                restarted,
            ),
            on_unexpected_exit=lambda failure: self._on_process_failure(group, failure),
            on_restart=lambda attempt, delay: self._on_process_restart(
                group,
                attempt,
                delay,
            ),
            on_restart_failed=lambda error, attempt: self._on_process_restart_failed(
                group,
                error,
                attempt,
            ),
            on_exhausted=lambda failure: self._on_process_exhausted(group, failure),
        )
        self._process_group = group
        try:
            group.start()
        except Exception:
            if self._process_group is group:
                self._process_group = None
            raise

    @staticmethod
    def _rtl_power_spec(cmd: list[str]) -> ProcessSpec:
        return ProcessSpec(
            tuple(cmd),
            name="rtl_power",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

    def _on_process_started(
        self,
        group: ManagedProcessGroup,
        processes: tuple[subprocess.Popen[Any], ...],
        restarted: bool,
    ) -> None:
        process = processes[0]
        if self._process_group is not group or not self._active:
            raise RuntimeError("stale rtl_power launch completed after scanner stop")
        self._process = process
        self._pid = process.pid
        self._current_ts = None
        self._segments = {}
        self._restart_count = group.restart_count if restarted else 0
        self._set_status("running")
        if self.plugin_state.value == "ready":
            self.mark_ready()
        self._start_thread(
            lambda: self._parser_loop(process),
            name="spectrum-parser",
        )
        self.log.info(
            "Started rtl_power sweep %.2f-%.2f MHz (PID %d)",
            self._freq_start_mhz,
            self._freq_stop_mhz,
            self._pid,
        )

    def _on_process_failure(
        self,
        group: ManagedProcessGroup,
        failure: ProcessFailure,
    ) -> None:
        if self._process_group is not group:
            return
        self._set_status(
            "restarting",
            f"{failure.stage_name or 'rtl_power'}: {failure.reason} (rc={failure.returncode})",
        )
        self.mark_degraded(self._last_error or failure.reason)
        self._release_device_lease()

    def _on_process_restart(
        self,
        group: ManagedProcessGroup,
        attempt: int,
        delay: float,
    ) -> None:
        if self._process_group is not group or not self._active:
            raise RuntimeError("spectrum scanner stopped during restart backoff")
        self._set_status("restarting", f"backoff {delay:.0f}s")
        self._refresh_device_lease()
        group.replace_specs([self._rtl_power_spec(self._build_cmd())])
        self._restart_count = attempt

    def _on_process_restart_failed(
        self,
        group: ManagedProcessGroup,
        error: BaseException,
        attempt: int,
    ) -> None:
        if self._process_group is not group:
            return
        self._restart_count = attempt
        self._set_status("restarting", f"restart {attempt} failed: {error}")
        self.mark_degraded(self._last_error or str(error))
        self._release_device_lease()

    def _on_process_exhausted(
        self,
        group: ManagedProcessGroup,
        failure: ProcessFailure,
    ) -> None:
        if self._process_group is not group:
            return
        self._restart_count = group.restart_count
        self._set_status(
            "error",
            f"rtl_power exceeded restart limit ({self._restart_limit}): {failure.reason}",
        )
        self.mark_degraded(self._last_error or failure.reason)
        self._release_device_lease()

    def _refresh_device_lease(self) -> None:
        from reticulumpi.rtlsdr import invalidate_cache, refresh_device_lease

        invalidate_cache()
        self._device_lease = refresh_device_lease(
            self._device_lease,
            self._device_id,
            self.plugin_name,
            selector=self._device_selector,
        )
        self._resolved_index = self._device_lease.index

    def _release_device_lease(self) -> None:
        lease = getattr(self, "_device_lease", None)
        self._device_lease = None
        if lease is not None:
            try:
                lease.release()
            except Exception:
                self.log.debug("SDR device release failed", exc_info=True)

    def _build_cmd(self) -> list[str]:
        assert self._rtl_power_path is not None
        freq_arg = f"{self._freq_start_mhz:.3f}M:{self._freq_stop_mhz:.3f}M:{self._bin_khz:.3f}k"
        cmd = [
            self._rtl_power_path,
            "-f",
            freq_arg,
            "-i",
            f"{self._sweep_seconds:g}s",
            "-d",
            str(self._resolved_index if self._resolved_index is not None else self._device_id),
            "-p",
            str(self._ppm),
        ]
        if self._gain_db is not None:
            cmd += ["-g", f"{self._gain_db:.1f}"]
        # Run forever; write CSV to stdout.
        cmd += ["-e", "0", "-"]
        return cmd

    def _terminate_process(self) -> None:
        group = getattr(self, "_process_group", None)
        self._process_group = None
        self._process = None
        self._pid = None
        if group is not None:
            group.stop()

    # --- parser --------------------------------------------------------------

    def _parser_loop(self, proc: subprocess.Popen[Any] | None = None) -> None:
        """Read rtl_power CSV from stdout, assembling one sweep per timestamp."""
        proc = proc or self._process
        if proc is None or proc.stdout is None:
            return
        fd = proc.stdout.fileno()
        try:
            while self._active and self._process is proc and proc.poll() is None:
                ready, _, _ = select.select([fd], [], [], 0.5)
                if not ready:
                    continue
                raw = proc.stdout.readline()
                if not raw:
                    break
                line = (
                    raw.strip()
                    if isinstance(raw, str)
                    else raw.decode("utf-8", errors="replace").strip()
                )
                if not line or line.startswith("#"):
                    continue
                try:
                    self._handle_csv_line(line)
                except Exception:
                    self.log.debug("CSV parse error: %s", line[:80], exc_info=True)
        except (ValueError, OSError):
            pass
        except Exception:
            self.log.exception("Parser loop crashed")
        finally:
            if self._process is proc:
                self._flush_current_sweep()
                group = self._process_group
                if self._active and group is not None and group.running:
                    group.notify_unexpected_eof(0, "rtl_power stdout reached EOF")

    def _handle_csv_line(self, line: str) -> None:
        # rtl_power CSV:
        #   date, time, freq_lo_hz, freq_hi_hz, bin_step_hz, samples, dB0, dB1, ...
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 7:
            return
        try:
            ts = parts[0] + " " + parts[1]
            freq_lo = int(float(parts[2]))
            _freq_hi = int(float(parts[3]))  # unused directly; we derive from bin_step × count
            bin_step = int(float(parts[4]))
            # parts[5] = samples count, unused
            # rtl_power can emit "nan" / "-inf" for bins it couldn't
            # sample (DC-spike filter edges, tuner settling, etc.).
            # float() parses those successfully but they break strict
            # JSON serialization and corrupt auto-scale / colourmap
            # math downstream.  Substitute None (JSON null) so the
            # bin *position* is preserved — dbs is indexed by position
            # to compute per-bin frequencies in _flush_current_sweep.
            dbs: list[float | None] = []
            for x in parts[6:]:
                if not x:
                    dbs.append(None)
                    continue
                v = float(x)
                dbs.append(v if math.isfinite(v) else None)
        except (ValueError, IndexError):
            return
        if not dbs or bin_step <= 0:
            return

        if self._current_ts is not None and ts != self._current_ts:
            self._flush_current_sweep()

        self._current_ts = ts
        self._segments[freq_lo] = (bin_step, dbs)

    def _detect_peaks(
        self,
        freqs: list[int],
        powers: list[float | None],
        noise_floor: float,
    ) -> list[dict[str, Any]]:
        """Find local maxima above noise_floor + threshold.  Returns up to 20 peaks."""
        threshold = noise_floor + self._peak_threshold_db
        peaks: list[dict[str, Any]] = []
        n = len(powers)
        for i in range(n):
            p = powers[i]
            if p is None or p <= threshold:
                continue
            # Local maximum: higher than both neighbors (edges only need one side)
            left = powers[i - 1] if i > 0 else None
            right = powers[i + 1] if i < n - 1 else None
            if left is not None and left >= p:
                continue
            if right is not None and right >= p:
                continue
            peaks.append(
                {
                    "freq_hz": freqs[i],
                    "freq_mhz": round(freqs[i] / 1_000_000, 4),
                    "power_db": p,
                    "excess_db": round(p - noise_floor, 1),
                }
            )
        # Sort by power descending, cap at 20
        peaks.sort(key=lambda pk: pk["power_db"], reverse=True)
        return peaks[:20]

    def _flush_current_sweep(self) -> None:
        """Assemble accumulated segments into a complete sweep; publish + roll waterfall."""
        segs = self._segments
        self._segments = {}
        if not segs:
            return

        freqs: list[int] = []
        powers: list[float | None] = []
        for freq_lo in sorted(segs.keys()):
            step, dbs = segs[freq_lo]
            for i, db in enumerate(dbs):
                freqs.append(freq_lo + i * step)
                powers.append(round(db, 1) if db is not None else None)

        if not freqs:
            return

        now = time.time()
        now_mono = time.monotonic()
        packed = _pack_row(powers)

        # Peak detection — compute noise floor from valid powers
        valid = [p for p in powers if p is not None]
        if valid:
            valid_sorted = sorted(valid)
            idx = min(
                int(len(valid_sorted) * self._noise_floor_percentile / 100),
                len(valid_sorted) - 1,
            )
            nf = valid_sorted[idx]
            detected = self._detect_peaks(freqs, powers, nf)
        else:
            detected = []

        with self._state_lock:
            if freqs != self._bins_hz:
                self._bins_hz = freqs
                self._bins_version += 1
            self._latest_powers_db = powers
            self._waterfall.append((now, packed))
            self._sweep_count += 1
            self._last_sweep_at = now
            self._snapshot_cache = None
            self._detected_peaks = detected
            # Sweep timing
            if self._last_sweep_mono is not None:
                self._sweep_intervals.append(now_mono - self._last_sweep_mono)
            self._last_sweep_mono = now_mono

        # Feed LoRa channel analyzer if active
        analyzer = self._analyzer
        if analyzer is not None:
            triggers = analyzer.on_sweep(
                freqs,
                powers,
                timestamp=now,
                sweep_seconds=self._sweep_seconds,
            )
            for payload in triggers:
                try:
                    self.event_bus.publish(events.LORA_CAPTURE_TRIGGER, payload)
                except Exception:
                    self.log.debug("capture trigger publish failed", exc_info=True)

        # Fire-and-forget event bus notification for any subscribers
        # (the dashboard pulls via get_snapshot() so it doesn't rely on
        # this — but external plugins could tap in).
        # Throttle full bins publish to at most once per second to avoid
        # flooding the event bus on fast sweep rates.
        last_full = getattr(self, "_last_full_publish", 0.0)
        if now_mono - last_full >= 1.0:
            self._last_full_publish = now_mono
            try:
                self.event_bus.publish(
                    self._event_sweep_topic,
                    {
                        "timestamp": now,
                        "sweep_count": self._sweep_count,
                        "bin_count": len(freqs),
                        "freq_start_hz": freqs[0],
                        "freq_stop_hz": freqs[-1],
                        "bins_hz": tuple(freqs),
                        "powers_db": tuple(powers),
                    },
                )
            except Exception:
                self.log.debug("event_bus publish failed", exc_info=True)

    # --- status helper -------------------------------------------------------

    def _set_status(self, status: str, error: str | None = None) -> None:
        with self._state_lock:
            prev = self._status
            self._status = status
            self._last_error = error
        if status != prev:
            try:
                self.event_bus.publish(
                    self._event_status_topic,
                    {"status": status, "error": error, "timestamp": time.time()},
                )
            except Exception:
                self.log.debug("event_bus publish failed", exc_info=True)
