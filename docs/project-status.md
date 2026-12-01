# Project Status

Last verified: **2026-11-30**, against `main` at commit `c5e7c63`.

This page says where ReticulumPi stands: what runs, what is supported, what is not, and what is
still open. Read it before picking up work. Every statement about a test run or a device names
the commit, run, or date it was observed on. Update the date above when you re-verify it.

The previous version of this page was a September 2026 recovery roadmap built around the
offline-signed release pipeline. That pipeline was retired in November 2026, so the roadmap no
longer describes planned work. It remains in Git history (`git log -- docs/project-status.md`).

## Where things stand

**Code.** `main` is at `c5e7c63`. The full suite passes on that code: 4,372 tests in a local run on
2026-11-30 (macOS, Python 3.14), and CI run `46573615480` (attempt 1) passed for the same commit
on Python 3.11 and 3.12. Tests mock all radios, serial ports, and external tools; none of them
touches hardware.

**Production.** One node runs this code: a Raspberry Pi 5 on Ubuntu 24.04 (ARM64) with Python
3.12.3. Since 2026-12-01 04:13 UTC it has run the wheel built from `c5e7c63`, with 29 plugins
enabled. About an hour after that start the service had not restarted and had logged no warnings
or errors. Before 2026-11-30 the node ran an editable checkout from June 2026.

**Releases.** None has been published. `v0.3.7` (2026-08-14) is the latest tag and `main` is 58
commits past it. Versions come from `setuptools-scm`; see [release process](release-process.md).

**Deployment.** By hand. The transactional installer and its package builders were removed in
November 2026, so nothing in the repository installs or upgrades a node.
[Installation layout](install-layout.md) describes what the systemd units expect.

## What works

"Automated tests" means the mocked suite above. "In use on the production node" means the
feature was enabled and its service healthy on the node on 2026-11-30; it is an observation of one
device, not a qualification.

| Capability | Implemented | Automated tests | In use on the production node |
| --- | --- | --- | --- |
| Plugin lifecycle, dependencies, cleanup | Yes | Yes | Yes |
| Reticulum TCP and Auto interfaces | Yes | Yes | Yes |
| RNode LoRa interface | Yes | Yes | Yes (one RNode) |
| Several RNodes on one node | Yes | Yes | No |
| Meshtastic gateway | Yes | Yes | Yes |
| MeshCore gateway | Yes | Yes | Yes |
| Meshtastic to MeshCore bridge | Yes | Yes | Yes |
| Two gateways of the same type | No | No | No |
| Exclusive serial ownership across radios | Yes | Yes | Yes |
| GPS telemetry | Yes | Yes | Yes |
| ADS-B and spectrum scanner, one dongle each | Yes | Yes | Yes |
| FM receiver | Yes | Yes | Yes |
| Signal decoders sharing a dongle (AIS, ACARS, ISM, NOAA APT, radiosonde, weather alert) | Yes | Yes | No |
| Dashboard | Yes | Yes, including Chromium tests in CI | Yes |
| Container image | Yes | Weekly CI build; last run on `main` passed 2026-12-01 UTC | No |
| Installer, upgrade, and rollback tooling | Removed | No | No |
| Installation without Internet access | No | No | No |

Not observed on any device: Raspberry Pi OS Bookworm with Python 3.11. It is a supported
platform and CI runs the suite on Python 3.11, but the only node runs Ubuntu 24.04.

## Known limits

- **One gateway per type.** A node runs one `meshtastic_gateway` and one `meshcore_gateway`.
  Plugins are registered by name, and the messaging hub, bridge, responder, and dashboard look a
  gateway up by that name, so a second radio of the same type cannot be added as another
  gateway. Different radio types run side by side, and so do several RNodes as Reticulum
  interfaces. Lifting this limit is not planned.
- **ADS-B and the spectrum scanner need a dongle each.** They do not go through the SDR
  scheduler. The FM receiver and the six signal decoders do, and can share one dongle.
- **No installer.** Installing and upgrading a node is manual, and there is no rollback tooling.
- **No offline installation.** A node needs Internet access, or wheels fetched by hand, to
  install its dependencies.
- **No hardware test tooling.** The lab hardware-in-the-loop runner was removed in November 2026.
  [Hardware validation](hardware-validation.md) keeps the manual acceptance checks.
- **Operator guide covers part of the plugin set.** [Built-in plugins](plugins.md) documents the
  commonly deployed ones. Every built-in plugin except the deprecated `lora_scanner` has an
  annotated section in `config/reticulumpi/config.example.yaml`.

## What changed since the September 2026 snapshot

- The offline-signed release pipeline, its workflows, and its promotion gates were retired
  without publishing a release. Its frozen evidence stays in the repository unchanged.
- The transactional installer, its package builders, and the lab hardware-in-the-loop runner
  were removed.
- Pull-request CI was cut to the checks that exercise code which runs on the device. The
  container build and scans moved to a weekly workflow.
- The production node moved from the June checkout to a wheel built from `main`, with state under
  `/var/lib/reticulumpi`. Defects found during that move were fixed: loss of the control socket
  when the service stopped, missing unit ordering after `rnsd` and `gpsd`, a dependency pin with
  no ARM64 wheel, and a full copy of every plugin database on every start.

## Open work

Nothing is scheduled. These are the gaps a next piece of work would most likely address:

- A repeatable way to deploy a build to a node. Today it is a sequence of manual steps.
- Trying the features marked "No" in the last column above on hardware before relying on them.
- Operator documentation for the plugins that [Built-in plugins](plugins.md) does not cover.

## Working rules

[`AGENTS.md`](../AGENTS.md) holds the standing rules for changes: what tests and CI are for, what
needs human approval (merges, tags, anything that changes the production node), and how to
validate a change.
