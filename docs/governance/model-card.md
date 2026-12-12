# Model card: models used by the Propview voice agent

Version 1.0, 2026-12-11. Owner: AI Eng. Controls: PV-GOV-01, PV-SC-02. Propview does not train or
fine-tune any model. This card describes third-party foundation models as **deployed and configured
here**. It is not a card for the underlying models; see each provider's own model card for that.

## 1. Models

| Role | Model | Provider | Pinned how | Data sent |
|---|---|---|---|---|
| Primary agent (speech-to-speech, tool calling, transcription) | `gemini-3.8-live` | Google | `GEMINI_LIVE_MODEL` env, default in `services/gemini-client/gemini_live_client.py` | Raw caller audio (PSTN 8 kHz), system prompt, tool results |
| Embeddings (listing/KB retrieval) | `gemini-embedding-001`, 768-d | Google | code constant | Listing/KB text, caller search queries |
| Fallback STT | Deepgram `nova-2` | Deepgram | code constant | Raw caller audio |
| Fallback LLM | OpenAI `gpt-4o-mini`, max 150 output tokens, **no tools** | OpenAI | code constant | Transcript text, system prompt |
| Fallback TTS | Cartesia `sonic-2` | Cartesia | code constant | Agent reply text |
| VAD / barge-in | Silero VAD 6.2.3 (ONNX) | local | hash-pinned lockfile | none (local) |
| PII detection | spaCy `en_core_web_sm` + Presidio 2.2.36x | local | see [ai-bom.md](ai-bom.md) | none (local) |

## 2. Intended use

Inbound real-estate conversations in US English: listing questions, lead qualification, viewing
scheduling, and handing callers to a human. See [ai-use-policy.md](ai-use-policy.md) for prohibited
uses.

## 3. Out of scope

Languages other than English (not evaluated). Outbound calling. Payments. Legal or financial advice.
Accessibility channels other than voice (TTY/relay calls are not evaluated; route those to a human).

## 4. Known limitations

| Limitation | Evidence | Mitigation |
|---|---|---|
| Full-turn latency p50 ≈ 1.7 s, p95 ≈ 2.0 s (over the 900 ms target) | `tests/integration/README.md`, 2026-10-09, earlier model | Vocal filler masks the wait; not fixed |
| Tool-call consistency varies run to run (`5_caller_changes_mind`: 2/1/0 search calls over 3 runs) | CLAUDE.md §11 | Prompt tuning; deterministic gating on side-effecting tools (PV-AI-05) |
| The model can speak before any output check runs (streamed audio) | Threat model §3 | Output guardrail cuts the rest of the reply and corrects it; the first words can't be unsaid |
| Audio-borne prompt injection (incl. inaudible) depends on model robustness | VOICE-01 | Input/output guardrails and tool gating; risk acceptance proposed |
| `gemini-3.8-live` not yet live-verified with real audio in this repo | CLAUDE.md §8/§11 | Re-run e2e battery and red-team catalog with a real key before launch |
| Fallback LLM has no tools (cannot book or transfer by itself) | PV-AI-10 | Deterministic opening, guardrails and keyword escalation run on the fallback path too |
| Transcription errors on names, numbers and addresses | PSTN audio | Read-back confirmation before booking changes; SMS confirmation |

## 5. Evaluation

| Evaluation | Location | Status |
|---|---|---|
| 12-scenario e2e voice battery (incl. AI disclosure on the first turn, no fabricated measurements) | `tests/e2e-voice/` | 11/12 on the earlier model (2026-10-09); **re-run needed on `gemini-3.8-live`** |
| Fair Housing filter recall | `services/compliance/tests/test_fair_housing_recall.py` | Runs in CI |
| Deterministic red-team suite (prompt builder, tool args, untrusted content) | `tests/redteam/` | Added Phase 3 |
| Live red-team scenario catalog (AI identity, steering personas, card reading, prompt extraction, escalation) | `tests/redteam/` catalog | **Needs a real key run** before launch and on every model change |
| Bias / Fair Housing persona evaluation | PV-BIAS-01 | Catalog defined; live run pending |

## 6. Change control

A model ID change, voice change, or prompt change follows
[change-management.md](change-management.md): review, red-team regression, and an entry in this
card's changelog.

## Changelog

| Date | Change |
|---|---|
| 2026-12-11 | v1.0 created from Phase 1 AI-BOM and Phase 3 controls |
