"""Manual-application tracking: the review queue (tools/pending_apps.py), the tracker
writes it makes, and the dashboard's Manual applications section.

Synthetic data in temp folders only; the real tracker and queue are never read.
"""
import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

import pending_apps  # noqa: E402
import reply_watcher as rw  # noqa: E402
import tracker  # noqa: E402

SCRIPT = REPO_ROOT / "tools" / "pending_apps.py"
DASH = REPO_ROOT / "tools" / "html_report.py"


def entry(id, match=None, date="2026-12-10", subject="Thank you for applying"):
    return {"id": id, "thread_id": f"t-{id}", "date": date, "from_addr": "no-reply@greenhouse.io",
            "from_name": "Globex Talent", "subject": subject, "excerpt": "We received your application.",
            "queued_on": "2026-12-11", "match": match}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tracker = self.root / "job_search_tracker.csv"
        self.queue = self.root / "gmail_sync" / "pending_applications.json"

    def write_tracker(self, rows, header=None):
        header = header or tracker.BASE_FIELDS + tracker.EXTRA_FIELDS
        with open(self.tracker, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=header)
            w.writeheader()
            for r in rows:
                w.writerow({h: r.get(h, "") for h in header})

    def write_queue(self, entries):
        rw.save_queue(self.queue, {"pending": entries})

    def rows(self):
        return tracker.read(self.tracker)[1]


class TrackerWriteTests(Base):
    def test_mark_applied_moves_only_a_drafted_row(self):
        self.write_tracker([{"date": "2026-12-01", "company": "Northwind", "role": "SDET", "status": "drafted"},
                            {"date": "2026-12-01", "company": "Acme", "role": "QA", "status": "applied"}])
        row = tracker.mark_applied(self.tracker, "northwind", "sdet", "2026-12-05", "t9")
        self.assertEqual((row["status"], row["date"], row["gmail_thread_id"]), ("applied", "2026-12-05", "t9"))
        for company, role, code in [("Acme", "QA", 5), ("Nobody", "QA", 3)]:
            with self.subTest(company=company), self.assertRaises(tracker.TrackerError) as cm:
                tracker.mark_applied(self.tracker, company, role, "2026-12-05")
            self.assertEqual(cm.exception.code, code)
        with self.assertRaises(tracker.TrackerError):
            tracker.mark_applied(self.tracker, "Northwind", "SDET", "05-12-2026")

    def test_mark_applied_keeps_an_existing_thread_id(self):
        self.write_tracker([{"date": "2026-12-01", "company": "Northwind", "role": "SDET", "status": "drafted",
                             "gmail_thread_id": "old"}])
        self.assertEqual(tracker.mark_applied(self.tracker, "Northwind", "SDET", "2026-12-05", "new")["gmail_thread_id"], "old")

    def test_add_application_upgrades_a_legacy_header(self):
        self.write_tracker([{"date": "2026-12-01", "company": "Acme", "role": "QA", "status": "applied"}],
                           header=tracker.BASE_FIELDS)
        tracker.add_application(self.tracker, {"date": "2026-12-02", "company": "Globex", "role": "SDET",
                                               "status": "applied", "origin": "email"})
        header, rows = tracker.read(self.tracker)
        self.assertEqual(header, tracker.BASE_FIELDS + tracker.EXTRA_FIELDS)
        self.assertEqual([(r["company"], r["origin"]) for r in rows], [("Acme", ""), ("Globex", "email")])


class PendingAppsTests(Base):
    def setUp(self):
        super().setUp()
        self.write_tracker([{"date": "2026-12-01", "company": "Northwind", "role": "SDET", "status": "drafted"},
                            {"date": "2026-12-01", "company": "Acme", "role": "QA Engineer", "status": "applied"}])
        self.write_queue([entry("a1"), entry("a2", match={"company": "Northwind", "role": "SDET", "status": "drafted"}),
                          entry("a3"), entry("a4"), entry("a5")])

    def apply(self, decisions):
        return pending_apps.apply(decisions, self.queue, self.tracker)

    def test_add_applied_skip_and_duplicate(self):
        out = self.apply([
            {"id": "a1", "action": "add", "company": " Globex ", "role": "QA Lead", "channel": "wellfound"},
            {"id": "a2", "action": "applied"},
            {"id": "a3", "action": "skip"},
            {"id": "a4", "action": "add", "company": "acme", "role": "qa engineer"},
        ])
        self.assertEqual([x["company"] for x in out["added"]], ["Globex"])
        self.assertEqual([x["company"] for x in out["marked_applied"]], ["Northwind"])
        self.assertEqual((out["skipped"], [x["id"] for x in out["already_tracked"]], out["errors"]), (["a3"], ["a4"], []))
        self.assertEqual(out["still_pending"], 1)
        self.assertEqual([q["id"] for q in rw.load_queue(self.queue)["pending"]], ["a5"])  # undecided stays
        rows = {r["company"]: r for r in self.rows()}
        g = rows["Globex"]
        self.assertEqual((g["status"], g["origin"], g["channel"], g["date"], g["gmail_thread_id"]),
                         ("applied", "email", "wellfound", "2026-12-10", "t-a1"))
        self.assertEqual((rows["Northwind"]["status"], rows["Northwind"]["origin"]), ("applied", ""))
        self.assertEqual(len(self.rows()), 3)

    def test_date_and_default_channel(self):
        self.apply([{"id": "a1", "action": "add", "company": "Globex", "role": "SDET", "date": "2026-11-30"}])
        g = self.rows()[-1]
        self.assertEqual((g["date"], g["channel"]), ("2026-11-30", "email"))

    def test_failed_decision_stays_queued(self):
        out = self.apply([{"id": "a1", "action": "applied"}])  # a1 matched no drafted row
        self.assertEqual(out["errors"][0]["id"], "a1")
        self.assertIn("a1", [q["id"] for q in rw.load_queue(self.queue)["pending"]])

    def test_bad_input_writes_nothing(self):
        before = self.tracker.read_text(encoding="utf-8"), self.queue.read_text(encoding="utf-8")
        for bad in [{"id": "a1", "action": "add"},
                    [{"id": "zz", "action": "skip"}],
                    [{"id": "a1", "action": "delete"}],
                    [{"id": "a1", "action": "add", "company": "X", "role": ""}],
                    [{"id": "a1", "action": "skip"}, {"id": "a1", "action": "skip"}],
                    [{"id": "a1", "action": "add", "company": "X", "role": "Y", "date": "12/10/2026"}]]:
            with self.subTest(bad=bad), self.assertRaises(pending_apps.DecisionError):
                self.apply(bad)
        self.assertEqual((self.tracker.read_text(encoding="utf-8"), self.queue.read_text(encoding="utf-8")), before)

    def test_cli(self):
        def cli(*args):
            return subprocess.run([sys.executable, str(SCRIPT), "--queue", str(self.queue), "--tracker", str(self.tracker),
                                   *args], capture_output=True, text=True, encoding="utf-8")
        proc = cli("list")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(json.loads(proc.stdout)["pending"]), 5)
        dfile = self.root / "decisions.json"
        dfile.write_text(json.dumps([{"id": "a3", "action": "skip"}]), encoding="utf-8")
        proc = cli("apply", str(dfile))
        self.assertEqual((proc.returncode, json.loads(proc.stdout)["skipped"]), (0, ["a3"]))
        dfile.write_text('{"id": "a1"}', encoding="utf-8")
        self.assertEqual(cli("apply", str(dfile)).returncode, 2)


class DashboardManualTests(Base):
    def render(self):
        out = self.root / "reports" / "dash.html"
        proc = subprocess.run([sys.executable, str(DASH), "--root", str(self.root), "--out", str(out)],
                              capture_output=True, text=True, encoding="utf-8", cwd=REPO_ROOT)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return out.read_text(encoding="utf-8")

    def manual(self, html):
        return html.split("<section id=\"manual\"", 1)[1].split("</section>", 1)[0]

    def test_section_shows_manual_rows_and_queue(self):
        self.write_tracker([
            {"date": "2026-12-01", "company": "Acme", "role": "QA Engineer", "status": "applied"},
            {"date": "2026-12-03", "company": "Globex", "role": "SDET", "status": "interview",
             "channel": "wellfound", "origin": "email"},
            {"date": "2026-12-04", "company": "Initech", "role": "QA Lead", "status": "applied",
             "channel": "hirist", "origin": "email"}])
        self.write_queue([entry("a1", subject="Application Successful: Hooli - QA <b>Engineer</b>"),
                          entry("a2", match={"company": "Northwind", "role": "SDET", "status": "drafted"})])
        html = self.render()
        self.assertIn('<a href="#manual">Manual</a>', html)
        sec = self.manual(html)
        self.assertIn("Globex", sec)
        self.assertIn("Initech", sec)
        self.assertNotIn("Acme", sec)  # a jobflow application is not manual
        self.assertIn("Hooli - QA &lt;b&gt;Engineer&lt;/b&gt;", sec)  # queued text is escaped
        self.assertIn("confirms drafted Northwind", sec)
        self.assertIn("2 emails; not counted anywhere", sec)
        kpis = dict(__import__("re").findall(r"kpi-label'>([^<]+)</span><span class='kpi-value num'>([^<]+)<", sec))
        self.assertEqual((kpis["Applied manually"], kpis["Reached interview"], kpis["Waiting for review"]),
                         ("2", "1", "2"))
        # queued emails are not applications: the main KPI strip counts the 3 tracker rows only
        self.assertIn("Sent</span><span class='kpi-value num'>3<", html)

    def test_empty_states_and_unreadable_queue(self):
        self.write_tracker([{"date": "2026-12-01", "company": "Acme", "role": "QA", "status": "applied"}],
                           header=tracker.BASE_FIELDS)  # an old tracker without the origin column
        sec = self.manual(self.render())
        self.assertIn("No manual applications tracked yet", sec)
        self.assertIn("Nothing waiting", sec)
        self.queue.parent.mkdir(parents=True, exist_ok=True)
        self.queue.write_text("{not json", encoding="utf-8")
        self.assertIn("unreadable", self.manual(self.render()))


if __name__ == "__main__":
    unittest.main()
