"""PV-SEC-01 / PV-CRYPTO-01 (2026-12-11): services refuse to start in
production with development secrets or unencrypted data-store URLs.

Static/unit level: no network. The wiring into each service's startup is
asserted by reading the source, because importing the FastAPI apps here
would drag in every service's dependencies.

Run: python -m pytest tests/security/test_startup_guard.py -v
"""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
COPIES = [
    ROOT / "services/tool-router/startup_guard.py",
    ROOT / "services/admin-api/startup_guard.py",
    ROOT / "services/orchestrator/startup_guard.py",
]


def _load():
    spec = importlib.util.spec_from_file_location("startup_guard_under_test", COPIES[0])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


guard = _load()

GOOD = {
    "ENVIRONMENT": "production",
    "INTERNAL_SERVICE_TOKEN": "x" * 48,
    "PLATFORM_OPERATOR_TOKEN": "y" * 48,
    "DATABASE_URL": "postgresql://propview_app:Synthetic-Strong-Pass-1@10.0.0.5:5432/propview?sslmode=require",
    "REDIS_URL": "rediss://:synthetic-auth@10.0.0.6:6378/0",
    "ENCRYPTION_KEY": "c3ludGhldGljLWtleS1mb3ItdGVzdHMtb25seS0xMjM=",
}


def test_copies_are_identical():
    texts = {path.read_text() for path in COPIES}
    assert len(texts) == 1, "startup_guard.py copies have drifted; keep them byte-identical"


def test_good_production_config_passes():
    assert guard.production_config_problems(GOOD) == []
    guard.enforce_production_config(GOOD)


def test_inactive_outside_production():
    env = {"ENVIRONMENT": "local", "INTERNAL_SERVICE_TOKEN": "local-service-token", "REDIS_URL": "redis://x"}
    guard.enforce_production_config(env)  # no raise
    guard.enforce_production_config({})  # ENVIRONMENT unset = not production


@pytest.mark.parametrize(
    "change, rule",
    [
        ({"INTERNAL_SERVICE_TOKEN": "local-service-token"}, "INTERNAL_SERVICE_TOKEN is a known"),
        ({"PLATFORM_OPERATOR_TOKEN": "ci-platform-token"}, "PLATFORM_OPERATOR_TOKEN is a known"),
        ({"ENCRYPTION_KEY": "FG6ZzLBZnosF1kPSMHKpkDwpdPrinkzVBQ5I9CdMHEE="}, "ENCRYPTION_KEY is a known"),
        ({"DRAIN_TOKEN": "short"}, "DRAIN_TOKEN is shorter"),
        ({"DATABASE_URL": GOOD["DATABASE_URL"].replace("?sslmode=require", "")}, "DATABASE_URL must set sslmode"),
        ({"DATABASE_URL": GOOD["DATABASE_URL"].replace("require", "prefer")}, "DATABASE_URL must set sslmode"),
        (
            {"DATABASE_URL": "postgresql://propview_app:devpassword@db/propview?sslmode=require"},
            "known development password",
        ),
        ({"DATABASE_URL": "postgresql://postgres:pw-x@db/propview?sslmode=require"}, "superuser"),
        ({"PLATFORM_DATABASE_URL": "postgresql://propview_platform_admin:pw-x@db/p"}, "PLATFORM_DATABASE_URL must"),
        ({"REDIS_URL": "redis://10.0.0.6:6379/0"}, "REDIS_URL must use rediss"),
    ],
)
def test_each_insecure_setting_is_refused(change, rule):
    env = {**GOOD, **change}
    with pytest.raises(guard.InsecureProductionConfig) as excinfo:
        guard.enforce_production_config(env)
    assert rule in str(excinfo.value)


def test_error_never_contains_secret_values():
    env = {**GOOD, "INTERNAL_SERVICE_TOKEN": "local-service-token", "DATABASE_URL": "postgresql://u:devpassword@h/d"}
    with pytest.raises(guard.InsecureProductionConfig) as excinfo:
        guard.enforce_production_config(env)
    message = str(excinfo.value)
    assert "local-service-token" not in message and "devpassword" not in message


@pytest.mark.parametrize(
    "path, marker",
    [
        ("services/tool-router/main.py", "enforce_production_config()"),
        ("services/admin-api/main.py", "enforce_production_config()"),
        ("services/orchestrator/worker.py", "enforce_production_config()"),
    ],
)
def test_guard_wired_into_startup(path, marker):
    assert marker in (ROOT / path).read_text()


def test_terraform_marks_services_as_production():
    import re

    main_tf = (ROOT / "infra/gcp/main.tf").read_text()
    assert len(re.findall(r'ENVIRONMENT\s*=\s*"production"', main_tf)) >= 3
