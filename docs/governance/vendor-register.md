# Vendor (third-party) register

Version 1.0, 2026-12-11. Owner: Legal + Security. Controls: PV-GOV-04, PV-PRIV-04. Every row's DPA
and AI-data-use status is **to be confirmed by counsel: NEEDS LEGAL REVIEW**. "Unknown" means not
evidenced in this repo, not that it is absent.

| Vendor | Service | Data shared | Region | DPA | AI data use / training | Status / action |
|---|---|---|---|---|---|---|
| Google (Gemini API / Vertex AI) | Gemini Live, embeddings | Raw caller audio, prompts, transcripts, tool results, listing/KB text | US (configure) | Google Cloud DPA (Vertex) or Gemini API paid terms | Paid tier / Vertex: not used for training. **Free tier may be used for training, so it is forbidden in production** | A free key was used in dev. Switch production to a paid key or Vertex; record the terms version |
| Google Cloud | Cloud Run, GCE, Cloud SQL, Memorystore, Secret Manager, Logging | All stored data | US region set in Terraform | Google Cloud DPA | n/a | Confirm region and DPA acceptance |
| Twilio | SIP trunk, SMS, WhatsApp | Caller numbers, call media (transit), SMS content (codes, confirmations, broker summary) | US | Twilio DPA | n/a | Account unfunded; accept DPA when activating; enable Geo Permissions (US only) |
| LiveKit (Cloud or self-hosted) | SIP gateway, media rooms | Call media and metadata | Self-host on GCE (prod plan) / Cloud (test) | LiveKit DPA if Cloud is used | n/a | Prefer self-hosted in production |
| Deepgram | Fallback STT | Raw caller audio (fallback only) | US | Unknown | Confirm opt-out of model improvement | Obtain DPA + opt-out before enabling the fallback in production |
| OpenAI | Fallback LLM | Transcript text, system prompt | US | OpenAI DPA | API data not used for training by default; confirm retention / zero-retention eligibility | Obtain DPA |
| Cartesia | Fallback TTS | Agent reply text (may include caller name) | US | Unknown | Confirm | Obtain DPA |
| Google (Calendar OAuth) | Tenant calendar | Appointment details | — | Google API terms | n/a | Tenant-authorised |
| Razorpay | Billing | Agency billing identifiers (no card data stored by Propview) | IN/US | Razorpay terms | n/a | Confirm suitability for US billing |
| SMTP provider (configurable) | Email | Agency user emails | — | Depends on provider | n/a | Require STARTTLS (PV-CRYPTO-01) |
| GitHub | Source, CI | Source code, CI logs (no secrets) | US | GitHub DPA | Check Copilot/AI settings org-wide | — |
| Google Fonts | Dashboard fonts | Agency user IPs | — | — | n/a | Self-host fonts (PV-APPSEC-01) |

**Subprocessor list** for the DPA draft (`docs/legal/DATA_PROCESSING_AGREEMENT_DRAFT.md`) must be
generated from this table. **Review cadence:** on adding or changing any vendor, and annually.
