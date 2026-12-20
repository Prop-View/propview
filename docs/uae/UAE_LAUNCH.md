# UAE launch: research, decisions and what is built (2026-12-20)

Follows `UAE Launch Brainstorm.pdf` (phone numbers, 17 legal questions,
WhatsApp, off-plan). Research was done from public sources on 2026-12-20;
the sourced notes, with a URL and a primary/secondary/not-found label on
every claim, are in [`research/`](research/). **None of this is legal
advice.** Several official texts could not be fetched (Cabinet Resolution
56/2024, the English PDPL, a Ministry of Economy page), so answers that
rest on secondary sources say so. Every "Answer" below should go to a UAE
lawyer as a draft to confirm, not as a finding.

Arabic/English calls themselves were built earlier (migration 023,
`services/compliance/COMPLIANCE_AND_ESCALATION.md` §4a).

## Summary

| Area | State |
|---|---|
| Off-plan projects (data, search, agent wording, dashboard) | Built, tested against real Postgres |
| RERA ORN on messages and for callers who ask; Trakheesi permit numbers | Built |
| WhatsApp templates as the follow-up channel, SMS fallback | Built, Twilio mocked (no account) |
| UAE SMS wording (one-way SMS, no "reply") and 09:00–18:00 marketing window | Built |
| Spoken marketing consent captured in the call | Built; live-verified once, see "Verification" |
| +971 number and SIP trunk | **Blocked on a business/legal decision**, see "Phone numbers" |
| Affirmative consent to recording | **Not built**: a decision for counsel, see B5 |
| DIFC/ADGM tenants, data residency, retention | Not built |

## Phone numbers (the PDF's first section)

The PDF's plan: a +971 DID on a du/e& Business SIP Trunk pointed at
LiveKit Cloud, and the brokerage forwarding its own number to it. Research
found two blockers ([`research/telecom.md`](research/telecom.md)):

1. **Who may subscribe.** Every provider found (du, e& resellers, Telnyx,
   CloudTalk) requires a UAE trade licence and establishment card. No
   official route for a non-UAE company was found.
2. **Termination abroad.** du's own Business SIP page states "VOIP calls on
   SIP are currently not permitted in the UAE", and TDRA's VoIP policy
   reserves VoIP to the two licensees (e&, du). No explicit rule that
   media must stay in-country was found, but there is also no published
   permission to terminate a UAE trunk on a SIP endpoint abroad.

Also confirmed:
- du Business SIP 10: AED 580/month for 10 channels and 100 numbers, plus
  5% VAT and AED 1,000 activation on a 12-month contract. du supplies no
  PBX. TLS, SRTP, codecs and authentication are not published; third-party
  guides show plain G.711.
- Twilio +971 numbers are inbound-only, and its reachability table shows
  domestic inbound as "N/A". They may not be reachable from inside the UAE,
  so test before relying on them.
- LiveKit Cloud has a `me` media region (Saudi Arabia and UAE) and a SIP
  endpoint in Saudi Arabia (`sa`), but none in the UAE. Region pinning
  needs the Scale plan.
- The Gemini API is available in the UAE. Google Cloud has no UAE region,
  and in-region processing for the Live models is guaranteed only in the
  US and EU.
- Call forwarding: e& `*21*` forward-all is free to activate, and forwarded
  calls are billed at local rates. No published limits.

**Recommended path (inference, not a finding):**
- The brokerage, or a UAE free-zone entity of ours, holds the du/e& trunk.
- Ask du/e& in writing whether the trunk may terminate on a cloud SIP
  endpoint outside the UAE, and whether they support TLS and SRTP.
- If it may not, run a small SBC on a UAE cloud (Azure UAE North, AWS
  me-central-1 or Oracle Dubai). It registers to the trunk and passes calls
  to LiveKit's `sa` endpoint over TLS/SRTP.

The code needs no change for either path. The worker resolves the tenant
from the number that was dialled on our trunk (`sip.trunkPhoneNumber`),
which is our DID even when the brokerage forwards to it. One thing to
verify on the first real forwarded call: what the trunk puts in the
To/Diversion headers.

The PDF's spec table asks for TLS on 5061 and SRTP
(`SIP_MEDIA_ENCRYPT_REQUIRE`, as in `infra/livekit/inbound-trunk.json`).
If du/e& turn out to offer only plain SIP with G.711, an SBC is needed
anyway, to keep the leg to LiveKit encrypted.

## The 17 questions

"P" means a primary source (law text or regulator) was read. "S" means
secondary only. "NF" means not found.

### A. Telecom / TDRA

1. **Non-UAE entity operating the service:** NF officially. In practice,
   every number provider requires a UAE trade licence. Plan on a UAE
   entity, or the brokerage, as subscriber.
2. **Termination outside the UAE (priority):** no explicit rule found
   (NF). du states SIP VoIP is "not permitted" (P, du), and TDRA limits
   VoIP to e& and du (P, 2009 policy). Treat termination abroad as **not
   allowed until du/e& confirm in writing**; see the SBC path above.
3. **Trade or VAS licence:** NF. No TDRA rule on AI voice services was
   found. Consultancy claims of a class licence are unsourced.
4. **Forwarding a brokerage number to our DID:** permitted as a consumer
   feature, free to activate, billed at local rates (P, e& and du pages).
   No limits published.

### B. Data protection / PDPL (Federal Decree-Law 45/2021)

5. **Is it personal data, and what consent, when?** Yes: audio,
   transcripts, numbers and leads are all personal data. Art. 2(1)(c)
   reaches controllers abroad. Consent must be specific, clear and
   provable (Art. 6), and notice must come *before* processing
   (Art. 13(2)). Lawful bases include contract necessity (Art. 4); there
   is no legitimate-interest basis. **Separately, recording a call
   without consent is a crime** (Penal Code Art. 431, Cybercrime Law
   Art. 44, S). Ask for an affirmative yes, not mere notice (see "Still
   open").
6. **Gemini abroad = cross-border transfer?** Treat it as one (inference;
   the law has no transient-processing exception). Art. 22 adequacy: no
   list has ever been published. Art. 23 exceptions include express
   consent and contract necessity.
7. **In-country storage:** none found for real estate. Localisation
   applies to health data, the TDRA IoT policy and government data only (S).
8. **DIFC/ADGM:** those free zones are outside the PDPL and use their own
   laws. **DIFC Regulation 10** (P) requires "clear and explicit" notice
   at first use of an AI system, covering its purposes, outputs (for
   example lead scoring), safeguards and the frameworks followed. A
   one-line "this is an AI" notice is not enough for a DIFC brokerage.
   ADGM is GDPR-like, with standard contractual clauses for transfers.
9. **Retention:** the PDPL sets no fixed period (Art. 5). Brokers must keep
   records for **at least 5 years** (Ministry of Economy Circular 5/2022,
   S; AML-driven). That sets a minimum, not just a maximum.
10. **Executive Regulations unpublished:** still not issued as of late
    2026 (S, Morgan Lewis, Jun 2026). The Data Office was folded into a
    new Federal Authority for AI and Data on 14 Jun 2026. Build to the
    decree-law text, and keep consent and notice versioned so they can be
    changed (the consent rows store a wording version).

### C. AI disclosure and outbound messaging

11. **AI disclosure on inbound calls:** no binding private-sector rule
    found. The 8 Dec 2026 federal AI decree-law covers government bodies,
    and the Dubai AI guidelines are voluntary. Resolution 56/2024 excludes
    calls "made at the request of the Consumer" (S), so inbound calls are
    out of scope, as the PDF expected. DIFC Regulation 10 does apply to
    DIFC tenants. The disclosure stays regardless (`opening_disclosure`
    clip and prompt rule).
12. **Are follow-ups telemarketing under Resolution 56/2024?** Marketing
    SMS and marketing "through social media applications" are in scope
    (S), which would include WhatsApp. There is no explicit transactional
    carve-out. **Built as:**
    - Booking confirmation: service.
    - No-show message: service, with neutral wording.
    - Nurture: marketing. It needs recorded consent and goes out only
      09:00–18:00.
13. **DNC Registry:** it covers calls, and blocks them even with prior
    consent. SMS has its own opt-in regime and the 7726 opt-out. Numbers
    are checked through the operator portal; no API was found. It matters
    for any future outbound calling. For messages, consent plus opt-out
    is what is built.

### D. Real estate / RERA (Dubai)

14. **Is quoting a listing on a call "advertising" needing Trakheesi?** NF
    for phone calls. SMS is a listed advertisement type (P, Trakheesi
    manual), so any listing sent by text should carry its permit number.
    Built: permit numbers are stored per listing and per project, and the
    agent gives them when asked.
15. **ORN/BRN:** Bylaw 85/2006 Art. 12 (P): the broker's name and
    registration number must appear "in all correspondence". Built: the
    agency's ORN goes next to its name on every follow-up in the UAE
    market. A per-broker BRN is not built.
16. **May an AI deal with buyers?** NF; no rule on AI or unlicensed staff
    (Art. 3: only licensed persons may broker). Recommended:
    - The agent works under the brokerage's ORN, with a named supervising
      broker.
    - It discloses that it is an AI.
    - Negotiation and contracts go to a licensed broker.
    The prompt already forbids promises, contract terms and fee or visa
    advice.
17. **Fair Housing equivalent?** None for housing (NF). Federal Decree-Law
    34/2023 bans discrimination on religion, belief, sect, race, colour,
    ethnic origin and gender, but not nationality. Nationality-based
    freehold limits are lawful (Law 7/2006). The agent already refuses
    questions about who lives in an area (§4a) and answers
    ownership/bachelor questions from data only.

## Off-plan (built)

Migration `024_off_plan_and_uae_listing_fields.sql`. Off-plan facts live
on `projects`, because every unit in a tower shares them:
- DLD project number
- construction status, using DLD's set: not started, under construction,
  on hold, completed, cancelled
- escrow account registered (Law 8/2007)
- completion % with its "as of" date
- expected handover
- payment plan: ordered milestones, validated to total 100%
- project advertising permit

Listings gain `completion_status` (`ready` | `off_plan`) and their own
`advertising_permit`. `tenant_settings` gains `brokerage_licence_number`
(the RERA ORN).

- **Agent:** `search_properties` takes `completion_status` and
  `handover_by_year`. `search_properties` and `get_property_details` return
  a nested, injection-screened `project`. The UAE prompt section
  "Off-plan listings":
  - handover is "expected around", never promised;
  - completion % is always given with its date;
  - the plan is read as entered;
  - an on-hold or cancelled project is named as such first;
  - escrow is mentioned only when the project is marked registered;
  - fees, visas and resale go to the knowledge base or an agent.
- **Admin API:** `GET/POST/PATCH/DELETE /admin/tenants/{id}/projects`.
  Deleting a project that still has listings is refused (409), so units
  never silently lose their handover data. The listing endpoints and CSV
  accept the new columns.
- **Dashboard:** a new "Off-plan projects" page with a payment-plan editor
  showing a live total. Properties shows an off-plan badge and the permit,
  and its edit form has completion, project and permit fields. Settings has
  the ORN field (UAE market).
- Not built: `name_ar`, sub-community, service charge per sqft,
  permit/Madmoun QR expiry, a supervising broker BRN, and sync from Dubai
  Pulse `dld_projects-open` (field names unconfirmed; access may need an
  API key). Completion % is entered by hand with its date.

## Messaging (built)

Migration `025_uae_messaging.sql`: `follow_up_channel` (`sms` |
`whatsapp`) and `whatsapp_templates` (Twilio Content SIDs per message and
language). `services/scheduling/followup_channel.py` sends a template when
the sender and the template for that message and language exist, and SMS
otherwise, including when Meta has paused a template.

| Message | Meta category | Template variables | Sent |
|---|---|---|---|
| `visit_confirmation` | utility | `{{1}}` agency (with ORN), `{{2}}` visit time | on booking |
| `no_show` | utility (keep it neutral) | `{{1}}` agency | 08:00–21:00 |
| `nurture` | marketing | `{{1}}` agency | **09:00–18:00 Dubai, AE only**, consent required |

Why templates: a phone call does not open WhatsApp's 24-hour window, so
every message after a call must be pre-approved.

UAE SMS (Twilio guidelines, P) goes out from a registered alphanumeric
sender ID, is **one-way**, and may not contain URLs or phone numbers.
UAE-market texts therefore never say "reply" or "STOP"; they say "call
us". Promotional sender IDs need an `AD-` prefix, and only UAE-registered
entities may send promotional SMS.

**Agency setup steps, each outside this codebase:**
1. Meta Business verification. It takes weeks; Propview must join Meta's
   Tech Provider programme to onboard agencies.
2. A WhatsApp sender in Twilio. The agency's own +971 number works if it
   can receive a code and isn't on the WhatsApp app.
3. Display-name approval.
4. Create the three templates in English and Arabic, and paste the `HX…`
   SIDs into Settings.
5. Register an SMS sender ID (about 2 weeks).

**Consent:** `record_marketing_consent` is a Tool Router tool, UAE only.
- It is removed from the Gemini schema for other markets, and the Tool
  Router refuses it too. US marketing texts need written TCPA consent.
- The prompt asks once, naming the agency: "May [agency] send you messages
  on WhatsApp or by text about properties that match what you're looking
  for? You can ask us to stop at any time."
- The row stores the wording version, the question as asked, and the call
  id.
- Until this existed, nurture went to nobody, because there was never a
  consent row.

Not built:
- Retry handling for WhatsApp error 131049 (per-user marketing cap). It
  arrives through Twilio's status callback, which isn't wired up.
- A same-day "no repeat contact after a refusal" rule, beyond the existing
  one-nurture-per-lead ledger.
- The 7726 opt-out mention.

## Still open: decisions for counsel or the business

- **Recording consent (B5):** today a notice plays and staying on the line
  is treated as consent. The PDPL research says get an affirmative yes. A
  hard gate means the call cannot proceed until the caller answers, and a
  "no" ends or transfers the call. That changes the opening of every UAE
  call, so it was not built without a decision.
- **Who subscribes to the trunk, and where calls terminate** (A1, A2).
- **DIFC/ADGM brokerages:** a per-tenant jurisdiction setting and the
  longer Regulation 10 notice. Not built.
- **Retention:** brokers' 5-year minimum versus PDPL minimisation. The
  existing `tenant_data_retention` can be set per tenant, but its default
  was chosen for the US.
- **Processing agreement** with each brokerage, and a DPIA for lead
  scoring (Art. 21). Art. 18 lets a caller object to automated decisions;
  lead priority is advisory, but say so in the notice.
- **Arabic wording** of every clip and message still needs a native
  speaker's review (§4a).

## Verification (2026-12-20, this machine)

- Unit and integration suites, real local Postgres and Redis:
  - tool-router 194
  - admin-api 196
  - orchestrator 275
  - prompts 94
  - scheduling 94
  - follow-up-manager 35
  - dashboard vitest 23, plus `vite build`
- Live, real Gemini (`gemini-3.1-flash-live-preview`) and a real Tool
  Router, typed text, not audio:
  - `ae_2_marketing_consent` passed: the agent asked once and called
    `record_marketing_consent(granted=true)`. **That run is not valid
    evidence that the consent was stored.** The harness could not sign
    tool calls (it lacked `CALL_TOKEN_PRIVATE_KEY`), so every tool call
    failed locally, and the check looks at what Gemini requested, not
    whether the request succeeded.
  - `ae_1_off_plan` failed in that same run: its search errored, so the
    agent said it had "trouble looking that up". This is not a verdict on
    the off-plan wording.
  - Fixed: `run_scenarios.py` now also loads `services/orchestrator/.env`.
    Both tools were then confirmed over real HTTP with signed calls.
  - The re-run then hit the free-tier Gemini quota. **Re-run
    `python run_scenarios.py ae_` once quota allows.**
- Not verified: anything involving Twilio, Meta or a real UAE number.
