# Installation Layout

> **Status, November 2026:** nothing in this repository creates this layout. The transactional
> installer that did (`reticulumpi-admin`, `scripts/bootstrap.sh`, and `scripts/update.sh`) was
> removed and remains only in Git history. This document describes what the units under
> `systemd/` and the running service expect. Creating it is currently a manual step.

## Supported baseline

- Raspberry Pi 5 with a 64-bit ARM64 userspace
- Raspberry Pi OS/Debian Bookworm with Python 3.11, or Ubuntu 24.04 LTS Noble with Python 3.12
- Dedicated `reticulumpi` system account with `/usr/sbin/nologin`

## Filesystem contract

```text
/opt/reticulumpi/current/
  .venv/                      Python environment the units execute

/etc/reticulumpi/
  config.yaml                 root:reticulumpi, 0640

/var/lib/reticulumpi/         service HOME and reticulumpi-owned durable state
  .reticulum/                 Reticulum configuration and transport state
  .config/reticulumpi/        identity, dashboard hash/token/session files
  .local/share/reticulumpi/   plugin identities, databases, and durable content
  .local/state/               XDG state for supporting libraries
  .nomadnet/                  optional NomadNet daemon content
  .nomadnet-tui/              optional browse-only NomadNet TUI state
  runtime-overrides.yaml      allowlisted controls (`internet.force_offline` only)

/var/cache/reticulumpi/       XDG cache root (tiles, TLEs, disposable downloads)
/var/backups/reticulumpi/
  admin/                      root-only state for the privileged helpers, mode 0700
    captive_portal.active     atomic privileged-helper state marker
/run/reticulumpi/             runtime files
  ready                       whole-application readiness marker
  dashboard-ready             listener-bound Dashboard readiness marker

/usr/libexec/reticulumpi/     root-owned privileged helpers the control broker runs
/etc/systemd/system/          the units from `systemd/`
```

`reticulumpi.service`, `rnsd.service`, and `reticulumpi-control@.service` all execute from
`/opt/reticulumpi/current/.venv`. The control broker runs these helpers by absolute path, so
each must be installed root-owned from `scripts/`:

```text
/usr/libexec/reticulumpi/captive_portal_helper.sh
/usr/libexec/reticulumpi/chrony_helper.sh
/usr/libexec/reticulumpi/restart_services.sh
/usr/libexec/reticulumpi/simulate_offline.sh
```

Both `reticulumpi.service` and `rnsd.service` receive this environment:

```text
HOME=/var/lib/reticulumpi
XDG_CONFIG_HOME=/var/lib/reticulumpi/.config
XDG_DATA_HOME=/var/lib/reticulumpi/.local/share
XDG_STATE_HOME=/var/lib/reticulumpi/.local/state
XDG_CACHE_HOME=/var/cache/reticulumpi
```

systemd creates the state and cache roots as `reticulumpi:reticulumpi` mode `0750`; the
services run with `UMask=0077`, so newly created identities, databases, and supporting
directories are private unless code deliberately applies a narrower shared mode.

The service cannot modify `/etc/reticulumpi/config.yaml`, its code, virtual environment, or
privileged helpers. Runtime controls write only the schema-validated override file under
`/var/lib/reticulumpi`.

Forced-offline transitions never swap the system configuration. The broker installs or
removes a same-directory, fsynced runtime overlay atomically; the only accepted payload is:

```yaml
internet:
  force_offline: true
```

Firewall simulation and overlay state are reported separately. The historical
`--with-profile` option is accepted as a compatibility no-op; the narrow overlay is now
always coupled to `on`/`off`.

## systemd contract

The application receives 120 seconds to start and 60 seconds to stop; its internal cleanup
budget is shorter than the systemd deadline. `ProtectSystem=strict`, `ProtectHome=true`,
`PrivateTmp`, resource controls, and `ReadWritePaths` limited to `/var/lib/reticulumpi` and
`/var/cache/reticulumpi` constrain runtime mutation.

`reticulumpi.service` is ordered after `rnsd.service` and `gpsd.service`. `rnsd.service` counts
as started only once its shared-instance socket is bound, so at boot the application waits for
it. The ordering does not start either unit: enable `rnsd.service` on a host that uses the
shared instance, which is the default.

`reticulumpi-control.socket` binds `/run/reticulumpi/control.sock`, inside the service's runtime
directory. The service keeps that directory when it stops (`RuntimeDirectoryPreserve=yes`), so
the socket survives a service restart. A reboot clears it because `/run` is a tmpfs. If the
socket file is ever missing while the socket unit is active, restart
`reticulumpi-control.socket`.

Inspect the installed units:

```bash
systemd-analyze verify /etc/systemd/system/reticulumpi.service
systemctl cat reticulumpi.service
sudo -u reticulumpi test ! -w /etc/reticulumpi/config.yaml
sudo -u reticulumpi test ! -w /opt/reticulumpi/current
```

See the [Security Model](security-model.md) for ownership rationale.
