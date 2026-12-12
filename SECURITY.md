# Security Policy

Propview is a multi-tenant AI voice agent that answers inbound phone calls
for real-estate agencies. We take reports about its security seriously and
welcome good-faith research.

## Reporting a vulnerability

Email **security@&lt;your-domain&gt;** (placeholder: replace with the
monitored security mailbox before publishing this file). Please include:

- what you found and the component affected (see Scope);
- steps to reproduce, or a proof of concept;
- the impact you believe it has;
- whether any data belonging to someone else was accessed.

Do **not** open a public GitHub issue, pull request, or discussion for a
suspected vulnerability. If you need to send sensitive detail, ask in your
first email for an encrypted channel.

## What to expect

| Stage | Target |
|---|---|
| Acknowledgement of your report | within 3 business days |
| Initial assessment and severity | within 10 business days |
| Fix or mitigation for Critical/High | within 30 days of confirmation |
| Fix or mitigation for Medium/Low | within 90 days of confirmation |
| Status updates while open | at least every 14 days |

We will tell you when the issue is fixed and, if you want, credit you in
the release notes. Please give us a reasonable chance to fix the issue
before any public disclosure; we aim to agree a disclosure date with you,
normally no later than 90 days after your report.

## Scope

In scope:

- this repository's code: the call orchestrator/worker, Tool Router,
  Admin API, dashboard, scheduled jobs, database migrations, and
  infrastructure-as-code under `infra/`;
- tenant isolation (one agency reading or changing another agency's data);
- the telephony path (SIP trunk to LiveKit to the agent), including
  toll fraud and call-routing abuse;
- prompt injection or voice-channel attacks that make the agent disclose
  data, perform actions for the wrong caller, or bypass its compliance
  guardrails.

Out of scope:

- vulnerabilities in third-party services we use (Twilio, LiveKit Cloud,
  Google Cloud, Gemini). Report those to the vendor;
- denial-of-service or load testing, spam, or social engineering of staff
  or agency customers;
- placing large volumes of calls or SMS to the production numbers;
- findings that need a compromised device, or physical access;
- missing best-practice headers or banner/version disclosure with no
  demonstrated impact.

## Safe harbor

If you make a good-faith effort to follow this policy, we will:

- consider your research authorized and not pursue or support legal
  action against you for it;
- work with you to understand and resolve the issue quickly.

Good faith means you: only test against accounts and tenants you own or
have explicit permission to use; stop and report as soon as you reach data
that is not yours, and do not keep, copy, or share it; do not degrade
service for real callers or agencies; and do not run up telephony,
SMS, or model costs beyond what a minimal proof of concept needs.

This safe harbor covers only this project. It does not authorize testing
against third-party providers.

## Supported versions

Propview is deployed continuously from the `main` branch. Only the
current `main` and the version running in production receive security
fixes. There are no long-term-support release branches.
