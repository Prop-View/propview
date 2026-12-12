# GCP infrastructure

This directory contains the existing Phase 2 VM scripts and the Phase 6
Terraform configuration. The Terraform stack is separate from those shell
scripts; it does not edit or invoke them.

## Phase 6 Terraform

Terraform provisions:

- Private-IP Cloud SQL for PostgreSQL 16, an application database, regional
  backups, and point-in-time recovery. Cloud SQL PostgreSQL supports
  `pgvector`; enable it in the application database with `CREATE EXTENSION
  vector;` before applying migrations that depend on it.
- Private Memorystore for Redis 7.2.
- A regional Compute Engine managed instance group running the call-worker
  container. Its autoscaler targets the per-instance Cloud Monitoring gauge
  `custom.googleapis.com/propview/active_calls`.
- An authenticated Cloud Run service for the dashboard.
- A public Admin API Cloud Run service protected by application authentication
  and an internal-only Tool Router Cloud Run service, both connected to private
  Postgres and Redis through Serverless VPC Access.
- Secret Manager secret containers and narrowly scoped access for the worker,
  Admin API, and Tool Router. Cloud Run injects secret values as environment
  variables; the VM startup script reads worker secrets from Secret Manager.
  Terraform never creates secret versions or stores credential values.
- SIP ingress firewall rules (PV-TEL-01/02, 2026-12-11): SIP-over-TLS
  signaling on **tcp/5061 only** from `telephony_provider_cidrs`, and
  (S)RTP media on udp/10000–20000 from `telephony_media_cidrs`. Empty input
  and `0.0.0.0/0` are rejected for both. Plaintext 5060 is closed unless
  `sip_allow_plaintext_signaling = true` (migration window only).
- A priority-900 deny rule for tcp/9090 on the call workers (PV-AUTH-07),
  optionally overridden for a named Prometheus scraper via
  `worker_metrics_scraper_cidrs`.
- Private Service Access, Cloud NAT for worker egress, required project APIs,
  service accounts, Artifact Registry read access for the worker image, and
  Cloud Monitoring metric-write permission.

### Required inputs

Set these variables in a local `terraform.tfvars` file (do not commit it):

| Variable | Purpose |
|---|---|
| `project_id` | GCP project with billing enabled. |
| `telephony_provider_cidrs` | Non-empty list of the provider's published IPv4 SIP **signaling** CIDRs (Twilio: the eight `/30` gateways at https://www.twilio.com/docs/sip-trunking/ip-addresses; verify before each deploy). No world-open fallback is allowed. |
| `telephony_media_cidrs` | **New, required (2026-12-11).** Provider **media** CIDRs (Twilio: `168.86.128.0/18`). Existing tfvars must add it. |
| `worker_image` | Call-worker container image pinned with `@sha256:<64-hex-digest>`. |
| `dashboard_image` | Dashboard container image pinned with `@sha256:<64-hex-digest>`. |
| `admin_api_image` | Admin API image pinned with `@sha256:<64-hex-digest>`. |
| `tool_router_image` | Tool Router image pinned with `@sha256:<64-hex-digest>`. |
| `worker_boot_disk_image` | Immutable, versioned Compute Engine image name, not an image family. |

Other inputs are reusable variables in `variables.tf`, including region/network,
subnet, worker command and non-secret environment, secret-name mapping,
autoscaling bounds/target, SQL sizing, Redis sizing, and dashboard limits. The
default network and subnet are both `default`, matching the existing VM
provisioning script. The default worker secret mapping creates empty Secret
Manager containers for the database URL, Gemini key, internal service token,
encryption key, and LiveKit API credentials; override it if the deployment uses
different secret IDs.

### Deployment assumptions and remaining integration

- The project, billing account, configured VPC, and regional subnet already
  exist. The selected VPC must permit Private Service Access and must not
  already contain a conflicting `propview-private-services` range/peering.
- Supply only the actual telephony provider's currently published SIP/RTP
  source ranges. The firewall rule targets `livekit-sip`, the tag used by
  `provision_vm.sh`. If using a non-default VPC, the SIP gateway VM must also
  be attached to that VPC and retain that tag.
- The service container images and VM boot image are deployment inputs because
  this repository does not publish production images. The worker and dashboard
  images must be compatible with the configured commands/port (worker default
  `python worker.py start`; dashboard listens on port 8080). The worker service
  account can pull from Artifact Registry in this project; grant cross-project
  repository access separately if needed.
- Terraform creates Secret Manager secret containers only. Before a service
  starts, add a `latest` version to each secret ID in the worker, Admin API,
  and Tool Router secret maps. The worker reads secrets at boot and Cloud Run
  injects them into its service containers. Configure the database URL secret
  for the Cloud SQL private address and the application database/user. Set
  the service environment maps for non-secret settings. No credentials belong
  in Terraform variables, metadata, or source control.
- The MIG autoscaler reads the Cloud Monitoring `GAUGE` time series
  `custom.googleapis.com/propview/active_calls` for each `gce_instance`.
  `call_session.py` publishes the worker's active-call count when calls start
  and end, and the worker service account has metric-write permission. Confirm
  that the metric is arriving in the target project before relying on
  autoscaling.
- The dashboard Cloud Run URL is reachable but requires Google-authenticated
  invocation. No public `run.invoker` grant, custom domain, load balancer,
  migrations, worker image build, or secret version is provisioned here.
- Cloud SQL and Redis are private-only. Apply database migrations and confirm
  the app uses the `propview_app` database role with tenant context; Terraform
  does not create database credentials or change database contents.
- This directory's original `provision_vm.sh` and `startup-script.sh` remain
  the separate Phase 2 SIP/LiveKit deployment path. In particular, its
  existing firewall behavior is not changed by this Terraform stack.

### Security hardening (2026-12-11)

PV-SEC-01 / PV-AUTH-07 / PV-INFRA-02 / PV-CRYPTO-01 / PV-PRIV-06. Every
item changes how the stack behaves when applied, so read this before the
next `terraform apply`:

- **New secret containers, each needs a `latest` version before apply.**
  Cloud Run will not start a revision that references a secret with no
  version, and the worker startup script fails closed on a missing one.
  Worker: `worker-drain-token`, `twilio-account-sid`, `twilio-auth-token`.
  Tool Router: `twilio-account-sid`, `twilio-auth-token`. Admin API:
  `google-oauth-client-secret`, `google-oauth-state-secret`,
  `razorpay-key-id`, `razorpay-key-secret`, `razorpay-webhook-secret`,
  `smtp-username`, `smtp-password`, `twilio-auth-token`, `platform-database-url` (remove unused entries in tfvars rather
  than storing dummy values). Operator-only (no runtime access):
  `sip-trunk-auth-password`.
- **Worker secrets are files, not `docker run --env`.** The startup script
  writes one file per secret to tmpfs (`/run/propview/worker-secrets`,
  mode 0400, owned by the container UID 10001) and mounts it read-only; a
  small loader exports them and execs the worker. `docker inspect` no
  longer shows secret values. The container also runs with
  `--cap-drop=ALL`, `--security-opt=no-new-privileges` and
  `--stop-timeout=570` (so `docker stop` lets `worker_entrypoint.py`
  drain calls). A leftover container from a previous boot is removed
  first. Read-only root FS is **not** enabled (write paths unverified).
- **Worker VM**: Shielded VM (secure boot, vTPM, integrity monitoring),
  `enable-oslogin=TRUE`, `block-project-ssh-keys=true` (SSH via OS Login
  only). The `cloud-platform` OAuth scope is kept on purpose: Secret
  Manager and Artifact Registry accept no narrower scope, so least
  privilege is enforced by the SA's three narrow IAM grants.
- **Host networking** is still the default (`worker_host_network = true`);
  bridge networking has not been verified against a real LiveKit call.
  Port 9090 is loopback-bound by the app and denied by the firewall.
- **Tool Router invoker**: still `allUsers` by default.
  `tool_router_require_iam_invoker = true` switches it to the worker SA
  only, but **only flip it after** `services/orchestrator/tool_client.py`
  sends `X-Serverless-Authorization: Bearer <Google ID token>` (fetched
  from `http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity?audience=<Tool Router URL>`
  with `Metadata-Flavor: Google`, cached below its 1 h lifetime). The app
  already uses `Authorization` for `INTERNAL_SERVICE_TOKEN`, which is why
  the ID token must go in `X-Serverless-Authorization`. Flipping first
  makes every tool call 403.
- **Cloud SQL** `ssl_mode = ENCRYPTED_ONLY` (`sql_ssl_mode`). Plaintext
  connections are refused; the `database-url` secret must use
  `sslmode=require` (or `verify-ca` with the instance server CA).
- **Memorystore** `transit_encryption_mode = SERVER_AUTHENTICATION` and
  `auth_enabled = true`. Port becomes 6378 (output `redis_port`);
  `redis-url` must become `rediss://:<AUTH string>@<host>:6378/0` and the
  client must trust `redis_server_ca_certs`. **Changing transit encryption
  replaces the instance** (data loss for an existing one; Redis here holds
  only short-lived call state).
- **Backups bounded**: `sql_retained_backups = 7`,
  `sql_transaction_log_retention_days = 7`. Data the retention job purges
  is still recoverable from backups/PITR for up to that window; state it
  in the DPA.
- **Scheduled jobs**: setting `retention_job_image` and/or
  `followup_job_image` (digest-pinned) creates a Cloud Run job, a
  dedicated service account with access only to that job's secrets, and a
  daily Cloud Scheduler trigger (`30 3 * * *` retention, `0 10 * * *`
  follow-up SMS, `America/Chicago`). Unset = nothing created.

Verified 2026-12-11: `terraform fmt -check` and `terraform validate`
(Terraform 1.9.8, provider `hashicorp/google` 6.0.0, `-backend=false`)
pass; every new argument was checked against that provider's
`terraform providers schema -json`. The worker startup template was
rendered with `terraform console` and its embedded Python compiled. **Not
planned or applied**: no GCP credentials here.

### Format and validate

From the repository root, initialize the pinned provider and validate the
configuration without selecting a remote backend:

```bash
terraform -chdir=infra/gcp init -backend=false -input=false && terraform -chdir=infra/gcp validate
```

Format with:

```bash
terraform fmt -recursive infra/gcp
```

Neither command applies infrastructure. Review a plan separately before any
deployment; this task does not run `terraform apply` or make cloud changes.

## Existing Phase 2 VM scripts

The existing scripts continue to provision a Compute Engine VM hosting
LiveKit/SIP. **Changed 2026-12-11 (PV-TEL-01/02):** `provision_vm.sh` now
fails closed: it exits unless both `SIP_SOURCE_RANGES` (signaling, opened
on tcp/5061 only) and `SIP_MEDIA_SOURCE_RANGES` (udp/10000–20000) are set
and neither contains `0.0.0.0/0`. The old world-open fallback is gone, and
plaintext 5060 is opened only with `SIP_ALLOW_PLAINTEXT=1`. A `livekit-sip-sip`
rule created by an older run may still be open to the internet; the script
prints the command to inspect it, and it should be deleted.

```bash
gcloud auth login
gcloud config set project <your-project-id>
gcloud services enable compute.googleapis.com

cd infra/gcp
cp .env.example .env
# Fill in GCP_PROJECT_ID, SIP_SOURCE_RANGES and SIP_MEDIA_SOURCE_RANGES.
set -a; source .env; set +a
./provision_vm.sh
```

### Phase 2 Definition of Done

- [ ] VM running with static IP and firewall rules applied.
- [ ] Docker + LiveKit stack deployed and reachable on that IP.
- [ ] End-to-end: Twilio DID → this VM's SIP port → LiveKit room created.

## Phase 6 Definition of Done

- [ ] Required application images, secret versions, and published telephony
  provider CIDRs supplied by the deployment owner.
- [ ] Worker emits the configured active-call Cloud Monitoring metric.
- [ ] Terraform configuration validated and a reviewed plan deployed by an
  authorized operator.
- [ ] Database migrations, pgvector extension, and private service connectivity
  verified in the target project.
- [ ] Secret versions added for every new 2026-12-11 secret container.
- [ ] App connects to Cloud SQL with `sslmode=require` and to Memorystore
  over `rediss://` with AUTH (needed before applying the TLS settings).
- [ ] Orchestrator sends a Google ID token; then
  `tool_router_require_iam_invoker = true`.
- [ ] Scheduled retention/follow-up jobs enabled and a first run observed.
