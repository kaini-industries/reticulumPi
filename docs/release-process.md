# Release Process

ReticulumPi does not publish release artifacts. An offline-signed GitHub release pipeline existed
from July to November 2026 and was retired without publishing a release. Its workflows and tooling
remain in Git history. This document covers what is left: how versions are assigned, how to build
and check the packages yourself, and how the dependency locks are maintained.

The records under `docs/release-verification/` describe past candidates and are kept unchanged.

## Supported lanes

- Production: Raspberry Pi 5 ARM64 on Raspberry Pi OS/Debian Bookworm with Python 3.11, or
  Ubuntu Noble 24.04 with Python 3.12.
- CI: Python 3.11 and 3.12.
- Containers: ARM64 and AMD64 from one wheel and source revision.

## Versioning

`setuptools-scm` is the only project-version source. Do not edit a version string in
`pyproject.toml`, package code, or generated `_version.py`. A clean release checkout gets its
exact version from a strict `vMAJOR.MINOR.PATCH` tag; ordinary commits receive an SCM-derived
development version. Wheels and sdists contain the generated version module, while Git export
archives use `.git_archival.txt` substitution. A source tree with neither SCM metadata,
generated metadata, nor a versioned parent directory reports the explicit non-release fallback
`0+unknown`.

Create and verify the tag on a trusted workstation:

```bash
git tag -s v0.3.0 -m "ReticulumPi 0.3.0"
git verify-tag v0.3.0
```

CI does not run on tag pushes. To check that built artifacts carry the tag's version and that the
tag is an annotated, signed object, run the verifier locally:

```bash
python tools/verify_release_tag.py --require-signature --verify-signature \
  v0.3.0 dist/*.whl dist/*.tar.gz
```

Never move or reuse a pushed tag.

## Building and checking the wheel

`make package-check` builds the wheel and sdist into a temporary directory, runs `twine check`, and
smoke-tests the installed wheel against the hash-locked Dashboard/NomadNet profile. CI runs the
same build and smoke test on every pull request.

To build with the hash-locked tooling on Bookworm/Python 3.11:

```bash
python3.11 -m venv /tmp/reticulumpi-release-venv
/tmp/reticulumpi-release-venv/bin/pip install --require-hashes --only-binary :all: \
  -r constraints/production-universal-build.txt
/tmp/reticulumpi-release-venv/bin/python -m build --no-isolation
/tmp/reticulumpi-release-venv/bin/twine check dist/*
/tmp/reticulumpi-release-venv/bin/python scripts/verify_wheel.py dist/*.whl \
  --requirements constraints/production-universal-dashboard-nomadnet.txt
```

## Recovery administrator prerequisite

The compatibility launchers are not bootstrap verifiers. They never import or execute Python
from a candidate bundle, source checkout, `PATH` lookup, or mutable installed release. A first
install requires an independently signed recovery-administrator OS package that installs a
regular root-owned, non-group/other-writable `reticulumpi-admin` at `/usr/sbin` (or `/usr/bin`)
and is authenticated independently of the candidate bundle. No such package is published. Build
it as described below and transfer it to the device yourself; without it, a first installation is
intentionally blocked rather than falling back to unverified code.

### Building the recovery-administrator Debian package

`tools/build_admin_deb.py` packages the already validated ReticulumPi wheel independently of an
install candidate. The administrator import surface consists only of the Python standard library
and reviewed first-party modules extracted from that wheel. Its separate third-party runtime must
therefore be an exact empty site-packages directory with an exact zero-byte SHA-256 manifest. Any
file, symlink, special entry, or even empty subdirectory is rejected; wheelhouse mode is
unsupported. Adding first-party recovery code does not authorize adding PyYAML, RNS, LXMF, or any
other distribution to that runtime. This removes third-party dependency resolution, ABI selection,
and import shadowing from the root recovery package. The builder does not invoke pip, access the
network, install the result, or hold release signing keys.

Both supported profiles are built from the same validated wheel with non-colliding filenames:

```bash
mkdir -p build/admin-runtime
: > build/admin-runtime.SHA256SUMS
python tools/build_admin_deb.py \
  --wheel dist/reticulumpi-0.3.0-py3-none-any.whl \
  --wheel-sha256 "$(sha256sum dist/reticulumpi-0.3.0-py3-none-any.whl | cut -d' ' -f1)" \
  --runtime-kind site-packages \
  --runtime-source build/admin-runtime \
  --runtime-manifest build/admin-runtime.SHA256SUMS \
  --platform-profile linux-arm64-debian-bookworm-py311 \
  --version 0.3.0 \
  --source-date-epoch "$SOURCE_DATE_EPOCH" \
  --output dist/reticulumpi-admin_0.3.0_linux-arm64-debian-bookworm-py311_arm64.deb
```

Repeat with profile `linux-arm64-ubuntu-noble-py312` and the matching profile in the output
filename. The Bookworm package declares Python 3.11 (but not 3.12); the Noble package declares
Python 3.12 (but not 3.13). Both also depend on `python3-venv` and `minisign`. The administrator
still preflights `/usr/bin/systemctl` and `/usr/sbin/useradd` before mutation, so the target OS must
provide systemd and the normal account-management utilities.

The package installs its root-owned payload below `/usr/lib/reticulumpi-admin`, including the
administrator, stable-help formatter, platform policy, external-artifact digest implementation,
dependency-free migration catalog and configuration projection, migration engine, and runtime
counters from the exact wheel. The fixed `/usr/sbin/reticulumpi-admin` wrapper runs
`/usr/bin/python3 -I -S` with a fixed launcher; it does not consult `PYTHONPATH`, the working
directory, `PATH`, an install candidate, or `current`. `external-artifact digest`, `db plan`, and
`db migrate --dry-run` consequently remain available before the normal release environment and its
third-party dependencies exist. Migration configuration is projected fail-closed from the trusted
system file; the recovery administrator does not import the normal PyYAML loader, a full plugin
implementation, or an external plugin path as root.

Each package emits a matching `.deb.sha256` sidecar. The builder does not sign the package.

## ARM64 install-bundle contract

The production administrator accepts
`reticulumpi-install-arm64-<VERSION>.tar.gz`. The archive sits beside an outer
global release `SHA256SUMS` and `SHA256SUMS.minisig`; the manifest contains an entry naming
the archive by basename (alongside the other release assets) and is verified with the
installed root-owned release key before extraction.

The gzip tar contains exactly one `reticulumpi-<VERSION>/` root and only regular files and
directories. Links, devices, FIFOs, traversal, multiple roots, more than 20,000 files, or more
than 2 GiB of declared file data are rejected. The root contains:

```text
reticulumpi-<VERSION>/
  bundle.json
  reticulumpi-<VERSION>-py3-none-any.whl
  pyproject.toml
  src/
  systemd/
  config/
  scripts/
  constraints/production-universal-core.txt
  constraints/production-universal-dashboard-nomadnet.txt
  constraints/production-universal-all-features.txt
  SHA256SUMS
  SHA256SUMS.minisig
```

`bundle.json` is a JSON object with `schema: 1`, `kind: "reticulumpi-install"`, the exact
filename/project `version`, `architecture: "arm64"`, and `wheel` set to the safe basename of
the one prebuilt wheel in the root. The administrator copies that wheel and installs it with
`--no-deps`; it never rebuilds the source in an install archive. The inner signed hash manifest must
exactly cover every source-root file other than the manifest and its signature. Thus the outer
signature authenticates the archive bytes and the inner signature remains valid after safe
extraction.

An operator must also perform a filesystem-capacity gate before apply. The administrator's apply
path rejects less than `max(256 MiB, 2 * bundle bytes + 2 * current /var/lib bytes)` free on the
filesystem containing the install root, but that is a minimum corruption-prevention check, not a
complete capacity planner. The dry run does not perform it. Manually include the expanded candidate
virtual environment, private input snapshot, every discovered legacy and canonical state backup,
temporary SQLite clones, and source-build workspace when the compatibility source path is used.
Check the install, backup, state, and temporary filesystems separately when they are distinct mounts.

### Building a signed install bundle

`tools/build_install_bundle.py` assembles that archive from an already built wheel and sdist
without rebuilding the wheel. It signs the inner manifest with a passwordless Minisign secret key
that must be a regular file with mode `0600`:

```bash
python tools/build_install_bundle.py \
  --sdist dist/reticulumpi-<VERSION>.tar.gz \
  --wheel dist/reticulumpi-<VERSION>-py3-none-any.whl \
  --version <VERSION> \
  --signing-key /path/to/minisign.key \
  --source-date-epoch "$(git show -s --format=%ct HEAD)" \
  --output dist/reticulumpi-install-arm64-<VERSION>.tar.gz
```

Use `--manifest-signature` with `--public-key` instead of `--signing-key` to attach a signature
made elsewhere. The administrator verifies an extracted bundle directory against its inner
`SHA256SUMS` and `SHA256SUMS.minisig` using the release public key installed at
`/usr/share/reticulumpi/release.pub` and installs the prebuilt wheel named in `bundle.json`. An
unextracted archive is instead verified against the outer manifest and signature beside it.
Nothing in this repository generates that outer manifest any more, so extract the archive and pass
the directory. Keep the secret key off the device and out of the repository.

The canonical production install archive contains that qualified prebuilt wheel, so the target
does not need a Python build backend. The signed unpacked-source compatibility path instead runs
`python -m pip wheel --no-deps`; before using it, pip's isolated build resolver must have reviewed
offline access to the exact build prerequisites declared by `pyproject.toml` and locked in
`constraints/production-universal-build.txt`. Do not resolve them from the network during a
maintenance window. Prefer the install archive whenever it is available.

## Hash-locked dependency profiles

Release installs use generated universal hash-checking profiles shared by both qualified ARM64
production lanes. Their canonical `production-universal` names describe that shared scope; the
platform preflight still rejects every untested OS/Python tuple:

- `constraints/production-universal-core.txt` contains core production dependencies.
- `constraints/production-universal-dashboard-nomadnet.txt` contains the container's core plus
  Dashboard and NomadNet profile.
- `constraints/production-universal-all-features.txt` is the complete standalone dependency set used
  whenever any package feature beyond Dashboard/NomadNet is selected.
- `constraints/production-universal-build.txt` contains pinned build and artifact-check tooling.

The adjacent `.in` files are the reviewable policy inputs. Every resolved package is pinned and
every permitted distribution has a SHA-256 hash. Core and Dashboard/NomadNet runtime profiles
require binary distributions. The reviewed all-features profile may contain explicitly hashed
source distributions for radio/hardware tooling; it never permits an unlisted source, URL,
mutable VCS reference, or editable install.

Administrators released before the canonical rename expect the retired `bookworm-py311-*`
filenames and cannot consume new bundles. Install the matching independently packaged recovery
administrator before publishing or applying a canonical-only bundle. New administrators retain
fail-closed read compatibility with previously signed legacy-name bundles, but new bundle builds
reject the retired aliases.

Native executables and MeshChat are a separate trust domain. Production uses
`external_artifacts.mode: required` with the root-owned
`/etc/reticulumpi/external-artifacts.yaml`; its schema-1 records bind absolute paths to immutable
version labels and SHA-256 digests. See `config/reticulumpi/external-artifacts.example.yaml`.
The production manifest contains five independently reviewed categories: the complete MeshChat
tree, `rtl_test`, `dump1090`, `rtl_fm`, and `rtl_power`.
Generate reviewed values without executing the artifact:

```bash
reticulumpi-admin external-artifact digest --kind file /usr/bin/rtl_fm
reticulumpi-admin external-artifact digest --kind tree /srv/reticulumpi-external/meshchat
```

This recovery command uses the same no-follow file and deterministic tree algorithm as runtime
verification without importing PyYAML or executing the artifact. Install the manifest as
`root:reticulumpi` mode `0640`. MeshChat's digest includes its virtual environment, and first-party
radio plugins preflight their complete tool list plus `rtl_test`. Mutable labels such as `latest`,
`main`, and `nightly` are rejected.

Regenerate all four locks with the reviewed uv version and the global cutoff below. The
package-scoped exceptions admit only reviewed security fixes, plus the one release a fix depends
on. Each exception's cutoff is the next whole second after PyPI's final artifact upload for the
admitted release:

| Package | Admitted release | Final artifact upload | Reason |
| --- | --- | --- | --- |
| `aiohttp` | 3.14.4 | `2026-10-05T17:43:48.309643Z` | PYSEC-2026-4365 to 4371, 4389, 4391 to 4395, 4397 to 4400 |
| `certifi` | 2026.10.18 | `2026-10-18T16:21:07.655710Z` | PYSEC-2026-4320 |
| `cryptography` | 50.0.0 | `2026-07-31T14:25:10.110218Z` | reviewed security floor (PYSEC-2026-3552) |
| `multidict` | 6.9.1 | `2026-09-21T17:59:05.362283Z` | PYSEC-2026-4244 |
| `setuptools` | 84.1.0 | `2026-10-19T20:11:43.489136Z` | GHSA-xmj3-9gf7-h52w; build lock only |
| `urllib3` | 2.8.0 | `2026-09-15T19:29:36.253420Z` | PYSEC-2026-4175 to 4177 |
| `urwid` | 4.0.7 | `2026-07-24T10:41:29.902061Z` | CVE-2026-103022 |
| `yarl` | 1.25.1 | `2026-09-15T19:35:02.264259Z` | required by `aiohttp` 3.14.4; no advisory of its own |

Change any cutoff only in a dependency-update change that verifies the upstream artifact upload
timestamps and reviews the resulting diff. The build lock admits only `certifi`, `cryptography`,
`setuptools`, and `urllib3`. `setuptools` is pinned exactly, so its version must also change in
`constraints/production-universal-build.in` and in both `pyproject.toml` entries.

The weekly dependency-audit workflow covers all four locks and also runs on a pull request that
changes them. `pip-audit` skips pins whose platform marker does
not match the machine it runs on, so a local audit on macOS or Windows misses Linux-only pins such
as the build lock's `cryptography`; treat the CI result on Linux as authoritative.

Delete a lock before regenerating it. uv otherwise keeps the pins already in the output file, so
a newly admitted transitive release is not picked up:

```bash
uv --version  # expected for this lock generation: 0.9.14
uv pip compile constraints/production-universal-core.in \
  --python-version 3.11 --universal --generate-hashes --only-binary :all: \
  --exclude-newer 2026-07-11T00:00:00Z \
  --exclude-newer-package cryptography=2026-07-31T14:25:11Z \
  --output-file constraints/production-universal-core.txt
uv pip compile constraints/production-universal-dashboard-nomadnet.in \
  --python-version 3.11 --universal --generate-hashes --only-binary :all: \
  --exclude-newer 2026-07-11T00:00:00Z \
  --exclude-newer-package aiohttp=2026-10-05T17:43:49Z \
  --exclude-newer-package cryptography=2026-07-31T14:25:11Z \
  --exclude-newer-package multidict=2026-09-21T17:59:06Z \
  --exclude-newer-package urwid=2026-07-24T10:41:30Z \
  --exclude-newer-package yarl=2026-09-15T19:35:03Z \
  --output-file constraints/production-universal-dashboard-nomadnet.txt
uv pip compile constraints/production-universal-all-features.in \
  --python-version 3.11 --universal --generate-hashes \
  --exclude-newer 2026-07-11T00:00:00Z \
  --exclude-newer-package aiohttp=2026-10-05T17:43:49Z \
  --exclude-newer-package certifi=2026-10-18T16:21:08Z \
  --exclude-newer-package cryptography=2026-07-31T14:25:11Z \
  --exclude-newer-package multidict=2026-09-21T17:59:06Z \
  --exclude-newer-package urllib3=2026-09-15T19:29:37Z \
  --exclude-newer-package urwid=2026-07-24T10:41:30Z \
  --exclude-newer-package yarl=2026-09-15T19:35:03Z \
  --output-file constraints/production-universal-all-features.txt
uv pip compile constraints/production-universal-build.in \
  --python-version 3.11 --universal --generate-hashes --only-binary :all: \
  --exclude-newer 2026-07-11T00:00:00Z \
  --exclude-newer-package certifi=2026-10-18T16:21:08Z \
  --exclude-newer-package cryptography=2026-07-31T14:25:11Z \
  --exclude-newer-package setuptools=2026-10-19T20:11:44Z \
  --exclude-newer-package urllib3=2026-09-15T19:29:37Z \
  --output-file constraints/production-universal-build.txt
```
