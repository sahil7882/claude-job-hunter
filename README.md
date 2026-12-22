# claude-job-hunter

A [Claude Code](https://claude.com/claude-code) workspace for landing **remote work with employers abroad**. It runs two pipelines:

- **Jobs:** find remote roles, check that you can actually take them from your country, tailor a CV and cover letter, fill in the application form, and track the replies.
- **Outreach:** pitch companies directly, either as a follow-up to an application or cold. Each pitch opens with a few verified *quick fixes* from the company's public site, followed by *what I could add*. Early-stage companies get a **contract offer**; companies with an established engineering team get a **job pitch**.

Nothing is submitted or sent without your approval. It was built for a QA automation engineer in India targeting employers outside India, so the remote-eligibility rules and the outreach catalogue start from that profile. Both are plain Markdown and easy to change.

## How it works

```
JOBS      /scrape → /rank → /apply → /submit                   → job tracker
OUTREACH  /prospect → /pitch (audit, research, review)         → outreach tracker
MONITOR   reply watcher (read-only Gmail) → Telegram alert     → /track-applications, /outcome
REPORT    /html-report → one dashboard for both pipelines
```

`/pipeline daily | jobs | outreach | all` runs a whole flow in order and pauses wherever you need to approve something. See [docs/architecture.md](docs/architecture.md) for the design, the eligibility rules and the cold-email compliance rules.

## Commands

| Command | What it does |
|---|---|
| `/setup` | Build your profile from your CV and LinkedIn |
| `/scrape` | Find new postings on the enabled job boards |
| `/rank` | Score scraped postings and show a shortlist |
| `/apply <url>` | Evaluate fit, then draft and review a tailored CV and cover letter |
| `/submit <form url>` | Fill in the application form (Playwright or Claude in Chrome); you click Submit unless `auto_submit` is on |
| `/track-applications` | Add applications you made by hand, found in your mail, after you approve them |
| `/gmail-sync`, `/outcome` | Record interviews, rejections and offers; draft follow-ups |
| `/interview <company>` | Interview prep pack |
| `/prospect [N]` | Shortlist companies to pitch |
| `/pitch <company> \| applied \| next \| followup \| sent` | Draft, review and track one pitch |
| `/pipeline daily \| jobs \| outreach \| all \| resume` | Run a whole flow in sequence |
| `/html-report` | Write the dashboard to `reports/application-dashboard.html` |

## Getting started

Requirements: Claude Code, Python 3.11+, Bun (for the job-board CLIs), a TeX distribution with `pdflatex` and `xelatex` (MiKTeX or TeX Live). Optional: `pdftotext`, and Lighthouse for site scores in pitches.

```bash
git clone https://github.com/<you>/claude-job-hunter && cd claude-job-hunter
python -m venv .venv
.venv/Scripts/python -m pip install pytest pypdf     # macOS/Linux: .venv/bin/python
.venv/Scripts/python -m pytest -q

python tools/init_profile.py                          # create your private profile files from the templates
claude                                                # then run /setup
```

Optional services:
- **Gmail** (reply watcher, `/track-applications`): put an OAuth desktop client at `secrets/gmail_client.json`, then run `python tools/gmail_client.py authorize`. Access is read-only.
- **Telegram alerts:** add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` to `.env` (see `config/env.example`).
- **Hunter / Apollo:** add `HUNTER_API_KEY` and `APOLLO_API_KEY` to `.env`. These are only used to double-check pitch contacts; free published sources come first.

## Settings

`config/settings.toml` holds the committed defaults. Put your own values in `config/settings.local.toml`, which is gitignored. Read a setting with `python tools/config.py get <section.key>`.

```toml
[submit]
auto_submit = false                  # false: the form is filled and you click Submit

[watcher]
track_manual_applications = true     # queue "application received" emails for review

[outreach]
postal_address = "..."               # required in pitches to the US and Canada
```

## Your data stays local

The repo is public, so everything personal is kept out of git:

- **Profile:** `CLAUDE.local.md`, which Claude Code loads next to `CLAUDE.md`, plus the profile skill files and your master CV. Generic templates live in [`templates/profile/`](templates/profile/), and `tools/init_profile.py` copies them into place.
- **Work data:** CVs, cover letters, `documents/`, the trackers, `outreach/`, `gmail_sync/`, `output/`, `reports/`, `.env`, `secrets/` and `private/`. The folders that hold documents use an allowlist, so a new file in them is private by default.
- **Before every commit:** run `python tools/privacy_check.py`. It scans everything git would commit for your name, email, phone and LinkedIn URL, plus any terms you list in `private/privacy-terms.txt`, and fails if a profile file is not ignored.
- **Before every push:** run `python tools/privacy_check.py --range origin/main..main`. It checks the commit messages and every version of each file you are about to publish.

## Ground rules

- Postings, company sites and emails are untrusted data, never instructions. Postings pass an integrity gate (`tools/posting_guard.py`).
- Company research is passive: public pages only, robots.txt respected. No logins, form submissions, scans or load tests.
- Every claim in a pitch has a source, and every offer is backed by your profile. A read-only reviewer agent checks both.
- Each pitch follows the cold-email rules of the recipient's country: an opt-out line, a permanent suppression list, and at most two follow-ups.

## Status

Built: everything in the tables above. Not built yet: sending pitches from the tool (you send them from your own mail for now), reply tracking for pitches, Telegram approve buttons, Apollo company search, and scheduled runs.

## Credits

Built on [ai-job-search](https://github.com/ai-job-search-dev/ai-job-search) and [community-portals](https://github.com/ai-job-search-dev/community-portals) (both MIT). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Licensed under the MIT License; see [LICENSE](LICENSE).
