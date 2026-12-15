#!/usr/bin/env python3
"""Read and update job_search_tracker.csv: the one Python writer for submission records.

/apply appends the row (status `drafted`); /submit calls this to record the submission:

  python tools/tracker.py show --company C --role R
      -> JSON list of the rows matching company + role (case-insensitive)

  python tools/tracker.py record-submission --company C --role R \
         --mode manual|auto --screenshot PATH [--confirmation PATH] [--date YYYY-MM-DD]
      -> moves the one open match from `drafted` to `applied`, sets `date` to the
         submission date (the column reads as "applied on"), and fills
         submitted_at, submit_mode and submit_screenshot

Rules:
- Statuses follow the vocabulary in .claude/commands/outcome.md. Only a `drafted` row
  can be recorded as submitted; a row that is already further on is never moved back.
- Columns jobflow adds (EXTRA_FIELDS) are appended to the header the first time they
  are written; every existing column and its order is kept.
- The file is rewritten through a temporary file and an atomic replace, so a crash
  never leaves half a tracker. Fields are quoted by the csv module where needed.

Exit codes: 0 ok, 2 bad input, 3 no matching row, 4 ambiguous match, 5 status forbids it.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TRACKER = ROOT / "job_search_tracker.csv"

BASE_FIELDS = ["date", "company", "sector", "role", "role_type", "channel", "status",
               "contact_person", "fit_rating", "notes", "cv_file", "cover_letter_file",
               "source", "deadline"]
EXTRA_FIELDS = ["submitted_at", "submit_mode", "submit_screenshot", "submit_confirmation",
                "gmail_thread_id", "origin"]
# origin: empty for rows /apply wrote; "email" for applications made outside jobflow and
# found in mail (/track-applications). The dashboard's Manual applications tab reads it.
ORIGIN_EMAIL = "email"
# outreach/outreach_tracker.csv (docs/architecture.md, Data). Phase 4/5 write it; the dashboard reads it.
OUTREACH_TRACKER = ROOT / "outreach" / "outreach_tracker.csv"
OUTREACH_FIELDS = ["company", "domain", "country", "timezone", "employees", "eng_headcount", "funding_stage",
                   "size_source", "remote_fit", "pitch_type", "score", "score_reasons", "contact_name",
                   "contact_role", "contact_email", "contact_source_url", "email_confidence", "compliance_rule",
                   "pitch_file", "cv_file", "status", "gmail_draft_id", "gmail_thread_id", "approved_at",
                   "sent_at", "followups", "last_reply_at", "notes", "applied_role", "last_followup_at"]
# applied_role: set when the company is also in job_search_tracker.csv, so the pitch opens
# with that application (the "applied" variant of the pitch format).
# prospect -> shortlisted -> drafted -> approved -> sent -> replied | bounced | no_response | declined | won
OUTREACH_STATUSES = ["prospect", "shortlisted", "drafted", "approved", "sent",
                     "replied", "bounced", "no_response", "declined", "won"]
OUTREACH_SENT = {"sent", "replied", "bounced", "no_response", "declined", "won"}
OUTREACH_REPLIED = {"replied", "declined", "won"}
FINAL = {"hired", "rejected", "no_response", "no response", "offer_declined",
         "offer declined", "withdrawn"}
SUBMIT_MODES = {"manual", "auto"}


class TrackerError(Exception):
    def __init__(self, msg: str, code: int = 2):
        super().__init__(msg)
        self.code = code


def _key(s: str) -> str:
    return " ".join((s or "").split()).casefold()


def read(path: Path) -> tuple[list[str], list[dict]]:
    if not path.is_file():
        raise TrackerError(f"{path} not found - /apply creates it with the first application", 3)
    try:
        with path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            header = [h.strip() for h in (reader.fieldnames or [])]
            reader.fieldnames = header
            rows = [{k: (v or "") for k, v in r.items() if k is not None} for r in reader]
    except UnicodeDecodeError:
        raise TrackerError(f"{path} is not UTF-8 text - re-save it as CSV UTF-8") from None
    if not {"company", "role", "status"} <= set(header):
        raise TrackerError(f"{path} has no company, role and status columns")
    return header, rows


def write(path: Path, header: list[str], rows: list[dict]) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".tracker-", suffix=".csv", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=header, extrasaction="raise", lineterminator="\n")
            w.writeheader()
            for r in rows:
                w.writerow({h: r.get(h, "") for h in header})
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def matches(rows: list[dict], company: str, role: str) -> list[int]:
    c, r = _key(company), _key(role)
    return [i for i, row in enumerate(rows) if _key(row["company"]) == c and _key(row["role"]) == r]


def _clean(value: str) -> str:
    """A path or id going into the tracker: one line, no stray quotes."""
    return " ".join(str(value).replace('"', "").split())


def record_submission(path: Path, company: str, role: str, mode: str, screenshot: str,
                      confirmation: str = "", date: str | None = None,
                      now: dt.datetime | None = None) -> dict:
    if mode not in SUBMIT_MODES:
        raise TrackerError(f"--mode must be one of {sorted(SUBMIT_MODES)}, got {mode!r}")
    if not screenshot.strip():
        raise TrackerError("--screenshot is required: every submission keeps its evidence")
    now = now or dt.datetime.now().astimezone()
    if date:
        try:
            dt.date.fromisoformat(date)
        except ValueError:
            raise TrackerError(f"--date must be YYYY-MM-DD, got {date!r}") from None
    header, rows = read(path)
    hits = matches(rows, company, role)
    open_hits = [i for i in hits if _key(rows[i]["status"]) not in FINAL]
    if not hits:
        raise TrackerError(f"no tracker row for {company!r} / {role!r} - run /apply first", 3)
    if not open_hits:
        raise TrackerError(f"every row for {company!r} / {role!r} is closed - nothing to submit", 5)
    if len(open_hits) > 1:
        raise TrackerError(f"{len(open_hits)} open rows for {company!r} / {role!r} - fix the tracker by hand", 4)
    row = rows[open_hits[0]]
    status = _key(row["status"])
    if status != "drafted":
        raise TrackerError(f"row status is {row['status']!r}, not 'drafted' - "
                           "already submitted; a status is never moved backwards", 5)
    for extra in EXTRA_FIELDS:
        if extra not in header:
            header.append(extra)
    row["status"] = "applied"
    row["date"] = date or now.date().isoformat()
    row["submitted_at"] = now.isoformat(timespec="seconds")
    row["submit_mode"] = mode
    row["submit_screenshot"] = _clean(screenshot)
    row["submit_confirmation"] = _clean(confirmation)
    write(path, header, rows)
    return row


def mark_applied(path: Path, company: str, role: str, date: str, thread_id: str = "") -> dict:
    """Move the one drafted row for company + role to applied, dated when it was sent.

    For an application confirmation email that proves a drafted application went out
    (submitted by hand, not through /submit). Same refusals as record_submission."""
    try:
        dt.date.fromisoformat(date)
    except ValueError:
        raise TrackerError(f"date must be YYYY-MM-DD, got {date!r}") from None
    header, rows = read(path)
    hits = [i for i in matches(rows, company, role) if _key(rows[i]["status"]) not in FINAL]
    if not hits:
        raise TrackerError(f"no open tracker row for {company!r} / {role!r}", 3)
    if len(hits) > 1:
        raise TrackerError(f"{len(hits)} open rows for {company!r} / {role!r} - fix the tracker by hand", 4)
    row = rows[hits[0]]
    if _key(row["status"]) != "drafted":
        raise TrackerError(f"row status is {row['status']!r}, not 'drafted' - nothing to change", 5)
    for extra in EXTRA_FIELDS:
        if extra not in header:
            header.append(extra)
    row["status"], row["date"] = "applied", date
    if thread_id and not row.get("gmail_thread_id"):
        row["gmail_thread_id"] = _clean(thread_id)
    write(path, header, rows)
    return row


def add_application(path: Path, row: dict) -> dict | None:
    """Append one application row; create the tracker (full header) if it does not exist.

    Returns the row written, or None when an open row for the same company + role is
    already there (never a duplicate, never a change to an existing row). Used by
    tools/pending_apps.py for rows the user approved in /track-applications.
    """
    for field in ("date", "company", "role", "status"):
        if not str(row.get(field) or "").strip():
            raise TrackerError(f"new row needs {field}")
    if path.is_file():
        header, rows = read(path)
    else:
        header, rows = BASE_FIELDS + EXTRA_FIELDS, []
    if any(_key(rows[i]["status"]) not in FINAL for i in matches(rows, row["company"], row["role"])):
        return None
    for extra in EXTRA_FIELDS:
        if extra not in header:
            header.append(extra)
    clean = {h: _clean(row.get(h, "")) for h in header}
    rows.append(clean)
    write(path, header, rows)
    return clean


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tracker", type=Path, default=TRACKER)
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("show", help="rows matching company + role")
    s.add_argument("--company", required=True)
    s.add_argument("--role", required=True)
    r = sub.add_parser("record-submission", help="mark the drafted row as applied")
    r.add_argument("--company", required=True)
    r.add_argument("--role", required=True)
    r.add_argument("--mode", required=True, choices=sorted(SUBMIT_MODES))
    r.add_argument("--screenshot", required=True, help="screenshot taken before submitting")
    r.add_argument("--confirmation", default="", help="screenshot of the confirmation page")
    r.add_argument("--date", help="submission date, default today")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to cp1252
    try:
        if args.cmd == "show":
            _, rows = read(args.tracker)
            print(json.dumps([rows[i] for i in matches(rows, args.company, args.role)], indent=2))
        else:
            row = record_submission(args.tracker, args.company, args.role, args.mode,
                                    args.screenshot, args.confirmation, args.date)
            print(json.dumps(row, indent=2))
    except TrackerError as exc:
        print(f"tracker: {exc}", file=sys.stderr)
        return exc.code
    return 0


if __name__ == "__main__":
    sys.exit(main())
