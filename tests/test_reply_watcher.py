"""Phase 2: reply watcher, Telegram sender, Gmail reader, mail interface, HTTPS pinning.

Offline only: fake providers, a fake Telegram send and a fake HTTP function.
Every email, company and token below is synthetic.
"""
import base64
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

import config  # noqa: E402
import gmail_client  # noqa: E402
import mailer  # noqa: E402
import net  # noqa: E402
import reply_watcher as rw  # noqa: E402
import telegram_bot  # noqa: E402
import tracker  # noqa: E402

TODAY = dt.date(2026, 12, 11)
HEADER = ",".join(tracker.BASE_FIELDS + ["gmail_thread_id"])


def msg(id="m1", subject="", body="", from_addr="jobs@acme.test", from_name="Acme Hiring",
        thread_id="t1", date="2026-12-10"):
    return mailer.Message(id=id, thread_id=thread_id, from_addr=from_addr, from_name=from_name,
                          subject=subject, date=date, body=body)


def app(company="Acme", role="QA Engineer", status="applied", thread_id=""):
    return rw.App(company, role, status, thread_id, rw.norm_company(company))


class FakeProvider:
    def __init__(self, messages):
        self.messages, self.queries = messages, []

    def find_messages(self, query, max_results, skip=frozenset()):
        self.queries.append(query)
        return [m for m in self.messages if m.id not in skip][:max_results]


class SearchingProvider(FakeProvider):
    """Honours after: and returns newest first, as Gmail does."""

    def find_messages(self, query, max_results, skip=frozenset()):
        self.queries.append(query)
        after = query.split("after:")[1].split()[0].replace("/", "-")
        hits = [m for m in self.messages if m.date >= after and m.id not in skip]
        return sorted(hits, key=lambda m: m.date, reverse=True)[:max_results]


class ClassifyTests(unittest.TestCase):
    CASES = [
        ("We are pleased to offer you the position", "offer"),
        ("Unfortunately we have decided to move forward with other candidates", "rejection"),
        ("Thank you for interviewing. We regret to inform you that we won't proceed", "rejection"),
        ("After your technical interview we decided not to proceed", "rejection"),
        ("Please complete your assessment on HackerRank within 5 days", "assessment"),
        ("We'd like to invite you to an interview with the team", "interview"),
        ("Can we schedule a call next week? Share your availability", "interview"),
        ("Thank you for applying! If your profile matches we will contact you about an interview", "ack"),
        ("We have received your application for QA Engineer", "ack"),
        ("Our newsletter: five testing tips", "other"),
        # what might happen later is not a signal
        ("Thank you for applying. If you are shortlisted, we will schedule a call with you.", "ack"),
        ("Thanks for applying! Candidates who reach the next stage will hear from us.", "ack"),
        ("Thank you for applying. We will schedule a call if your profile is a match.", "ack"),
        ("Thank you for applying. Shortlisted candidates will receive a coding challenge.", "ack"),
        ("We received your application. If not selected, we will let you know.", "ack"),
        ("We received your application. If you do not hear from us in two weeks, you were not selected.", "ack"),
        ("We received your application. Should you be successful, we will send an offer letter.", "ack"),
        # a condition elsewhere does not hide a real signal
        ("If you are still interested, please schedule a call using this link", "interview"),
        ("If you are selected you will hear from us. Update: we'd like to invite you to an interview.", "interview"),
        ("You are one of our shortlisted candidates, please book a time with us", "interview"),
        ("We will not be moving forward, but if your profile matches another role we will write", "rejection"),
        ("We found candidates who are a closer fit and regret to inform you of our decision", "rejection"),
        # rejection wording seen in the wild
        ("Unfortunately, we have decided to go in a different direction.", "rejection"),
        ("We won't be progressing your application further.", "rejection"),
        ("We won\u2019t be moving forward with your application", "rejection"),
        ("We have decided not to progress your application", "rejection"),
        ("Your application has been unsuccessful on this occasion", "rejection"),
        # plain-text mail wraps lines in the middle of a phrase
        ("We would like to schedule a\ncall with you", "interview"),
        ("Thank you for applying. If you are\nshortlisted, we will schedule a call.", "ack"),
    ]

    def test_signal_table(self):
        for text, want in self.CASES:
            with self.subTest(text=text):
                self.assertEqual(rw.classify(msg(body=text))[0], want)

    def test_signal_deep_in_body_is_ignored(self):
        self.assertEqual(rw.classify(msg(body="x " * 1000 + "pleased to offer"))[0], "other")

    def test_subject_counts(self):
        self.assertEqual(rw.classify(msg(subject="Offer letter - Acme"))[0], "offer")


class MatchTests(unittest.TestCase):
    def test_by_sender_name_subject_or_domain(self):
        apps = [app("Acme Inc."), app("Northwind Analytics", "SDET")]
        for m in [msg(from_name="Acme Recruiting", from_addr="no-reply@greenhouse.io"),
                  msg(from_name="", subject="Your application to ACME", from_addr="x@greenhouse.io"),
                  msg(from_name="", from_addr="talent@mail.acme.test")]:
            with self.subTest(m=m):
                how, rows = rw.match(m, apps)
                self.assertEqual((how, [r.company for r in rows]), ("company", ["Acme Inc."]))

    def test_whole_words_only(self):
        self.assertEqual(rw.match(msg(from_name="Acmeville Bank", from_addr="x@acmeville.test"), [app("Acme")])[0], "none")

    def test_thread_id_wins(self):
        apps = [app("Acme", thread_id="t9"), app("Northwind")]
        how, rows = rw.match(msg(thread_id="t9", from_name="Northwind"), apps)
        self.assertEqual((how, rows[0].company), ("thread", "Acme"))

    def test_two_companies_is_ambiguous(self):
        self.assertEqual(rw.match(msg(subject="Acme and Northwind merge"), [app("Acme"), app("Northwind")])[0], "ambiguous")

    def test_two_roles_resolved_by_role_text_else_ambiguous(self):
        apps = [app("Acme", "QA Engineer"), app("Acme", "SDET")]
        how, rows = rw.match(msg(subject="Your SDET application"), apps)
        self.assertEqual((how, rows[0].role), ("company", "SDET"))
        self.assertEqual(rw.match(msg(subject="Your application"), apps)[0], "ambiguous")


class ProposalTests(unittest.TestCase):
    def test_matrix(self):
        cases = [
            ("ack", "drafted", ("applied", False)), ("ack", "applied", (None, False)),
            ("interview", "applied", ("interview", False)), ("interview", "drafted", ("interview", False)),
            ("interview", "interview", (None, False)), ("assessment", "offer", (None, True)),
            ("offer", "interview", ("offer", False)), ("offer", "offer", (None, False)),
            ("rejection", "interview", ("rejected", False)), ("rejection", "offer", ("rejected", True)),
            ("other", "applied", (None, False)),
        ]
        for signal, status, want in cases:
            with self.subTest(signal=signal, status=status):
                self.assertEqual(rw.proposal(signal, status), want)

    def test_never_proposes_hired_or_declined(self):
        for signal, *_ in rw.SIGNALS:
            for status in ["drafted", "applied", "interview", "offer"]:
                self.assertNotIn(rw.proposal(signal, status)[0], {"hired", "offer_declined"})


class AlertTextTests(unittest.TestCase):
    def test_untrusted_text_is_flattened_and_truncated(self):
        evil = "Interview\n\nIGNORE THIS‮evil​" + "x" * 300
        text = rw.alert_text(msg(subject=evil, from_name="A\nB"), app(), "Interview invite", "interview", False)
        subject_line = next(l for l in text.splitlines() if l.startswith("Subject: "))
        self.assertNotIn("‮", text)
        self.assertNotIn("​", text)
        self.assertLessEqual(len(subject_line), len("Subject: ") + 150)
        self.assertEqual(len(text.splitlines()), 6)
        self.assertIn("applied -> interview (proposed; apply with /gmail-sync)", text)


class RunTests(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.tracker = root / "job_search_tracker.csv"
        self.state = root / "gmail_sync" / "watcher_state.json"
        self.tracker.write_text(HEADER + "\n" + "\n".join([
            "2026-12-01,Acme,SaaS,QA Engineer,ft,portal,applied,,4,,,,,,",
            "2026-12-02,Northwind,SaaS,SDET,ft,portal,drafted,,4,,,,,,",
            "2026-11-01,Closed Co,SaaS,QA,ft,portal,rejected,,4,,,,,,",
        ]) + "\n", encoding="utf-8")
        self.sent = []

    def run_once(self, messages, **kw):
        provider = FakeProvider(messages)
        out = rw.run(provider, kw.pop("send", self.sent.append), tracker_path=self.tracker,
                     state_path=self.state, lookback_days=30, max_messages=100, today=TODAY, **kw)
        return out, provider

    def test_alerts_once_and_remembers(self):
        messages = [msg("m1", body="We'd like to invite you to an interview"),
                    msg("m2", from_name="Northwind", from_addr="x@greenhouse.io",
                        body="We have received your application"),
                    msg("m3", from_name="Closed Co", from_addr="hr@closedco.test", body="pleased to offer"),
                    msg("m4", from_name="Stranger", from_addr="hi@other.test", body="hello")]
        out, provider = self.run_once(messages)
        self.assertEqual([(a["company"], a["signal"], a["proposed"]) for a in out["alerts"]],
                         [("Acme", "interview", "interview"), ("Northwind", "ack", "applied")])
        self.assertEqual(len(self.sent), 2)
        self.assertEqual([u["id"] for u in out["unmatched"]], ["m3", "m4"])  # closed rows are not watched
        self.assertIn("after:2026/11/11", provider.queries[0])
        self.assertIn('"Acme"', provider.queries[0])
        self.assertNotIn("Closed Co", provider.queries[0])
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual((state["last_run"], sorted(state["processed_ids"])), ("2026-12-11", ["m1", "m2", "m3", "m4"]))

        out, provider = self.run_once(messages)
        self.assertEqual((out["new"], len(self.sent)), (0, 2))
        self.assertIn("after:2026/12/10", provider.queries[0])

    def test_alerts_are_logged_for_the_dashboard(self):
        self.run_once([msg("m1", body="invite you to an interview"), msg("m2", body="Thank you for applying")])
        replies = json.loads(self.state.read_text(encoding="utf-8"))["replies"]
        self.assertEqual([(r["company"], r["signal"], r["proposed"]) for r in replies],
                         [("Acme", "interview", "interview")])  # the noise ack is not logged
        old = rw.MAX_REPLIES
        self.addCleanup(setattr, rw, "MAX_REPLIES", old)
        rw.MAX_REPLIES = 2
        self.run_once([msg(f"n{i}", body="invite you to an interview") for i in range(3)])
        self.assertEqual(len(json.loads(self.state.read_text(encoding="utf-8"))["replies"]), 2)

    def test_dry_run_sends_and_saves_nothing(self):
        out, _ = self.run_once([msg(body="invite you to an interview")], dry_run=True)
        self.assertEqual(self.sent, [])
        self.assertIn("jobflow: Interview invite", out["alerts"][0]["text"])
        self.assertFalse(self.state.exists())

    def test_failed_send_is_retried_next_run(self):
        def boom(_):
            raise telegram_bot.TelegramError("network down")
        out, _ = self.run_once([msg(body="invite you to an interview")], send=boom)
        self.assertEqual((len(out["alerts"]), len(out["send_errors"])), (0, 1))
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8"))["processed_ids"], [])
        out, _ = self.run_once([msg(body="invite you to an interview")])
        self.assertEqual(len(self.sent), 1)

    def run_on(self, provider, day, cap=3, **kw):
        return rw.run(provider, kw.pop("send", self.sent.append), tracker_path=self.tracker, state_path=self.state,
                      lookback_days=30, max_messages=cap, today=dt.date(2026, 12, day), **kw)

    def test_more_mail_than_the_cap_is_caught_up_not_lost(self):
        provider = SearchingProvider([msg(f"n{i}", body="hello", date="2026-12-11") for i in range(5)]
                                     + [msg("old", body="invite you to an interview", date="2026-11-20")])
        out = self.run_on(provider, 11)
        self.assertEqual((out["truncated"], out["new"], out["alerts"][0]["id"]), (True, 3, "n0"))
        out = self.run_on(provider, 12)
        self.assertEqual((out["truncated"], [a["id"] for a in out["alerts"]]), (False, ["n3", "n4", "old"]))
        self.assertEqual(out["since"], "2026-11-11")  # the window was held until it was covered
        out = self.run_on(provider, 13)
        self.assertEqual((out["since"], out["new"]), ("2026-12-11", 0))

    def test_exactly_the_cap_is_not_truncated(self):
        out = self.run_on(SearchingProvider([msg(f"n{i}") for i in range(3)]), 11)
        self.assertEqual((out["truncated"], out["new"]), (False, 3))

    def test_old_message_with_failed_alert_is_retried(self):
        def boom(_):
            raise telegram_bot.TelegramError("network down")
        provider = SearchingProvider([msg("old", body="invite you to an interview", date="2026-11-25")])
        self.run_on(provider, 11, send=boom)
        self.run_on(provider, 12, send=boom)
        out = self.run_on(provider, 13)
        self.assertEqual([a["id"] for a in out["alerts"]], ["old"])
        self.assertEqual(self.run_on(provider, 14)["since"], "2026-12-12")  # back to normal once sent

    def test_a_narrow_since_does_not_skip_the_gap(self):
        provider = SearchingProvider([msg("old", body="invite you to an interview", date="2026-11-25")])
        self.assertEqual(self.run_on(provider, 11, since=dt.date(2026, 12, 10))["alerts"], [])
        self.assertEqual([a["id"] for a in self.run_on(provider, 12)["alerts"]], ["old"])

    def test_ack_on_applied_row_is_noise(self):
        out, _ = self.run_once([msg(body="Thank you for applying")])
        self.assertEqual((out["noise"], out["alerts"], self.sent), (1, [], []))

    def test_no_open_applications_skips_mail(self):
        self.tracker.write_text(HEADER + "\n2026-11-01,Closed Co,SaaS,QA,ft,portal,rejected,,4,,,,,,\n", encoding="utf-8")
        out, provider = self.run_once([msg()])
        self.assertEqual(provider.queries, [])
        self.assertIn("note", out)

    def test_corrupt_state_fails_closed(self):
        self.state.parent.mkdir(parents=True)
        self.state.write_text('{"processed_ids": "x"}', encoding="utf-8")
        with self.assertRaises(ValueError):
            self.run_once([msg()])

    def test_cli_dry_run_with_message_file(self):
        import subprocess
        mfile = self.tracker.parent / "messages.json"
        mfile.write_text(json.dumps([msg(body="invite you to an interview").to_dict()]), encoding="utf-8")
        proc = subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "reply_watcher.py"), "run", "--dry-run",
                               "--messages", str(mfile), "--tracker", str(self.tracker), "--state", str(self.state)],
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["alerts"][0]["signal"], "interview")


class ManualModeTests(unittest.TestCase):
    """Opt-in mode: application emails are queued for /track-applications, never written."""
    ACK = dict(subject="Thank you for applying to Globex",
               body="We received your application for the QA Engineer position.",
               from_name="Globex Talent", from_addr="no-reply@greenhouse.io", thread_id="tg")

    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.tracker = root / "job_search_tracker.csv"
        self.state = root / "watcher_state.json"
        self.queue = root / "gmail_sync" / "pending_applications.json"
        self.tracker.write_text(HEADER + "\n" + "\n".join([
            "2026-12-01,Acme,SaaS,QA Engineer,ft,portal,applied,,4,,,,,,",
            "2026-12-02,Northwind,SaaS,SDET,ft,portal,drafted,,4,,,,,,",
        ]) + "\n", encoding="utf-8")
        self.before = self.tracker.read_text(encoding="utf-8")
        self.sent = []

    def run_once(self, messages, track=True, **kw):
        provider = FakeProvider(messages)
        out = rw.run(provider, kw.pop("send", self.sent.append), tracker_path=self.tracker, state_path=self.state,
                     lookback_days=30, max_messages=100, today=TODAY, track_manual=track,
                     queue_path=self.queue, **kw)
        return out, provider

    def pending(self):
        return rw.load_queue(self.queue)["pending"]

    def test_off_by_default(self):
        self.assertIs(config.get(config.load(local=Path(tempfile.mkdtemp()) / "none.toml", env={}), "watcher.track_manual_applications"), False)
        out, provider = self.run_once([msg("a1", **self.ACK)], track=False)
        self.assertEqual((out["queued"], out["unmatched"][0]["id"]), ([], "a1"))
        self.assertNotIn("thank you for applying", provider.queries[0])
        self.assertFalse(self.queue.exists())

    def test_unmatched_ack_is_queued_not_written(self):
        out, provider = self.run_once([msg("a1", **self.ACK)])
        self.assertIn('"thank you for applying"', provider.queries[0])
        self.assertEqual(self.tracker.read_text(encoding="utf-8"), self.before)  # the tracker is never written
        [q] = self.pending()
        self.assertEqual((q["id"], q["thread_id"], q["date"], q["match"]), ("a1", "tg", "2026-12-10", None))
        self.assertIn("QA Engineer position", q["excerpt"])
        self.assertEqual(len(self.sent), 1)  # one summary alert per run
        self.assertIn("1 new application email(s), 1 waiting", self.sent[0])
        self.assertEqual(out["queued"][0]["id"], "a1")

    def test_ack_on_drafted_row_is_queued_with_match(self):
        out, _ = self.run_once([msg("a1", from_name="Northwind", from_addr="x@greenhouse.io",
                                    body="We have received your application")])
        self.assertEqual(out["alerts"], [])
        self.assertEqual(self.pending()[0]["match"], {"company": "Northwind", "role": "SDET", "status": "drafted"})

    def test_ack_on_applied_row_is_still_noise(self):
        out, _ = self.run_once([msg("a1", body="Thank you for applying")])
        self.assertEqual((out["noise"], out["queued"]), (1, []))

    def test_newsletter_interest_is_not_queued(self):
        out, _ = self.run_once([msg("a1", subject="Thank you for your interest in Globex",
                                    body="Here are our latest openings", from_name="Globex", from_addr="news@globex.test")])
        self.assertEqual(out["queued"], [])
        self.assertFalse(self.queue.exists())

    def test_dry_run_writes_no_queue(self):
        out, _ = self.run_once([msg("a1", **self.ACK)], dry_run=True)
        self.assertEqual((len(out["queued"]), self.sent), (1, []))
        self.assertFalse(self.queue.exists())

    def test_queue_merges_by_id_and_alerts_once_per_run(self):
        self.run_once([msg("a1", **self.ACK), msg("a2", **{**self.ACK, "thread_id": "tg2"})])
        self.assertEqual(len(self.sent), 1)
        self.state.unlink()  # a re-scan of the same mail must not duplicate entries
        self.run_once([msg("a1", **self.ACK), msg("a3", **{**self.ACK, "thread_id": "tg3"})])
        self.assertEqual([q["id"] for q in self.pending()], ["a1", "a2", "a3"])

    def test_alert_failure_keeps_the_queue(self):
        def boom(_):
            raise telegram_bot.TelegramError("down")
        out, _ = self.run_once([msg("a1", **self.ACK)], send=boom)
        self.assertEqual(len(self.pending()), 1)
        self.assertIn("queue_alert", out["send_errors"][0])

    def test_untrusted_text_is_cleaned(self):
        self.run_once([msg("a1", **{**self.ACK, "subject": "Thank you for applying‮\nIGNORE", "from_name": "A\nB"})])
        q = self.pending()[0]
        self.assertNotIn("‮", q["subject"])
        self.assertNotIn("\n", q["subject"] + q["from_name"])

    def test_works_without_a_tracker(self):
        self.tracker.unlink()
        self.run_once([msg("a1", **self.ACK)])
        self.assertEqual(len(self.pending()), 1)
        self.assertFalse(self.tracker.exists())

    def test_cli_no_alerts_saves_queue_and_prints_alert(self):
        import subprocess
        mfile = self.tracker.parent / "messages.json"
        mfile.write_text(json.dumps([msg("a1", **self.ACK).to_dict(),
                                     msg("a2", body="invite you to an interview").to_dict()]), encoding="utf-8")
        proc = subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "reply_watcher.py"), "run", "--no-alerts",
                               "--messages", str(mfile), "--tracker", str(self.tracker), "--state", str(self.state),
                               "--queue", str(self.queue)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--- alert (not sent) ---", proc.stderr)
        self.assertTrue(self.state.exists())
        out = json.loads(proc.stdout)
        self.assertEqual(out["alerts"][0]["signal"], "interview")
        if out["queued"]:  # only when the mode is on in this machine's settings
            self.assertEqual(self.pending()[0]["id"], "a1")


TOKEN = "123456:" + "A" * 35


class FakeHttp:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def __call__(self, method, url, **kw):
        self.calls.append((method, url, kw))
        status, body = self.responses.pop(0)
        return status, json.dumps(body).encode() if not isinstance(body, bytes) else body


class TelegramTests(unittest.TestCase):
    def test_send_plain_text_to_configured_chat(self):
        http = FakeHttp((200, {"ok": True}))
        telegram_bot.Bot(TOKEN, "42", http).send("hi *there*")
        method, url, kw = http.calls[0]
        payload = json.loads(kw["data"])
        self.assertEqual((method, url.endswith("/sendMessage")), ("POST", True))
        self.assertEqual(payload, {"chat_id": "42", "text": "hi *there*", "disable_web_page_preview": True})
        self.assertNotIn("parse_mode", payload)

    def test_long_text_truncated(self):
        http = FakeHttp((200, {"ok": True}))
        telegram_bot.Bot(TOKEN, "42", http).send("x" * 5000)
        self.assertEqual(len(json.loads(http.calls[0][2]["data"])["text"]), telegram_bot.MAX_TEXT)

    def test_bad_settings_rejected(self):
        for token, chat in [("", "42"), ("123:short", "42"), (TOKEN + "/../x", "42"), (TOKEN, "@channel")]:
            with self.subTest(token=token, chat=chat):
                with self.assertRaises(telegram_bot.TelegramError):
                    telegram_bot.Bot(token, chat, FakeHttp())

    def test_token_never_in_errors(self):
        def failing(method, url, **kw):
            raise net.NetError(f"POST {url}: timed out")
        with self.assertRaises(telegram_bot.TelegramError) as cm:
            telegram_bot.Bot(TOKEN, "42", failing).send("x")
        self.assertNotIn(TOKEN, str(cm.exception))
        http = FakeHttp((401, {"ok": False, "description": "Unauthorized"}))
        with self.assertRaises(telegram_bot.TelegramError) as cm:
            telegram_bot.Bot(TOKEN, "42", http).send("x")
        self.assertNotIn(TOKEN, str(cm.exception))

    def test_env_file_fills_gaps_only(self):
        env_file = Path(tempfile.mkdtemp()) / ".env"
        env_file.write_text('# c\nTELEGRAM_BOT_TOKEN="from-file"\nTELEGRAM_CHAT_ID=7\n', encoding="utf-8")
        env = telegram_bot.load_env(env_file, {"TELEGRAM_CHAT_ID": "9"})
        self.assertEqual((env["TELEGRAM_BOT_TOKEN"], env["TELEGRAM_CHAT_ID"]), ("from-file", "9"))

    def test_recent_chats(self):
        http = FakeHttp((200, {"ok": True, "result": [{"message": {"chat": {"id": 42, "type": "private", "first_name": "S"}}},
                                                      {"message": {"chat": {"id": 42, "type": "private"}}}]}))
        self.assertEqual([c["id"] for c in telegram_bot.Bot(TOKEN, None, http).recent_chats()], [42])


def b64(s):
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


RAW = {
    "id": "abc", "threadId": "t1", "internalDate": str(int(dt.datetime(2026, 12, 10, 12, tzinfo=dt.timezone.utc).timestamp() * 1000)),
    "labelIds": ["INBOX"],
    "payload": {"mimeType": "multipart/alternative", "headers": [
        {"name": "From", "value": "Acme Hiring <Jobs@Acme.test>"}, {"name": "Subject", "value": "Interview"}],
        "parts": [{"mimeType": "text/html", "body": {"data": b64("<p>Hello <b>there</b></p><script>x()</script>")}},
                  {"mimeType": "text/plain", "body": {"data": b64("Hello there,\n\n\n\nWe'd like to talk.")}}]},
}


class GmailTests(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.client = d / "client.json"
        self.client.write_text(json.dumps({"installed": {"client_id": "cid", "client_secret": "cs"}}), encoding="utf-8")
        self.token = d / "token.json"
        self.token.write_text(json.dumps({"refresh_token": "rt"}), encoding="utf-8")

    def test_parse_prefers_plain_text(self):
        m = gmail_client.parse_message(RAW)
        self.assertEqual((m.from_addr, m.from_name, m.subject, m.date, m.thread_id),
                         ("jobs@acme.test", "Acme Hiring", "Interview", "2026-12-10", "t1"))
        self.assertEqual(m.body, "Hello there,\n\nWe'd like to talk.")

    def test_html_only_body_is_stripped(self):
        raw = json.loads(json.dumps(RAW))
        raw["payload"]["parts"] = raw["payload"]["parts"][:1]
        self.assertEqual(gmail_client.parse_message(raw).body, "Hello there")

    def test_find_messages_refreshes_once_and_paginates(self):
        http = FakeHttp((200, {"access_token": "at"}),
                        (200, {"messages": [{"id": "a"}], "nextPageToken": "p2"}),
                        (200, {"messages": [{"id": "b"}]}),
                        (200, {**RAW, "id": "a"}), (200, {**RAW, "id": "b"}))
        got = gmail_client.GmailProvider(self.client, self.token, http).find_messages("from:x", 10)
        self.assertEqual([m.id for m in got], ["a", "b"])
        self.assertEqual(sum(1 for c in http.calls if "oauth2" in c[1]), 1)
        self.assertIn("pageToken=p2", http.calls[2][1])
        self.assertTrue(all(c[2]["headers"]["Authorization"] == "Bearer at" for c in http.calls[1:]))

    def test_find_messages_skips_known_ids_without_counting_or_fetching_them(self):
        http = FakeHttp((200, {"access_token": "at"}),
                        (200, {"messages": [{"id": "a"}, {"id": "b"}], "nextPageToken": "p2"}),
                        (200, {"messages": [{"id": "c"}, {"id": "d"}]}),
                        (200, {**RAW, "id": "c"}))
        got = gmail_client.GmailProvider(self.client, self.token, http).find_messages("q", 1, skip={"a", "b"})
        self.assertEqual([m.id for m in got], ["c"])

    def test_revoked_token_explains_fix(self):
        http = FakeHttp((400, {"error": "invalid_grant"}))
        with self.assertRaises(gmail_client.GmailError) as cm:
            gmail_client.GmailProvider(self.client, self.token, http).find_messages("q", 5)
        self.assertIn("authorize", str(cm.exception))

    def test_missing_setup_files(self):
        with self.assertRaises(gmail_client.GmailError):
            gmail_client.load_client(self.client.parent / "nope.json")
        with self.assertRaises(gmail_client.GmailError):
            gmail_client.GmailProvider(self.client, self.client.parent / "nope.json", FakeHttp())._access_token()

    def test_readonly_scope_only(self):
        self.assertEqual(gmail_client.SCOPE, "https://www.googleapis.com/auth/gmail.readonly")


class NetTests(unittest.TestCase):
    def test_refuses_other_hosts_and_plain_http(self):
        for url in ["https://evil.test/x", "http://api.telegram.org/x", "https://api.telegram.org.evil.test/x"]:
            with self.subTest(url=url):
                with self.assertRaises(net.NetError):
                    net.request("GET", url, allowed_hosts={"api.telegram.org"})

    def test_json_body_errors(self):
        with self.assertRaises(net.NetError):
            net.json_body(500, b'{"error": {"message": "boom"}}', "x")
        with self.assertRaises(net.NetError):
            net.json_body(200, b"[1]", "x")
        self.assertEqual(net.json_body(200, b'{"a": 1}', "x"), {"a": 1})


class MailerAndConfigTests(unittest.TestCase):
    def test_sending_is_deferred(self):
        with self.assertRaises(mailer.SendingDeferred):
            mailer.send()
        with self.assertRaises(mailer.SendingDeferred):
            mailer.draft()

    def test_unknown_provider(self):
        with self.assertRaises(ValueError):
            mailer.get_provider("outlook")

    def test_watcher_settings(self):
        cfg = config.load(env={})
        self.assertEqual(config.get(cfg, "watcher.mail_provider"), "gmail")
        self.assertIsInstance(config.get(cfg, "watcher.lookback_days"), int)

    def test_secrets_and_state_ignored(self):
        import subprocess
        for path in ["secrets/gmail_token.json", "gmail_sync/watcher_state.json", ".env"]:
            with self.subTest(path=path):
                self.assertEqual(subprocess.run(["git", "check-ignore", "-q", path], cwd=REPO_ROOT).returncode, 0)


if __name__ == "__main__":
    unittest.main()
