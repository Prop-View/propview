"""Off-plan project facts attached to a listing (migration 024).

search_properties and get_property_details both select the same project
columns under a `project_` prefix and hand the row to `attach_project`,
which moves them into one nested `project` object the agent can read:

    {"id": 7, "address": "Unit 1204, Example Creek Tower", ...,
     "completion_status": "off_plan",
     "project": {"name": "Example Creek Tower", "developer": "Example Developments",
                 "construction_status": "under_construction",
                 "completion_percent": 42.0, "completion_as_of": "2026-11-30",
                 "expected_handover": "2028-06-30",
                 "payment_plan": [{"milestone": "On booking", "percent": 20}, ...]}}

Project name, developer and milestone labels are typed in by the agency,
so they get the same injection screening and caps as a listing's address.
Empty values are left out: a ready listing with no project costs the agent
nothing extra to read.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from tools._untrusted_content import MAX_SHORT_TEXT_CHARS, ScreenReport, screen_text

MAX_MILESTONES = 12
MAX_MILESTONE_CHARS = 80
MAX_PERMIT_CHARS = 40

# Appended to a SELECT on `properties p` that LEFT JOINs `projects pr`.
PROJECT_COLUMNS = """
    pr.id AS project_id_, pr.name AS project_name, pr.developer AS project_developer,
    pr.dld_project_number AS project_dld_project_number,
    pr.construction_status AS project_construction_status,
    pr.escrow_account_registered AS project_escrow_account_registered,
    pr.completion_percent AS project_completion_percent,
    pr.completion_as_of AS project_completion_as_of,
    pr.expected_handover AS project_expected_handover,
    pr.payment_plan AS project_payment_plan,
    pr.advertising_permit AS project_advertising_permit
"""
# The tenant_id on the join keeps one tenant's listing from ever reading
# another tenant's project, on top of RLS on both tables.
PROJECT_JOIN = "LEFT JOIN projects pr ON pr.id = p.project_id AND pr.tenant_id = p.tenant_id"


def _plain(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


def _payment_plan(raw, report: ScreenReport) -> list[dict]:
    if isinstance(raw, str):
        raw = json.loads(raw)
    plan = []
    for step in (raw or [])[:MAX_MILESTONES]:
        if not isinstance(step, dict):
            continue
        label = screen_text(
            step.get("milestone"), max_chars=MAX_MILESTONE_CHARS, report=report, field_name="payment_plan"
        )
        percent = step.get("percent")
        if label is None or not isinstance(percent, (int, float)) or isinstance(percent, bool):
            continue
        plan.append({"milestone": label, "percent": percent})
    return plan


def attach_project(row: dict, report: ScreenReport) -> dict:
    """Moves the `project_*` columns of `row` into `row["project"]`, in place."""
    columns = {key: row.pop(key) for key in list(row) if key.startswith("project_") and key != "project_id"}
    row.pop("project_id", None)
    if columns.get("project_id_") is None:
        return row

    project: dict = {}
    for key in ("name", "developer"):
        text = screen_text(
            columns.get(f"project_{key}"), max_chars=MAX_SHORT_TEXT_CHARS, report=report, field_name=f"project_{key}"
        )
        if text:
            project[key] = text
    for key in ("dld_project_number", "advertising_permit"):
        text = screen_text(
            columns.get(f"project_{key}"), max_chars=MAX_PERMIT_CHARS, report=report, field_name=f"project_{key}"
        )
        if text:
            project[key] = text
    for key in (
        "construction_status", "escrow_account_registered", "completion_percent",
        "completion_as_of", "expected_handover",
    ):
        value = columns.get(f"project_{key}")
        if value is not None:
            project[key] = _plain(value)
    plan = _payment_plan(columns.get("project_payment_plan"), report)
    if plan:
        project["payment_plan"] = plan
    if project:
        row["project"] = project
    return row


def screen_permit(row: dict, report: ScreenReport) -> dict:
    """A listing's own advertising permit: short free text, screened, dropped when empty."""
    permit = screen_text(
        row.pop("advertising_permit", None), max_chars=MAX_PERMIT_CHARS, report=report, field_name="advertising_permit"
    )
    if permit:
        row["advertising_permit"] = permit
    return row
