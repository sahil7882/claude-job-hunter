#!/usr/bin/env python3
"""Refuse to publish personal data: scan what git would commit for the candidate's details.

The repo is public; the candidate's profile lives only in gitignored files. This check
reads the identifying terms from CLAUDE.local.md (name, email, phone, LinkedIn URL) plus
any extra terms in private/privacy-terms.txt (one per line: employer, project names,
a street, ...), then scans every file git would commit: tracked files and untracked
files that are not ignored. File names count too. It also confirms each profile file is
gitignored.

  python tools/privacy_check.py               files on disk and staged versions
  python tools/privacy_check.py --staged      only what is staged, as it would be committed
  python tools/privacy_check.py --range A..B  each commit in the range: message, author and
                                              files, also data a later commit removed
                                              (before a push: origin/main..main)

Hits are printed as path:line and the term that matched, locally only. Exit codes:
0 clean, 1 personal data found or a profile file not ignored, 2 no terms to check or a
git error (nothing was cleared).
"""
from __future__ import annotations

import argparse
import itertools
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


def _git_bytes(root: Path, *args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, check=True).stdout


def _git(root: Path, *args: str) -> list[str]:
    # git writes paths as UTF-8 whatever the console's code page is
    return [p for p in _git_bytes(root, *args).decode("utf-8", "surrogateescape").split("\0") if p]


def _decode(data: bytes) -> str:
    """Text in any encoding we may meet; a stray byte must not hide the rest of a file."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    return data.decode("utf-8", "replace")


# Each source yields (label shown to the user, path or "", text).

def disk_sources(root: Path):
    for rel in _git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z"):
        path = root / rel
        if path.is_file():
            yield rel, rel, _decode(path.read_bytes())


def staged_sources(root: Path):
    """What the commit would hold: the staged version, not the file on disk."""
    for rel in _git(root, "diff", "--cached", "--name-only", "--diff-filter=d", "--ignore-submodules", "-z"):
        yield f"staged:{rel}", rel, _decode(_git_bytes(root, "cat-file", "blob", f":{rel}"))


def range_sources(root: Path, commits: list[str]):
    """Each commit's message, names and changed files, including data a later commit removed."""
    for sha in commits:
        meta = _git_bytes(root, "show", "-s", "--format=%an <%ae>%n%cn <%ce>%n%B", sha)
        yield f"{sha[:9]} (author or message)", "", _decode(meta)
        changed = _git(root, "diff-tree", "--root", "-r", "-m", "--no-commit-id", "--name-only",
                       "--diff-filter=d", "--ignore-submodules", "-z", sha)
        for rel in dict.fromkeys(changed):
            yield f"{sha[:9]}:{rel}", rel, _decode(_git_bytes(root, "cat-file", "blob", f"{sha}:{rel}"))


def not_ignored(root: Path) -> list[str]:
    bad = []
    for rel in PROFILE_FILES:
        r = subprocess.run(["git", "check-ignore", "-q", "--no-index", rel], cwd=root)
        if r.returncode != 0:
            bad.append(rel)
    return bad


def scan(sources, terms: list[str]) -> list[tuple[str, int, str]]:
    """Hits as (label, line, term); line 0 means the file name itself."""
    pats = [(t, re.compile(re.escape(t), re.I)) for t in terms]
    hits = []
    for label, rel, text in sources:
        spaced = re.sub(r"[_-]+", " ", rel)  # jane_example.md holds "Jane Example"
        hits += [(label, 0, term) for term, pat in pats if pat.search(rel) or pat.search(spaced)]
        for n, line in enumerate(text.splitlines(), 1):
            for term, pat in pats:
                if pat.search(line):
                    hits.append((label, n, term))
    return hits


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true", help="scan only what is staged")
    mode.add_argument("--range", metavar="A..B", help="scan the commits in a range, messages included")
    ap.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    root = args.root
    terms = profile_terms(root)
    if not terms:
        print("privacy_check: no terms found (fill in CLAUDE.local.md or private/privacy-terms.txt)")
        return 2
    bad_ignore = not_ignored(root)
    scope = ""
    try:
        if args.range:
            commits = _git_bytes(root, "rev-list", "--end-of-options", args.range).decode().split()
            scope = f", {len(commits)} commit(s)"
            sources = range_sources(root, commits)
        elif args.staged:
            sources = staged_sources(root)
        else:
            sources = itertools.chain(disk_sources(root), staged_sources(root))
        hits = scan(sources, terms)
    except subprocess.CalledProcessError as exc:  # never report "clean" for something not read
        print(f"privacy_check: git failed: {_decode(exc.stderr or b'').strip()}")
        return 2
    for rel in bad_ignore:
        print(f"NOT IGNORED: {rel} is a profile file but git would commit it")
    for label, n, term in hits:
        print(f"{label}:{n}: {term}" if n else f"{label}: file name holds {term}")
    if bad_ignore or hits:
        print(f"privacy_check: FAILED ({len(hits)} hit(s), {len(bad_ignore)} profile file(s) not ignored)")
        return 1
    print(f"privacy_check: clean ({len(terms)} terms checked{scope})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
