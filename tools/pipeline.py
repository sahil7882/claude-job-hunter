#!/usr/bin/env python3
"""Run state for /pipeline: which workflow stages ran, which wait for the user, what is next.

/pipeline chains the existing commands (/scrape, /rank, /apply, /submit, /prospect,
/pitch, /track-applications, /html-report). The model runs each command; this tool only
remembers where the run is, so a run can stop at a checkpoint (the user must approve
something) and resume later, even in a new session.

  python tools/pipeline.py flows                    the stage lists
  python tools/pipeline.py start FLOW [--force]     FLOW: daily | jobs | outreach | all
  python tools/pipeline.py status                   the active run, or {"active": false}
  python tools/pipeline.py next                     the next stage to run (and its open items)
  python tools/pipeline.py done STAGE [--note N]
  python tools/pipeline.py skip STAGE --reason R
  python tools/pipeline.py wait STAGE --reason R    paused: the user has to act first
  python tools/pipeline.py items STAGE ITEM [ITEM ...]          queue work items (jobs, companies)
  python tools/pipeline.py item STAGE ITEM done|skipped|failed [--note N]
  python tools/pipeline.py abort [--reason R]
  python tools/pipeline.py due                      follow-ups due on job applications and pitches

State: output/pipeline/run.json (gitignored); finished runs append to history.jsonl.
Exit codes: 0 ok, 1 refused (wrong order, no run), 2 bad input.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
import tracker  # noqa: E402

DIR = tracker.ROOT / "output" / "pipeline"
STAGES = {
    # stage: (command it runs, what it needs from the user, if anything)
    "sync-mail": ("python tools/reply_watcher.py run", ""),
    "track-applications": ("/track-applications", "approve the table of application emails"),
    "followups-due": ("python tools/pipeline.py due", "pick which follow-ups to draft"),
    "scrape": ("/scrape", ""),
    "rank": ("/rank --top N", ""),
    "pick-jobs": ("(choose from the /rank shortlist)", "pick the jobs to apply to"),
    "apply": ("/apply <posting URL>, once per picked job", "approve each CV and cover letter"),
    "submit": ("/submit <form URL>, once per approved application", "the final click unless auto_submit"),
    "prospect": ("/prospect N", "approve the shortlist"),
    "pick-pitches": ("(choose from shortlisted and applied companies)", "pick the companies to pitch"),
    "pitch": ("/pitch <company>, once per picked company", "approve each email, then send it yourself"),
    "report": ("python tools/html_report.py", ""),
}
FLOWS = {
    "daily": ["sync-mail", "track-applications", "followups-due", "report"],
    "jobs": ["scrape", "rank", "pick-jobs", "apply", "submit", "report"],
    "outreach": ["prospect", "pick-pitches", "pitch", "report"],
}
FLOWS["all"] = (FLOWS["daily"][:-1] + FLOWS["jobs"][:-1] + FLOWS["outreach"][:-1] + ["report"])
ITEM_STAGES = {"apply", "submit", "pitch"}
OPEN = {"pending", "waiting"}
ITEM_DONE = {"done", "skipped", "failed"}


class PipelineError(Exception):
    def __init__(self, msg: str, code: int = 1):
        super().__init__(msg)
        self.code = code


def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _path(d: Path) -> Path:
    return d / "run.json"


def load(d: Path = DIR) -> dict | None:
    p = _path(d)
    if not p.is_file():
        return None
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("stages"), list):
        raise PipelineError(f"{p} is not a pipeline run file - delete it to start over", 2)
    return data


def save(run: dict, d: Path = DIR) -> None:
    d.mkdir(parents=True, exist_ok=True)
    run["updated_at"] = _now()
    fd, tmp = tempfile.mkstemp(dir=str(d), prefix=".run-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(run, fh, indent=1, ensure_ascii=False)
    os.replace(tmp, _path(d))


def _finish(run: dict, d: Path, outcome: str) -> dict:
    run["finished_at"], run["outcome"] = _now(), outcome
    d.mkdir(parents=True, exist_ok=True)
    with (d / "history.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(run, ensure_ascii=False) + "\n")
    _path(d).unlink(missing_ok=True)
    return run


def _require(d: Path) -> dict:
    run = load(d)
    if not run:
        raise PipelineError("no active pipeline run - start one with `start FLOW`")
    return run


def _stage(run: dict, name: str) -> dict:
    for s in run["stages"]:
        if s["name"] == name:
            return s
    raise PipelineError(f"stage {name!r} is not part of the {run['flow']} flow", 2)


def _current(run: dict) -> dict | None:
    return next((s for s in run["stages"] if s["status"] in OPEN), None)


def start(flow: str, d: Path = DIR, force: bool = False) -> dict:
    if flow not in FLOWS:
        raise PipelineError(f"flow must be one of {', '.join(FLOWS)}", 2)
    old = load(d)
    if old and not force:
        raise PipelineError(f"a {old['flow']} run is active (next: {(_current(old) or {}).get('name')}) - "
                            "resume it, or `abort` it first")
    if old:
        _finish(old, d, "replaced")
    run = {"flow": flow, "started_at": _now(), "stages": [
        {"name": n, "status": "pending", "runs": STAGES[n][0], "needs_user": STAGES[n][1], "note": "",
         **({"items": []} if n in ITEM_STAGES else {})} for n in FLOWS[flow]]}
    save(run, d)
    return run


def nxt(d: Path = DIR) -> dict:
    run = _require(d)
    s = _current(run)
    if not s:
        return {"flow": run["flow"], "next": None, "message": "every stage is done"}
    out = {"flow": run["flow"], "next": s["name"], "status": s["status"], "runs": s["runs"],
           "needs_user": s["needs_user"], "note": s["note"]}
    if "items" in s:
        out["open_items"] = [i["id"] for i in s["items"] if i["status"] == "pending"]
    return out


def mark(stage: str, status: str, note: str = "", d: Path = DIR) -> dict:
    run = _require(d)
    s = _stage(run, stage)
    cur = _current(run)
    if s["status"] in ("done", "skipped"):
        raise PipelineError(f"stage {stage!r} is already {s['status']}")
    if cur and cur["name"] != stage:
        raise PipelineError(f"stage {cur['name']!r} comes first (status {cur['status']})")
    if status == "done" and any(i["status"] == "pending" for i in s.get("items", [])):
        open_ = [i["id"] for i in s["items"] if i["status"] == "pending"]
        raise PipelineError(f"{len(open_)} item(s) still open in {stage}: {', '.join(open_)}")
    if status in ("skipped", "waiting") and not note:
        raise PipelineError(f"{status} needs --reason", 2)
    s["status"], s["note"] = status, note
    s[f"{status}_at"] = _now()
    if not _current(run):
        return _finish(run, d, "completed")
    save(run, d)
    return run


def items(stage: str, ids: list[str], d: Path = DIR) -> dict:
    run = _require(d)
    s = _stage(run, stage)
    if "items" not in s:
        raise PipelineError(f"{stage} has no work items (only {', '.join(sorted(ITEM_STAGES))})", 2)
    have = {i["id"] for i in s["items"]}
    for i in ids:
        i = " ".join(i.split())
        if i and i not in have:
            s["items"].append({"id": i, "status": "pending", "note": ""})
            have.add(i)
    save(run, d)
    return s


def item(stage: str, item_id: str, status: str, note: str = "", d: Path = DIR) -> dict:
    if status not in ITEM_DONE:
        raise PipelineError(f"item status must be one of {', '.join(sorted(ITEM_DONE))}", 2)
    run = _require(d)
    s = _stage(run, stage)
    hit = next((i for i in s.get("items", []) if i["id"] == " ".join(item_id.split())), None)
    if not hit:
        raise PipelineError(f"{item_id!r} is not queued in {stage}", 2)
    hit["status"], hit["note"] = status, note
    save(run, d)
    return s


def abort(reason: str = "", d: Path = DIR) -> dict:
    run = _require(d)
    run["abort_reason"] = reason
    return _finish(run, d, "aborted")


# ------------------------------------------------------------------ follow-ups due

def _last_date(row: dict, fields: list[str]) -> dt.date | None:
    dates = []
    for f in fields:
        dates += re.findall(r"\d{4}-\d{2}-\d{2}", row.get(f) or "")
    parsed = []
    for x in dates:
        try:
            parsed.append(dt.date.fromisoformat(x))
        except ValueError:
            pass
    return max(parsed) if parsed else None


def due(job_tracker: Path = tracker.TRACKER, outreach_tracker: Path = tracker.OUTREACH_TRACKER,
        today: dt.date | None = None, cfg: dict | None = None, quiet_days: int = 10) -> dict:
    """Job applications quiet for quiet_days+ (the /outcome followup rule) and sent pitches
    whose next follow-up is due ([outreach] followup_days, max_followups)."""
    today = today or dt.date.today()
    cfg = cfg or config.load()
    gaps, cap = config.get(cfg, "outreach.followup_days"), config.get(cfg, "outreach.max_followups")
    jobs, pitches = [], []
    if job_tracker.is_file():
        for r in tracker.read(job_tracker)[1]:
            status = r["status"].strip().lower()
            if status in tracker.FINAL or status in ("drafted", ""):
                continue
            n = len(re.findall(r"followed up \d{4}-\d{2}-\d{2}", r.get("notes") or ""))
            last = _last_date(r, ["date", "notes"])
            if last and n < 2 and (today - last).days >= quiet_days:
                jobs.append({"company": r["company"], "role": r["role"], "days_quiet": (today - last).days,
                             "followups": n})
    if outreach_tracker.is_file():
        import outreach
        for r in outreach.read(outreach_tracker):
            if r["status"] != "sent":
                continue
            n = int(r["followups"] or 0)
            if n >= cap:
                pitches.append({"company": r["company"], "followups": n, "action": "record no_response"})
                continue
            last = _last_date(r, ["last_followup_at" if n else "sent_at"])
            gap = gaps[min(n, len(gaps) - 1)] if gaps else 7
            if last and (today - last).days >= gap:
                pitches.append({"company": r["company"], "followups": n, "days_since": (today - last).days,
                                "action": f"draft follow-up {n + 1}"})
    jobs.sort(key=lambda j: -j["days_quiet"])
    return {"job_followups": jobs, "pitch_followups": pitches}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    p.add_argument("--dir", type=Path, default=DIR, help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("flows")
    s = sub.add_parser("start"); s.add_argument("flow"); s.add_argument("--force", action="store_true")
    sub.add_parser("status")
    sub.add_parser("next")
    s = sub.add_parser("done"); s.add_argument("stage"); s.add_argument("--note", default="")
    s = sub.add_parser("skip"); s.add_argument("stage"); s.add_argument("--reason", required=True)
    s = sub.add_parser("wait"); s.add_argument("stage"); s.add_argument("--reason", required=True)
    s = sub.add_parser("items"); s.add_argument("stage"); s.add_argument("ids", nargs="+")
    s = sub.add_parser("item"); s.add_argument("stage"); s.add_argument("id"); s.add_argument("status")
    s.add_argument("--note", default="")
    s = sub.add_parser("abort"); s.add_argument("--reason", default="")
    sub.add_parser("due")
    a = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        if a.cmd == "flows":
            out = {f: [{"stage": n, "runs": STAGES[n][0], "needs_user": STAGES[n][1]} for n in st]
                   for f, st in FLOWS.items()}
        elif a.cmd == "start":
            out = start(a.flow, a.dir, a.force)
        elif a.cmd == "status":
            out = load(a.dir) or {"active": False}
        elif a.cmd == "next":
            out = nxt(a.dir)
        elif a.cmd in ("done", "skip", "wait"):
            status = {"done": "done", "skip": "skipped", "wait": "waiting"}[a.cmd]
            out = mark(a.stage, status, getattr(a, "note", "") or getattr(a, "reason", ""), a.dir)
        elif a.cmd == "items":
            out = items(a.stage, a.ids, a.dir)
        elif a.cmd == "item":
            out = item(a.stage, a.id, a.status, a.note, a.dir)
        elif a.cmd == "abort":
            out = abort(a.reason, a.dir)
        else:
            out = due()
    except PipelineError as exc:
        print(f"pipeline: {exc}", file=sys.stderr)
        return exc.code
    except (tracker.TrackerError, config.ConfigError, ValueError) as exc:
        print(f"pipeline: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
