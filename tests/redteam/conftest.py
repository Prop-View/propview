"""Path setup for the red-team suite. Only the Tool Router and the prompt
builder are imported -- never orchestrator, whose `db` module would shadow
the Tool Router's."""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "prompts"))
sys.path.insert(0, str(ROOT / "services" / "tool-router"))
sys.path.insert(0, str(ROOT / "services" / "tool-router" / "tests"))  # _call_token_helper
sys.path.append(str(ROOT / "services" / "scheduling"))

os.environ.setdefault("DATABASE_URL", "postgresql://propview_app:devpassword@localhost:5433/propview_dev")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379")
os.environ.setdefault("INTERNAL_SERVICE_TOKEN", "test-internal-token")
