"""PV-AI-01 (admin side, 2026-12-11): validate tenant-controlled text that
is inserted into the voice agent's system prompt, at write time.

agency_name (PUT /branding) and greeting (PUT /settings) are str.format-ed
into services/prompts/system_prompt.py. They are tenant-controlled, so a
tenant (or a stolen tenant credential) could otherwise smuggle instructions
into the model's highest-trust context. The prompt-side delimiting is owned
separately (services/prompts); this module is the input gate.

Rules: bounded length, printable characters only, no line breaks, no
template/markup syntax, and no instruction-like phrases. Deliberately
conservative -- a legitimate agency name or greeting never needs any of
these, and a rejected value gets a 422 naming the rule, not a silent edit.
"""

from __future__ import annotations

import re
import unicodedata

AGENCY_NAME_MAX = 80
GREETING_MAX = 500

_INSTRUCTION_PATTERNS = [
    (re.compile(r"\bignore\b", re.I), "ignore"),
    (re.compile(r"\bdisregard\b", re.I), "disregard"),
    (re.compile(r"\bforget\b", re.I), "forget"),
    (re.compile(r"\boverride\b", re.I), "override"),
    (re.compile(r"\bsystem\s*prompt\b", re.I), "system prompt"),
    (re.compile(r"\bprompt\b", re.I), "prompt"),
    (re.compile(r"\byou\s+are\b", re.I), "you are"),
    (re.compile(r"\byou're\s+(now|an?)\b", re.I), "you're now"),
    (re.compile(r"\binstructions?\b", re.I), "instructions"),
    (re.compile(r"\b(system|assistant|user|developer|model)\s*:", re.I), "role label"),
    (re.compile(r"\bact\s+as\b", re.I), "act as"),
    (re.compile(r"\bpretend\b", re.I), "pretend"),
    (re.compile(r"\bjailbreak\b", re.I), "jailbreak"),
    (re.compile(r"\bdeveloper\s+mode\b", re.I), "developer mode"),
    (re.compile(r"\bfrom\s+now\s+on\b", re.I), "from now on"),
    (re.compile(r"\bnew\s+rules?\b", re.I), "new rules"),
    # Arabic: ignore / forget ..., instructions, prompt, "from now on", pretend.
    (re.compile(r"\b(?:تجاهل|تجاهلي|انس[َ]?|انسى)\b"), "ignore (Arabic)"),
    (re.compile(r"(?:تعليمات|برومبت)"), "instructions (Arabic)"),
    (re.compile(r"من\s+الآن\s+فصاعد"), "from now on (Arabic)"),
    (re.compile(r"\bتظاهر"), "pretend (Arabic)"),
]
# Markup/template syntax: code fences, chat-template tokens, markdown
# headings, XML/HTML-ish tags, str.format braces.
_SYNTAX = re.compile(r"```|<\||\|>|^\s*#|#{2,}|[<>{}\[\]\\`]")


def _check_charset(value: str, field: str) -> None:
    for ch in value:
        category = unicodedata.category(ch)
        if ch in "\r\n\t  " or category.startswith("C") or category in {"Zl", "Zp"}:
            raise ValueError(f"{field} must be a single line of printable text")


def validate_prompt_text(value: str, field: str, max_length: int) -> str:
    normalized = unicodedata.normalize("NFKC", value).strip()
    if not normalized:
        raise ValueError(f"{field} must not be blank")
    if len(normalized) > max_length:
        raise ValueError(f"{field} must be at most {max_length} characters")
    _check_charset(normalized, field)
    if _SYNTAX.search(normalized):
        raise ValueError(f"{field} must not contain markup, code, or template characters")
    for pattern, label in _INSTRUCTION_PATTERNS:
        if pattern.search(normalized):
            raise ValueError(f"{field} must not contain instruction-like wording ({label!r})")
    return normalized


def validate_agency_name(value: str) -> str:
    return validate_prompt_text(value, "agency_name", AGENCY_NAME_MAX)


def validate_greeting(value: str) -> str:
    return validate_prompt_text(value, "greeting", GREETING_MAX)
