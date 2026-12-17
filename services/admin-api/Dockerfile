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

WORKDIR /app/services/admin-api
COPY services/admin-api/requirements.lock /tmp/requirements.lock
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.lock
# PV-PRIV-02 / PV-SC-02: pii.py masks transcript uploads and lead notes with
# the shared compliance module, which needs this spaCy model. Keep
# SPACY_MODEL_* identical to services/orchestrator/Dockerfile and ci.yml
# (tests/security/test_supply_chain_pins.py enforces it).
ARG SPACY_MODEL_URL=https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl
ARG SPACY_MODEL_SHA256=1932429db727d4bff3deed6b34cfc05df17794f4a52eeb26cf8928f7c1a0fb85
RUN printf 'en_core_web_sm @ %s --hash=sha256:%s\n' "$SPACY_MODEL_URL" "$SPACY_MODEL_SHA256" > /tmp/spacy-model.txt \
 && pip install --no-cache-dir --no-deps --require-hashes -r /tmp/spacy-model.txt \
 && rm /tmp/spacy-model.txt
COPY services/admin-api/ ./
# Loaded by path at request time: pii.py, knowledge_upload.py, locality_notes.py.
COPY services/compliance/pii_masking.py /app/services/compliance/pii_masking.py
COPY db/ingestion/ingest_listings.py db/ingestion/seed_localities.py /app/db/ingestion/

EXPOSE 8001
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/health', timeout=2)"]
USER 10001:10001
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8001"]
