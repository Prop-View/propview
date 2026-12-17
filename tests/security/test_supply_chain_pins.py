"""PV-INFRA-01 / PV-SC-01 / PV-SC-02 static checks on images and CI.

    python -m pytest tests/security -q
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DOCKERFILES = sorted(
    [*REPO.glob("services/*/Dockerfile"), REPO / "db/migrations/Dockerfile", REPO / "dashboard/Dockerfile"]
)
LONG_RUNNING = {
    "services/admin-api/Dockerfile",
    "services/tool-router/Dockerfile",
    "services/orchestrator/Dockerfile",
    "dashboard/Dockerfile",
}
WORKFLOWS = sorted((REPO / ".github/workflows").glob("*.yml"))


def _rel(path: Path) -> str:
    return str(path.relative_to(REPO))


@pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=_rel)
def test_base_images_pinned_by_digest(dockerfile):
    for line in dockerfile.read_text(encoding="utf-8").splitlines():
        if line.startswith("FROM "):
            image = line.split()[1]
            assert re.search(r":[\w.-]+@sha256:[0-9a-f]{64}$", image), f"{_rel(dockerfile)}: {image} not tag+digest pinned"


@pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=_rel)
def test_final_stage_runs_as_non_root(dockerfile):
    lines = dockerfile.read_text(encoding="utf-8").splitlines()
    last_from = max(i for i, line in enumerate(lines) if line.startswith("FROM "))
    users = [line.split()[1] for line in lines[last_from:] if line.startswith("USER ")]
    assert users, f"{_rel(dockerfile)}: final stage has no USER"
    assert users[-1].split(":")[0] not in {"root", "0"}


@pytest.mark.parametrize("dockerfile", [p for p in DOCKERFILES if _rel(p) in LONG_RUNNING], ids=_rel)
def test_long_running_images_have_healthcheck(dockerfile):
    assert "\nHEALTHCHECK " in dockerfile.read_text(encoding="utf-8")


def _arg(text: str, name: str) -> str:
    match = re.search(rf"{name}[=:]\s*([^\s]+)", text)
    assert match, f"{name} not found"
    return match.group(1)


def test_spacy_model_pinned_by_version_and_hash_everywhere():
    dockerfile = (REPO / "services/orchestrator/Dockerfile").read_text(encoding="utf-8")
    admin = (REPO / "services/admin-api/Dockerfile").read_text(encoding="utf-8")
    ci = (REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "-m spacy download" not in dockerfile
    assert "-m spacy download" not in ci
    assert _arg(dockerfile, "SPACY_MODEL_URL") == _arg(ci, "SPACY_MODEL_URL")
    assert _arg(dockerfile, "SPACY_MODEL_SHA256") == _arg(ci, "SPACY_MODEL_SHA256")
    assert _arg(admin, "SPACY_MODEL_URL") == _arg(ci, "SPACY_MODEL_URL")
    assert _arg(admin, "SPACY_MODEL_SHA256") == _arg(ci, "SPACY_MODEL_SHA256")
    assert re.fullmatch(r"[0-9a-f]{64}", _arg(dockerfile, "SPACY_MODEL_SHA256"))
    assert re.search(r"en_core_web_sm-\d+\.\d+\.\d+-py3-none-any\.whl$", _arg(dockerfile, "SPACY_MODEL_URL"))


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=_rel)
def test_actions_pinned_by_commit_sha(workflow):
    for match in re.finditer(r"uses:\s*([^\s#]+)", workflow.read_text(encoding="utf-8")):
        ref = match.group(1)
        if ref.startswith("./") or ref.startswith("docker://"):
            continue
        assert re.search(r"@[0-9a-f]{40}$", ref), f"{_rel(workflow)}: {ref} is not pinned to a full commit SHA"


def test_dependabot_covers_every_ecosystem():
    config = (REPO / ".github/dependabot.yml").read_text(encoding="utf-8")
    for ecosystem in ("pip", "npm", "docker", "github-actions", "terraform"):
        assert f'package-ecosystem: "{ecosystem}"' in config, ecosystem
    for lock in sorted(REPO.glob("services/*/requirements.lock")):
        assert f'"/{lock.parent.relative_to(REPO)}"' in config, f"no pip entry for {lock.parent}"
