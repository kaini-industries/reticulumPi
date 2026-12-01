# Container vulnerability gate statements

The production image uses the unmodified, official, digest-pinned Python
3.14.10 slim Trixie image. It applies no local interpreter source patch.

The weekly container workflow scans the runtime image twice. The complete
vulnerability report consumes no file in this directory. The second scan, which
fails the scheduled run on high and critical findings that have a fix, consumes
exactly one. Neither scan gates a pull request.

## Active: CVE-2026-119170 on Python 3.14.10

`python-3.14.10-cve-2026-119170.openvex.json` marks one finding as not
affected for one product, `pkg:generic/python@3.14.10`.

CVE-2026-119170 is a regression in how FIPS algorithms are enforced for
`hashlib`. Only OpenSSL running in FIPS mode is affected, and only Python
3.14.10. The fix is in Python 3.14.11, which had no official release or image
on 2026-11-30, and every earlier official 3.14 image fails the gate on a
critical finding fixed in 3.14.10. No base image could pass the gate.

The runtime image cannot run OpenSSL in FIPS mode: its only OpenSSL provider
module is `legacy.so`, and `/etc/ssl/openssl.cnf` activates no FIPS provider.
`tools/verify_container_runtime.sh` checks this on the exported image and
fails if `_hashlib.get_fips_mode()` is not 0 or if any `ossl-modules/fips.so`
exists under `/usr`.

Remove the file and its `vex` input in `.github/workflows/container.yml` when
the base image moves off Python 3.14.10. The runtime verifier pins the
interpreter version, so that move fails `tools/verify_container_runtime.sh`
until its pin is edited, and the comment beside the pin names this file. Do
not extend it to any other finding or product.

## Retired: Python 3.14.7 scanner bridge

`python-3.14.7-grype-db-bridge.openvex.json` records three fixes already present
in Python 3.14.7 which an earlier Grype database still attributed only to a later
Python version. Each statement is scoped to `pkg:generic/python@3.14.7` and binds
a former official Python 3.14.7 multi-architecture image digest and its
verified native standard-library postimage. It says nothing about the current
Python 3.14.10 image.

The current Grype database no longer reports those findings, so neither the
complete report nor the actionable gate consumes this file. It is retained only
as an auditable record of the retired exception and must not be re-enabled or
extended for unrelated scanner findings. Remove it in a separately reviewed
cleanup when historical-file deletion is authorized.
