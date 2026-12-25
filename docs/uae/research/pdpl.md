# UAE data protection research for an inbound AI voice agent serving UAE real-estate brokerages

Researched 2026-12-20. This is not legal advice. It is a sourced research brief for counsel to confirm.

Source labels:
- **[P]** primary source: law text or regulator.
- **[S]** secondary source: law firm, vendor or commentary.
- **[NF]** not found.

Caveat on the PDPL English text: the official English text of Federal Decree-Law 45/2021 is on uaelegislation.gov.ae, but it returned HTTP 403 to automated fetch. The article quotes below come from a verbatim English reproduction at legaladviceme.com, so they are [S]-hosted copies of [P] text. The Arabic text prevails (u.ae says the official PDF is "available in Arabic only"). Counsel should check the quotes against https://uaelegislation.gov.ae/en/legislations/1972 before relying on them.

## Scenario assumptions
- A non-UAE vendor (us) is a processor for UAE brokerages, which are the controllers.
- Live call audio goes to Google Gemini outside the UAE.
- Transcripts, phone numbers, names, budgets and lead scores are stored in Postgres outside the UAE.
- An opening recorded notice says the caller is talking to an AI and that the call is recorded and processed.

---

## 1. Federal PDPL (Decree-Law 45/2021): personal data, lawful bases, consent, notice, biometrics

**Scope.**
- Art. 2(1) applies the law to:
  - data subjects resident in, or with a place of business in, the UAE;
  - controllers and processors in the UAE;
  - controllers and processors **outside the UAE** that process the data of data subjects in the UAE.
- So we, as a foreign processor, are in scope [P via S] (https://legaladviceme.com/legislation/166/uae-federal-decree-law-45-2021-protection-personal-data).
- Art. 2(2) excludes several categories:
  - government data;
  - health data and banking/credit data covered by their own laws;
  - **companies and institutions in free zones that have their own data protection legislation**, which means DIFC and ADGM.
  - Same source [P via S].
- u.ae confirms the law applies to processing "inside or outside the country" and has been in force since 2 Jan 2022. The page was last updated 04 Dec 2025 [P] (https://u.ae/en/about-the-uae/digital-uae/data/data-protection-laws).

**Is call audio, transcript and CRM lead data personal data?**
- Yes. Art. 1 defines Personal Data as "any data relating to an identified natural person, or one who can be identified directly or indirectly", and the definition includes voice [P via S].
- Phone number plus name plus budget plus a recording of the person's voice is plainly personal data. No regulator guidance specific to call audio was found [NF].

**Lawful bases: consent is not the only one.**
- Art. 4 prohibits processing without consent unless one of these exceptions applies [P via S]:
  1. public interest;
  2. data made public by the data subject;
  3. legal claims or proceedings;
  4. occupational or preventive medicine;
  5. public health;
  6. archival, scientific or statistical purposes;
  7. **protecting the data subject's interests**;
  8. employment or social-protection obligations;
  9. **performing a contract to which the data subject is a party, or taking steps at the data subject's request to conclude, amend or terminate a contract**;
  10. **obligations imposed on the controller by other UAE laws** (for example AML record-keeping);
  11. other cases set by the Executive Regulations. None exist yet, because the Executive Regulations have not been issued.
- **There is no "legitimate interests" basis**, unlike GDPR [S] (https://www.twobirds.com/en/insights/2021/uae/how-does-the-new-uae-federal-decree-law-on-personal-data-protection-compare-against-the-gdpr).
- Practical reading (our inference, not a source): an inbound enquiry about buying or renting property arguably falls under limb 9 (pre-contract steps at the data subject's request). Lead *scoring* and *marketing follow-up SMS* fit that limb poorly. Those are safer on consent.

**Valid consent (Art. 6)** [P via S]:
- The controller must be able to prove consent.
- Consent must be given in a clear, simple, unambiguous and easily accessible manner, in writing or electronically.
- It must state that the data subject can withdraw it, and withdrawal must be easy.
- It can be withdrawn at any time, and withdrawal does not affect processing done before it.
- Art. 1 defines Consent as specific, clear and unambiguous, by statement or clear affirmative action.
- Implication (inference): a recorded announcement followed by silence or continuing the call is weak evidence of consent. An affirmative "yes", logged with a timestamp, is stronger. We would need to log it per call.

**Notice (Art. 13)** [P via S]:
- Art. 13(1): the data subject has a right to information on request, free of charge. This covers:
  - the types of data;
  - the purposes;
  - automated decisions and profiling;
  - recipients, inside and outside the State;
  - protection controls for cross-border transfers;
  - the retention period;
  - the rights to correct, erase, restrict and object.
- Art. 13(2): **the controller must give information on purposes, recipients and cross-border safeguards "before starting the Processing"**.
- So the notice must be given at or before the start of the call, before audio streams to Gemini. A short opening line plus a link or SMS to a full notice is the usual layered approach. That layered approach is our inference; no regulator guidance on voice notices was found [NF].

**Voice and biometrics.**
- "Sensitive Personal Data" includes "biometric data" [P via S].
- "Biometric Data" is data from technical processing of physical, physiological or behavioural characteristics that **allows or confirms unique identification** (for example facial images or fingerprints) [P via S].
- Voice used for speaker identification or verification would be biometric and sensitive. Voice merely recorded and transcribed, with no identification technique applied, arguably is not biometric. That is our inference; no UAE guidance on point was found [NF].
- Our system does not do voiceprint identification. Keep it that way, or the sensitive-data rules apply: DPO under Art. 10 and DPIA under Art. 21.

**Other relevant articles** [P via S]:
- Art. 7: the controller must apply privacy by design and keep a record of processing.
- Art. 8: obligations on processors:
  - act only on the controller's instructions under a contract that specifies scope, purpose, data types and categories;
  - delete or return the data at the end;
  - keep records.
  - We need a processing contract (DPA) with each brokerage.
- Art. 9: breach notification to the Office "immediately", within a period the Executive Regulations will set (not yet set). Data subjects must be notified if their privacy is affected.
- Art. 10: a DPO is required for high-risk processing through new technologies, or for systematic or large-scale processing of sensitive data.
- Art. 21: a DPIA is required for high-risk processing using modern technologies. It is specifically required for systematic automated evaluation or profiling with legal or serious effects.

## 2. Cross-border transfer (Arts. 22 and 23)

**Art. 22, adequacy** [P via S]:
- Transfer is allowed "in the following cases approved by the Office":
  - (1) the destination has personal-data legislation covering the key protections; or
  - (2) the UAE has acceded to bilateral or multilateral agreements on personal data protection with that country.
- Adequacy can be established through either a domestic data protection law or a bilateral or multilateral agreement [S] (https://www.bakerbotts.com/~/media/Files/Thought-Leadership/Publications/2022/May/Cross-Border-Data-Transfer-Article-Final.pdf).

**Art. 23, without adequacy** [P via S]. Transfer is allowed where:
- (a) the destination has no data protection law, and the parties sign a contract binding the recipient to the PDPL's provisions, with an enforcement mechanism specified in the contract;
- (b) **the data subject gives express consent**;
- (c) the transfer is needed for legal claims or judicial cooperation;
- (d) **the transfer is necessary to conclude or perform a contract between the controller and the data subject**, or between the controller and a third party in the data subject's interest;
- the transfer is needed for international judicial cooperation;
- the transfer protects the public interest.
- Art. 23(2): the Executive Regulations will set the controls, and these do not exist yet.
- Commentary notes that, unlike GDPR, there is no general contractual-safeguards (SCC) route to *adequate-law* countries that the Office has not approved. The contract route (a) applies only where the destination has *no* law [S] (https://www.trade.gov/market-intelligence/united-arab-emirates-allows-cross-border-data-flows-personal-data).

**Does streaming live audio to an AI provider abroad count as a transfer?**
- The PDPL does not define "transfer". No guidance on real-time streaming was found [NF].
- Our inference: sending personal data to, and having it processed by, a server outside the UAE is a cross-border transfer. Nothing in the text exempts transient processing, so treat it as one.

**Adequacy list.**
- The Office has published no list [S] (https://www.businessdubai.ae/blogs/uae-pdpl-data-protection, reviewed 10 Aug 2026; https://www.dlapiperdataprotection.com/index.html?c=AE&t=transfer).
- No official list was found on u.ae [NF].

**Practical route today (our inference):**
- express consent under Art. 23(1)(b), captured on the call; plus
- contract necessity under Art. 23(1)(d) for core enquiry handling; plus
- a processing contract with Google, and with us, that imposes PDPL-equivalent obligations.
- Alternatively, remove the transfer: a UAE-region model or host. Google Cloud has a Doha region and a Dammam region, but its UAE data-centre status was not verified [NF].

**Status of the Executive Regulations and the Data Office (as of late 2026):**
- **Executive Regulations: not issued.**
  - Several 2026 sources checked the official portals and found none [S]: https://www.businessdubai.ae/blogs/uae-pdpl-data-protection (10 Aug 2026), https://business-ciso.com/blog/uae-pdpl-executive-regulations-status, https://orentara.com/en/insights/uae-pdpl-executive-regulations-status.
  - Morgan Lewis (15 Jun 2026): the "Implementing Regulations have not been issued" [S] (https://www.morganlewis.com/pubs/2026/06/uae-establishes-federal-authority-for-artificial-intelligence-and-data).
  - One vendor site (promptquorum) claims they were issued in 2026 with a January 2027 deadline. That claim is uncorroborated and contradicts every other source, so do not rely on it [S, low reliability].
- **The Data Office** was created by Decree-Law 44/2021, but it never became fully operational [S] (Morgan Lewis, above).
- **On 14 June 2026** the UAE announced a **Federal Authority for Artificial Intelligence and Data**. It reports to the Cabinet and absorbs:
  - the AI Office;
  - TDRA's digital-government sector;
  - the UAE Data Office.
- The market expects it to finish the PDPL regulations and take on enforcement. No private-sector supervisory authority has yet been clearly designated [S] (Morgan Lewis; https://www.eversheds-sutherland.com/en/united-kingdom/insights/uae-establishesthe-federal-artificial-intelligence-and-data-authority-june-2026; https://chambers.com/articles/the-uae-artificial-intelligence-and-data-authority-what-it-means-for-ai-and-data).
- No primary Cabinet text for the Authority was found [NF].
- DLA Piper reports organisations will have six months to comply once the Executive Regulations are issued [S].

## 3. Data localisation

- **No general PDPL localisation rule.** Transfers are allowed under Arts. 22 and 23 [P via S].
- Sectoral rules exist:
  - **Health data**, under Federal Law 2/2019 on ICT in Health Fields: health data must be stored and processed in the UAE, with exceptions set by ministerial decision [S] (https://www.pwc.com/m1/en/publications/healthcare-data-protection-in-the-uae.html; law listed on u.ae [P]).
  - Abu Dhabi DoH also has strict localisation [S] (https://insightplus.bakermckenzie.com/bm/data-technology/uae-abu-dhabi-department-of-health-requires-licensed-entities-to-comply-with-strict-data-localization-requirements).
  - Not relevant unless callers disclose health information.
- **TDRA IoT Regulatory Policy (2018):** secret, sensitive and confidential data from IoT services should be stored in the UAE. It applies to IoT services, not voice-agent or CRM SaaS [S] (https://chambers.com/articles/new-uae-regulatory-policy-for-the-internet-of-things).
- Government-entity data and Dubai government cloud rules apply only if the client is a government entity [S].
- **Real estate:** no in-country storage requirement for brokerage CRM data or call recordings was found [NF].
  - The Dubai Land Department's AML page mentions "Mandatory use of registered phone numbers in the brokers registry". That is relevant to which outbound or caller-ID numbers brokers use, not to storage. The page returned HTTP 500, so it was not read [NF/unverified].
- **Call recording criminal law (important):**
  - Penal Code (Federal Decree-Law 31/2021) Art. 431 and the Cybercrimes Law (Decree-Law 34/2021) Art. 44 criminalise recording private or phone conversations without consent.
  - The Art. 44 penalty is reported as ≥ 6 months' imprisonment and/or a fine of AED 150k–500k [S] (https://www.mondaq.com/privacy-protection/1805484/can-you-record-a-call-in-the-uae-and-use-it-in-court; https://cms.law/en/int/expert-guides/cms-expert-guide-to-data-protection-and-cyber-security-laws/united-arab-emirates).
  - This makes **the caller's consent to recording** important independently of the PDPL. The opening notice should ask for, or clearly obtain, agreement, not just inform.

## 4. DIFC and ADGM

**Which law applies.**
- The PDPL excludes free-zone entities that have their own data protection law [P via S].
- A brokerage incorporated in DIFC falls under the DIFC DPL (Law 5/2020). One in ADGM falls under the ADGM DPR 2021.
- Most Dubai brokerages are mainland (DED/DET-licensed, RERA-registered) and fall under the PDPL. That is our inference; there are very few brokerages in DIFC or ADGM.

**DIFC DPL amendments (Amendment Law No. 1 of 2025), in force 15 Jul 2025** [S] (https://www.dlapiper.com/en/insights/publications/2025/07/the-difc-data-protection-law-no-5-of-2020; https://mediaoffice.ae/en/news/2025/july/16-07/difc-announces-enactment-of-amendments-to-select-difc-legislation-through-difc-law-amendment-law [P press]):
- extraterritorial scope clarified, so the law applies to DIFC-incorporated entities wherever processing happens;
- a **private right of action** added (Art. 64A).

**DIFC Regulation 10: autonomous and semi-autonomous systems.**
- Source: Data Protection Regulations, consolidated version no. 2, in force 1 Sep 2023 [P], third-party-hosted copy at https://www.dataguidance.com/sites/default/files/data_protection_regualtions_final.pdf.
- Commentary: Mayer Brown, 19 Jan 2026 [S] (https://www.mayerbrown.com/en/insights/publications/2026/01/ai-regulation-in-the-difc-personal-data-processed-through-autonomous-and-semi-autonomous-systems); Clyde & Co, 14 Jan 2026 [S] (https://www.clydeco.com/en/insights/2026/01/regulation-10-of-the-difc-data-protection-law).

Definitions:
- **"System"**: a machine-based system operating autonomously or semi-autonomously that processes personal data for human-defined or self-defined purposes and generates output.
- The guidance excludes purely deterministic, human-controlled systems. An LLM voice agent almost certainly qualifies (our inference).
- The **Deployer** (the brokerage) is deemed a controller.
- The **Operator** (us) is deemed a processor (Reg. 10.3.4).

**Reg. 10.2.2(a) notice.** Notice must be given "in clear and explicit terms **upon the initial use of, or access to, the System**". It must alert users to processing that is not human-initiated or human-directed, and state the impact on individual rights.

**Reg. 10.2.2(b): the notice must also contain a "comprehensive, true and plain description" of:**
- (i) the human-defined purposes;
- (ii) the human-defined principles and limits on any purposes the system defines itself;
- (iii) the output the system produces and how that output is used, for example a lead score or a booking;
- (iv) the design principles and built-in safeguards;
- (v) the codes, certifications or principles followed, for example OECD, UNESCO, NIST AI RMF or Dubai Digital Authority.

**Further duties under 10.2.2(c)–(h):**
- keep evidence of audits and certifications;
- keep evidence of algorithms that trigger human intervention, with risk assessments;
- provide on request a **register** covering:
  - use cases;
  - how data subjects can access their data;
  - **whether the System is used solely to make automated decisions**;
  - third parties and their locations;
  - **export safeguards**.

**Reg. 10.3.1–10.3.2:**
- systems must be ethical, fair, transparent (explainable in non-technical terms), secure and accountable;
- they may only process for human-defined or human-approved purposes.

**Reg. 10.3.3 high-risk processing:**
- No commercial use for high-risk processing (new technologies, large scale, systematic evaluation) unless:
  - the Commissioner has set audit and certification requirements;
  - the system complies with them;
  - the purposes are human-defined; and
  - an **Autonomous Systems Officer** is appointed.
- The guidance says no system may be used for high-risk processing until those requirements are published.
- Mayer Brown expects general certification requirements in 2026 [S].
- A proposed DIFC "AI Adequacy Protocol" was published in Nov 2026 by the Regulation 10 Advisory Committee. It is a proposal, not law [S] (https://www.akingump.com/en/insights/alerts/difc-proposes-ai-adequacy-protocol-and-opens-stakeholder-survey).

**Implication:** for a DIFC brokerage, a bare "you're speaking with an AI and this call is recorded" announcement is **not enough** under Reg. 10.2.2(b). It needs a fuller layered notice covering purposes, outputs (lead scoring), safeguards and the frameworks followed, linked or sent to the caller at first use.

**DIFC transfers:**
- Art. 26 covers adequacy and Art. 27 covers appropriate safeguards and derogations, including SCCs.
- **Appendix 3 adequate list (Sept 2023 consolidated version) [P]:**
  - EU/EEA states, UK, Switzerland, ADGM, **California** (not the US as a whole);
  - Canada, Japan, South Korea (incl. CBPR), Singapore (incl. CBPR/PRP), New Zealand;
  - Argentina, Uruguay, Colombia, Andorra;
  - Jersey, Guernsey, Isle of Man, Faroe Islands.
- **No US-wide or India adequacy.**
- QFC, DIFC and ADGM agreed mutual adequacy in Jan 2026 [P] (https://www.qfc.qa/en/media-centre/news/list/qfc-adgm-and-difc-enhance-cross-border-data-flow).
- DIFC SCCs are available for non-adequate destinations [S] (https://www.cliffordchance.com/insights/resources/blogs/talking-tech/en/articles/2025/03/doing-business-in-the-middle-east--data-transfers-in-the-uae-and-ksa.html).
- If Gemini processing happens in a US region, a transfer from DIFC needs SCCs, unless it is California-located, which is unlikely to be guaranteed.

**ADGM DPR 2021:**
- GDPR-like: it has legitimate interests as a lawful basis and a right not to be subject to solely automated decisions.
- It applies to entities established in or operating from ADGM, wherever the processing takes place.
- Fines up to **USD 28m** [S] (https://cms.law/en/are/legal-updates/ADGM-Data-Protection-Regulations-what-businesses-need-to-know; https://assets.adgm.com/download/assets/ADGM+Penalties+of+Non-compliance+Infographic.pdf/07c1a10858a811efb9d15e7c57113ad4 [P]).
- Transfers: an adequacy list (EEA, UK and others) or safeguards such as ADGM SCCs (adopted Aug 2021) or BCRs (DPR Art. 42) [P] (https://www.adgm.com/operating-in-adgm/office-of-data-protection/jurisdictions; https://assets.adgm.com/download/assets/ADGM+DPR+2021+Guidance+Part+6.pdf/e743e728595711ef80b936e29b0f3a63).
- No AI-specific notice rule equivalent to DIFC Reg. 10 was found in ADGM [NF].

## 5. Retention

**PDPL.**
- No fixed period. Art. 5 says data "may not be kept after fulfilling the purpose of Processing", except in anonymised form [P via S].
- The retention period must be disclosed on request (Art. 13) [P via S].
- No call-recording-specific period was found [NF].

**Broker record-keeping:**
- Ministry of Economy Circular 5/2022, effective 1 Jul 2022, requires licensed real-estate brokers and agents, **including free-zone ones, to keep records and transaction data for at least 5 years**. It was issued under the AML regulations (Cabinet Decision 10/2019 Art. 44(3)) [P] (https://www.moet.gov.ae/en/-/ministry-of-economy-obligates-real-estate-brokers-agents-in-the-country-to-maintain-records-transactions-data-for-at-least-five-years, returned HTTP 503 on fetch, so the title and summary come from search; circular PDF: https://sedd.ae/documents/35529/89238/Circular+No.+5-2022+MOE_REAR+final+clean.pdf/4beba33c-019b-ed77-26bb-ec5b19819e1f).
- The AML framework has since been replaced:
  - Federal Decree-Law 10/2025, in force 14 Oct 2025;
  - Cabinet Resolution 134/2025, effective 14 Dec 2025, which reportedly keeps a 5-year retention in Art. 25.
  - Both [S, article number unverified] (https://amluae.com/aml-regulations-for-real-estate-agents-in-uae/).
  - MoET 2026 supplemental guidance for real-estate agents and brokers [P, not read]: https://www.moet.gov.ae/documents/20121/4623433/Supplemental+Guidance+for+Real+Estate+Agents+%26+Brokers+-+2026-en.pdf
- The AML retention duty covers **transaction and CDD records**. Whether a pre-transaction enquiry call or lead record counts is unclear [NF]. The conservative design is configurable per-tenant retention, with lead and transcript records kept ≥ 5 years only where they become transaction or CDD records, and shorter retention for raw audio.
- **RERA Bylaw 85/2006** Art. 15 requires brokers to keep a register of transactions and supporting documents. No specific number of years was found [S] (https://tamimi.com/law-update-articles/brokers-101-what-every-property-purchaser-must-know-about-real-estate-agents-in-dubai). DLD Brokerage Practice Guide 2024 [P, not read]: https://dubailand.gov.ae/media/i31iv1n0/real_estate_brokerage_practice_guide_2024.pdf

## 6. Data subject rights and AI lead scoring

PDPL rights [P via S]:
- information (Art. 13);
- portability (Art. 14);
- correction and erasure (Art. 15), where erasure applies on consent withdrawal, on objection, or where the data is no longer needed, with an exception for other legal obligations such as AML retention;
- restriction (Art. 16);
- objection to processing for direct marketing and statistical surveys (Art. 17).

**Art. 18** [P via S]:
- The data subject may object to **decisions issued with respect to automated processing** that have legal consequences or seriously affect them, **including profiling**.
- This does not apply where:
  - the automated processing is agreed in the contract;
  - it is required by other law; or
  - the data subject gave prior consent under Art. 6.
- On request, the controller must use **human review** of automated decisions.

Implications for lead scoring (our inference):
- If the BANT score only prioritises human follow-up, it arguably has no "legal or serious" effect.
- If it decides *whether* a caller gets a viewing or a callback, Art. 18 is engaged. Mitigations:
  - disclose scoring in the notice;
  - get consent;
  - provide a human-review path.
- Art. 21 requires a DPIA for systematic automated evaluation or profiling with serious effects.
- DIFC adds the Reg. 10 register item ("whether used solely to make automated decisions") and a complaint route against system outcomes (Reg. 10.3.5) [P].
- ADGM adds the right not to be subject to solely automated decisions [S].
- Implementation needs:
  - per-lead export (access and portability);
  - deletion that respects AML holds;
  - a marketing opt-out that stops follow-up SMS;
  - a human-review flag on scores.

## 7. Penalties and enforcement

**PDPL.**
- Art. 26 leaves violations and administrative penalties to a Cabinet decision [P via S]. **No such decision has been published** [S] (https://www.businessdubai.ae/blogs/uae-pdpl-data-protection).
- Fine figures circulating online (AED 50k–5m) are untraceable to any primary instrument [S].
- No published PDPL enforcement decision was found [S/NF]. Chambers 2026 describes "limited enforcement activity" [S].
- Criminal exposure exists separately for unconsented call recording or privacy invasion under Cybercrime Law Art. 44 and Penal Code Art. 431 [S].

**DIFC.**
- Administrative fines under Schedule 2 of the DPL. The Commissioner has issued decisions and sanctions [S] (Morgan Lewis).
- Since 15 Jul 2025, data subjects can also sue directly in the DIFC Courts (Art. 64A) [S].
- Exact fine caps were not verified [NF]. Commentary commonly cites up to USD 100k per listed contravention plus general fines. Verify against Schedule 2.

**ADGM.** Up to USD 28m [P infographic / S].

---

## Bottom line for the build (our inferences, for counsel to confirm)
1. Expand the opening notice so it does four things:
   - states AI, recording, purposes, overseas processing (named provider and country) and lead scoring;
   - **asks for an affirmative "yes"** to recording and processing, including overseas transfer, and logs it with call ID and timestamp. That evidences Art. 6 consent and Art. 23(1)(b) express consent, and addresses Penal Code Art. 431 and Cybercrime Law Art. 44;
   - offers a full notice by SMS or link (Art. 13(2));
   - for DIFC tenants, includes the Reg. 10.2.2(b) content in that full notice.
2. Provide an Arabic version of the notice. It is not legally verified as mandatory under the PDPL [NF], but it is the practical expectation.
3. Run a fallback path when the caller declines:
   - no recording or transcript persistence;
   - transfer to a human, or capture only a callback number with consent.
4. Hold a processing contract (DPA) with each brokerage (Art. 8) and ensure sub-processor terms with Google.
5. Keep a per-tenant `market` and `jurisdiction` setting (mainland PDPL / DIFC / ADGM) driving the notice text and transfer basis.
6. Make retention configurable per tenant. Keep raw audio short, and leads and transcripts per the brokerage's AML/RERA policy (5-year floor where they form transaction or CDD records).
7. Give lead scores a human-review flag and add a scoring disclosure.
8. Track the new Federal AI and Data Authority for the Executive Regulations: adequacy list, breach-notification window, penalties, and the six-month compliance window after publication.
9. Consider UAE or in-region hosting for stored data to remove the Art. 22/23 question for storage. That was not researched in depth.
