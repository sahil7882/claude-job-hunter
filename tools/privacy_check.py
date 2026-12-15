#!/usr/bin/env python3
"""Refuse to publish personal data: scan what git would commit for the candidate's details.

The repo is public; the candidate's profile lives only in gitignored files. This check
reads the identifying terms from CLAUDE.local.md (name, email, phone, LinkedIn URL) plus
any extra terms in private/privacy-terms.txt (one per line: employer, project names,
a street, ...), then scans every file git would commit: tracked files and untracked
files that are not ignored. It also confirms each profile file is gitignored.

  python tools/privacy_check.py           scan; exit 1 on any hit
  python tools/privacy_check.py --staged  scan only the files staged for commit

Hits are printed as path:line and the term that matched, locally only. Exit codes:
0 clean, 1 personal data found or a profile file not ignored, 2 no terms to check.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from init_profile import PROFILE_FILES, ROOT  # noqa: E402

TERMS_FILE = Path("private/privacy-terms.txt")
MIN_TERM = 5  # shorter terms match too much ordinary text
_PLACEHOLDER = re.compile(r"\[[A-Z0-9_ ,/-]+\]")


def _field(text: str, label: str) -> str:
    m = re.search(rf"^- \*\*{label}:\*\*\s*(.+)$", text, re.M)
    return m.group(1).strip() if m else ""


def _identity_terms(text: str) -> list[str]:
    terms: list[str] = []
    name = _field(text, "Name")
    if name:
        terms.append(name)
    for part in _field(text, "Contact").split("|"):
        part = re.sub(r"\(.*?\)", "", part).strip()
        if part:
            terms.append(part)
            digits = re.sub(r"\D", "", part)
            if len(digits) >= 10 and not re.search(r"[A-Za-z]", part):
                terms.append(digits[-10:])  # the phone without spaces or country code
    return terms


def profile_terms_from_text(text: str, extra: list[str] | None = None) -> list[str]:
    return _clean(_identity_terms(text) + list(extra or []))


def profile_terms(root: Path) -> list[str]:
    local = root / "CLAUDE.local.md"
    text = local.read_text(encoding="utf-8", errors="replace") if local.exists() else ""
    extra: list[str] = []
    terms_file = root / TERMS_FILE
    if terms_file.exists():
        for line in terms_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                extra.append(line)
    return profile_terms_from_text(text, extra)


def _clean(terms: list[str]) -> list[str]:
    seen, out = set(), []
    for t in terms:
        if _PLACEHOLDER.search(t) or len(t) < MIN_TERM:
            continue
        for v in {t, re.sub(r"^https?://(www\.)?", "", t)}:
            if v.lower() not in seen:
                seen.add(v.lower())
                out.append(v)
    return out


def _git(root: Path, *args: str) -> list[str]:
    out = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout
    return [p for p in out.split("\0") if p]


def publishable_files(root: Path, staged: bool) -> list[str]:
    if staged:
        return _git(root, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z")
    return _git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z")


def not_ignored(root: Path) -> list[str]:
    bad = []
    for rel in PROFILE_FILES:
        r = subprocess.run(["git", "check-ignore", "-q", "--no-index", rel], cwd=root)
        if r.returncode != 0:
            bad.append(rel)
    return bad


def scan(root: Path, files: list[str], terms: list[str]) -> list[tuple[str, int, str]]:
    pats = [(t, re.compile(re.escape(t), re.I)) for t in terms]
    hits = []
    for rel in files:
        path = root / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue  # binary (fonts, fixtures)
        for n, line in enumerate(text.splitlines(), 1):
            for term, pat in pats:
                if pat.search(line):
                    hits.append((rel, n, term))
    return hits


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--staged", action="store_true", help="scan only staged files")
    ap.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    root = args.root
    terms = profile_terms(root)
    if not terms:
        print("privacy_check: no terms found (fill in CLAUDE.local.md or private/privacy-terms.txt)")
        return 2
    bad_ignore = not_ignored(root)
    hits = scan(root, publishable_files(root, args.staged), terms)
    for rel in bad_ignore:
        print(f"NOT IGNORED: {rel} is a profile file but git would commit it")
    for rel, n, term in hits:
        print(f"{rel}:{n}: {term}")
    if bad_ignore or hits:
        print(f"privacy_check: FAILED ({len(hits)} hit(s), {len(bad_ignore)} profile file(s) not ignored)")
        return 1
    print(f"privacy_check: clean ({len(terms)} terms checked)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
