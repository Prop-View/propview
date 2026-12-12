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

WORKDIR /app/services/orchestrator
COPY services/orchestrator/requirements.lock /tmp/requirements.lock
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.lock
# presidio's analyzer loads this spaCy model lazily on the first mask_pii()
# call (services/compliance/pii_masking.py). It is published as a GitHub
# release asset, not on PyPI, so it cannot live in the hash-pinned lock --
# without this step the image installs cleanly and then fails at runtime on
# the first call transcript it tries to persist.
# PV-SC-02: pinned by version AND sha256 (was an unpinned `spacy download`).
# 3.8.0 is the en_core_web_sm release compatible with spacy==3.8.18 in the
# lock. Keep SPACY_MODEL_* identical to .github/workflows/ci.yml
# (tests/security/test_supply_chain_pins.py enforces it).
ARG SPACY_MODEL_URL=https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl
ARG SPACY_MODEL_SHA256=1932429db727d4bff3deed6b34cfc05df17794f4a52eeb26cf8928f7c1a0fb85
RUN printf 'en_core_web_sm @ %s --hash=sha256:%s\n' "$SPACY_MODEL_URL" "$SPACY_MODEL_SHA256" > /tmp/spacy-model.txt \
 && pip install --no-cache-dir --no-deps --require-hashes -r /tmp/spacy-model.txt \
 && rm /tmp/spacy-model.txt
COPY services/ /app/services/

EXPOSE 9090
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9090/healthz', timeout=2)"]
USER 10001:10001
CMD ["python", "worker_entrypoint.py", "start"]
