#!/usr/bin/env python3
"""Optional second opinion on a pitch contact, from Hunter and/or Apollo.

Free sources come first: /pitch finds addresses the company publishes itself (each with
its source URL, from tools/site_audit.py or the team page). This tool only adds a check
when a key is in .env (HUNTER_API_KEY, APOLLO_API_KEY); with no key it says so and
exits 0, so the pitch flow never depends on a paid service.

  python tools/contact_verify.py status
  python tools/contact_verify.py verify EMAIL
  python tools/contact_verify.py find --domain D --first F --last L
  python tools/contact_verify.py domain D          Hunter domain search: named people + sources

Each answer keeps the provider's own words (status, score, sources). An address that a
provider only guessed is reported as such: a guess is never a published address, and
the CASL/Spam Act rules in compliance.md need a published one for Canada and Australia.
API keys are sent only to api.hunter.io / api.apollo.io (tools/net.py pins the hosts)
and never printed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
import net  # noqa: E402
import telegram_bot  # noqa: E402  (load_env: .env fills gaps in the environment)

HUNTER = "api.hunter.io"
APOLLO = "api.apollo.io"


def keys(env: dict | None = None) -> dict:
    env = telegram_bot.load_env() if env is None else env
    return {"hunter": (env.get("HUNTER_API_KEY") or "").strip(),
            "apollo": (env.get("APOLLO_API_KEY") or "").strip()}


def _hunter(path: str, params: dict, key: str, http) -> dict:
    url = f"https://{HUNTER}/v2/{path}?" + urlencode({**params, "api_key": key})
    status, body = http("GET", url, allowed_hosts={HUNTER})
    return net.json_body(status, body, f"Hunter {path}").get("data") or {}


def _apollo(payload: dict, key: str, http) -> dict:
    status, body = http("POST", f"https://{APOLLO}/api/v1/people/match", allowed_hosts={APOLLO},
                        headers={"Content-Type": "application/json", "X-Api-Key": key,
                                 "Cache-Control": "no-cache"},
                        data=json.dumps(payload).encode())
    return net.json_body(status, body, "Apollo people/match").get("person") or {}


def _safe(fn):
    try:
        return fn()
    except net.NetError as exc:
        return {"error": str(exc)}


def verify(email: str, k: dict, http=net.request) -> dict:
    out = {"email": email}
    if k["hunter"]:
        def h():
            d = _hunter("email-verifier", {"email": email}, k["hunter"], http)
            return {"status": d.get("status"), "score": d.get("score"),
                    "sources": [s.get("uri") for s in d.get("sources") or [] if s.get("uri")][:5]}
        out["hunter"] = _safe(h)
    if k["apollo"]:
        def a():
            p = _apollo({"email": email}, k["apollo"], http)
            return {"email": p.get("email"), "email_status": p.get("email_status"),
                    "name": p.get("name"), "title": p.get("title")} if p else {"match": None}
        out["apollo"] = _safe(a)
    if not (k["hunter"] or k["apollo"]):
        out["note"] = "no HUNTER_API_KEY or APOLLO_API_KEY in .env: free sources only"
    return out


def find(domain: str, first: str, last: str, k: dict, http=net.request) -> dict:
    out = {"domain": domain, "first": first, "last": last}
    if k["hunter"]:
        def h():
            d = _hunter("email-finder", {"domain": domain, "first_name": first, "last_name": last}, k["hunter"], http)
            return {"email": d.get("email"), "score": d.get("score"), "position": d.get("position"),
                    "sources": [s.get("uri") for s in d.get("sources") or [] if s.get("uri")][:5],
                    "verification": (d.get("verification") or {}).get("status")}
        out["hunter"] = _safe(h)
    if k["apollo"]:
        def a():
            p = _apollo({"first_name": first, "last_name": last, "domain": domain}, k["apollo"], http)
            return {"email": p.get("email"), "email_status": p.get("email_status"),
                    "title": p.get("title"), "linkedin_url": p.get("linkedin_url")} if p else {"match": None}
        out["apollo"] = _safe(a)
    if not (k["hunter"] or k["apollo"]):
        out["note"] = "no HUNTER_API_KEY or APOLLO_API_KEY in .env: free sources only"
    return out


def domain_search(domain: str, k: dict, http=net.request) -> dict:
    if not k["hunter"]:
        return {"domain": domain, "note": "domain search needs HUNTER_API_KEY in .env"}
    def h():
        d = _hunter("domain-search", {"domain": domain, "limit": 10}, k["hunter"], http)
        return {"organization": d.get("organization"), "pattern": d.get("pattern"),
                "people": [{"email": e.get("value"), "type": e.get("type"), "confidence": e.get("confidence"),
                            "name": " ".join(x for x in (e.get("first_name"), e.get("last_name")) if x),
                            "position": e.get("position"),
                            "sources": [s.get("uri") for s in e.get("sources") or [] if s.get("uri")][:3]}
                           for e in d.get("emails") or []]}
    return {"domain": domain, "hunter": _safe(h)}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    s = sub.add_parser("verify"); s.add_argument("email")
    s = sub.add_parser("find"); s.add_argument("--domain", required=True)
    s.add_argument("--first", required=True); s.add_argument("--last", required=True)
    s = sub.add_parser("domain"); s.add_argument("domain")
    a = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    k = keys()
    if a.cmd == "status":
        out = {name: ("key set" if v else "no key") for name, v in k.items()}
    elif a.cmd == "verify":
        out = verify(a.email.strip(), k)
    elif a.cmd == "find":
        out = find(a.domain.strip(), a.first.strip(), a.last.strip(), k)
    else:
        out = domain_search(a.domain.strip(), k)
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
