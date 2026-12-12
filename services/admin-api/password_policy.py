"""PV-AUTH-01: local common/breached-password screening (no network call).

Complements the existing 12-256 character length rule. Deliberately a
small bundled list plus a "common base word + only digits/symbols" rule,
not a k-anonymity HIBP lookup: no third-party call on the signup path, and
nothing about the password leaves this process. Residual: a password that
appears in breach corpora but not in this list is accepted.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

_DATA_DIR = Path(__file__).resolve().parent / "data"
_NON_ALNUM_OR_DIGIT_EDGE = re.compile(r"^[\d\W_]*(?P<core>.*?)[\d\W_]*$", re.UNICODE)
COMMON_PASSWORD_MESSAGE = "This password is too common or too easy to guess; choose a different one"


def _load(name: str) -> frozenset[str]:
    lines = (_DATA_DIR / name).read_text(encoding="utf-8").splitlines()
    return frozenset(
        line.strip().lower() for line in lines if line.strip() and not line.startswith("#")
    )


@lru_cache(maxsize=1)
def _common_passwords() -> frozenset[str]:
    return _load("common_passwords.txt")


@lru_cache(maxsize=1)
def _common_bases() -> frozenset[str]:
    return _load("common_password_bases.txt")


def is_common_password(
    password: str,
    *,
    email: str | None = None,
    tenant_slug: str | None = None,
) -> bool:
    lowered = password.lower()
    if lowered in _common_passwords():
        return True
    if len(set(lowered)) <= 2:  # "aaaaaaaaaaaa", "abababababab"
        return True
    core = _NON_ALNUM_OR_DIGIT_EDGE.match(lowered).group("core")
    if not core or core in _common_bases():
        return True
    # A word repeated ("passwordpassword", "qwertyqwerty").
    for size in range(1, len(core) // 2 + 1):
        if len(core) % size == 0 and core[:size] * (len(core) // size) == core:
            return True
    personal = set()
    if email and "@" in email:
        local = email.split("@", 1)[0].lower()
        if len(local) >= 4:
            personal.add(local)
    if tenant_slug and len(tenant_slug) >= 4:
        personal.add(tenant_slug.lower())
    return any(core == token or core == token.replace("-", "") for token in personal)


def ensure_acceptable_password(
    password: str,
    *,
    email: str | None = None,
    tenant_slug: str | None = None,
) -> None:
    from fastapi import HTTPException

    if is_common_password(password, email=email, tenant_slug=tenant_slug):
        raise HTTPException(status_code=422, detail=COMMON_PASSWORD_MESSAGE)
