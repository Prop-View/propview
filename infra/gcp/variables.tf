variable "project_id" {
  description = "GCP project ID with billing enabled."
  type        = string
}

variable "region" {
  description = "Region for Cloud SQL, Memorystore, Cloud Run, and the worker MIG."
  type        = string
  default     = "us-central1"
}

variable "network_name" {
  description = "Existing VPC network used by the services and the SIP firewall rule."
  type        = string
  default     = "default"
}

variable "subnetwork_name" {
  description = "Existing regional subnet for the private call-worker instances."
  type        = string
  default     = "default"
}

variable "telephony_provider_cidrs" {
  description = "Required IPv4 CIDRs published by the configured telephony provider for SIP/RTP ingress. Never use 0.0.0.0/0."
  type        = list(string)

  validation {
    condition = length(var.telephony_provider_cidrs) > 0 && alltrue([
      for cidr in var.telephony_provider_cidrs :
      can(cidrhost(cidr, 0)) && !strcontains(cidr, ":") && cidr != "0.0.0.0/0"
    ])
    error_message = "Provide one or more valid IPv4 telephony-provider CIDRs; 0.0.0.0/0 and IPv6 ranges are not allowed."
  }
}

variable "telephony_media_cidrs" {
  description = "Required IPv4 CIDRs the telephony provider sends (S)RTP media from (Twilio: 168.86.128.0/18 -- verify the current published list). Never use 0.0.0.0/0."
  type        = list(string)

  validation {
    condition = length(var.telephony_media_cidrs) > 0 && alltrue([
      for cidr in var.telephony_media_cidrs :
      can(cidrhost(cidr, 0)) && !strcontains(cidr, ":") && cidr != "0.0.0.0/0"
    ])
    error_message = "Provide one or more valid IPv4 telephony-provider media CIDRs; 0.0.0.0/0 and IPv6 ranges are not allowed."
  }
}

variable "sip_allow_plaintext_signaling" {
  description = "Also open plaintext SIP (udp/tcp 5060) from telephony_provider_cidrs. Keep false: PV-TEL-02 requires TLS (5061) + SRTP. Only for a migration window."
  type        = bool
  default     = false
}

variable "worker_metrics_scraper_cidrs" {
  description = "Optional IPv4 CIDRs of a Prometheus scraper allowed to reach worker tcp:9090. Empty (default) = no network access at all; the worker must also set METRICS_BIND_HOST=0.0.0.0 in worker_environment for a remote scrape to work."
  type        = list(string)
  default     = []

  validation {
    condition = alltrue([
      for cidr in var.worker_metrics_scraper_cidrs :
      can(cidrhost(cidr, 0)) && !strcontains(cidr, ":") && !endswith(cidr, "/0")
    ])
    error_message = "worker_metrics_scraper_cidrs must be specific IPv4 CIDRs; /0 ranges are not allowed."
  }
}

variable "worker_host_network" {
  description = "Run the worker container with --network=host. Kept true (the pre-hardening behaviour) until bridge networking is verified against a real LiveKit call; port 9090 is loopback-bound and firewalled either way (PV-AUTH-07)."
  type        = bool
  default     = true
}

variable "tool_router_require_iam_invoker" {
  description = "PV-INFRA-02: grant roles/run.invoker on the Tool Router to the worker service account only (instead of allUsers). Setting it to true also sets TOOL_ROUTER_ID_TOKEN_AUDIENCE on the workers, which makes services/orchestrator/tool_client.py send a Google ID token (audience = Tool Router URL) in X-Serverless-Authorization (shipped 2026-12-11; verify one tool call in staging before enabling in production)."
  type        = bool
  default     = false
}

variable "sip_network_tag" {
  description = "Network tag applied to the SIP gateway VM. The existing provision_vm.sh script uses livekit-sip."
  type        = string
  default     = "livekit-sip"
}

variable "worker_image" {
  description = "Call-worker container image, referenced by immutable sha256 digest."
  type        = string

  validation {
    condition     = can(regex("^[^@]+@sha256:[0-9a-f]{64}$", var.worker_image))
    error_message = "worker_image must be pinned to an immutable sha256 digest."
  }
}

variable "dashboard_image" {
  description = "Dashboard container image, referenced by immutable sha256 digest."
  type        = string

  validation {
    condition     = can(regex("^[^@]+@sha256:[0-9a-f]{64}$", var.dashboard_image))
    error_message = "dashboard_image must be pinned to an immutable sha256 digest."
  }
}

variable "worker_boot_disk_image" {
  description = "Fully qualified, versioned Compute Engine image (not an image family) for call-worker VMs."
  type        = string

  validation {
    condition     = can(regex("^projects/[^/]+/global/images/[^/]+$", var.worker_boot_disk_image))
    error_message = "worker_boot_disk_image must identify a specific image, for example projects/ubuntu-os-cloud/global/images/ubuntu-2204-jammy-v20240415."
  }
}

variable "worker_command" {
  description = "Command and arguments passed to the call-worker image."
  type        = list(string)
  default     = ["python", "worker_entrypoint.py", "start"]

  validation {
    condition     = length(var.worker_command) > 0
    error_message = "worker_command must contain at least one command."
  }
}

variable "worker_environment" {
  description = "Non-secret environment values passed to the call-worker container. Put credentials in Secret Manager instead."
  type        = map(string)
  default     = {}

  validation {
    condition = alltrue([
      for env_name in keys(var.worker_environment) :
      can(regex("^[A-Z_][A-Z0-9_]*$", env_name))
    ])
    error_message = "worker_environment keys must be valid uppercase environment variable names."
  }
}

variable "worker_secret_ids" {
  description = "Environment-variable name to Secret Manager secret ID mapping. Terraform creates secret containers only, never secret versions or credential values."
  type        = map(string)
  default = {
    # PV-AUTH-04: the orchestrator alone signs per-call Tool Router tokens.
    # Deliberately NOT in tool_router_secret_ids -- the router gets only
    # the public half (call-token-public-key).
    CALL_TOKEN_PRIVATE_KEY = "call-token-private-key"
    DATABASE_URL           = "database-url"
    # PV-AUTH-07: optional bearer token for POST /drain from off-host;
    # the in-container worker_entrypoint drains over loopback.
    DRAIN_TOKEN            = "worker-drain-token"
    ENCRYPTION_KEY         = "encryption-key"
    GEMINI_API_KEY         = "gemini-api-key"
    INTERNAL_SERVICE_TOKEN = "internal-service-token"
    LIVEKIT_API_KEY        = "livekit-api-key"
    LIVEKIT_API_SECRET     = "livekit-api-secret"
    REDIS_URL              = "redis-url"
    # PV-SEC-01: sms_dispatch.py (pre-transfer broker SMS).
    TWILIO_ACCOUNT_SID = "twilio-account-sid"
    TWILIO_AUTH_TOKEN  = "twilio-auth-token"
  }

  validation {
    condition = length(var.worker_secret_ids) > 0 && alltrue([
      for env_name, secret_id in var.worker_secret_ids :
      can(regex("^[A-Z_][A-Z0-9_]*$", env_name)) &&
      can(regex("^[A-Za-z0-9_-]+$", secret_id))
    ])
    error_message = "worker_secret_ids must map valid environment variable names to Secret Manager IDs containing only letters, digits, underscores, and hyphens."
  }
}

variable "admin_api_image" {
  description = "Admin API container image pinned to an immutable sha256 digest."
  type        = string

  validation {
    condition     = can(regex("^[^@]+@sha256:[0-9a-f]{64}$", var.admin_api_image))
    error_message = "admin_api_image must be pinned to an immutable sha256 digest."
  }
}

variable "admin_api_service_name" {
  description = "Cloud Run service name for the tenant Admin API."
  type        = string
  default     = "propview-admin-api"
}

variable "admin_api_max_instances" {
  description = "Maximum Cloud Run instances for the Admin API."
  type        = number
  default     = 10
}

variable "admin_api_environment" {
  description = "Non-secret environment values for the Admin API."
  type        = map(string)
  default     = {}
}

variable "admin_api_secret_ids" {
  description = "Environment-variable names mapped to Secret Manager secret IDs for the Admin API."
  type        = map(string)
  default = {
    DATABASE_URL            = "database-url"
    ENCRYPTION_KEY          = "encryption-key"
    INTERNAL_SERVICE_TOKEN  = "internal-service-token"
    PLATFORM_OPERATOR_TOKEN = "platform-operator-token"
    REDIS_URL               = "redis-url"
    # PV-SEC-01: calendar_oauth.py, billing.py, email_provider.py. Cloud Run
    # will not start a revision whose referenced secret has no version: add
    # a version for each, or remove unused entries via tfvars.
    GOOGLE_OAUTH_CLIENT_SECRET = "google-oauth-client-secret"
    GOOGLE_OAUTH_STATE_SECRET  = "google-oauth-state-secret"
    RAZORPAY_KEY_ID            = "razorpay-key-id"
    RAZORPAY_KEY_SECRET        = "razorpay-key-secret"
    RAZORPAY_WEBHOOK_SECRET    = "razorpay-webhook-secret"
    SMTP_PASSWORD              = "smtp-password"
    SMTP_USERNAME              = "smtp-username"
    # Twilio webhook signature validation (twilio_webhooks.py, PV-TEL-03).
    TWILIO_AUTH_TOKEN = "twilio-auth-token"
    # Separate platform-role DSN read by admin-api/db.py (migration 021).
    PLATFORM_DATABASE_URL = "platform-database-url"
  }
}

variable "tool_router_image" {
  description = "Tool Router container image pinned to an immutable sha256 digest."
  type        = string

  validation {
    condition     = can(regex("^[^@]+@sha256:[0-9a-f]{64}$", var.tool_router_image))
    error_message = "tool_router_image must be pinned to an immutable sha256 digest."
  }
}

variable "tool_router_service_name" {
  description = "Cloud Run service name for the Tool Router."
  type        = string
  default     = "propview-tool-router"
}

variable "tool_router_max_instances" {
  description = "Maximum Cloud Run instances for the Tool Router."
  type        = number
  default     = 20
}

variable "tool_router_environment" {
  description = "Non-secret environment values for the Tool Router."
  type        = map(string)
  default     = {}
}

variable "tool_router_secret_ids" {
  description = "Environment-variable names mapped to Secret Manager secret IDs for the Tool Router."
  type        = map(string)
  default = {
    # PV-AUTH-04: verification key only; see worker_secret_ids.
    CALL_TOKEN_PUBLIC_KEY  = "call-token-public-key"
    DATABASE_URL           = "database-url"
    ENCRYPTION_KEY         = "encryption-key"
    INTERNAL_SERVICE_TOKEN = "internal-service-token"
    REDIS_URL              = "redis-url"
    # PV-SEC-01: booking confirmation + caller-verification SMS.
    TWILIO_ACCOUNT_SID = "twilio-account-sid"
    TWILIO_AUTH_TOKEN  = "twilio-auth-token"
  }
}

variable "operator_only_secret_ids" {
  description = "Secret Manager containers for credentials used only by operators/provisioning scripts, never by a runtime service (no service account is granted access). sip-trunk-auth-password: optional SIP digest password for setup_sip_routing.sh with providers that support origination digest auth (not Twilio)."
  type        = list(string)
  default     = ["sip-trunk-auth-password"]
}

variable "followup_job_image" {
  description = "Optional follow-up-manager image pinned by sha256 digest. When set, Terraform creates the Cloud Run job and its daily Cloud Scheduler trigger."
  type        = string
  default     = null

  validation {
    condition     = var.followup_job_image == null || can(regex("^[^@]+@sha256:[0-9a-f]{64}$", var.followup_job_image))
    error_message = "followup_job_image must be pinned to an immutable sha256 digest."
  }
}

variable "retention_job_image" {
  description = "Optional data-retention image pinned by sha256 digest. When set, Terraform creates the Cloud Run job and its daily Cloud Scheduler trigger (PV-PRIV-06)."
  type        = string
  default     = null

  validation {
    condition     = var.retention_job_image == null || can(regex("^[^@]+@sha256:[0-9a-f]{64}$", var.retention_job_image))
    error_message = "retention_job_image must be pinned to an immutable sha256 digest."
  }
}

variable "followup_job_secret_ids" {
  description = "Environment-variable names mapped to Secret Manager secret IDs for the follow-up scan job."
  type        = map(string)
  default = {
    DATABASE_URL       = "database-url"
    TWILIO_ACCOUNT_SID = "twilio-account-sid"
    TWILIO_AUTH_TOKEN  = "twilio-auth-token"
  }
}

variable "followup_job_environment" {
  description = "Non-secret environment values for the follow-up scan job (e.g. TWILIO_SMS_FROM_NUMBER, delay settings)."
  type        = map(string)
  default     = {}
}

variable "retention_job_secret_ids" {
  description = "Environment-variable names mapped to Secret Manager secret IDs for the data-retention job."
  type        = map(string)
  default = {
    DATABASE_URL = "database-url"
  }
}

variable "followup_job_schedule" {
  description = "Cron schedule for the follow-up scan (it sends SMS, so keep it inside business hours in scheduled_jobs_time_zone)."
  type        = string
  default     = "0 10 * * *"
}

variable "retention_job_schedule" {
  description = "Cron schedule for the daily data-retention purge."
  type        = string
  default     = "30 3 * * *"
}

variable "scheduled_jobs_time_zone" {
  description = "IANA time zone for the Cloud Scheduler triggers."
  type        = string
  default     = "America/Chicago"
}

variable "serverless_connector_cidr" {
  description = "Unused /28 range reserved for the Serverless VPC Access connector."
  type        = string
  default     = "10.8.0.0/28"

  validation {
    condition     = can(cidrhost(var.serverless_connector_cidr, 0)) && can(regex("/28$", var.serverless_connector_cidr))
    error_message = "serverless_connector_cidr must be a valid IPv4 /28 CIDR that does not overlap existing subnet ranges."
  }
}

variable "worker_machine_type" {
  description = "Compute Engine machine type for each call-worker instance."
  type        = string
  default     = "e2-standard-2"
}

variable "worker_min_replicas" {
  description = "Minimum number of call-worker instances."
  type        = number
  default     = 1

  validation {
    condition     = var.worker_min_replicas >= 0
    error_message = "worker_min_replicas must be zero or greater."
  }
}

variable "worker_max_replicas" {
  description = "Maximum number of call-worker instances."
  type        = number
  default     = 10

  validation {
    condition     = var.worker_max_replicas >= 1
    error_message = "worker_max_replicas must be at least one."
  }
}

variable "active_calls_per_worker" {
  description = "Target custom active-call metric value per worker instance for the MIG autoscaler."
  type        = number
  default     = 5

  validation {
    condition     = var.active_calls_per_worker > 0
    error_message = "active_calls_per_worker must be greater than zero."
  }
}

variable "sql_instance_name" {
  description = "Cloud SQL PostgreSQL instance name."
  type        = string
  default     = "propview-postgres"
}

variable "sql_tier" {
  description = "Cloud SQL machine tier."
  type        = string
  default     = "db-custom-2-7680"
}

variable "sql_ssl_mode" {
  description = "PV-CRYPTO-01: Cloud SQL ssl_mode. ENCRYPTED_ONLY rejects plaintext connections (clients need sslmode=require or stricter). TRUSTED_CLIENT_CERTIFICATE_REQUIRED additionally needs client certs the app does not yet support."
  type        = string
  default     = "ENCRYPTED_ONLY"

  validation {
    condition     = contains(["ENCRYPTED_ONLY", "TRUSTED_CLIENT_CERTIFICATE_REQUIRED"], var.sql_ssl_mode)
    error_message = "sql_ssl_mode must be ENCRYPTED_ONLY or TRUSTED_CLIENT_CERTIFICATE_REQUIRED; plaintext is not allowed."
  }
}

variable "sql_retained_backups" {
  description = "PV-PRIV-06: number of automated daily backups Cloud SQL keeps. Purged data persists in backups for this many days."
  type        = number
  default     = 7

  validation {
    condition     = var.sql_retained_backups >= 1 && var.sql_retained_backups <= 365
    error_message = "sql_retained_backups must be between 1 and 365."
  }
}

variable "sql_transaction_log_retention_days" {
  description = "PV-PRIV-06: point-in-time-recovery log retention in days (1-7 on Enterprise edition, up to 35 on Enterprise Plus)."
  type        = number
  default     = 7

  validation {
    condition     = var.sql_transaction_log_retention_days >= 1 && var.sql_transaction_log_retention_days <= 35
    error_message = "sql_transaction_log_retention_days must be between 1 and 35."
  }
}

variable "sql_deletion_protection" {
  description = "Protect the Cloud SQL instance from Terraform deletion."
  type        = bool
  default     = true
}

variable "redis_instance_name" {
  description = "Memorystore for Redis instance name."
  type        = string
  default     = "propview-redis"
}

variable "redis_memory_size_gb" {
  description = "Memorystore Redis memory in GiB."
  type        = number
  default     = 1

  validation {
    condition     = var.redis_memory_size_gb >= 1
    error_message = "redis_memory_size_gb must be at least 1."
  }
}

variable "redis_transit_encryption_mode" {
  description = "PV-CRYPTO-01: Memorystore in-transit encryption. SERVER_AUTHENTICATION = TLS on port 6378; clients need rediss:// and the instance CA. Immutable: changing it replaces the instance."
  type        = string
  default     = "SERVER_AUTHENTICATION"

  validation {
    condition     = contains(["SERVER_AUTHENTICATION", "DISABLED"], var.redis_transit_encryption_mode)
    error_message = "redis_transit_encryption_mode must be SERVER_AUTHENTICATION or DISABLED."
  }
}

variable "redis_auth_enabled" {
  description = "PV-CRYPTO-01: require the Memorystore AUTH string. Put it in the redis-url secret as rediss://:<auth>@<host>:6378/0."
  type        = bool
  default     = true
}

variable "dashboard_service_name" {
  description = "Cloud Run service name for the authenticated dashboard container."
  type        = string
  default     = "propview-dashboard"
}

variable "dashboard_max_instances" {
  description = "Maximum Cloud Run dashboard instances."
  type        = number
  default     = 3

  validation {
    condition     = var.dashboard_max_instances >= 1
    error_message = "dashboard_max_instances must be at least one."
  }
}
