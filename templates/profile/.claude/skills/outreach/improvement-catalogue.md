# Improvement catalogue (WHAT I COULD ADD, and the free small fix)

The only offers a pitch may make. Every item names the profile evidence behind it (`../job-application-assistant/01-candidate-profile.md`); `pitch-reviewer` rejects an offer that is not on this list or that stretches its evidence. <!-- TEMPLATE: written for a QA/test-automation profile. Fill the evidence column from your own profile, delete offers you cannot back, and add offers for your own field. -->

Add an item only after the profile gains the matching experience (via `/setup` or a confirmed edit).

Pick 3 to 5 per pitch, each tied to something specific about the company: a QUICK FIXES finding, their product type, or their stack as their own public job ads or docs state it.

## Offers

| # | Offer (how it reads in the email) | Fits when | Profile evidence |
|---|---|---|---|
| 1 | **Automated regression suite** for the main user flows (sign-up, login, checkout or the core workflow), run on every build so a release can't break them silently | Any web product; QUICK FIXES found a broken or fragile flow | [YOUR_EVIDENCE: the project or role in 01-candidate-profile.md that shows this] |
| 2 | **API and integration test suite** with reusable request, retry and data-check components, run in CI | They have a public API, integrations, webhooks or connectors | [YOUR_EVIDENCE: the project or role in 01-candidate-profile.md that shows this] |
| 3 | **Connector and data-sync validation**: checks that data arrives complete and correct across systems, at realistic volumes | iPaaS, ETL, search, CRM/ITSM integrations, data platforms | [YOUR_EVIDENCE: the project or role in 01-candidate-profile.md that shows this] |
| 4 | **Scale and performance test plan**, agreed and run against a staging environment, never their live site | Data-heavy products, search, ingestion pipelines | [YOUR_EVIDENCE: the project or role in 01-candidate-profile.md that shows this] |
| 5 | **Per-build smoke tests and a release quality gate** in their CI (e.g. Jenkins), with a clear go/no-go checklist | Teams shipping often with little QA; release incidents visible on a status page or changelog | [YOUR_EVIDENCE: the project or role in 01-candidate-profile.md that shows this] |
| 6 | **Test strategy and test plan** for a product area or the next release: what to test, how deep, what to automate first | Early-stage teams without a QA owner | [YOUR_EVIDENCE: the project or role in 01-candidate-profile.md that shows this] |
| 7 | **AI-assisted test design**: generating test cases from their specs or docs and turning them into runnable scripts, using Claude Code and similar tools | Teams with docs/specs but thin test coverage; AI-forward companies | [YOUR_EVIDENCE: the project or role in 01-candidate-profile.md that shows this] |
| 8 | **Testing for AI features** (prompt/response checks, regression sets for an assistant or agent) | AI/LLM product companies | **Interest, not yet a shipped project.** Phrase as "I'd like to help build..." and pair it with #7 as the evidence; never claim past LLM-evaluation work |

Do not offer: front-end or design work, SEO services, writing their product features, security or penetration testing, DevOps/infrastructure ownership, or anything in a language or tool the profile does not list (e.g. Cypress, k6) unless the profile gains it. A QUICK FIXES finding about SEO or images is fine to *report*; the offer stays QA.

## Free small fix (email 2 only)

One per company, 1 to 3 days of work, done only on public surfaces or on material the company chooses to share. Pick the one closest to an email-1 finding.

| Free fix | Delivered as | Based on |
|---|---|---|
| A **smoke test for one public flow** (e.g. their sign-up page loads, validates input, shows the right errors) as a small Selenium/Java project they can run | A zip or repo link plus a one-page README | Offer 1 |
| A **written bug report** of the QUICK FIXES items plus any others found while using the public site normally: steps, expected vs actual, screenshots, severity | A PDF or doc | Manual testing and defect management |
| A **test plan for one feature** of their choosing (cases, priorities, what to automate first) | A doc | Offer 6 |
| **API checks for their public API docs examples** (does each documented example call work as written) using only their documented sandbox or public endpoints, within their stated rate limits | A small JUnit project or a collection with results | Offer 2 |

Never: run load or performance tests against their systems, create accounts with fake data, or test anything behind a login without their written OK.
