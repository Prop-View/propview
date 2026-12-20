# UAE post-call messaging (SMS / WhatsApp) and calling-rule research

Researched 2026-12-20. Labels: **[P]** primary/official text or the provider's own docs. **[S]** secondary (law firm, news, vendor). **[NF]** not found.

**Main caveat.** I could not retrieve the official text of Cabinet Resolution 56/2024. The Ministry of Economy PDF returned HTTP 503 and the uaelegislation.gov.ae download returned 403 with bot blocking. Every Resolution 56/57 detail below therefore comes from search-engine snippets of the Ministry PDF, the official WAM/Ministry announcement as reported in news, or law-firm summaries. Before launch, a human should read the official PDF:
- Ministry of Economy (English): https://www.moet.gov.ae/documents/20121/0/English+%D9%82%D8%B1%D8%A7%D8%B1+%D9%85%D8%AC%D9%84%D8%B3+%D8%A7%D9%84%D9%88%D8%B2%D8%B1%D8%A7%D8%A1+%D8%B1%D9%82%D9%85+56+%D9%84%D8%B3%D9%86%D8%A9+2024+%D8%A8%D8%B4%D8%A7%D9%94%D9%86+%D8%AA%D9%86%D8%B8%D9%8A%D9%85+%D8%A7%D9%84%D8%AA%D8%B3%D9%88%D9%8A%D9%82+%D8%B9%D8%A8%D8%B1+%D8%A7%D9%84%D9%85%D9%83%D8%A7%D9%84%D9%85%D8%A7%D8%AA+%D8%A7%D9%84%D9%87%D8%A7%D8%AA%D9%81%D9%8A%D8%A9.pdf/8a81f5d0-ab74-b8a2-653b-657bf9b2544f?t=1725007365303
- UAE Legislation portal: https://uaelegislation.gov.ae/en/legislations/2519 (Res. 56) and /2523 (Res. 57, penalties)

---

## 1. Cabinet Resolution No. 56 of 2024 (telemarketing) and No. 57 of 2024 (penalties)

**Dates.** Published 28 June 2024 and in force 27 August 2024 [S: Morgan Lewis https://www.morganlewis.com/blogs/sourcingatmorganlewis/2024/07/telemarketing-in-an-evolving-legal-landscape-uae-adopts-regulations-on-telemarketing-activities ; Clyde & Co https://www.clydeco.com/en/insights/2024/07/uae-tightens-telemarketing-regulations-what-you-ne].

**Who is covered.** All companies licensed in the UAE, including free-zone companies, that market products or services through telemarketing. Individuals may not market from personal numbers. [P snippet of the Ministry PDF; S: Clyde & Co]

**Channels.** The official announcement says the rules cover marketing by call to a landline or mobile and that "this includes marketing text messages and marketing messages through social media applications." [S, quoting the official announcement: Khaleej Times https://www.khaleejtimes.com/uae/new-telemarketing-rules-in-uae-timings-fines-exemptions-explained ; Chambers https://chambers.com/articles/new-telemarketing-rules-and-regulations-in-the-uae-a-comprehensive-guide-to-fines-and-enforcement ; Morgan Lewis]
- So **marketing SMS and marketing WhatsApp messages are in scope.** WhatsApp is not named but falls under "social media applications" on any natural reading [S].
- The operational rules (hours, call-backs, recording) are written for calls. How the 9:00–18:00 window maps onto messages is not spelled out in any source I could read [NF].

**Inbound calls and consumer-requested contact.** The Ministry's English text, as quoted in snippets, says the provisions do not cover "Marketing Phone Calls made at the request of the Consumer" [P snippet]. Khaleej Times: "Firms will not be penalised for making phone calls initiated at the consumer's request" [S]. A vendor reads this as meaning an inbound call is not a marketing call at all [S: https://lumaa.ai/uae-ai-calling-compliance.html ; https://clodiahq.com/resources/uae-telemarketing-rules-ai-calls/].
- **Is a follow-up to someone who called us "marketing"?** No source has tested this. Lumaa says returning a portal enquiry "has not been tested" in any citable decision [S].
- A booking confirmation or an "about the appointment you booked" message is service content, not marketing.
- A "didn't book yet, here are more listings" nurture message is promotional. The careful reading treats it as marketing that is outside the consumer-request carve-out.

**Transactional carve-out.** Resolution 56 has no explicit transactional or service exemption beyond the consumer-request exclusion [NF]. Transactional SMS is handled by the separate TDRA SMS regime (section 4).

**Obligations (mostly Art. 4 and Art. 5), from summaries:**
| Item | Rule | Source |
|---|---|---|
| Prior approval | TDRA approval needed before telemarketing | S: Clyde & Co, Morgan Lewis, Chambers |
| Hours | Marketing calls only 09:00–18:00 | P snippet; S: Khaleej Times, Clyde & Co, The National 2026 |
| Frequency | No call-back the same day after a rejection. If the consumer does not answer or ends the call: at most once a day and twice a week | S: Khaleej Times (quotes); P snippet |
| Recording | Record marketing calls and tell the consumer at the start of the call | S: Khaleej Times, Chambers |
| Introduction | State the company name and the purpose of the call at the start, then ask whether the consumer wishes to continue before marketing | S: Morgan Lewis, Khaleej Times |
| Automated systems | Automated dialling or communication systems are allowed if they comply. The National (2026): automated systems are permitted "if the caller asks the consumer for consent at the start of the call" | S: Khaleej Times; The National https://thenationalnews.com/news/uae/2026/08/06/dh19-million-in-fines-issued-and-9400-numbers-disconnected-for-telemarketing-violations |
| Numbers | Use local numbers from UAE-licensed operators, registered under the company's trade licence | S: Chambers, Clyde & Co |
| DNCR | Do not market to numbers on the DNCR. Train staff on the DNCR | S: all |
| Data | Disclose the database source to TDRA on request. Do not disclose or trade consumer data without consent | S: Morgan Lewis, Chambers |
| Consent | Explicit consent appears only as (a) asking to continue at the start of the call and (b) data-sharing consent | S |

**Penalties (Resolution 57, AED, first / second / third offence)** [S: Chambers]
- No prior approval: 75k / 100k / 150k
- Unregistered numbers: 25k / 50k / 75k
- Contacting a DNCR number: 50k / 75k / 150k
- Not recording calls or not giving the recording notice: 10k / 20k / 30k
- Calls outside the permitted hours and other unethical practices: 10k–75k
- Excessive follow-ups or improper automated systems: 10k–50k
- Data disclosure without consent: 50k, rising to 150k
- Individuals: 5k plus suspension, then 20k plus 3 months, then 50k plus 12 months
- Also possible: warnings, suspension, and licence cancellation

**Enforcement status.** By August 2026, TDRA had issued more than AED 19M in fines, cut 9,433 numbers, and detected 3,301 violations [S: The National]. e& lists further enforcement from 1 September 2026, covered in section 2.

## 2. TDRA Do Not Call Registry (DNCR)

- **What it is.** A national registry, in place since September 2022, of numbers that do not want promotional calls. Calls to listed numbers are barred "even if the caller has prior consent" [P: e& https://www.eand.ae/en/smb/dncr.html].
- **Who must check.** Any business making promotional calls, including overseas teams calling on behalf of a UAE business. From September 2026, organisations must regularly check their call lists against the registry [P: e&].
- **How businesses check.** Through the operator. With e&, it is the Business Online Portal, Settings, "Promotional Calls Settings", with a bulk inquiry option. It is free and no API is documented [P: e&]. For du, see https://www.du.ae [NF for detail].
- **Consumer registration.** SMS "DNCR" to 1012 (e&/du) [P: e&]. The National (2026) gives 2211 as the TDRA route, including for reporting violations [S].
- **Enforcement from 1 September 2026** [P: e&]:
  - Black points are assigned to the offending number.
  - At 5 points, the number goes on the Do Not Originate Register (outgoing calls barred; AED 5,000 per number to remove).
  - At 25 points on a trade licence, the business cannot buy telecom services or new numbers.
- **Does it cover SMS?** The e& DNCR page addresses calls only [P: e&]. Promotional SMS has its own opt-in/opt-out regime (consent database and 7726 opt-out, section 4). Resolution 56 brings marketing SMS within "telemarketing", so checking the DNCR before marketing SMS is a prudent reading but not confirmed [S/NF].

## 3. AI disclosure

- **Federal, private sector.** No UAE federal law requires a private business to disclose that a caller or agent is an AI [NF]. The federal decree-law on AI of 8 December 2026 applies to federal government entities only. Private-sector and free-zone use is out of scope, though the Cabinet may later regulate AI use in federally regulated professions [S: Al Tamimi https://www.tamimi.com/news/uaes-new-ai-government-law-what-it-means-for-private-businesses/ ; WAM https://www.wam.ae/en/article/c3ncxte-uae-government-issues-federal-decree-law ; The National https://www.thenationalnews.com/news/uae/2026/12/08/uae-issues-new-rules-for-ai-use-in-federal-government/].
- **Resolution 56.** No AI-specific duty [S: Lumaa, Clodia]. For automated marketing calls it requires the company and purpose to be stated and consent to continue to be asked at the start. This applies to outbound marketing only.
- **Dubai AI Principles and Ethics Guidelines (2019, Digital Dubai) and the UAE AI Charter (2024).** Voluntary principles: transparency, explainability, accountability [S: https://smartdubai.ae/initiatives/ai-principles-ethics (page timed out) ; ITU case study]. The guidelines are not binding.
- **DIFC Data Protection Regulation 10 (autonomous and semi-autonomous systems, 2023).** This is the only binding AI-notice rule found. A "Deployer" (controller) must give notice at initial use of, or access to, a service that uses such a "System" to process personal data. The notice must disclose the technology and processes, the purposes, the outputs, and the safeguards. High-risk processing needs an Autonomous Systems Officer and certification [S: Mayer Brown, Jan 2026 https://www.mayerbrown.com/en/insights/publications/2026/01/ai-regulation-in-the-difc-personal-data-processed-through-autonomous-and-semi-autonomous-systems ; Clyde & Co 2026 https://www.clydeco.com/en/insights/2026/01/regulation-10-of-the-difc-data-protection-law]. It applies only to DIFC-regulated deployers. Most mainland Dubai brokerages are RERA/DLD-licensed and outside the DIFC, but a DIFC-registered tenant would be in scope. An AI voice agent processing caller data is plausibly a "System".
- **UAE PDPL (Federal Decree-Law 45/2021).** In force, but the executive regulations were still unpublished as of the latest sources [S: Chambers 2026 https://chambers.com/practice-guides/guides/data-protection-privacy-2026/uae/trends-and-developments]. The PDPL has general transparency and automated-processing provisions but no explicit "you are talking to an AI" rule [S].
- **Conclusion.** Nothing found requires AI disclosure on inbound calls in mainland UAE. Keeping the existing first-turn AI disclosure is best practice and covers DIFC tenants.

## 4. UAE SMS: sender IDs, promotional vs transactional, Twilio

**Twilio's UAE guidelines** [P: https://www.twilio.com/en-us/guidelines/ae/sms ; https://www.twilio.com/en-us/guidelines/ae/regulatory]
- Only pre-registered alphanumeric sender IDs are supported, registered in the Twilio Console, with about 2 weeks provisioning. Long codes and short codes are not supported.
- Carriers block traffic from unregistered sender IDs.
- **Two-way SMS is not supported.** Recipients cannot reply.
- Promotional sender IDs must carry the "AD-" prefix, which counts toward the 11-character limit.
- No promotional messages 21:00–07:00 local time. Such messages are queued and delivered later.
- **Promotional SMS is supported only for domestic (UAE) entities.** International entities cannot send promotional content.
- **Message bodies must not contain URLs, WhatsApp or LINE chat links, or phone numbers.** Avoid URL shorteners. A registration can list the full set of URLs you intend to use, with sample messages.
- Prohibited content includes gambling, adult, loans, political, religious, alcohol, and controlled substances. Healthcare sender IDs need a health-authority letter.
- Landlines cannot receive SMS (error 21614).
- Twilio sells only +971 toll-free numbers. UAE geographic numbers may not place outbound calls.

**TDRA SMS regime (Regulatory Policy on Unsolicited Electronic Communications, v1.1, 2022)** [S: Telerivet https://www.telerivet.com/blog/uae-sms-compliance-tdra-ad-prefix ; Unifonic https://www.unifonic.com/en/resources/navigating-uaes-sms-compliance-landscape-a-guide-for-businesses ; sent.dm https://sent.dm/resources/ae_sms_guidance ; AWS https://docs.aws.amazon.com/sms-voice/latest/userguide/registrations-united-arab-emirates.html]
- Promotional SMS needs prior opt-in consent, kept in a form that can be produced to TDRA within 3 business days.
- Since November 2021, brands must upload a consent database to the operators' Consent Management System.
- Opt-out must be free, through shortcode 7726 ("AD-Brand B", or "B ALL").
- Allowed window for promotional SMS: 07:00–21:00.
- Transactional sender IDs carry no AD- prefix. One sender ID cannot carry both transactional and promotional traffic (Infobip).
- Generic names such as INFO or SMS are prohibited. Sender IDs dormant for 6 months are deactivated.
- AWS's UAE flow is transactional-only, which shows how restricted promotional SMS is for non-domestic senders.
- The primary TDRA policy text was not retrieved [NF].

## 5. WhatsApp Business Platform through Twilio

**Registration (Twilio Self Sign-up)** [P: https://www.twilio.com/docs/whatsapp/self-sign-up]
1. Upgrade the Twilio account (paid).
2. In the Console, open WhatsApp Senders, then "Create new sender". Choose a Twilio or non-Twilio number.
3. "Continue with Facebook" (embedded signup). Select or create a Meta Business Portfolio, then create a WhatsApp Business Account (WABA) and profile: WABA name, display name, category.
4. Verify the number by OTP (SMS or voice). Twilio voice OTPs can be sent to the voicemail Twimlet for email transcription.
5. Approve Twilio's access request.
6. Meta reviews the display name against its display-name guidelines. If the name is rejected, the sender is limited to 250 business-initiated messages per 24 hours and may be disconnected.

Further points:
- **Business verification** in Meta Business Manager is free but can take weeks. It raises messaging limits, allows more than 2 senders, and enables Official Business Account requests.
- **ISVs** (a SaaS onboarding many tenants, as this product would) must join Meta's Tech Provider program [P: https://www.twilio.com/docs/whatsapp/isv/register-senders ; https://www.twilio.com/docs/whatsapp/isv/tech-provider-program/integration-guide].
- **Number requirements** [P: https://help.twilio.com/articles/360026678054 ; https://help.twilio.com/articles/360052171393]:
  - Any E.164 number that can receive an SMS or voice OTP, so a brokerage's own +971 mobile or landline from du/e& works.
  - The number must not be an IVR or outbound-only line.
  - It must not be active on the WhatsApp or WhatsApp Business app; delete that account first.
  - Twilio does not recommend non-US toll-free numbers for WhatsApp, so a Twilio +971 800 number is a poor choice.
  - No UAE-specific restriction was found [NF].
- **UAE quirk.** WhatsApp voice and video calling is restricted in the UAE under TDRA VoIP rules. Messaging works [S: Telerivet].

**Templates (Twilio Content API)** [P: https://www.twilio.com/docs/content/content-api-resources ; https://www.twilio.com/docs/content/create-and-send-your-first-content-api-template]
- Create the content and receive an `HX...` ContentSid.
- Submit with `POST /v1/Content/{Sid}/ApprovalRequests/whatsapp`, giving `name` and `category` (UTILITY, MARKETING or AUTHENTICATION).
- Send with `ContentSid` plus `ContentVariables` as JSON keyed by position.
- Approval takes minutes to 24 hours. Approved content cannot be edited.
- Use self-evident sample variable values, because they are used during review.
- Twilio's "Direct Send" beta can send utility templates without pre-approval, for eligible accounts only.
- Use one template per language: an Arabic and an English variant of each.

**Categories** [P: https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/template-categorization]
- **Utility:** must be non-promotional and either specific to or requested by the user, or essential or critical to the user. It is typically triggered by a user action.
- **Marketing:** everything else. Mixed or unclear content is treated as marketing. Meta's marketing examples include "We noticed you have not used…" and cart retargeting.
- **Reclassification:** Meta approves a mis-filed utility template as MARKETING rather than rejecting it. Approved utility templates can be recategorised after 1 day's notice, or instantly after a warning. Repeat misuse brings rate limiting (error 131064) and utility restrictions. Appeals are allowed within 60 days.

**How this product's messages categorise:**
- **Booking confirmation, reminder, reschedule or cancel:** Utility. It is triggered by the caller's booking and has no promotional content.
- **No-show re-contact:** Utility only if strictly neutral, for example "You had a viewing at {{time}} for {{property}}. Reply to rebook." Adding other listings or an offer makes it Marketing. Classification is borderline and Meta decides.
- **"Didn't book yet" nurture:** Marketing, close to Meta's own re-engagement examples.

**24-hour customer service window (CSW)** [P: https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing]
- The window opens or resets whenever the user messages the business. Inside it, free-form (non-template) messages are allowed; outside it, only templates.
- An inbound phone call does **not** open a CSW. The note that a CSW opens when a user "calls the business" refers to WhatsApp calling, not PSTN. Every post-call message from this product is therefore business-initiated and needs a template.

**Opt-in** [P: https://developers.facebook.com/documentation/business-messaging/whatsapp/getting-opt-in]
- The opt-in must clearly state that the person is opting in to WhatsApp messages from the named business. Opt-in by phone or IVR is explicitly allowed, so the voice agent can collect it on the call.
- Opt-outs must be honoured. Users can also block marketing messages per business inside WhatsApp.
- Applicable law must be followed, so for marketing, store consent records in line with the TDRA model.

**Pricing** [P: Meta pricing page above]
- Per delivered message since 1 July 2025, by category and recipient market. The UAE is a standalone market, and its marketing rates rose on 1 October 2025 and 1 October 2026.
- Since 1 October 2026, **utility messages are billed even inside an open CSW**.
- Service (free-form) messages: 1,000 free per number per month, then billed.
- Volume tiers apply to utility and authentication only.
- Marketing templates are always billed.
- Actual AED/USD rates are on Meta's rate card. I did not extract the UAE figures [NF].

**Per-user marketing limits** [P: https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/marketing-templates/per-user-limits]
- Meta caps the marketing templates a user receives across all businesses. A withheld message returns **error 131049**; wait at least 24 hours before retrying.
- Utility, authentication and service messages are not capped.
- The exact cap is not published [S: Vonage, Klaviyo].

**UAE-specific WhatsApp marketing restrictions.** None found [NF]. Meta's pause on marketing templates to US numbers does not apply to the UAE. Resolution 56 includes "marketing messages through social media applications", which plausibly covers WhatsApp marketing [S].

## 6. WhatsApp vs SMS usage in the UAE

- WhatsApp penetration is about 87–90% of UAE internet users. It is the dominant messaging app and ahead of Facebook Messenger at about 77% [S: Infobip 2026 https://www.infobip.com/blog/whatsapp-statistics-2025-global-usage-market-overview ; The Global Statistics https://www.theglobalstatistics.com/uae-social-media-statistics/].
- No reliable figure for SMS share was found [NF]. In practice SMS in the UAE is one-way, cannot carry links, and is mainly used for OTPs and alerts, so WhatsApp should be the primary follow-up channel.

---

## Implementation implications for Propview (UAE tenants)

1. **Channel: WhatsApp first, SMS as fallback.** UAE SMS through Twilio is one-way and cannot contain URLs or phone numbers, so any "reply to rebook", map link, or broker phone number in an SMS body will fail or be filtered. Check the message texts in `scheduling/sms_dispatch.py` and `followup_scan.py` for this.
2. **Every post-call message needs an approved template.** A PSTN call does not open the 24-hour window. Create Content API templates per tenant (or shared) in EN and AR, with categories as follows:
   - `booking_confirmation`, `booking_reminder`, `reschedule/cancel`: UTILITY
   - `no_show_recontact`: UTILITY with strictly neutral wording and no listings or offers (Meta may still mark it MARKETING)
   - `nurture_didnt_book`: MARKETING
   Store each template's ContentSid and category. Handle 131049 by not retrying for at least 24 hours, and log 131064.
3. **Consent capture on the call.** The agent should ask explicitly, for example "May {{agency}} send you WhatsApp/SMS updates about this viewing and similar properties?", and persist a consent record with the timestamp, wording, channel and the call/transcript ID. Keep separate flags for transactional and marketing. Without marketing consent, do not send the nurture message. This record serves Meta's opt-in policy, the TDRA consent-database model, and Resolution 56.
4. **Send windows (UAE time, Asia/Dubai):**
   - Marketing (nurture, and no-show if treated as marketing): 09:00–18:00 to satisfy the stricter Resolution 56 window. The SMS-only promotional window would allow 07:00–21:00.
   - Transactional confirmations: send immediately.
   - Do not send nurture messages on the day the person declined.
5. **Frequency.** Send at most one nurture message per lead (already the `follow_ups` ledger design). Do not repeat within the same day, and stay within roughly 2 per week, mirroring Resolution 56 call-back limits.
6. **Opt-out.** Every marketing message carries an opt-out: "Reply STOP" on WhatsApp; on SMS through AD- senders, the 7726 mechanism. Persist suppression across channels.
7. **DNCR.** Before any outbound promotional *call* (not built today), check the DNCR through the operator portal; there is no API. For nurture SMS or WhatsApp, a DNCR check is prudent but not clearly required. Record that the tenant performed it.
8. **SMS sender IDs.** The tenant (a UAE-licensed brokerage) registers its own alphanumeric sender ID in Twilio, which takes about 2 weeks:
   - A transactional ID with no prefix.
   - Optionally a separate `AD-XXXX` promotional ID, available only for domestic entities with a consent database.
   Supply the URL list and sample messages at registration. Make the sender ID a per-tenant setting.
9. **WhatsApp sender.** Use the brokerage's own +971 number: one that can receive an OTP, is not on the WhatsApp app, and is not an IVR line. A Twilio +971 800 number is not recommended. Complete Meta Business verification early, since it takes weeks. Join the Meta Tech Provider program as an ISV if onboarding many tenants.
10. **Calls.** Inbound calls are outside Resolution 56, but stating the agency name, announcing the recording, and the existing AI disclosure are cheap and cover DIFC Regulation 10 and any future rule. If outbound AI calling is ever added, it needs:
    - TDRA telemarketing approval
    - a UAE number registered to the tenant's licence
    - 09:00–18:00 calling, with recording notice and consent to continue at the start
    - a DNCR check
    - the call-back caps
11. **Pricing.** Utility messages are billed per message even within the window (since October 2026) at UAE market rates. Budget them in `usage_events`.
