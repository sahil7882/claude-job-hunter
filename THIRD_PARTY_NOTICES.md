# Third-party notices

## ai-job-search

Parts of this repository are copied or adapted from **ai-job-search**
(https://github.com/ai-job-search-dev/ai-job-search), MIT License,
Copyright (c) 2026 Mads Lorentzen. The full license text is in
[`LICENSE.ai-job-search`](LICENSE.ai-job-search).

Copied unchanged or nearly unchanged:
- `tools/posting_guard.py`, `tools/page_decode.py`, `tools/fetch_page.py`, `tools/robots_check.py`,
  `tools/job_key.py`, `tools/verify_pdf.py`, `tools/verify_layout.py`, `tools/report_data.py`,
  `tools/html_report.py`, `tools/scrape_state.py`, `tools/rank_state.py`
- `tools/install_portal_clis.py`: two constants inlined from upstream `tools/security_guards.py`
- `tests/`: the tests for the tools above, minus cases covering files jobflow does not ship
- `cover_letters/cover.cls`, `cover_letters/cover_example.tex`
- `templates/profile/`: the profile templates (`01`–`03`, `06`, `07` and `search-queries.md` unchanged; `04` and `05` with the jobflow changes below)
- `documents/README.md`, `templates/README.md`

Adapted:
- `.claude/commands/` (setup, apply, rank, outcome, gmail-sync, html-report, interview)
- `.claude/agents/` (posting-fetcher, posting-scorer, application-reviewer)
- `.claude/skills/job-application-assistant/`, `.claude/skills/job-scraper/`
- `templates/cv/jakes/template.tex` (also the master CV template) is Jake Gutierrez's resume layout, MIT License, as noted in the file header
- `.claude/settings.json`, `.gitignore`, `CLAUDE.md`

Changes from upstream:
- A Remote Location Gate in `04-job-evaluation.md`.
- Stated pay reported for information only, replacing the salary-lookup tool.
- References to commands jobflow does not ship have been removed.

## Fonts

`cover_letters/OpenFonts/` contains the Lato and Raleway fonts, distributed under the
SIL Open Font License, as shipped with ai-job-search.

## community-portals

`.agents/skills/{freehire,arbeitnow,linkedin,thehub,gracklehq,remotegamejobs}-search/` are copied
unchanged from **community-portals** (https://github.com/ai-job-search-dev/community-portals,
commit `1436b7d`), MIT License, Copyright (c) 2026 Mads Lorentzen and the community-portals
contributors (see [`.agents/LICENSE.community-portals`](.agents/LICENSE.community-portals)).
jobflow changes only each `SKILL.md`'s `enabled:` line.

Each portal was checked before it was copied in:
- zero runtime dependencies and no install-time scripts
- network calls go only to its own board
- no process spawning or file writes
- offline tests pass

## Job board data

`tools/remote_boards.py` reads the public APIs/feeds of Remotive, Remote OK, Himalayas, Jobicy,
Hacker News (via the HN Algolia API) and We Work Remotely, for personal job search. Each result
links back to the board's own posting, and each response names the board as its source, as their
API terms ask. Fetched job data is never committed (`job_scraper/seen_jobs.json` and `job_scraper/cache/` are gitignored).
