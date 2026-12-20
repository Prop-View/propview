# UAE telephony / regulatory / infra research for an inbound AI voice agent (LiveKit Cloud + Gemini Live)

Researched 2026-12-20. Web research only; this is not legal advice. Labels used throughout:
- **[CONFIRMED]**: stated on a primary or official source (the operator, regulator or vendor's own page or terms).
- **[SECONDARY]**: third-party, reseller, law-firm or vendor-blog statement, or my inference.
- **[NOT FOUND]**: searched and could not find.

---

## TL;DR

1. **du Business SIP Trunk exists, priced publicly**, but it is sold as an IP-PBX trunk replacing ISDN 30, and du's own FAQ says *"VOIP calls on SIP are currently not permitted in the UAE."* du publishes no TLS/SRTP, codec or auth specs, and the trunk is meant to terminate on **your own PBX**. Nothing official says a du/e& trunk may be pointed at a cloud SIP endpoint outside the UAE. Every reseller says a **UAE trade licence + establishment card** is needed for a UAE local number. A non-UAE entity therefore realistically needs a UAE legal entity (free-zone company) to get a du/e& trunk.
2. **TDRA**: only two licensees (e&, du) may provide public telecom/VoIP services. The 2009 VoIP Policy (v2.0) says the TDRA does not intend to license others, and that licensees may **block** unlicensed VoIP over their networks. No explicit "media must stay in-country" rule was found, but the regime is licensee-centric. Treat termination of a UAE DID on a foreign cloud as a question to put in writing to du/e& and to a UAE telecom lawyer.
3. **No TDRA rule specific to AI voice agents found** on an official source. Telemarketing rules (Cabinet Resolutions 56/57 of 2024) are about *outbound* marketing. Vendor blogs claim a TDRA 2025 "AI disclosure" guideline, but I could not verify it. PDPL treats voice as personal data. Call recording without consent is reportedly a criminal offence (secondary source).
4. **Call forwarding**: e& mobile call forwarding (`*21*`) is free to activate, and forwarded legs are billed "as per your local call rates" [CONFIRMED]. du Hosted Voice and ISDN 2 include free forwarding [CONFIRMED]. du/e& business forwarding has no published limits.
5. **CPaaS alternatives**: Twilio sells UAE geographic numbers that are **inbound-only**, with outbound strictly prohibited [CONFIRMED]. Its regulatory page lists requirements only for toll-free (+971 800, worldwide address + LOA), and its reachability table shows domestic inbound as "N/A". Telnyx sells UAE local numbers on SIP connections but requires a UAE trade licence + establishment card, and they are inbound-only. CloudTalk states *"local numbers are not available to non-UAE companies"*. Voyced, conversely, says its UAE numbers *cannot* go to UAE-registered companies.
6. **LiveKit Cloud** has a `me` realtime region group (**Saudi Arabia, UAE**) and a `saudiarabia` group. Region pinning needs the Scale plan or higher and LiveKit must enable it. **SIP regional endpoints list `sa` (Saudi Arabia) but no UAE**, and there are no Middle-East static IPs. Agent hosting regions are US/EU/Mumbai only. EU is the only documented data-residency offer.
7. **Gemini**: the Gemini API / AI Studio **is available in the UAE** [CONFIRMED]. Vertex AI has Middle East regions (me-central1 Doha, me-central2 Dammam), and the locations page has rows for `gemini-3.8-live` and `gemini-live-2.5-flash-native-audio` in its Middle East table, but the extraction could not read the per-region cells. Vertex **data residency (ML processing) guarantees for Live models exist only for US and EU**. There is **no Google Cloud UAE region**.

---

## 1. du / e& Business SIP trunk: eligibility, documents, specs, pricing

### du Business SIP Trunk: https://www.du.ae/siptrunk
[CONFIRMED, du's own page, fetched 2026-12-20]
- Plans (AED/month + 5% VAT; **AED 1,000 one-time activation; 12-month contract**):

| Plan | AED/mo | Channels | DIDs |
|---|---|---|---|
| Business SIP 10 | 580 | 10 | 100 |
| Business SIP 20 | 1,120 | 20 | 100 |
| Business SIP 30 | 1,650 | 30 | 100 |
| Business SIP 60 | 3,180 | 60 | 100 |
| Business SIP 100 | 5,000 | 100 | 200 |

- Included: caller number display, per-second billing, unlimited local and national calls, 24/7 support.
- FAQ: *"VOIP calls on SIP are currently not permitted in the UAE."*
- FAQ: **du does not provide a PBX**; the customer buys their own. SIP phones are not included. The marketing describes the service as "voice services on an IP PBX".
- FAQ: only ISDN 30 can be migrated to SIP.
- Subscription: new customers visit a du store "with required documents"; the page does not list the documents.
- [NOT FOUND] on du's site: TLS/SRTP, codecs, IP-allowlist vs digest auth, the access/connectivity requirement (du internet/MPLS), eligibility of non-UAE entities, or a document list.

du Business Voice overview: https://www.du.ae/enterprise/fixed/voice [CONFIRMED]. Business Trunk Line, Landline and Hosted Voice are AED 95/month. ISDN 30 is AED 2,400/month. National 800 is AED 100 minimum spend. Hosted Voice and ISDN 2 include free call forwarding.

Dubai Chambers member listing for du: https://www.dubaichambers.com/en/w/du [CONFIRMED partner page]. "SIP Trunks starting at 10 channels."

[SECONDARY] du SIP technical notes from third parties:
- Yeastar setup guide (page was 403 to fetch; search snippet only): du SIP domain `du.ae`, codecs set to u-law/a-law (G.711). https://support.yeastar.com/hc/en-us/articles/26822145151769-How-to-connect-the-DU-sip-trunk-to-the-Yeastar-PBX
- Cisco community thread (2022): du returned 484 until the destination used the `du.ae` hostname. https://community.cisco.com/t5/ip-telephony-and-phones/sip-trunk-outgoing-call-not-working/m-p/4699023/highlight/true?attachment-id=217938
- These suggest a **registration/hostname-based, G.711 trunk on a customer PBX**. No source mentions TLS 5061 or SRTP. **Inference:** assume plain UDP/TCP SIP + RTP over du's access circuit unless du confirms otherwise. LiveKit inbound trunks can accept non-TLS SIP, but you would be carrying unencrypted media over the public internet to a foreign endpoint, which is exactly what the "VoIP not permitted" FAQ line makes risky.

[SECONDARY] Documents for a du corporate account: trade licence, authorised signatory's passport + Emirates ID, MoA/AoA, tenancy or flexi-desk lease. https://www.meydanfz.ae/blog/telecoms-internet-uae-office (free-zone marketing page)

### e& (Etisalat) SIP / business voice
- **TrustTalk**: https://www.eand.ae/en/enterprise-and-government/enterprise-solutions/managed-services/trusttalk.html [CONFIRMED marketing]. *"a fully managed SIP based Voice Connectivity solution"*, "High availability SIP Trunk with backup", "Certified devices from e&", device management included, channels scalable. **No specs, channel counts or pricing**; the page has a "Contact sales" link only.
- **CloudTalk Enterprise brochure** (hosted UC; DID ranges migrate from PRI/SIP; available only within the UAE): https://www.eand.ae/content/dam/etisalat/business-docs/enterprise-and-government/business-brochures/cloud-talk.pdf [CONFIRMED via search snippet]
- **Microsoft Teams Direct Routing brochure**: https://www.eand.ae/content/dam/etisalat/business-docs/enterprise-and-government/business-brochures/microsoft-direct-routing-brochure.pdf (too large to fetch, >10 MB). Direct Routing implies an e&-managed SBC.
- **Office Presence** (SMB cloud PBX, AED 125/month, 12 months, includes a SIP phone and 7,500 fixed-to-fixed minutes): https://www.eand.ae/en/smb/products/fixed-services/business-landline/office-presence.html [CONFIRMED]. The application form lists the documents: https://etisalat.ae/content/dam/etisalat/business-docs/smb/2024/office-presence-pro-application-form-en.pdf (not fetched).
- [NOT FOUND] e& public specs on TLS/SRTP, codecs, auth model, or whether a bare trunk without e& CPE/PBX is offered. **Inference:** e& delivers SIP as a *managed* service with e&-certified CPE, which makes "point the trunk straight at LiveKit Cloud" unlikely without an on-prem or in-UAE SBC.

### Can a non-UAE entity get one?
- [NOT FOUND] Neither du nor e& publishes eligibility for foreign entities.
- [SECONDARY, consistent across sources] A UAE trade licence (and usually an establishment card and Emirates ID of the signatory) is required:
  - AVOXI: "the local authority requires phone numbers to be registered with this trade license", and the licence must have more than 3 months' validity (search snippet). https://support.avoxi.com/phone-number-requirements/document-required-trade-license-uae-did
  - Telnyx: UAE trade licence + establishment card + LOA/POA. https://support.telnyx.com/en/articles/3739751-united-arab-emirates-did-requirements (search snippet; direct fetch 404'd)
  - CloudTalk: *"local numbers are not available to non-UAE companies"*. https://help.cloudtalk.io/en/articles/11397627-getting-local-numbers-and-making-calls-in-the-united-arab-emirates
- **Practical conclusion (inference):** you need a UAE entity (a free-zone company is typical), or you need **the brokerage (the end customer) to be the subscriber**, with you as their vendor. The second fits the "brokerage forwards its existing number" model.

## 2. TDRA rules on VoIP / SIP termination abroad

- **TRA Regulatory Policy: Voice over Internet Protocol, v2.0, 30 Dec 2009** (copy hosted by Cyrilla; I extracted the text from the PDF): https://cyrilla.org/api/files/1518604343550l3bu235lqf2pf754dfwjc3di.pdf [CONFIRMED regulator text; may be superseded, and I found no newer VoIP policy]
  - §3.1: providing VoIP that involves a Regulated Activity needs a Licence. *"At present there are two Licensees… It is not the TRA's present intention to issue any further Licences that would allow the holders… to provide VoIP Services."*
  - §3.2: a licensee *"will be entitled to block"* VoIP provided by an unlicensed person over its network.
  - §3.3–3.4: the policy does not apply to VoIP exclusively within a **Closed Group Network** (single entity or group, *not interconnected* with the PSTN).
  - The "Public Telecommunication Network" definition includes networks *"situated… outside of the State"* operated to provide services to users for a fee. **Inference:** a foreign cloud that takes PSTN calls on UAE numbers could fall under it.
  - §6.3: licensees must comply with national-security and lawful-intercept requirements for VoIP networks.
- DLA Piper Telecoms guide, UAE (last modified 29 Oct 2025): https://intelligence.dlapiper.com/telecoms/?c=AE [SECONDARY, law firm]
  - A TDRA licence is required to provide public telecom services to and within the UAE. There is a duopoly (e&, du, plus the Virgin Mobile MVNO). Unlicensed provision carries fines and imprisonment up to AED 1m.
  - Since COVID the TDRA has relaxed its position and published a list of providers allowed "limited VoIP services". International operators generally serve UAE customers through contracts with e&/du.
- Licensed VoIP apps list (Teams, Zoom, Webex, Botim and others) [SECONDARY, press]: https://www.khaleejtimes.com/business/tech/internet-calls-in-uae-17-voip-apps-that-are-legally-allowed?amp=1 and https://gulfnews.com/living-in-uae/telephone-internet/12-free-paid-voice-calling-apps-in-the-uae-1.1662740840062. I could not reach the official TDRA list.
- du's own FAQ: *"VOIP calls on SIP are currently not permitted in the UAE."* https://www.du.ae/siptrunk [CONFIRMED]
- **Must media and signalling stay in-country?** [NOT FOUND] I found no explicit TDRA text requiring this. However:
  - Twilio's toll-free terms say calls to a UAE toll-free number *"must terminate in the United Arab Emirates"* [CONFIRMED]: https://www.twilio.com/en-us/legal/service-country-specific-terms/uae-phone-numbers (last updated 1 Jan 2021).
  - Several CPaaS providers do terminate UAE *geographic* DIDs on infrastructure abroad (Twilio, Telnyx).
  - **Inference:** the market practice of overseas termination via a licensed carrier's wholesale DIDs exists, but it is the carrier's licence that covers it. For du/e& retail trunks, ask the operator in writing.

## 3. Licensing for an AI answering service / AI voice rules

- [NOT FOUND] No official TDRA instrument on AI voice agents, and no official confirmation that an inbound AI answering service needs a VAS/class licence.
- [SECONDARY] Consultancy guides say VAS providers need a TDRA Class Licence plus an e&/du partnership. The fee figures conflict (AED 5k–30k). https://uaefreezonefinder.com/uae-telecom-value-added-services-guide-2026/. The same source suggests SaaS reselling of foreign cloud services generally does not make you a telecom operator. That is low reliability; confirm with counsel.
- Telemarketing (outbound) rules, Cabinet Resolutions 56 & 57 of 2024: prior TDRA approval, DNCR, 9am–6pm calling window, numbers registered under the commercial licence. [SECONDARY, law firms] https://www.clydeco.com/en/insights/2024/07/uae-tightens-telemarketing-regulations-what-you-ne and https://www.morganlewis.com/zh-cn/blogs/sourcingatmorganlewis/2024/07/telemarketing-in-an-evolving-legal-landscape-uae-adopts-regulations-on-telemarketing-activities. **Inbound-only answering is not telemarketing**, but follow-up SMS/WhatsApp or callbacks could be.
- CBUAE Circular 3/2026 (financial institutions only) addresses AI agents and robocalls in telemarketing. [SECONDARY] https://cms.law/en/are/legal-updates/new-telemarketing-rules-what-the-cbuae-s-latest-regulation-means-for-licensed-financial-institutions-in-the-uae. Not directly applicable to real estate.
- Unverified vendor claim: a TDRA "Guidelines for Telemarketing Calls" (2025) mandates AI disclosure. The blog gives no document number or URL. https://callsphere.ai/blog/vw9d-ai-voice-uae-tdra-2026
- Privacy [SECONDARY, Softcery guide, 22 Jun 2026]: https://softcery.com/lab/middle-east-voice-ai-regulations-founders-guide.md
  - PDPL (Federal Decree-Law 45/2021) treats voice as personal data; its Executive Regulations were still unpublished as of mid-2026.
  - Recording without all parties' consent is reportedly criminal (Penal Code Art. 378; Cybercrime Law 34/2021 Art. 44).
  - DIFC Regulation 10 effectively requires AI disclosure for data processed by autonomous systems.
  - A new federal AI and Data Authority was approved in June 2026.
  - **Recommendation (inference):** disclose the AI and the recording at call start. The project already has an AI-disclosure first turn.

## 4. Call forwarding (unconditional divert) to another UAE number

- e& mobile call forwarding: `*21*05xxxxxxxx#` (all), `*67*` (busy), `*61*` (no answer), `*62*` (unreachable). *"free… no rental or subscription fees"*; *"Usage charges are as per your local call rates."* https://www.eand.ae/en/c/mobile/add-ons/call-services-call-forwarding.html [CONFIRMED]
- du Hosted Voice: *"Call forwarding is a free service"*; ISDN 2 also includes free forwarding. https://www.du.ae/enterprise/fixed/voice [CONFIRMED]
- 2012 report that e& and du started charging forwarded legs at the outgoing-call rate: https://www.zawya.com/en/business/etisalat-and-du-impose-fee-on-call-forwarding-itsmz0ci [SECONDARY, old; the fetch returned 400, so this is the search snippet only]
- **Inference:** forwarding a brokerage's landline to a du **fixed** DID is a fixed-to-fixed local call. That is often free or bundled (du SIP includes unlimited local/national; e& Office Presence includes 7,500 fixed-to-fixed minutes). Forwarding a **mobile** to a fixed DID is billed at the mobile plan's local rate.
- [NOT FOUND] Any published limit on concurrent forwarded calls, or any regulatory prohibition on forwarding. Practical limit: forwarded concurrency is bounded by the destination trunk's channels (for example, 10 on du SIP 10).
- Caller ID on forwarded calls (whether the original CLI or the brokerage's number is presented): [NOT FOUND]. Test this, because it matters for tenant resolution: the To/Diversion header may carry the brokerage's number or only the DID.

## 5. CPaaS alternatives for +971 DIDs on an external SIP URI

| Provider | +971 offered? | Inbound to own SIP? | Requirements | Source / label |
|---|---|---|---|---|
| **Twilio** | Geographic + toll-free (+971 800) | Yes (Elastic SIP / Voice). Geographic numbers are **inbound-only**, outbound strictly prohibited "including SIP Trunk". The reachability table shows domestic inbound "N/A" and international inbound "N/A"; only toll-free is reachable in-country. | Regulatory page lists only toll-free: name + address anywhere in the world + signed LOA | [CONFIRMED] https://www.twilio.com/en-us/guidelines/ae/voice, https://www.twilio.com/en-us/guidelines/ae/regulatory, https://www.twilio.com/en-us/legal/service-country-specific-terms/uae-phone-numbers |
| **Telnyx** | Local numbers | Yes, assigned to a "SIP connection". Telnyx also advertises a Dubai PoP with GPUs (page modified 2026-04-22). | Business only, no outbound; LOA/POA + **UAE trade licence + establishment card** + local address | [CONFIRMED] https://telnyx.com/phone-numbers/united-arab-emirates.md, https://telnyx.com/united-arab-emirates.md; requirements from support-article snippet: https://support.telnyx.com/en/articles/3739751-united-arab-emirates-did-requirements |
| **CloudTalk** (UCaaS, not raw SIP) | Local (inbound-only), toll-free | n/a | Local: trade licence, establishment card, LOA, sponsor passport + Emirates ID, same-city address, UAE Pass Party ID; 4–5 weeks. **Not for non-UAE companies.** Fully reachable from UAE numbers. | [CONFIRMED vendor] https://help.cloudtalk.io/en/articles/11397627-getting-local-numbers-and-making-calls-in-the-united-arab-emirates |
| **CommPeak** | Local 04/02 (two-way claimed), 600 national + 800 toll-free (inbound-only) | Routes to a SIP trunk | Company registration, representative ID, proof of address, LOI; ~72h | [SECONDARY vendor marketing] https://www.commpeak.com/services/virtual-numbers-dids/coverage/united-arab-emirates |
| **AVOXI** | UAE DID, 600 numbers | SIP / BYOC | UAE trade licence (>3 months validity), Party ID | [SECONDARY] https://www.avoxi.com/uae-600-numbers, https://support.avoxi.com/phone-number-requirements/document-required-trade-license-uae-did |
| **Voyced** | DIDs + toll-free | SIP | Trade licence + establishment card + LOA. *"Numbers cannot be assigned to companies registered in the UAE"*; no outbound CLI | [CONFIRMED vendor KB] https://www.voyced.eu/clients/knowledgebase/244/United-Arab-Emirates-UAE.html |
| **Zoom Phone** | ITFS only, inbound-only | n/a | Address **outside** the UAE + LOI (updated 1 Dec 2026) | [CONFIRMED] https://www.zoom.com/en/phone-number-requirements/uae/ |
| **DIDLogic** | Claims UAE inbound DIDs over SIP without a UAE entity | SIP | Not stated | [SECONDARY marketing] https://didlogic.com/virtual-phone-numbers/uae/ |
| **Plivo** | UAE page covers SMS only ("contact support for number types") | ? | ? | [NOT FOUND for voice] https://www.plivo.com/sms/coverage/ae/ |
| **Vonage, Infobip** | — | — | — | [NOT FOUND] |
| **Unifonic** | Launched voice in UAE (Nov 2022). SIP/BYOC documented for KSA only. | ? | ? | [SECONDARY] https://www.unifonic.com/en/resources/unifonic-launches-voice-in-the-uae |

Notes:
- Mobile prefixes (05x) cannot be hosted via VoIP providers [SECONDARY, CloudTalk]. Some sources also say UAE carriers refuse local numbers for call-centre providers [SECONDARY, CloudTalk]. **That could affect an "AI answering service" classification**, so describe the use case as the brokerage's own inbound line.
- **Key conflict:** Twilio's table implies its UAE geographic numbers are not reachable domestically. If true, they are useless for the forwarding model, where callers and forwarding lines are in the UAE. Verify with a test call before relying on Twilio. Telnyx and CloudTalk-style local numbers (with a trade licence) are reachable domestically.
- Because forwarding from the brokerage's line is the plan, an alternative that avoids owning +971 inventory is to have the **brokerage forward to an international DID** (for example a Twilio US/UK number). That is technically simple but bills as an international forward on the brokerage's line, and it is a regulatory grey area. [Inference]

## 6. LiveKit Cloud regions

- Regions and endpoints: https://docs.livekit.io/deploy/admin/regions/endpoints.md [CONFIRMED, fetched 2026-12-20]
  - Realtime region groups include **`me` Middle East: "Saudi Arabia, UAE"** (in-region redundancy: Yes) and `saudiarabia` (no redundancy).
  - Regional **SIP** endpoints `{sip_subdomain}.{region}.sip.livekit.cloud` exist for eu, india, **sa (Saudi Arabia)**, us, japan, aus, canada. **No UAE/`me` SIP endpoint.**
  - Outbound `destination_country` codes include **`ae`**.
  - Static IPs exist only for Canada/EU/India/Japan/Mexico/US. There is **no Middle East static IP range**, so a du/e& IP allowlist would need wildcard domains or no allowlist.
  - Agent deployment (LiveKit-hosted agents): `us-east`, `eu-central`, `ap-south` (Mumbai) only.
- Region pinning: https://docs.livekit.io/deploy/admin/regions/region-pinning.md [CONFIRMED]. Requires the **Scale plan or higher**, and *"LiveKit must enable region pinning for your project."* It has no automatic failover. *"Pinning a project to a region doesn't change where that data is stored."*
- Telephony region pinning: https://docs.livekit.io/telephony/features/region-pinning.md [CONFIRMED]. Codes `aus, canada, eu, india, japan, sa, us`.
- Data residency: https://docs.livekit.io/deploy/admin/regions/data-residency [CONFIRMED]. **EU only** (Frankfurt). No Middle East data-residency offering.
- Community question about UAE/ME pinning (Jan 2026): the answer only linked docs. https://community.livekit.io/t/how-to-specify-a-region-for-sip-ingress-and-room-hosting/160
- **Inference:** the best current option is to point the trunk at `<sub>.sa.sip.livekit.cloud` (Saudi) and/or pin realtime to `me`. The orchestrator worker (self-hosted, since the project runs its own worker) can run in a GCP Middle East region (me-central1 Doha / me-central2 Dammam) or on a UAE cloud (Azure UAE North, Oracle Dubai/Abu Dhabi, AWS me-central-1 UAE). Media will leave the UAE for Saudi Arabia in any case.

## 7. Gemini / Vertex AI availability

- **Gemini API and Google AI Studio are available in the UAE** [CONFIRMED]: https://aistudio.google.com/docs/available-regions.md.txt (redirect target of https://ai.google.dev/gemini-api/docs/available-regions); the page lists "United Arab Emirates" and carries no date. Note that the Gemini Developer API gives no regional processing control.
- Vertex AI generative AI locations: https://docs.cloud.google.com/vertex-ai/generative-ai/docs/learn/locations [CONFIRMED partially]
  - The page has a Middle East table (me-west1 Tel Aviv, **me-central1 Doha**, **me-central2 Dammam**) that includes rows for `gemini-live-2.5-flash-native-audio` and `gemini-3.8-live`. The fetch tool could not read the availability cells (likely checkmark icons), so **per-region Live API availability in Doha/Dammam is unverified**. Check this in the console.
  - A user forum report says the Live API is unsupported on regional endpoints outside the US/EU: https://discuss.google.dev/t/live-api-ml-processing-in-northamerica-northeast1-canada-for-gemini-live-2-5-flash-native-audio/405391 [SECONDARY]
- Vertex data residency: https://docs.cloud.google.com/vertex-ai/generative-ai/docs/learn/data-residency [CONFIRMED]
  - Live models have ML-processing residency **only in the US and EU multi-regions**.
  - *"regional online ML processing outside the US and EU requires Single Zone Provisioned Throughput"*.
  - The `global` endpoint *"may be processed in any Google Cloud location"*.
- **No Google Cloud region in the UAE** [inference from the region lists: the Middle East regions are Doha, Dammam and Tel Aviv].
- Firebase AI Logic location list (Vertex Gemini in me-central1/me-central2): https://firebase.google.com/docs/ai-logic/locations?api=vertex [SECONDARY]

---

## Open questions to put to du / e& / counsel (in writing)

1. Will du/e& deliver a Business SIP trunk over the public internet to a **non-UAE cloud SIP endpoint** (LiveKit Cloud Saudi, `*.sa.sip.livekit.cloud`), or must it terminate on CPE/an SBC in the UAE? Do they support TLS/SRTP, and which auth model (IP allowlist or registration)?
2. Can a foreign company subscribe, or must the subscriber be a UAE entity or the brokerage itself?
3. When a brokerage's number is forwarded to the DID, which number appears in the SIP To / Diversion / History-Info headers?
4. Is an inbound AI answering service on a licensee's trunk a TDRA-regulated activity (VAS/ICT class licence), and does PDPL require in-country processing of real-estate call audio?
5. If the bar is "must terminate in the UAE": deploy a small SBC (for example Kamailio or a commercial SBC) on a UAE cloud (Azure UAE North / AWS me-central-1 / Oracle Dubai), registered to the du trunk. Then forward to LiveKit over TLS/SRTP.
