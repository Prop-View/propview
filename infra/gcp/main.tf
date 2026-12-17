locals {
  managed_secret_ids = toset(concat(
    values(var.worker_secret_ids),
    values(var.admin_api_secret_ids),
    values(var.tool_router_secret_ids),
    values(var.followup_job_secret_ids),
    values(var.retention_job_secret_ids),
    var.operator_only_secret_ids,
  ))

  # PV-INFRA-02: with tool_router_require_iam_invoker = true only the worker
  # service account may invoke the Tool Router. That needs the orchestrator
  # to send a Google-signed ID token (audience = Tool Router URL) in
  # X-Serverless-Authorization; see README "Tool Router IAM invoker".
  tool_router_invoker_member = var.tool_router_require_iam_invoker ? "serviceAccount:${google_service_account.workers.email}" : "allUsers"

  followup_job_enabled   = var.followup_job_image != null
  retention_job_enabled  = var.retention_job_image != null
  scheduled_jobs_enabled = local.followup_job_enabled || local.retention_job_enabled
  required_services = toset([
    "artifactregistry.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "cloudscheduler.googleapis.com",
    "compute.googleapis.com",
    "iam.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "redis.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "servicenetworking.googleapis.com",
    "sqladmin.googleapis.com",
  ])
}

resource "google_project_service" "required" {
  for_each = local.required_services

  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

data "google_compute_network" "selected" {
  name    = var.network_name
  project = var.project_id

  depends_on = [google_project_service.required]
}

resource "google_cloud_run_v2_service" "admin_api" {
  name                = var.admin_api_service_name
  project             = var.project_id
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = true

  template {
    service_account = google_service_account.admin_api.email

    scaling {
      max_instance_count = var.admin_api_max_instances
    }

    vpc_access {
      connector = google_vpc_access_connector.services.id
      egress    = "PRIVATE_RANGES_ONLY"
    }

    containers {
      image = var.admin_api_image

      ports {
        container_port = 8001
      }

      dynamic "env" {
        for_each = var.admin_api_secret_ids
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.worker[env.value].secret_id
              version = "latest"
            }
          }
        }
      }

      dynamic "env" {
        for_each = merge(var.admin_api_environment, {
          CORS_ORIGINS = google_cloud_run_v2_service.dashboard.uri
          # PV-SEC-01: activates startup_guard.py (refuses dev secrets, non-TLS DB/Redis URLs)
          ENVIRONMENT = "production"
        })
        content {
          name  = env.key
          value = env.value
        }
      }
    }
  }

  depends_on = [
    google_secret_manager_secret_iam_member.admin_api,
    google_vpc_access_connector.services,
  ]
}

resource "google_cloud_run_v2_service" "tool_router" {
  name                = var.tool_router_service_name
  project             = var.project_id
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_INTERNAL_ONLY"
  deletion_protection = true

  template {
    service_account = google_service_account.tool_router.email

    scaling {
      max_instance_count = var.tool_router_max_instances
    }

    vpc_access {
      connector = google_vpc_access_connector.services.id
      egress    = "PRIVATE_RANGES_ONLY"
    }

    containers {
      image = var.tool_router_image

      ports {
        container_port = 8000
      }

      dynamic "env" {
        for_each = var.tool_router_secret_ids
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.worker[env.value].secret_id
              version = "latest"
            }
          }
        }
      }

      dynamic "env" {
        for_each = merge(var.tool_router_environment, {
          ENVIRONMENT = "production" # PV-SEC-01: activates startup_guard.py
        })
        content {
          name  = env.key
          value = env.value
        }
      }
    }
  }

  depends_on = [
    google_secret_manager_secret_iam_member.tool_router,
    google_vpc_access_connector.services,
  ]
}

data "google_compute_subnetwork" "workers" {
  name    = var.subnetwork_name
  project = var.project_id
  region  = var.region

  depends_on = [google_project_service.required]
}

resource "google_compute_global_address" "private_services" {
  name          = "propview-private-services"
  project       = var.project_id
  address_type  = "INTERNAL"
  purpose       = "VPC_PEERING"
  prefix_length = 16
  network       = data.google_compute_network.selected.id
}

resource "google_service_networking_connection" "private_services" {
  network                 = data.google_compute_network.selected.id
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.private_services.name]

  depends_on = [google_project_service.required]
}

resource "google_compute_firewall" "sip_ingress" {
  name      = "propview-sip-ingress"
  project   = var.project_id
  network   = data.google_compute_network.selected.name
  direction = "INGRESS"
  priority  = 1000

  source_ranges = var.telephony_provider_cidrs
  target_tags   = [var.sip_network_tag]

  # PV-TEL-02: SIP signaling over TLS only. Plaintext 5060 is opened by
  # sip_plaintext_ingress below only when explicitly enabled.
  allow {
    protocol = "tcp"
    ports    = ["5061"]
  }

  description = "PV-TEL-01/02: SIP-over-TLS signaling, restricted to the telephony provider's published signaling CIDRs."
}

resource "google_compute_firewall" "sip_media_ingress" {
  name      = "propview-sip-media-ingress"
  project   = var.project_id
  network   = data.google_compute_network.selected.name
  direction = "INGRESS"
  priority  = 1000

  source_ranges = var.telephony_media_cidrs
  target_tags   = [var.sip_network_tag]

  allow {
    protocol = "udp"
    ports    = ["10000-20000"]
  }

  description = "PV-TEL-01/02: SIP (S)RTP media, restricted to the telephony provider's published media CIDRs."
}

resource "google_compute_firewall" "sip_plaintext_ingress" {
  count = var.sip_allow_plaintext_signaling ? 1 : 0

  name      = "propview-sip-plaintext-ingress"
  project   = var.project_id
  network   = data.google_compute_network.selected.name
  direction = "INGRESS"
  priority  = 1000

  source_ranges = var.telephony_provider_cidrs
  target_tags   = [var.sip_network_tag]

  allow {
    protocol = "udp"
    ports    = ["5060"]
  }

  allow {
    protocol = "tcp"
    ports    = ["5060"]
  }

  description = "Plaintext SIP signaling (migration/testing only; PV-TEL-02 target is TLS-only)."
}

# PV-AUTH-07 / PV-INFRA-02: the worker's metrics/drain port is never
# reachable from the network. The worker binds it to 127.0.0.1 by default
# (METRICS_BIND_HOST); this deny rule is defence in depth against a
# METRICS_BIND_HOST=0.0.0.0 override combined with host networking, and it
# outranks the default network's priority-65534 default-allow-internal rule.
# The autoscaler does not scrape 9090 -- the worker pushes
# custom.googleapis.com/propview/active_calls -- and the MIG has no HTTP
# health check, so no Google health-check ranges need access.
resource "google_compute_firewall" "worker_metrics_deny" {
  name      = "propview-worker-metrics-deny"
  project   = var.project_id
  network   = data.google_compute_network.selected.name
  direction = "INGRESS"
  priority  = 900

  source_ranges = ["0.0.0.0/0"]
  target_tags   = ["propview-call-worker"]

  deny {
    protocol = "tcp"
    ports    = ["9090"]
  }

  description = "PV-AUTH-07: block the call worker's metrics/drain port from every source."
}

resource "google_compute_firewall" "worker_metrics_scraper" {
  count = length(var.worker_metrics_scraper_cidrs) > 0 ? 1 : 0

  name      = "propview-worker-metrics-scraper"
  project   = var.project_id
  network   = data.google_compute_network.selected.name
  direction = "INGRESS"
  priority  = 800

  source_ranges = var.worker_metrics_scraper_cidrs
  target_tags   = ["propview-call-worker"]

  allow {
    protocol = "tcp"
    ports    = ["9090"]
  }

  description = "PV-AUTH-07: allow only the configured Prometheus scraper to reach worker metrics (requires METRICS_BIND_HOST=0.0.0.0 on the worker)."
}

resource "google_compute_router" "workers" {
  name    = "propview-workers-router"
  project = var.project_id
  region  = var.region
  network = data.google_compute_network.selected.id
}

resource "google_compute_router_nat" "workers" {
  name                               = "propview-workers-nat"
  project                            = var.project_id
  router                             = google_compute_router.workers.name
  region                             = var.region
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "LIST_OF_SUBNETWORKS"

  subnetwork {
    name                    = data.google_compute_subnetwork.workers.id
    source_ip_ranges_to_nat = ["ALL_IP_RANGES"]
  }

  log_config {
    enable = true
    filter = "ERRORS_ONLY"
  }
}

resource "google_sql_database_instance" "postgres" {
  name                = var.sql_instance_name
  project             = var.project_id
  region              = var.region
  database_version    = "POSTGRES_16"
  deletion_protection = var.sql_deletion_protection

  settings {
    tier              = var.sql_tier
    availability_type = "REGIONAL"
    disk_type         = "PD_SSD"
    disk_size         = 20
    disk_autoresize   = true

    # PV-PRIV-06: bounded backup retention. Deleted/purged rows survive in
    # backups and the PITR log until these windows expire.
    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = true
      transaction_log_retention_days = var.sql_transaction_log_retention_days

      backup_retention_settings {
        retained_backups = var.sql_retained_backups
        retention_unit   = "COUNT"
      }
    }

    ip_configuration {
      ipv4_enabled    = false
      private_network = data.google_compute_network.selected.id
      # PV-CRYPTO-01: reject unencrypted connections. Clients must connect
      # with sslmode=require (or verify-ca with the instance server CA).
      # Plaintext is refused by the variable's validation block. semgrep wants
      # client certificates, which the app does not support yet.
      ssl_mode = var.sql_ssl_mode # nosemgrep: terraform.gcp.security.gcp-sql-database-ssl-insecure-value-postgres-mysql.gcp-sql-database-ssl-insecure-value-postgres-mysql
    }
  }

  depends_on = [
    google_project_service.required,
    google_service_networking_connection.private_services,
  ]
}

resource "google_sql_database" "application" {
  name     = "propview"
  project  = var.project_id
  instance = google_sql_database_instance.postgres.name
}

resource "google_redis_instance" "cache" {
  name               = var.redis_instance_name
  project            = var.project_id
  region             = var.region
  tier               = "BASIC"
  memory_size_gb     = var.redis_memory_size_gb
  redis_version      = "REDIS_7_2"
  connect_mode       = "PRIVATE_SERVICE_ACCESS"
  authorized_network = data.google_compute_network.selected.id

  # PV-CRYPTO-01: TLS in transit (server-authenticated, port 6378) and Redis
  # AUTH. Both change the client contract: REDIS_URL must become
  # rediss://:<AUTH string>@<host>:6378/0 with the instance server CA
  # (output redis_server_ca_certs) trusted. transit_encryption_mode is
  # immutable -- changing it replaces the instance.
  transit_encryption_mode = var.redis_transit_encryption_mode
  auth_enabled            = var.redis_auth_enabled

  depends_on = [
    google_project_service.required,
    google_service_networking_connection.private_services,
  ]
}

resource "google_service_account" "workers" {
  project      = var.project_id
  account_id   = "propview-call-workers"
  display_name = "Propview call worker instances"
}

resource "google_project_iam_member" "worker_monitoring" {
  project = var.project_id
  role    = "roles/monitoring.metricWriter"
  member  = "serviceAccount:${google_service_account.workers.email}"
}

resource "google_project_iam_member" "worker_artifact_reader" {
  project = var.project_id
  role    = "roles/artifactregistry.reader"
  member  = "serviceAccount:${google_service_account.workers.email}"
}

resource "google_secret_manager_secret" "worker" {
  for_each = local.managed_secret_ids

  project   = var.project_id
  secret_id = each.key

  replication {
    auto {}
  }

  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_iam_member" "worker" {
  for_each = toset(values(var.worker_secret_ids))

  project   = var.project_id
  secret_id = google_secret_manager_secret.worker[each.key].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.workers.email}"
}

resource "google_compute_instance_template" "workers" {
  name_prefix  = "propview-call-worker-"
  project      = var.project_id
  machine_type = var.worker_machine_type
  tags         = ["propview-call-worker"]

  disk {
    source_image = var.worker_boot_disk_image
    auto_delete  = true
    boot         = true
    disk_size_gb = 30
    disk_type    = "pd-balanced"
  }

  network_interface {
    network    = data.google_compute_network.selected.id
    subnetwork = data.google_compute_subnetwork.workers.id
  }

  # PV-INFRA-02: the cloud-platform scope is kept deliberately. Secret
  # Manager and Artifact Registry accept no narrower OAuth scope, so Google's
  # guidance is cloud-platform scope + narrowly granted IAM roles. The worker
  # SA holds only: monitoring.metricWriter, artifactregistry.reader, and
  # secretAccessor on the individual worker secrets (no project-wide roles).
  service_account {
    email  = google_service_account.workers.email
    scopes = ["cloud-platform"]
  }

  shielded_instance_config {
    enable_secure_boot          = true
    enable_vtpm                 = true
    enable_integrity_monitoring = true
  }

  metadata = {
    enable-oslogin         = "TRUE"
    block-project-ssh-keys = "true"
  }

  metadata_startup_script = templatefile("${path.module}/worker-startup-script.tftpl", {
    project_id        = var.project_id
    worker_image      = var.worker_image
    worker_secret_ids = var.worker_secret_ids
    worker_environment = merge(var.worker_environment, {
      TOOL_ROUTER_URL = google_cloud_run_v2_service.tool_router.uri
      ENVIRONMENT     = "production" # PV-SEC-01: activates startup_guard.py
      }, var.tool_router_require_iam_invoker ? {
      # PV-INFRA-02: orchestrator tool_client.py sends a Google ID token in
      # X-Serverless-Authorization when this is set.
      TOOL_ROUTER_ID_TOKEN_AUDIENCE = google_cloud_run_v2_service.tool_router.uri
    } : {})
    worker_command      = var.worker_command
    worker_host_network = var.worker_host_network
  })

  lifecycle {
    create_before_destroy = true
  }

  depends_on = [
    google_secret_manager_secret_iam_member.worker,
    google_project_iam_member.worker_monitoring,
    google_project_iam_member.worker_artifact_reader,
  ]
}

resource "google_compute_region_instance_group_manager" "workers" {
  name               = "propview-call-workers"
  project            = var.project_id
  region             = var.region
  base_instance_name = "propview-call-worker"

  version {
    instance_template = google_compute_instance_template.workers.id
  }

  depends_on = [google_compute_router_nat.workers]
}

resource "google_monitoring_metric_descriptor" "active_calls" {
  project      = var.project_id
  type         = "custom.googleapis.com/propview/active_calls"
  metric_kind  = "GAUGE"
  value_type   = "INT64"
  unit         = "1"
  display_name = "Propview active calls per worker"
  description  = "Current active call sessions on each Propview worker VM."

  depends_on = [google_project_service.required]
}

resource "google_compute_region_autoscaler" "workers" {
  name    = "propview-call-workers"
  project = var.project_id
  region  = var.region
  target  = google_compute_region_instance_group_manager.workers.id

  autoscaling_policy {
    min_replicas    = var.worker_min_replicas
    max_replicas    = var.worker_max_replicas
    cooldown_period = 120

    metric {
      name   = "custom.googleapis.com/propview/active_calls"
      filter = "resource.type = \"gce_instance\""
      target = var.active_calls_per_worker
      type   = "GAUGE"
    }
  }

  depends_on = [google_monitoring_metric_descriptor.active_calls]
}

resource "google_service_account" "dashboard" {
  project      = var.project_id
  account_id   = "propview-dashboard"
  display_name = "Propview dashboard Cloud Run service"
}

resource "google_service_account" "admin_api" {
  project      = var.project_id
  account_id   = "propview-admin-api"
  display_name = "Propview Admin API Cloud Run service"
}

resource "google_service_account" "tool_router" {
  project      = var.project_id
  account_id   = "propview-tool-router"
  display_name = "Propview Tool Router Cloud Run service"
}

resource "google_vpc_access_connector" "services" {
  name          = "propview-services"
  project       = var.project_id
  region        = var.region
  network       = data.google_compute_network.selected.name
  ip_cidr_range = var.serverless_connector_cidr
  min_instances = 2
  max_instances = 3

  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_iam_member" "admin_api" {
  for_each = toset(values(var.admin_api_secret_ids))

  project   = var.project_id
  secret_id = google_secret_manager_secret.worker[each.key].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.admin_api.email}"
}

resource "google_secret_manager_secret_iam_member" "tool_router" {
  for_each = toset(values(var.tool_router_secret_ids))

  project   = var.project_id
  secret_id = google_secret_manager_secret.worker[each.key].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.tool_router.email}"
}

resource "google_cloud_run_v2_service_iam_member" "admin_api_public_invoker" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.admin_api.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

resource "google_cloud_run_v2_service_iam_member" "tool_router_internal_invoker" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.tool_router.name
  role     = "roles/run.invoker"
  # PV-INFRA-02: allUsers only while tool_router_require_iam_invoker = false
  # (default, because the orchestrator does not yet send a Google ID token).
  # Internal ingress is then the network boundary, and the service enforces
  # INTERNAL_SERVICE_TOKEN + the per-call Ed25519 token (PV-AUTH-04). Flip the
  # flag once tool_client.py sends X-Serverless-Authorization.
  member = local.tool_router_invoker_member
}

resource "google_cloud_run_v2_service" "dashboard" {
  name                = var.dashboard_service_name
  project             = var.project_id
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = true

  template {
    service_account = google_service_account.dashboard.email

    scaling {
      max_instance_count = var.dashboard_max_instances
    }

    containers {
      image = var.dashboard_image

      ports {
        container_port = 8080
      }
    }
  }

  depends_on = [google_project_service.required]
}

# ---------------------------------------------------------------------------
# PV-PRIV-06: scheduled data-retention purge and follow-up scan.
# Each job runs as a Cloud Run job (one-shot container, exits when done)
# triggered daily by Cloud Scheduler. A job (and its scheduler entry) is
# created only when its image variable is set, so existing deployments are
# unaffected until an operator opts in.
# ---------------------------------------------------------------------------

resource "google_service_account" "followup_job" {
  count = local.followup_job_enabled ? 1 : 0

  project      = var.project_id
  account_id   = "propview-followup-job"
  display_name = "Propview follow-up scan Cloud Run job"
}

resource "google_service_account" "retention_job" {
  count = local.retention_job_enabled ? 1 : 0

  project      = var.project_id
  account_id   = "propview-retention-job"
  display_name = "Propview data-retention Cloud Run job"
}

resource "google_service_account" "scheduler" {
  count = local.scheduled_jobs_enabled ? 1 : 0

  project      = var.project_id
  account_id   = "propview-scheduler"
  display_name = "Propview Cloud Scheduler job trigger"
}

resource "google_secret_manager_secret_iam_member" "followup_job" {
  for_each = local.followup_job_enabled ? toset(values(var.followup_job_secret_ids)) : toset([])

  project   = var.project_id
  secret_id = google_secret_manager_secret.worker[each.key].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.followup_job[0].email}"
}

resource "google_secret_manager_secret_iam_member" "retention_job" {
  for_each = local.retention_job_enabled ? toset(values(var.retention_job_secret_ids)) : toset([])

  project   = var.project_id
  secret_id = google_secret_manager_secret.worker[each.key].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.retention_job[0].email}"
}

resource "google_cloud_run_v2_job" "followup" {
  count = local.followup_job_enabled ? 1 : 0

  name                = "propview-followup-scan"
  project             = var.project_id
  location            = var.region
  deletion_protection = true

  template {
    task_count = 1

    template {
      service_account = google_service_account.followup_job[0].email
      max_retries     = 1
      timeout         = "1800s"

      vpc_access {
        connector = google_vpc_access_connector.services.id
        egress    = "PRIVATE_RANGES_ONLY"
      }

      containers {
        image = var.followup_job_image

        dynamic "env" {
          for_each = var.followup_job_secret_ids
          content {
            name = env.key
            value_source {
              secret_key_ref {
                secret  = google_secret_manager_secret.worker[env.value].secret_id
                version = "latest"
              }
            }
          }
        }

        dynamic "env" {
          for_each = var.followup_job_environment
          content {
            name  = env.key
            value = env.value
          }
        }
      }
    }
  }

  depends_on = [google_secret_manager_secret_iam_member.followup_job]
}

resource "google_cloud_run_v2_job" "retention" {
  count = local.retention_job_enabled ? 1 : 0

  name                = "propview-data-retention"
  project             = var.project_id
  location            = var.region
  deletion_protection = true

  template {
    task_count = 1

    template {
      service_account = google_service_account.retention_job[0].email
      max_retries     = 1
      timeout         = "3600s"

      vpc_access {
        connector = google_vpc_access_connector.services.id
        egress    = "PRIVATE_RANGES_ONLY"
      }

      containers {
        image = var.retention_job_image

        dynamic "env" {
          for_each = var.retention_job_secret_ids
          content {
            name = env.key
            value_source {
              secret_key_ref {
                secret  = google_secret_manager_secret.worker[env.value].secret_id
                version = "latest"
              }
            }
          }
        }
      }
    }
  }

  depends_on = [google_secret_manager_secret_iam_member.retention_job]
}

resource "google_cloud_run_v2_job_iam_member" "followup_scheduler" {
  count = local.followup_job_enabled ? 1 : 0

  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_job.followup[0].name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.scheduler[0].email}"
}

resource "google_cloud_run_v2_job_iam_member" "retention_scheduler" {
  count = local.retention_job_enabled ? 1 : 0

  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_job.retention[0].name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.scheduler[0].email}"
}

resource "google_cloud_scheduler_job" "followup" {
  count = local.followup_job_enabled ? 1 : 0

  name             = "propview-followup-scan-daily"
  project          = var.project_id
  region           = var.region
  description      = "Runs the follow-up scan Cloud Run job (no-show re-contact + nurture SMS)."
  schedule         = var.followup_job_schedule
  time_zone        = var.scheduled_jobs_time_zone
  attempt_deadline = "180s"

  retry_config {
    retry_count = 1
  }

  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/projects/${var.project_id}/locations/${var.region}/jobs/${google_cloud_run_v2_job.followup[0].name}:run"

    oauth_token {
      service_account_email = google_service_account.scheduler[0].email
    }
  }

  depends_on = [
    google_project_service.required,
    google_cloud_run_v2_job_iam_member.followup_scheduler,
  ]
}

resource "google_cloud_scheduler_job" "retention" {
  count = local.retention_job_enabled ? 1 : 0

  name             = "propview-data-retention-daily"
  project          = var.project_id
  region           = var.region
  description      = "PV-PRIV-06: runs the per-tenant data-retention purge Cloud Run job daily."
  schedule         = var.retention_job_schedule
  time_zone        = var.scheduled_jobs_time_zone
  attempt_deadline = "180s"

  retry_config {
    retry_count = 1
  }

  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/projects/${var.project_id}/locations/${var.region}/jobs/${google_cloud_run_v2_job.retention[0].name}:run"

    oauth_token {
      service_account_email = google_service_account.scheduler[0].email
    }
  }

  depends_on = [
    google_project_service.required,
    google_cloud_run_v2_job_iam_member.retention_scheduler,
  ]
}
