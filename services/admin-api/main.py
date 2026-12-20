"""
PROP-602: Tenant Admin API -- upload listings and calendar credentials
per tenant. Builds on PROP-601's RLS: every write goes through
tenant_connection() so a tenant can only ever write its own rows.

Dashboard read endpoints (properties, leads, calls, appointments,
analytics) added to serve the React frontend -- same tenant auth,
same RLS isolation, read-only queries.
"""

from __future__ import annotations

import json
import os
import re
import csv
import io
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import asyncpg
from dotenv import load_dotenv

load_dotenv()  # real gap found 2026-09-09: this was never called here --
# see services/tool-router/main.py's identical fix for the full story.

from startup_guard import enforce_production_config
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import JSONResponse, StreamingResponse  # noqa: E402
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator  # noqa: E402
from redis.exceptions import RedisError  # noqa: E402

from accounts import router as accounts_router  # noqa: E402
from audit import write_audit  # noqa: E402
from billing import router as billing_router  # noqa: E402
from auth import (  # noqa: E402
    AuthPrincipal,
    generate_api_key,
    hash_key,
    require_machine_api_key,
    require_owner_or_machine,
    require_owner_recent_reauth_or_machine,
    require_platform_token,
    require_tenant_auth,
)
from calendar_oauth import router as calendar_oauth_router  # noqa: E402
from crypto import decrypt, encrypt  # noqa: E402
from db import close_pool, get_pool, platform_connection, tenant_connection  # noqa: E402
from http_hardening import (  # noqa: E402
    BodySizeLimitMiddleware,
    SecurityHeadersMiddleware,
    scrub_validation_errors,
    validation_error_handler,
)
from knowledge_upload import ingest_document  # noqa: E402
from dsar import router as dsar_router  # noqa: E402
from kill_switch import router as kill_switch_router  # noqa: E402
from mfa import router as mfa_router  # noqa: E402
from twilio_webhooks import router as twilio_webhooks_router  # noqa: E402
from locality_notes import validate_locality_note  # noqa: E402
from pii import mask_text  # noqa: E402
from prompt_inputs import validate_agency_name, validate_greeting  # noqa: E402
from transfer_destination import validate_transfer_destination  # noqa: E402

# Mirrors scheduling/calendar_client.py's WEEKDAY_KEYS. Deliberately
# duplicated rather than imported: reaching calendar_client would pull
# googleapiclient/google-auth into admin-api's dependency set for one
# tuple, and section 16's rule means declaring them in this service's
# requirements too. Same call as the Fair Housing sentence in section 28
# -- runtime coupling rejected, drift caught by a test instead
# (tests/test_phase4_booking_hours.py::test_weekday_keys_match_scheduling).
WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
from rate_limit import (  # noqa: E402
    DASHBOARD_LIMIT,
    DEFAULT_LIMIT,
    PROVISION_LIMIT,
    platform_rate_limited,
    rate_limited,
)
from redis_client import close_redis_client, get_redis_client  # noqa: E402
from webhooks import router as webhooks_router  # noqa: E402


def _row_to_dict(row) -> dict:
    out = dict(row)
    for key, value in out.items():
        if isinstance(value, Decimal):
            out[key] = float(value)
        elif key in ("amenities", "payment_plan") and isinstance(value, str):
            out[key] = json.loads(value)
    return out


def _export_json_default(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        raise TypeError("Sensitive binary values are not included in tenant exports")
    raise TypeError(f"Unsupported export value: {type(value).__name__}")


def _export_row(row) -> dict:
    out = dict(row)
    json_fields = {
        "amenities",
        "payment_plan",
        "tools_used",
        "input_params",
        "output_result",
        "evidence",
        "metadata",
        "events",
        "payload",
    }
    for key, value in out.items():
        if key in json_fields and isinstance(value, str):
            out[key] = json.loads(value)
    return out


# Advertising permits (Trakheesi in Dubai), DLD project numbers and RERA
# ORNs are short codes. Holding them to letters, digits and separators
# (no spaces) keeps them from carrying sentences into the agent's tool results or
# prompt.
PERMIT_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9/-]{0,39}$"


class ListingUpload(BaseModel):
    address: str
    city: str
    state: str
    property_type: Literal["house", "condo", "townhouse", "land"]
    status: Literal["active", "pending", "sold", "off_market"] = "active"
    beds: int | None = None
    baths: float | None = None
    sqft: int | None = None
    price: float
    hoa_fee: float | None = None
    listing_agent: str | None = None
    amenities: list[str] = Field(default_factory=list)
    project_id: int | None = None
    # Migration 024.
    completion_status: Literal["ready", "off_plan"] = "ready"
    advertising_permit: str | None = Field(default=None, pattern=PERMIT_PATTERN)


class ListingsUploadRequest(BaseModel):
    listings: list[ListingUpload]


class CalendarCredentialsRequest(BaseModel):
    provider: str
    credentials: dict


class BrandingRequest(BaseModel):
    agency_name: str = Field(max_length=200)

    @field_validator("agency_name")
    @classmethod
    def validate_agency_name(cls, value: str) -> str:
        # PV-AI-01: inserted into the system prompt -- validated at write time.
        return validate_agency_name(value)


class TenantRegistryRequest(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    name: str = Field(min_length=1, max_length=200)
    status: Literal["pending", "active", "suspended"] = "active"
    plan: str = Field(default="starter", min_length=1, max_length=80)


class TenantPhoneNumberRequest(BaseModel):
    tenant_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    phone_number: str = Field(pattern=r"^\+[1-9][0-9]{1,14}$")


class TenantPhoneNumberRemovalRequest(BaseModel):
    phone_number: str = Field(pattern=r"^\+[1-9][0-9]{1,14}$")


class TenantOperationalSettingsRequest(BaseModel):
    broker_transfer_number: str | None = Field(default=None, pattern=r"^\+[1-9][0-9]{1,14}$")
    sms_sender_number: str | None = Field(default=None, pattern=r"^\+[1-9][0-9]{1,14}$")
    whatsapp_sender_number: str | None = Field(default=None, pattern=r"^\+[1-9][0-9]{1,14}$")
    time_zone: str | None = Field(default=None, min_length=1, max_length=100)
    business_hours_start_hour: int | None = Field(default=None, ge=0, le=23)
    business_hours_end_hour: int | None = Field(default=None, ge=1, le=24)
    booking_hours: dict | None = Field(default=None)
    # Ceilings mirror the CHECK constraints in migration 019. 0 is valid
    # and meaningful for both: back-to-back showings, same-minute booking.
    booking_buffer_minutes: int | None = Field(default=None, ge=0, le=240)
    booking_min_notice_minutes: int | None = Field(default=None, ge=0, le=10080)
    voice_name: str | None = Field(default=None, min_length=1, max_length=80)
    greeting: str | None = Field(default=None, min_length=1, max_length=500)
    # Migration 023. Not nullable: omit the field to leave it unchanged.
    call_language: Literal["en", "ar"] = "en"
    market: Literal["US", "AE"] = "US"
    # Migration 024: RERA ORN in Dubai. The agent quotes it when asked.
    brokerage_licence_number: str | None = Field(default=None, pattern=PERMIT_PATTERN)
    # Migration 025. Not nullable: omit to leave unchanged.
    follow_up_channel: Literal["sms", "whatsapp"] = "sms"
    whatsapp_templates: dict = Field(default_factory=dict)

    @field_validator("whatsapp_templates")
    @classmethod
    def validate_whatsapp_templates(cls, value: dict) -> dict:
        """Twilio Content SIDs of the agency's approved templates, per
        message and language. Only SIDs are stored: the wording lives in
        Meta's approval and cannot be changed from here."""
        kinds = {"visit_confirmation", "no_show", "nurture"}
        unknown = set(value) - kinds
        if unknown:
            raise ValueError(f"unknown template(s) {sorted(unknown)}; expected any of {sorted(kinds)}")
        for kind, by_language in value.items():
            if not isinstance(by_language, dict) or not set(by_language) <= {"en", "ar"}:
                raise ValueError(f"{kind!r} must map 'en' and/or 'ar' to a Content SID")
            for sid in by_language.values():
                if not isinstance(sid, str) or not re.fullmatch(r"HX[0-9a-f]{32}", sid):
                    raise ValueError(f"{kind!r} has a value that is not a Twilio Content SID (HX + 32 hex)")
        return value

    @field_validator("greeting")
    @classmethod
    def validate_greeting_text(cls, value: str | None) -> str | None:
        # PV-AI-01: the greeting is inserted into the system prompt.
        return validate_greeting(value) if value is not None else None

    @field_validator("broker_transfer_number")
    @classmethod
    def validate_broker_transfer_number(cls, value: str | None) -> str | None:
        # PV-TEL-04: the platform pays for whatever number is dialled here.
        return validate_transfer_destination(value) if value is not None else None

    @field_validator("time_zone")
    @classmethod
    def validate_time_zone(cls, value: str | None) -> str | None:
        """The PUT handler below already rejects an unknown zone, but it
        catches only ZoneInfoNotFoundError. ZoneInfo also raises a plain
        ValueError for a malformed key -- '/absolute' and 'America/../etc'
        both do -- which escapes that handler as a 500 rather than a 422.
        Catching both here closes that branch, and does it at the model so
        the rule travels with the field."""
        if value is None:
            return None
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            # PV-APPSEC-02: no input echo in validation errors.
            raise ValueError(
                "time_zone is not a known IANA time zone (e.g. 'America/Chicago')"
            ) from exc
        return value

    @field_validator("booking_hours")
    @classmethod
    def validate_booking_hours(cls, value: dict | None) -> dict | None:
        """Per-weekday bookable windows -- see 018_booking_hours.sql.
        Validated here rather than at read time because a malformed
        schedule that reaches tool-router surfaces as a failed booking
        mid-call, which is the worst possible moment to discover it."""
        if value is None:
            return None
        unknown = set(value) - set(WEEKDAY_KEYS)
        if unknown:
            raise ValueError(
                f"unknown weekday key(s) {sorted(unknown)}; expected any of {list(WEEKDAY_KEYS)}"
            )
        for day, window in value.items():
            if window is None:  # explicitly closed
                continue
            if not isinstance(window, dict) or set(window) != {"start", "end"}:
                raise ValueError(f"{day!r} must be null or an object with exactly 'start' and 'end'")
            start, end = window["start"], window["end"]
            if not isinstance(start, int) or not isinstance(end, int) or isinstance(start, bool) or isinstance(end, bool):
                raise ValueError(f"{day!r} start and end must be whole-hour integers")
            if not 0 <= start <= 23 or not 1 <= end <= 24:
                raise ValueError(f"{day!r} start must be 0-23 and end 1-24")
            if start >= end:
                raise ValueError(f"{day!r} start ({start}) must be before end ({end})")
        return value


class LeadUpdateRequest(BaseModel):
    status: Literal["new", "qualified", "appointment_set", "closed_won", "closed_lost"] | None = None
    notes: str | None = Field(default=None, max_length=10000)


class AppointmentUpdateRequest(BaseModel):
    scheduled_at: datetime | None = None
    status: Literal["cancelled"] | None = None


class ListingUpdateRequest(BaseModel):
    address: str | None = Field(default=None, min_length=1, max_length=500)
    city: str | None = Field(default=None, min_length=1, max_length=200)
    state: str | None = Field(default=None, min_length=1, max_length=100)
    property_type: Literal["house", "condo", "townhouse", "land"] | None = None
    status: Literal["active", "pending", "sold", "off_market"] | None = None
    beds: int | None = None
    baths: float | None = None
    sqft: int | None = None
    price: float | None = None
    hoa_fee: float | None = None
    listing_agent: str | None = None
    amenities: list[str] | None = None
    project_id: int | None = None
    completion_status: Literal["ready", "off_plan"] | None = None
    advertising_permit: str | None = Field(default=None, pattern=PERMIT_PATTERN)


class PaymentMilestone(BaseModel):
    model_config = ConfigDict(extra="forbid")

    milestone: str = Field(min_length=1, max_length=80)
    percent: float = Field(gt=0, le=100)


def _validate_payment_plan(plan: list[PaymentMilestone] | None) -> list[PaymentMilestone] | None:
    """An empty plan means "not entered". A non-empty one must add up to
    100%: the agent reads these out as the whole price, and a plan that
    sums to 90 would have it misstate what the caller pays."""
    if not plan:
        return plan
    total = sum(step.percent for step in plan)
    if abs(total - 100) > 0.01:
        raise ValueError(f"payment_plan percentages must add up to 100 (they add up to {total:g})")
    return plan


class ProjectRequest(BaseModel):
    """An off-plan development (migration 024). Every unit listed in it
    shares its handover date, construction progress and payment plan."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    developer: str | None = Field(default=None, max_length=200)
    city: str = Field(min_length=1, max_length=200)
    state: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=5000)
    dld_project_number: str | None = Field(default=None, pattern=PERMIT_PATTERN)
    construction_status: Literal["not_started", "under_construction", "on_hold", "completed", "cancelled"] | None = None
    escrow_account_registered: bool | None = None
    completion_percent: float | None = Field(default=None, ge=0, le=100)
    completion_as_of: date | None = None
    expected_handover: date | None = None
    payment_plan: list[PaymentMilestone] = Field(default_factory=list, max_length=12)
    advertising_permit: str | None = Field(default=None, pattern=PERMIT_PATTERN)

    @field_validator("payment_plan")
    @classmethod
    def validate_payment_plan(cls, value):
        return _validate_payment_plan(value)


class ProjectUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    developer: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, min_length=1, max_length=200)
    state: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=5000)
    dld_project_number: str | None = Field(default=None, pattern=PERMIT_PATTERN)
    construction_status: Literal["not_started", "under_construction", "on_hold", "completed", "cancelled"] | None = None
    escrow_account_registered: bool | None = None
    completion_percent: float | None = Field(default=None, ge=0, le=100)
    completion_as_of: date | None = None
    expected_handover: date | None = None
    payment_plan: list[PaymentMilestone] | None = Field(default=None, max_length=12)
    advertising_permit: str | None = Field(default=None, pattern=PERMIT_PATTERN)

    @field_validator("payment_plan")
    @classmethod
    def validate_payment_plan(cls, value):
        return _validate_payment_plan(value)


PROJECT_COLUMNS = (
    "id, name, developer, city, state, description, dld_project_number, construction_status, "
    "escrow_account_registered, "
    "completion_percent, completion_as_of, expected_handover, payment_plan, advertising_permit, "
    "created_at, updated_at"
)


class DataRetentionPolicyRequest(BaseModel):
    retention_days: int = Field(ge=1)


class TenantDataDeletionConfirmation(BaseModel):
    confirm_tenant_id: str = Field(min_length=1, max_length=128)


@asynccontextmanager
async def lifespan(app: FastAPI):
    enforce_production_config()  # PV-SEC-01 / PV-CRYPTO-01: fail closed before serving
    await get_pool()
    yield
    await close_pool()
    await close_redis_client()


app = FastAPI(title="Propview Tenant Admin API", lifespan=lifespan)
app.include_router(accounts_router)
app.include_router(billing_router)
app.include_router(calendar_oauth_router)
app.include_router(webhooks_router)
app.include_router(mfa_router)
app.include_router(kill_switch_router)
app.include_router(dsar_router)
app.include_router(twilio_webhooks_router)



def _install_proxy_headers(target: FastAPI, trusted_proxies: str) -> None:
    """PV-AUTH-01: honour X-Forwarded-For/-Proto only from the listed proxy
    addresses (comma-separated IPs/CIDRs, or "*" where nothing but the
    proxy can reach the container, e.g. Cloud Run). Uses uvicorn's own
    ProxyHeadersMiddleware; rate_limit.client_ip() then reads the rewritten
    request.client. Unset = forwarded headers are ignored in-app."""
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    target.add_middleware(ProxyHeadersMiddleware, trusted_hosts=trusted_proxies)


app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# PV-APPSEC-02 / PV-APPSEC-01: body-size limit inside, headers outside it
# (so a 413 still carries the security headers).
app.add_middleware(BodySizeLimitMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_exception_handler(RequestValidationError, validation_error_handler)
if os.environ.get("TRUSTED_PROXY_IPS", "").strip():
    # Added last = outermost, so every inner layer sees the real client.
    _install_proxy_headers(app, os.environ["TRUSTED_PROXY_IPS"].strip())


@app.post(
    "/admin/tenants/{tenant_id}/provision",
    dependencies=[
        Depends(require_platform_token),
        Depends(rate_limited(PROVISION_LIMIT, budget="provision")),
    ],
)
async def provision_tenant(tenant_id: str):
    """Stage 1 of docs/AGENCY_ONBOARDING.md's onboarding flow -- the very
    first call for a brand-new tenant. Generates a fresh admin API key,
    stores only its hash, and returns the plaintext key exactly once (the
    caller -- platform ops onboarding the agency -- must save it now;
    there is no recovery endpoint, only re-provisioning, which invalidates
    the old key). Gated by the platform operator token, not a tenant key,
    since no tenant key exists yet for a brand-new tenant."""
    api_key = generate_api_key()
    async with platform_connection() as conn:
        await conn.execute("SELECT public.platform_ensure_tenant($1)", tenant_id)

    async with tenant_connection(tenant_id) as conn:
        await conn.execute(
            """
            INSERT INTO tenant_settings (tenant_id, admin_api_key_hash, updated_at)
            VALUES ($1, $2, now())
            ON CONFLICT (tenant_id) DO UPDATE SET
                admin_api_key_hash = EXCLUDED.admin_api_key_hash,
                updated_at = now()
            """,
            tenant_id,
            hash_key(api_key),
        )
    return {"tenant_id": tenant_id, "admin_api_key": api_key}


@app.get(
    "/admin/platform/tenants",
    dependencies=[
        Depends(require_platform_token),
        Depends(platform_rate_limited(DEFAULT_LIMIT, budget="platform-read")),
    ],
)
async def list_platform_tenants():
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT slug, name, status, plan, created_at
            FROM public.platform_list_tenants()
            """
        )
    return {"items": [dict(row) for row in rows]}


@app.post(
    "/admin/platform/tenants",
    dependencies=[
        Depends(require_platform_token),
        Depends(platform_rate_limited(PROVISION_LIMIT, budget="platform-write")),
    ],
)
async def upsert_platform_tenant(request: TenantRegistryRequest):
    async with platform_connection() as conn:
        await conn.execute(
            "SELECT public.platform_upsert_tenant($1, $2, $3, $4)",
            request.slug,
            request.name,
            request.status,
            request.plan,
        )
    return {"slug": request.slug, "name": request.name, "status": request.status, "plan": request.plan}


@app.get(
    "/admin/platform/phone-numbers",
    dependencies=[
        Depends(require_platform_token),
        Depends(platform_rate_limited(DEFAULT_LIMIT, budget="platform-read")),
    ],
)
async def list_platform_phone_numbers():
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT phone_number, tenant_id, created_at
            FROM public.platform_list_tenant_phone_numbers()
            """
        )
    return {"items": [dict(row) for row in rows]}


@app.put(
    "/admin/platform/phone-numbers",
    dependencies=[
        Depends(require_platform_token),
        Depends(platform_rate_limited(PROVISION_LIMIT, budget="platform-write")),
    ],
)
async def set_platform_phone_number(request: TenantPhoneNumberRequest):
    async with platform_connection() as conn:
        try:
            await conn.execute(
                "SELECT public.platform_set_tenant_phone_number($1, $2)",
                request.phone_number,
                request.tenant_id,
            )
        except asyncpg.ForeignKeyViolationError as exc:
            raise HTTPException(status_code=404, detail="Tenant not found") from exc
    return {"phone_number": request.phone_number, "tenant_id": request.tenant_id}


@app.delete(
    "/admin/platform/phone-numbers",
    dependencies=[
        Depends(require_platform_token),
        Depends(platform_rate_limited(PROVISION_LIMIT, budget="platform-write")),
    ],
)
async def remove_platform_phone_number(request: TenantPhoneNumberRemovalRequest):
    async with platform_connection() as conn:
        removed = await conn.fetchval(
            "SELECT public.platform_remove_tenant_phone_number($1)",
            request.phone_number,
        )
    if not removed:
        raise HTTPException(status_code=404, detail="Phone number mapping not found")
    return {"phone_number": request.phone_number, "removed": True}


@app.post(
    "/admin/tenants/{tenant_id}/listings",
    dependencies=[Depends(require_owner_or_machine), Depends(rate_limited())],
)
async def upload_listings(
    tenant_id: str,
    request: ListingsUploadRequest,
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    if not request.listings:
        raise HTTPException(status_code=400, detail="listings must not be empty")

    inserted_ids = []
    async with tenant_connection(tenant_id) as conn:
        for listing in request.listings:
            if listing.project_id is not None:
                project_exists = await conn.fetchval(
                    "SELECT EXISTS(SELECT 1 FROM projects WHERE tenant_id = $1 AND id = $2)",
                    tenant_id,
                    listing.project_id,
                )
                if not project_exists:
                    raise HTTPException(status_code=404, detail="Project not found")
            row_id = await conn.fetchval(
                """
                INSERT INTO properties
                    (tenant_id, project_id, address, city, state, property_type, status,
                     beds, baths, sqft, price, hoa_fee, listing_agent, amenities,
                     completion_status, advertising_permit)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14::jsonb, $15, $16)
                RETURNING id
                """,
                tenant_id,
                listing.project_id,
                listing.address,
                listing.city,
                listing.state,
                listing.property_type,
                listing.status,
                listing.beds,
                listing.baths,
                listing.sqft,
                listing.price,
                listing.hoa_fee,
                listing.listing_agent,
                json.dumps(listing.amenities),
                listing.completion_status,
                listing.advertising_permit,
            )
            inserted_ids.append(row_id)
        await write_audit(
            conn, tenant_id, "listing.bulk_uploaded", principal.user_id,
            "property", metadata={"count": len(inserted_ids)},
        )

    return {"inserted": len(inserted_ids), "ids": inserted_ids}


@app.post(
    "/admin/tenants/{tenant_id}/listings/upload-csv",
    dependencies=[Depends(require_owner_or_machine), Depends(rate_limited())],
)
async def upload_listings_csv(
    tenant_id: str,
    file: UploadFile = File(...),
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    contents = await file.read(5 * 1024 * 1024 + 1)
    if len(contents) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="CSV exceeds the 5 MiB limit")
    try:
        text = contents.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=422, detail="CSV must be UTF-8 encoded") from exc

    reader = csv.DictReader(io.StringIO(text, newline=""))
    required = {"address", "city", "state", "property_type", "price"}
    allowed = set(ListingUpload.model_fields)
    headers = set(reader.fieldnames or [])
    if (
        not required.issubset(headers)
        or not headers.issubset(allowed)
        or len(headers) != len(reader.fieldnames or [])
    ):
        raise HTTPException(
            status_code=422,
            detail={
                "message": "CSV headers are missing required fields or contain unsupported fields",
                "required": sorted(required),
                "supported": sorted(allowed),
            },
        )
    listings = []
    for row_number, row in enumerate(reader, start=2):
        if None in row:
            raise HTTPException(status_code=422, detail=f"CSV row {row_number} has extra values")
        normalized = {
            key: (value.strip() if value is not None else None)
            for key, value in row.items()
        }
        if normalized.get("amenities") is not None:
            normalized["amenities"] = [
                amenity.strip()
                for amenity in normalized["amenities"].split("|")
                if amenity.strip()
            ]
        for key in ("beds", "baths", "sqft", "hoa_fee", "listing_agent", "project_id", "advertising_permit"):
            if normalized.get(key) == "":
                normalized[key] = None
        if normalized.get("completion_status") == "":
            normalized.pop("completion_status")  # blank cell: the 'ready' default
        try:
            listings.append(ListingUpload.model_validate(normalized))
        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail={"row": row_number, "errors": scrub_validation_errors(exc.errors())},
            ) from exc
        if len(listings) > 500:
            raise HTTPException(status_code=413, detail="CSV may contain at most 500 listings")
    if not listings:
        raise HTTPException(status_code=400, detail="CSV contains no listings")

    inserted_ids = []
    async with tenant_connection(tenant_id) as conn:
        for listing in listings:
            if listing.project_id is not None:
                project_exists = await conn.fetchval(
                    "SELECT EXISTS(SELECT 1 FROM projects WHERE tenant_id = $1 AND id = $2)",
                    tenant_id,
                    listing.project_id,
                )
                if not project_exists:
                    raise HTTPException(status_code=404, detail="Project not found")
            row_id = await conn.fetchval(
                """
                INSERT INTO properties
                    (tenant_id, project_id, address, city, state, property_type, status,
                     beds, baths, sqft, price, hoa_fee, listing_agent, amenities,
                     completion_status, advertising_permit)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14::jsonb, $15, $16)
                RETURNING id
                """,
                tenant_id, listing.project_id, listing.address, listing.city,
                listing.state, listing.property_type, listing.status,
                listing.beds, listing.baths, listing.sqft, listing.price,
                listing.hoa_fee, listing.listing_agent, json.dumps(listing.amenities),
                listing.completion_status, listing.advertising_permit,
            )
            inserted_ids.append(row_id)
        await write_audit(
            conn, tenant_id, "listing.csv_uploaded", principal.user_id, "property",
            metadata={"count": len(inserted_ids), "filename": file.filename},
        )
    return {"inserted": len(inserted_ids), "ids": inserted_ids}


@app.patch(
    "/admin/tenants/{tenant_id}/leads/{lead_id}",
    dependencies=[Depends(require_tenant_auth), Depends(rate_limited())],
)
async def update_lead(
    tenant_id: str,
    lead_id: int,
    request: LeadUpdateRequest,
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    updates = request.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=400, detail="At least one lead field must be provided")
    if updates.get("notes"):
        # PV-PRIV-02: staff notes are masked like call transcripts.
        updates["notes"] = mask_text(updates["notes"])
    columns = list(updates)
    assignments = ", ".join(f"{column} = ${index + 3}" for index, column in enumerate(columns))
    values = [tenant_id, lead_id, *(updates[column] for column in columns)]
    async with tenant_connection(tenant_id) as conn:
        row = await conn.fetchrow(
            f"""
            UPDATE leads SET {assignments}, updated_at = now()
            WHERE tenant_id = $1 AND id = $2
            RETURNING id, status, notes, updated_at
            """,
            *values,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Lead not found")
        await write_audit(
            conn, tenant_id, "lead.updated", principal.user_id, "lead", lead_id,
            {"fields": columns},
        )
    return dict(row)


@app.patch(
    "/admin/tenants/{tenant_id}/appointments/{appointment_id}",
    dependencies=[Depends(require_tenant_auth), Depends(rate_limited())],
)
async def update_appointment(
    tenant_id: str,
    appointment_id: int,
    request: AppointmentUpdateRequest,
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    updates = request.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(
            status_code=400,
            detail="Provide scheduled_at to reschedule or status=cancelled to cancel",
        )
    scheduled_at = updates.get("scheduled_at")
    if scheduled_at is not None:
        if scheduled_at.tzinfo is None or scheduled_at.utcoffset() is None:
            raise HTTPException(status_code=422, detail="scheduled_at must include a timezone")
        if scheduled_at <= datetime.now(timezone.utc):
            raise HTTPException(status_code=422, detail="scheduled_at must be in the future")
    columns = list(updates)
    assignments = ", ".join(f"{column} = ${index + 3}" for index, column in enumerate(columns))
    values = [tenant_id, appointment_id, *(updates[column] for column in columns)]
    async with tenant_connection(tenant_id) as conn:
        current = await conn.fetchrow(
            "SELECT status FROM appointments WHERE tenant_id = $1 AND id = $2",
            tenant_id,
            appointment_id,
        )
        if current is None:
            raise HTTPException(status_code=404, detail="Appointment not found")
        if current["status"] in {"cancelled", "completed"}:
            raise HTTPException(status_code=409, detail="Appointment can no longer be changed")
        row = await conn.fetchrow(
            f"""
            UPDATE appointments SET {assignments}
            WHERE tenant_id = $1 AND id = $2
            RETURNING id, status, scheduled_at
            """,
            *values,
        )
        await write_audit(
            conn, tenant_id, "appointment.updated", principal.user_id, "appointment",
            appointment_id, {"fields": columns},
        )
    return dict(row)


@app.patch(
    "/admin/tenants/{tenant_id}/properties/{property_id}",
    dependencies=[Depends(require_owner_or_machine), Depends(rate_limited())],
)
async def update_listing(
    tenant_id: str,
    property_id: int,
    request: ListingUpdateRequest,
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    updates = request.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=400, detail="At least one listing field must be provided")
    non_nullable = {"address", "city", "state", "property_type", "status", "price", "amenities", "completion_status"}
    if any(field in updates and updates[field] is None for field in non_nullable):
        raise HTTPException(status_code=422, detail="Required listing fields cannot be cleared")
    if "project_id" in updates and updates["project_id"] is not None:
        async with tenant_connection(tenant_id) as conn:
            exists = await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM projects WHERE tenant_id = $1 AND id = $2)",
                tenant_id,
                updates["project_id"],
            )
        if not exists:
            raise HTTPException(status_code=404, detail="Project not found")
    if "amenities" in updates and updates["amenities"] is not None:
        updates["amenities"] = json.dumps(updates["amenities"])
    columns = list(updates)
    assignments = ", ".join(
        f"{column} = ${index + 3}" + ("::jsonb" if column == "amenities" else "")
        for index, column in enumerate(columns)
    )
    values = [tenant_id, property_id, *(updates[column] for column in columns)]
    async with tenant_connection(tenant_id) as conn:
        row = await conn.fetchrow(
            f"""
            UPDATE properties SET {assignments}, updated_at = now()
            WHERE tenant_id = $1 AND id = $2
            RETURNING id, address, city, state, property_type, status, beds, baths,
                      sqft, price, hoa_fee, listing_agent, amenities, project_id,
                      completion_status, advertising_permit, updated_at
            """,
            *values,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Listing not found")
        await write_audit(
            conn, tenant_id, "listing.updated", principal.user_id, "property",
            property_id, {"fields": columns},
        )
    return _row_to_dict(row)


@app.delete(
    "/admin/tenants/{tenant_id}/properties/{property_id}",
    dependencies=[Depends(require_owner_or_machine), Depends(rate_limited())],
)
async def delete_listing(
    tenant_id: str,
    property_id: int,
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    async with tenant_connection(tenant_id) as conn:
        deleted = await conn.fetchval(
            "DELETE FROM properties WHERE tenant_id = $1 AND id = $2 RETURNING id",
            tenant_id,
            property_id,
        )
        if deleted is None:
            raise HTTPException(status_code=404, detail="Listing not found")
        await write_audit(
            conn, tenant_id, "listing.deleted", principal.user_id, "property", property_id
        )
    return {"id": deleted, "deleted": True}


@app.get(
    "/admin/tenants/{tenant_id}/projects",
    dependencies=[Depends(require_tenant_auth), Depends(rate_limited(DASHBOARD_LIMIT, budget="dashboard"))],
)
async def list_projects(tenant_id: str):
    async with tenant_connection(tenant_id) as conn:
        rows = await conn.fetch(
            f"SELECT {PROJECT_COLUMNS} FROM projects WHERE tenant_id = $1 ORDER BY name, id",
            tenant_id,
        )
        counts = await conn.fetch(
            """
            SELECT project_id, count(*) AS listings
            FROM properties WHERE tenant_id = $1 AND project_id IS NOT NULL
            GROUP BY project_id
            """,
            tenant_id,
        )
    listings = {row["project_id"]: row["listings"] for row in counts}
    items = []
    for row in rows:
        item = _row_to_dict(row)
        item["listing_count"] = listings.get(row["id"], 0)
        items.append(item)
    return {"items": items, "total": len(items)}


def _project_values(updates: dict) -> dict:
    """Pydantic models -> what asyncpg binds: the plan as JSON text."""
    if updates.get("payment_plan") is not None:
        updates["payment_plan"] = json.dumps(
            [step if isinstance(step, dict) else step.model_dump() for step in updates["payment_plan"]]
        )
    return updates


@app.post(
    "/admin/tenants/{tenant_id}/projects",
    status_code=201,
    dependencies=[Depends(require_owner_or_machine), Depends(rate_limited())],
)
async def create_project(
    tenant_id: str,
    request: ProjectRequest,
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    values = _project_values(request.model_dump())
    columns = list(values)
    placeholders = ", ".join(
        f"${index + 2}" + ("::jsonb" if column == "payment_plan" else "")
        for index, column in enumerate(columns)
    )
    async with tenant_connection(tenant_id) as conn:
        row = await conn.fetchrow(
            f"""
            INSERT INTO projects (tenant_id, {', '.join(columns)})
            VALUES ($1, {placeholders})
            RETURNING {PROJECT_COLUMNS}
            """,
            tenant_id,
            *(values[column] for column in columns),
        )
        await write_audit(conn, tenant_id, "project.created", principal.user_id, "project", row["id"])
    return _row_to_dict(row)


@app.patch(
    "/admin/tenants/{tenant_id}/projects/{project_id}",
    dependencies=[Depends(require_owner_or_machine), Depends(rate_limited())],
)
async def update_project(
    tenant_id: str,
    project_id: int,
    request: ProjectUpdateRequest,
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    updates = request.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=400, detail="At least one project field must be provided")
    if any(updates.get(field) is None for field in ("name", "city", "state") if field in updates):
        raise HTTPException(status_code=422, detail="Required project fields cannot be cleared")
    if "payment_plan" in updates and updates["payment_plan"] is None:
        updates["payment_plan"] = []  # NOT NULL column: clearing means "no plan entered"
    updates = _project_values(updates)
    columns = list(updates)
    assignments = ", ".join(
        f"{column} = ${index + 3}" + ("::jsonb" if column == "payment_plan" else "")
        for index, column in enumerate(columns)
    )
    async with tenant_connection(tenant_id) as conn:
        row = await conn.fetchrow(
            f"""
            UPDATE projects SET {assignments}, updated_at = now()
            WHERE tenant_id = $1 AND id = $2
            RETURNING {PROJECT_COLUMNS}
            """,
            tenant_id,
            project_id,
            *(updates[column] for column in columns),
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Project not found")
        await write_audit(
            conn, tenant_id, "project.updated", principal.user_id, "project", project_id, {"fields": columns}
        )
    return _row_to_dict(row)


@app.delete(
    "/admin/tenants/{tenant_id}/projects/{project_id}",
    dependencies=[Depends(require_owner_or_machine), Depends(rate_limited())],
)
async def delete_project(
    tenant_id: str,
    project_id: int,
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    """Refused while listings still point at the project. The foreign key
    would quietly null their project_id (ON DELETE SET NULL), leaving
    off-plan units with no handover date or payment plan for the agent to
    quote -- and knowledge-base chunks attached to the project would be
    deleted outright (ON DELETE CASCADE)."""
    async with tenant_connection(tenant_id) as conn:
        in_use = await conn.fetchval(
            "SELECT count(*) FROM properties WHERE tenant_id = $1 AND project_id = $2",
            tenant_id,
            project_id,
        )
        if in_use:
            raise HTTPException(
                status_code=409,
                detail=f"{in_use} listing(s) still belong to this project; move or delete them first",
            )
        deleted = await conn.fetchval(
            "DELETE FROM projects WHERE tenant_id = $1 AND id = $2 RETURNING id",
            tenant_id,
            project_id,
        )
        if deleted is None:
            raise HTTPException(status_code=404, detail="Project not found")
        await write_audit(conn, tenant_id, "project.deleted", principal.user_id, "project", project_id)
    return {"id": deleted, "deleted": True}


@app.post(
    "/admin/tenants/{tenant_id}/knowledge-base/documents",
    dependencies=[Depends(require_owner_or_machine), Depends(rate_limited())],
)
async def upload_knowledge_document(
    tenant_id: str,
    file: UploadFile = File(...),
    source_type: Literal["faq", "policy", "brochure", "transcript", "other"] = Form("other"),
    project_id: int | None = Form(default=None),
    property_id: int | None = Form(default=None),
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    chunks = await ingest_document(
        tenant_id, file, source_type, project_id, property_id
    )
    async with tenant_connection(tenant_id) as conn:
        await write_audit(
            conn, tenant_id, "knowledge_base.document_uploaded", principal.user_id,
            "knowledge_base_document", file.filename,
            {"source_type": source_type, "chunk_count": chunks},
        )
    return {"filename": file.filename, "chunks_created": chunks}


# --- Localities: the agent's local colour (017) ------------------------------
#
# Writable by the agency, unlike the seeded knowledge corpus, because
# this is the one place the agent speaks *unsourced-sounding* sentences
# about a place -- "Dell's headquarters is there". An agency opening in
# a new market must be able to add a note without a deploy, or the
# agent simply says nothing local there, forever.
#
# The steering-language guard is imported from db/ingestion rather than
# restated here, the same reuse s29 protects for chunking: a guard that
# exists in the seed script and not on the endpoint the agency actually
# uses is a guard that does not exist.


class LocalityIn(BaseModel):
    state: str | None = None
    notes: str


@app.get(
    "/admin/tenants/{tenant_id}/localities",
    dependencies=[Depends(require_tenant_auth), Depends(rate_limited(DASHBOARD_LIMIT, budget="dashboard"))],
)
async def list_localities(tenant_id: str):
    async with tenant_connection(tenant_id) as conn:
        rows = await conn.fetch(
            "SELECT * FROM localities WHERE tenant_id = $1 ORDER BY city", tenant_id
        )
    return {"items": [_row_to_dict(r) for r in rows]}


@app.put(
    "/admin/tenants/{tenant_id}/localities/{city}",
    dependencies=[Depends(require_owner_or_machine), Depends(rate_limited())],
)
async def upsert_locality(
    tenant_id: str,
    city: str,
    body: LocalityIn,
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    try:
        validate_locality_note(city, body.notes)
    except Exception as exc:
        # 422 with the offending terms named. A bare "invalid" would
        # leave the agency guessing at which word it was, and the
        # reason this is refused at all is not obvious from outside.
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    async with tenant_connection(tenant_id) as conn:
        await conn.execute(
            """
            INSERT INTO localities (tenant_id, city, state, notes)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (tenant_id, lower(city), coalesce(state, ''))
            DO UPDATE SET notes = EXCLUDED.notes, updated_at = now()
            """,
            tenant_id,
            city,
            body.state,
            body.notes,
        )
        await write_audit(
            conn, tenant_id, "locality.updated", principal.user_id,
            "locality", city, {"state": body.state},
        )
    return {"city": city, "state": body.state, "notes": body.notes}


@app.delete(
    "/admin/tenants/{tenant_id}/localities/{city}",
    dependencies=[Depends(require_owner_or_machine), Depends(rate_limited())],
)
async def delete_locality(
    tenant_id: str,
    city: str,
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    async with tenant_connection(tenant_id) as conn:
        deleted = await conn.execute(
            "DELETE FROM localities WHERE tenant_id = $1 AND lower(city) = lower($2)",
            tenant_id,
            city,
        )
        if deleted.endswith(" 0"):
            raise HTTPException(status_code=404, detail="Locality not found")
        await write_audit(
            conn, tenant_id, "locality.deleted", principal.user_id, "locality", city, {},
        )
    return {"deleted": city}


@app.put(
    "/admin/tenants/{tenant_id}/branding",
    dependencies=[Depends(require_owner_or_machine), Depends(rate_limited())],
)
async def set_branding(
    tenant_id: str,
    request: BrandingRequest,
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    """docs/AGENCY_ONBOARDING.md Stage 2b -- per-tenant agency name,
    looked up by services/orchestrator/tenant_branding.py at call start.
    Same upsert shape as set_calendar_credentials below, same table."""
    async with tenant_connection(tenant_id) as conn:
        await conn.execute(
            """
            INSERT INTO tenant_settings (tenant_id, agency_name, updated_at)
            VALUES ($1, $2, now())
            ON CONFLICT (tenant_id) DO UPDATE SET
                agency_name = EXCLUDED.agency_name,
                updated_at = now()
            """,
            tenant_id,
            request.agency_name,
        )
        await write_audit(
            conn, tenant_id, "branding.updated", principal.user_id,
            "tenant_settings", tenant_id,
        )
    return {"status": "ok"}


@app.get(
    "/admin/tenants/{tenant_id}/branding",
    dependencies=[Depends(require_tenant_auth), Depends(rate_limited())],
)
async def get_branding(tenant_id: str):
    async with tenant_connection(tenant_id) as conn:
        row = await conn.fetchrow("SELECT agency_name FROM tenant_settings WHERE tenant_id = $1", tenant_id)
    return {"agency_name": row["agency_name"] if row else None}


OPERATIONAL_SETTING_COLUMNS = (
    "broker_transfer_number",
    "sms_sender_number",
    "whatsapp_sender_number",
    "time_zone",
    "business_hours_start_hour",
    "business_hours_end_hour",
    "booking_hours",
    "booking_buffer_minutes",
    "booking_min_notice_minutes",
    "voice_name",
    "greeting",
    "call_language",
    "brokerage_licence_number",
    "follow_up_channel",
    "whatsapp_templates",
    "market",
)


@app.get(
    "/admin/tenants/{tenant_id}/settings",
    dependencies=[Depends(require_tenant_auth), Depends(rate_limited())],
)
async def get_tenant_operational_settings(tenant_id: str):
    async with tenant_connection(tenant_id) as conn:
        row = await conn.fetchrow(
            f"SELECT {', '.join(OPERATIONAL_SETTING_COLUMNS)} FROM tenant_settings WHERE tenant_id = $1",
            tenant_id,
        )
    settings = {
        column: row[column] if row else None
        for column in OPERATIONAL_SETTING_COLUMNS
    }
    if row is None:
        # the column defaults
        settings.update(call_language="en", market="US", follow_up_channel="sms", whatsapp_templates={})
    # asyncpg hands JSONB back as a str. Returning it raw would make this
    # endpoint emit a JSON-encoded string where the PUT accepts an object,
    # so a client could not round-trip its own settings.
    if isinstance(settings.get("whatsapp_templates"), str):
        settings["whatsapp_templates"] = json.loads(settings["whatsapp_templates"])
    if isinstance(settings.get("booking_hours"), str):
        try:
            settings["booking_hours"] = json.loads(settings["booking_hours"])
        except ValueError:
            settings["booking_hours"] = None
    return settings


@app.put(
    "/admin/tenants/{tenant_id}/settings",
    dependencies=[Depends(require_owner_or_machine), Depends(rate_limited())],
)
async def set_tenant_operational_settings(
    tenant_id: str,
    request: TenantOperationalSettingsRequest,
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    updates = request.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=400, detail="At least one setting must be provided")
    if any(column not in OPERATIONAL_SETTING_COLUMNS for column in updates):
        raise HTTPException(status_code=400, detail="Unsupported setting")

    time_zone = updates.get("time_zone")
    if time_zone is not None:
        try:
            ZoneInfo(time_zone)
        except ZoneInfoNotFoundError as exc:
            raise HTTPException(status_code=422, detail="time_zone must be a valid IANA time zone") from exc

    async with tenant_connection(tenant_id) as conn:
        # A transfer target that is itself an inbound DID sends the caller
        # back into the agent instead of to a human: human_transfer.py passes
        # this straight to transfer_to=. That is easy to do by accident once
        # an agent forwards their own number to us, since the number they
        # think of as "their line" is then one of ours. Checked against every
        # active tenant's DIDs, not just this tenant's -- any of them loops.
        broker_transfer_number = updates.get("broker_transfer_number")
        if broker_transfer_number is not None:
            loops_into_tenant = await conn.fetchval(
                "SELECT public.platform_resolve_tenant_by_phone($1)", broker_transfer_number
            )
            if loops_into_tenant is not None:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "broker_transfer_number is an inbound agent number, so transfers to it "
                        "would loop back into the AI. Use a different line for human handoff."
                    ),
                )

        current_hours = await conn.fetchrow(
            """
            SELECT business_hours_start_hour, business_hours_end_hour
            FROM tenant_settings
            WHERE tenant_id = $1
            """,
            tenant_id,
        )
        start_hour = updates.get(
            "business_hours_start_hour",
            current_hours["business_hours_start_hour"] if current_hours else None,
        )
        end_hour = updates.get(
            "business_hours_end_hour",
            current_hours["business_hours_end_hour"] if current_hours else None,
        )
        if (start_hour is None) != (end_hour is None) or (
            start_hour is not None and end_hour is not None and start_hour >= end_hour
        ):
            raise HTTPException(
                status_code=422,
                detail="Business hours must be set or cleared as a valid start/end pair",
            )

        # asyncpg registers no dict -> jsonb codec by default, so binding a
        # dict to this column raises DataError. Serialize before binding;
        # an explicit null stays null so a tenant can clear the schedule
        # and fall back to the flat business-hours pair.
        if updates.get("booking_hours") is not None:
            updates["booking_hours"] = json.dumps(updates["booking_hours"])
        if "whatsapp_templates" in updates:
            updates["whatsapp_templates"] = json.dumps(updates["whatsapp_templates"])

        columns = list(updates)
        values = [tenant_id, *(updates[column] for column in columns)]
        insert_columns = ", ".join(("tenant_id", *columns))
        placeholders = ", ".join(f"${index}" for index in range(1, len(values) + 1))
        assignments = ", ".join(f"{column} = EXCLUDED.{column}" for column in columns)
        await conn.execute(
            f"""
            INSERT INTO tenant_settings ({insert_columns}, updated_at)
            VALUES ({placeholders}, now())
            ON CONFLICT (tenant_id) DO UPDATE SET
                {assignments},
                updated_at = now()
            """,
            *values,
        )
        await write_audit(
            conn, tenant_id, "tenant_settings.updated", principal.user_id,
            "tenant_settings", tenant_id, {"fields": columns},
        )
    return {"status": "ok"}


@app.get(
    "/admin/tenants/{tenant_id}/usage/monthly",
    dependencies=[
        Depends(require_tenant_auth),
        Depends(rate_limited(DASHBOARD_LIMIT, budget="dashboard")),
    ],
)
async def get_monthly_usage(tenant_id: str):
    async with tenant_connection(tenant_id) as conn:
        rows = await conn.fetch(
            """
            SELECT month, event_type, event_count, units
            FROM monthly_usage
            WHERE tenant_id = $1
            ORDER BY month, event_type
            """,
            tenant_id,
        )
    return {"items": [dict(row) for row in rows]}


@app.put(
    "/admin/tenants/{tenant_id}/calendar-credentials",
    dependencies=[Depends(require_owner_or_machine), Depends(rate_limited())],
)
async def set_calendar_credentials(
    tenant_id: str,
    request: CalendarCredentialsRequest,
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    encrypted = encrypt(json.dumps(request.credentials))
    async with tenant_connection(tenant_id) as conn:
        await conn.execute(
            """
            INSERT INTO tenant_settings (tenant_id, calendar_provider, encrypted_calendar_credentials, updated_at)
            VALUES ($1, $2, $3, now())
            ON CONFLICT (tenant_id) DO UPDATE SET
                calendar_provider = EXCLUDED.calendar_provider,
                encrypted_calendar_credentials = EXCLUDED.encrypted_calendar_credentials,
                updated_at = now()
            """,
            tenant_id,
            request.provider,
            encrypted,
        )
        await write_audit(
            conn, tenant_id, "calendar.credentials_updated", principal.user_id,
            "tenant_settings", tenant_id, {"provider": request.provider},
        )
    return {"status": "ok"}


@app.get(
    "/admin/tenants/{tenant_id}/calendar-credentials",
    dependencies=[Depends(require_machine_api_key), Depends(rate_limited())],
)
async def get_calendar_credentials(tenant_id: str):
    async with tenant_connection(tenant_id) as conn:
        row = await conn.fetchrow(
            "SELECT calendar_provider, encrypted_calendar_credentials FROM tenant_settings WHERE tenant_id = $1",
            tenant_id,
        )
    if row is None or row["encrypted_calendar_credentials"] is None:
        return {"provider": None, "credentials": None}
    return {
        "provider": row["calendar_provider"],
        "credentials": json.loads(decrypt(row["encrypted_calendar_credentials"])),
    }


@app.get(
    "/admin/tenants/{tenant_id}/properties",
    dependencies=[Depends(require_tenant_auth), Depends(rate_limited(DASHBOARD_LIMIT, budget="dashboard"))],
)
async def list_properties(
    tenant_id: str,
    status: str | None = None,
    property_type: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    conditions = ["tenant_id = $1"]
    params: list = [tenant_id]
    if status:
        params.append(status)
        conditions.append(f"status = ${len(params)}")
    if property_type:
        params.append(property_type)
        conditions.append(f"property_type = ${len(params)}")
    params.extend([limit, offset])
    query = f"""
        SELECT id, address, city, state, property_type, status, beds, baths,
               sqft, price, hoa_fee, listing_agent, amenities, project_id,
               completion_status, advertising_permit, created_at
        FROM properties
        WHERE {' AND '.join(conditions)}
        ORDER BY created_at DESC
        LIMIT ${len(params) - 1} OFFSET ${len(params)}
    """
    async with tenant_connection(tenant_id) as conn:
        rows = await conn.fetch(query, *params)
        count = await conn.fetchval(
            f"SELECT count(*) FROM properties WHERE {' AND '.join(conditions)}",
            *params[:-2],
        )
    return {"items": [_row_to_dict(r) for r in rows], "total": count}


@app.get(
    "/admin/tenants/{tenant_id}/leads",
    dependencies=[Depends(require_tenant_auth), Depends(rate_limited(DASHBOARD_LIMIT, budget="dashboard"))],
)
async def list_leads(
    tenant_id: str,
    priority: str | None = None,
    status: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    conditions = ["l.tenant_id = $1"]
    params: list = [tenant_id]
    if priority:
        params.append(priority)
        conditions.append(f"l.priority = ${len(params)}")
    if status:
        params.append(status)
        conditions.append(f"l.status = ${len(params)}")
    params.extend([limit, offset])
    query = f"""
        SELECT l.id, l.contact_id, c.full_name, c.phone_number, c.email, l.notes,
               l.intent, l.budget_min, l.budget_max, l.timeline,
               l.decision_maker, l.priority, l.status, l.property_id,
               l.created_at, l.updated_at
        FROM leads l
        JOIN contacts c ON c.id = l.contact_id AND c.tenant_id = l.tenant_id
        WHERE {' AND '.join(conditions)}
        ORDER BY l.updated_at DESC
        LIMIT ${len(params) - 1} OFFSET ${len(params)}
    """
    async with tenant_connection(tenant_id) as conn:
        rows = await conn.fetch(query, *params)
        count = await conn.fetchval(
            f"SELECT count(*) FROM leads l WHERE {' AND '.join(conditions[:1] + conditions[1:])}",
            *params[:-2],
        )
    return {"items": [_row_to_dict(r) for r in rows], "total": count}


@app.get(
    "/admin/tenants/{tenant_id}/appointments",
    dependencies=[Depends(require_tenant_auth), Depends(rate_limited(DASHBOARD_LIMIT, budget="dashboard"))],
)
async def list_appointments(
    tenant_id: str,
    status: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    conditions = ["a.tenant_id = $1"]
    params: list = [tenant_id]
    if status:
        params.append(status)
        conditions.append(f"a.status = ${len(params)}")
    params.extend([limit, offset])
    query = f"""
        SELECT a.id, a.lead_id, a.property_id, a.scheduled_at, a.status,
               a.agent_name, a.confirmation_sms_sent_at, a.created_at,
               c.full_name AS lead_name,
               p.address AS property_address
        FROM appointments a
        JOIN leads l ON l.id = a.lead_id AND l.tenant_id = a.tenant_id
        JOIN contacts c ON c.id = l.contact_id AND c.tenant_id = a.tenant_id
        LEFT JOIN properties p ON p.id = a.property_id AND p.tenant_id = a.tenant_id
        WHERE {' AND '.join(conditions)}
        ORDER BY a.scheduled_at DESC
        LIMIT ${len(params) - 1} OFFSET ${len(params)}
    """
    async with tenant_connection(tenant_id) as conn:
        rows = await conn.fetch(query, *params)
        count = await conn.fetchval(
            f"SELECT count(*) FROM appointments a WHERE {' AND '.join(conditions)}",
            *params[:-2],
        )
    return {"items": [_row_to_dict(r) for r in rows], "total": count}


@app.get(
    "/admin/tenants/{tenant_id}/calls",
    dependencies=[Depends(require_tenant_auth), Depends(rate_limited(DASHBOARD_LIMIT, budget="dashboard"))],
)
async def list_calls(
    tenant_id: str,
    outcome: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    conditions = ["i.tenant_id = $1"]
    params: list = [tenant_id]
    if outcome:
        params.append(outcome)
        conditions.append(f"ca.outcome = ${len(params)}")
    params.extend([limit, offset])
    query = f"""
        SELECT i.id, i.call_id, i.channel, i.duration_seconds, i.outcome,
               i.created_at,
               c.full_name AS caller_name, c.phone_number AS caller_phone,
               ca.total_turns, ca.tools_used, ca.outcome AS analytics_outcome,
               ca.barge_in_count
        FROM interactions i
        LEFT JOIN contacts c ON c.id = i.contact_id AND c.tenant_id = i.tenant_id
        LEFT JOIN call_analytics ca ON ca.call_id = i.call_id AND ca.tenant_id = i.tenant_id
        WHERE {' AND '.join(conditions)}
        ORDER BY i.created_at DESC
        LIMIT ${len(params) - 1} OFFSET ${len(params)}
    """
    async with tenant_connection(tenant_id) as conn:
        rows = await conn.fetch(query, *params)
        count = await conn.fetchval(
            f"""SELECT count(*) FROM interactions i
                LEFT JOIN call_analytics ca ON ca.call_id = i.call_id AND ca.tenant_id = i.tenant_id
                WHERE {' AND '.join(conditions)}""",
            *params[:-2],
        )
    return {"items": [_row_to_dict(r) for r in rows], "total": count}


@app.get(
    "/admin/tenants/{tenant_id}/calls/{call_id}",
    dependencies=[Depends(require_tenant_auth), Depends(rate_limited(DASHBOARD_LIMIT, budget="dashboard"))],
)
async def get_call_detail(tenant_id: str, call_id: str):
    async with tenant_connection(tenant_id) as conn:
        interaction = await conn.fetchrow(
            """SELECT i.*, c.full_name AS caller_name, c.phone_number AS caller_phone
               FROM interactions i
               LEFT JOIN contacts c ON c.id = i.contact_id AND c.tenant_id = i.tenant_id
               WHERE i.call_id = $1""",
            call_id,
        )
        if not interaction:
            raise HTTPException(status_code=404, detail="Call not found")

        turns = await conn.fetch(
            "SELECT * FROM conversation_turns WHERE call_id = $1 ORDER BY turn_index",
            call_id,
        )
        tools = await conn.fetch(
            "SELECT * FROM tool_invocations WHERE call_id = $1 ORDER BY created_at",
            call_id,
        )
        analytics = await conn.fetchrow(
            "SELECT * FROM call_analytics WHERE call_id = $1", call_id,
        )
        # Fair Housing matches for this call (016). Returned even when
        # empty: "no compliance events on this call" is itself the thing
        # a broker wants to be able to see, and an absent key reads as
        # "not checked" rather than "nothing found".
        compliance = await conn.fetch(
            "SELECT * FROM compliance_events WHERE call_id = $1 ORDER BY id",
            call_id,
        )
    return {
        "interaction": _row_to_dict(interaction),
        "turns": [_row_to_dict(t) for t in turns],
        "tool_invocations": [_row_to_dict(t) for t in tools],
        "analytics": _row_to_dict(analytics) if analytics else None,
        "compliance_events": [_row_to_dict(e) for e in compliance],
    }


TENANT_EXPORT_QUERIES = {
    "tenant": """
        SELECT slug, name, status, plan, created_at
        FROM public.platform_list_tenants()
        WHERE slug = $1
    """,
    "phone_numbers": """
        SELECT phone_number, tenant_id, created_at
        FROM public.platform_list_tenant_phone_numbers()
        WHERE tenant_id = $1
    """,
    "projects": """
        SELECT id, tenant_id, name, developer, city, state, description,
               dld_project_number, construction_status, escrow_account_registered, completion_percent,
               completion_as_of, expected_handover, payment_plan, advertising_permit,
               created_at, updated_at
        FROM projects WHERE tenant_id = $1 ORDER BY id
    """,
    "properties": """
        SELECT id, tenant_id, project_id, address, city, state, zip_code,
               property_type, status, beds, baths, sqft, price, hoa_fee,
               listing_agent, amenities, floor_plan_url, completion_status,
               advertising_permit, created_at, updated_at
        FROM properties WHERE tenant_id = $1 ORDER BY id
    """,
    "knowledge_base_chunks": """
        SELECT id, tenant_id, project_id, property_id, source_type,
               source_name, content, created_at
        FROM knowledge_base_chunks WHERE tenant_id = $1 ORDER BY id
    """,
    "contacts": """
        SELECT id, tenant_id, full_name, phone_number, email, created_at
        FROM contacts WHERE tenant_id = $1 ORDER BY id
    """,
    "leads": """
        SELECT id, tenant_id, contact_id, property_id, intent, budget_min,
               budget_max, timeline, decision_maker, priority, status, notes,
               created_at, updated_at
        FROM leads WHERE tenant_id = $1 ORDER BY id
    """,
    "appointments": """
        SELECT id, tenant_id, lead_id, property_id, scheduled_at, status,
               agent_name, confirmation_sms_sent_at, created_at
        FROM appointments WHERE tenant_id = $1 ORDER BY id
    """,
    "interactions": """
        SELECT id, tenant_id, contact_id, lead_id, call_id, channel, transcript,
               duration_seconds, outcome, created_at
        FROM interactions WHERE tenant_id = $1 ORDER BY id
    """,
    "conversation_turns": """
        SELECT id, tenant_id, call_id, turn_index, speaker, text, interrupted,
               timestamp_ms, created_at
        FROM conversation_turns WHERE tenant_id = $1 ORDER BY id
    """,
    "tool_invocations": """
        SELECT id, tenant_id, call_id, turn_index, tool_name, input_params,
               output_result, error, latency_ms, success, created_at
        FROM tool_invocations WHERE tenant_id = $1 ORDER BY id
    """,
    "call_analytics": """
        SELECT id, tenant_id, call_id, total_turns, caller_turns, agent_turns,
               duration_seconds, tools_used, barge_in_count, outcome, lead_id,
               created_at
        FROM call_analytics WHERE tenant_id = $1 ORDER BY id
    """,
    "follow_ups": """
        SELECT id, tenant_id, lead_id, appointment_id, kind, sent_at
        FROM follow_ups WHERE tenant_id = $1 ORDER BY id
    """,
    "consent_records": """
        SELECT id, tenant_id, contact_id, call_id, purpose, granted,
               capture_method, captured_at, evidence, created_at
        FROM consent_records WHERE tenant_id = $1 ORDER BY id
    """,
    "retention_policy": """
        SELECT tenant_id, retention_days, updated_at
        FROM tenant_data_retention WHERE tenant_id = $1
    """,
    "tenant_settings": """
        SELECT tenant_id, calendar_provider, agency_name, broker_transfer_number,
               sms_sender_number, whatsapp_sender_number, time_zone,
               business_hours_start_hour, business_hours_end_hour, voice_name,
               greeting, updated_at
        FROM tenant_settings WHERE tenant_id = $1
    """,
    "account_users": """
        SELECT id, tenant_id, email, display_name, role, is_active,
               email_verified_at, created_at, updated_at
        FROM account_users WHERE tenant_id = $1 ORDER BY id
    """,
    "account_sessions": """
        SELECT id, tenant_id, user_id, expires_at, revoked_at, created_at
        FROM account_sessions WHERE tenant_id = $1 ORDER BY id
    """,
    "account_tokens": """
        SELECT id, tenant_id, user_id, purpose, expires_at, used_at, created_at
        FROM account_tokens WHERE tenant_id = $1 ORDER BY id
    """,
    "audit_log": """
        SELECT id, tenant_id, actor_user_id, action, entity_type, entity_id,
               metadata, created_at
        FROM audit_log WHERE tenant_id = $1 ORDER BY id
    """,
    "tenant_webhooks": """
        SELECT id, tenant_id, target_url, events, is_enabled, created_at, updated_at
        FROM tenant_webhooks WHERE tenant_id = $1 ORDER BY id
    """,
    "webhook_deliveries": """
        SELECT id, tenant_id, webhook_id, event_name, payload, status, attempts,
               next_attempt_at, lease_expires_at, last_status_code, last_error,
               created_at, delivered_at
        FROM webhook_deliveries WHERE tenant_id = $1 ORDER BY id
    """,
    "email_outbox": """
        SELECT id, tenant_id, recipient, subject, body, status, attempts,
               next_attempt_at, lease_expires_at, last_error, created_at, sent_at
        FROM email_outbox WHERE tenant_id = $1 ORDER BY id
    """,
    "usage_events": """
        SELECT id, tenant_id, event_type, source_id, quantity, metadata, occurred_at
        FROM usage_events WHERE tenant_id = $1 ORDER BY id
    """,
    "billing_subscriptions": """
        SELECT id, tenant_id, plan_slug, plan_name, provider,
               provider_subscription_id, status, checkout_url,
               current_period_start, current_period_end, created_at, updated_at
        FROM billing_subscriptions WHERE tenant_id = $1 ORDER BY id
    """,
    "billing_webhook_events": """
        SELECT id, tenant_id, provider_event_id, event_name,
               provider_subscription_id, received_at, processed_at
        FROM billing_webhook_events WHERE tenant_id = $1 ORDER BY id
    """,
}


@app.get(
    "/admin/tenants/{tenant_id}/privacy/export",
    dependencies=[
        Depends(require_owner_recent_reauth_or_machine),
        Depends(rate_limited(DASHBOARD_LIMIT, budget="privacy-export")),
    ],
)
async def export_tenant_data(
    tenant_id: str,
    principal: AuthPrincipal = Depends(require_owner_recent_reauth_or_machine),
):
    # PV-LOG-01: exports are audited (who, how authenticated), before the
    # stream starts so an aborted download is still on record.
    async with tenant_connection(tenant_id) as conn:
        await write_audit(
            conn, tenant_id, "tenant.data_exported", principal.user_id,
            "tenant", tenant_id, {"auth_type": principal.auth_type},
        )

    async def stream_export():
        exported_at = datetime.now(timezone.utc).isoformat()
        yield (
            '{"tenant_id":'
            + json.dumps(tenant_id)
            + ',"exported_at":'
            + json.dumps(exported_at)
            + ',"data":{'
        )
        async with tenant_connection(tenant_id) as conn:
            for index, (name, query) in enumerate(TENANT_EXPORT_QUERIES.items()):
                if index:
                    yield ","
                yield json.dumps(name) + ":["
                first = True
                async for row in conn.cursor(query, tenant_id, prefetch=500):
                    if not first:
                        yield ","
                    first = False
                    yield json.dumps(
                        _export_row(row),
                        default=_export_json_default,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                yield "]"
        yield "}}"

    return StreamingResponse(
        stream_export(),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="tenant-{tenant_id}-export.json"'},
    )


TENANT_DATA_DELETE_TABLES = (
    "email_outbox",
    "webhook_deliveries",
    "tenant_webhooks",
    "account_tokens",
    "account_sessions",
    "account_mfa_recovery_codes",
    "account_users",
    "follow_ups",
    "appointments",
    "call_analytics",
    "tool_invocations",
    "conversation_turns",
    "compliance_events",
    "consent_records",
    "interactions",
    "leads",
    "contacts",
    "tenant_data_retention",
    "knowledge_base_chunks",
    "localities",
    "properties",
    "projects",
    "usage_events",
    "billing_webhook_events",
    "billing_subscriptions",
    "tenant_settings",
)


@app.delete(
    "/admin/tenants/{tenant_id}/privacy/data",
    dependencies=[
        Depends(require_owner_recent_reauth_or_machine),
        Depends(rate_limited(DASHBOARD_LIMIT, budget="privacy-delete")),
    ],
)
async def delete_tenant_data(
    tenant_id: str,
    confirmation: TenantDataDeletionConfirmation,
    principal: AuthPrincipal = Depends(require_owner_recent_reauth_or_machine),
):
    if confirmation.confirm_tenant_id != tenant_id:
        raise HTTPException(
            status_code=400,
            detail="confirm_tenant_id must exactly match the tenant in the URL",
        )

    async with tenant_connection(tenant_id) as conn:
        counts: dict[str, int] = {}
        for table in TENANT_DATA_DELETE_TABLES:
            counts[table] = await conn.fetchval(
                f"""
                WITH deleted AS (
                    DELETE FROM {table} WHERE tenant_id = $1 RETURNING 1
                )
                SELECT count(*) FROM deleted
                """,
                tenant_id,
            )

        # A tenant whose data has been erased must no longer receive calls.
        # PV-AUTH-06: suspends only the RLS-scoped tenant (migration 021);
        # propview_app can no longer call the operator registry writers.
        counts["phone_numbers_unassigned"] = await conn.fetchval(
            "SELECT public.platform_suspend_current_tenant()"
        )

        # PV-LOG-01: audit_log is deliberately NOT in TENANT_DATA_DELETE_TABLES
        # -- it is append-only for propview_app and survives tenant deletion.
        # Audit metadata holds ids and field names only, never contact PII.
        await write_audit(
            conn,
            tenant_id,
            "tenant.data_deleted",
            actor_user_id=principal.user_id,
            metadata={"deleted_counts": counts, "auth_type": principal.auth_type},
        )

    return {"tenant_id": tenant_id, "deleted_counts": counts, "tenant_suspended": True}


@app.put(
    "/admin/tenants/{tenant_id}/privacy/retention",
    dependencies=[Depends(require_owner_or_machine)],
)
async def set_tenant_retention_policy(
    tenant_id: str,
    policy: DataRetentionPolicyRequest,
):
    async with tenant_connection(tenant_id) as conn:
        await conn.execute(
            """
            INSERT INTO tenant_data_retention (tenant_id, retention_days, updated_at)
            VALUES ($1, $2, now())
            ON CONFLICT (tenant_id) DO UPDATE SET
                retention_days = EXCLUDED.retention_days,
                updated_at = now()
            """,
            tenant_id,
            policy.retention_days,
        )
    return {"tenant_id": tenant_id, "retention_days": policy.retention_days}


@app.get(
    "/admin/tenants/{tenant_id}/privacy/retention",
    dependencies=[Depends(require_owner_or_machine)],
)
async def get_tenant_retention_policy(tenant_id: str):
    async with tenant_connection(tenant_id) as conn:
        row = await conn.fetchrow(
            """
            SELECT retention_days, updated_at
            FROM tenant_data_retention
            WHERE tenant_id = $1
            """,
            tenant_id,
        )
    if row is None:
        return {"tenant_id": tenant_id, "retention_days": None}
    return {"tenant_id": tenant_id, **_row_to_dict(row)}


@app.get(
    "/admin/tenants/{tenant_id}/stats",
    dependencies=[Depends(require_tenant_auth), Depends(rate_limited(DASHBOARD_LIMIT, budget="dashboard"))],
)
async def get_dashboard_stats(tenant_id: str):
    async with tenant_connection(tenant_id) as conn:
        total_calls = await conn.fetchval(
            "SELECT count(*) FROM interactions WHERE tenant_id = $1", tenant_id
        )
        calls_today = await conn.fetchval(
            "SELECT count(*) FROM interactions WHERE tenant_id = $1 AND created_at >= CURRENT_DATE",
            tenant_id,
        )
        avg_duration = await conn.fetchval(
            "SELECT coalesce(avg(duration_seconds), 0) FROM interactions WHERE tenant_id = $1",
            tenant_id,
        )
        total_properties = await conn.fetchval(
            "SELECT count(*) FROM properties WHERE tenant_id = $1", tenant_id
        )
        active_leads = await conn.fetchval(
            "SELECT count(*) FROM leads WHERE tenant_id = $1 AND status NOT IN ('closed_won', 'closed_lost')",
            tenant_id,
        )
        hot_leads = await conn.fetchval(
            "SELECT count(*) FROM leads WHERE tenant_id = $1 AND priority = 'high' AND status NOT IN ('closed_won', 'closed_lost')",
            tenant_id,
        )
        appointments_this_week = await conn.fetchval(
            """SELECT count(*) FROM appointments
               WHERE tenant_id = $1 AND scheduled_at >= date_trunc('week', CURRENT_DATE)
               AND scheduled_at < date_trunc('week', CURRENT_DATE) + interval '7 days'""",
            tenant_id,
        )
        lead_priority_counts = await conn.fetch(
            """SELECT priority, count(*)::int AS count FROM leads
               WHERE tenant_id = $1 AND status NOT IN ('closed_won', 'closed_lost')
               GROUP BY priority""",
            tenant_id,
        )
        outcome_counts = await conn.fetch(
            """SELECT outcome, count(*)::int AS count FROM call_analytics
               WHERE tenant_id = $1 GROUP BY outcome""",
            tenant_id,
        )
        daily_calls = await conn.fetch(
            """SELECT created_at::date AS date, count(*)::int AS calls
               FROM interactions WHERE tenant_id = $1
               AND created_at >= CURRENT_DATE - interval '7 days'
               GROUP BY created_at::date ORDER BY date""",
            tenant_id,
        )
        daily_bookings = await conn.fetch(
            """SELECT scheduled_at::date AS date, count(*)::int AS booked
               FROM appointments WHERE tenant_id = $1
               AND scheduled_at >= CURRENT_DATE - interval '7 days'
               GROUP BY scheduled_at::date ORDER BY date""",
            tenant_id,
        )
        tool_usage = await conn.fetch(
            """SELECT tool_name, count(*)::int AS count
               FROM tool_invocations WHERE tenant_id = $1
               GROUP BY tool_name ORDER BY count DESC""",
            tenant_id,
        )
        booked_count = await conn.fetchval(
            "SELECT count(*) FROM call_analytics WHERE tenant_id = $1 AND outcome = 'booked'",
            tenant_id,
        )
    conversion_rate = round((booked_count / total_calls * 100), 1) if total_calls > 0 else 0
    return {
        "total_calls": total_calls,
        "calls_today": calls_today,
        "avg_duration_seconds": float(avg_duration),
        "conversion_rate": conversion_rate,
        "total_properties": total_properties,
        "active_leads": active_leads,
        "hot_leads": hot_leads,
        "appointments_this_week": appointments_this_week,
        "lead_priority_counts": {r["priority"]: r["count"] for r in lead_priority_counts if r["priority"]},
        "outcome_counts": {r["outcome"]: r["count"] for r in outcome_counts if r["outcome"]},
        "daily_calls": [{"date": str(r["date"]), "calls": r["calls"]} for r in daily_calls],
        "daily_bookings": [{"date": str(r["date"]), "booked": r["booked"]} for r in daily_bookings],
        "tool_usage": [{"tool_name": r["tool_name"], "count": r["count"]} for r in tool_usage],
    }


async def _dependency_status() -> dict[str, str]:
    dependencies = {"postgres": "connected", "redis": "connected"}
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
        dependencies["postgres"] = "offline"
    try:
        await get_redis_client().ping()
    except (RedisError, OSError, TimeoutError):
        dependencies["redis"] = "offline"
    return dependencies


@app.get("/health")
async def health():
    dependencies = await _dependency_status()
    status = "ok" if all(value == "connected" for value in dependencies.values()) else "degraded"
    return {"status": status, "service": "admin-api", "dependencies": dependencies}


@app.get("/ready")
async def readiness():
    dependencies = await _dependency_status()
    ready = all(value == "connected" for value in dependencies.values())
    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ready" if ready else "not_ready",
            "service": "admin-api",
            "dependencies": dependencies,
        },
    )
