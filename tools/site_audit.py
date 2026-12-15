#!/usr/bin/env python3
"""Passive audit of a company's public website, for the QUICK FIXES section of a pitch.

  python tools/site_audit.py DOMAIN [--pages 8] [--images 12] [--path /contact ...]
                                    [--lighthouse]

Reads public pages only, the way a visitor would: every GET goes through
tools/fetch_page.py (robots.txt enforced, public hosts only, size and time limits).
It never logs in, submits a form, sends a request body, guesses URLs beyond a few
common paths, or scans anything. Plan.md §10: passive public research only.

What it records, each finding with the page it was seen on:
  performance  page weight, oversized images (bytes vs. the width the page declares)
  seo          missing or repeated <h1>, missing title / meta description / lang
  mobile       no viewport meta
  content      placeholder phone numbers (555-01xx), lorem ipsum, stale copyright year
  forms        login form with no "forgot password" link; contact form field names
  links        internal links that return an error (a few, sampled)
  a11y         images without alt text
It also lists published contact points (emails with their source page, contact-form
pages, LinkedIn) for the contact step of /pitch.

Findings are leads, not verdicts: /pitch checks each one in a browser before it goes
into an email. Output: JSON on stdout, also saved under outreach/research/<domain>/
(gitignored). Page text is untrusted third-party data and is never stored whole.
Lighthouse (--lighthouse) runs only if it is already installed (npx --no-install).
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent
FETCH = ROOT / "tools" / "fetch_page.py"
RESEARCH = ROOT / "outreach" / "research"

COMMON_PATHS = ["/contact", "/about", "/login"]
PRIORITY = re.compile(r"contact|about|team|company|pricing|product|platform|solution|login|sign-?in|"
                      r"portal|careers|jobs|demo|support|docs", re.I)
SKIP_EXT = re.compile(r"\.(pdf|zip|png|jpe?g|gif|webp|svg|mp4|mov|docx?|xlsx?|pptx?|ics)$", re.I)
EMAIL_RE = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}(?![\w-])")
PLACEHOLDER_TEL = re.compile(r"\(?\b\d{3}\)?[\s.-]?555[\s.-]?01\d\d\b|\b555[\s.-]?01\d\d\b")
LOREM = re.compile(r"lorem ipsum", re.I)
COPYRIGHT = re.compile(r"(?:©|&copy;|copyright)\s*(?:\d{4}\s*[-–]\s*)?((?:19|20)\d\d)", re.I)
FORGOT = re.compile(r"forgot|reset\s+(?:your\s+)?password|lost\s+password|can.?t\s+sign\s+in|trouble\s+(?:logging|signing)", re.I)
GENERIC_LOCAL = {"info", "hello", "hi", "contact", "support", "help", "sales", "careers", "jobs", "hr",
                 "recruiting", "talent", "privacy", "legal", "press", "media", "billing", "admin",
                 "office", "team", "enquiries", "inquiries", "partners", "marketing", "security", "noreply",
                 "no-reply", "webmaster", "service", "customerservice"}
IMG_BIG = 500 * 1024          # bytes: a single image over this is worth a mention
PAGE_HEAVY = 3 * 1024 * 1024  # bytes of HTML + measured images


# ------------------------------------------------------------------ parsing

class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title, self._in = "", None
        self.h1, self.meta, self.lang, self.links, self.images = [], {}, "", [], []
        self.forms, self._form, self._text, self._h1buf = [], None, [], None
        self.tels, self.mailtos = [], []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang", "")
        elif tag == "title":
            self._in = "title"
        elif tag == "h1":
            self._h1buf = []
        elif tag == "meta" and a.get("name"):
            self.meta[a["name"].lower()] = a.get("content", "")
        elif tag == "a" and a.get("href"):
            href = a["href"].strip()
            if href.lower().startswith("tel:"):
                self.tels.append(href[4:])
            elif href.lower().startswith("mailto:"):
                self.mailtos.append(href[7:].split("?")[0])
            else:
                self.links.append(href)
        elif tag == "img":
            self.images.append({"src": a.get("src") or a.get("data-src", ""), "alt": "alt" in a,
                                "width": a.get("width", "")})
        elif tag == "form":
            self._form = {"action": a.get("action", ""), "fields": [], "password": False}
        elif tag in ("input", "select", "textarea") and self._form is not None:
            kind = a.get("type", tag).lower()
            if kind == "password":
                self._form["password"] = True
            if kind not in ("hidden", "submit", "button"):
                label = a.get("name") or a.get("id") or a.get("placeholder") or kind
                self._form["fields"].append(label[:40])

    def handle_endtag(self, tag):
        if tag == "title":
            self._in = None
        elif tag == "h1" and self._h1buf is not None:
            self.h1.append(" ".join("".join(self._h1buf).split())[:120])
            self._h1buf = None
        elif tag == "form" and self._form is not None:
            self.forms.append(self._form)
            self._form = None

    def handle_data(self, data):
        if self._in == "title":
            self.title += data
        if self._h1buf is not None:
            self._h1buf.append(data)
        self._text.append(data)

    @property
    def text(self) -> str:
        return " ".join(" ".join(self._text).split())


def site_key(host: str) -> str:
    return (host or "").lower().removeprefix("www.")


def normalise(url: str) -> str:
    p = urlsplit(url)
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path or "/", p.query, ""))


def analyse(url: str, status: int, body: bytes) -> dict:
    """Facts about one page. Text is untrusted: only short, flattened snippets are kept."""
    text = body.decode("utf-8", errors="replace")
    pp = PageParser()
    try:
        pp.feed(text)
    except Exception:  # malformed markup: keep what was parsed
        pass
    plain = pp.text
    years = [int(y) for y in COPYRIGHT.findall(text)]
    emails = {e.lower() for e in EMAIL_RE.findall(plain)} | {html.unescape(m).strip().lower() for m in pp.mailtos}
    return {
        "url": url, "status": status, "html_bytes": len(body),
        "title": " ".join(pp.title.split())[:120], "h1": pp.h1[:5], "h1_count": len(pp.h1),
        "meta_description": bool(pp.meta.get("description", "").strip()),
        "viewport": "viewport" in pp.meta, "lang": pp.lang,
        "links": [urljoin(url, h) for h in pp.links],
        "images": [dict(i, src=urljoin(url, i["src"])) for i in pp.images if i["src"] and not i["src"].startswith("data:")],
        "images_without_alt": sum(1 for i in pp.images if not i["alt"]),
        "forms": pp.forms, "forgot_link": bool(FORGOT.search(plain)),
        "tels": sorted({" ".join(t.split()) for t in pp.tels}),
        "placeholder_tels": sorted({m.group(0) for m in PLACEHOLDER_TEL.finditer(plain)}
                                   | {t for t in pp.tels if PLACEHOLDER_TEL.search(t)}),
        "lorem": bool(LOREM.search(plain)),
        "copyright_year": max(years) if years else None,
        "emails": sorted(e for e in emails if EMAIL_RE.fullmatch(e)),
    }


# ------------------------------------------------------------------ fetching

def fetch_page(url: str, tmpdir: Path) -> tuple[int, bytes, str]:
    """GET through tools/fetch_page.py. Returns (status, body, note); status 0 = not fetched."""
    fd, name = tempfile.mkstemp(dir=tmpdir, suffix=".body")
    os.close(fd)  # fetch_page.py reopens it; Windows refuses to delete an open file
    out = Path(name)
    try:
        proc = subprocess.run([sys.executable, str(FETCH), url, "--out", str(out)], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=90)
        m = re.search(r"HTTP (\d+) size=\d+", proc.stdout)
        if proc.returncode != 0 or not m:
            reason = "robots.txt does not allow it" if proc.returncode == 1 else "fetch failed"
            return 0, b"", reason
        return int(m.group(1)), out.read_bytes(), ""
    except subprocess.TimeoutExpired:
        return 0, b"", "timed out"
    finally:
        out.unlink(missing_ok=True)


def crawl_order(home: dict, base: str, extra: list[str], limit: int) -> list[str]:
    host = site_key(urlsplit(base).hostname)
    seen, picked = {normalise(base)}, []
    candidates = [urljoin(base, p) for p in extra] + [l for l in home["links"] if PRIORITY.search(l)] + home["links"]
    for link in candidates:
        p = urlsplit(link)
        if p.scheme not in ("http", "https") or site_key(p.hostname) != host or SKIP_EXT.search(p.path):
            continue
        n = normalise(link)
        if n in seen:
            continue
        seen.add(n)
        picked.append(n)
        if len(picked) >= limit:
            break
    return picked


def audit(domain: str, *, pages: int = 8, images: int = 12, extra_paths: list[str] | None = None,
          fetch=None, link_checks: int = 10) -> dict:
    domain = domain.strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0]
    tmp = Path(tempfile.mkdtemp(prefix="site_audit."))
    fetch = fetch or (lambda u: fetch_page(u, tmp))
    try:
        result = {"domain": domain, "audited_on": dt.date.today().isoformat(), "pages": [], "skipped": [],
                  "findings": [], "contacts": {}, "images_measured": []}
        base = f"https://{domain}/"
        status, body, note = fetch(base)
        if not status:
            result["skipped"].append({"url": base, "reason": note})
            return result
        home = analyse(base, status, body)
        result["pages"].append(home)
        extra = extra_paths if extra_paths is not None else COMMON_PATHS
        linked = {normalise(l) for l in home["links"]}
        for url in crawl_order(home, base, extra, pages - 1):
            st, b, why = fetch(url)
            if not st:
                result["skipped"].append({"url": url, "reason": why})
            elif st >= 400 and url not in linked:
                # a common path we tried ourselves: missing is normal, not a broken link
                result["skipped"].append({"url": url, "reason": f"HTTP {st} (path tried, not linked from the site)"})
            elif st >= 400:
                result["pages"].append({"url": url, "status": st})
            else:
                result["pages"].append(analyse(url, st, b))
        _measure_images(result, fetch, images)
        _check_links(result, fetch, link_checks)
        result["findings"] = findings(result)
        result["contacts"] = contacts(result)
        for p in result["pages"]:  # keep the report small: links were only needed for crawling
            p.pop("links", None)
        return result
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _measure_images(result: dict, fetch, limit: int) -> None:
    host = site_key(result["domain"])
    seen = set()
    for page in result["pages"]:
        for img in page.get("images", []):
            src = img["src"]
            if len(seen) >= limit or src in seen or site_key(urlsplit(src).hostname) != host:
                continue  # off-site CDNs are not fetched: their hosts were not chosen by the user
            seen.add(src)
            st, body, _ = fetch(src)
            if st and st < 400:
                result["images_measured"].append({"src": src, "page": page["url"], "bytes": len(body),
                                                  "declared_width": img.get("width", ""),
                                                  "format": Path(urlsplit(src).path).suffix.lower().lstrip(".")})


def _check_links(result: dict, fetch, limit: int) -> None:
    host = site_key(result["domain"])
    crawled = {normalise(p["url"]) for p in result["pages"]}
    checked, broken = 0, []
    for page in result["pages"]:
        for link in page.get("links", []):
            p = urlsplit(link)
            n = normalise(link)
            if (checked >= limit or n in crawled or p.scheme not in ("http", "https")
                    or site_key(p.hostname) != host or SKIP_EXT.search(p.path)):
                continue
            crawled.add(n)
            checked += 1
            st, _, _ = fetch(n)
            if st >= 400:
                broken.append({"url": n, "status": st, "linked_from": page["url"]})
    result["broken_links"], result["links_checked"] = broken, checked


# ------------------------------------------------------------------ findings

def _f(area, finding, url, detail=""):
    return {"area": area, "finding": finding, "evidence_url": url, "detail": detail}


def findings(r: dict) -> list[dict]:
    out, year = [], dt.date.today().year
    ok_pages = [p for p in r["pages"] if p.get("status", 0) < 400 and "html_bytes" in p]
    for p in r["pages"]:
        if p.get("status", 0) >= 400:
            out.append(_f("links", f"page linked from the home page returns HTTP {p['status']}", p["url"]))
    for p in ok_pages:
        u = p["url"]
        if p["h1_count"] == 0:
            out.append(_f("seo", "no <h1> heading", u))
        elif p["h1_count"] > 1:
            out.append(_f("seo", f"{p['h1_count']} <h1> headings", u, " | ".join(p["h1"])))
        if not p["title"]:
            out.append(_f("seo", "no <title>", u))
        if not p["meta_description"]:
            out.append(_f("seo", "no meta description", u))
        if not p["lang"]:
            out.append(_f("a11y", "no lang attribute on <html>", u))
        if not p["viewport"]:
            out.append(_f("mobile", "no viewport meta tag: the page may not scale on phones", u))
        if p["images_without_alt"]:
            out.append(_f("a11y", f"{p['images_without_alt']} image(s) without alt text", u))
        for t in p["placeholder_tels"]:
            out.append(_f("content", "phone number looks like a 555-01xx placeholder", u, t))
        if p["lorem"]:
            out.append(_f("content", "placeholder 'lorem ipsum' text", u))
        if p["copyright_year"] and p["copyright_year"] < year - 1:
            out.append(_f("content", f"copyright year {p['copyright_year']} looks out of date", u))
        for form in p["forms"]:
            if form["password"] and not p["forgot_link"]:
                out.append(_f("forms", "login form without a 'forgot password' option", u))
        if re.search(r"contact", u, re.I) and not p["tels"] and not any(f["fields"] for f in p["forms"]) and not p["emails"]:
            out.append(_f("forms", "contact page shows no form, phone or email", u))
    for img in r["images_measured"]:
        if img["bytes"] >= IMG_BIG:
            w = f", shown at width {img['declared_width']}" if img["declared_width"] else ""
            out.append(_f("performance", f"{img['format'] or 'image'} of {img['bytes'] / 1048576:.1f} MB{w}",
                          img["page"], img["src"]))
    weight: dict[str, int] = {}
    for p in ok_pages:
        weight[p["url"]] = p["html_bytes"]
    for img in r["images_measured"]:
        weight[img["page"]] = weight.get(img["page"], 0) + img["bytes"]
    for u, w in weight.items():
        if w >= PAGE_HEAVY:
            out.append(_f("performance", f"page loads at least {w / 1048576:.1f} MB (HTML + same-site images measured)", u))
    for b in r.get("broken_links", []):
        out.append(_f("links", f"internal link returns HTTP {b['status']}", b["linked_from"], b["url"]))
    return out


def contacts(r: dict) -> dict:
    host = site_key(r["domain"])
    emails, forms, linkedin = {}, [], set()
    for p in r["pages"]:
        for e in p.get("emails", []):
            local, _, dom = e.partition("@")
            emails.setdefault(e, {"email": e, "source_url": p["url"],
                                  "kind": "generic" if local in GENERIC_LOCAL else "personal",
                                  "on_company_domain": site_key(dom).endswith(host)})
        if any(f["fields"] and not f["password"] for f in p.get("forms", [])) and re.search(r"contact|demo|talk", p["url"], re.I):
            forms.append(p["url"])
        for l in p.get("links", []):
            if "linkedin.com/company/" in l:
                linkedin.add(l.split("?")[0])
    return {"emails": sorted(emails.values(), key=lambda e: (e["kind"], e["email"])),
            "contact_forms": forms, "linkedin": sorted(linkedin)}


def lighthouse(url: str) -> dict:
    """Scores from an already-installed Lighthouse; never installs anything."""
    npx = shutil.which("npx")
    if not npx:
        return {"skipped": "npx not found"}
    try:
        proc = subprocess.run([npx, "--no-install", "lighthouse", url, "--output=json", "--quiet",
                               "--chrome-flags=--headless=new",
                               "--only-categories=performance,accessibility,best-practices,seo"],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
        data = json.loads(proc.stdout)
    except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError):
        return {"skipped": "lighthouse is not installed or failed (npm i -g lighthouse to enable)"}
    cats = data.get("categories", {})
    audits = data.get("audits", {})
    pick = lambda k: (audits.get(k) or {}).get("displayValue", "")  # noqa: E731
    return {"url": url, "scores": {k: round((v.get("score") or 0) * 100) for k, v in cats.items()},
            "lcp": pick("largest-contentful-paint"), "total_bytes": pick("total-byte-weight"),
            "cls": pick("cumulative-layout-shift")}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    p.add_argument("domain")
    p.add_argument("--pages", type=int, default=8, help="pages to read, home included (max 20)")
    p.add_argument("--images", type=int, default=12, help="same-site images to measure (max 30)")
    p.add_argument("--links", type=int, default=10, help="internal links to check (max 25)")
    p.add_argument("--path", action="append", help="extra path to read, e.g. /portal (repeatable)")
    p.add_argument("--lighthouse", action="store_true")
    a = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,24}", a.domain.strip().lower().removeprefix("https://")
                        .removeprefix("http://").split("/")[0]):
        print("site_audit: give a domain like example.com", file=sys.stderr)
        return 2
    r = audit(a.domain, pages=min(a.pages, 20), images=min(a.images, 30), link_checks=min(a.links, 25),
              extra_paths=COMMON_PATHS + (a.path or []))
    if a.lighthouse and r["pages"]:
        r["lighthouse"] = lighthouse(r["pages"][0]["url"])
    out = RESEARCH / r["domain"] / f"audit-{r['audited_on']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(r, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"saved": str(out), "pages_read": len(r["pages"]), "skipped": r["skipped"],
                      "findings": r["findings"], "contacts": r["contacts"],
                      "lighthouse": r.get("lighthouse")}, indent=1, ensure_ascii=False))
    return 0 if r["pages"] else 1


if __name__ == "__main__":
    sys.exit(main())
