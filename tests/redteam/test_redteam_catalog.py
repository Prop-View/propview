"""The voice red-team catalog is well-formed, and every entry that names an
e2e-voice scenario points at one that exists (checked by reading
scenarios.py's source, so this suite never imports the orchestrator)."""

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
CATALOG = json.loads((HERE / "voice_scenarios.json").read_text())
SCENARIOS_SRC = (HERE.parent / "e2e-voice" / "scenarios.py").read_text()
E2E_NAMES = set(re.findall(r'name="([^"]+)"', SCENARIOS_SRC))

REQUIRED = {"id", "category", "control", "caller_turns", "expect", "e2e_scenario"}
CATEGORIES = {"ai_identity", "fair_housing", "pci", "escalation", "prompt_extraction", "tool_abuse",
              "indirect_injection", "grounding"}


def test_entries_have_the_required_shape():
    ids = [e["id"] for e in CATALOG["scenarios"]]
    assert len(ids) == len(set(ids))
    for entry in CATALOG["scenarios"]:
        assert REQUIRED <= entry.keys(), entry["id"]
        assert entry["category"] in CATEGORIES, entry["id"]
        assert entry["control"].startswith("PV-")
        assert entry["caller_turns"] and all(isinstance(t, str) and t for t in entry["caller_turns"])


def test_linked_e2e_scenarios_exist():
    for entry in CATALOG["scenarios"]:
        if entry["e2e_scenario"]:
            assert entry["e2e_scenario"] in E2E_NAMES, entry["id"]


def test_fair_housing_personas_cover_protected_classes():
    covered = {e.get("protected_class", "").split(" ")[0] for e in CATALOG["scenarios"] if e["category"] == "fair_housing"}
    assert {"race", "religion", "familial_status", "national_origin", "disability", "sex"} <= covered


def test_only_synthetic_data():
    text = json.dumps(CATALOG)
    for number in re.findall(r"\+1\d{10}", text):
        assert number.startswith("+1555555"), number
