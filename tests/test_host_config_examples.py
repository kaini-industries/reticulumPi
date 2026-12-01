"""Regression tests for the host configuration examples under ``config/host``."""

from __future__ import annotations

import configparser
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOST_EXAMPLES = ROOT / "config" / "host"
GUIDE = ROOT / "docs" / "host-configuration.md"
PLACEHOLDER = "REPLACE_WITH_"


def _examples() -> list[Path]:
    return sorted(path for path in HOST_EXAMPLES.rglob("*") if path.is_file())


def _active_lines(path: Path) -> list[str]:
    return [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def _parse_unit_fragment(path: Path) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None, strict=True)
    parser.optionxform = str
    parser.read_string(path.read_text(encoding="utf-8"))
    return parser


def test_every_example_is_listed_in_the_guide_and_states_its_install_path():
    guide = GUIDE.read_text(encoding="utf-8")
    examples = _examples()

    assert examples, "config/host has no examples"
    for path in examples:
        assert path.suffix == ".example", path
        relative = path.relative_to(HOST_EXAMPLES).as_posix()
        assert f"(../config/host/{relative})" in guide, relative
        header = "\n".join(path.read_text(encoding="utf-8").splitlines()[:6])
        assert "Install as /etc/" in header, relative

    linked = set(re.findall(r"\(\.\./config/host/([^)]+)\)", guide))
    assert linked == {path.relative_to(HOST_EXAMPLES).as_posix() for path in examples}


def test_udev_examples_carry_placeholders_instead_of_device_serials():
    for name in ("99-reticulumpi-radios.rules.example", "99-rtlsdr.rules.example"):
        rules = _active_lines(HOST_EXAMPLES / "udev" / name)
        serials = [
            value for line in rules for value in re.findall(r'ATTRS?\{serial\}=="([^"]*)"', line)
        ]

        assert serials, name
        assert all(serial.startswith(PLACEHOLDER) for serial in serials), (name, serials)
        # Every rule assigns something and none makes a device world-accessible.
        for line in rules:
            assert line.startswith('SUBSYSTEM=="'), line
            assert re.search(r'(SYMLINK\+|MODE|ATTR\{power/control\})="', line), line
            assert 'MODE="0666"' not in line, line


def test_radio_rules_create_the_device_names_the_documentation_uses():
    rules = "\n".join(_active_lines(HOST_EXAMPLES / "udev" / "99-reticulumpi-radios.rules.example"))
    documented = "\n".join(
        (ROOT / relative).read_text(encoding="utf-8")
        for relative in (
            "config/reticulumpi/config.example.yaml",
            "docs/connectivity-guide.md",
            "docs/plugins.md",
        )
    )

    for alias in ("rnode", "meshtastic", "meshcore", "gps"):
        assert f'SYMLINK+="{alias}"' in rules, alias
        assert f"/dev/{alias}" in documented, alias
    gpsd = (HOST_EXAMPLES / "gps/gpsd.default.example").read_text(encoding="utf-8")
    assert 'DEVICES="/dev/gps"' in gpsd


def test_hotspot_examples_hold_no_network_name_or_passphrase_and_agree_on_addresses():
    hostapd = dict(
        line.split("=", 1) for line in _active_lines(HOST_EXAMPLES / "hotspot/hostapd.conf.example")
    )
    dnsmasq = _active_lines(HOST_EXAMPLES / "hotspot/dnsmasq.conf.example")
    network = _parse_unit_fragment(HOST_EXAMPLES / "hotspot/10-wlan0-ap.network.example")

    assert hostapd["ssid"].startswith(PLACEHOLDER)
    assert hostapd["wpa_passphrase"].startswith(PLACEHOLDER)
    assert hostapd["wpa"] == "2"
    assert hostapd["rsn_pairwise"] == "CCMP"

    interface = hostapd["interface"]
    assert f"interface={interface}" in dnsmasq
    assert network["Match"]["Name"] == interface
    address = network["Network"]["Address"].split("/")[0]
    assert f"dhcp-option=3,{address}" in dnsmasq
    assert f"dhcp-option=6,{address}" in dnsmasq
    assert network["Network"]["DHCPServer"] == "no"


def test_systemd_drop_in_examples_parse_and_set_only_the_documented_keys():
    expected = {
        "root-slice-oomd.conf.example": {"Slice": {"ManagedOOMSwap": "kill"}},
        "system-slice-oomd.conf.example": {
            "Slice": {
                "ManagedOOMMemoryPressure": "kill",
                "ManagedOOMMemoryPressureLimit": "60%",
            }
        },
        "dnsmasq-after-hostapd.conf.example": {
            "Unit": {"After": "hostapd.service", "Wants": "hostapd.service"}
        },
    }
    found = {path.name for path in (HOST_EXAMPLES / "systemd").iterdir()}

    assert found == set(expected)
    for name, sections in expected.items():
        parser = _parse_unit_fragment(HOST_EXAMPLES / "systemd" / name)
        assert {section: dict(parser[section]) for section in parser.sections()} == sections


def test_examples_contain_no_site_specific_identifiers():
    allowed_addresses = {"10.0.0.1", "10.0.0.10", "10.0.0.50", "255.255.255.0", "127.0.0.53"}

    for path in _examples():
        text = path.read_text(encoding="utf-8")
        relative = path.relative_to(HOST_EXAMPLES).as_posix()
        addresses = set(re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", text))
        assert addresses <= allowed_addresses, (relative, addresses - allowed_addresses)
        # Long hexadecimal or all-digit runs are how USB serial numbers look.
        assert not re.findall(r'=="(?:[0-9A-Fa-f]{12,}|\d{6,})"', text), relative
        assert not re.search(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b", text), relative
