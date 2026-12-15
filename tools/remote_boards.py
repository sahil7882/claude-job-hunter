#!/usr/bin/env python3
"""Search remote-job boards through their public APIs and feeds.

One CLI, one subcommand pair per board, following the portal contract /scrape
uses (.claude/skills/job-scraper/SKILL.md): `search` prints
{"meta": {...}, "results": [...]} where every result carries at least id, title,
company, location, date (YYYY-MM-DD), url and description; errors go to stderr as
{"error", "code"} with exit 1.

  python tools/remote_boards.py <board> search [-q TEXT] [--jobage N] [--limit N]
                                              [--page N] [--strict-india]
                                              [--format json|table|plain]
  python tools/remote_boards.py <board> detail <url-or-id> [--format json|plain]

Boards: remotive, remoteok, himalayas, jobicy, hn-hiring, weworkremotely.

Every result also carries `india_ok`: true (open to candidates in India:
worldwide, APAC/Asia, or India named), false (an explicit restriction that
excludes India, e.g. "US only"), or null (unclear). By default false results are
dropped and null results are kept for the Remote Location Gate in
04-job-evaluation.md; --strict-india keeps only true.

Each board is fetched only from its own HTTPS host. Boards that publish one
whole feed (remotive, remoteok, weworkremotely) are cached under
job_scraper/cache/ and searched locally, so a /scrape run with many terms makes
one request per board (Remotive asks for only a few calls a day). Results link
back to the board's own job page and meta.attribution names the source, as the
boards' API terms ask.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "job_scraper" / "cache"
USER_AGENT = "claude-job-hunter/0.1 (personal job search)"
MAX_BYTES = 20 * 1024 * 1024
TIMEOUT = 30


class BoardError(Exception):
    def __init__(self, message: str, code: str = "BOARD_ERROR"):
        super().__init__(message)
        self.code = code


# --------------------------------------------------------------------------- text

class _TextExtractor(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_to_text(value: str | None) -> str:
    """Plain text from an HTML fragment: tags dropped, entities decoded, blank runs collapsed."""
    if not value:
        return ""
    parser = _TextExtractor()
    parser.feed(value)
    parser.close()
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


# ------------------------------------------------------------------ india check

_POSITIVE = re.compile(
    r"\b(worldwide|world\s*wide|anywhere|global(ly)?|international|india|indian|apac|asia|asia[\s-]?pacific|south\s+asia)\b",
    re.I,
)
_RESTRICTION = re.compile(
    r"\b(us|u\.s\.|usa|united\s+states|america[s]?|north\s+america|latam|latin\s+america|canada|mexico|brazil|"
    r"uk|u\.k\.|united\s+kingdom|britain|ireland|europe|european|eu|eea|emea|germany|france|spain|portugal|"
    r"netherlands|poland|italy|nordics?|sweden|norway|denmark|finland|switzerland|austria|belgium|"
    r"australia|new\s+zealand|philippines|japan|singapore|africa|nigeria|kenya|south\s+africa|israel|"
    r"hong\s+kong|malaysia|indonesia|vietnam|thailand|china|korea|south\s+korea|taiwan|pakistan|bangladesh|"
    r"sri\s+lanka|nepal|uae|united\s+arab\s+emirates|dubai|saudi(\s+arabia)?|qatar|egypt|turkey|t[uü]rkiye|"
    r"ukraine|romania|bulgaria|czechia|czech\s+republic|hungary|greece|estonia|latvia|lithuania|serbia|croatia|"
    r"argentina|colombia|chile|peru|uruguay|costa\s+rica|"
    r"[a-z]{2,}\s+only)\b",
    re.I,
)


def india_ok_from_text(location: str | None) -> bool | None:
    """True when the location text opens the job to India, False when it names only
    other places, None when it says nothing decisive (e.g. a bare "Remote")."""
    if not location or not location.strip():
        return None
    if _POSITIVE.search(location):
        return True
    if _RESTRICTION.search(location):
        return False
    return None


def india_ok_from_list(countries: list | None) -> bool:
    """Himalayas-style restriction list: empty means no restriction."""
    if not countries:
        return True
    return any(str(c).strip().lower() == "india" for c in countries)


# ------------------------------------------------------------------- network

def fetch(url: str, allowed_host: str) -> bytes:
    """GET one URL on the board's own host over HTTPS; refuse anything else."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not (host == allowed_host or host.endswith("." + allowed_host)):
        raise BoardError(f"refusing to fetch {url!r}: not https://{allowed_host}", "HOST_REFUSED")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json, application/rss+xml, */*"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            final = urllib.parse.urlsplit(resp.geturl())
            fhost = (final.hostname or "").lower()
            if final.scheme != "https" or not (fhost == allowed_host or fhost.endswith("." + allowed_host)):
                raise BoardError(f"redirected off {allowed_host} to {resp.geturl()!r}", "HOST_REFUSED")
            body = resp.read(MAX_BYTES + 1)
    except BoardError:
        raise
    except urllib.error.HTTPError as exc:
        code = "RATE_LIMITED" if exc.code == 429 else "HTTP_ERROR"
        raise BoardError(f"{url}: HTTP {exc.code}", code) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise BoardError(f"{url}: {exc}", "NETWORK_ERROR") from None
    if len(body) > MAX_BYTES:
        raise BoardError(f"{url}: response over {MAX_BYTES} bytes", "TOO_LARGE")
    return body


def fetch_cached(url: str, allowed_host: str, ttl_seconds: int, cache_dir: Path | None = None) -> bytes:
    cache_dir = CACHE_DIR if cache_dir is None else cache_dir
    key = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
    path = cache_dir / f"{key}.bin"
    if path.is_file() and time.time() - path.stat().st_mtime < ttl_seconds:
        return path.read_bytes()
    body = fetch(url, allowed_host)
    cache_dir.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(body)
    tmp.replace(path)
    return body


def load_json(body: bytes, url: str):
    try:
        return json.loads(body.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        raise BoardError(f"{url}: response is not JSON", "BAD_RESPONSE") from None


# ------------------------------------------------------------------- helpers

def iso_date(value) -> str | None:
    """YYYY-MM-DD from an ISO string, an epoch (s) or an RFC 822 date; None if unparseable."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return dt.datetime.fromtimestamp(float(value), dt.timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    m = re.match(r"(\d{4}-\d{2}-\d{2})", text)
    if m:
        return m.group(1)
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(text).date().isoformat()
    except (TypeError, ValueError, IndexError):
        return None


def make_result(*, id, title, company, location, date, url, description, india_ok, **extra) -> dict:
    result = {
        "id": None if id is None else str(id),
        "title": (title or "").strip() or None,
        "company": (company or "").strip() or None,
        "location": (location or "").strip() or None,
        "date": date,
        "url": url or None,
        "description": description or None,
        "india_ok": india_ok,
    }
    result.update(extra)
    return result


def matches_query(result: dict, query: str | None, fields=("title", "company", "description", "tags")) -> bool:
    """Every whitespace-separated word of the query appears somewhere in the fields (case-insensitive)."""
    if not query:
        return True
    hay = " ".join(
        " ".join(result.get(f) or []) if isinstance(result.get(f), list) else str(result.get(f) or "")
        for f in fields
    ).lower()
    return all(word in hay for word in query.lower().split())


# -------------------------------------------------------------------- boards

class Board:
    name = ""
    host = ""
    attribution = ""
    web_hosts: tuple[str, ...] = ()

    def search(self, query, page, limit) -> list[dict]:
        raise NotImplementedError

    def detail(self, ref: str) -> dict:
        """Default: find the job in the full search feed by id or URL."""
        ref = ref.strip()
        for result in self.search(None, 1, None):
            if ref in (result["id"], result["url"]) or (result["url"] and result["url"].rstrip("/") == ref.rstrip("/")):
                return result
        raise BoardError(f"{ref!r} not found in the {self.name} feed (it may have expired)", "NOT_FOUND")


class Remotive(Board):
    name, host = "remotive", "remotive.com"
    web_hosts = ("remotive.com",)
    attribution = "Job data from Remotive (remotive.com); each url links to the original posting on Remotive."
    FEED = "https://remotive.com/api/remote-jobs"

    def search(self, query, page, limit):
        data = load_json(fetch_cached(self.FEED, self.host, 6 * 3600), self.FEED)
        out = []
        for job in data.get("jobs", []):
            loc = job.get("candidate_required_location")
            r = make_result(
                id=job.get("id"), title=job.get("title"), company=job.get("company_name"),
                location=f"Remote ({loc})" if loc else "Remote", date=iso_date(job.get("publication_date")),
                url=job.get("url"), description=html_to_text(job.get("description")),
                india_ok=india_ok_from_text(loc), tags=job.get("tags") or [],
                job_type=job.get("job_type") or None, salary=job.get("salary") or None,
            )
            if matches_query(r, query):
                out.append(r)
        return out


class RemoteOK(Board):
    name, host = "remoteok", "remoteok.com"
    web_hosts = ("remoteok.com", "remoteok.io")
    attribution = "Job data from Remote OK (remoteok.com); each url links back to the posting on Remote OK."
    FEED = "https://remoteok.com/api"

    def search(self, query, page, limit):
        data = load_json(fetch_cached(self.FEED, self.host, 3600), self.FEED)
        out = []
        for job in data if isinstance(data, list) else []:
            if not isinstance(job, dict) or "position" not in job:
                continue  # the first element is the API's legal notice
            loc = job.get("location")
            smin, smax = job.get("salary_min") or 0, job.get("salary_max") or 0
            r = make_result(
                id=job.get("id"), title=job.get("position"), company=job.get("company"),
                location=f"Remote ({loc})" if loc else "Remote", date=iso_date(job.get("date") or job.get("epoch")),
                url=job.get("url"), description=html_to_text(job.get("description")),
                india_ok=india_ok_from_text(loc), tags=job.get("tags") or [],
                salary=f"{smin}-{smax} USD/year" if smin or smax else None,
            )
            if matches_query(r, query):
                out.append(r)
        return out


class Himalayas(Board):
    name, host = "himalayas", "himalayas.app"
    web_hosts = ("himalayas.app",)
    attribution = "Job data from Himalayas (himalayas.app); apply through each job's Himalayas link."
    SEARCH = "https://himalayas.app/jobs/api/search"

    def search(self, query, page, limit):
        params = {"country": "India", "page": str(page)}
        if query:
            params["q"] = query
        url = f"{self.SEARCH}?{urllib.parse.urlencode(params)}"
        data = load_json(fetch(url, self.host), url)
        out = []
        for job in data.get("jobs", []):
            restrictions = job.get("locationRestrictions") or []
            loc = "Remote (worldwide)" if not restrictions else "Remote (" + ", ".join(restrictions[:8]) + (", ..." if len(restrictions) > 8 else "") + ")"
            lo, hi, cur = job.get("minSalary"), job.get("maxSalary"), job.get("currency")
            out.append(make_result(
                id=job.get("guid"), title=job.get("title"), company=job.get("companyName"),
                location=loc, date=iso_date(job.get("pubDate")), url=job.get("applicationLink") or job.get("guid"),
                description=html_to_text(job.get("description")) or job.get("excerpt"),
                india_ok=india_ok_from_list(restrictions), tags=job.get("categories") or [],
                job_type=job.get("employmentType") or None, timezones=job.get("timezoneRestrictions") or [],
                salary=f"{lo}-{hi} {cur or ''} {job.get('salaryPeriod') or ''}".strip() if lo or hi else None,
            ))
        return out

    def detail(self, ref):
        # The API has no lookup by id; search the title words from the URL slug, then match.
        slug = urllib.parse.urlsplit(ref).path.rstrip("/").rsplit("/", 1)[-1]
        words = re.sub(r"[^a-z0-9]+", " ", slug.lower()).strip()
        for page in (1, 2, 3):
            for r in self.search(words or None, page, None):
                if r["url"] and r["url"].rstrip("/") == ref.rstrip("/") or r["id"] == ref:
                    return r
        raise BoardError(f"{ref!r} not found on Himalayas (it may have expired)", "NOT_FOUND")


class Jobicy(Board):
    name, host = "jobicy", "jobicy.com"
    web_hosts = ("jobicy.com",)
    attribution = "Job data from Jobicy (jobicy.com); apply through each job's Jobicy url."
    API = "https://jobicy.com/api/v2/remote-jobs"
    GEOS = ("anywhere", "apac")

    def search(self, query, page, limit):
        out, seen = [], set()
        for geo in self.GEOS:
            params = {"count": "50", "geo": geo}
            if query:
                params["tag"] = query
            url = f"{self.API}?{urllib.parse.urlencode(params)}"
            data = load_json(fetch_cached(url, self.host, 1800), url)
            for job in data.get("jobs") or []:
                if job.get("id") in seen:
                    continue
                seen.add(job.get("id"))
                geo_text = job.get("jobGeo")
                out.append(make_result(
                    id=job.get("id"), title=html.unescape(job.get("jobTitle") or ""), company=job.get("companyName"),
                    location=f"Remote ({geo_text})" if geo_text else "Remote", date=iso_date(job.get("pubDate")),
                    url=job.get("url"), description=html_to_text(job.get("jobDescription")) or job.get("jobExcerpt"),
                    # the geo query param does not imply India (apac also returns e.g. "Japan, UK"),
                    # so judge each job by its own location text
                    india_ok=india_ok_from_text(geo_text),
                    tags=job.get("jobIndustry") or [], job_type=", ".join(job.get("jobType") or []) or None,
                ))
        return out


class HNHiring(Board):
    name, host = "hn-hiring", "hn.algolia.com"
    web_hosts = ("news.ycombinator.com",)
    attribution = "Job posts from the monthly Hacker News 'Ask HN: Who is hiring?' thread (via the HN Algolia API)."
    API = "https://hn.algolia.com/api/v1"

    def latest_thread(self) -> tuple[str, str]:
        url = f"{self.API}/search_by_date?tags=story,author_whoishiring&hitsPerPage=10"
        data = load_json(fetch_cached(url, self.host, 6 * 3600), url)
        for hit in data.get("hits", []):
            if (hit.get("title") or "").lower().startswith("ask hn: who is hiring?"):
                return str(hit["objectID"]), hit["title"]
        raise BoardError("no 'Who is hiring?' thread found", "NOT_FOUND")

    @staticmethod
    def parse_comment(hit: dict, thread_title: str) -> dict | None:
        text = html_to_text(hit.get("comment_text"))
        if not text:
            return None
        first = text.split("\n", 1)[0].strip()
        segments = [s.strip() for s in first.split("|") if s.strip()]
        if len(segments) < 2:
            return None  # not a job post (a reply, a question, a meta comment)
        company = segments[0]
        loc_segs = [s for s in segments if re.search(r"\b(remote|onsite|on-site|hybrid)\b", s, re.I)]
        location = "; ".join(loc_segs) or None
        role = next((s for s in segments[1:] if s not in loc_segs and not re.search(r"https?://|\$|€|£|\bfull[- ]?time\b|\bpart[- ]?time\b|\bcontract", s, re.I)), segments[1])
        if loc_segs and not any(re.search(r"\bremote\b", s, re.I) for s in loc_segs):
            india = False  # onsite or hybrid only
        else:
            india = india_ok_from_text(" ".join(re.sub(r"\bremote\b", "", s, flags=re.I) for s in loc_segs)) if loc_segs else None
        oid = str(hit.get("objectID"))
        return make_result(
            id=oid, title=role, company=company, location=location, date=iso_date(hit.get("created_at")),
            url=f"https://news.ycombinator.com/item?id={oid}", description=text, india_ok=india,
            thread=thread_title, headline=first,
        )

    def search(self, query, page, limit):
        story_id, title = self.latest_thread()
        params = {"tags": f"comment,story_{story_id}", "hitsPerPage": "100", "page": str(max(page, 1) - 1)}
        if query:
            params["query"] = query
        url = f"{self.API}/search?{urllib.parse.urlencode(params)}"
        data = load_json(fetch(url, self.host), url)
        out = []
        for hit in data.get("hits", []):
            if str(hit.get("parent_id")) != story_id:
                continue  # replies to job posts, not job posts
            r = self.parse_comment(hit, title)
            if r:
                out.append(r)
        return out

    def detail(self, ref):
        m = re.search(r"(\d{5,})", ref)
        if not m:
            raise BoardError(f"{ref!r} is not an HN item id or URL", "BAD_ARG")
        url = f"{self.API}/items/{m.group(1)}"
        item = load_json(fetch(url, self.host), url)
        hit = {"objectID": item.get("id"), "comment_text": item.get("text"), "created_at": item.get("created_at")}
        r = self.parse_comment(hit, "Ask HN: Who is hiring?")
        if not r:
            raise BoardError(f"item {m.group(1)} is not a job post", "NOT_FOUND")
        return r


class WeWorkRemotely(Board):
    name, host = "weworkremotely", "weworkremotely.com"
    web_hosts = ("weworkremotely.com",)
    attribution = "Job data from We Work Remotely (weworkremotely.com); each url links back to the posting on We Work Remotely."
    FEED = "https://weworkremotely.com/remote-jobs.rss"

    def search(self, query, page, limit):
        body = fetch_cached(self.FEED, self.host, 3600)
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            raise BoardError(f"{self.FEED}: invalid RSS", "BAD_RESPONSE") from None
        out = []
        for item in root.iter("item"):
            get = lambda tag: (item.findtext(tag) or "").strip()  # noqa: E731
            raw_title = get("title")
            company, _, role = raw_title.partition(": ")
            region = get("region")
            r = make_result(
                id=get("guid") or get("link"), title=role or raw_title, company=company if role else None,
                location=f"Remote ({region})" if region else "Remote", date=iso_date(get("pubDate")),
                url=get("link"), description=html_to_text(get("description")),
                india_ok=india_ok_from_text(region), tags=[get("category")] if get("category") else [],
                job_type=get("type") or None,
            )
            if matches_query(r, query):
                out.append(r)
        return out


BOARDS: dict[str, type[Board]] = {b.name: b for b in (Remotive, RemoteOK, Himalayas, Jobicy, HNHiring, WeWorkRemotely)}


# ---------------------------------------------------------------------- CLI

def filter_results(results, *, jobage, strict_india, today=None):
    today = today or dt.date.today()
    cutoff = (today - dt.timedelta(days=jobage)).isoformat() if jobage else None
    kept = []
    for r in results:
        if strict_india and r["india_ok"] is not True:
            continue
        if not strict_india and r["india_ok"] is False:
            continue
        if cutoff and r["date"] and r["date"] < cutoff:
            continue
        kept.append(r)
    kept.sort(key=lambda r: r["date"] or "", reverse=True)
    return kept


def render(payload: dict, fmt: str) -> str:
    if fmt == "json":
        return json.dumps(payload, ensure_ascii=False, indent=2)
    rows = payload["results"]
    if fmt == "table":
        head = f"{'DATE':10}  {'INDIA':5}  {'COMPANY':24}  {'TITLE':40}  LOCATION"
        lines = [head, "-" * len(head)]
        for r in rows:
            india = {True: "yes", False: "no", None: "?"}[r["india_ok"]]
            lines.append(f"{(r['date'] or '-'):10}  {india:5}  {(r['company'] or '-')[:24]:24}  {(r['title'] or '-')[:40]:40}  {(r['location'] or '-')[:40]}")
            lines.append(f"{'':10}  {'':5}  {r['url'] or ''}")
        lines.append(f"\n{payload['meta']['attribution']}")
        return "\n".join(lines)
    blocks = []
    for r in rows:
        blocks.append("\n".join([
            f"Title: {r['title']}", f"Company: {r['company']}", f"Location: {r['location']}",
            f"Date: {r['date']}", f"India eligible: {r['india_ok']}", f"URL: {r['url']}", "", r["description"] or "",
        ]))
    return ("\n\n" + "=" * 60 + "\n\n").join(blocks) + f"\n\n{payload['meta']['attribution']}"


def error(message: str, code: str) -> int:
    print(json.dumps({"error": message, "code": code}), file=sys.stderr)
    return 1


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="Search remote-job boards (public APIs/feeds).")
    parser.add_argument("board", choices=sorted(BOARDS))
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("-q", "--query", default=None, help="keywords; every word must appear (title, company, tags, description)")
    s.add_argument("--jobage", type=int, default=None, help="only postings from the last N days")
    s.add_argument("--limit", "-n", type=int, default=20)
    s.add_argument("--page", type=int, default=1, help="server page (himalayas, hn-hiring); 1-based")
    s.add_argument("--strict-india", action="store_true", help="keep only results whose location explicitly opens them to India")
    s.add_argument("--format", choices=("json", "table", "plain"), default="json")
    d = sub.add_parser("detail")
    d.add_argument("ref", help="job URL or id")
    d.add_argument("--format", choices=("json", "plain"), default="json")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        if exc.code not in (0, None):
            return error("bad arguments (see --help)", "BAD_ARG")
        return 0

    board = BOARDS[args.board]()
    try:
        if args.cmd == "search":
            if args.limit < 1 or args.page < 1 or (args.jobage is not None and args.jobage < 1):
                return error("--limit, --page and --jobage must be positive", "BAD_ARG")
            found = board.search(args.query, args.page, args.limit)
            kept = filter_results(found, jobage=args.jobage, strict_india=args.strict_india)
            payload = {
                "meta": {"board": board.name, "count": min(len(kept), args.limit), "total": len(kept),
                         "page": args.page, "dropped_not_india": sum(1 for r in found if r["india_ok"] is False),
                         "attribution": board.attribution},
                "results": kept[: args.limit],
            }
        else:
            payload = {"meta": {"board": board.name, "attribution": board.attribution}, "results": [board.detail(args.ref)]}
    except BoardError as exc:
        return error(str(exc), exc.code)
    print(render(payload, args.format))
    return 0


if __name__ == "__main__":
    sys.exit(main())
