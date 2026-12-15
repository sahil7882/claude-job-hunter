#!/usr/bin/env python3
"""Approved answers to application-form questions, for /submit.

/submit fills a field only from the candidate profile or from an answer stored here,
and an answer is stored only after the user approves it in chat. The store is personal
data (EEO answers, notice period, ...) and lives in a gitignored file:

    documents/form_answers.json   {"version": 1, "answers": [{question, answer, number?, approved_on}]}

  python tools/form_answers.py get "<question as the form shows it>" [--number]
      -> prints the approved answer; with --number, the approved plain number for a
         number-only field. Exit 1 when there is none
  python tools/form_answers.py list
      -> JSON of every stored answer
  python tools/form_answers.py add --question Q --answer A [--number N]
      -> stores (or replaces) the answer for Q, dated today. N is the plain number
         (digits, optional "." decimals) to type into a number-only field

A text answer is never turned into a number by stripping characters: "INR 12,00,000
per year (12 LPA)" typed into a number field became 120,000,012. The number is a
separate value the user approves.

Questions match after normalisation only: case, spacing, a trailing "*" or "(required)"
and end punctuation are ignored. Anything looser is the model's judgement, and the
command must then show the user the stored question next to the form's before using it.

Exit codes: 0 ok, 1 no answer stored, 2 bad input or unreadable store.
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

ROOT = Path(__file__).resolve().parent.parent
STORE = ROOT / "documents" / "form_answers.json"


class AnswersError(Exception):
    pass


def normalise(question: str) -> str:
    q = " ".join((question or "").split()).casefold()
    q = re.sub(r"\(\s*(required|optional)\s*\)", "", q)
    q = re.sub(r"[\s*:?.!]+$", "", q.strip())
    return " ".join(q.split())


def load(path: Path = STORE) -> list[dict]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise AnswersError(f"{path}: unreadable ({exc}) - fix or delete it") from None
    answers = data.get("answers") if isinstance(data, dict) else None
    if not isinstance(answers, list) or not all(
            isinstance(a, dict) and isinstance(a.get("question"), str) and isinstance(a.get("answer"), str)
            for a in answers):
        raise AnswersError(f"{path}: expected {{\"answers\": [{{question, answer}}]}}")
    return answers


def save(answers: list[dict], path: Path = STORE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".answers-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "answers": answers}, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def get(question: str, path: Path = STORE, number: bool = False) -> str | None:
    """The approved answer, or with number=True the approved plain number (None if not stored)."""
    key = normalise(question)
    for a in load(path):
        if normalise(a["question"]) == key:
            if not number:
                return a["answer"]
            value = a.get("number")
            return value if isinstance(value, str) and _NUMBER.fullmatch(value) else None
    return None


def add(question: str, answer: str, path: Path = STORE, today: dt.date | None = None,
        number: str | None = None) -> dict:
    if not normalise(question):
        raise AnswersError("question is empty")
    if not answer.strip():
        raise AnswersError("answer is empty - leave the question unanswered instead")
    entry = {"question": " ".join(question.split()), "answer": answer.strip()}
    if number is not None:
        number = number.strip()
        if not _NUMBER.fullmatch(number):
            raise AnswersError(f"number must be plain digits with optional decimals "
                               f"(e.g. 1200000), got {number!r}")
        entry["number"] = number
    entry["approved_on"] = (today or dt.date.today()).isoformat()
    key = normalise(question)
    answers = [a for a in load(path) if normalise(a["question"]) != key]
    answers.append(entry)
    save(answers, path)
    return entry


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--store", type=Path, default=STORE)
    sub = parser.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get")
    g.add_argument("question")
    g.add_argument("--number", action="store_true", help="the plain number for a number-only field")
    sub.add_parser("list")
    a = sub.add_parser("add")
    a.add_argument("--question", required=True)
    a.add_argument("--answer", required=True)
    a.add_argument("--number", help="plain number for number-only fields, e.g. 1200000")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to cp1252
    try:
        if args.cmd == "get":
            answer = get(args.question, args.store, number=args.number)
            if answer is None:
                return 1
            print(answer)
        elif args.cmd == "list":
            print(json.dumps(load(args.store), indent=2, ensure_ascii=False))
        else:
            print(json.dumps(add(args.question, args.answer, args.store, number=args.number), ensure_ascii=False))
    except AnswersError as exc:
        print(f"form_answers: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
