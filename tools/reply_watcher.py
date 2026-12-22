#!/usr/bin/env python3
"""Check for employer replies on open applications and alert on Telegram (run once).

  python tools/reply_watcher.py run [--dry-run | --no-alerts] [--since YYYY-MM-DD] [--messages FILE]

One run:
  1. reads the open applications in job_search_tracker.csv (status not final)
  2. searches mail (tools/mailer.py, [watcher] mail_provider) since the last run for
     messages naming those companies or sent from ATS domains, skipping ones seen before
  3. matches each message to exactly one application and classifies it with the
     /gmail-sync signal table (offer, rejection, assessment, interview, ack)
  4. sends one Telegram alert per matched message (tools/telegram_bot.py)
  5. records the processed message ids in gmail_sync/watcher_state.json

Nothing is skipped silently: when more mail is waiting than [watcher] max_messages, or an
alert could not be sent, the next run starts from the same place again (`resume_from` in
the state file) and works through the rest. The summary then says "truncated": true.

It **never changes a tracker row**: alerts propose a status change, and /gmail-sync or
/outcome applies it after the user approves.

An ack on a non-drafted row is noise and sends nothing. A message matching no
application, or more than one, is listed in the JSON summary only.

Manual-application mode ([watcher] track_manual_applications = true, off by default):
the search also looks for "application received" emails. Each one from a company not
in the tracker, or confirming a row still marked drafted, is **queued for review** in
gmail_sync/pending_applications.json, and one alert per run says how many are waiting.
Nothing is added to the tracker here: reading company and role from free-form email
needs judgement, so /track-applications shows the queue, the user approves, and
tools/pending_apps.py writes the approved rows.

--dry-run prints the alerts instead of sending them and saves no state.
--messages FILE reads messages from a JSON file instead of the mail provider (testing).

Email content is untrusted: it is quoted (subject only, truncated) and never acted on.

Schedule it every 15 minutes on Windows (adjust the paths):
  schtasks /Create /SC MINUTE /MO 15 /TN jobflow-reply-watcher ^
    /TR "\"<repo>\\.venv\\Scripts\\python.exe\" \"<repo>\\tools\\reply_watcher.py\" run"

Exit codes: 0 ok, 2 setup or provider error (nothing recorded).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
import mailer  # noqa: E402
import tracker  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "gmail_sync" / "watcher_state.json"
MAX_IDS = 5000
MAX_REPLIES = 500   # alert log kept for the dashboard (tools/report_data.py)
ATS_DOMAINS = ["greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com", "myworkday.com",
               "myworkdayjobs.com", "icims.com", "bamboohr.com", "workable.com", "recruitee.com",
               "teamtailor.com", "personio.de", "jobvite.com", "breezy.hr"]
_LEGAL = {"inc", "llc", "ltd", "limited", "a s", "corp", "corporation", "group", "gmbh", "plc",
          "pvt", "private", "co", "bv", "ag", "sa"}
HEAD_CHARS = 1500   # a signal must be in the subject or the first lines, as in /gmail-sync

# (signal, label, pattern). Order matters: the first match wins, so an email that
# rejects "after your interview" is a rejection, not an interview.
SIGNALS = [
    ("offer", "Offer", r"pleased to offer|extend(?:ing)? (?:you )?an offer|offer letter|offer of employment"),
    ("rejection", "Rejection",
     r"other candidates|not (?:been )?selected|unable to (?:proceed|move forward)|"
     r"decided not to (?:continue|proceed|progress|move forward)|(?:not|won't) be moving forward|"
     r"(?:will not|won't) be (?:moving|proceeding|progressing)|regret to inform|"
     r"position has (?:now )?been filled|pursue other (?:candidates|applicants)|"
     r"in (?:a different|another) direction|"
     r"application (?:is|was|has been) (?:unsuccessful|not successful)"),
    ("assessment", "Assessment",
     r"online assessment|coding (?:challenge|test|exercise)|take[- ]home|complete (?:your|the) assessment|"
     r"hackerrank|codility|testgorilla|codesignal|technical (?:test|assignment)"),
    ("interview", "Interview invite",
     r"invite you (?:to|for) (?:an? )?(?:interview|call|chat|conversation)|"
     r"schedule (?:a|an|your|the) (?:call|interview|chat|time|meeting)|phone screen|technical interview|"
     r"next (?:round|stage)|final round|book a (?:time|slot)|your availability|calendly\.com"),
    ("ack", "Application received",
     r"received your application|thank(?:s| you) for (?:applying|your application|your interest)|"
     r"application (?:has been |was )?(?:received|submitted)"),
]
_COMPILED = [(s, label, re.compile(p, re.I)) for s, label, p in SIGNALS]
# "If you are shortlisted, we will schedule a call" describes what might happen, not what
# did. Kept narrow, to conditions about being chosen: "if you are still interested, please
# schedule a call" is a real invitation.
_CHOSEN = r"(?:selected|shortlisted|successful|chosen|a (?:good |strong )?(?:fit|match))"
_IF_CHOSEN = (rf"\b(?:if|should|once|when) (?:you(?:'re| are| were| be)? )?(?:not )?(?:been )?{_CHOSEN}|"
              r"\b(?:if|should) (?:your|there is a) (?:\w+ ){0,3}(?:match|fit|successful|unsuccessful|selected|shortlisted)|"
              r"\bif you (?:do not|don't|have not|haven't) hear")
_CONDITION = re.compile(_IF_CHOSEN, re.I)
# Only for good news: "we found candidates who are a closer fit and regret to..." is a rejection.
_CONDITION_OTHERS = re.compile(
    _IF_CHOSEN + r"|\b(?:candidates|applicants) (?:who|that) |"
    r"\b(?:selected|shortlisted|successful) (?:candidates|applicants) (?:will|may|can)\b", re.I)

# ------------------------------------------------ manual-application mode (opt-in)
# Stricter than the "ack" signal: "thank you for your interest" also opens newsletters.
ACK_PHRASES = ["received your application", "thank you for applying", "thanks for applying",
               "thank you for your application", "application received", "application has been received",
               "application was submitted", "application has been submitted"]
ACK_STRONG = re.compile("|".join(re.escape(p) for p in ACK_PHRASES), re.I)
QUEUE = ROOT / "gmail_sync" / "pending_applications.json"
EXCERPT_CHARS = 1500


def load_queue(path: Path) -> dict:
    if not path.is_file():
        return {"pending": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("pending"), list):
        raise ValueError(f"{path}: not a pending-applications file")
    return data


def save_queue(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".queue-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


def queue_entry(msg: mailer.Message, today: dt.date, match_app: "App | None" = None) -> dict:
    """What /track-applications needs to judge one email. The excerpt is untrusted text."""
    excerpt = re.sub(r"\n\s*\n+", "\n\n", msg.body[:EXCERPT_CHARS]).strip()
    return {"id": msg.id, "thread_id": msg.thread_id, "date": msg.date, "from_addr": msg.from_addr,
            "from_name": _clean(msg.from_name, 80), "subject": _clean(msg.subject, 200), "excerpt": excerpt,
            "queued_on": today.isoformat(),
            "match": ({"company": match_app.company, "role": match_app.role, "status": match_app.status}
                      if match_app else None)}


@dataclass
class App:
    company: str
    role: str
    status: str
    thread_id: str
    key: str            # normalised company


def norm_company(name: str) -> str:
    s = re.sub(r"[^\w\s]", " ", (name or "").casefold())
    words = [w for w in s.split() if w not in _LEGAL]
    return " ".join(words)


def open_apps(tracker_path: Path) -> list[App]:
    _, rows = tracker.read(tracker_path)
    return [App(r["company"].strip(), r["role"].strip(), r["status"].strip().lower(),
                (r.get("gmail_thread_id") or "").strip(), norm_company(r["company"]))
            for r in rows if r["status"].strip().lower() not in tracker.FINAL and norm_company(r["company"])]


def build_query(apps: list[App], since: dt.date, discover: bool = False) -> str:
    names = sorted({a.company.replace('"', "") for a in apps})
    groups = []
    if names:
        groups.append("{" + " ".join(f'"{n}"' for n in names) + "}")
    groups.append("{" + " ".join(f"from:{d}" for d in ATS_DOMAINS) + "}")
    if discover:  # applications made outside jobflow, sent from any company domain
        groups.append("{" + " ".join(f'"{p}"' for p in ACK_PHRASES) + "}")
    return f"after:{since:%Y/%m/%d} -in:sent -in:drafts -in:chats ({' OR '.join(groups)})"


def _contains(haystack: str, phrase: str) -> bool:
    return bool(phrase) and re.search(r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])", haystack) is not None


def match(msg: mailer.Message, apps: list[App]) -> tuple[str, list[App]]:
    """('thread' | 'company' | 'none' | 'ambiguous', matching apps)."""
    by_thread = [a for a in apps if a.thread_id and a.thread_id == msg.thread_id]
    if by_thread:
        return "thread", by_thread
    head = norm_company(" ".join([msg.from_name, msg.subject, msg.body[:HEAD_CHARS]]))
    domain_words = " ".join(re.split(r"[.\-]", msg.from_domain))
    companies = {a.key for a in apps if _contains(head, a.key) or _contains(domain_words, a.key.replace(" ", ""))}
    if not companies:
        return "none", []
    if len(companies) > 1:
        return "ambiguous", [a for a in apps if a.key in companies]
    rows = [a for a in apps if a.key in companies]
    if len(rows) > 1:
        text = (msg.subject + " " + msg.body[:HEAD_CHARS]).casefold()
        by_role = [a for a in rows if a.role.casefold() in text]
        if len(by_role) == 1:
            return "company", by_role
        return "ambiguous", rows
    return "company", rows


def _sentences(text: str) -> list[str]:
    """Plain-text mail wraps lines anywhere, so only a blank line or . ! ? ends a sentence."""
    parts = re.split(r"\n\s*\n|(?<=[.!?])\s+", text.replace("\u2019", "'"))
    return [" ".join(p.split()) for p in parts if p.strip()]


def _hypothetical(signal: str, sentence: str, start: int) -> bool:
    if signal == "ack":
        return False
    if signal == "rejection":  # a condition after it ("...but if your profile matches") changes nothing
        return any(c.start() < start for c in _CONDITION.finditer(sentence))
    return _CONDITION_OTHERS.search(sentence) is not None


def classify(msg: mailer.Message) -> tuple[str, str]:
    sentences = _sentences(msg.subject + "\n\n" + msg.body[:HEAD_CHARS])
    for signal, label, rx in _COMPILED:
        for sentence in sentences:
            if any(not _hypothetical(signal, sentence, m.start()) for m in rx.finditer(sentence)):
                return signal, label
    return "other", "New email"


def proposal(signal: str, status: str) -> tuple[str | None, bool]:
    """(proposed status or None for no change, conflict?). Never hired/offer_declined."""
    if signal == "ack":
        return ("applied" if status == "drafted" else None), False
    if signal in ("assessment", "interview"):
        if status == "offer":
            return None, True
        return ("interview" if status in ("drafted", "applied") else None), False
    if signal == "offer":
        return ("offer" if status != "offer" else None), False
    if signal == "rejection":
        return ("rejected", status == "offer")
    return None, False


def _clean(text: str, limit: int) -> str:
    text = " ".join(re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]", " ", text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def alert_text(msg: mailer.Message, app: App, label: str, new_status: str | None, conflict: bool) -> str:
    if conflict:
        change = f"CONFLICT: row is {app.status}; resolve with /outcome"
    elif new_status:
        change = f"{app.status} -> {new_status} (proposed; apply with /gmail-sync)"
    else:
        change = f"status stays {app.status}"
    return "\n".join([
        f"jobflow: {label}",
        f"{_clean(app.company, 80)} - {_clean(app.role, 80)}",
        change,
        f"From: {_clean(msg.from_name, 60)} <{_clean(msg.from_addr, 80)}>",
        f"Subject: {_clean(msg.subject, 150)}",
        f"Date: {msg.date}",
    ])


def load_state(path: Path) -> dict:
    if not path.is_file():
        return {"last_run": None, "processed_ids": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("processed_ids"), list):
        raise ValueError(f"{path}: not a watcher state file")
    return data


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    state["processed_ids"] = state["processed_ids"][-MAX_IDS:]
    state["replies"] = (state.get("replies") or [])[-MAX_REPLIES:]
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".watcher-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=1)
    os.replace(tmp, path)


def run(provider, send, *, tracker_path: Path, state_path: Path, lookback_days: int, max_messages: int,
        since: dt.date | None = None, dry_run: bool = False, today: dt.date | None = None,
        track_manual: bool = False, queue_path: Path = QUEUE) -> dict:
    today = today or dt.date.today()
    state = load_state(state_path)
    apps = open_apps(tracker_path) if tracker_path.is_file() or not track_manual else []
    last, resume = state.get("last_run"), state.get("resume_from")
    if resume:
        due_since = dt.date.fromisoformat(resume)
    elif last:
        due_since = dt.date.fromisoformat(last) - dt.timedelta(days=1)
    else:
        due_since = today - dt.timedelta(days=lookback_days)
    since = since or due_since
    summary = {"since": since.isoformat(), "open_applications": len(apps), "scanned": 0, "new": 0, "truncated": False,
               "alerts": [], "noise": 0, "unmatched": [], "ambiguous": [], "send_errors": [],
               "queued": []}
    if not apps and not track_manual:
        summary["note"] = "no open applications in the tracker"
        return summary
    query = build_query(apps, since, discover=track_manual)
    summary["query"] = query
    done = set(state["processed_ids"])
    # one more than the cap tells a full batch from a backlog; known ids are skipped, so
    # each run gets further back through one
    messages = provider.find_messages(query, max_messages + 1, skip=done)
    summary["truncated"] = len(messages) > max_messages
    messages = messages[:max_messages]
    summary["scanned"] = len(messages)
    processed, replies, queued, unsent = [], [], [], []
    for msg in messages:
        if msg.id in done:
            continue
        summary["new"] += 1
        how, rows = match(msg, apps)
        brief = {"id": msg.id, "from": msg.from_addr, "subject": _clean(msg.subject, 150), "date": msg.date}
        is_ack = track_manual and ACK_STRONG.search(msg.subject + "\n" + msg.body[:HEAD_CHARS]) is not None
        if how == "none":
            if is_ack:
                queued.append(queue_entry(msg, today))
            else:
                summary["unmatched"].append(brief)
            processed.append(msg.id)
            continue
        if is_ack and how != "ambiguous" and rows[0].status == "drafted":
            # proof a drafted application was sent: reviewed with the others
            queued.append(queue_entry(msg, today, rows[0]))
            processed.append(msg.id)
            continue
        if how == "ambiguous":
            summary["ambiguous"].append({**brief, "candidates": [f"{a.company} / {a.role}" for a in rows]})
            processed.append(msg.id)
            continue
        app = rows[0]
        signal, label = classify(msg)
        new_status, conflict = proposal(signal, app.status)
        if signal == "ack" and new_status is None:
            summary["noise"] += 1
            processed.append(msg.id)
            continue
        text = alert_text(msg, app, label, new_status, conflict)
        entry = {**brief, "company": app.company, "role": app.role, "signal": signal,
                 "current": app.status, "proposed": new_status, "conflict": conflict, "matched_by": how}
        if not dry_run:
            try:
                send(text)
            except Exception as exc:  # leave the message unprocessed so the next run retries it
                summary["send_errors"].append({**brief, "error": str(exc)})
                unsent.append(msg.date)
                continue
        else:
            entry["text"] = text
        summary["alerts"].append(entry)
        processed.append(msg.id)
        if not dry_run:
            replies.append({"company": app.company, "role": app.role, "signal": signal, "label": label,
                            "date": msg.date, "subject": brief["subject"], "proposed": new_status,
                            "conflict": conflict})
    summary["queued"] = [{k: q[k] for k in ("id", "date", "from_addr", "subject", "match")} for q in queued]
    if queued and not dry_run:
        queue = load_queue(queue_path)
        have = {q.get("id") for q in queue["pending"]}
        queue["pending"] += [q for q in queued if q["id"] not in have]
        save_queue(queue_path, queue)
        waiting = len(queue["pending"])
        try:
            send(f"jobflow: {len(queued)} new application email(s), {waiting} waiting for review.\n"
                 "Run /track-applications, or see the Manual applications tab on the dashboard.")
        except Exception as exc:  # the queue is saved; the dashboard still shows it
            summary["send_errors"].append({"queue_alert": str(exc)})
    if not dry_run:
        state["replies"] = (state.get("replies") or []) + replies
        state["processed_ids"] = state["processed_ids"] + processed
        state["last_run"] = today.isoformat()
        # Where the next run must start so nothing is skipped; None = the day before last_run.
        held = []
        if summary["truncated"]:
            held.append(since)
        if since > due_since:  # a narrow --since left a gap behind it
            held.append(due_since)
        held += [dt.date.fromisoformat(d) - dt.timedelta(days=1) for d in unsent]
        state["resume_from"] = min(held).isoformat() if held else None
        save_state(state_path, state)
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--no-alerts", action="store_true",
                   help="save state and queue as usual but print alerts to stderr instead of Telegram")
    r.add_argument("--since", type=dt.date.fromisoformat)
    r.add_argument("--messages", type=Path, help="read messages from this JSON file instead of mail")
    r.add_argument("--tracker", type=Path, default=tracker.TRACKER)
    r.add_argument("--state", type=Path, default=STATE)
    r.add_argument("--queue", type=Path, default=QUEUE)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        cfg = config.load()
        if args.messages:
            provider = mailer.get_provider("file", path=args.messages)
        else:
            provider = mailer.get_provider(config.get(cfg, "watcher.mail_provider"))
        send = print
        if args.no_alerts:  # e.g. a backfill before Telegram is set up: alerts go to stderr
            send = lambda text: print("--- alert (not sent) ---\n" + text, file=sys.stderr)  # noqa: E731
        elif not args.dry_run:
            import telegram_bot
            send = telegram_bot.Bot.from_env().send
        summary = run(provider, send, tracker_path=args.tracker, state_path=args.state,
                      lookback_days=config.get(cfg, "watcher.lookback_days"),
                      max_messages=config.get(cfg, "watcher.max_messages"),
                      since=args.since, dry_run=args.dry_run, queue_path=args.queue,
                      track_manual=config.get(cfg, "watcher.track_manual_applications"))
    except Exception as exc:  # setup, provider or state errors: report, record nothing
        print(f"reply_watcher: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
