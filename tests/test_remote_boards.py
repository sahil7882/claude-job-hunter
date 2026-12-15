"""tools/remote_boards.py: parsing, India eligibility, filtering, host pinning, CLI contract.

Offline: `fetch` is replaced by a fake that serves synthetic fixtures keyed by URL
prefix, and the cache goes to a temp dir.
"""
import contextlib
import datetime as dt
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

import remote_boards as rb  # noqa: E402

CONTRACT = {"id", "title", "company", "location", "date", "url", "description", "india_ok"}

FIXTURES = {
    "https://remotive.com/api/remote-jobs": {
        "0-legal-notice": "link back",
        "jobs": [
            {"id": 1, "url": "https://remotive.com/remote-jobs/devops/a-1", "title": "DevOps Engineer",
             "company_name": "Acme", "tags": ["aws", "terraform"], "job_type": "full_time",
             "publication_date": "2026-12-08T10:00:00", "candidate_required_location": "Worldwide",
             "salary": "", "description": "<p>Run <b>Kubernetes</b> &amp; Terraform</p>"},
            {"id": 2, "url": "https://remotive.com/remote-jobs/devops/b-2", "title": "SRE",
             "company_name": "USCo", "tags": [], "publication_date": "2026-12-07T10:00:00",
             "candidate_required_location": "USA Only", "description": "<p>SRE work</p>"},
            {"id": 3, "url": "https://remotive.com/remote-jobs/design/c-3", "title": "Designer",
             "company_name": "Pretty", "tags": [], "publication_date": "2026-12-07T10:00:00",
             "candidate_required_location": "", "description": "<p>Figma</p>"},
        ],
    },
    "https://remoteok.com/api": [
        {"legal": "API Terms of Service: link back"},
        {"id": "11", "position": "Platform Engineer", "company": "Okay", "tags": ["devops"],
         "date": "2026-12-09T05:00:00+00:00", "location": "Asia", "url": "https://remoteOK.com/remote-jobs/x-11",
         "description": "<div>Platform</div>", "salary_min": 50000, "salary_max": 70000},
        {"id": "12", "position": "DevOps", "company": "Nope", "tags": ["devops"],
         "date": "2026-12-09T05:00:00+00:00", "location": "US Only", "url": "https://remoteOK.com/remote-jobs/x-12",
         "description": "<div>US</div>", "salary_min": 0, "salary_max": 0},
    ],
    "https://himalayas.app/jobs/api/search": {
        "jobs": [
            {"title": "Cloud Engineer", "companyName": "Hima", "guid": "https://himalayas.app/companies/hima/jobs/cloud-engineer",
             "applicationLink": "https://himalayas.app/companies/hima/jobs/cloud-engineer?utm_source=api",
             "locationRestrictions": [], "timezoneRestrictions": [5.5], "categories": ["DevOps"],
             "employmentType": "Full Time", "pubDate": 1796878573, "description": "<p>Cloud</p>",
             "minSalary": None, "maxSalary": None, "currency": None},
            {"title": "SRE", "companyName": "Hima2", "guid": "https://himalayas.app/companies/hima2/jobs/sre",
             "applicationLink": "https://himalayas.app/companies/hima2/jobs/sre",
             "locationRestrictions": ["India", "Philippines"], "pubDate": 1796878573, "description": "x",
             "minSalary": 1000, "maxSalary": 2000, "currency": "USD", "salaryPeriod": "monthly"},
        ]
    },
    "https://jobicy.com/api/v2/remote-jobs": {
        "jobs": [
            {"id": 21, "url": "https://jobicy.com/jobs/21-sre", "jobTitle": "SRE &amp; Ops", "companyName": "Jo",
             "jobGeo": "APAC,  EMEA", "pubDate": "2026-12-07T00:00:00+00:00", "jobDescription": "<p>Ops</p>",
             "jobType": ["full-time"], "jobIndustry": ["DevOps"]},
            {"id": 22, "url": "https://jobicy.com/jobs/22-qa", "jobTitle": "QA", "companyName": "Jo2",
             "jobGeo": "Hong Kong,  Malaysia", "pubDate": "2026-12-07T00:00:00+00:00", "jobDescription": "<p>QA</p>"},
        ]
    },
    "https://hn.algolia.com/api/v1/search_by_date": {
        "hits": [
            {"title": "Ask HN: Who wants to be hired? (December 2026)", "objectID": "900"},
            {"title": "Ask HN: Who is hiring? (December 2026)", "objectID": "901"},
        ]
    },
    "https://hn.algolia.com/api/v1/search": {
        "hits": [
            {"objectID": "1001", "parent_id": 901, "created_at": "2026-12-02T10:00:00Z",
             "comment_text": "Widgets Inc | Senior DevOps Engineer | REMOTE (Worldwide) | Full-time<p>We build widgets."},
            {"objectID": "1002", "parent_id": 901, "created_at": "2026-12-02T11:00:00Z",
             "comment_text": "Gadget Co | Backend Engineer | ONSITE San Francisco<p>Come to SF."},
            {"objectID": "1003", "parent_id": 1001, "created_at": "2026-12-02T12:00:00Z",
             "comment_text": "Emailed you | thanks"},
            {"objectID": "1004", "parent_id": 901, "created_at": "2026-12-02T13:00:00Z",
             "comment_text": "Is anyone hiring juniors?"},
            {"objectID": "1005", "parent_id": 901, "created_at": "2026-12-02T14:00:00Z",
             "comment_text": "Quiet Co | Platform Engineer | Remote | Contract"},
        ]
    },
    "https://weworkremotely.com/remote-jobs.rss": (
        "<?xml version='1.0'?><rss><channel>"
        "<item><title>Knack: Cloud Engineer</title><region>Anywhere in the World</region>"
        "<category>DevOps and Sysadmin</category><type>Full-Time</type>"
        "<description>&lt;p&gt;Cloud work&lt;/p&gt;</description>"
        "<pubDate>Tue, 09 Dec 2026 10:00:00 +0000</pubDate>"
        "<guid>https://weworkremotely.com/remote-jobs/knack-cloud-engineer</guid>"
        "<link>https://weworkremotely.com/remote-jobs/knack-cloud-engineer</link></item>"
        "<item><title>USOnly: DevOps</title><region>USA Only</region>"
        "<pubDate>Tue, 09 Dec 2026 10:00:00 +0000</pubDate>"
        "<link>https://weworkremotely.com/remote-jobs/usonly-devops</link></item>"
        "</channel></rss>"
    ),
}


def fake_fetch(url, allowed_host):
    for prefix, payload in sorted(FIXTURES.items(), key=lambda kv: -len(kv[0])):
        if url == prefix or url.startswith(prefix + "?") or url.startswith(prefix + "/"):
            return payload.encode("utf-8") if isinstance(payload, str) else json.dumps(payload).encode("utf-8")
    raise AssertionError(f"unexpected URL {url}")


class Offline(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.patches = [mock.patch.object(rb, "fetch", side_effect=fake_fetch), mock.patch.object(rb, "CACHE_DIR", self.tmp)]
        self.fetch = self.patches[0].start()
        self.patches[1].start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rb.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class TextHelpers(unittest.TestCase):
    def test_html_to_text(self):
        self.assertEqual(rb.html_to_text("<p>Run <b>K8s</b> &amp; TF</p><script>x()</script>"), "Run K8s & TF")
        self.assertEqual(rb.html_to_text(None), "")

    def test_india_ok_from_text(self):
        cases = {
            "Worldwide": True, "Anywhere in the World": True, "APAC, EMEA": True, "India": True,
            "Asia": True, "REMOTE (India/Japan)": True,
            "USA Only": False, "US Only": False, "Europe": False, "LATAM, Europe": False,
            "Hong Kong,  Malaysia": False, "Canada": False, "UK or Ireland": False,
            "": None, None: None, "Remote": None, "Flexible": None,
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertIs(rb.india_ok_from_text(text), want)

    def test_india_ok_from_list(self):
        self.assertIs(rb.india_ok_from_list([]), True)
        self.assertIs(rb.india_ok_from_list(None), True)
        self.assertIs(rb.india_ok_from_list(["Egypt", "india"]), True)
        self.assertIs(rb.india_ok_from_list(["United States"]), False)

    def test_iso_date(self):
        self.assertEqual(rb.iso_date("2026-12-08T10:00:00"), "2026-12-08")
        self.assertEqual(rb.iso_date(1796878573), "2026-12-10")
        self.assertEqual(rb.iso_date("Tue, 09 Dec 2026 10:00:00 +0000"), "2026-12-09")
        self.assertIsNone(rb.iso_date("soon"))
        self.assertIsNone(rb.iso_date(None))
        self.assertIsNone(rb.iso_date(True))


class HostPinning(unittest.TestCase):
    def test_refuses_other_host_and_http(self):
        for url in ["https://evil.example/api", "http://remotive.com/api/remote-jobs",
                    "https://remotive.com.evil.example/x", "https://evilremotive.com/x"]:
            with self.subTest(url=url), self.assertRaises(rb.BoardError) as ctx:
                rb.fetch(url, "remotive.com")
            self.assertEqual(ctx.exception.code, "HOST_REFUSED")


class Boards(Offline):
    def test_every_board_emits_contract_fields(self):
        for name, cls in rb.BOARDS.items():
            with self.subTest(board=name):
                results = cls().search(None, 1, None)
                self.assertTrue(results)
                for r in results:
                    self.assertLessEqual(CONTRACT, set(r))
                    self.assertTrue(r["title"] and r["url"])

    def test_remotive_query_and_text(self):
        res = rb.Remotive().search("kubernetes", 1, None)
        self.assertEqual([r["id"] for r in res], ["1"])
        self.assertEqual(res[0]["description"], "Run Kubernetes & Terraform")
        self.assertIs(res[0]["india_ok"], True)

    def test_feed_is_cached(self):
        rb.Remotive().search("a", 1, None)
        rb.Remotive().search("b", 1, None)
        self.assertEqual(self.fetch.call_count, 1)

    def test_remoteok_skips_legal_notice(self):
        res = rb.RemoteOK().search(None, 1, None)
        self.assertEqual([r["company"] for r in res], ["Okay", "Nope"])
        self.assertEqual(res[0]["salary"], "50000-70000 USD/year")
        self.assertIsNone(res[1]["salary"])

    def test_himalayas_requests_india_and_reads_restrictions(self):
        res = rb.Himalayas().search("cloud", 2, None)
        url = self.fetch.call_args[0][0]
        self.assertIn("country=India", url)
        self.assertIn("page=2", url)
        self.assertEqual(res[0]["location"], "Remote (worldwide)")
        self.assertTrue(all(r["india_ok"] for r in res))

    def test_jobicy_judges_each_job_by_its_own_geo(self):
        res = rb.Jobicy().search("devops", 1, None)
        by_id = {r["id"]: r for r in res}
        self.assertEqual(set(by_id), {"21", "22"})  # deduplicated across the two geo calls
        self.assertIs(by_id["21"]["india_ok"], True)
        self.assertIs(by_id["22"]["india_ok"], False)
        self.assertEqual(by_id["21"]["title"], "SRE & Ops")

    def test_hn_parses_top_level_posts_only(self):
        res = rb.HNHiring().search(None, 1, None)
        by_id = {r["id"]: r for r in res}
        self.assertEqual(set(by_id), {"1001", "1002", "1005"})  # reply 1003 and question 1004 skipped
        self.assertEqual(by_id["1001"]["company"], "Widgets Inc")
        self.assertEqual(by_id["1001"]["title"], "Senior DevOps Engineer")
        self.assertIs(by_id["1001"]["india_ok"], True)
        self.assertIs(by_id["1002"]["india_ok"], False)  # onsite
        self.assertIsNone(by_id["1005"]["india_ok"])  # bare Remote
        self.assertEqual(by_id["1001"]["url"], "https://news.ycombinator.com/item?id=1001")

    def test_wwr_splits_company_and_role(self):
        res = rb.WeWorkRemotely().search(None, 1, None)
        self.assertEqual((res[0]["company"], res[0]["title"]), ("Knack", "Cloud Engineer"))
        self.assertIs(res[0]["india_ok"], True)
        self.assertIs(res[1]["india_ok"], False)

    def test_detail_by_url_from_feed(self):
        r = rb.Remotive().detail("https://remotive.com/remote-jobs/devops/a-1")
        self.assertEqual(r["id"], "1")
        with self.assertRaises(rb.BoardError):
            rb.Remotive().detail("https://remotive.com/remote-jobs/gone-99")


class Filtering(unittest.TestCase):
    def results(self):
        mk = lambda i, ok, d: rb.make_result(id=i, title="t", company="c", location="l", date=d,  # noqa: E731
                                            url=f"u{i}", description="", india_ok=ok)
        return [mk(1, True, "2026-12-09"), mk(2, False, "2026-12-09"), mk(3, None, "2026-12-01"), mk(4, True, "2026-10-01")]

    def test_default_drops_only_explicit_exclusions(self):
        kept = rb.filter_results(self.results(), jobage=None, strict_india=False)
        self.assertEqual([r["id"] for r in kept], ["1", "3", "4"])

    def test_strict_keeps_only_true(self):
        kept = rb.filter_results(self.results(), jobage=None, strict_india=True)
        self.assertEqual([r["id"] for r in kept], ["1", "4"])

    def test_jobage(self):
        kept = rb.filter_results(self.results(), jobage=14, strict_india=False, today=dt.date(2026, 12, 10))
        self.assertEqual([r["id"] for r in kept], ["1", "3"])


class Cli(Offline):
    def test_search_json_contract(self):
        code, out, _ = self.run_cli("remotive", "search", "--format", "json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["meta"]["board"], "remotive")
        self.assertIn("Remotive", payload["meta"]["attribution"])
        self.assertEqual(payload["meta"]["dropped_not_india"], 1)
        self.assertEqual([r["id"] for r in payload["results"]], ["1", "3"])

    def test_limit(self):
        _, out, _ = self.run_cli("remotive", "search", "--limit", "1")
        payload = json.loads(out)
        self.assertEqual((payload["meta"]["count"], payload["meta"]["total"], len(payload["results"])), (1, 2, 1))

    def test_table_and_plain_render(self):
        for fmt in ("table", "plain"):
            with self.subTest(fmt=fmt):
                code, out, _ = self.run_cli("weworkremotely", "search", "--format", fmt)
                self.assertEqual(code, 0)
                self.assertIn("Knack", out)
                self.assertIn("We Work Remotely", out)

    def test_board_error_is_json_on_stderr(self):
        with mock.patch.object(rb, "fetch", side_effect=rb.BoardError("boom", "HTTP_ERROR")):
            code, out, err = self.run_cli("himalayas", "search")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertEqual(json.loads(err), {"error": "boom", "code": "HTTP_ERROR"})

    def test_bad_args(self):
        for argv in (["nosuchboard", "search"], ["remotive", "search", "--limit", "0"], ["remotive", "search", "--bogus"]):
            with self.subTest(argv=argv):
                code, _, err = self.run_cli(*argv)
                self.assertEqual(code, 1)
                self.assertEqual(json.loads(err.strip().splitlines()[-1])["code"], "BAD_ARG")


if __name__ == "__main__":
    unittest.main()
