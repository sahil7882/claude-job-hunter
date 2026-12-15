# Architecture

claude-job-hunter is a Claude Code workspace for one person looking for **remote work with employers abroad**. It was built for a candidate in India; the country-specific parts (the Remote Location Gate, the India-HQ filter) are marked as such and read the candidate's home country from the profile.

Claude does the reading and writing. Deterministic Python tools in `tools/` do everything that must be exact: state files, settings, fetching, PDF checks. Every outward action (submitting a form, sending an email) waits for the user.

## Flows

```
JOBS
/scrape ─→ /rank ─→ /apply (tailored CV + cover letter) ─→ /submit (browser fills the form, you click Submit)
                                                                    │
                                                                    ▼
                                                         job_search_tracker.csv
OUTREACH
/prospect ─→ outreach/outreach_tracker.csv (scored shortlist)
   └→ /pitch <company> ─→ site_audit.py + research ─→ pitch-reviewer agent ─→ draft you approve and send
MONITOR
reply_watcher.py (run once, schedule anywhere) ─→ Gmail (read-only) ─→ match both trackers ─→ Telegram alert
   └→ "application received" emails queued for /track-applications
REPORT
/html-report ─→ reports/application-dashboard.html (jobs, manual applications, outreach)
/pipeline ─→ runs daily | jobs | outreach | all as a resumable sequence of the commands above
```

## Applying (`/submit`)

Candidates have no API for submitting applications, so `/submit` drives a browser: Playwright MCP for ATS forms (Greenhouse, Lever, Ashby, SmartRecruiters), Claude in Chrome for portals that need your sign-in. It fills only fields that map to the profile or to answers you approved earlier (`documents/form_answers.json`), uploads the PDFs and takes a screenshot.

`[submit] auto_submit` (default `false`) decides who clicks Submit. Even when it is `true`, the command stops for you on a CAPTCHA, an unfilled required field, an unanswered legal or EEO question, or an unsupported ATS. LinkedIn Easy Apply is never automated.

## Remote eligibility

The evaluation rubric (`04-job-evaluation.md`) runs gates before scoring:

- **Remote Location Gate:** fails on-site or hybrid roles, relocation, remote roles restricted to regions that exclude the candidate's country, security clearance, and employers headquartered in the candidate's own country. Passes "worldwide", the candidate's region, contractor or employer-of-record wording, and time-zone windows that include the candidate's hours. Silence on residency means "proceed, unverified".
- **Eligibility** and **Language** gates from ai-job-search.
- Time-zone overlap is reported; **pay is never a criterion**, only reported.

## Prospecting and routing (`/prospect`)

Hard filters: headquartered outside the candidate's country, plausible remote fit (remote-first, distributed staff, EOR use), and a verifiable contact. Then each company is routed:

| Mode | When |
|---|---|
| **Contract offer** | Early stage, thin engineering team (about 2–50 staff, engineering ≤ 10) |
| **Job pitch** | Established engineering team (Series B+ or profitable SMB, engineering above about 10–15), or a company you already applied to |
| **Skip** | No remote fit, no contact, or neither mode fits |

Scoring adds points for a matching stack, relevant hiring, recent funding and good time-zone overlap, and removes them for weak contacts or strict cold-email countries. Sources are free by default (job boards, company sites); Hunter and Apollo are used only when their keys are set (`tools/contact_verify.py`).

## Pitches (`/pitch`)

The format is in `.claude/skills/outreach/pitch-format.md`: **QUICK FIXES** (verified, passive observations from the company's public site, each with a number) and **WHAT I COULD ADD** (3–5 offers from the improvement catalogue, each backed by profile evidence). Email 1 is soft; follow-up 1 offers one free small fix on public surfaces; follow-up 2 closes. At most two follow-ups.

Research is **passive only**: `tools/site_audit.py` fetches public pages through `tools/fetch_page.py` (robots.txt respected, public hosts only). No logins, no form submissions, no scans, no load tests.

The read-only `pitch-reviewer` agent checks every company claim against its source, every offer against the catalogue and profile, the format, the style and the compliance footer. You approve the draft and send it yourself.

## Compliance

The **recipient's country** decides the rules (`.claude/skills/outreach/compliance.md`): CAN-SPAM in the US (postal address and opt-out), PECR in the UK, consent-first countries in the EU (contact form or LinkedIn only), CASL in Canada and the Spam Act in Australia (published addresses only). Every email carries an opt-out line, every contact records where it was found, and opt-outs go to a permanent suppression list. This is a starting point, not legal advice.

## Sending

Sending is not built yet. `tools/mailer.py` is the provider-agnostic interface (`draft`, `send`, `find_replies`) that a provider will plug into. The recommended provider is the Gmail API (drafts in your own mailbox, 1:1 sends, replies in the same thread). Amazon SES and transactional services are ruled out because their terms prohibit cold outreach.

## Data

| File | Holds | Committed? |
|---|---|---|
| `job_search_tracker.csv` | Applications (ai-job-search schema plus submit and Gmail columns) | No |
| `outreach/outreach_tracker.csv` | Prospects and pitches; statuses `prospect → shortlisted → drafted → approved → sent → replied \| bounced \| no_response \| declined \| won` | No |
| `outreach/suppression.csv` | Opted-out addresses and domains | No |
| `gmail_sync/` | Watcher state and the manual-application queue | No |
| `documents/`, `output/`, `reports/`, `company_research/` | Generated documents, research cache, dashboard | No |
| `CLAUDE.local.md` and the profile skill files | The candidate's profile | No: generic templates in `templates/profile/` |

`tools/tracker.py` is the only writer of both trackers (tested state transitions, CSV-safe escaping). Run `python tools/privacy_check.py` before committing.

## Risks

- **Prompt injection:** postings, company sites and emails are untrusted data. Postings pass `tools/posting_guard.py`; browser and send steps stay in the main session behind confirmations; the Telegram bot accepts only your chat ID.
- **Remote false positives:** many "remote" postings are country-restricted in the small print, so the gate reads the full posting.
- **Data accuracy:** headcounts are estimates; every pitch claim needs a source URL the reviewer has checked.
- **Email reputation:** low volume, genuinely personal emails, no tracking pixels.
- **Cross-border contracting:** invoicing foreign clients has tax and payment rules in your country; check them with an accountant before the first paid engagement.
