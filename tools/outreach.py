#!/usr/bin/env python3
"""The outreach tracker: outreach/outreach_tracker.csv (schema in tools/tracker.py).

One row per company pitched. /prospect and /pitch call this tool; nothing else writes
the file. Sending is the user's own action (tools/mailer.py does not send yet), so
`sent` and `followup` record what the user already did.

  python tools/outreach.py list [--status S]
  python tools/outreach.py add --company C --domain D [--country X] [--pitch-type contract|job|skip]
                               [--applied-role R] [--notes N]
  python tools/outreach.py from-applied           seed rows from applied job applications
  python tools/outreach.py set COMPANY key=value [key=value ...]
  python tools/outreach.py sent COMPANY [--date YYYY-MM-DD]
  python tools/outreach.py followup COMPANY [--date YYYY-MM-DD]
  python tools/outreach.py suppress ADDRESS_OR_DOMAIN [--reason R]
  python tools/outreach.py suppressed ADDRESS     exit 0 if suppressed, 1 if not

Rules: status only moves forward (prospect -> shortlisted -> drafted -> approved -> sent
-> replied | bounced | no_response | declined | won); a contact on the suppression list
is refused; at most [outreach] max_followups follow-ups. Exit codes: 0 ok, 1 refused,
2 bad input.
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
import tracker  # noqa: E402

FIELDS = tracker.OUTREACH_FIELDS
STATUSES = tracker.OUTREACH_STATUSES
FINAL = {"replied", "bounced", "no_response", "declined", "won"}
PITCH_TYPES = {"contract", "job", "skip", ""}
SUPPRESSION = tracker.ROOT / "outreach" / "suppression.csv"
SUPPRESSION_FIELDS = ["value", "added_at", "reason"]
SETTABLE = set(FIELDS) - {"company", "sent_at", "followups", "last_followup_at", "approved_at"}
# a job row with one of these was not a confirmed role; the pitch must not name it
UNSTATED_ROLE = "(role not stated)"


class OutreachError(Exception):
    def __init__(self, msg: str, code: int = 1):
        super().__init__(msg)
        self.code = code


def _key(s: str) -> str:
    return " ".join((s or "").split()).casefold()


def norm_domain(d: str) -> str:
    d = (d or "").strip().lower()
    for prefix in ("https://", "http://"):
        d = d.removeprefix(prefix)
    return d.split("/")[0].removeprefix("www.")


def _today() -> str:
    return dt.date.today().isoformat()


def _date(s: str | None) -> str:
    if not s:
        return _today()
    try:
        return dt.date.fromisoformat(s).isoformat()
    except ValueError:
        raise OutreachError(f"date must be YYYY-MM-DD, got {s!r}", 2) from None


# ------------------------------------------------------------------ storage

def read(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        rows = [{k.strip(): (v or "") for k, v in r.items() if k} for r in csv.DictReader(fh)]
    for r in rows:
        for f in FIELDS:
            r.setdefault(f, "")
    return rows


def _write_csv(path: Path, header: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".outreach-", suffix=".csv")
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=header, extrasaction="ignore", lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def write(path: Path, rows: list[dict]) -> None:
    _write_csv(path, FIELDS, rows)


def find(rows: list[dict], company: str) -> dict:
    hits = [r for r in rows if _key(r["company"]) == _key(company)]
    if not hits:
        hits = [r for r in rows if r["domain"] and r["domain"] == norm_domain(company)]
    if not hits:
        raise OutreachError(f"no outreach row for {company!r}", 1)
    if len(hits) > 1:
        raise OutreachError(f"{len(hits)} rows match {company!r} - fix the file by hand", 1)
    return hits[0]


def read_suppression(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def is_suppressed(value: str, path: Path) -> bool:
    """An address is suppressed by itself or by its whole domain."""
    v = (value or "").strip().lower()
    if not v:
        return False
    domain = norm_domain(v.rpartition("@")[2]) if "@" in v else norm_domain(v)
    for row in read_suppression(path):
        s = (row.get("value") or "").strip().lower()
        if s and (s == v or ("@" not in s and norm_domain(s) == domain)):
            return True
    return False


# ------------------------------------------------------------------ actions

def add(path: Path, company: str, domain: str, *, country: str = "", pitch_type: str = "",
        applied_role: str = "", notes: str = "") -> dict:
    company, domain = company.strip(), norm_domain(domain)
    if not company:
        raise OutreachError("--company is required", 2)
    if pitch_type not in PITCH_TYPES:
        raise OutreachError(f"--pitch-type must be one of contract, job, skip", 2)
    rows = read(path)
    for r in rows:
        if _key(r["company"]) == _key(company) or (domain and r["domain"] == domain):
            raise OutreachError(f"{company!r} is already in the outreach tracker (status {r['status']})", 1)
    row = {f: "" for f in FIELDS}
    row.update(company=company, domain=domain, country=country.strip(), pitch_type=pitch_type,
               applied_role=applied_role.strip(), status="prospect", followups="0", notes=notes.strip())
    rows.append(row)
    write(path, rows)
    return row


def from_applied(path: Path, job_tracker: Path) -> dict:
    """One prospect row per company with a sent job application, for the applied variant."""
    _, jobs = tracker.read(job_tracker)
    by_company: dict[str, dict] = {}
    for j in jobs:
        status = _key(j["status"])
        if status in ("drafted", "") or status in tracker.FINAL:
            continue
        company = j["company"].strip()
        if not company or company.lower().startswith("unknown employer"):
            continue
        entry = by_company.setdefault(_key(company), {"company": company, "roles": []})
        role = j["role"].strip()
        if role and role != UNSTATED_ROLE and role not in entry["roles"]:
            entry["roles"].append(role)
    rows = read(path)
    have = {_key(r["company"]) for r in rows}
    added, skipped = [], []
    for k, e in by_company.items():
        if k in have:
            skipped.append(e["company"])
            continue
        row = {f: "" for f in FIELDS}
        # an application whose role the email never named is still an application:
        # the pitch then says "I recently applied to <Company>" without a title
        row.update(company=e["company"], pitch_type="job", applied_role=" / ".join(e["roles"]) or UNSTATED_ROLE,
                   status="prospect", followups="0", notes=f"from job tracker {_today()}")
        rows.append(row)
        added.append(e["company"])
    if added:
        write(path, rows)
    return {"added": added, "already_present": skipped}


def set_fields(path: Path, company: str, updates: dict, suppression: Path = SUPPRESSION) -> dict:
    rows = read(path)
    row = find(rows, company)
    for k, v in updates.items():
        if k not in SETTABLE:
            raise OutreachError(f"{k!r} cannot be set here (settable: {', '.join(sorted(SETTABLE))})", 2)
        v = v.strip()
        if k == "status":
            if v not in STATUSES:
                raise OutreachError(f"status must be one of {', '.join(STATUSES)}", 2)
            old = row["status"] or "prospect"
            if v == "sent":
                raise OutreachError("use the `sent` command to record a sent pitch", 2)
            closing_reply = old == "replied" and v in ("declined", "won")
            if (old in FINAL and not closing_reply) or STATUSES.index(v) < STATUSES.index(old):
                raise OutreachError(f"status {old} -> {v} would move backwards", 1)
            if v in FINAL and old not in ("sent", "replied"):
                raise OutreachError(f"{v} is an outcome of a sent pitch; status is {old}", 1)
            if v == "approved":
                row["approved_at"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        elif k == "pitch_type" and v not in PITCH_TYPES:
            raise OutreachError("pitch_type must be contract, job or skip", 2)
        elif k == "domain":
            v = norm_domain(v)
        elif k == "contact_email":
            if v and is_suppressed(v, suppression):
                raise OutreachError(f"{v} is on the suppression list - never contact it", 1)
            if v and not row.get("contact_source_url") and "contact_source_url" not in updates:
                raise OutreachError("a contact_email needs contact_source_url (where it was published)", 2)
        elif k == "notes":
            v = "; ".join(x for x in (row["notes"], v) if x)
        row[k] = v
    write(path, rows)
    return row


def record_sent(path: Path, company: str, date: str | None = None, suppression: Path = SUPPRESSION) -> dict:
    rows = read(path)
    row = find(rows, company)
    if row["status"] != "approved":
        raise OutreachError(f"status is {row['status'] or 'prospect'!r}: only an approved pitch is sent", 1)
    if is_suppressed(row["contact_email"], suppression) or is_suppressed(row["domain"], suppression):
        raise OutreachError("the contact is on the suppression list", 1)
    row["status"], row["sent_at"] = "sent", _date(date)
    write(path, rows)
    return row


def record_followup(path: Path, company: str, date: str | None = None, max_followups: int = 2,
                    suppression: Path = SUPPRESSION) -> dict:
    rows = read(path)
    row = find(rows, company)
    if row["status"] != "sent":
        raise OutreachError(f"status is {row['status'] or 'prospect'!r}: follow-ups go only to sent, unanswered pitches", 1)
    if is_suppressed(row["contact_email"], suppression) or is_suppressed(row["domain"], suppression):
        raise OutreachError("the contact is on the suppression list", 1)
    n = int(row["followups"] or 0)
    if n >= max_followups:
        raise OutreachError(f"already {n} follow-ups - record the outcome (no_response) instead", 1)
    row["followups"], row["last_followup_at"] = str(n + 1), _date(date)
    write(path, rows)
    return row


def suppress(value: str, reason: str = "", path: Path = SUPPRESSION) -> dict:
    v = value.strip().lower()
    if not v:
        raise OutreachError("nothing to suppress", 2)
    v = v if "@" in v else norm_domain(v)
    rows = read_suppression(path)
    if any((r.get("value") or "").lower() == v for r in rows):
        return {"value": v, "already": True}
    rows.append({"value": v, "added_at": _today(), "reason": reason.strip()})
    _write_csv(path, SUPPRESSION_FIELDS, rows)
    return {"value": v, "already": False}


# ------------------------------------------------------------------ CLI

def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    p.add_argument("--file", type=Path, default=tracker.OUTREACH_TRACKER)
    p.add_argument("--suppression", type=Path, default=SUPPRESSION)
    p.add_argument("--jobs", type=Path, default=tracker.TRACKER)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("list"); s.add_argument("--status")
    s = sub.add_parser("add")
    s.add_argument("--company", required=True); s.add_argument("--domain", default="")
    s.add_argument("--country", default=""); s.add_argument("--pitch-type", default="")
    s.add_argument("--applied-role", default=""); s.add_argument("--notes", default="")
    sub.add_parser("from-applied")
    s = sub.add_parser("set"); s.add_argument("company"); s.add_argument("pairs", nargs="+")
    for name in ("sent", "followup"):
        s = sub.add_parser(name); s.add_argument("company"); s.add_argument("--date")
    s = sub.add_parser("suppress"); s.add_argument("value"); s.add_argument("--reason", default="")
    s = sub.add_parser("suppressed"); s.add_argument("value")
    a = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        if a.cmd == "list":
            rows = [r for r in read(a.file) if not a.status or r["status"] == a.status]
            out = rows
        elif a.cmd == "add":
            out = add(a.file, a.company, a.domain, country=a.country, pitch_type=a.pitch_type,
                      applied_role=a.applied_role, notes=a.notes)
        elif a.cmd == "from-applied":
            out = from_applied(a.file, a.jobs)
        elif a.cmd == "set":
            updates = {}
            for pair in a.pairs:
                k, sep, v = pair.partition("=")
                if not sep:
                    raise OutreachError(f"expected key=value, got {pair!r}", 2)
                updates[k.strip()] = v
            out = set_fields(a.file, a.company, updates, a.suppression)
        elif a.cmd == "sent":
            out = record_sent(a.file, a.company, a.date, a.suppression)
        elif a.cmd == "followup":
            out = record_followup(a.file, a.company, a.date,
                                  config.get(config.load(), "outreach.max_followups"), a.suppression)
        elif a.cmd == "suppress":
            out = suppress(a.value, a.reason, a.suppression)
        else:
            hit = is_suppressed(a.value, a.suppression)
            print("suppressed" if hit else "not suppressed")
            return 0 if hit else 1
    except OutreachError as exc:
        print(f"outreach: {exc}", file=sys.stderr)
        return exc.code
    except tracker.TrackerError as exc:
        print(f"outreach: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
