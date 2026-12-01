# syntax=docker/dockerfile:1.7
# Moving off Python 3.14.10 also means updating the interpreter pin in
# tools/verify_container_runtime.sh and deleting the CVE-2026-119170 statement; see
# docker/security/README.md.
ARG PYTHON_TRIXIE_IMAGE=python:3.14.10-slim-trixie@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604

FROM scratch AS wheel-artifact
COPY dist/reticulumpi-*.whl /wheels/

FROM ${PYTHON_TRIXIE_IMAGE} AS runtime

ARG RETICULUMPI_UID=10001
ARG RETICULUMPI_GID=10001
ENV HOME=/data \
    RETICULUMPI_STATE_DIR=/data \
    RETICULUMPI_RNSD_PID_FILE=/run/reticulumpi/rnsd.pid \
    XDG_CONFIG_HOME=/data/.config \
    XDG_DATA_HOME=/data/.local/share \
    XDG_STATE_HOME=/data/.local/state \
    XDG_CACHE_HOME=/cache \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update && \
    apt-get install -y --no-install-recommends tini ca-certificates && \
    rm -rf /var/lib/apt/lists/* && \
    groupadd --gid "$RETICULUMPI_GID" reticulumpi && \
    useradd --uid "$RETICULUMPI_UID" --gid "$RETICULUMPI_GID" --no-create-home --home-dir /data --shell /usr/sbin/nologin reticulumpi && \
    install -d -o reticulumpi -g reticulumpi /data /cache /run/reticulumpi

COPY --from=wheel-artifact /wheels/*.whl /tmp/wheels/
COPY constraints/production-universal-dashboard-nomadnet.txt /tmp/constraints/runtime.txt
RUN set -eu; \
    python -m pip install --require-hashes --only-binary :all: \
        --requirement /tmp/constraints/runtime.txt; \
    set -- /tmp/wheels/reticulumpi-*.whl; \
    test "$#" -eq 1; \
    python -m pip install --no-deps "${1}"; \
    python -m pip check; \
    python -m pip uninstall --yes setuptools wheel pip; \
    rm -rf \
        /tmp/wheels \
        /tmp/constraints \
        /usr/local/lib/python3.14/ensurepip
COPY --chown=root:root docker/entrypoint.sh /usr/local/bin/reticulumpi-entrypoint
RUN chmod 0755 /usr/local/bin/reticulumpi-entrypoint

USER reticulumpi
WORKDIR /data
VOLUME ["/data"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -m reticulumpi.container_healthcheck

ENTRYPOINT ["/usr/bin/tini", "-g", "--", "/usr/local/bin/reticulumpi-entrypoint"]
CMD ["--config", "/config/config.yaml"]
