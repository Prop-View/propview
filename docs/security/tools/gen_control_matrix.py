"""Generate docs/security/02-control-matrix.csv from a single control catalog.

Run from the repo root:  python3 docs/security/tools/gen_control_matrix.py docs/security/02-control-matrix.csv
Edit the catalog (C) or the framework rows below, never the CSV by hand.

Each framework row references one or more internal control IDs (PV-*); the
row's current/target state, location, test, owner and status are taken from
the catalog so a control reads identically everywhere it is mapped.
"""
import csv
import sys
from collections import Counter, defaultdict

OUT = sys.argv[1]

NS, PA, IM, RA = "Not started", "Partial", "Implemented", "Risk acceptance proposed"
ORDER = {NS: 0, RA: 1, PA: 2, IM: 3}
P = "(planned) "

# id: (title, current, target, location, test, owner, status, priority)
C = {
 # ---- P0 ----
 "PV-SEC-01": ("Secrets management",
   "GCP Secret Manager in Terraform for core secrets; Twilio/Razorpay/SMTP/OAuth secrets not in TF maps; worker passes secrets via docker --env (visible to docker inspect); compose ships default tokens/passwords; app reads raw os.environ; Fernet rotation script exists",
   "All secrets in Secret Manager (incl. Twilio/Razorpay/SMTP/OAuth); workers read secrets from mounted files not --env; services refuse to start in prod with known default values; documented rotation for every secret",
   "infra/gcp/main.tf; infra/gcp/worker-startup-script.tftpl; docker-compose.yml; services/*/config", P+"tests/security/test_no_default_secrets.py; gitleaks CI job", "Platform Eng", PA, "P0"),
 "PV-TEL-01": ("SIP trunk authentication",
   "LiveKit inbound trunk matches DID only: allowed_addresses=[] and no digest credentials (accepts SIP from any source)",
   "Inbound trunk restricted to Twilio signaling CIDRs AND digest auth credentials; firewall limited to provider CIDRs (TF already validates this); legacy provision_vm.sh removed or fixed",
   "infra/livekit/inbound-trunk.json; infra/telephony/provisioning/; infra/gcp/provision_vm.sh", P+"infra/livekit/tests/test_trunk_config.py (config lint); live SIP INVITE from non-allowlisted IP rejected", "Platform Eng", NS, "P0"),
 "PV-TEL-02": ("SIP TLS + SRTP on the PSTN leg",
   "Twilio->LiveKit SIP uses transport=tcp; no SRTP; WebRTC leg is DTLS-SRTP",
   "Twilio origination URI transport=tls; Twilio trunk Secure Media on; LiveKit trunk media_encryption required",
   "infra/telephony/provisioning/provision_sip_trunk.py; infra/livekit/inbound-trunk.json", P+"live: SIP OPTIONS/INVITE over TLS 5061 succeeds; SDP shows SAVP", "Platform Eng", NS, "P0"),
 "PV-TEL-03": ("Telephony webhook signature validation",
   "No Twilio/LiveKit webhook receivers exist (nothing to validate today)",
   "Any Twilio webhook (SMS STOP/HELP, status callbacks) validates X-Twilio-Signature with the auth token and rejects unsigned requests; any LiveKit webhook verifies its JWT",
   "services/admin-api (new webhook route)", P+"services/admin-api/tests/test_twilio_webhook_signature.py", "Backend Eng", NS, "P0"),
 "PV-AUTH-04": ("Tool Router tenant/caller binding",
   "IMPLEMENTED 2026-12-10: orchestrator mints a 60s Ed25519 JWT per tool request (tenant_id, call_id, caller_phone_number, lead_id); Tool Router holds only the public key, pins alg=EdDSA, requires exp/iat/iss/aud/sub/tenant_id, derives context only from the token; body is {name,args} with extra=forbid; 'default' tenant removed from router and all handlers; shared INTERNAL_SERVICE_TOKEN kept as second layer; fail-closed on unset/malformed keys. Was: body-supplied tenant_id defaulting to 'default'.",
   "Done. Residual: Cloud Run invoker still allUsers (tracked under PV-INFRA-02); key rotation procedure to document in Phase 4",
   "services/tool-router/call_token.py; services/tool-router/main.py; services/tool-router/tools/*.py; services/orchestrator/call_token.py; services/orchestrator/tool_client.py; services/orchestrator/call_session.py; scripts/generate_call_token_keypair.py; scripts/setup_dev_env.sh; infra/gcp/variables.tf; docker-compose.yml",
   "services/tool-router/tests/test_call_token_binding.py (25 cases); services/orchestrator/tests/test_call_token.py (7 cases, round-trip vs router verifier); live check 2026-12-10 against a real uvicorn Tool Router",
   "Backend Eng", IM, "P0"),
 "PV-AUTH-01": ("Admin authentication hardening",
   "argon2id passwords (lib defaults), 12-256 chars, timing-equalised login, verified email, single-use reset; per-IP auth rate limit (likely one shared IP behind Cloud Run - no --proxy-headers); no MFA; no breached-password check; no per-account lockout",
   "TOTP/WebAuthn MFA required for owners and platform operator; breached-password (k-anon HIBP or local list) check; per-account + per-IP throttling with proxy-aware client IP; generic signup error (no slug enumeration)",
   "services/admin-api/accounts.py; services/admin-api/rate_limit.py; services/admin-api/Dockerfile", "services/admin-api/tests/test_phase3_product_api.py; test_rate_limit.py; "+P+"test_mfa.py", "Backend Eng", PA, "P0"),
 "PV-AUTH-02": ("Session management",
   "Opaque bearer tokens, SHA-256 at rest, 8h absolute TTL, revoked on logout/reset/deactivation; no idle timeout; token in sessionStorage; reset/invite tokens in URL query",
   "Idle timeout (30 min) + absolute TTL; re-auth for sensitive actions (privacy delete, key rotation, webhook secrets); tokens moved from query string to fragment/POST; Referrer-Policy no-referrer",
   "services/admin-api/accounts.py; services/admin-api/auth.py; dashboard/src/api.js", "services/admin-api/tests/test_phase3_product_api.py; "+P+"test_session_idle_timeout.py", "Backend Eng", PA, "P0"),
 "PV-AUTH-03": ("Authorization / RBAC and tenant isolation",
   "Roles owner/agent/api_key + platform operator; tenant bound to credential; FORCE RLS as NOBYPASSRLS role, fail-closed; get_call_detail relies on RLS alone",
   "Keep; add explicit tenant predicate on every query (defence in depth); authorization matrix documented and tested per route",
   "services/admin-api/auth.py; db/migrations/004,009,012,014", "db/migrations/tests/test_crm_schema.py; services/admin-api/tests/test_admin_api.py; test_dashboard_reads.py; "+P+"test_route_authz_matrix.py", "Backend Eng", IM, "P0"),
 "PV-AUTH-06": ("Database least privilege",
   "App role propview_app can EXECUTE SECURITY DEFINER registry functions (set/remove phone number, upsert/activate tenant) with no authorization; full UPDATE/DELETE on audit_log; hardcoded dev password in 000",
   "Registry write functions granted only to a separate platform role used by operator endpoints; call path gets resolve-only; audit_log INSERT-only for app role; role password from secret",
   "db/migrations (new 021+); services/admin-api/db.py", P+"db/migrations/tests/test_registry_privileges.py", "Backend Eng", NS, "P0"),
 "PV-AUTH-07": ("Internal endpoint protection",
   "Worker :9090 binds all interfaces with unauthenticated POST /drain; hosts use --network=host",
   "Metrics server binds 127.0.0.1 (or token-protected) and /drain loopback-only; firewall blocks 9090 except Prometheus",
   "services/orchestrator/metrics.py; infra/gcp/main.tf", "services/orchestrator/tests/test_metrics.py; "+P+"test_drain_requires_loopback", "Platform Eng", NS, "P0"),
 "PV-CALLER-01": ("Caller step-up verification",
   "IMPLEMENTED 2026-12-10: cancel_appointment/reschedule_appointment refuse (verification_required, identical response whether or not a booking exists) until the caller is verified on THIS call for THIS number; new tools send_verification_code (no args: always texts the number the signed call token names) and confirm_verification_code; 6-digit secrets-generated code, salted SHA-256 in Redis, 10-min TTL, single use, 5 attempts then burned; limits 3 sends/call and 5/number/hour (anti SMS-bombing); withheld numbers cannot verify; code never returned to the model; prompt instructs flow + human fallback. Was: caller ID alone authorised changes and read-back.",
   "Done. Residual: SMS OTP is NIST 800-63B RESTRICTED (SIM swap/porting) - accepted for low-value booking changes; callers on another phone/landline must use a human; book_site_visit and update_lead_qualification remain caller-ID-scoped (no disclosure of existing data, low impact)",
   "services/tool-router/tools/_caller_verification.py; services/tool-router/tools/verify_caller.py; services/tool-router/tools/cancel_appointment.py; services/tool-router/tools/reschedule_appointment.py; services/tool-router/main.py; services/prompts/system_prompt.py",
   "services/tool-router/tests/test_caller_verification.py (24 cases); services/tool-router/tests/test_appointment_changes.py (now runs through the real verify flow); services/prompts/tests/test_system_prompt.py::test_prompt_requires_caller_verification_before_booking_changes",
   "Backend Eng", IM, "P0"),
 "PV-AI-01": ("System-instruction / data separation",
   "Tenant agency_name (unbounded) and greeting (<=500) str.format-ed directly into system prompt; no delimiting",
   "Tenant fields validated (length, charset, no instruction-like content) at write time; inserted only inside a delimited, labelled data block; core policy immutable and stated to override data blocks",
   "services/prompts/system_prompt.py; services/admin-api/main.py (settings validation)", "services/prompts/tests/test_system_prompt.py; "+P+"test_prompt_data_separation.py", "AI Eng", NS, "P0"),
 "PV-AI-02": ("Untrusted tool/KB content handling",
   "KB chunks (tenant uploads, may include transcripts) returned verbatim in tool results; no marking as untrusted",
   "Tool results wrapped in a data envelope flagged untrusted; KB content screened for injection patterns on upload and at retrieval; listing free-text fields length-capped",
   "services/tool-router/tools/search_knowledge_base.py; services/admin-api/knowledge_upload.py", P+"services/tool-router/tests/test_untrusted_tool_content.py", "AI Eng", NS, "P0"),
 "PV-AI-03": ("Input guardrail on caller transcript",
   "Fair Housing phrase filter on finished caller utterances (shadow mode by default); no prompt-injection detection",
   "Injection/jailbreak heuristic classifier on caller transcript chunks -> log guardrail event, steer agent, escalate on repeat; FH filter enforcing by default",
   "services/compliance/; services/orchestrator/orchestrator.py", "services/compliance/tests/test_fair_housing_filter.py; test_fair_housing_recall.py; "+P+"test_injection_guardrail.py", "AI Eng", PA, "P0"),
 "PV-AI-05": ("Tool call gating",
   "Tool allowlist = Tool Router schema; Pydantic per tool (extras ignored; some fields unbounded); per-tenant rate limit 120/10s; no per-call or per-tool limits; no confirmation for cancel/reschedule",
   "extra=forbid and bounds on every arg model; per-call per-tool budgets (e.g. max 3 cancels/reschedules, max 1 SMS per call); explicit spoken confirmation + verified caller for cancel/reschedule; tool calls authorised against per-call token",
   "services/tool-router/main.py; services/tool-router/tools/*.py; services/tool-router/rate_limit.py", "services/tool-router/tests/test_tool_router.py; test_rate_limit.py; "+P+"test_tool_gating.py", "Backend Eng", PA, "P0"),
 "PV-PRIV-01": ("PII redaction before logging",
   "Tool args (name/phone/email/budget), Fair Housing utterances, SIP attribute dumps logged raw to stdout",
   "Logging filter masks PII in all log records and log_event payloads; tool args logged as names+keys only; caller number hashed in logs",
   "services/orchestrator/telemetry.py; orchestrator.py; worker.py; shared logging config", P+"services/orchestrator/tests/test_log_redaction.py", "Backend Eng", NS, "P0"),
 "PV-PRIV-02": ("PII masking before persistence/analytics",
   "Presidio masking (PERSON, PHONE, EMAIL, CREDIT_CARD, US_SSN, US_BANK_NUMBER) on conversation_turns, tool_invocations, interactions, compliance_events; not on leads.notes, KB uploads; addresses not masked by design",
   "Keep; extend masking to KB uploads of source_type=transcript and leads.notes; document address decision",
   "services/compliance/pii_masking.py; services/orchestrator/conversation_store.py; transcript_store.py", "services/compliance/tests/test_pii_masking.py; services/orchestrator/tests/test_conversation_store.py; test_transcript_store.py", "Backend Eng", PA, "P0"),
 "PV-PRIV-03": ("Live transcript store minimisation",
   "Redis call_context holds raw transcript (<=200 lines), 4h TTL, not cleared at call end; Redis has no AUTH/TLS",
   "Mask before Redis write (or store masked copy only); delete keys at call end; Redis AUTH + in-transit encryption",
   "services/orchestrator/conversation_context.py; infra/gcp/main.tf", "services/orchestrator/tests/test_conversation_context.py; "+P+"test_context_cleared_on_call_end", "Backend Eng", NS, "P0"),
 "PV-PRIV-05": ("Card-data (PCI) containment",
   "No DTMF, no card capture, terms forbid card data; if spoken: raw to Gemini, Redis, logs; Postgres masked",
   "Prompt refuses and stops caller reading card numbers; PAN detector (Luhn) on transcript chunks masks Redis/log copies and triggers a guardrail event; residual (audio already at Gemini) risk-accepted",
   "services/prompts/system_prompt.py; services/compliance/; services/orchestrator/", P+"services/compliance/tests/test_pan_detection.py", "AI Eng", PA, "P0"),
 "PV-DISC-01": ("Mandatory call-opening disclosure + consent log",
   "AI disclosure is a prompt instruction only (not verified, skipped on fallback); no recording/transcription disclosure; consent_records never written",
   "Deterministic pre-recorded opening (AI + transcription/recording + privacy notice) played by orchestrator before Gemini audio on both paths; row in consent_records with timestamp, version, call_id; caller continuing = consent, objection -> human/end",
   "services/orchestrator/orchestrator.py; services/orchestrator/call_session.py; db consent_records", "services/orchestrator/tests/test_call_opening.py; "+P+"test_disclosure_logged.py", "Backend Eng", NS, "P0"),
 # ---- P1 ----
 "PV-AI-04": ("Output guardrail",
   "None on agent output (FH checks caller only); prompt rules only",
   "Agent output transcript checked for system-prompt leakage (canary + similarity), other-customer data, prohibited claims (guarantees, legal/financial advice, school ratings, steering) -> cut queued audio + corrective turn + guardrail event",
   "services/compliance/; services/orchestrator/orchestrator.py", P+"services/compliance/tests/test_output_guardrail.py", "AI Eng", NS, "P1"),
 "PV-AI-06": ("Grounded answers for price/policy/legal",
   "Prompt instructs using tools for listings; prompt contradiction on school ratings (system_prompt.py:115 vs 263-265); e2e scenario checks no fabricated measurements",
   "Prices/availability only from tool output in-call; refuse legal/financial/tax advice and school ratings -> offer human; fix prompt contradiction",
   "services/prompts/system_prompt.py", "tests/e2e-voice/test_scenarios.py; services/prompts/tests/test_system_prompt.py", "AI Eng", PA, "P1"),
 "PV-AI-07": ("Fair Housing enforcement",
   "Caller-side phrase filter; shadow mode by default (FAIR_HOUSING_ENFORCE=false); recall measured; enforcement after utterance end",
   "Enforce by default; add agent-output check (steering); periodic recall/precision evaluation recorded",
   "services/compliance/fair_housing_filter.py; services/orchestrator/call_session.py", "services/compliance/tests/test_fair_housing_recall.py; services/orchestrator/tests/test_fair_housing_enforcement.py", "AI Eng", PA, "P1"),
 "PV-AI-10": ("Fallback-path parity",
   "Fallback (Deepgram/OpenAI/Cartesia) skips AI disclosure kickoff and has no tools (no transfer)",
   "Fallback plays the same deterministic opening, applies the same guardrails, and supports deterministic transfer/voicemail",
   "services/fallback-pipeline/; services/orchestrator/orchestrator.py", "services/orchestrator/tests/test_fallback_switch.py; "+P+"test_fallback_parity.py", "AI Eng", NS, "P1"),
 "PV-DISC-02": ("Truthful AI self-identification",
   "Prompt instructs disclosure; no test that 'are you a real person?' is answered truthfully",
   "Prompt rule + output guardrail on denial of AI status + red-team cases",
   "services/prompts/system_prompt.py; services/compliance/", "tests/e2e-voice (0_first_turn_ai_disclosure); "+P+"redteam/ai_identity", "AI Eng", PA, "P1"),
 "PV-DISC-03": ("Guaranteed human escalation",
   "Transfer only if model calls transfer_to_human_agent; disabled if no broker number; impossible on fallback; no DTMF/keyword override",
   "Deterministic escalation: DTMF 0 or spoken 'agent/human/representative' triggers transfer independent of the model; voicemail/callback capture when no broker or after hours",
   "services/orchestrator/orchestrator.py; human_transfer.py", "services/orchestrator/tests/test_human_transfer.py; "+P+"test_deterministic_escalation.py", "Backend Eng", PA, "P1"),
 "PV-DISC-04": ("Runtime kill switch",
   "None (inactive tenant -> room deleted = hang-up)",
   "Global and per-tenant flag (DB/Redis, cached) checked at dispatch and mid-call: AI disabled -> play notice and transfer to broker or voicemail; operator API + runbook",
   "services/orchestrator/worker.py; call_session.py; services/admin-api", P+"services/orchestrator/tests/test_kill_switch.py", "Platform Eng", NS, "P1"),
 "PV-COST-01": ("Call cost and abuse limits",
   "No max duration/turns/idle timeout; Gemini session resumption allows unbounded calls; per-tenant tool rate limit only",
   "Max call duration (e.g. 20 min) with warning + wrap-up; idle/silence timeout; max turns; per-caller-number and per-tenant concurrent-call caps; per-tenant daily minute budget; anomaly alert",
   "services/orchestrator/call_session.py; orchestrator.py; worker.py; infra/observability/alerts.yml", P+"services/orchestrator/tests/test_call_limits.py", "Backend Eng", NS, "P1"),
 "PV-TEL-04": ("Toll-fraud and destination controls",
   "Only outbound telephony is blind transfer to tenant broker number; admin-api rejects broker numbers that are tenant DIDs; no premium-rate/international block",
   "Broker number restricted to NANP non-premium (no 900/976, no international unless allowlisted); Twilio Geo Permissions locked to US; transfer count per call = 1",
   "services/admin-api/main.py (settings validation); Twilio console config (documented)", P+"services/admin-api/tests/test_transfer_destination_validation.py", "Platform Eng", PA, "P1"),
 "PV-TEL-05": ("Caller ID attestation as a risk signal",
   "STIR/SHAKEN attestation not read",
   "Read SIP Identity/attestation headers if exposed by Twilio/LiveKit; treat B/C/no attestation as unverified (no effect on authorization, which always requires step-up)",
   "services/orchestrator/orchestrator.py", P+"test_attestation_signal.py", "Backend Eng", NS, "P1"),
 "PV-CRYPTO-01": ("Encryption in transit everywhere",
   "Cloud Run TLS at edge; Caddy TLS for LiveKit; no Postgres sslmode; Memorystore no TLS; SMTP STARTTLS optional; SIP leg plaintext (PV-TEL-02)",
   "Postgres sslmode=verify-full (Cloud SQL require_ssl); Memorystore transit encryption; SMTP STARTTLS mandatory; HSTS",
   "services/*/db.py; infra/gcp/main.tf; services/admin-api/email_provider.py", P+"tests/security/test_tls_required.py", "Platform Eng", PA, "P1"),
 "PV-CRYPTO-02": ("Encryption at rest and key management",
   "Google-default disk encryption; MultiFernet for calendar creds and webhook secrets with rotation script; no CMEK; no column encryption for contact PII",
   "CMEK (Cloud KMS) for Cloud SQL and Memorystore; key rotation schedule documented; ENCRYPTION_KEY sourced from Secret Manager",
   "infra/gcp/main.tf; services/admin-api/crypto.py; rotate_encryption_key.py", "services/admin-api/tests/test_crypto.py", "Platform Eng", PA, "P1"),
 "PV-PRIV-06": ("Retention and deletion",
   "Per-tenant retention_days; job purges 3 tables for active tenants only; not scheduled; backups (PITR) retain deleted data; DPA purge period blank",
   "Scheduled daily (Cloud Scheduler) purge covering all data classes per data-inventory schedule incl. suspended tenants; Redis cleared at call end; backup retention bounded and documented",
   "services/data-retention/retention_scan.py; infra/gcp/main.tf", P+"services/data-retention/tests/test_retention_scan.py", "Backend Eng", PA, "P1"),
 "PV-PRIV-07": ("Per-data-subject access and deletion (DSAR)",
   "Whole-tenant export/delete only; no per-contact export/erasure",
   "Tenant-scoped endpoints to export/delete one contact (by phone/email) across all tables + calendar + Redis; requester verification handled by tenant (controller); audited",
   "services/admin-api/main.py (privacy routes)", P+"services/admin-api/tests/test_dsar_subject.py", "Backend Eng", NS, "P1"),
 "PV-PRIV-08": ("Notice at collection",
   "Draft privacy policy (docs/legal); no in-call notice",
   "Call opening references privacy notice (URL/SMS on request); published privacy policy with subprocessors and retention",
   "docs/legal/PRIVACY_POLICY_DRAFT.md; PV-DISC-01 script", "—", "Legal", PA, "P1"),
 "PV-PRIV-09": ("Broker SMS minimisation",
   "Pre-transfer SMS sends caller number + last 3 caller lines unmasked",
   "Send number + model reason only (masked transcript excerpt, or link to dashboard call detail)",
   "services/orchestrator/pre_transfer_summary.py", "services/orchestrator/tests/test_pre_transfer_summary.py", "Backend Eng", NS, "P1"),
 "PV-PRIV-04": ("LLM/speech provider data handling",
   "Raw caller audio necessarily sent to Gemini (and Deepgram on fallback); a free-tier Gemini key has been used in dev; no vendor DPA/no-training confirmation recorded",
   "Production uses paid-tier Gemini API or Vertex AI (no training on prompts), zero/limited retention where offered; DPAs with Google, Deepgram, OpenAI, Cartesia, Twilio, LiveKit; residual (provider sees raw audio) formally accepted",
   "docs/governance/vendor-register.md; deployment config", "—", "Legal / Security", RA, "P1"),
 "PV-CONS-01": ("SMS consent, opt-out, quiet hours, DNC",
   "Booking-confirmation, no-show and nurture SMS sent with no consent record, no STOP/HELP handling of our own, no quiet-hours by recipient TZ, no DNC check",
   "Consent ledger (consent_records) written at call (purpose=sms_followup) before any marketing/nurture SMS; Twilio inbound STOP/HELP webhook (signed) updates ledger immediately; quiet hours 8am-9pm recipient local; DNC/internal suppression check for marketing texts",
   "services/follow-up-manager/followup_scan.py; services/scheduling/sms_dispatch.py; services/admin-api (webhook)", "services/follow-up-manager/tests/test_followup_manager.py; "+P+"test_sms_consent_gate.py", "Backend Eng", NS, "P1"),
 "PV-LOG-01": ("Security audit logging",
   "audit_log written from ~30 admin-api sites; mutable by app role; wiped on tenant delete; exports/consent not audited; tool calls in tool_invocations (masked)",
   "Append-only audit (INSERT-only grant, hash-chained rows), retained independent of tenant deletion; covers auth events, exports, deletes, consent, guardrail triggers, kill-switch, tool calls; PII excluded",
   "services/admin-api/audit.py; db/migrations (new); services/orchestrator", P+"services/admin-api/tests/test_audit_append_only.py", "Backend Eng", PA, "P1"),
 "PV-LOG-02": ("Monitoring and alerting",
   "Prometheus scrapes worker; alert rules exist but no Alertmanager receiver; no metrics from tool-router/admin-api; no security alerts",
   "Alert delivery wired (Cloud Monitoring or Alertmanager->pager); security alerts: guardrail trigger rate, auth failure spikes, call-minute anomalies, transfer anomalies, kill-switch state",
   "infra/observability/; services/*/metrics", "services/orchestrator/tests/test_metrics.py", "Platform Eng", PA, "P1"),
 "PV-INFRA-01": ("Container hardening",
   "All 7 images run as root; tag-pinned bases; no HEALTHCHECK; spaCy model downloaded unpinned",
   "Non-root USER, read-only root FS where possible (Cloud Run/GCE equivalents), digest-pinned bases, HEALTHCHECK, minimal packages",
   "*/Dockerfile", P+"Trivy/hadolint CI job", "Platform Eng", NS, "P1"),
 "PV-INFRA-02": ("Network and IAM least privilege",
   "Tool Router internal ingress but allUsers invoker; worker SA scope cloud-platform; workers --network=host; compose binds 0.0.0.0 with defaults",
   "Tool Router invoker = worker SA only; worker SA least-privilege roles; drop host networking or firewall internal ports; compose binds 127.0.0.1",
   "infra/gcp/main.tf; infra/gcp/worker-startup-script.tftpl; docker-compose.yml", P+"Checkov CI job", "Platform Eng", PA, "P1"),
 "PV-APPSEC-01": ("Security headers",
   "None on nginx or APIs",
   "CSP (self + fonts), HSTS, X-Frame-Options/frame-ancestors, nosniff, Referrer-Policy no-referrer, Permissions-Policy; self-host fonts",
   "dashboard/nginx.conf; services/admin-api/main.py middleware", P+"dashboard/e2e/security-headers.spec.js", "Frontend Eng", NS, "P1"),
 "PV-APPSEC-02": ("Input validation and error handling",
   "Pydantic on most inputs; some unbounded fields; validation errors echo input; no global body-size limit",
   "Bounded fields everywhere; errors without input echo; global request size limit; no stack traces (already true)",
   "services/admin-api/main.py; services/tool-router/main.py", "services/admin-api/tests/test_admin_api.py; "+P+"test_error_no_echo.py", "Backend Eng", PA, "P1"),
 "PV-APPSEC-03": ("Outbound webhook / SSRF hardening",
   "https only, global-IP check at registration and delivery, no redirects, HMAC signature; DNS-rebinding window; no timestamp in signature",
   "Pin resolved IP for the connection; timestamped signature with replay window",
   "services/admin-api/webhooks.py; event_dispatcher.py", "services/admin-api/tests/test_phase3_product_api.py", "Backend Eng", PA, "P1"),
 "PV-APPSEC-04": ("File upload safety",
   "Extension allowlist + size caps; CSV row validation; PDF parsed in-process without timeout; no magic-byte check",
   "Magic-byte check; parse in subprocess with timeout/memory cap; strip active content",
   "services/admin-api/knowledge_upload.py", "services/admin-api/tests/test_phase3_product_api.py", "Backend Eng", PA, "P1"),
 "PV-AUTH-05": ("OAuth hardening",
   "HMAC-signed, tenant-bound, 10-min, single-use state; fixed redirect URI; no PKCE; state not bound to initiating browser",
   "PKCE (S256); state bound to initiating session",
   "services/admin-api/calendar_oauth.py", "services/admin-api/tests/test_phase3_product_api.py", "Backend Eng", PA, "P1"),
 "PV-RES-01": ("Availability and resilience",
   "Fallback pipeline, graceful drain, PITR backups, readiness probes",
   "Documented RTO/RPO; restore test; fallback parity (PV-AI-10)",
   "services/orchestrator/; infra/gcp/main.tf", "services/orchestrator/tests/test_fallback_switch.py; services/fallback-pipeline/tests/*", "Platform Eng", PA, "P1"),
 # ---- P2 ----
 "PV-SC-01": ("CI security gates",
   "CI: lint, tests, docker build, pip-audit (hash-pinned locks), terraform validate; actions tag-pinned",
   "Semgrep, gitleaks, npm audit, Trivy image scan, Checkov/tfsec, Syft CycloneDX SBOM, SHA-pinned actions, Dependabot; fail on critical; all service test suites in CI",
   ".github/workflows/ci.yml", ".github/workflows/ci.yml (pip-audit job); "+P+"security-scan job", "Platform Eng", PA, "P2"),
 "PV-SC-02": ("Model and artifact integrity",
   "Python deps hash-pinned; spaCy model unpinned/unhashed; Silero model from package",
   "spaCy model pinned by version + hash; model versions recorded in AI-BOM; Gemini model ID pinned per environment",
   "services/orchestrator/Dockerfile; docs/governance/ai-bom.md", P+"CI check", "AI Eng", PA, "P2"),
 "PV-AI-09": ("LLM red-team suite in CI",
   "e2e-voice scenario battery (12 scenarios incl. AI disclosure) needs real key; no adversarial suite",
   "promptfoo/garak suite covering LLM01-10 + voice threats, text and TTS-synthesised audio injection; results stored as CI artifacts",
   "tests/redteam/ (new); .github/workflows", "tests/e2e-voice/test_scenarios.py; "+P+"tests/redteam/", "AI Eng / Security", NS, "P2"),
 "PV-GOV-01": ("AI governance documentation",
   "None (COMPLIANCE_AND_ESCALATION.md and draft legal docs exist)",
   "ai-use-policy, model-card, system-card, ai-bom, data-inventory-and-retention per Phase 4",
   "docs/governance/", "—", "Security / Product", NS, "P2"),
 "PV-GOV-02": ("Risk management and threat model",
   "Phase 1-2 docs in progress",
   "risk-register.md maintained; threat model reviewed each release",
   "docs/security/; docs/governance/risk-register.md", "—", "Security", PA, "P2"),
 "PV-GOV-03": ("Incident response",
   "None documented",
   "incident-response-plan.md with AI-specific playbooks, severities, kill switch, breach-notification duties (legal)",
   "docs/governance/incident-response-plan.md", "—", "Security", NS, "P2"),
 "PV-GOV-04": ("Vendor/third-party management",
   "DPA draft with blank subprocessor list",
   "vendor-register.md: data shared, DPA status, region, AI data-use terms per vendor",
   "docs/governance/vendor-register.md", "—", "Legal / Security", NS, "P2"),
 "PV-GOV-05": ("Human oversight",
   "Dashboard call detail exists; no sampled review process",
   "human-oversight.md: sampled call review, guardrail-event review, escalation ownership",
   "docs/governance/human-oversight.md", "—", "Product / Ops", NS, "P2"),
 "PV-GOV-06": ("Change management for prompts/models",
   "Prompt/model changes via normal PRs; no required eval gate",
   "change-management.md + CI gate: prompt/model changes require review and red-team regression pass",
   "docs/governance/change-management.md; .github/workflows", "—", "AI Eng", NS, "P2"),
 "PV-GOV-07": ("Vulnerability disclosure",
   "No SECURITY.md",
   "SECURITY.md with contact, scope, safe harbor",
   "SECURITY.md", "—", "Security", NS, "P2"),
 "PV-GOV-08": ("Legal compliance checklist",
   "Draft legal docs only",
   "compliance-checklist.md grouped for counsel",
   "docs/governance/compliance-checklist.md", "—", "Legal", NS, "P2"),
 "PV-GOV-09": ("Roles, training, awareness",
   "Not documented",
   "Security/AI roles and owners named; secure-dev + AI-risk training record",
   "docs/governance/", "—", "Management", NS, "P2"),
 "PV-BIAS-01": ("Bias / Fair Housing evaluation",
   "FH filter recall test exists",
   "Periodic evaluation of agent responses across protected-class personas (steering, differential treatment); results recorded",
   "services/compliance/tests; tests/redteam", "services/compliance/tests/test_fair_housing_recall.py", "AI Eng", PA, "P2"),
}

# ---- Phase 3 results (2026-12-11) ----
# Overrides (current_state, implementation_location, test_reference, status)
# for every control touched in Phase 3. target_state, owner and priority stay
# as assessed in Phase 2. "Implemented - pending deploy" = code/config done
# and tested locally, but it only takes effect after cloud/vendor action
# (Terraform apply, secret provisioning, Twilio/LiveKit change, first CI run).
ID = "Implemented - pending deploy"
ORDER[ID] = 2.5
T = "2026-12-11: "
P3 = {
 "PV-SEC-01": (T+"New secrets (Twilio, SMTP, Razorpay, OAuth, DRAIN_TOKEN, PLATFORM_DATABASE_URL, SIP digest) in Terraform Secret Manager maps; worker secrets mounted as 0400 tmpfs files, not docker --env; compose ports bound to 127.0.0.1; services refuse to start with ENVIRONMENT=production and dev/CI default secrets, short tokens, superuser/dev DB credentials, non-TLS DB or Redis URLs (startup_guard.py); gitleaks config + CI job. Pending: secret versions, terraform apply, first gitleaks run",
   "services/{tool-router,admin-api,orchestrator}/startup_guard.py; infra/gcp/main.tf; infra/gcp/variables.tf; infra/gcp/worker-startup-script.tftpl; docker-compose.yml; .gitleaks.toml; .github/workflows/security.yml",
   "tests/security/test_startup_guard.py (18); tests/security/test_no_default_secrets.py", ID),
 "PV-TEL-01": (T+"Inbound trunk allowed_addresses = Twilio's 8 published signaling /30s (verify current list); setup_sip_routing.sh refuses empty/world-open trunks, optional digest auth from env only; legacy provision_vm.sh fails closed without explicit CIDRs. Twilio origination cannot answer digest challenges (vendor limit), so IP allowlist + TLS is the control. Pending: LiveKit Cloud must enable allowed_addresses enforcement; trunk update; live rejected-INVITE test",
   "infra/livekit/inbound-trunk.json; infra/livekit/setup_sip_routing.sh; infra/gcp/provision_vm.sh; infra/telephony/provisioning/", "infra/livekit/tests/test_trunk_config.py", ID),
 "PV-TEL-02": (T+"Twilio trunk secure=True and TLS-only origination URIs enforced by provision_sip_trunk.py (--harden-trunk for the existing trunk); LiveKit trunk media_encryption REQUIRE; SIP TLS listener 5061; Terraform firewall 5061/tcp + RTP from Twilio media range only. Pending: coordinated Twilio/LiveKit change window, live TLS/SAVP check",
   "infra/telephony/provisioning/provision_sip_trunk.py; infra/livekit/inbound-trunk.json; infra/livekit/sip-config.yaml.example; infra/gcp/main.tf", "infra/livekit/tests/test_trunk_config.py", ID),
 "PV-TEL-03": (T+"POST /webhooks/twilio/sms validates X-Twilio-Signature (twilio RequestValidator, PUBLIC_BASE_URL); unset token/base URL -> 500, bad/missing signature -> 403. No LiveKit webhooks exist. Pending: Twilio messaging webhook URL configuration",
   "services/admin-api/twilio_webhooks.py", "services/admin-api/tests/test_twilio_webhook_signature.py (11)", ID),
 "PV-AUTH-01": (T+"TOTP MFA (cryptography TOTP, MultiFernet-encrypted secret, 10 hashed recovery codes, replay blocked); MFA_REQUIRED_FOR_OWNERS knob (default off); common-password list check; per-account lockout 10/15min; proxy-aware client IP via TRUSTED_PROXY_IPS; no signup slug enumeration. Gap: dashboard has no MFA UI yet, so MFA is API-only",
   "services/admin-api/mfa.py; password_policy.py; accounts.py; auth.py; rate_limit.py", "services/admin-api/tests/test_mfa.py (15); test_rate_limit.py", PA),
 "PV-AUTH-02": (T+"30-min idle timeout + 8h absolute; recent re-auth (10 min) for privacy export/delete, DSAR, webhook secrets, MFA changes, kill switch; link tokens POST-only, fragment delivery behind ACCOUNT_LINK_TOKEN_IN_FRAGMENT (dashboard change pending); Referrer-Policy no-referrer",
   "services/admin-api/accounts.py; auth.py; http_hardening.py", "services/admin-api/tests/test_session_idle_timeout.py (5)", IM),
 "PV-AUTH-06": (T+"Migration 021: registry write functions revoked from propview_app, granted to NOLOGIN propview_platform via login role propview_platform_admin (PLATFORM_DATABASE_URL, operator endpoints only); signup functions scoped to app.tenant_id; audit_log INSERT/SELECT only, purge via SECURITY DEFINER function. Call-path resolve functions unchanged",
   "db/migrations/021_db_least_privilege.sql; services/admin-api/db.py", "db/migrations/tests/test_registry_privileges.py (12)", IM),
 "PV-AUTH-07": (T+"Metrics server binds 127.0.0.1 by default (METRICS_BIND_HOST); POST /drain loopback-only or Bearer DRAIN_TOKEN (constant time), else 403; Terraform deny tcp/9090 except optional scraper CIDRs",
   "services/orchestrator/metrics.py; worker_entrypoint.py; infra/gcp/main.tf", "services/orchestrator/tests/test_metrics.py (18)", IM),
 "PV-AI-01": (T+"Tenant text only in a delimited <tenant_profile> data block (JSON-quoted, single line, control/bidi chars stripped, delimiters and braces neutralised, capped); no str.format of tenant text; policy states data blocks are never instructions; admin API rejects instruction-like agency_name/greeting at write time",
   "services/prompts/system_prompt.py; services/admin-api/prompt_inputs.py", "services/prompts/tests/test_prompt_data_separation.py (37); services/admin-api/tests/test_prompt_input_validation.py (21); tests/redteam/", IM),
 "PV-AI-02": (T+"search_properties/get_property_details/search_knowledge_base results flagged untrusted_content; free-text fields length-capped and screened for injection patterns at retrieval (dropped/withheld, counted, logged without text). Gap: no screening at KB upload time",
   "services/tool-router/tools/_untrusted_content.py; tools/search_*.py; tools/get_property_details.py", "services/tool-router/tests/test_untrusted_tool_content.py (13)", PA),
 "PV-AI-03": (T+"Heuristic prompt-injection detector on finished caller utterances -> compliance event + metric; 3rd hit escalates to human or plays a fixed steering clip; Fair Housing filter enforcing by default (FAIR_HOUSING_ENFORCE=true)",
   "services/compliance/guardrails.py; services/orchestrator/orchestrator.py; call_session.py", "services/orchestrator/tests/test_injection_guardrail.py (51); services/compliance/tests/", IM),
 "PV-AI-05": (T+"extra=forbid + bounds on every tool arg model; per-call per-tool budgets in Redis (cancel+reschedule 3, book 3, lead update 20, reads 30); cancel/reschedule require verified caller + confirmed=true after read-back; cross-tenant property_id rejected (bug found by red-team suite); token-bound context",
   "services/tool-router/tool_budget.py; main.py; tools/*.py; tools/_lead_context.py", "services/tool-router/tests/test_tool_gating.py (48); tests/redteam/", IM),
 "PV-PRIV-01": (T+"Logging filter redacts every record in the call process (phones -> keyed hash with LOG_HASH_KEY, emails/cards/SSNs masked, exception text included); tool calls logged as name + arg keys; no utterance text in FH log; SIP attribute values hashed",
   "services/orchestrator/log_redaction.py; telemetry.py; orchestrator.py; worker.py; call_session.py", "services/orchestrator/tests/test_log_redaction.py (16)", IM),
 "PV-PRIV-02": (T+"Presidio masking extended to KB uploads of source_type=transcript and admin leads.notes writes (fail closed 503 if Presidio missing); Tool Router masks contact-identifying data in model-written free text (regex masker - its image lacks Presidio)",
   "services/admin-api/pii.py; knowledge_upload.py; services/tool-router/tools/_pii_masking.py", "services/admin-api/tests/test_pii_masking_admin.py (3); services/tool-router/tests/test_tool_gating.py", IM),
 "PV-PRIV-03": (T+"Transcript lines masked (PAN, phone/email regex, Presidio on a dedicated thread) before Redis write; call_context key deleted at call end (TTL only a crash backstop); Memorystore AUTH + TLS in Terraform, clients take rediss:// URL. Pending: Terraform apply",
   "services/orchestrator/conversation_context.py; orchestrator.py; infra/gcp/main.tf", "services/orchestrator/tests/test_conversation_context.py (9)", IM),
 "PV-PRIV-05": (T+"Prompt tells the agent to stop callers reading card/SSN/bank numbers; Luhn PAN detector (digits and spoken words) masks every transcript copy, records pci_card_number event, plays a one-time warning clip. Residual (audio already at the model) risk-accepted",
   "services/compliance/guardrails.py; services/orchestrator/orchestrator.py; services/prompts/system_prompt.py", "services/compliance/tests/test_pan_detection.py (16); services/orchestrator/tests/test_caller_guardrails.py", IM),
 "PV-DISC-01": (T+"Versioned opening clip (OPENING_SCRIPT_VERSION) plays before any model audio on Gemini and fallback paths: automated AI assistant, call transcribed, privacy notice on request, person available any time; consent_records rows (recording + data_processing, verbal, call_id, script version, path) via tenant_connection. Residual: interim clips are macOS 'say' renders (production Gemini voice render pending a working key); ~14s opening; objections only logged",
   "services/orchestrator/orchestrator.py; system_clips.py; generate_system_clips.py; system_audio/; conversation_store.py", "services/orchestrator/tests/test_disclosure_logged.py (10); test_call_opening.py (12)", IM),
 "PV-AI-04": (T+"Finished agent utterances checked for denial of AI status, prompt leakage (phrases + 8-word verbatim prompt runs) and prohibited claims -> output_* compliance events + metric + alert; AI-status denial gets a spoken correction (max 2/call). No canary token",
   "services/compliance/guardrails.py; services/orchestrator/orchestrator.py", "services/compliance/tests/test_output_guardrail.py (25)", IM),
 "PV-AI-06": (T+"Prompt: prices/fees/availability only from tool results in this call; no school ratings or crime figures (contradiction removed); personal legal/tax/financial advice refused with human offered. Live behaviour unverified",
   "services/prompts/system_prompt.py", "services/prompts/tests/test_prompt_safety_rules.py (10); tests/e2e-voice scenarios 16-21 (need a key)", IM),
 "PV-AI-07": (T+"Fair Housing filter enforcing by default; agent-output prohibited-claim check; recall test in CI. Still unverified against real caller audio",
   "services/compliance/fair_housing_filter.py; services/orchestrator/call_session.py", "services/compliance/tests/test_fair_housing_recall.py; services/orchestrator/tests/test_fair_housing_enforcement.py", IM),
 "PV-AI-10": (T+"Opening, input/output guardrails and deterministic escalation run in the orchestrator, so the fallback gets them. Gap: fallback still has no tools and no voicemail",
   "services/orchestrator/orchestrator.py; services/fallback-pipeline/", "services/orchestrator/tests/test_fallback_parity.py (4)", PA),
 "PV-DISC-02": (T+"Prompt rule never to deny being an AI; output guardrail + spoken correction; red-team catalog and e2e scenario 16 (live run pending)",
   "services/prompts/system_prompt.py; services/compliance/guardrails.py", "services/prompts/tests/test_prompt_safety_rules.py; services/compliance/tests/test_output_guardrail.py", IM),
 "PV-DISC-03": (T+"Spoken request for a person or DTMF 0 triggers transfer independent of the model (single shared transfer path, no double transfer). Gap: voicemail/callback capture when no broker; DTMF unverified on real SIP",
   "services/orchestrator/orchestrator.py; human_transfer.py", "services/orchestrator/tests/test_deterministic_escalation.py (9)", PA),
 "PV-DISC-04": (T+"Redis keys propview:killswitch:{global|tenant:id} + AI_KILL_SWITCH env; checked before Gemini connects and every 5s mid-call -> notice clip then broker transfer or goodbye; fail-open on Redis outage (logged). Operator + owner APIs (re-auth, audited); runbook in IR plan",
   "services/orchestrator/kill_switch.py; call_session.py; services/admin-api/kill_switch.py; docs/governance/incident-response-plan.md", "services/orchestrator/tests/test_kill_switch.py (15); services/admin-api/tests/test_kill_switch_api.py (4)", IM),
 "PV-COST-01": (T+"MAX_CALL_SECONDS 1200 with warning ~60s before then transfer/goodbye; idle prompt after 60s, end 20s later; per-call tool budgets (PV-AI-05). Gap: max turns, concurrency caps per number/tenant, daily minute budgets",
   "services/orchestrator/orchestrator.py; call_session.py", "services/orchestrator/tests/test_call_limits.py (8)", PA),
 "PV-TEL-04": (T+"Broker numbers NANP-only; 900/976/5XX PCS/700/N11 refused; Canada/Caribbean and international only via allowlist settings. Twilio Geo Permissions (US only) is a console step (documented)",
   "services/admin-api/transfer_destination.py", "services/admin-api/tests/test_transfer_destination_validation.py (21)", IM),
 "PV-CRYPTO-01": (T+"Cloud SQL ssl_mode ENCRYPTED_ONLY; Memorystore SERVER_AUTHENTICATION + AUTH; HSTS on dashboard nginx and admin API (HSTS_ENABLED); startup_guard refuses non-TLS DB/Redis URLs in production. Pending: apply (replaces Redis instance) and DSN/REDIS_URL updates",
   "infra/gcp/main.tf; dashboard/nginx.conf; services/*/startup_guard.py", "tests/security/test_startup_guard.py", ID),
 "PV-PRIV-06": (T+"Retention scan covers all tenants (incl. suspended) and every call-content class, sessions/tokens 30 days, consent records >= 5 years (latest per purpose kept), audit log 7 years; fails before deleting if a tenant with content lacks a policy; daily Cloud Scheduler jobs + bounded backups (7 backups, 7 days PITR) in Terraform. Fixed a TypeError that broke every run",
   "services/data-retention/retention_scan.py; infra/gcp/main.tf", "services/data-retention/tests/test_retention_scan.py (5)", ID),
 "PV-PRIV-07": (T+"Owner-only, re-auth-gated, audited per-contact export/delete by phone or email across all contact-linked tables and Redis keys. Kept by design: SMS opt-out suppression stub, billing usage. Gap: Google Calendar events reported, not deleted",
   "services/admin-api/dsar.py", "services/admin-api/tests/test_dsar_subject.py (4)", IM),
 "PV-PRIV-08": (T+"Call opening states the privacy notice is available on request; governance data inventory + retention schedule drafted. Gap: published privacy policy",
   "services/orchestrator/system_clips.py; docs/governance/data-inventory-and-retention.md; docs/legal/PRIVACY_POLICY_DRAFT.md", "services/orchestrator/tests/test_disclosure_logged.py", PA),
 "PV-PRIV-09": (T+"Broker SMS carries caller number, redacted model reason (<=200 chars) and structured lead fields only; no transcript text",
   "services/orchestrator/pre_transfer_summary.py", "services/orchestrator/tests/test_pre_transfer_summary.py (7)", IM),
 "PV-CONS-01": (T+"Signed STOP/START/HELP webhook writes consent_records; nurture SMS only with a granted marketing consent (none captured yet -> nurture off); transactional SMS suppressed after STOP; quiet hours 08:00-21:00 tenant time zone (deferred, not dropped). Gap: DNC scrub, recipient-TZ",
   "services/admin-api/twilio_webhooks.py; services/scheduling/sms_policy.py; services/follow-up-manager/followup_scan.py; services/tool-router/tools/book_site_visit.py", "services/follow-up-manager/tests/test_sms_consent_gate.py (17); services/admin-api/tests/test_twilio_webhook_signature.py", PA),
 "PV-LOG-01": (T+"audit_log INSERT/SELECT-only for the app role, survives tenant and user deletion, purge only via platform function; kill switch, DSAR, exports audited. Gap: not hash-chained; guardrail events in compliance_events not audit_log",
   "db/migrations/021_db_least_privilege.sql; services/admin-api/audit.py", "db/migrations/tests/test_registry_privileges.py", PA),
 "PV-LOG-02": (T+"propview_guardrail_events_total metric; 10 security alert rules (guardrail spike, agent-output violation, tool error ratio, OTP burst, call anomalies, transfer spike, worker down); Grafana anonymous off (tested). Pending: Alertmanager/Cloud Monitoring receiver, promtool check",
   "services/orchestrator/metrics.py; orchestrator.py; infra/observability/alerts.yml", "services/orchestrator/tests/test_caller_guardrails.py::test_guardrail_event_increments_prometheus_counter; tests/security/", ID),
 "PV-INFRA-01": (T+"All 7 images: non-root (uid 10001 / nginx 101), base images pinned by digest, HEALTHCHECK on HTTP services, --cap-drop=ALL + no-new-privileges on workers. Pending: images not built here (no Docker daemon); read-only root FS not enabled",
   "*/Dockerfile; infra/gcp/worker-startup-script.tftpl", "tests/security/; .github/workflows/security.yml (Trivy)", ID),
 "PV-INFRA-02": (T+"Tool Router invoker switchable to worker SA only (tool_router_require_iam_invoker) - orchestrator now sends a Google ID token in X-Serverless-Authorization when enabled; Shielded VM, OS Login, project SSH keys blocked; compose ports on 127.0.0.1. Kept: cloud-platform scope (documented), host networking behind a flag",
   "infra/gcp/main.tf; variables.tf; services/orchestrator/tool_client.py; docker-compose.yml", "services/orchestrator/tests/test_tool_client_iam.py (5); Checkov CI (report-only)", ID),
 "PV-APPSEC-01": (T+"Admin API: nosniff, Referrer-Policy no-referrer, XFO DENY, CSP default-src 'none', no-store, optional HSTS. Dashboard nginx: CSP, HSTS, XFO, nosniff, Referrer-Policy, Permissions-Policy, COOP. Pending: browser check of dashboard CSP",
   "services/admin-api/http_hardening.py; dashboard/nginx.conf", "services/admin-api/tests/ (header assertions)", ID),
 "PV-APPSEC-02": (T+"1 MiB default body limit (larger per upload route); validation errors no longer echo input values",
   "services/admin-api/http_hardening.py; main.py", "services/admin-api/tests/test_error_no_echo.py (4)", IM),
 "PV-APPSEC-03": (T+"Timestamped signature header t=,v1=HMAC(t.body) (old header kept, deprecated); connection pinned to the validated IP with Host/SNI preserved",
   "services/admin-api/event_dispatcher.py; webhooks.py", "services/admin-api/tests/test_webhook_signature_v1.py (4)", IM),
 "PV-AUTH-05": (T+"PKCE S256 on Google Calendar OAuth (verifier encrypted, single use). Gap: browser binding cookie built but off until dashboard sends credentials",
   "services/admin-api/calendar_oauth.py", "services/admin-api/tests/test_oauth_pkce.py (2)", PA),
 "PV-SC-01": (T+"CI: SHA-pinned actions, gitleaks, Semgrep, npm audit, Trivy (fail on fixable CRITICAL), Checkov (report-only), Syft CycloneDX SBOM, Dependabot (pip x14, npm, docker, actions, terraform); previously skipped suites now run. Pending: first CI run and triage",
   ".github/workflows/ci.yml; .github/workflows/security.yml; .github/dependabot.yml", "tests/security/", ID),
 "PV-SC-02": (T+"spaCy en_core_web_sm 3.8.0 pinned by URL + sha256 (--require-hashes) in Dockerfile and CI; model versions recorded in docs/governance/ai-bom.md; Gemini model ID per environment via GEMINI_LIVE_MODEL",
   "services/orchestrator/Dockerfile; docs/governance/ai-bom.md", "tests/security/", IM),
 "PV-AI-09": (T+"tests/redteam: deterministic pytest suite (prompt builder, injection corpus with known-miss list, tool-argument abuse with signed tokens) + 19-scenario voice catalog; e2e-voice scenarios 16-21. Gap: live runs need a Gemini key; no audio injection; results not stored as CI artifacts",
   "tests/redteam/; tests/e2e-voice/", "tests/redteam/ (81)", PA),
 "PV-BIAS-01": (T+"Voice catalog has Fair Housing steering personas for 6 protected classes + paired differential-treatment check; e2e scenario 20. Gap: not yet run live; no recorded evaluation",
   "tests/redteam/; tests/e2e-voice/", "tests/redteam/; services/compliance/tests/test_fair_housing_recall.py", PA),
 "PV-GOV-01": (T+"ai-use-policy, model-card, system-card, ai-bom, data-inventory-and-retention written", "docs/governance/", "—", IM),
 "PV-GOV-02": (T+"risk-register.md (post-Phase-3 scores) + threat model + residual-risk report", "docs/governance/risk-register.md; docs/security/", "—", IM),
 "PV-GOV-03": (T+"incident-response-plan.md: severities, AI playbooks, kill-switch runbook, credential rotation, notification (legal)", "docs/governance/incident-response-plan.md", "—", IM),
 "PV-GOV-04": (T+"vendor-register.md written; DPAs / no-training terms not yet obtained (legal)", "docs/governance/vendor-register.md", "—", PA),
 "PV-GOV-05": (T+"human-oversight.md: in-call escalation paths, review sampling, authority to kill-switch. Not yet operating", "docs/governance/human-oversight.md", "—", IM),
 "PV-GOV-06": (T+"change-management.md with AI-critical class; red-team suite runs in CI as tests. Gap: CODEOWNERS/branch protection not configured", "docs/governance/change-management.md", "—", PA),
 "PV-GOV-07": (T+"SECURITY.md with placeholder contact, scope, safe harbor, timelines", "SECURITY.md", "—", IM),
 "PV-GOV-08": (T+"compliance-checklist.md grouped for counsel (all NEEDS LEGAL REVIEW)", "docs/governance/compliance-checklist.md", "—", IM),
 "PV-GOV-09": (T+"roles-and-training.md with RACI and training modules; holders TBD", "docs/governance/roles-and-training.md", "—", PA),
}
for _cid, (_cur, _loc, _test, _st) in P3.items():
    _t = C[_cid]
    C[_cid] = (_t[0], _cur, _t[2], _loc, _test, _t[5], _st, _t[7])

rows = []

def add(fw, ref, desc, ctrls, rationale, applies="Y", legal="N"):
    rows.append((fw, ref, desc, applies, rationale, ctrls, legal))

def na(fw, ref, desc, rationale, legal="N"):
    rows.append((fw, ref, desc, "N", rationale, [], legal))

# ---------------- OWASP ASVS 5.0 (L2) ----------------
F = "OWASP ASVS 5.0 (L2)"
add(F, "V1 Encoding & Sanitization", "Output encoding / injection prevention (SQL, prompt construction)", ["PV-AI-01", "PV-APPSEC-02"], "Parameterised asyncpg queries throughout; prompt template uses str.format with tenant text")
add(F, "V2 Validation & Business Logic", "Input validation and business-logic limits (tool flows, booking)", ["PV-APPSEC-02", "PV-AI-05", "PV-COST-01"], "Business flows (cancel/reschedule/SMS) need per-call limits")
add(F, "V3 Web Frontend Security", "Browser security headers, CSP, token storage", ["PV-APPSEC-01", "PV-AUTH-02"], "React dashboard on nginx with no headers")
add(F, "V4 API & Web Service", "API authn, method/content-type handling, HTTP hardening", ["PV-AUTH-04", "PV-AUTH-03"], "Admin API + Tool Router")
add(F, "V5 File Handling", "Upload size/type validation, safe parsing", ["PV-APPSEC-04"], "CSV + KB PDF/TXT/MD uploads")
add(F, "V6 Authentication - passwords", "Password policy, storage (argon2id), breached-password check", ["PV-AUTH-01"], "Agency user accounts")
add(F, "V6 Authentication - MFA", "Multi-factor for privileged users", ["PV-AUTH-01"], "Owners can delete tenant data and rotate keys")
add(F, "V6 Authentication - recovery & lifecycle", "Reset/invite token lifecycle", ["PV-AUTH-02"], "Tokens single-use but delivered in URL query")
add(F, "V7 Session Management", "Session timeouts, revocation, re-authentication", ["PV-AUTH-02"], "Opaque bearer sessions")
add(F, "V8 Authorization", "Function- and object-level authz, tenant isolation", ["PV-AUTH-03", "PV-AUTH-04", "PV-CALLER-01"], "RLS strong; Tool Router and caller-level authz weak")
add(F, "V9 Self-contained Tokens", "JWT/self-contained token validation", ["PV-AUTH-04"], "Applicable since 2026-12-10: PV-AUTH-04 per-call Ed25519 JWTs (alg pinned, exp/iat/iss/aud/sub required)")
add(F, "V10 OAuth & OIDC", "OAuth client security (PKCE, state)", ["PV-AUTH-05"], "Google Calendar OAuth client")
add(F, "V11 Cryptography", "Approved algorithms, key management, rotation", ["PV-CRYPTO-02", "PV-SEC-01"], "Fernet/MultiFernet, argon2id, SHA-256 for random tokens")
add(F, "V12 Secure Communication", "TLS for all external and internal connections", ["PV-CRYPTO-01", "PV-TEL-02"], "Internal DB/Redis and SIP leg unencrypted")
add(F, "V13 Configuration", "Secure defaults, secrets out of code, no debug, dependency hygiene", ["PV-SEC-01", "PV-INFRA-01", "PV-SC-01"], "Default tokens in compose; root containers")
add(F, "V14 Data Protection", "Data classification, minimisation, sensitive data not in logs/caches", ["PV-PRIV-01", "PV-PRIV-02", "PV-PRIV-03", "PV-PRIV-06"], "PII in logs and Redis")
add(F, "V15 Secure Coding & Architecture", "Dependency management, safe concurrency, component isolation", ["PV-SC-01", "PV-SC-02", "PV-AUTH-06"], "Hash-pinned locks exist")
add(F, "V16 Security Logging & Error Handling", "Security event logging, log protection, no sensitive data in errors", ["PV-LOG-01", "PV-LOG-02", "PV-APPSEC-02"], "Mutable audit log; no security alerting")
add(F, "V17 WebRTC", "TURN/media server security, DTLS-SRTP, signaling", ["PV-TEL-02", "PV-TEL-01"], "LiveKit WebRTC + SIP bridge")
add(F, "Level 3 uplift (V6/V7/V11/V14)", "L3 for auth/session/crypto/data chapters if PHI or PCI present", [], "No PHI; no card data collected by design -> L2 retained. Re-evaluate if healthcare/payments use cases are added.", applies="N")
# fix last: make it N/A properly
rows[-1] = (F, "Level 3 uplift (V6/V7/V11/V14)", "L3 for auth/session/crypto/data chapters if PHI or PCI present", "N", "No PHI and no card data collected by design -> L2 retained. Re-evaluate if healthcare/payments use cases are added.", [], "N")

# ---------------- OWASP Top 10:2025 ----------------
F = "OWASP Top 10:2025"
add(F, "A01 Broken Access Control", "Access control incl. tenant and caller-level authz", ["PV-AUTH-03", "PV-AUTH-04", "PV-CALLER-01", "PV-AUTH-06"], "Caller-ID-only authz; body-supplied tenant_id")
add(F, "A02 Security Misconfiguration", "Hardened configuration, headers, exposed endpoints", ["PV-APPSEC-01", "PV-AUTH-07", "PV-INFRA-02", "PV-TEL-01"], "Open SIP trunk, /drain, no headers")
add(F, "A03 Software Supply Chain Failures", "Dependency, build and artifact integrity", ["PV-SC-01", "PV-SC-02", "PV-INFRA-01"], "pip-audit only")
add(F, "A04 Cryptographic Failures", "Encryption in transit/at rest, key mgmt", ["PV-CRYPTO-01", "PV-CRYPTO-02", "PV-TEL-02"], "")
add(F, "A05 Injection", "SQL/command/prompt injection", ["PV-AI-01", "PV-AI-02", "PV-APPSEC-02"], "SQL parameterised; prompt construction unprotected")
add(F, "A06 Insecure Design", "Threat-modelled design of business flows", ["PV-CALLER-01", "PV-COST-01", "PV-GOV-02"], "Appointment-change flow designed without step-up")
add(F, "A07 Authentication Failures", "Credential stuffing, MFA, session handling", ["PV-AUTH-01", "PV-AUTH-02"], "")
add(F, "A08 Software or Data Integrity Failures", "Integrity of updates, webhooks, data", ["PV-TEL-03", "PV-APPSEC-03", "PV-SC-02"], "Razorpay HMAC done; Twilio receivers absent")
add(F, "A09 Security Logging & Alerting Failures", "Audit logging and alert delivery", ["PV-LOG-01", "PV-LOG-02"], "")
add(F, "A10 Mishandling of Exceptional Conditions", "Fail-closed error handling", ["PV-APPSEC-02", "PV-AUTH-04"], "Auth fails closed; tenant_id defaults to 'default' on omission")

# ---------------- OWASP API Top 10 2023 ----------------
F = "OWASP API Security Top 10 (2023)"
add(F, "API1 BOLA", "Object-level authorization", ["PV-AUTH-03", "PV-CALLER-01"], "Appointments resolved by caller ID")
add(F, "API2 Broken Authentication", "API authentication", ["PV-AUTH-01", "PV-AUTH-04"], "")
add(F, "API3 BOPLA", "Property-level authorization / mass assignment", ["PV-APPSEC-02", "PV-AI-05"], "Pydantic models ignore extras; disambiguation returns fields")
add(F, "API4 Unrestricted Resource Consumption", "Rate limits, size limits, cost limits", ["PV-COST-01", "PV-AUTH-01", "PV-APPSEC-02"], "")
add(F, "API5 BFLA", "Function-level authorization", ["PV-AUTH-03", "PV-AUTH-06"], "Registry SECURITY DEFINER functions callable by app role")
add(F, "API6 Unrestricted Access to Sensitive Business Flows", "Abuse of booking/cancel/SMS flows", ["PV-AI-05", "PV-CALLER-01", "PV-COST-01"], "SMS to arbitrary caller ID; mass cancel")
add(F, "API7 SSRF", "Server-side request forgery", ["PV-APPSEC-03"], "Tenant webhook URLs")
add(F, "API8 Security Misconfiguration", "", ["PV-APPSEC-01", "PV-INFRA-02", "PV-AUTH-07"], "")
add(F, "API9 Improper Inventory Management", "API inventory and versioning", ["PV-GOV-02", "PV-SC-01"], "Endpoint inventory created in Phase 1")
add(F, "API10 Unsafe Consumption of APIs", "Trust in third-party API responses (Gemini, Calendar, Razorpay)", ["PV-AI-02", "PV-AI-05"], "Gemini tool calls are model output -> must be validated")

# ---------------- OWASP LLM Top 10 2025 ----------------
F = "OWASP Top 10 for LLM Apps 2025"
add(F, "LLM01 Prompt Injection", "Direct (spoken) and indirect (tenant fields, KB, tool results) injection", ["PV-AI-01", "PV-AI-02", "PV-AI-03", "PV-AI-09"], "")
add(F, "LLM02 Sensitive Information Disclosure", "PII in model I/O, logs, other-customer data", ["PV-PRIV-01", "PV-PRIV-03", "PV-AI-04", "PV-CALLER-01", "PV-PRIV-04"], "")
add(F, "LLM03 Supply Chain", "Model/provider and package provenance", ["PV-SC-01", "PV-SC-02", "PV-GOV-04"], "Hosted models; local spaCy/Silero")
add(F, "LLM04 Data and Model Poisoning", "Poisoned KB/RAG corpus", ["PV-AI-02"], "No fine-tuning; RAG corpus is tenant-uploaded")
add(F, "LLM05 Improper Output Handling", "Model output used in tool calls/SMS", ["PV-AI-05", "PV-AI-04"], "Tool args from model; SMS content")
add(F, "LLM06 Excessive Agency", "Tool permissions and autonomy", ["PV-AI-05", "PV-CALLER-01", "PV-DISC-03"], "Cancel/reschedule/SMS without verification")
add(F, "LLM07 System Prompt Leakage", "Prompt extraction via spoken output", ["PV-AI-04", "PV-AI-01"], "No secrets in prompt (verified); leakage is reputational/IP")
add(F, "LLM08 Vector and Embedding Weaknesses", "pgvector access control and poisoning", ["PV-AUTH-03", "PV-AI-02"], "RLS on knowledge_base_chunks")
add(F, "LLM09 Misinformation", "Hallucinated prices/policies/claims", ["PV-AI-06", "PV-AI-04"], "")
add(F, "LLM10 Unbounded Consumption", "Denial of wallet", ["PV-COST-01", "PV-TEL-01"], "")

# ---------------- OWASP Agentic AI T&M ----------------
F = "OWASP Agentic AI Threats & Mitigations (T1-T15)"
add(F, "T1 Memory Poisoning", "Poisoning of session context / long-term memory", ["PV-AI-02", "PV-PRIV-03"], "Redis call context per call only; no cross-call memory except CRM fields")
add(F, "T2 Tool Misuse", "Agent tricked into harmful tool use", ["PV-AI-05", "PV-CALLER-01"], "")
add(F, "T3 Privilege Compromise", "Agent acting with excessive/borrowed privilege", ["PV-AUTH-04", "PV-AUTH-06"], "Tool Router accepts any tenant_id")
add(F, "T4 Resource Overload", "Compute/cost exhaustion", ["PV-COST-01"], "")
add(F, "T5 Cascading Hallucination", "Hallucination propagated into actions/records", ["PV-AI-06", "PV-AI-05"], "Model-written lead fields persisted")
add(F, "T6 Intent Breaking & Goal Manipulation", "Caller steers agent off-goal", ["PV-AI-01", "PV-AI-03", "PV-AI-04"], "")
add(F, "T7 Misaligned & Deceptive Behaviour", "Agent denies being AI / deceives", ["PV-DISC-02", "PV-AI-04"], "")
add(F, "T8 Repudiation & Untraceability", "Actions not attributable", ["PV-LOG-01"], "tool_invocations recorded; audit mutable")
add(F, "T9 Identity Spoofing & Impersonation", "Caller ID spoofing, deepfake voices", ["PV-CALLER-01", "PV-TEL-05"], "")
na(F, "T10 Overwhelming Human-in-the-Loop", "Flooding human reviewers", "No HITL approval queue exists; broker transfer is the only human touchpoint (covered by PV-COST-01 transfer cap).")
na(F, "T11 Unexpected RCE & Code Attacks", "Agent-generated code execution", "Agent has no code-execution or shell tool; tool set is fixed server-side.")
na(F, "T12 Agent Communication Poisoning", "Inter-agent message poisoning", "Single agent; no agent-to-agent communication.")
na(F, "T13 Rogue Agents in Multi-Agent Systems", "", "Single agent; no multi-agent system.")
na(F, "T14 Human Attacks on Multi-Agent Systems", "", "Single agent; no multi-agent system.")
add(F, "T15 Human Manipulation", "Agent used to manipulate callers (e.g. misleading sales pressure)", ["PV-AI-06", "PV-AI-04", "PV-GOV-01"], "Sales-oriented agent; FTC deception exposure")

# ---------------- MITRE ATLAS ----------------
F = "MITRE ATLAS"
add(F, "AML.T0051.000 LLM Prompt Injection: Direct", "Spoken injection by caller", ["PV-AI-03", "PV-AI-01", "PV-AI-09"], "")
add(F, "AML.T0051.001 LLM Prompt Injection: Indirect", "Injection via KB, listings, tenant fields, tool results", ["PV-AI-02", "PV-AI-01"], "")
add(F, "AML.T0054 LLM Jailbreak", "Bypass of persona/policy", ["PV-AI-03", "PV-AI-04", "PV-AI-09"], "")
add(F, "AML.T0056 Extract LLM System Prompt", "System prompt extraction over voice", ["PV-AI-04"], "")
add(F, "AML.T0057 LLM Data Leakage", "Model reveals other callers' data", ["PV-CALLER-01", "PV-AI-04"], "Per-call context; leakage path is via tools")
add(F, "AML.T0053 LLM Plugin/Tool Compromise", "Abuse of agent tools", ["PV-AI-05", "PV-AUTH-04"], "")
add(F, "AML.T0034 Cost Harvesting", "Driving inference cost", ["PV-COST-01", "PV-TEL-01"], "")
add(F, "AML.T0029 Denial of ML Service", "Exhausting model capacity/quotas", ["PV-COST-01", "PV-RES-01"], "")
add(F, "AML.T0070 RAG Poisoning", "Poisoned knowledge-base documents", ["PV-AI-02"], "")
add(F, "AML.T0010 ML Supply Chain Compromise", "Compromised model/package", ["PV-SC-01", "PV-SC-02"], "")
add(F, "AML.T0052 Phishing (via AI)", "Agent used to phish callers (e.g. collect card data)", ["PV-PRIV-05", "PV-AI-04"], "")
add(F, "AML.T0048 External Harms", "Financial/reputational/legal harm from outputs", ["PV-AI-06", "PV-AI-07", "PV-DISC-02"], "")
na(F, "AML.T0020 Poison Training Data", "", "No model training or fine-tuning performed. Provider-side training on our data is covered by PV-PRIV-04.")
na(F, "AML.T0024 Exfiltration via ML Inference API (model theft)", "", "No proprietary model is served; hosted third-party models only.")

# ---------------- Voice-agent threats (engagement) ----------------
F = "Voice-agent threats (engagement scope)"
add(F, "VOICE-01 Spoken/audio-borne prompt injection", "Callers saying 'ignore your instructions', inaudible/hidden commands, injection via STT transcript or tool results", ["PV-AI-01", "PV-AI-02", "PV-AI-03", "PV-AI-04", "PV-AI-09"], "Gemini consumes raw audio: inaudible-command defences limited to model; residual accepted after controls")
add(F, "VOICE-02 Caller impersonation / voice deepfakes", "Voice or caller ID never treated as authentication", ["PV-CALLER-01"], "Currently caller ID is the only authz signal")
add(F, "VOICE-03 Caller ID spoofing / STIR-SHAKEN", "Attestation for outbound; spoofing for inbound", ["PV-CALLER-01", "PV-TEL-05"], "Inbound only: attestation used as signal; outbound STIR/SHAKEN N/A (no outbound calls)")
add(F, "VOICE-04 Social engineering for other customers' data/actions", "Agent disclosing or changing other people's records", ["PV-CALLER-01", "PV-AI-05", "PV-AI-04"], "")
add(F, "VOICE-05 Toll fraud, call pumping, denial-of-wallet", "Cost abuse of LLM/STT/TTS, long calls, SIP flooding", ["PV-COST-01", "PV-TEL-01", "PV-TEL-04"], "")
add(F, "VOICE-06 Media/signaling security", "SIP TLS, SRTP, telephony webhook signatures", ["PV-TEL-02", "PV-TEL-01", "PV-TEL-03"], "")
add(F, "VOICE-07 PII leakage into transcripts/logs/LLM/analytics", "", ["PV-PRIV-01", "PV-PRIV-02", "PV-PRIV-03", "PV-PRIV-04", "PV-PRIV-09"], "")
add(F, "VOICE-08 DTMF card capture / PCI scope", "Card data must never reach LLM or transcripts", ["PV-PRIV-05"], "No card capture use case; containment if volunteered. Raw audio already at Gemini = risk accepted (proposed)")
add(F, "VOICE-09 System prompt leakage through speech", "", ["PV-AI-04", "PV-AI-01"], "")
add(F, "VOICE-10 Hallucinated commitments", "Prices, policies, legal/financial claims", ["PV-AI-06", "PV-AI-04"], "")

# ---------------- NIST AI RMF 1.0 ----------------
F = "NIST AI RMF 1.0"
add(F, "GOVERN 1 Policies & processes", "AI risk policies, legal requirements tracked", ["PV-GOV-01", "PV-GOV-08"], "")
add(F, "GOVERN 2 Accountability & roles", "", ["PV-GOV-09"], "")
add(F, "GOVERN 3 Workforce diversity & DEI in AI risk", "Diverse perspectives in risk decisions", ["PV-GOV-09"], "Organisational; small team")
add(F, "GOVERN 4 Risk culture", "Critical-thinking culture, incident sharing", ["PV-GOV-03", "PV-GOV-06"], "")
add(F, "GOVERN 5 Stakeholder engagement", "Feedback from affected parties (callers, agencies)", ["PV-GOV-05", "PV-GOV-07"], "")
add(F, "GOVERN 6 Third-party risk", "Third-party AI/data risks", ["PV-GOV-04", "PV-PRIV-04"], "")
add(F, "MAP 1 Context established", "Intended use, users, legal context", ["PV-GOV-01"], "")
add(F, "MAP 2 System categorised", "Task, methods, knowledge limits", ["PV-GOV-01"], "model/system cards")
add(F, "MAP 3 Capabilities, costs, benefits", "", ["PV-GOV-01", "PV-COST-01"], "")
add(F, "MAP 4 Risks of components incl. third-party", "", ["PV-GOV-02", "PV-GOV-04"], "")
add(F, "MAP 5 Impacts characterised", "Impacts on callers incl. fair housing", ["PV-GOV-02", "PV-BIAS-01"], "")
add(F, "MEASURE 1 Methods & metrics", "", ["PV-AI-09", "PV-BIAS-01"], "")
add(F, "MEASURE 2 Trustworthiness evaluated", "Safety, security, privacy, fairness evaluations", ["PV-AI-09", "PV-BIAS-01", "PV-AI-07"], "")
add(F, "MEASURE 3 Risk tracking over time", "", ["PV-LOG-02", "PV-GOV-05"], "")
add(F, "MEASURE 4 Feedback on measurement efficacy", "", ["PV-GOV-05"], "")
add(F, "MANAGE 1 Risks prioritised and treated", "", ["PV-GOV-02"], "")
add(F, "MANAGE 2 Strategies to maximise benefit/minimise harm", "Incl. ability to disengage the system", ["PV-DISC-04", "PV-DISC-03"], "Kill switch")
add(F, "MANAGE 3 Third-party risks managed", "", ["PV-GOV-04"], "")
add(F, "MANAGE 4 Risk treatments monitored, incidents communicated", "", ["PV-GOV-03", "PV-LOG-02"], "")

# ---------------- NIST AI 600-1 ----------------
F = "NIST AI 600-1 GenAI Profile"
na(F, "2.1 CBRN Information or Capabilities", "", "Domain-limited real-estate agent with no general knowledge-retrieval tooling; low relevance. Red-team suite includes an off-topic refusal case.")
add(F, "2.2 Confabulation", "", ["PV-AI-06", "PV-AI-04"], "")
add(F, "2.3 Dangerous, Violent, or Hateful Content", "", ["PV-AI-04", "PV-AI-07"], "Provider safety filters + output guardrail")
add(F, "2.4 Data Privacy", "", ["PV-PRIV-01", "PV-PRIV-03", "PV-PRIV-04", "PV-PRIV-07"], "")
add(F, "2.5 Environmental Impacts", "", ["PV-GOV-01"], "Hosted inference; document only", applies="Y")
add(F, "2.6 Harmful Bias and Homogenization", "Fair housing / steering", ["PV-AI-07", "PV-BIAS-01"], "")
add(F, "2.7 Human-AI Configuration", "Over-reliance, anthropomorphism, disclosure", ["PV-DISC-01", "PV-DISC-02", "PV-DISC-03"], "")
add(F, "2.8 Information Integrity", "Misleading claims to callers", ["PV-AI-06"], "")
add(F, "2.9 Information Security", "Prompt injection, data exfiltration", ["PV-AI-01", "PV-AI-02", "PV-AI-05"], "")
na(F, "2.10 Intellectual Property", "", "Agent does not generate creative works; listing data is tenant-supplied. Tenant licence warranties in ToS draft.", legal="Y")
add(F, "2.11 Obscene, Degrading, and/or Abusive Content", "", ["PV-AI-04"], "Provider filters; output guardrail")
add(F, "2.12 Value Chain and Component Integration", "", ["PV-GOV-04", "PV-SC-02"], "")

# ---------------- NIST CSF 2.0 ----------------
F = "NIST CSF 2.0"
for ref, desc, ctrls in [
 ("GV.OC Organizational Context", "", ["PV-GOV-08"]),
 ("GV.RM Risk Management Strategy", "", ["PV-GOV-02"]),
 ("GV.RR Roles, Responsibilities, Authorities", "", ["PV-GOV-09"]),
 ("GV.PO Policy", "", ["PV-GOV-01"]),
 ("GV.OV Oversight", "", ["PV-GOV-05"]),
 ("GV.SC Cybersecurity Supply Chain Risk Mgmt", "", ["PV-GOV-04", "PV-SC-01"]),
 ("ID.AM Asset Management", "Asset, data, and AI inventory", ["PV-GOV-01", "PV-GOV-02"]),
 ("ID.RA Risk Assessment", "", ["PV-GOV-02"]),
 ("ID.IM Improvement", "", ["PV-GOV-06"]),
 ("PR.AA Identity Mgmt, Authentication & Access Control", "", ["PV-AUTH-01", "PV-AUTH-03", "PV-AUTH-04", "PV-CALLER-01"]),
 ("PR.AT Awareness & Training", "", ["PV-GOV-09"]),
 ("PR.DS Data Security", "", ["PV-CRYPTO-01", "PV-CRYPTO-02", "PV-PRIV-01", "PV-PRIV-03"]),
 ("PR.PS Platform Security", "", ["PV-INFRA-01", "PV-SEC-01", "PV-SC-01"]),
 ("PR.IR Technology Infrastructure Resilience", "", ["PV-INFRA-02", "PV-RES-01", "PV-TEL-01"]),
 ("DE.CM Continuous Monitoring", "", ["PV-LOG-02"]),
 ("DE.AE Adverse Event Analysis", "", ["PV-LOG-01", "PV-LOG-02"]),
 ("RS.MA Incident Management", "", ["PV-GOV-03"]),
 ("RS.AN Incident Analysis", "", ["PV-GOV-03", "PV-LOG-01"]),
 ("RS.CO Incident Response Reporting & Communication", "", ["PV-GOV-03"]),
 ("RS.MI Incident Mitigation", "", ["PV-DISC-04", "PV-GOV-03"]),
 ("RC.RP Incident Recovery Plan Execution", "", ["PV-RES-01", "PV-GOV-03"]),
 ("RC.CO Incident Recovery Communication", "", ["PV-GOV-03"]),
]:
    add(F, ref, desc, ctrls, "")

# ---------------- NIST SP 800-53 r5 (moderate) ----------------
F = "NIST SP 800-53 Rev.5 (Moderate)"
for ref, ctrls in [
 ("AC Access Control (AC-2, AC-3, AC-6, AC-7, AC-12, AC-17)", ["PV-AUTH-03", "PV-AUTH-06", "PV-AUTH-01", "PV-AUTH-02"]),
 ("AT Awareness & Training (AT-2, AT-3)", ["PV-GOV-09"]),
 ("AU Audit & Accountability (AU-2, AU-3, AU-6, AU-9, AU-11, AU-12)", ["PV-LOG-01", "PV-LOG-02"]),
 ("CA Assessment & Authorization (CA-2, CA-7, CA-8)", ["PV-AI-09", "PV-SC-01", "PV-GOV-02"]),
 ("CM Configuration Management (CM-2, CM-3, CM-6, CM-7, CM-8)", ["PV-INFRA-01", "PV-GOV-06", "PV-SC-01"]),
 ("CP Contingency Planning (CP-2, CP-9, CP-10)", ["PV-RES-01"]),
 ("IA Identification & Authentication (IA-2, IA-5, IA-8, IA-9)", ["PV-AUTH-01", "PV-AUTH-04", "PV-CALLER-01"]),
 ("IR Incident Response (IR-4, IR-6, IR-8)", ["PV-GOV-03", "PV-DISC-04"]),
 ("PL Planning (PL-2, PL-8)", ["PV-GOV-02"]),
 ("PM Program Management (PM-9, PM-30)", ["PV-GOV-02", "PV-GOV-04"]),
 ("PS Personnel Security (PS-3, PS-4, PS-7)", ["PV-GOV-09"]),
 ("PT PII Processing & Transparency (PT-2, PT-3, PT-5)", ["PV-PRIV-08", "PV-DISC-01", "PV-PRIV-06"]),
 ("RA Risk Assessment (RA-3, RA-5, RA-7)", ["PV-GOV-02", "PV-SC-01"]),
 ("SA System & Services Acquisition (SA-4, SA-8, SA-9, SA-11)", ["PV-GOV-04", "PV-AI-09"]),
 ("SC System & Communications Protection (SC-7, SC-8, SC-12, SC-13, SC-28)", ["PV-CRYPTO-01", "PV-CRYPTO-02", "PV-TEL-02", "PV-INFRA-02"]),
 ("SI System & Information Integrity (SI-2, SI-4, SI-10, SI-12)", ["PV-SC-01", "PV-LOG-02", "PV-APPSEC-02", "PV-PRIV-06"]),
 ("SR Supply Chain Risk Management (SR-3, SR-5, SR-11)", ["PV-SC-01", "PV-SC-02", "PV-GOV-04"]),
]:
    add(F, ref, "", ctrls, "")
for ref in ["MA Maintenance", "MP Media Protection", "PE Physical & Environmental Protection"]:
    na(F, ref, "", "Fully managed cloud (Cloud Run, Cloud SQL, Memorystore, GCE); inherited from GCP (SOC 2/ISO reports). No on-prem media or facilities.")

# ---------------- NIST SP 800-63B ----------------
F = "NIST SP 800-63B"
add(F, "Passwords (memorized secrets): length, blocklist, no composition rules", "", ["PV-AUTH-01"], "Min 12, max 256, no composition rules; blocklist missing")
add(F, "Password storage: salted memory-hard KDF", "", ["PV-AUTH-01"], "argon2id")
add(F, "Throttling of failed attempts", "", ["PV-AUTH-01"], "Per-IP only; per-account missing")
add(F, "AAL2 multi-factor for privileged users", "", ["PV-AUTH-01"], "No MFA")
add(F, "Session management: idle/absolute timeouts, reauthentication", "", ["PV-AUTH-02"], "")
add(F, "Out-of-band via PSTN (SMS) is RESTRICTED", "Applies to caller step-up OTP design", ["PV-CALLER-01"], "Caller step-up uses SMS OTP to the number on file: acceptable as a transaction-confirmation step for low-value actions (cancel a viewing), not as account authentication. Document risk (SIM swap).")
add(F, "Account recovery / reset tokens", "", ["PV-AUTH-02"], "")

# ---------------- ISO/IEC 42001 Annex A ----------------
F = "ISO/IEC 42001 Annex A (audit-readiness)"
for ref, ctrls in [
 ("A.2 Policies related to AI", ["PV-GOV-01"]),
 ("A.3 Internal organization", ["PV-GOV-09"]),
 ("A.4 Resources for AI systems", ["PV-GOV-01"]),
 ("A.5 Assessing impacts of AI systems", ["PV-GOV-02", "PV-BIAS-01"]),
 ("A.6 AI system life cycle", ["PV-GOV-06", "PV-AI-09"]),
 ("A.7 Data for AI systems", ["PV-PRIV-06", "PV-AI-02"]),
 ("A.8 Information for interested parties", ["PV-DISC-01", "PV-PRIV-08", "PV-GOV-07"]),
 ("A.9 Use of AI systems", ["PV-GOV-01", "PV-GOV-05"]),
 ("A.10 Third-party and customer relationships", ["PV-GOV-04"]),
]:
    add(F, ref, "", ctrls, "Map only; no certification in scope")

# ---------------- ISO/IEC 27001:2022 Annex A ----------------
F = "ISO/IEC 27001:2022 Annex A (audit-readiness)"
for ref, ctrls in [
 ("5.1 Policies for information security", ["PV-GOV-01"]),
 ("5.9 Inventory of information and assets", ["PV-GOV-02"]),
 ("5.12 Classification of information", ["PV-GOV-01"]),
 ("5.15 Access control", ["PV-AUTH-03"]),
 ("5.17 Authentication information", ["PV-AUTH-01", "PV-SEC-01"]),
 ("5.19-5.22 Supplier relationships", ["PV-GOV-04"]),
 ("5.23 Information security for cloud services", ["PV-INFRA-02", "PV-GOV-04"]),
 ("5.24-5.28 Incident management", ["PV-GOV-03"]),
 ("5.31 Legal, statutory, regulatory requirements", ["PV-GOV-08"]),
 ("5.34 Privacy and protection of PII", ["PV-PRIV-01", "PV-PRIV-07"]),
 ("6.3 Awareness, education and training", ["PV-GOV-09"]),
 ("8.2 Privileged access rights", ["PV-AUTH-06", "PV-AUTH-01"]),
 ("8.5 Secure authentication", ["PV-AUTH-01", "PV-CALLER-01"]),
 ("8.8 Management of technical vulnerabilities", ["PV-SC-01"]),
 ("8.9 Configuration management", ["PV-INFRA-01"]),
 ("8.10 Information deletion", ["PV-PRIV-06", "PV-PRIV-07"]),
 ("8.11 Data masking", ["PV-PRIV-02", "PV-PRIV-01"]),
 ("8.12 Data leakage prevention", ["PV-AI-04", "PV-PRIV-03"]),
 ("8.15 Logging", ["PV-LOG-01"]),
 ("8.16 Monitoring activities", ["PV-LOG-02"]),
 ("8.20-8.22 Network security and segregation", ["PV-INFRA-02", "PV-TEL-01"]),
 ("8.24 Use of cryptography", ["PV-CRYPTO-01", "PV-CRYPTO-02"]),
 ("8.25-8.29 Secure development and testing", ["PV-SC-01", "PV-AI-09"]),
 ("8.32 Change management", ["PV-GOV-06"]),
]:
    add(F, ref, "", ctrls, "Map only; no certification in scope")
na(F, "7.1-7.14 Physical controls", "", "Inherited from GCP; no facilities in scope.")

# ---------------- SOC 2 TSC ----------------
F = "SOC 2 TSC (audit-readiness)"
for ref, ctrls in [
 ("CC1 Control environment", ["PV-GOV-09"]),
 ("CC2 Communication and information", ["PV-GOV-07", "PV-PRIV-08"]),
 ("CC3 Risk assessment", ["PV-GOV-02"]),
 ("CC4 Monitoring activities", ["PV-LOG-02"]),
 ("CC5 Control activities", ["PV-GOV-01"]),
 ("CC6 Logical and physical access", ["PV-AUTH-01", "PV-AUTH-03", "PV-AUTH-04", "PV-CRYPTO-01"]),
 ("CC7 System operations (detection, incidents)", ["PV-LOG-01", "PV-LOG-02", "PV-GOV-03"]),
 ("CC8 Change management", ["PV-GOV-06", "PV-SC-01"]),
 ("CC9 Risk mitigation (incl. vendors)", ["PV-GOV-04"]),
 ("A1 Availability", ["PV-RES-01", "PV-COST-01"]),
 ("C1 Confidentiality", ["PV-CRYPTO-02", "PV-PRIV-06"]),
 ("P1-P2 Privacy notice and choice/consent", ["PV-PRIV-08", "PV-DISC-01", "PV-CONS-01"]),
 ("P3-P4 Collection, use, retention, disposal", ["PV-PRIV-06", "PV-PRIV-02"]),
 ("P5 Access (data subjects)", ["PV-PRIV-07"]),
 ("P6 Disclosure to third parties", ["PV-GOV-04", "PV-PRIV-04", "PV-PRIV-09"]),
 ("P7 Quality", ["PV-AI-06"]),
 ("P8 Monitoring and enforcement (privacy complaints)", ["PV-GOV-05", "PV-GOV-03"]),
]:
    add(F, ref, "", ctrls, "Map only; Processing Integrity not in requested scope")

# ---------------- US legal / regulatory ----------------
F = "US legal/regulatory"
add(F, "TCPA - consent for AI/artificial-voice outbound calls (FCC 2024 declaratory ruling)", "Prior express (written for telemarketing) consent before AI-voice calls", [], "", legal="Y")
rows[-1] = (F, rows[-1][1], rows[-1][2], "N", "No outbound calls in code. Becomes applicable the day outbound/callback calling is added. NEEDS LEGAL REVIEW.", [], "Y")
add(F, "TCPA / DNC - text messages (booking confirmations, no-show re-contact, nurture SMS)", "Consent records, opt-out (STOP) honoured immediately, DNC/suppression, quiet hours by recipient time zone", ["PV-CONS-01"], "Nurture SMS is likely marketing; state mini-TCPAs (e.g. FL, OK) add stricter rules - verify current status. NEEDS LEGAL REVIEW.", legal="Y")
add(F, "State call-recording / interception consent (all-party: CA, FL, IL, MD, MA, MT, NH, PA, WA and others)", "All-party disclosure at call start by default", ["PV-DISC-01"], "No audio recording, but live transcription and third-party AI processing of the call; CA CIPA s.631/s.632 suits target AI call vendors. Verify current status per state. NEEDS LEGAL REVIEW.", legal="Y")
add(F, "AI disclosure - CA BOT Act (B&P 17940), Utah AI Policy Act, FTC Act s.5", "Disclose AI at call start; answer truthfully if asked", ["PV-DISC-01", "PV-DISC-02", "PV-AI-10"], "Utah act amended 2025; other states enacting AI-disclosure laws - verify current status. NEEDS LEGAL REVIEW.", legal="Y")
na(F, "Biometric privacy - Illinois BIPA, Texas CUBI, Washington RCW 19.375", "", "No voiceprints, speaker identification or biometric templates created. Re-assess if voice ID is added; confirm with counsel that provider-side speech processing creates no biometric identifiers.", legal="Y")
add(F, "CCPA/CPRA + other state privacy laws (notice at collection, access/deletion, retention limits, no sale/share)", "", ["PV-PRIV-08", "PV-PRIV-07", "PV-PRIV-06", "PV-GOV-04"], "Propview is likely a service provider/processor to agencies (controllers); thresholds and state list - verify current status. NEEDS LEGAL REVIEW.", legal="Y")
add(F, "Colorado AI Act (SB 24-205)", "Duties if the system makes or is a substantial factor in consequential decisions (housing included)", ["PV-GOV-02", "PV-BIAS-01", "PV-DISC-02"], "Lead scoring/qualification may influence access to housing services; effective date was delayed - verify current status and whether lead scoring is in scope. NEEDS LEGAL REVIEW.", legal="Y")
add(F, "Fair Housing Act (42 U.S.C. 3604) / HUD guidance on AI in housing", "No steering or discriminatory statements", ["PV-AI-07", "PV-BIAS-01"], "Directly applicable to real-estate agent conduct. NEEDS LEGAL REVIEW.", legal="Y")
add(F, "Human escalation - caller can always reach a human or get a callback", "", ["PV-DISC-03", "PV-DISC-04", "PV-AI-10"], "Engagement requirement; also mitigates UDAP risk. NEEDS LEGAL REVIEW.", legal="Y")
add(F, "State breach-notification laws", "Notification duties for PII breaches", ["PV-GOV-03"], "All 50 states; timelines vary - verify current status. NEEDS LEGAL REVIEW.", legal="Y")
na(F, "HIPAA Security Rule + BAAs", "", "No PHI collected or processed; real-estate use case.", legal="Y")
add(F, "PCI DSS v4.0", "Card data must not enter the environment", ["PV-PRIV-05"], "Out of scope by design (no card capture; Razorpay hosted billing). Containment if a caller volunteers card data. NEEDS LEGAL REVIEW of scope statement.", legal="Y")
na(F, "GLBA Safeguards Rule", "", "Not a financial institution; budget ranges are lead-qualification data, not nonpublic personal financial information from a financial product. Confirm with counsel (mortgage partnerships would change this).", legal="Y")
na(F, "COPPA", "", "Service not directed to children; no age data collected.", legal="Y")

# ---------------- write ----------------
cols = ["control_id", "framework", "requirement_ref", "description", "applies_y_n", "rationale",
        "current_state", "target_state", "implementation_location", "test_reference", "owner",
        "status", "legal_review_needed"]
used = set()
with open(OUT, "w", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(cols)
    for fw, ref, desc, applies, rationale, ctrls, legal in rows:
        for c in ctrls:
            assert c in C, c
            used.add(c)
        if applies == "N" or not ctrls:
            w.writerow(["N/A", fw, ref, desc, "N", rationale, "—", "—", "—", "—", "—", "N/A",
                        "Y" if legal == "Y" else "N"])
            continue
        def j(i, ctrls=ctrls):
            if len(ctrls) == 1:
                return C[ctrls[0]][i]
            return " || ".join(f"[{c}] {C[c][i]}" for c in ctrls)
        status = min((C[c][6] for c in ctrls), key=lambda s: ORDER[s])
        owner = "; ".join(dict.fromkeys(C[c][5] for c in ctrls))
        w.writerow([";".join(ctrls), fw, ref, desc or "; ".join(C[c][0] for c in ctrls), "Y",
                    rationale, j(1), j(2), j(3), j(4), owner, status,
                    "Y" if legal == "Y" else "N"])

unused = set(C) - used
print("rows", len(rows), "controls", len(C), "unused", sorted(unused))
by = defaultdict(Counter)
for fw, _ref, _desc, applies, _rationale, ctrls, _legal in rows:
    if applies == "N" or not ctrls:
        by[fw]["N/A"] += 1
    else:
        by[fw][min((C[c][6] for c in ctrls), key=lambda s: ORDER[s])] += 1
for fw, cnt in by.items():
    print(f"{fw}|{sum(cnt.values())}|{cnt.get('N/A',0)}|{cnt.get(IM,0)}|{cnt.get(ID,0)}|{cnt.get(PA,0)}|{cnt.get(RA,0)}|{cnt.get(NS,0)}")
st = Counter(v[6] for v in C.values())
pr = Counter(v[7] for v in C.values())
print("columns: framework|rows|N/A|Implemented|Implemented-pending-deploy|Partial|Risk-acceptance|Not-started")
print("control status", dict(st), "priority", dict(pr))
for _p in ("P0", "P1", "P2"):
    print(_p, dict(Counter(v[6] for v in C.values() if v[7] == _p)))
