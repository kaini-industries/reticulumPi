# Production Compatibility Runbook — July 2026

> **Status, November 2026:** the offline-signed release pipeline, its GitHub workflows, and its
> promotion gates were retired without publishing a release. This runbook is kept as a
> dated record of the migration contract; the workflow-based acquisition steps below no longer
> exist.

This document is the redacted compatibility contract for migrating the existing production node
to the refactored ReticulumPi release. It intentionally excludes credentials, network addresses,
identity hashes, radio/device serials, MQTT content, and geographic data.

## Release-blocking baseline

The observed production baseline is **Ubuntu 24.04, ARM64, and Python 3.12**. Local platform policy
and a digest-pinned Noble systemd lane now model this tuple alongside Raspberry Pi OS Bookworm and
Python 3.11. The release must not be installed until the Noble image has executed the exact
hash-locked candidate successfully; static CI wiring alone is not qualification. Bookworm evidence
cannot substitute for qualifying the actual production baseline.

Production currently uses a legacy mixed layout: application code and its environment are under
`/opt`, while service-owned configuration, identities, databases, and other durable state are
under the service account's `/home` tree. Treat both roots as migration inputs. Do not assume that
the passwd home alone describes every active path; derive paths from effective systemd units,
drop-ins, application configuration, and process arguments.

The target layout is:

- root-owned, immutable staged releases under `/srv/reticulumpi`, with an atomic `current` link;
- system configuration and manifests under `/etc/reticulumpi`;
- durable service state under `/var/lib/reticulumpi` and disposable cache under
  `/var/cache/reticulumpi`;
- verified, root-only backups and the transaction journal under `/var/backups/reticulumpi`; and
- no runtime writes to the legacy `/opt` or `/home` application trees after cutover.

MeshChat must be split during migration. The production-shaped predecessor has both its configured
`install_dir` and `storage_dir` under the mutable legacy `/opt` layout. Before the bridge, stage the
reviewed code and virtual environment independently as the root-owned immutable
`/srv/reticulumpi-external/meshchat` tree; do not copy the mutable checkout into that trust domain.
The administrator then plans the `install_dir` change together with the `storage_dir` change to
`/var/lib/reticulumpi/meshchat/storage` and applies both from one locked configuration hash. Storage,
database, configuration, and identity remain writable durable state under `/var/lib/reticulumpi`.
Never place MeshChat storage inside the hashed code tree.

## Production feature contract

Preserve and qualify these installed feature categories exactly; absence from a new default is not
permission to disable one:

- package/application features: `adsb`, `dashboard`, `gps`, `lora`, `meshcore`, `meshtastic`,
  `nomadnet`, `sensors`, and `space`;
- integration and privilege features: `shared-rnsd`, `captive-portal`, `chrony-control`, and
  `offline-tools`; and
- operational behavior: watchdog preservation across install, activation, and rollback.

Preserve the service account's required supplementary groups: `dialout`, `plugdev`, `gpio`, `spi`,
`i2c`, and `yggdrasil`. Verify membership before service activation and again after reboot.

Inventory and preserve the effective relationships with `gpsd`, `chrony`, `hostapd`, `dnsmasq`,
`yggdrasil`, `i2pd`, Avahi, and lighttpd. Also preserve reviewed udev rules and the effective RTL
kernel-module blacklist. The migration must retain former enabled/disabled and active/inactive
states rather than enabling every discovered service.

Production activation requires a root-owned external-artifact manifest with immutable version and
SHA-256 records for all five required artifact categories:

1. the complete immutable MeshChat code/virtual-environment tree;
2. `rtl_test`;
3. `dump1090`;
4. `rtl_fm`; and
5. `rtl_power`.

The observed legacy configuration omits `external_artifacts` entirely. When that exact canonical
production file is loaded by the candidate, required mode and the canonical manifest path are
enforced in memory without rewriting its bytes; an explicit development policy remains invalid.
The Noble bridge fixture preserves this omitted-key shape through candidate activation and exact
legacy rollback.

Resolve each executable to an absolute path without executing it while generating the manifest.
Activation must fail closed if an enabled feature's record is missing, mutable, or does not match
the installed bytes.

Generate the reviewed values through the independently installed recovery administrator, before a
candidate environment is trusted:

```bash
reticulumpi-admin external-artifact digest --kind tree /srv/reticulumpi-external/meshchat
reticulumpi-admin external-artifact digest --kind file /absolute/path/to/rtl_fm
```

The command shares runtime's deterministic digest implementation but uses only the standard
library and signed first-party recovery modules. It does not execute the target or import the
normal PyYAML configuration loader.

## Migration gates

### 1. Read-only capture

Before changing production, capture a locally protected, mode-`0600` inventory of the OS, Python
environment, packages, effective systemd units/drop-ins, service states, configuration paths,
ownership, group membership, udev rules, RTL blacklist, listeners, enabled features, external
artifact versions, state roots, and database schemas. Redact it before committing any derived
fixture or report.

Record file metadata and hashes for durable state, but never copy credentials or identity material
into the repository. Use the SQLite backup API for live databases and run integrity checks against
the backups.

### 2. Production-derived qualification

Create sanitized fixtures for Ubuntu 24.04/ARM64/Python 3.12, the legacy `/opt` plus `/home`
layout, the effective feature set, unit relationships, database schemas, and custom state paths.
The exact signed candidate must pass:

- hash-locked installation and `pip check` on the production Python baseline;
- dry-run migration with every source and destination path listed;
- dependency-free `db plan` and clone-only `db migrate --dry-run` through the installed recovery
  administrator, with one enabled built-in migration target and no candidate environment;
- systemd verification, startup readiness, shutdown deadlines, watchdog behavior, and reboot;
- database clone migration, integrity checks, and compatibility with the rollback release;
- all five external-artifact checks;
- group, udev, RTL blacklist, and dependent-service checks; and
- representative RNode, Meshtastic, MeshCore, GPS, SDR, Dashboard, NomadNet, networking, and
  captive-portal behavior.

The Noble ARM64 systemd lane covers the manifest/config portion of this requirement with a mutable
legacy MeshChat code/virtual-environment fixture, both legacy MeshChat configuration paths under
`/opt`, an independently staged root-owned immutable MeshChat stub tree, and fail-fast dummy
`rtl_test`, `dump1090`, `rtl_fm`, and `rtl_power` files. It computes manifest values and runs the
database plan/dry run through the installed recovery package, verifies the two MeshChat path
rewrites are atomic, starts only the immutable stub through the packaged launcher, and never
executes the radio fixtures. Exact legacy rollback must restore the original configuration and
storage and prove the retained legacy code and virtual environment stayed byte-identical. Real
MeshChat behavior and every SDR/RF assertion remain HIL requirements.

On 2026-07-12, the production-shaped lane passed locally against one consistent working-tree
candidate in all three modes: fresh `/opt`, fresh `/srv`, and legacy `/opt` plus service-home state
to immutable `/srv` with exact legacy rollback. This is useful implementation evidence, but it is
not a substitute for a signed release transcript, production dry-run, real MeshChat validation, or
hardware-in-the-loop qualification.

### 3. State, database, and identity acceptance

Before activation, create and verify a full snapshot of `/etc/reticulumpi`, every discovered
legacy state root, the canonical `/var/lib/reticulumpi` target, relevant managed units/drop-ins,
and prior service states. The transaction journal must exist outside all state roots that rollback
can replace.

The mutable legacy MeshChat code and virtual environment are retained in place rather than treated
as state to migrate. Backup and rollback cover its nested storage separately, while a deterministic
manifest proves the retained code tree did not change. This lets `rollback --to legacy` restore the
exact predecessor without trusting a reconstructed checkout; the independently staged `/srv` tree
remains immutable and inactive after rollback.

Cutover passes only when:

- every configured database is present, reports an expected schema, and passes SQLite integrity;
- every pre-existing Reticulum, application, plugin, NomadNet, and MeshChat identity is present and
  byte-identical to its preflight value;
- newly enabled components may create new identities, but existing identities may not change;
- both application and Dashboard readiness markers are fresh and service-owned where applicable;
- required listeners, hardware paths, plugins, watchdogs, and dependent services are healthy; and
- no service writes to the retired `/opt` or `/home` runtime paths.

Any failed identity, database, readiness, or dependency gate triggers rollback; it is never a
warning-only condition.

## Staged production rollout

Acquire the production candidate only from the protected offline-signing release workflow. Record
its signed tag commit, source CI run ID/attempt, global-signing-request run ID/attempt, and release
workflow run ID. Verify its global and nested Minisign signatures, exact provenance, attestations,
and every manifest digest before transferring the ARM64 archive into a private staging directory.
The production host never receives the Minisign private key, a repository credential, or a source
checkout, and deployment never uses `git pull`. All installation and rollback operations below use
the already-qualified signed artifact without rebuilding it.

1. Install the independently signed, root-owned recovery administrator before using a candidate.
2. Independently stage the reviewed MeshChat code/virtual environment under
   `/srv/reticulumpi-external`, compute its recovery-administrator digest, and install the trusted
   external-artifact manifest. Never derive this tree by promoting the mutable predecessor during
   the application transaction.
3. Verify the exact signed ARM64/Ubuntu 24.04/Python 3.12 candidate and its dependency and external-
   artifact manifests in a private staging directory.
4. Run administrator and database dry-runs. Review both MeshChat path rewrites, every state mapping,
   feature selection, service-state preservation, and rollback evidence. The dry run does not
   perform the apply-time disk check, so manually verify capacity for the expanded candidate,
   private input snapshot, all legacy/canonical backups, and temporary SQLite clones. The automated
   apply minimum is the greater of 256 MiB or twice the bundle plus twice current `/var/lib` bytes
   on the install-root filesystem; separately check backup, state, and temporary filesystems when
   they are distinct mounts.
5. Stop services only inside the approved maintenance window, create verified backups, then stage
   the candidate side-by-side under `/srv/reticulumpi`.
6. Switch atomically, apply state migrations, restore the recorded service relationships, and run
   every acceptance gate above.
7. On failure, stop candidate processes, restore the full legacy code/configuration/state layout
   and exact prior service states, verify identity and database continuity, then restart the former
   environment. A first migration must support this complete legacy restore even when no earlier
   immutable release exists.
8. Retain the legacy installation and verified backups until the exact candidate completes a
   **72-hour soak** with no failed units, identity drift, database integrity errors, orphaned
   processes, OOM kills, unexpected restarts, resource leaks, or peripheral recovery failures.
   Keep the protected GitHub `release` environment unapproved throughout the soak; approve the
   existing waiting workflow only after the signed qualification record is complete.

## SDR recovery and remaining physical preflight

### Withdrawn 0.3.4 selector behavior

The exact signed 0.3.4 candidate completed CI and offline assembly, but production qualification
found that configuration normalization discarded whether an RTL-SDR value came from
`device_serial` or `device_index`. A zero-padded decimal value explicitly supplied as an index
could consequently be interpreted as a serial. In the observed production case that serial was
absent, so the required SDR utility did not launch; a lexical collision could instead select a
different physical dongle. Stable promotion was therefore withheld and 0.3.4 was withdrawn. The
protected publication job was never approved and was canceled before publication.

The 0.3.5 replacement must carry the selector type through every affected plugin, scheduler slot,
claim, refresh, and release operation. Explicit serial selection must fail closed when the serial
is absent; explicit index selection must remain an index regardless of its string width. Tests
must cover both meanings of the same numeric-looking value and canonical cross-selector contention.
This is a replacement-candidate requirement, not evidence that any 0.3.5 CI, production, hardware,
or soak gate has passed.

### Existing hardware warning and replacement HIL

An incorrectly quoted inspection command unintentionally launched a second SDR utility, which
reset one dongle. The unintended processes were terminated immediately and every managed service
retained its original PID with zero restarts. A final read-only USB inventory on 2026-07-12 showed
both expected RTL2832-family dongles enumerated again; no radio executable was launched during that
confirmation. The transient reset is still a hardware-in-the-loop warning: before the maintenance
window, record stable device links and power/cabling/kernel behavior, then make the exact candidate
pass repeated SDR claim/release, contention, failure/restart, and unplug/replug tests on
representative hardware. Do not proceed with production cutover while any expected dongle is
absent or unstable.
