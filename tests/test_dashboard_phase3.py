"""Phase 3 dashboard: reply status from the watcher log, archive folder links, and the
outreach pipeline. Synthetic data in a temp root; the real tracker is never read."""
import csv
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "tools" / "html_report.py"
sys.path.insert(0, str(REPO_ROOT / "tools"))
import tracker  # noqa: E402

JOB_HEADER = tracker.BASE_FIELDS


def job(company, role, status, date="2026-12-01"):
    v = {"date": date, "company": company, "role": role, "status": status, "sector": "SaaS", "channel": "portal"}
    return [v.get(h, "") for h in JOB_HEADER]


def pitch(company, status, **kw):
    v = {"company": company, "status": status, "domain": "acme.test", "country": "UK",
         "pitch_type": "contract", "score": "70", **kw}
    return [v.get(h, "") for h in tracker.OUTREACH_FIELDS]


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def write_jobs(self, rows):
        with open(self.root / "job_search_tracker.csv", "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([JOB_HEADER] + rows)

    def write_replies(self, replies, raw=None):
        d = self.root / "gmail_sync"
        d.mkdir(exist_ok=True)
        (d / "watcher_state.json").write_text(raw if raw is not None else json.dumps(
            {"last_run": "2026-12-11", "processed_ids": [], "replies": replies}), encoding="utf-8")

    def write_outreach(self, rows):
        d = self.root / "outreach"
        d.mkdir(exist_ok=True)
        with open(d / "outreach_tracker.csv", "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([tracker.OUTREACH_FIELDS] + rows)

    def render(self):
        out = self.root / "reports" / "dash.html"
        proc = subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), "--out", str(out)],
                              capture_output=True, text=True, encoding="utf-8", cwd=REPO_ROOT)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return out.read_text(encoding="utf-8"), proc.stdout

    # ---------------------------------------------------------------- replies

    def test_reply_column_shows_latest_logged_reply(self):
        self.write_jobs([job("Acme Inc.", "QA Engineer", "applied"), job("Beta", "SDET", "applied")])
        self.write_replies([
            {"company": "Acme Inc.", "role": "QA Engineer", "signal": "ack", "label": "Application received",
             "date": "2026-12-02", "subject": "Thanks", "proposed": None},
            {"company": "acme inc", "role": "qa engineer", "signal": "interview", "label": "Interview invite",
             "date": "2026-12-09", "subject": "Let's talk", "proposed": "interview"},
        ])
        html, _ = self.render()
        acme_row = next(r for r in html.split("<tr ") if "Acme Inc." in r and "data-status" in r)
        self.assertIn("Interview invite", acme_row)
        self.assertIn("2026-12-09", acme_row)
        self.assertNotIn("Application received", acme_row)
        self.assertIn("Latest replies", html)
        self.assertIn("proposed interview", html)

    def test_dashboard_renders_without_or_with_a_broken_watcher_log(self):
        self.write_jobs([job("Acme", "QA", "applied")])
        html, _ = self.render()
        self.assertIn("The reply watcher has not run yet", html)
        self.write_replies(None, raw="{not json")
        html, _ = self.render()
        self.assertIn("is unreadable, so replies are not shown", html)

    def test_reply_text_is_escaped(self):
        self.write_jobs([job("Acme", "QA", "applied")])
        self.write_replies([{"company": "Acme", "role": "QA", "signal": "other", "label": "<b>x</b>",
                             "date": "2026-12-09", "subject": "' onmouseover='alert(1)", "proposed": None}])
        html, _ = self.render()
        self.assertNotIn("<b>x</b>", html)
        self.assertNotIn("' onmouseover='alert", html)

    def test_heard_back_counts_replies_and_outcomes(self):
        self.write_jobs([job("A", "QA", "applied"), job("B", "QA", "rejected"), job("C", "QA", "interview"),
                         job("D", "QA", "applied"), job("E", "QA", "drafted")])
        self.write_replies([{"company": "A", "role": "QA", "signal": "ack", "label": "Ack", "date": "2026-12-02"}])
        html, _ = self.render()
        both = html[html.index("Both pipelines"):]
        cells = re.findall(r"<td class='num right'>(\d+)", both)
        self.assertEqual(cells[:3], ["4", "3", "1"])  # sent 4 (drafts excluded), heard back 3, interview 1

    # ---------------------------------------------------------------- folder links

    def test_archive_folder_link_is_relative(self):
        self.write_jobs([job("Acme", "QA Engineer", "applied"), job("Beta", "SDET", "applied")])
        (self.root / "documents" / "applications" / "acme_qa_engineer").mkdir(parents=True)
        html, _ = self.render()
        self.assertIn("href='../documents/applications/acme_qa_engineer/'", html)
        self.assertEqual(html.count(">Folder</a>"), 1)

    # ---------------------------------------------------------------- outreach

    def test_outreach_empty_state(self):
        self.write_jobs([job("Acme", "QA", "applied")])
        html, summary = self.render()
        self.assertIn("No outreach pipeline yet", html)
        self.assertNotIn("outreach:", summary)

    def test_outreach_pipeline_figures(self):
        self.write_jobs([job("Acme", "QA", "applied")])
        self.write_outreach([
            pitch("P1", "prospect"), pitch("S1", "shortlisted"), pitch("D1", "drafted"),
            pitch("Sent1", "sent", sent_at="2026-12-01"), pitch("R1", "replied", country="Germany"),
            pitch("W1", "won"), pitch("B1", "bounced"), pitch("X1", "ghosted"),
        ])
        html, summary = self.render()
        self.assertEqual(summary.splitlines()[1],
                         "outreach: companies 8, shortlisted 6, sent 4, replied 2, won 1, reply rate 50%; "
                         "unrecognised status values: ghosted")
        self.assertIn("Unrecognised outreach status values: ghosted", html)
        self.assertIn("href='https://acme.test'", html)

    def test_outreach_domains_only_link_when_valid(self):
        self.write_jobs([job("Acme", "QA", "applied")])
        self.write_outreach([pitch("Evil", "sent", domain="javascript:alert(1)"),
                             pitch("Evil2", "sent", domain="x.test' onmouseover='alert(1)"),
                             pitch("Good", "sent", domain="www.Good-Co.io")])
        html, _ = self.render()
        links = re.findall(r"href='(https?://[^']+)'", html)
        self.assertEqual(links, ["https://good-co.io"])
        self.assertNotIn("' onmouseover='alert", html)

    def test_job_summary_line_unchanged(self):
        self.write_jobs([job("Acme", "QA", "applied")])
        self.write_outreach([pitch("W1", "won")])
        _, summary = self.render()
        self.assertTrue(summary.splitlines()[0].endswith("past CV screen 0%, rejection rate n/a"))


if __name__ == "__main__":
    unittest.main()
