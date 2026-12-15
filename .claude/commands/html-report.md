# /html-report - Generate Application Tracker Dashboard

Generate a self-contained HTML dashboard from `job_search_tracker.csv` and the application archives under `documents/applications/`. The output is a single `.html` file that opens directly in a browser: system fonts, light and dark themes, CSS and SVG charts, no network requests.

The work is done by two scripts: `tools/report_data.py` computes every figure and `tools/html_report.py` renders it. Steps 1 and 2 document the rules `report_data.py` implements; do not recompute them in the conversation or edit the generated HTML by hand.

## Step 0: Parse Arguments

- No argument → output to `reports/application-dashboard.html`
- A path argument (e.g. `/html-report ~/Desktop/report.html`) → pass it as `--out`. It must end in `.html` (the script refuses anything else, including a symlink to a non-HTML file); if the user gave another extension, say so and suggest the `.html` name instead of running it
- `--open` flag → after writing, tell the user to open the file (cannot open a browser directly)

---

## Step 1: Collect Data

The script reads:

1. **`job_search_tracker.csv`** — the primary source. Parse every row into a record with fields:
   `date`, `company`, `sector`, `role`, `role_type`, `channel`, `status`, `contact_person`, `fit_rating`, `notes`, `cv_file`, `cover_letter_file`, `source`, `deadline`

   Rows written before `deadline` existed have thirteen fields and no fourteenth value. Treat the missing field as empty - never drop the row, and never infer a deadline from its `date`.

2. **`documents/applications/*/`** — every archive folder, with the stage checkboxes from its `outcome.md` when one exists. Each tracker row is matched to the folder whose name is its company+role under the **Subfolder naming** rule in `documents/README.md`, with the folder's own name put through the same rule before comparing (letters and digits of any script, NFC), so archives named under the older rule (hyphens and dots kept) or by hand still match. A row with no folder of its own counts from its status alone. A re-application to the same company and role shares the earlier application's folder and its ticked stages; a folder without `outcome.md` still counts, with no stages ticked.

3. **`gmail_sync/watcher_state.json`** (optional): the reply watcher's alert log (`tools/reply_watcher.py`). Each application shows its latest logged reply, matched by the same company+role folder rule. A missing or unreadable log never stops the report: the page says so in the Latest replies panel.

4. **`outreach/outreach_tracker.csv`** (optional, written from Phase 4): the outreach pipeline, schema in `tools/tracker.py` (`OUTREACH_FIELDS`, `OUTREACH_STATUSES`). While it does not exist the Outreach section shows an empty state.

5. **`gmail_sync/pending_applications.json`** (optional): application emails the reply watcher queued (`[watcher] track_manual_applications = true`) for `/track-applications`. Listed in the Manual applications section as waiting for review and never counted in any figure. Tracker rows with `origin = email` (approved through `/track-applications`) make up that section's table and KPIs, and stay in every other figure too.

Status normalisation — tracker values map to six canonical buckets before stats are computed:
- `drafted` → **Drafted** (documents written by `/apply`, not yet submitted)
- `applied` → **Active** (resume submitted, no further signal)
- `interview` → **Interview**
- `offer` → **Offer**
- `hired` → **Hired**
- `rejected` / `no_response` / `no response` / `offer_declined` / `offer declined` / `withdrawn` → **Rejected/Closed**
- anything else → **Rejected/Closed**, and the unrecognised value is named once on the page and in the summary line — matching is case-insensitive. It stays out of the rejection rate's denominator (it is not a known final outcome), and the page says so

   The bucket map tolerates the legacy space spellings on read so nothing written before
   the canonical forms were locked drops out of the stats; the **Tracker status vocabulary**
   in `/outcome` is the authoritative set.

---

## Step 2: Compute Summary Stats

**Drafted rows are excluded from every statistic below** — they were never submitted. The Drafted count is reported on its own and appears only in the status breakdown.

- **Totals by status bucket, sector, channel and time:** per week while the first application to today spans under 12 weeks of full dates, otherwise per month up to the last application, or per year when some `date` values record only the year (e.g. `2025`). A partial date is never dropped; a date before 1970 or over a year ahead (a typo) is left out of the chart and counted in its subtitle.
- **Funnel rates:** what % progressed past resume screen (reached Interview or beyond). Stage-reached comes from history, not current status: an application counts as having reached a stage when its current status implies it **or** its matched `outcome.md` stage checkboxes show the stage was reached. Current status alone structurally undercounts every earlier stage. `interview` implies Interview, `offer` and `offer_declined` imply Offer, `hired` implies Hired. The "where closed applications stopped" chart reads the same furthest stage, so the two never disagree.
- **Rejection rate:** true rejections (`rejected`, `no_response`) ÷ applications with a final outcome. `offer_declined` (the candidate turned the offer down - a success) and `withdrawn` (candidate-initiated) are not rejections and stay out of the numerator; Interview and Offer rows are unresolved, so they stay out of the denominator along with Active.

---

## Step 3: Generate the HTML

> **Windows:** run these tools as `python`, not `python3`.

```bash
python3 tools/html_report.py [--out <path>]
```

The page contains:
- a KPI strip
- a **Both pipelines** panel: sent, heard back and positive outcome for job applications and outreach pitches. "Heard back" for a job means a logged reply, an interview stage or a rejection.
- the funnel, a status mix bar, applications over time, where closed applications stopped, and sector and channel bars
- a "waiting longest for a reply" table
- a **Latest replies** panel from the watcher log
- a sortable, filterable applications table
- a **Manual applications** section (nav: Manual): KPIs for `origin = email` rows, the review queue, their table and a by-platform chart
- an **Outreach** section with KPIs, funnel (shortlisted, sent, replied, won), status, pitch type, country and a companies table

Every tracker value is HTML-escaped. Source links render only for `http(s)` URLs. An outreach `domain` links only when it is a valid hostname, always as `https://`.

When outreach data exists, the script prints a second summary line starting with `outreach:`. The first line keeps its format.

### Table: columns to include

`Date` · `Deadline` · `Company` · `Role` · `Sector` · `Channel` · `Status` · `Reply` (latest watcher signal and its date, subject as tooltip) · `Fit` · `Notes` (truncated to 90 chars with `title` tooltip for full text) · `Source` (link or —) · `Files` (relative link to the application's `documents/applications/<company>_<role>/` folder, when it exists). An empty cell shows —.

The Deadline column is omitted while every row's deadline is empty.

---

## Step 4: Confirm

Relay the script's one-line summary and the output path, say the file opens directly in a browser, and name any unrecognised status values. Suggest re-running `/html-report` after `/apply` or `/outcome` adds entries.

---

## Design Principles

- **Self-contained.** One file, fully offline; it uses the system UI and monospace fonts, so nothing is embedded or fetched.
- **Data-only.** Reads and renders; never writes to the tracker or archive.
- **Idempotent.** Re-running overwrites the previous report at the same path.
- **No fabrication.** Every number comes from the CSV or outcome files.
