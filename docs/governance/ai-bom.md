# AI bill of materials (AI-BOM)

Version 1.0, 2026-12-11. Owner: AI Eng. Controls: PV-GOV-01, PV-SC-02. Format follows CycloneDX
ML-BOM concepts (component, provider, version, data, license/terms). The software SBOM is produced
in CI by Syft as a CycloneDX artifact (PV-SC-01); this file covers the AI-specific parts.

| Component | Type | Provider | Version / ID | Where configured | Inputs | Outputs | Terms / data use | Integrity |
|---|---|---|---|---|---|---|---|---|
| Gemini Live | Foundation model (hosted, speech-to-speech) | Google | `gemini-3.8-live` | `GEMINI_LIVE_MODEL` (default in `gemini_live_client.py`) | Caller audio, system prompt, tool results | Agent audio, transcripts, function calls | Paid Gemini API / Vertex required in production (no training); **free tier forbidden** | Model ID pinned per environment |
| Gemini voice | TTS voice preset | Google | `Kore` default | `GEMINI_VOICE_NAME` | — | — | as above | — |
| Gemini embeddings | Embedding model (hosted) | Google | `gemini-embedding-001` (768-d) | code | Listings, KB, queries | Vectors (pgvector) | as above | Pinned in code |
| Deepgram | STT (hosted) | Deepgram | `nova-2` | code | Caller audio (fallback only) | Transcript | DPA + no-training to confirm (vendor register) | Pinned in code |
| OpenAI | LLM (hosted) | OpenAI | `gpt-4o-mini` | code | Transcript, system prompt | Text reply | API terms (no training by default); DPA to confirm | Pinned in code |
| Cartesia | TTS (hosted) | Cartesia | `sonic-2` | code, `CARTESIA_VOICE_ID` | Reply text | Audio | DPA to confirm | Pinned in code |
| Silero VAD | Local model (ONNX) | Silero (OSS, MIT) | silero-vad 6.2.3 | lockfiles | Audio frames | Speech probability | Local only | Hash-pinned wheel |
| spaCy `en_core_web_sm` | Local NER model | Explosion (OSS, MIT) | pinned version in orchestrator Dockerfile (PV-SC-02) | Dockerfile | Text | Entities | Local only | Pinned version + hash where the Dockerfile supports it |
| Presidio analyzer/anonymizer | Local PII engine | Microsoft (OSS, MIT) | 2.2.36x | lockfiles | Text | Masked text | Local only | Hash-pinned |
| System prompt | Prompt asset | Propview | `services/prompts/system_prompt.py` (git-versioned) | code | Tenant profile (data block) | — | — | Changes via PR + red-team gate |
| Opening disclosure script | Audio asset | Propview | `OPENING_SCRIPT_VERSION` in orchestrator | code + generated clip | — | — | — | Versioned; version stored in `consent_records.evidence` |
| Fair Housing phrase list | Rule asset | Propview | `services/compliance/fair_housing_filter.py` | code | Caller transcript | Match events | — | Recall test in CI |
| Guardrail patterns (injection, PAN, output) | Rule asset | Propview | `services/compliance/` | code | Transcripts | Compliance events | — | Unit tests |
| Lead scoring | Deterministic rules | Propview | `services/lead-engine/` | code | Lead fields | Score | Prioritisation only; never gates housing access | Unit tests |

**Update rule:** any row change goes through [change-management.md](change-management.md) and
updates the [model-card.md](model-card.md) changelog.
