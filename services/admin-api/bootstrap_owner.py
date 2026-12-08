"""
Creates the first owner account for a tenant, pre-verified, so local dev
can reach owner-gated endpoints.

Why this exists rather than POST /auth/signup: signup emails a
verification link and `email_provider.py` has no dev transport -- with
SMTP_HOST/SMTP_FROM unset it raises EmailDeliveryError and the endpoint
returns 503. Worse, the verification token is stored only as a hash
(account_tokens.token_hash), so even after the row lands there is no way
to recover the plaintext and complete verification locally. Every
owner-gated route is therefore unreachable on a fresh database:
calendar connect, the localities endpoints, and the dashboard's own
session login.

This writes the row signup would have written, with email_verified_at
already set, and nothing else. It does NOT create the tenant --
platform_upsert_tenant does that, and signup's platform_register_tenant
would fail on a tenant that already exists.

Usage:
    python bootstrap_owner.py --tenant-id default --email you@example.com
    python bootstrap_owner.py --tenant-id default --email you@example.com --password '...'

Dev only. A real deployment onboards an owner through signup + a real
SMTP transport.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import secrets
import sys

from dotenv import load_dotenv

load_dotenv()

from account_auth import hash_password  # noqa: E402
from db import tenant_connection  # noqa: E402


async def create_owner(tenant_id: str, email: str, display_name: str, password: str) -> str:
    # RLS-scoped like every other write in this service (CLAUDE.md section 2),
    # not a raw connection -- the insert must be visible to the same policy
    # the login path reads through.
    async with tenant_connection(tenant_id) as conn:
        tenant_exists = await conn.fetchval(
            "SELECT 1 FROM public.platform_list_tenants() WHERE slug = $1", tenant_id
        )
        if not tenant_exists:
            raise SystemExit(
                f"Tenant {tenant_id!r} does not exist. Create it first via "
                "platform_upsert_tenant() or POST /admin/platform/tenants."
            )

        existing = await conn.fetchrow(
            "SELECT id, role, email_verified_at FROM account_users WHERE tenant_id = $1 AND email = $2",
            tenant_id,
            email,
        )
        if existing is not None:
            raise SystemExit(
                f"{email} already exists for tenant {tenant_id!r} "
                f"(id={existing['id']}, role={existing['role']}, "
                f"verified={'yes' if existing['email_verified_at'] else 'no'}). "
                "Delete it first if you want to reset the password."
            )

        user_id = await conn.fetchval(
            """
            INSERT INTO account_users
                (tenant_id, email, display_name, password_hash, role, is_active, email_verified_at)
            VALUES ($1, $2, $3, $4, 'owner', true, now())
            RETURNING id
            """,
            tenant_id,
            email,
            display_name,
            hash_password(password),
        )
    return user_id


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tenant-id", default="default")
    ap.add_argument("--email", required=True)
    ap.add_argument("--display-name", default=None, help="Defaults to the email's local part.")
    ap.add_argument(
        "--password",
        default=None,
        help="Minimum 12 characters (LoginRequest's own floor). Generated and printed if omitted.",
    )
    args = ap.parse_args()

    password = args.password or secrets.token_urlsafe(18)
    if len(password) < 12:
        raise SystemExit("Password must be at least 12 characters.")

    display_name = args.display_name or args.email.split("@", 1)[0]

    if "propview_app" not in os.environ.get("DATABASE_URL", ""):
        print(
            "WARNING: DATABASE_URL does not name the propview_app role. "
            "A superuser bypasses RLS entirely (CLAUDE.md section 2).",
            file=sys.stderr,
        )

    user_id = asyncio.run(create_owner(args.tenant_id, args.email, display_name, password))

    print(f"owner created: id={user_id} tenant={args.tenant_id!r} email={args.email}")
    if args.password is None:
        print(f"generated password: {password}")
        print("Not stored anywhere else -- save it now.")
    print("\nLog in with:")
    print(
        f'  POST /auth/login  {{"tenant_slug": "{args.tenant_id}", '
        f'"email": "{args.email}", "password": "..."}}'
    )


if __name__ == "__main__":
    main()
