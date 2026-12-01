# Container Deployment

The production image consumes an already-built ReticulumPi wheel and installs it into a
compiler-free Debian Trixie/Python 3.14.10 runtime with hash-locked Dashboard/NomadNet dependencies.
It does not build from the source tree. It runs as fixed UID/GID 10001 under `tini`. All stages
use the official multi-architecture image digest
`sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604` pinned by
`PYTHON_TRIXIE_IMAGE`; a pull request that updates that digest runs the container workflow for
both ARM64 and AMD64 images.

The final runtime removes pip, setuptools, wheel, and `ensurepip` after the wheel and its locked
dependencies pass `pip check`. The weekly container workflow retains a complete vulnerability
report and fails its scheduled run on high/critical findings that have an available remediation.
It does not gate pull requests on newly published CVEs. Python 3.14.10 natively
contains the reviewed CPython fixes required by this release, so the image applies no local
interpreter patch. The runtime verifier binds the image to that exact interpreter version and to
the SHA-256 of its `html/parser.py` and `tarfile.py`; `html/parser.py` is byte-identical to Python
3.14.7, and `tarfile.py` adds further extraction hardening on top of the reviewed fix.

The complete report uses no VEX suppression. The scheduled check consumes one exact-product
statement, `docker/security/python-3.14.10-cve-2026-119170.openvex.json`. CVE-2026-119170 affects
only Python 3.14.10 with OpenSSL in FIPS mode, its fix (Python 3.14.11) had no official image on
2026-11-30, and the runtime image has no OpenSSL FIPS provider; the runtime verifier fails the
exported image if FIPS mode is on or a FIPS provider module is present. Remove the statement when
the base image moves off Python 3.14.10; the runtime verifier pins the interpreter version, so
that move fails the verifier until its pin is edited. The retired scanner bridge in
`docker/security/python-3.14.7-grype-db-bridge.openvex.json` remains only as the review record for
an earlier Python 3.14.7 image digest and must not be re-enabled.

From a development checkout, build exactly one wheel before invoking Compose:

```bash
make dev
make package-wheel
mkdir -p docker/config
cp docker/config.example.yaml docker/config/config.yaml
# Review the provided container-specific /data paths first.
nano docker/config/config.yaml
docker compose -f docker/docker-compose.yml up --build -d
docker compose -f docker/docker-compose.yml logs -f
```

The Docker build fails if `dist/` contains zero or multiple ReticulumPi wheels. The container
workflow avoids that ambiguity by building one wheel and downloading it into each ARM64/AMD64
build context. Rebuild the wheel after source changes; do not let Docker create a divergent
artifact.

## Storage contract

| Path | Purpose | Persistence |
|---|---|---|
| `/config/config.yaml` | Administrator configuration | Read-only bind mount |
| `/data` | `HOME`, XDG config/data/state, identity, RNS config, databases, dashboard secrets, NomadNet | Required volume |
| `/cache` | Tiles and rebuildable caches | Bounded disposable tmpfs |
| `/run/reticulumpi` | Runtime state | Container lifecycle |

Deleting `reticulumpi-data` deletes the node identity and durable messages. Back it up before
`docker compose down -v`.

The health probe requires the current application readiness marker, the recorded live `rnsd`
process identity, and a successful bounded `rnstatus` query. A stale marker therefore cannot
conceal a dead or PID-reused daemon. The entrypoint also detects `rnsd` exit/zombie state,
deletes both runtime markers, and terminates ReticulumPi so the restart policy recovers the pair
together. `tools/verify_container_runtime.sh` deliberately kills `rnsd` and requires exit within
15 seconds.

The runtime image contains no MeshChat or native radio executables. Derived images that add
them must mount a read-only, root-owned external-artifact manifest and retain required mode.

## Networking and hardware

Host networking is required for AutoInterface multicast and common Reticulum TCP/UDP setups.
Linux serial devices can be passed explicitly:

```yaml
devices:
  # Replace the host path with the radio's actual persistent by-id entry.
  - /dev/serial/by-id/usb-MeshCore_Companion_0001:/dev/meshcore
group_add:
  - "20"  # host dialout GID; confirm on the host
```

Map each physical radio from a persistent host by-id/by-path entry or dedicated udev alias to a
distinct stable `/dev` alias inside the container. Kernel-assigned `/dev/ttyUSBn` and
`/dev/ttyACMn` indexes are rejected by direct-radio plugin validation. Do not use
`privileged: true`. Docker Desktop on macOS cannot directly pass typical USB serial/SDR devices;
use a Linux host or VM.

## Persistence verification

Record the identity hash, create representative message/dashboard state, recreate the
container without removing volumes, then confirm the same identity, database rows, NomadNet
content, and dashboard secrets. A successful local image build alone does not show persistence.

The container workflow runs `tools/verify_container_runtime.sh` weekly and on pull requests that
change the image. Its recreation probe runs both architectures with a read-only root filesystem,
all Linux
capabilities dropped, `no-new-privileges`, a PID limit, no external network, and bounded runtime
tmpfs mounts. It also verifies the fixed UID/GID, absent build/privilege tooling, writable-path
contract, readiness file, dashboard shell, authenticated API boundary, graceful 60-second TERM,
SQLite integrity, mode-`0600` identity/secrets/databases, and exact durable-state continuity.
Symbolic links or special files anywhere in the probed durable paths fail the check.

## Images

No images are published. Build the image locally as shown above. It is built for `linux/arm64`
and `linux/amd64` from one wheel on a digest-pinned base, and contains no sudo, systemd, source
checkout, build toolchain, or host control broker.
