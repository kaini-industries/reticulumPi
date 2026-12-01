# Release Process

ReticulumPi does not publish release artifacts. An offline-signed GitHub release pipeline existed
from July to November 2026 and was retired without publishing a release. Its workflows and tooling
remain in Git history. This document covers what is left: how versions are assigned, how to build
and check the wheel, and how the dependency locks are maintained.

The transactional installer (`reticulumpi-admin`, `scripts/bootstrap.sh`, and
`scripts/update.sh`) and the tools that built its recovery-administrator package and signed
install bundle were removed in November 2026 as well. They remain in Git history.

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

CI does not run on tag pushes. Never move or reuse a pushed tag.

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

## Hash-locked dependency profiles

The generated universal hash-checking profiles are shared by both ARM64 production lanes:

- `constraints/production-universal-core.txt` contains core production dependencies.
- `constraints/production-universal-dashboard-nomadnet.txt` contains the container's core plus
  Dashboard and NomadNet profile.
- `constraints/production-universal-all-features.txt` is the complete standalone dependency set for
  every optional feature.
- `constraints/production-universal-build.txt` contains pinned build and artifact-check tooling.

The adjacent `.in` files are the reviewable policy inputs. Every resolved package is pinned and
every permitted distribution has a SHA-256 hash. Core and Dashboard/NomadNet runtime profiles
require binary distributions. The all-features profile also records the hashes of source
distributions, but every pin has a binary wheel on both supported ARM64 platforms, so install it
with `--require-hashes --only-binary :all:` as well. It never permits an unlisted source, URL,
mutable VCS reference, or editable install.

Native executables and MeshChat are a separate trust domain. Production uses
`external_artifacts.mode: required` with the root-owned
`/etc/reticulumpi/external-artifacts.yaml`; its schema-1 records bind absolute paths to immutable
version labels and SHA-256 digests. See `config/reticulumpi/external-artifacts.example.yaml`.
The production manifest contains five independently reviewed categories: the complete MeshChat
tree, `rtl_test`, `dump1090`, `rtl_fm`, and `rtl_power`.
Generate reviewed values without executing the artifact:

```bash
python -m reticulumpi.external_artifacts --kind file /usr/bin/rtl_fm
python -m reticulumpi.external_artifacts --kind tree /srv/reticulumpi-external/meshchat
```

This command uses the same no-follow file and deterministic tree algorithm as runtime
verification and does not execute the artifact. Install the manifest as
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
