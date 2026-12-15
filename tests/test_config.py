"""tools/config.py: committed defaults, local override, env override, fail-closed typing."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

import config  # noqa: E402

BASE = """
[submit]
auto_submit = false
supported_ats = ["greenhouse.io"]

[outreach]
daily_send_limit = 25
"""


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.defaults = self.tmp / "settings.toml"
        self.defaults.write_text(BASE, encoding="utf-8")
        self.local = self.tmp / "settings.local.toml"

    def load(self, env=None):
        return config.load(self.defaults, self.local, env or {})

    def test_committed_default_is_manual_submit(self):
        cfg = config.load(env={})
        self.assertIs(config.get(cfg, "submit.auto_submit"), False)

    def test_defaults_load(self):
        cfg = self.load()
        self.assertIs(cfg["submit"]["auto_submit"], False)
        self.assertEqual(cfg["outreach"]["daily_send_limit"], 25)

    def test_local_file_overrides_defaults(self):
        self.local.write_text("[submit]\nauto_submit = true\n", encoding="utf-8")
        self.assertIs(self.load()["submit"]["auto_submit"], True)

    def test_env_overrides_local(self):
        self.local.write_text("[submit]\nauto_submit = true\n", encoding="utf-8")
        cfg = self.load({"JOBFLOW_AUTO_SUBMIT": "false"})
        self.assertIs(cfg["submit"]["auto_submit"], False)

    def test_env_boolean_words(self):
        for word, want in [("true", True), ("1", True), ("YES", True), ("on", True),
                           ("false", False), ("0", False), ("no", False), (" Off ", False)]:
            with self.subTest(word=word):
                cfg = self.load({"JOBFLOW_AUTO_SUBMIT": word})
                self.assertIs(cfg["submit"]["auto_submit"], want)

    def test_typo_never_turns_auto_submit_on(self):
        for word in ["ture", "", "enabled", "2"]:
            with self.subTest(word=word):
                with self.assertRaises(config.ConfigError):
                    self.load({"JOBFLOW_AUTO_SUBMIT": word})

    def test_local_unknown_key_rejected(self):
        self.local.write_text("[submit]\nauto_sumbit = true\n", encoding="utf-8")
        with self.assertRaises(config.ConfigError):
            self.load()

    def test_local_unknown_section_rejected(self):
        self.local.write_text("[sbumit]\nauto_submit = true\n", encoding="utf-8")
        with self.assertRaises(config.ConfigError):
            self.load()

    def test_local_wrong_type_rejected(self):
        self.local.write_text('[outreach]\ndaily_send_limit = "lots"\n', encoding="utf-8")
        with self.assertRaises(config.ConfigError):
            self.load()

    def test_invalid_toml_rejected(self):
        self.local.write_text("[submit\n", encoding="utf-8")
        with self.assertRaises(config.ConfigError):
            self.load()

    def test_get_unknown_key(self):
        with self.assertRaises(config.ConfigError):
            config.get(self.load(), "submit.nope")
        with self.assertRaises(config.ConfigError):
            config.get(self.load(), "submit")

    def run_cli(self, *args, env_extra=None):
        import os
        env = {k: v for k, v in os.environ.items() if not k.startswith("JOBFLOW_")}
        env.update(env_extra or {})
        return subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "config.py"), *args],
                              capture_output=True, text=True, encoding="utf-8", env=env)

    def test_cli_get_prints_lowercase_boolean(self):
        proc = self.run_cli("get", "submit.auto_submit")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "false")

    def test_cli_env_override(self):
        proc = self.run_cli("get", "submit.auto_submit", env_extra={"JOBFLOW_AUTO_SUBMIT": "true"})
        self.assertEqual(proc.stdout.strip(), "true")

    def test_cli_bad_env_exits_2(self):
        proc = self.run_cli("get", "submit.auto_submit", env_extra={"JOBFLOW_AUTO_SUBMIT": "maybe"})
        self.assertEqual(proc.returncode, 2)
        self.assertIn("JOBFLOW_AUTO_SUBMIT", proc.stderr)

    def test_cli_unknown_key_exits_2(self):
        self.assertEqual(self.run_cli("get", "submit.nope").returncode, 2)


if __name__ == "__main__":
    unittest.main()
