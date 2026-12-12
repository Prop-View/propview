"""PV-SEC-01 / PV-CRYPTO-01 (2026-12-11): refuse to start in production with
development credentials or unencrypted data-store connections.

Identical copies live in services/tool-router, services/admin-api and
services/orchestrator (each service image copies only its own directory).
Keep them in sync; tests/security/test_startup_guard_copies.py checks that.

Active only when ENVIRONMENT=production (Terraform sets it on Cloud Run and
the call workers). Local dev, CI and load runs are unaffected. Error
messages name the variable and the rule, never the value.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from urllib.parse import parse_qs, urlsplit

# Default/placeholder values committed in docker-compose.yml, ci.yml,
# .env.example files and test fixtures. Any of them in production means a
# secret was never provisioned.
KNOWN_DEV_VALUES = frozenset(
    {
        "local-service-token",
        "local-platform-operator-token",
        "local-postgres-password",
        "ci-test-token",
        "ci-platform-token",
        "FG6ZzLBZnosF1kPSMHKpkDwpdPrinkzVBQ5I9CdMHEE=",  # CI-only Fernet key
        "change-me",
        "changeme",
        "devpassword",
        "admin",
    }
)
KNOWN_DEV_DB_PASSWORDS = frozenset({"devpassword", "propview_app", "postgres", "local-postgres-password"})
MIN_TOKEN_LENGTH = 32
TOKEN_VARS = ("INTERNAL_SERVICE_TOKEN", "PLATFORM_OPERATOR_TOKEN", "DRAIN_TOKEN")
SECRET_VARS = TOKEN_VARS + (
    "ENCRYPTION_KEY",
    "ENCRYPTION_KEY_PREVIOUS",
    "TWILIO_AUTH_TOKEN",
    "CALL_TOKEN_PRIVATE_KEY",
    "CALL_TOKEN_PUBLIC_KEY",
    "GEMINI_API_KEY",
    "LOG_HASH_KEY",
)
DB_URL_VARS = ("DATABASE_URL", "PLATFORM_DATABASE_URL")
ENCRYPTED_SSLMODES = frozenset({"require", "verify-ca", "verify-full"})


class InsecureProductionConfig(RuntimeError):
    pass


def is_production(env: Mapping[str, str]) -> bool:
    return env.get("ENVIRONMENT", "").strip().lower() == "production"


def production_config_problems(env: Mapping[str, str]) -> list[str]:
    """Every problem found (variable names and rules only, no values)."""
    problems: list[str] = []
    for name in SECRET_VARS:
        value = env.get(name)
        if value and value.strip() in KNOWN_DEV_VALUES:
            problems.append(f"{name} is a known development/CI default")
    for name in TOKEN_VARS:
        value = env.get(name)
        if value and len(value) < MIN_TOKEN_LENGTH:
            problems.append(f"{name} is shorter than {MIN_TOKEN_LENGTH} characters")
    for name in DB_URL_VARS:
        url = env.get(name)
        if not url:
            continue
        parts = urlsplit(url)
        if parts.username in {"postgres"}:
            problems.append(f"{name} connects as a superuser role (RLS would be bypassed)")
        if parts.password and parts.password in KNOWN_DEV_DB_PASSWORDS:
            problems.append(f"{name} uses a known development password")
        sslmode = (parse_qs(parts.query).get("sslmode") or [""])[0].lower()
        if sslmode not in ENCRYPTED_SSLMODES:
            problems.append(f"{name} must set sslmode=require, verify-ca or verify-full")
    redis_url = env.get("REDIS_URL")
    if redis_url and not redis_url.lower().startswith("rediss://"):
        problems.append("REDIS_URL must use rediss:// (TLS) in production")
    return problems


def enforce_production_config(env: Mapping[str, str] | None = None) -> None:
    env = os.environ if env is None else env
    if not is_production(env):
        return
    problems = production_config_problems(env)
    if problems:
        raise InsecureProductionConfig(
            "Refusing to start with insecure production configuration: " + "; ".join(problems)
        )
