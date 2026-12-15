"""tools/posting_checks.py and its wiring into scrape_state: wrong-company copies and
India-headquarters hints (scraper bugs from the 2026-12-11 test run). Synthetic text only."""
import argparse
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import posting_checks as pc  # noqa: E402
import scrape_state  # noqa: E402

# A synthetic posting long enough to fingerprint; it names its real employer twice.
PUBLISHER_TEXT = (
    "About the role. Gadget Weekly, part of Northwind Media, is hiring a QA Engineer to own release quality "
    "for our publishing platform. You will design and run manual and automated test plans for web and "
    "mobile, maintain Selenium suites in Java or Python, triage defects with engineering, and make the "
    "go or no-go call on every release. You will work with editors and product managers across time "
    "zones and help us adopt AI-assisted testing workflows. Requirements: three or more years of QA "
    "experience, strong knowledge of test design, experience with BrowserStack and cross-browser "
    "testing, familiarity with a CMS such as WordPress, clear written communication. This is a fully "
    "remote position. Northwind Media is an equal opportunity employer."
)
OTHER_TEXT = (
    "Northwind Analytics builds data pipelines for retailers. We are looking for a backend engineer to "
    "design ingestion services in Go, run Postgres at scale, and own the reliability of nightly batch "
    "jobs. You will pair with data scientists, write clear design documents, review code, and take part "
    "in an on-call rotation shared across the team. We value small pull requests, good tests and kind "
    "code review. Benefits include learning budget, flexible hours and a home office stipend."
)
EXTRA = {"first_seen": "2026-12-11", "posted_date": None, "deadline": None, "fit": "medium",
         "status": "new", "portal": "freehire-search", "source": "cli"}


def job(company, url, text, title="QA Engineer"):
    return {"title": title, "company": company, "url": url, "description": text, **EXTRA}


class SignatureTests(unittest.TestCase):
    def test_same_text_matches_despite_case_spacing_and_markup(self):
        noisy = PUBLISHER_TEXT.upper().replace(". ", ".\n\n  ").replace(",", " ,")
        self.assertEqual(pc.similarity(pc.signature(PUBLISHER_TEXT), pc.signature(noisy)), 1.0)

    def test_small_edit_still_matches(self):
        edited = PUBLISHER_TEXT.replace("fully remote position", "remote position open worldwide")
        self.assertGreaterEqual(pc.similarity(pc.signature(PUBLISHER_TEXT), pc.signature(edited)), pc.SAME_TEXT)

    def test_different_text_does_not_match(self):
        self.assertLess(pc.similarity(pc.signature(PUBLISHER_TEXT), pc.signature(OTHER_TEXT)), 0.2)

    def test_signature_is_stable_and_compact(self):
        sig = pc.signature(PUBLISHER_TEXT)
        self.assertEqual(sig, pc.signature(PUBLISHER_TEXT))
        self.assertEqual(len(sig), 8 * pc.NUM_HASHES)
        # pinned: signatures are stored in seen_jobs.json, so a change to the hashing
        # silently stops new postings matching old ones. Change this only on purpose.
        self.assertEqual(sig[:32], "6102d6442e8ff6e99bb3e93a4c05bbf8")

    def test_short_or_missing_text_has_no_signature(self):
        for text in [None, "", "Remote QA role, apply now."]:
            with self.subTest(text=text):
                self.assertIsNone(pc.signature(text))
        self.assertEqual(pc.similarity(None, None), 0.0)
        self.assertEqual(pc.similarity("abc", "abc"), 0.0)


class CompanyInTextTests(unittest.TestCase):
    def test_named(self):
        for company in ["Northwind Media", "Northwind Media, Inc.", "NORTHWIND MEDIA LLC", "Gadget Weekly"]:
            with self.subTest(company=company):
                self.assertIs(pc.company_in_text(company, PUBLISHER_TEXT), True)

    def test_not_named(self):
        for company in ["Contoso Security Group", "Fabrikam Cards", "Global Digital Ltd"]:
            with self.subTest(company=company):
                self.assertIs(pc.company_in_text(company, PUBLISHER_TEXT), False)

    def test_distinctive_first_word_is_enough(self):
        self.assertIs(pc.company_in_text("Northwind Analytics Inc", "Join Northwind today. " + OTHER_TEXT), True)

    def test_unknown(self):
        self.assertIsNone(pc.company_in_text(None, PUBLISHER_TEXT))
        self.assertIsNone(pc.company_in_text("Acme", ""))
        self.assertIsNone(pc.company_in_text("Inc.", PUBLISHER_TEXT))


class IndiaHintTests(unittest.TestCase):
    def test_indian_entity_name_is_a_hint_not_a_verdict(self):
        hints = pc.india_hq_hints("HighLevel India Pvt. Ltd.", OTHER_TEXT)
        self.assertEqual(len(hints), 1)
        self.assertIn("check whether its parent is headquartered outside India", hints[0])
        self.assertTrue(pc.india_hq_hints("Acme Software Private Limited", ""))
        self.assertTrue(pc.india_hq_hints("Acme Labs LLP", ""))

    def test_headquarters_text(self):
        for text in ["We are headquartered in Bengaluru with teams across Europe.",
                     "Our headquarters is located in Pune, India.",
                     "HQ in New Delhi.",
                     "We are an India-based company building payments software.",
                     "Acme is an Indian startup in fintech."]:
            with self.subTest(text=text):
                self.assertTrue(pc.india_hq_hints("Acme", text))

    def test_no_hint_for_foreign_employers_hiring_in_india(self):
        for text in ["We are headquartered in London and hire remotely, including in India.",
                     "Remote - India. You will join our Bangalore office team.",
                     "Candidates based in India are welcome.",
                     "HQ: Berlin. Employer of record in India via Deel."]:
            with self.subTest(text=text):
                self.assertEqual(pc.india_hq_hints("Acme GmbH", text), [])


class ScrapeWiringTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.state = root / "job_scraper" / "seen_jobs.json"
        self.tracker = root / "tracker.csv"
        self.results = root / "results.json"

    def run_tool(self, command, jobs):
        self.results.write_text(json.dumps(jobs), encoding="utf-8")
        args = argparse.Namespace(command=command, results=self.results, state=self.state, tracker=self.tracker)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(scrape_state.run(args), 0)
        return json.loads(out.getvalue())

    def test_freehire_wrong_company_copies_dropped_in_any_order(self):
        jobs = [job("Contoso Security Group", "https://freehire.test/jobs/1", PUBLISHER_TEXT),
                job("Northwind Media", "https://freehire.test/jobs/2", PUBLISHER_TEXT),
                job("Fabrikam Cards", "https://freehire.test/jobs/3", PUBLISHER_TEXT)]
        for order in (jobs, jobs[::-1]):
            with self.subTest(first=order[0]["company"]):
                out = self.run_tool("candidates", order)
                self.assertEqual([j["company"] for j in out["selected"]], ["Northwind Media"])
                self.assertEqual(sorted(d["company"] for d in out["wrong_company"]),
                                 ["Contoso Security Group", "Fabrikam Cards"])
                self.assertTrue(all(d["text_names"] == "Northwind Media" for d in out["wrong_company"]))
                kept = out["selected"][0]
                self.assertIs(kept["checks"]["company_in_text"], True)
                self.assertNotIn("same_text_as", kept["checks"])

    def test_copy_caught_against_history_on_a_later_run(self):
        self.run_tool("store", [job("Northwind Media", "https://freehire.test/jobs/2", PUBLISHER_TEXT)])
        stored = json.loads(self.state.read_text(encoding="utf-8"))["seen"]["northwind-media_qa-engineer"]
        self.assertEqual(stored["text_sig"], pc.signature(PUBLISHER_TEXT))
        out = self.run_tool("candidates", [job("Contoso Security Group", "https://freehire.test/jobs/1", PUBLISHER_TEXT)])
        self.assertEqual(out["selected"], [])
        self.assertEqual(out["wrong_company"][0]["same_text_as"], "https://freehire.test/jobs/2")

    def test_store_keeps_signature_when_description_was_dropped(self):
        # The skill may build stored entries without the description: text_sig and
        # checks from the candidates output are enough.
        first = self.run_tool("candidates", [job("Northwind Media", "https://freehire.test/jobs/2", PUBLISHER_TEXT)])
        entry = {k: v for k, v in first["selected"][0].items() if k != "description"}
        self.run_tool("store", [entry])
        stored = json.loads(self.state.read_text(encoding="utf-8"))["seen"]["northwind-media_qa-engineer"]
        self.assertEqual(stored["text_sig"], pc.signature(PUBLISHER_TEXT))
        self.assertIs(stored["checks"]["company_in_text"], True)

    def test_unresolvable_same_text_is_flagged_not_dropped(self):
        anonymous = PUBLISHER_TEXT.replace("Gadget Weekly, part of Northwind Media,", "Our client").replace("Northwind Media", "The company")
        out = self.run_tool("candidates", [job("Alpha Recruiting", "https://x.test/1", anonymous),
                                           job("Beta Talent", "https://x.test/2", anonymous)])
        self.assertEqual(len(out["selected"]), 2)
        self.assertEqual(out["wrong_company"], [])
        self.assertEqual(out["selected"][0]["checks"]["same_text_as"], ["Beta Talent"])

    def test_same_company_same_text_left_to_consolidation(self):
        out = self.run_tool("candidates", [job("Northwind Media", "https://x.test/1", PUBLISHER_TEXT, "QA Engineer"),
                                           job("Northwind Media", "https://x.test/2", PUBLISHER_TEXT, "QA Engineer II")])
        self.assertEqual(len(out["selected"]), 2)
        self.assertTrue(all("same_text_as" not in j["checks"] for j in out["selected"]))

    def test_unrelated_postings_untouched(self):
        out = self.run_tool("candidates", [job("Northwind Media", "https://x.test/1", PUBLISHER_TEXT),
                                           job("Northwind Analytics", "https://x.test/2", OTHER_TEXT, "Backend Engineer")])
        self.assertEqual(len(out["selected"]), 2)
        self.assertEqual(out["wrong_company"], [])

    def test_india_hint_attached_and_job_kept(self):
        text = "We are headquartered in Bengaluru. " + OTHER_TEXT
        out = self.run_tool("candidates", [job("Northwind Analytics Pvt Ltd", "https://x.test/1", text)])
        self.assertEqual(len(out["selected"]), 1)
        self.assertEqual(len(out["selected"][0]["checks"]["india_hq_hints"]), 2)


if __name__ == "__main__":
    unittest.main()
