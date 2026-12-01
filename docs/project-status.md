# Project Status

Last verified: **2026-12-01**, against `main` at commit `1284b5d`.

This page says where ReticulumPi stands: what runs, what is supported, what is not, and what is
still open. Read it before picking up work. Every statement about a test run or a device names
the commit, run, or date it was observed on. Update the date above when you re-verify it.

The previous version of this page was a September 2026 recovery roadmap built around the
offline-signed release pipeline. That pipeline was retired in November 2026, so the roadmap no
longer describes planned work. It remains in Git history (`git log -- docs/project-status.md`).

## Where things stand

**Code.** `main` is at `1284b5d`. The full suite passes on that code: 4,403 tests in a local run on
2026-12-01 (macOS, Python 3.14), and CI run `46682239206` (attempt 1) passed for the same commit
on Python 3.11 and 3.12. Tests mock all radios, serial ports, and external tools; none of them
touches hardware.

**Production.** One node runs this code: a Raspberry Pi 5 on Ubuntu 24.04 (ARM64) with Python
3.12.3. Since 2026-12-01 15:01 UTC it has run the wheel built from `342bfa4`. That is `main`
without its latest merge, the NomadNet storage-limit option, which does not affect a node whose
NomadNet config already exists. All 29 enabled plugins loaded and started at that start, and no
errors were logged. Before 2026-11-30 the node ran an editable checkout from June 2026.

**Releases.** None has been published. `v0.3.7` (2026-08-14) is the latest tag and `main` is 68
commits past it. Versions come from `setuptools-scm`; see [release process](release-process.md).

**Deployment.** By hand. The transactional installer and its package builders were removed in
November 2026, so nothing in the repository installs or upgrades a node.
[Installation layout](install-layout.md) describes what the systemd units expect. An update that
changes only the wheel is a service stop, a `pip install` of the new wheel, a config check, and a
start; the one on 2026-12-01 took the node down for 39 seconds.

## What works

"Automated tests" means the mocked suite above. "In use on the production node" means the
feature was enabled and its service healthy on the node on 2026-12-01; it is an observation of one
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
| Refusing a dedicated dongle that is assigned twice | Yes | Yes | Deployed; the node has no such conflict, so it has never triggered |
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
  scheduler. Either one is blocked at startup when its dongle is also assigned to another SDR
  plugin, and `reticulumpi --check` reports the conflict. The FM receiver and the six signal
  decoders go through the scheduler and can share one dongle.
- **A NomadNet propagation node's memory follows its message count.** On the production node,
  170,000 stored messages cost the NomadNet daemon about 350 MB. The plugin limits the store to
  150 MB of messages in a NomadNet config it creates, but it never edits one that already exists;
  see [Built-in plugins](plugins.md#propagation-node-storage).
- **Automatic OS updates restart the services.** On Ubuntu, unattended upgrades restart
  `reticulumpi` and `rnsd` when a library they load is updated. The optional needrestart example
  in [host configuration](host-configuration.md#automatic-os-updates) prevents that. The production
  node has it installed, so its services keep an old library until someone restarts them.
- **No installer.** Installing and upgrading a node is manual, and there is no rollback tooling.
- **No offline installation.** A node needs Internet access, or wheels fetched by hand, to
  install its dependencies.
- **No hardware test tooling.** The lab hardware-in-the-loop runner was removed in November 2026.
  [Hardware validation](hardware-validation.md) keeps the manual acceptance checks.
- **Operator guide covers part of the plugin set.** [Built-in plugins](plugins.md) documents the
  commonly deployed ones. Every built-in plugin except the deprecated `lora_scanner` has an
  annotated section in `config/reticulumpi/config.example.yaml`.

## What changed

Since the September 2026 snapshot:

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

On 2026-12-01:

- The Spectrum Scanner stores its waterfall at 2 bytes per bin instead of about 32. A
  24,576-bin sweep measured 786 KB per row before and 51 KB after. On the production node the
  main process had been gaining 1.6 MB a minute, still doing so more than two hours after a
  start; 50 minutes after the fixed build started it held 225 MB and was gaining about 0.2 MB a
  minute.
- A dedicated SDR plugin whose dongle is assigned twice is blocked at startup instead of racing
  the other plugin for the device.
- `nomadnet_server` gained `message_storage_limit_mb`, default 150.
- A needrestart host example and its guide were added, after an unattended upgrade restarted the
  node's services at 06:32 CST.
- Nine built-in plugins that had no section in the example config now have one.

## Open work

Nothing is scheduled. These are the gaps a next piece of work would most likely address:

- A repeatable way to deploy a build to a node. The wheel-only update is a sequence of manual
  steps that is not written down in the repository.
- Watching the node's memory over days. The waterfall fix has been observed for under an hour,
  and the NomadNet limit set on the node (150 MB) has not yet been reached, so it has not been
  seen trimming.
- Trying the features marked "No" in the last column above on hardware before relying on them.
- Operator documentation for the plugins that [Built-in plugins](plugins.md) does not cover.
- Four options that a plugin reads but never uses: `scan_freqs_mhz` and `stale_timeout` in
  `radiosonde_tracker`, `station_id` in `acars_decoder`, and `max_restarts` in
  `noaa_apt_decoder`.

## Working rules

[`AGENTS.md`](../AGENTS.md) holds the standing rules for changes: what tests and CI are for, what
needs human approval (merges, tags, anything that changes the production node), and how to
validate a change.
