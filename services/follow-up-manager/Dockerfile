# PV-INFRA-01: base pinned by tag AND multi-arch index digest (resolved from
# Docker Hub 2026-12-11). Dependabot (docker ecosystem) bumps both together.
FROM python:3.13.13-slim-bookworm@sha256:355bfa66770995d7e9a0da4b3473b44d0cb451f6b56f5615ad9c39e3c4eca03f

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
COPY services/tool-router/ /app/services/tool-router/
COPY services/orchestrator/tenant_registry.py /app/services/orchestrator/tenant_registry.py
COPY services/orchestrator/tenant_settings.py /app/services/orchestrator/tenant_settings.py
COPY services/scheduling/ /app/services/scheduling/

# One-shot job: no HEALTHCHECK (it exits when done).
USER 10001:10001
CMD ["python", "followup_scan.py"]
