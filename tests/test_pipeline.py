"""/pipeline run state (tools/pipeline.py): order, pauses, work items, resume, follow-ups due.
Temp folders and synthetic trackers only."""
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
import outreach  # noqa: E402
import pipeline as pl  # noqa: E402
import tracker  # noqa: E402


class RunStateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name) / "pipeline"

    def test_flows_use_known_stages(self):
        for flow, stages in pl.FLOWS.items():
            self.assertTrue(set(stages) <= set(pl.STAGES), flow)
            self.assertEqual(stages[-1], "report")
        self.assertEqual(pl.FLOWS["all"].count("report"), 1)

    def test_stages_run_in_order_and_run_completes(self):
        pl.start("daily", self.d)
        self.assertEqual(pl.nxt(self.d)["next"], "sync-mail")
        with self.assertRaises(pl.PipelineError):
            pl.mark("report", "done", d=self.d)  # out of order
        pl.mark("sync-mail", "done", "3 alerts", self.d)
        with self.assertRaises(pl.PipelineError):
            pl.mark("track-applications", "skipped", d=self.d)  # skip needs a reason
        pl.mark("track-applications", "skipped", "queue empty", self.d)
        pl.mark("followups-due", "waiting", "user picks follow-ups later", self.d)
        resumed = pl.nxt(self.d)  # a new session reads the same state
        self.assertEqual((resumed["next"], resumed["status"]), ("followups-due", "waiting"))
        pl.mark("followups-due", "done", d=self.d)
        run = pl.mark("report", "done", d=self.d)
        self.assertEqual(run["outcome"], "completed")
        self.assertIsNone(pl.load(self.d))
        history = (self.d / "history.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(history[0])["flow"], "daily")

    def test_one_active_run(self):
        pl.start("jobs", self.d)
        with self.assertRaises(pl.PipelineError):
            pl.start("outreach", self.d)
        self.assertEqual(pl.start("outreach", self.d, force=True)["flow"], "outreach")
        self.assertEqual(json.loads((self.d / "history.jsonl").read_text(encoding="utf-8"))["outcome"], "replaced")
        with self.assertRaises(pl.PipelineError):
            pl.start("weekly", self.d, force=True)

    def test_work_items(self):
        pl.start("jobs", self.d)
        for s in ("scrape", "rank", "pick-jobs"):
            pl.mark(s, "done", d=self.d)
        pl.items("apply", ["Acme - QA | https://acme.test/jobs/1", "Globex - SDET | https://globex.test/j", "Acme - QA | https://acme.test/jobs/1"], self.d)
        self.assertEqual(len(pl.nxt(self.d)["open_items"]), 2)  # duplicate ignored
        pl.item("apply", "Acme - QA | https://acme.test/jobs/1", "done", d=self.d)
        pl.items("submit", ["Acme - QA | https://acme.test/jobs/1"], self.d)  # queue ahead of its stage
        with self.assertRaises(pl.PipelineError):
            pl.mark("apply", "done", d=self.d)  # Globex still open
        with self.assertRaises(pl.PipelineError):
            pl.item("apply", "Globex - SDET | https://globex.test/j", "maybe", d=self.d)
        pl.item("apply", "Globex - SDET | https://globex.test/j", "skipped", "fit too low", self.d)
        pl.mark("apply", "done", d=self.d)
        self.assertEqual(pl.nxt(self.d)["open_items"], ["Acme - QA | https://acme.test/jobs/1"])
        with self.assertRaises(pl.PipelineError):
            pl.items("scrape", ["x"], self.d)

    def test_abort_and_no_run(self):
        with self.assertRaises(pl.PipelineError):
            pl.nxt(self.d)
        pl.start("outreach", self.d)
        self.assertEqual(pl.abort("not today", self.d)["outcome"], "aborted")
        self.assertIsNone(pl.load(self.d))

    def test_cli(self):
        def cli(*args):
            return subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "pipeline.py"), "--dir", str(self.d), *args],
                                  capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(json.loads(cli("status").stdout), {"active": False})
        self.assertEqual(cli("next").returncode, 1)
        self.assertEqual(cli("start", "outreach").returncode, 0)
        self.assertEqual(cli("skip", "prospect").returncode, 2)  # --reason is required
        self.assertEqual(cli("skip", "prospect", "--reason", "enough prospects").returncode, 0)
        self.assertEqual(json.loads(cli("next").stdout)["next"], "pick-pitches")
        self.assertIn("daily", json.loads(cli("flows").stdout))


class DueTests(unittest.TestCase):
    def test_job_and_pitch_followups(self):
        tmp = Path(tempfile.mkdtemp())
        jobs, out = tmp / "jobs.csv", tmp / "outreach.csv"
        h = tracker.BASE_FIELDS + tracker.EXTRA_FIELDS
        with open(jobs, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=h)
            w.writeheader()
            for c, d, s, notes in [("Old", "2026-11-20", "applied", ""), ("Fresh", "2026-12-08", "applied", ""),
                                   ("Chased", "2026-11-01", "applied", "followed up 2026-11-12; followed up 2026-11-25"),
                                   ("Nudged", "2026-11-01", "applied", "followed up 2026-12-05"),
                                   ("Draft", "2026-11-01", "drafted", ""), ("Done", "2026-11-01", "rejected", "")]:
                w.writerow({"date": d, "company": c, "role": "QA", "status": s, "notes": notes})
        rows = []
        for c, status, sent, n, last in [("P1", "sent", "2026-12-01", "0", ""), ("P2", "sent", "2026-12-08", "0", ""),
                                         ("P3", "sent", "2026-11-01", "1", "2026-11-30"), ("P4", "sent", "2026-11-01", "2", "2026-11-20"),
                                         ("P5", "replied", "2026-11-01", "0", "")]:
            r = {f: "" for f in tracker.OUTREACH_FIELDS}
            r.update(company=c, status=status, sent_at=sent, followups=n, last_followup_at=last)
            rows.append(r)
        outreach.write(out, rows)
        cfg = config.load(local=tmp / "none.toml", env={})
        got = pl.due(jobs, out, today=dt.date(2026, 12, 12), cfg=cfg)
        self.assertEqual([j["company"] for j in got["job_followups"]], ["Old"])  # Nudged: 7 days since its follow-up
        self.assertEqual({p["company"]: p["action"] for p in got["pitch_followups"]},
                         {"P1": "draft follow-up 1", "P3": "draft follow-up 2", "P4": "record no_response"})


if __name__ == "__main__":
    unittest.main()
