"""PV-SEC-01 / PV-INFRA-02 / PV-LOG-02 static checks (no network, no Docker).

Run from the repo root:

    python -m pytest tests/security -q

These guard the *configuration* side of secrets handling. gitleaks (CI job
`secret-scan`, config in /.gitleaks.toml) covers high-entropy and
provider-format secrets across the whole history; this file covers the
project-specific weak dev defaults gitleaks cannot know about.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

# Weak local-development defaults that exist on purpose in docker-compose.yml,
# .env.example files, migrations and test fixtures. None may appear in any
# production configuration.
KNOWN_DEV_DEFAULTS = [
    "local-service-token",
    "local-platform-operator-token",
    "local-postgres-password",
    "local-grafana-password",
    "devpassword",
    "ci-test-token",
    "ci-platform-token",
    "FG6ZzLBZnosF1kPSMHKpkDwpdPrinkzVBQ5I9CdMHEE=",  # test-only Fernet key
    "LIVEKIT_API_SECRET: secret",
]

# Files that ship to, or describe, production. Globs relative to the repo.
PRODUCTION_CONFIG_GLOBS = [
    "infra/gcp/*.tf",
    "infra/gcp/*.tftpl",
    "infra/gcp/*.sh",
    "infra/livekit/inbound-trunk.json",
    "infra/livekit/dispatch-rule.json",
    "infra/livekit/livekit.yaml.example",
    "infra/livekit/sip-config.yaml.example",
    "infra/livekit/docker-compose.yml",
    "infra/livekit/Caddyfile",
    "infra/observability/docker-compose.yml",
    "infra/observability/prometheus.yml",
    "services/*/Dockerfile",
    "db/migrations/Dockerfile",
    "dashboard/Dockerfile",
    "dashboard/nginx.conf",
]

COMPOSE_FILES = [
    "docker-compose.yml",
    "infra/observability/docker-compose.yml",
]


def _production_files() -> list[Path]:
    files: list[Path] = []
    for pattern in PRODUCTION_CONFIG_GLOBS:
        files.extend(sorted(REPO.glob(pattern)))
    return files


def test_production_file_set_is_not_empty():
    # Guards against a glob typo silently making every check below vacuous.
    assert len(_production_files()) >= 15


@pytest.mark.parametrize("path", _production_files(), ids=lambda p: str(p.relative_to(REPO)))
def test_no_dev_default_secret_in_production_config(path):
    text = path.read_text(encoding="utf-8")
    leaked = [value for value in KNOWN_DEV_DEFAULTS if value in text]
    assert not leaked, f"{path.relative_to(REPO)} contains dev default(s): {leaked}"


@pytest.mark.parametrize("compose", COMPOSE_FILES)
def test_compose_ports_bound_to_loopback(compose):
    yaml = pytest.importorskip("yaml")
    document = yaml.safe_load((REPO / compose).read_text(encoding="utf-8"))
    offenders = []
    for name, service in (document.get("services") or {}).items():
        for port in service.get("ports") or []:
            spec = port if isinstance(port, str) else str(port.get("host_ip", "")) + ":" + str(port.get("published", ""))
            if not str(spec).startswith("127.0.0.1:"):
                offenders.append(f"{name}: {port}")
    assert not offenders, f"{compose} publishes ports on all interfaces: {offenders}"


@pytest.mark.parametrize("compose", COMPOSE_FILES)
def test_grafana_anonymous_access_disabled(compose):
    yaml = pytest.importorskip("yaml")
    document = yaml.safe_load((REPO / compose).read_text(encoding="utf-8"))
    grafana = (document.get("services") or {}).get("grafana")
    assert grafana, f"{compose} has no grafana service"
    environment = grafana.get("environment")
    if isinstance(environment, list):
        environment = dict(item.split("=", 1) for item in environment)
    assert str(environment.get("GF_AUTH_ANONYMOUS_ENABLED")).lower() == "false"
    assert str(environment.get("GF_USERS_ALLOW_SIGN_UP")).lower() == "false"
    assert "GF_SECURITY_ADMIN_PASSWORD" in environment


def test_standalone_grafana_requires_explicit_admin_password():
    text = (REPO / "infra/observability/docker-compose.yml").read_text(encoding="utf-8")
    assert re.search(r"GF_SECURITY_ADMIN_PASSWORD=\$\{GRAFANA_ADMIN_PASSWORD:\?", text)


def test_terraform_never_holds_secret_values():
    for tf in (REPO / "infra/gcp").glob("*.tf"):
        text = tf.read_text(encoding="utf-8")
        assert "google_secret_manager_secret_version" not in text, f"{tf.name} creates a secret version"
        assert "secret_data" not in text, f"{tf.name} embeds secret data"


def test_worker_secrets_not_passed_as_docker_env():
    template = (REPO / "infra/gcp/worker-startup-script.tftpl").read_text(encoding="utf-8")
    # The secret loop must write files, never add --env for secret names.
    assert "for env_name in secret_ids:" not in template
    assert '--volume={SECRETS_DIR}:{CONTAINER_SECRETS_DIR}:ro' in template
    assert "path.chmod(0o400)" in template


@pytest.mark.parametrize(
    "env_name",
    [
        "TWILIO_ACCOUNT_SID",
        "TWILIO_AUTH_TOKEN",
        "GOOGLE_OAUTH_CLIENT_SECRET",
        "RAZORPAY_KEY_SECRET",
        "RAZORPAY_WEBHOOK_SECRET",
        "SMTP_PASSWORD",
        "DRAIN_TOKEN",
    ],
)
def test_service_secrets_are_mapped_to_secret_manager(env_name):
    variables = (REPO / "infra/gcp/variables.tf").read_text(encoding="utf-8")
    assert re.search(rf"^\s*{env_name}\s*=\s*\"[a-z0-9-]+\"", variables, re.M), env_name


def test_tool_router_public_invoker_is_flag_gated():
    main_tf = (REPO / "infra/gcp/main.tf").read_text(encoding="utf-8")
    block = main_tf[main_tf.index('resource "google_cloud_run_v2_service_iam_member" "tool_router_internal_invoker"') :]
    block = block[: block.index("\n}\n")]
    assert 'member = "allUsers"' not in block
    assert "local.tool_router_invoker_member" in block


def test_worker_metrics_port_denied_from_network():
    main_tf = (REPO / "infra/gcp/main.tf").read_text(encoding="utf-8")
    block = main_tf[main_tf.index('resource "google_compute_firewall" "worker_metrics_deny"') :]
    block = block[: block.index("\n}\n")]
    assert "deny {" in block and '"9090"' in block


def test_cloud_sql_and_redis_require_tls():
    main_tf = (REPO / "infra/gcp/main.tf").read_text(encoding="utf-8")
    variables = (REPO / "infra/gcp/variables.tf").read_text(encoding="utf-8")
    assert "ssl_mode = var.sql_ssl_mode" in main_tf
    assert "transit_encryption_mode = var.redis_transit_encryption_mode" in main_tf
    assert re.search(r'variable "sql_ssl_mode"[^}]*default\s*=\s*"ENCRYPTED_ONLY"', variables, re.S)
    assert re.search(r'variable "redis_transit_encryption_mode"[^}]*default\s*=\s*"SERVER_AUTHENTICATION"', variables, re.S)


def test_no_env_files_tracked_by_git():
    try:
        tracked = subprocess.run(
            ["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True
        ).stdout.splitlines()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    offenders = [
        path
        for path in tracked
        if re.search(r"(^|/)\.env(\.[^/]*)?$", path) and not path.endswith(".env.example")
    ]
    assert not offenders, f"tracked env files: {offenders}"
