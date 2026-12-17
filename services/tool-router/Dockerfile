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

WORKDIR /app/services/tool-router
COPY services/tool-router/requirements.lock /tmp/requirements.lock
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.lock
COPY services/tool-router/ ./
# Sibling-service modules the tools import by path (tools/_calendar_context.py,
# book_site_visit.py, update_lead_qualification.py). Without them the app
# dies with ModuleNotFoundError at startup even though the image builds.
COPY services/admin-api/crypto.py /app/services/admin-api/crypto.py
COPY services/scheduling/ /app/services/scheduling/
COPY services/lead-engine/ /app/services/lead-engine/

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"]
USER 10001:10001
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
