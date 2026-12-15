#!/usr/bin/env python3
"""Deterministic checks for /submit: which ATS a form is on, and who clicks Submit.

The command spec (.claude/commands/submit.md) drives the browser; this helper makes the
decisions that must not depend on the model's judgement on the day:

  python tools/submit_check.py ats <url>
      -> JSON {host, ats, supported, blocked, reason}
         blocked:   never automate (LinkedIn Easy Apply breaks LinkedIn's terms)
         supported: the host is on [submit] supported_ats

  python tools/submit_check.py decide <url> [--stop REASON ...]
      -> JSON {submit_mode, auto_submit_setting, browser, reasons}
         submit_mode is "auto" only when auto_submit is on, the ATS is supported,
         the host is not blocked and no stop reason was raised. Otherwise "manual".

  python tools/submit_check.py paths --company C --role R
      -> JSON {folder, before, after}: where the screenshots go, in the
         gitignored per-application archive documents/applications/<company>_<role>/

Exit codes: 0 ok, 2 bad input or bad settings, 3 the host is blocked (ats/decide).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
from report_data import folder_name  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

# Stop reasons the command may raise. Any one of them forces a manual submit.
STOP_REASONS = {
    "captcha": "a CAPTCHA or other bot check is on the page",
    "unfilled_required": "a required field has no value from the profile or approved answers",
    "legal_eeo": "a legal attestation or EEO question has no saved answer",
    "login_required": "the form needs an account or sign-in",
    "unexpected_page": "the page is not the application form that was expected",
    "upload_failed": "a CV or cover letter upload did not register",
}

# Hosts never automated, whatever the settings say.
BLOCKED = {
    "linkedin.com": "LinkedIn Easy Apply: automating it breaks LinkedIn's terms; apply by hand",
}

# Known ATS hosts, for naming the ATS even when it is not (yet) supported.
KNOWN_ATS = {
    "greenhouse.io": "greenhouse",
    "lever.co": "lever",
    "ashbyhq.com": "ashby",
    "smartrecruiters.com": "smartrecruiters",
    "myworkdayjobs.com": "workday",
    "workable.com": "workable",
    "recruitee.com": "recruitee",
    "bamboohr.com": "bamboohr",
    "teamtailor.com": "teamtailor",
    "personio.de": "personio",
    "personio.com": "personio",
    "jobvite.com": "jobvite",
    "icims.com": "icims",
    "breezy.hr": "breezy",
}


class CheckError(Exception):
    pass


def _host(url: str) -> str:
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise CheckError(f"not an http(s) URL: {url!r}")
    return parts.hostname.lower().rstrip(".")


def _matches(host: str, domain: str) -> bool:
    domain = domain.lower().strip().lstrip(".")
    return bool(domain) and (host == domain or host.endswith("." + domain))


def classify(url: str, supported_ats: list[str]) -> dict:
    host = _host(url)
    if urlsplit(url.strip()).scheme != "https":
        return {"host": host, "ats": None, "supported": False, "blocked": False,
                "reason": "not https: never send personal data over plain http"}
    for domain, why in BLOCKED.items():
        if _matches(host, domain):
            return {"host": host, "ats": None, "supported": False, "blocked": True, "reason": why}
    ats = next((name for domain, name in KNOWN_ATS.items() if _matches(host, domain)), None)
    supported = any(_matches(host, d) for d in supported_ats)
    if supported:
        reason = "host is on [submit] supported_ats"
    elif ats:
        reason = f"{ats} is not on [submit] supported_ats: fill it, then the user submits"
    else:
        reason = "unknown host (a company careers page or an unlisted ATS): the user submits"
    return {"host": host, "ats": ats, "supported": supported, "blocked": False, "reason": reason}


def decide(url: str, stops: list[str], cfg: dict) -> dict:
    unknown = [s for s in stops if s not in STOP_REASONS]
    if unknown:
        raise CheckError(f"unknown stop reason(s) {unknown}; expected some of {sorted(STOP_REASONS)}")
    auto_setting = config.get(cfg, "submit.auto_submit")
    info = classify(url, config.get(cfg, "submit.supported_ats"))
    reasons = []
    if info["blocked"]:
        reasons.append(info["reason"])
    if not auto_setting:
        reasons.append("[submit] auto_submit is false")
    if not info["supported"] and not info["blocked"]:
        reasons.append(info["reason"])
    reasons += [STOP_REASONS[s] for s in dict.fromkeys(stops)]
    return {
        "submit_mode": "manual" if reasons else "auto",
        "auto_submit_setting": auto_setting,
        "browser": config.get(cfg, "submit.browser"),
        "ats": info,
        "reasons": reasons,
    }


def paths(company: str, role: str, root: Path = ROOT) -> dict:
    name = folder_name(company, role)
    if not name:
        raise CheckError("company and role give an empty folder name")
    folder = Path("documents") / "applications" / name
    return {
        "folder": folder.as_posix(),
        "before": (folder / "submit_before.png").as_posix(),
        "after": (folder / "submit_after.png").as_posix(),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ats", help="classify an application URL")
    a.add_argument("url")
    d = sub.add_parser("decide", help="decide who clicks Submit")
    d.add_argument("url")
    d.add_argument("--stop", action="append", default=[], metavar="REASON",
                   help=f"one of: {', '.join(sorted(STOP_REASONS))}")
    p = sub.add_parser("paths", help="screenshot paths for one application")
    p.add_argument("--company", required=True)
    p.add_argument("--role", required=True)
    args = parser.parse_args(argv)
    try:
        if args.cmd == "paths":
            print(json.dumps(paths(args.company, args.role), indent=2))
            return 0
        cfg = config.load()
        if args.cmd == "ats":
            out = classify(args.url, config.get(cfg, "submit.supported_ats"))
            blocked = out["blocked"]
        else:
            out = decide(args.url, args.stop, cfg)
            blocked = out["ats"]["blocked"]
        print(json.dumps(out, indent=2))
        return 3 if blocked else 0
    except (CheckError, config.ConfigError) as exc:
        print(f"submit_check: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
