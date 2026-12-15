"""Phase 1 /submit helpers: submit.browser setting, submit_check, tracker, form_answers.

All offline, on synthetic data in temp folders; the real tracker and answer store are
never touched.
"""
import csv
import datetime as dt
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

import config  # noqa: E402
import form_answers  # noqa: E402
import submit_check  # noqa: E402
import tracker  # noqa: E402

SUPPORTED = ["greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com"]


def cfg(auto=False, browser="auto"):
    return {"submit": {"auto_submit": auto, "supported_ats": SUPPORTED, "browser": browser}}


class BrowserSettingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.defaults = self.tmp / "settings.toml"
        self.defaults.write_text('[submit]\nauto_submit = false\nbrowser = "auto"\n', encoding="utf-8")
        self.local = self.tmp / "settings.local.toml"

    def load(self, env=None):
        return config.load(self.defaults, self.local, env or {})

    def test_committed_default_is_auto(self):
        self.assertEqual(config.get(config.load(env={}), "submit.browser"), "auto")

    def test_env_override(self):
        self.assertEqual(self.load({"JOBFLOW_SUBMIT_BROWSER": " chrome "})["submit"]["browser"], "chrome")

    def test_bad_value_rejected_from_every_layer(self):
        with self.assertRaises(config.ConfigError):
            self.load({"JOBFLOW_SUBMIT_BROWSER": "firefox"})
        self.local.write_text('[submit]\nbrowser = "Playwright"\n', encoding="utf-8")
        with self.assertRaises(config.ConfigError):
            self.load()


class ClassifyTests(unittest.TestCase):
    def test_supported_hosts(self):
        for url, ats in [("https://boards.greenhouse.io/acme/jobs/1", "greenhouse"),
                         ("https://job-boards.eu.greenhouse.io/acme/jobs/1", "greenhouse"),
                         ("https://jobs.lever.co/acme/abc/apply", "lever"),
                         ("https://jobs.ashbyhq.com/acme/123/application", "ashby"),
                         ("https://jobs.smartrecruiters.com/Acme/1-qa", "smartrecruiters")]:
            with self.subTest(url=url):
                out = submit_check.classify(url, SUPPORTED)
                self.assertEqual((out["ats"], out["supported"], out["blocked"]), (ats, True, False))

    def test_lookalike_host_not_supported(self):
        for url in ["https://greenhouse.io.evil.test/apply", "https://notgreenhouse.io/x",
                    "https://evil.test/?u=greenhouse.io"]:
            with self.subTest(url=url):
                self.assertFalse(submit_check.classify(url, SUPPORTED)["supported"])

    def test_linkedin_blocked(self):
        for url in ["https://www.linkedin.com/jobs/view/1", "https://linkedin.com/jobs/view/1"]:
            with self.subTest(url=url):
                out = submit_check.classify(url, SUPPORTED + ["linkedin.com"])
                self.assertTrue(out["blocked"])
                self.assertFalse(out["supported"])

    def test_known_but_unsupported_ats_is_named(self):
        out = submit_check.classify("https://acme.wd5.myworkdayjobs.com/x", SUPPORTED)
        self.assertEqual((out["ats"], out["supported"]), ("workday", False))

    def test_plain_http_never_supported(self):
        self.assertFalse(submit_check.classify("http://boards.greenhouse.io/acme/jobs/1", SUPPORTED)["supported"])

    def test_not_a_url(self):
        for bad in ["boards.greenhouse.io/acme", "javascript:alert(1)", "file:///C:/x.html", ""]:
            with self.subTest(bad=bad):
                with self.assertRaises(submit_check.CheckError):
                    submit_check.classify(bad, SUPPORTED)


class DecideTests(unittest.TestCase):
    URL = "https://boards.greenhouse.io/acme/jobs/1"

    def test_default_is_manual(self):
        out = submit_check.decide(self.URL, [], cfg(auto=False))
        self.assertEqual(out["submit_mode"], "manual")
        self.assertIn("[submit] auto_submit is false", out["reasons"])

    def test_auto_only_when_everything_passes(self):
        out = submit_check.decide(self.URL, [], cfg(auto=True))
        self.assertEqual((out["submit_mode"], out["reasons"]), ("auto", []))

    def test_every_stop_reason_forces_manual(self):
        for stop in submit_check.STOP_REASONS:
            with self.subTest(stop=stop):
                out = submit_check.decide(self.URL, [stop], cfg(auto=True))
                self.assertEqual(out["submit_mode"], "manual")

    def test_unsupported_host_forces_manual(self):
        out = submit_check.decide("https://careers.acme.test/apply", [], cfg(auto=True))
        self.assertEqual(out["submit_mode"], "manual")

    def test_blocked_host_forces_manual(self):
        out = submit_check.decide("https://www.linkedin.com/jobs/view/1", [], cfg(auto=True))
        self.assertEqual(out["submit_mode"], "manual")
        self.assertTrue(out["ats"]["blocked"])

    def test_unknown_stop_reason_rejected(self):
        with self.assertRaises(submit_check.CheckError):
            submit_check.decide(self.URL, ["recaptcha"], cfg(auto=True))

    def test_paths_use_archive_folder_rule(self):
        out = submit_check.paths("Acme Inc.", "Senior QA Engineer")
        self.assertEqual(out["folder"], "documents/applications/acme_inc_senior_qa_engineer")
        self.assertTrue(out["before"].endswith("/submit_before.png"))

    def test_cli_blocked_exits_3(self):
        proc = subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "submit_check.py"), "ats",
                               "https://www.linkedin.com/jobs/view/1"], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 3, proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["blocked"])


HEADER = ",".join(tracker.BASE_FIELDS)
NOW = dt.datetime(2026, 12, 11, 16, 30, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))


class TrackerTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "job_search_tracker.csv"

    def write(self, *rows):
        self.path.write_text(HEADER + "\n" + "\n".join(rows) + "\n", encoding="utf-8")

    def rows(self):
        with self.path.open(newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    def record(self, company="Acme", role="QA Engineer", **kw):
        kw.setdefault("now", NOW)
        return tracker.record_submission(self.path, company, role, kw.pop("mode", "manual"),
                                         kw.pop("screenshot", "documents/applications/acme_qa_engineer/submit_before.png"), **kw)

    def test_drafted_becomes_applied(self):
        self.write("2026-12-01,Acme,SaaS,QA Engineer,full-time,portal,drafted,,4,note,cv/a.tex,cover_letters/a.tex,remotive,",
                   "2026-12-02,Other,SaaS,SDET,full-time,portal,drafted,,3,,,,,")
        self.record(company="  acme ", role="qa  engineer")
        rows = self.rows()
        self.assertEqual(rows[0]["status"], "applied")
        self.assertEqual(rows[0]["date"], "2026-12-11")
        self.assertEqual(rows[0]["submit_mode"], "manual")
        self.assertEqual(rows[0]["submitted_at"], "2026-12-11T16:30:00+05:30")
        self.assertEqual(rows[0]["notes"], "note")
        self.assertEqual(rows[1]["status"], "drafted")
        self.assertEqual(rows[1]["submit_mode"], "")

    def test_header_keeps_order_and_appends_new_columns(self):
        self.write("2026-12-01,Acme,SaaS,QA Engineer,full-time,portal,drafted,,4,,,,,")
        self.record()
        header = self.path.read_text(encoding="utf-8").splitlines()[0].split(",")
        self.assertEqual(header, tracker.BASE_FIELDS + tracker.EXTRA_FIELDS)

    def test_report_reader_still_works(self):
        import report_data
        self.write("2026-12-01,Acme,SaaS,QA Engineer,full-time,portal,drafted,,4,,,,,")
        self.record()
        self.path.rename(self.path.parent / "job_search_tracker.csv")
        data = report_data.load(str(self.path.parent))
        self.assertEqual(data["counts"]["Active"], 1)

    def test_explicit_date(self):
        self.write("2026-12-01,Acme,SaaS,QA Engineer,full-time,portal,drafted,,4,,,,,")
        self.record(date="2026-12-10")
        self.assertEqual(self.rows()[0]["date"], "2026-12-10")

    def test_never_moves_backwards(self):
        for status in ["applied", "interview", "offer"]:
            with self.subTest(status=status):
                self.write(f"2026-12-01,Acme,SaaS,QA Engineer,full-time,portal,{status},,4,,,,,")
                with self.assertRaises(tracker.TrackerError) as cm:
                    self.record()
                self.assertEqual(cm.exception.code, 5)
                self.assertEqual(self.rows()[0]["status"], status)

    def test_closed_row_is_not_reopened(self):
        self.write("2026-12-01,Acme,SaaS,QA Engineer,full-time,portal,no response,,4,,,,,")
        with self.assertRaises(tracker.TrackerError) as cm:
            self.record()
        self.assertEqual(cm.exception.code, 5)

    def test_open_row_next_to_closed_one_is_used(self):
        self.write("2026-01-01,Acme,SaaS,QA Engineer,full-time,portal,rejected,,4,,,,,",
                   "2026-12-01,Acme,SaaS,QA Engineer,full-time,portal,drafted,,4,,,,,")
        self.record()
        self.assertEqual([r["status"] for r in self.rows()], ["rejected", "applied"])

    def test_missing_and_ambiguous(self):
        self.write("2026-12-01,Acme,SaaS,QA Engineer,full-time,portal,drafted,,4,,,,,",
                   "2026-12-02,Acme,SaaS,QA Engineer,full-time,portal,drafted,,4,,,,,")
        with self.assertRaises(tracker.TrackerError) as cm:
            self.record(company="Nope")
        self.assertEqual(cm.exception.code, 3)
        with self.assertRaises(tracker.TrackerError) as cm:
            self.record()
        self.assertEqual(cm.exception.code, 4)

    def test_bad_input_rejected_before_writing(self):
        self.write("2026-12-01,Acme,SaaS,QA Engineer,full-time,portal,drafted,,4,,,,,")
        before = self.path.read_bytes()
        for kw in [{"mode": "robot"}, {"screenshot": " "}, {"date": "11/12/2026"}]:
            with self.subTest(kw=kw):
                with self.assertRaises(tracker.TrackerError):
                    self.record(**kw)
                self.assertEqual(self.path.read_bytes(), before)

    def test_comma_in_notes_survives_round_trip(self):
        self.path.write_text(HEADER + '\n2026-12-01,Acme,SaaS,QA Engineer,full-time,portal,drafted,,4,"a, b",,,,\n',
                             encoding="utf-8-sig")
        self.record(screenshot='documents/x "y".png')
        row = self.rows()[0]
        self.assertEqual(row["notes"], "a, b")
        self.assertEqual(row["submit_screenshot"], "documents/x y.png")

    def test_short_legacy_row_padded(self):
        self.write("2026-12-01,Acme,SaaS,QA Engineer,full-time,portal,drafted,,4,,,")
        self.record()
        self.assertEqual(self.rows()[0]["deadline"], "")

    def test_no_temp_file_left(self):
        self.write("2026-12-01,Acme,SaaS,QA Engineer,full-time,portal,drafted,,4,,,,,")
        self.record()
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["job_search_tracker.csv"])


class FormAnswersTests(unittest.TestCase):
    def setUp(self):
        self.store = Path(tempfile.mkdtemp()) / "documents" / "form_answers.json"

    def test_empty_store(self):
        self.assertIsNone(form_answers.get("Anything?", self.store))
        self.assertEqual(form_answers.load(self.store), [])

    def test_add_and_normalised_get(self):
        form_answers.add("Which country will you work from?", "India", self.store,
                         today=dt.date(2026, 12, 11))
        for q in ["which country will you work from", "Which  country will you work from? *",
                  "Which country will you work from? (required)", "WHICH COUNTRY WILL YOU WORK FROM:"]:
            with self.subTest(q=q):
                self.assertEqual(form_answers.get(q, self.store), "India")
        self.assertIsNone(form_answers.get("Which country do you live in?", self.store))
        self.assertEqual(form_answers.load(self.store)[0]["approved_on"], "2026-12-11")

    def test_add_replaces_same_question(self):
        form_answers.add("Notice period?", "30 days", self.store)
        form_answers.add("notice period", "60 days", self.store)
        self.assertEqual(len(form_answers.load(self.store)), 1)
        self.assertEqual(form_answers.get("Notice period", self.store), "60 days")

    def test_empty_values_rejected(self):
        with self.assertRaises(form_answers.AnswersError):
            form_answers.add(" ? ", "x", self.store)
        with self.assertRaises(form_answers.AnswersError):
            form_answers.add("Q", "  ", self.store)

    def test_corrupt_store_fails_closed(self):
        self.store.parent.mkdir(parents=True)
        for text in ["{not json", '{"answers": "x"}', '{"answers": [{"question": 1}]}']:
            with self.subTest(text=text):
                self.store.write_text(text, encoding="utf-8")
                with self.assertRaises(form_answers.AnswersError):
                    form_answers.get("Q", self.store)

    def test_number_is_a_separate_approved_value(self):
        # Found on a live run: the text answer typed into a number-only field
        # became 120,000,012. The number must never be derived from the text.
        q = "Expected annual salary"
        form_answers.add(q, "INR 12,00,000 per year (12 LPA)", self.store)
        self.assertIsNone(form_answers.get(q, self.store, number=True))
        form_answers.add(q, "INR 12,00,000 per year (12 LPA)", self.store, number=" 1200000 ")
        self.assertEqual(form_answers.get(q, self.store, number=True), "1200000")
        self.assertEqual(form_answers.get(q, self.store), "INR 12,00,000 per year (12 LPA)")
        form_answers.add("Years of experience", "3 years", self.store, number="3.5")
        self.assertEqual(form_answers.get("Years of experience", self.store, number=True), "3.5")

    def test_number_must_be_plain(self):
        for bad in ["12,00,000", "12 LPA", "1e6", "-5", "", "1.", "₹1200000"]:
            with self.subTest(bad=bad):
                with self.assertRaises(form_answers.AnswersError):
                    form_answers.add("Salary", "x", self.store, number=bad)
        self.assertEqual(form_answers.load(self.store), [])

    def test_cli_number(self):
        tool = [sys.executable, str(REPO_ROOT / "tools" / "form_answers.py"), "--store", str(self.store)]
        subprocess.run(tool + ["add", "--question", "Notice period (days)", "--answer", "30 days",
                               "--number", "30"], check=True, capture_output=True)
        proc = subprocess.run(tool + ["get", "Notice period (days)", "--number"], capture_output=True, text=True)
        self.assertEqual((proc.returncode, proc.stdout.strip()), (0, "30"))
        subprocess.run(tool + ["add", "--question", "Country", "--answer", "India"], check=True, capture_output=True)
        self.assertEqual(subprocess.run(tool + ["get", "Country", "--number"], capture_output=True).returncode, 1)

    def test_cli_get_missing_exits_1(self):
        proc = subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "form_answers.py"),
                               "--store", str(self.store), "get", "Unknown?"], capture_output=True)
        self.assertEqual(proc.returncode, 1)

    def test_store_is_gitignored(self):
        proc = subprocess.run(["git", "check-ignore", "-q", "documents/form_answers.json"], cwd=REPO_ROOT)
        self.assertEqual(proc.returncode, 0, "documents/form_answers.json must be gitignored")


class SubmitSpecTests(unittest.TestCase):
    """Rules learned on live /submit runs must stay in the command spec."""

    SPEC = (REPO_ROOT / ".claude" / "commands" / "submit.md").read_text(encoding="utf-8")

    CASES = [
        ("number-only fields use the approved number", "form_answers.py get \"<question>\" --number"),
        ("text never typed into a number field", "Never type a text answer into one"),
        ("every value re-read and compared", "compare **every** field's displayed value"),
        ("covered file input: click the visible control", "click the **visible** upload control"),
        ("no force-click on a covered element", "Never force-click"),
        ("cookie banner: decline non-essential", "declines non-essential cookies"),
        ("never accept all cookies", "Never click \"Accept all\""),
    ]

    def test_rules_present(self):
        for why, text in self.CASES:
            with self.subTest(why=why):
                self.assertIn(text, self.SPEC)


class GitignoreTests(unittest.TestCase):
    def test_browser_artifacts_ignored(self):
        for path in [".playwright-mcp/page.yml", "documents/applications/acme_qa/submit_before.png",
                     "output/submit_test/x.png"]:
            with self.subTest(path=path):
                proc = subprocess.run(["git", "check-ignore", "-q", path], cwd=REPO_ROOT)
                self.assertEqual(proc.returncode, 0, f"{path} must be gitignored")

    def test_fixture_pdfs_tracked(self):
        proc = subprocess.run(["git", "check-ignore", "-q", "tests/fixtures/submit_form/dummy_cv.pdf"], cwd=REPO_ROOT)
        self.assertEqual(proc.returncode, 1, "the synthetic fixture PDFs must not be ignored")


if __name__ == "__main__":
    unittest.main()
