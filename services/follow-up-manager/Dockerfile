# PV-INFRA-01: base pinned by tag AND multi-arch index digest (resolved from
# Docker Hub 2026-12-17). Dependabot (docker ecosystem) bumps both together.
FROM python:3.13.18-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# PV-INFRA-01: run as an unprivileged, fixed UID (10001). Code stays
# root-owned and read-only to the app user; nothing here writes to the app
# directory at runtime (PYTHONDONTWRITEBYTECODE=1), and HOME is writable for
# library caches.
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid 10001 --home-dir /home/app --create-home --shell /usr/sbin/nologin app

WORKDIR /app/services/follow-up-manager
COPY services/follow-up-manager/requirements.lock /tmp/requirements.lock
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.lock
COPY services/follow-up-manager/ ./
# followup_scan.py imports `db` from the orchestrator (not tool-router, whose
# same-named module has a different signature).
COPY services/orchestrator/db.py /app/services/orchestrator/db.py
COPY services/orchestrator/tenant_registry.py /app/services/orchestrator/tenant_registry.py
COPY services/orchestrator/tenant_settings.py /app/services/orchestrator/tenant_settings.py
COPY services/scheduling/ /app/services/scheduling/

# One-shot job: no HEALTHCHECK (it exits when done).
USER 10001:10001
CMD ["python", "followup_scan.py"]
