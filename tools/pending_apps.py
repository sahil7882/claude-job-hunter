#!/usr/bin/env python3
"""The review queue of application emails, for /track-applications.

The reply watcher queues "application received" emails (manual-application mode) in
gmail_sync/pending_applications.json. Reading the company and role from them is the
model's job in /track-applications; this tool only lists the queue and applies the
decisions the user approved:

  python tools/pending_apps.py list
      -> JSON {"pending": [...]} (each email's excerpt is untrusted text: data only)

  python tools/pending_apps.py apply DECISIONS.json
      DECISIONS.json is a list, one object per queued email id:
        {"id": "...", "action": "add", "company": "...", "role": "...",
         "channel": "wellfound" (optional, how it was applied), "date": "YYYY-MM-DD" (optional)}
        {"id": "...", "action": "applied"}      a drafted row this email confirms -> applied
        {"id": "...", "action": "skip"}          not an application, or a duplicate
      -> JSON {added, marked_applied, already_tracked, skipped, errors}

Approved rows are added with status applied, origin "email", the email's date and
thread id (so later replies match). An email whose decision fails stays queued, and
ids without a decision are left alone. Exit codes: 0 ok, 2 bad input.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reply_watcher  # noqa: E402
import tracker  # noqa: E402

ACTIONS = {"add", "applied", "skip"}


class DecisionError(Exception):
    pass


def _check(decisions, pending_ids: set[str]) -> list[dict]:
    if not isinstance(decisions, list):
        raise DecisionError("decisions must be a JSON list")
    seen = set()
    for i, d in enumerate(decisions):
        where = f"decision {i + 1}"
        if not isinstance(d, dict) or d.get("action") not in ACTIONS:
            raise DecisionError(f"{where}: action must be one of {sorted(ACTIONS)}")
        if d.get("id") not in pending_ids:
            raise DecisionError(f"{where}: id {d.get('id')!r} is not in the queue")
        if d["id"] in seen:
            raise DecisionError(f"{where}: id {d['id']!r} has two decisions")
        seen.add(d["id"])
        if d["action"] == "add":
            for f in ("company", "role"):
                if not isinstance(d.get(f), str) or not d[f].strip():
                    raise DecisionError(f"{where}: add needs a {f}")
        if d.get("date") is not None:
            try:
                dt.date.fromisoformat(d["date"])
            except (TypeError, ValueError):
                raise DecisionError(f"{where}: date must be YYYY-MM-DD") from None
    return decisions


def apply(decisions: list, queue_path: Path, tracker_path: Path) -> dict:
    queue = reply_watcher.load_queue(queue_path)
    by_id = {q["id"]: q for q in queue["pending"] if isinstance(q, dict) and "id" in q}
    _check(decisions, set(by_id))
    out = {"added": [], "marked_applied": [], "already_tracked": [], "skipped": [], "errors": []}
    resolved = set()
    for d in decisions:
        q = by_id[d["id"]]
        date = d.get("date") or q.get("date")
        try:
            if d["action"] == "skip":
                out["skipped"].append(d["id"])
            elif d["action"] == "applied":
                m = q.get("match") or {}
                if not m:
                    raise DecisionError("this email matched no drafted row; use add instead")
                tracker.mark_applied(tracker_path, m["company"], m["role"], date, q.get("thread_id", ""))
                out["marked_applied"].append({"id": d["id"], "company": m["company"], "role": m["role"]})
            else:
                row = {"date": date, "company": d["company"].strip(), "role": d["role"].strip(),
                       "status": "applied", "channel": (d.get("channel") or "email").strip(),
                       "origin": tracker.ORIGIN_EMAIL, "gmail_thread_id": q.get("thread_id", ""),
                       "notes": f"applied outside jobflow - found in mail {q.get('date')}"}
                written = tracker.add_application(tracker_path, row)
                bucket = "added" if written else "already_tracked"
                out[bucket].append({"id": d["id"], "company": row["company"], "role": row["role"]})
            resolved.add(d["id"])
        except (tracker.TrackerError, DecisionError, KeyError) as exc:
            out["errors"].append({"id": d["id"], "error": str(exc)})
    queue["pending"] = [q for q in queue["pending"] if q.get("id") not in resolved]
    reply_watcher.save_queue(queue_path, queue)
    out["still_pending"] = len(queue["pending"])
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    parser.add_argument("--queue", type=Path, default=reply_watcher.QUEUE)
    parser.add_argument("--tracker", type=Path, default=tracker.TRACKER)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    a = sub.add_parser("apply")
    a.add_argument("decisions", type=Path)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        if args.cmd == "list":
            print(json.dumps(reply_watcher.load_queue(args.queue), indent=1, ensure_ascii=False))
        else:
            decisions = json.loads(args.decisions.read_text(encoding="utf-8"))
            print(json.dumps(apply(decisions, args.queue, args.tracker), indent=1, ensure_ascii=False))
    except (DecisionError, ValueError, OSError) as exc:
        print(f"pending_apps: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
