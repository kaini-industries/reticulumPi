"""Keep site-specific values out of the host configuration examples under ``config/host``."""

from __future__ import annotations

import re
from pathlib import Path

HOST_EXAMPLES = Path(__file__).resolve().parents[1] / "config" / "host"
PLACEHOLDER = "REPLACE_WITH_"


def _examples() -> list[Path]:
    return sorted(path for path in HOST_EXAMPLES.rglob("*") if path.is_file())


def test_serials_network_name_and_passphrase_are_placeholders():
    serials = [
        value
        for path in (HOST_EXAMPLES / "udev").iterdir()
        for value in re.findall(r'ATTRS?\{serial\}=="([^"]*)"', path.read_text(encoding="utf-8"))
    ]
    hostapd = (HOST_EXAMPLES / "hotspot/hostapd.conf.example").read_text(encoding="utf-8")

    assert serials
    assert all(serial.startswith(PLACEHOLDER) for serial in serials), serials
    for key in ("ssid", "wpa_passphrase"):
        values = re.findall(rf"^{key}=(.*)$", hostapd, re.MULTILINE)
        assert values and all(value.startswith(PLACEHOLDER) for value in values), key


def test_examples_contain_no_site_specific_identifiers():
    allowed_addresses = {"10.0.0.1", "10.0.0.10", "10.0.0.50", "255.255.255.0", "127.0.0.53"}

    assert _examples()
    for path in _examples():
        text = path.read_text(encoding="utf-8")
        relative = path.relative_to(HOST_EXAMPLES).as_posix()
        addresses = set(re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", text))
        assert addresses <= allowed_addresses, (relative, addresses - allowed_addresses)
        # Long hexadecimal or all-digit runs are how USB serial numbers look.
        assert not re.findall(r'=="(?:[0-9A-Fa-f]{12,}|\d{6,})"', text), relative
        assert not re.search(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b", text), relative
