#!/usr/bin/env python3
"""Put the personal profile files in place from their generic templates.

The repo is public, so the files that hold the candidate's own data are gitignored
and never committed. Each one has a generic template under templates/profile/ at the
same relative path. This tool copies a template into place only when the live file
is missing; it never overwrites a profile you already have. /setup then fills them in.

  python tools/init_profile.py            copy the missing ones
  python tools/init_profile.py --check    report only; exit 1 if any is missing

Prints JSON {created, existing, missing}. Exit codes: 0 ok, 1 missing (--check), 2 a
template is absent.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = Path("templates/profile")
_SKILL = ".claude/skills/job-application-assistant"

# Every personal file, relative to the repo root. .gitignore lists the same paths;
# tests/test_profile_privacy.py keeps the two in step.
PROFILE_FILES = (
    "CLAUDE.local.md",
    f"{_SKILL}/01-candidate-profile.md",
    f"{_SKILL}/02-behavioral-profile.md",
    f"{_SKILL}/03-writing-style.md",
    f"{_SKILL}/04-job-evaluation.md",
    f"{_SKILL}/05-cv-templates.md",
    f"{_SKILL}/06-cover-letter-templates.md",
    f"{_SKILL}/07-interview-prep.md",
    ".claude/skills/job-scraper/search-queries.md",
    ".claude/skills/outreach/improvement-catalogue.md",
    "cv/main_example.tex",
)


def init(root: Path, check: bool = False) -> dict:
    result = {"created": [], "existing": [], "missing": [], "no_template": []}
    for rel in PROFILE_FILES:
        live = root / rel
        if live.exists():
            result["existing"].append(rel)
            continue
        template = root / TEMPLATE_DIR / rel
        if not template.exists():
            result["no_template"].append(rel)
            continue
        if check:
            result["missing"].append(rel)
            continue
        live.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(template, live)
        result["created"].append(rel)
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="report only, change nothing")
    ap.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    result = init(args.root, args.check)
    print(json.dumps(result, indent=2))
    if result["no_template"]:
        return 2
    return 1 if result["missing"] else 0


if __name__ == "__main__":
    sys.exit(main())
