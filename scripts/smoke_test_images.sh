#!/usr/bin/env bash
# Import each service's entrypoint inside its built image, with no network.
# Catches modules or packages the image is missing, which `docker build` cannot.
#
#   bash scripts/smoke_test_images.sh <tag>     # expects propview-<name>:<tag>
set -euo pipefail

tag="${1:?usage: smoke_test_images.sh <tag>}"

check() {
  local name="$1" code="$2"
  echo "== propview-${name}:${tag}"
  docker run --rm --network none --entrypoint python \
    -e DATABASE_URL=postgresql://u:p@localhost/db \
    -e REDIS_URL=redis://localhost:6379/0 \
    -e ENCRYPTION_KEY=FG6ZzLBZnosF1kPSMHKpkDwpdPrinkzVBQ5I9CdMHEE= \
    -e INTERNAL_SERVICE_TOKEN=ci-test-token \
    -e GEMINI_API_KEY=unused \
    -e LIVEKIT_URL=ws://localhost:7880 \
    -e LIVEKIT_API_KEY=unused \
    -e LIVEKIT_API_SECRET=unused \
    "propview-${name}:${tag}" -c "$code"
}

check worker "import worker, cascaded_session; from pii_masking import mask_pii; assert '5125550124' not in mask_pii('call 5125550124')"
check admin-api "
import main, pii, knowledge_upload, locality_notes
assert '512-555-0124' not in pii.mask_text('call me on 512-555-0124')
knowledge_upload._ingestion_helpers()
assert locality_notes.SEED_SCRIPT.exists()
"
check tool-router "import main"
check follow-up "import followup_scan"
check retention "import retention_scan"
check migrations "import apply_migrations"

echo "== propview-dashboard:${tag}"
docker run --rm --network none --entrypoint nginx "propview-dashboard:${tag}" -t
echo "All images OK"
