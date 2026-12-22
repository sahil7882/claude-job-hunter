"""Tests for the public/private split: tools/init_profile.py and tools/privacy_check.py."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import init_profile  # noqa: E402
import privacy_check  # noqa: E402

HAS_GIT = shutil.which("git") is not None

PROFILE = """# Candidate profile (private)

## Candidate Profile

### Identity
- **Name:** Jane Example
- **Location:** Somewhere
- **Contact:** jane.example@mail.test | +44 7700 900123 | https://www.linkedin.com/in/jane-example-123 (no GitHub)
"""


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


class InitProfileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for rel in init_profile.PROFILE_FILES:
            t = self.tmp / init_profile.TEMPLATE_DIR / rel
            t.parent.mkdir(parents=True, exist_ok=True)
            t.write_text(f"template {rel}\n", encoding="utf-8")

    def test_every_profile_file_has_a_shipped_template(self):
        for rel in init_profile.PROFILE_FILES:
            self.assertTrue((REPO / init_profile.TEMPLATE_DIR / rel).is_file(), rel)

    def test_copies_missing_files(self):
        res = init_profile.init(self.tmp)
        self.assertEqual(sorted(res["created"]), sorted(init_profile.PROFILE_FILES))
        self.assertEqual((self.tmp / "CLAUDE.local.md").read_text(encoding="utf-8"), "template CLAUDE.local.md\n")

    def test_never_overwrites_existing_profile(self):
        (self.tmp / "CLAUDE.local.md").write_text("mine", encoding="utf-8")
        res = init_profile.init(self.tmp)
        self.assertIn("CLAUDE.local.md", res["existing"])
        self.assertEqual((self.tmp / "CLAUDE.local.md").read_text(encoding="utf-8"), "mine")

    def test_check_mode_changes_nothing_and_exits_1(self):
        code = init_profile.main(["--check", "--root", str(self.tmp)])
        self.assertEqual(code, 1)
        self.assertFalse((self.tmp / "CLAUDE.local.md").exists())

    def test_missing_template_exits_2(self):
        (self.tmp / init_profile.TEMPLATE_DIR / "CLAUDE.local.md").unlink()
        self.assertEqual(init_profile.main(["--root", str(self.tmp)]), 2)


class TemplatesAreGenericTests(unittest.TestCase):
    def test_local_template_has_placeholders_only(self):
        text = (REPO / init_profile.TEMPLATE_DIR / "CLAUDE.local.md").read_text(encoding="utf-8")
        self.assertIn("[YOUR_NAME]", text)
        self.assertEqual(privacy_check.profile_terms_from_text(text), [])

    def test_claude_md_holds_no_profile(self):
        text = (REPO / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertNotIn("- **Name:**", text)
        self.assertNotIn("- **Contact:**", text)


@unittest.skipUnless(HAS_GIT, "git not installed")
class RepoIgnoresProfileTests(unittest.TestCase):
    def test_every_profile_file_is_gitignored(self):
        for rel in init_profile.PROFILE_FILES:
            r = subprocess.run(["git", "check-ignore", "-q", "--no-index", rel], cwd=REPO)
            self.assertEqual(r.returncode, 0, f"{rel} must be gitignored")

    def test_personal_folders_are_allowlisted(self):
        cases = {
            "cv/anything.pdf": True, "cv/main_acme_qa.tex": True,
            "cover_letters/cover_acme_qa.tex": True, "cover_letters/notes.md": True,
            "documents/applications/acme_qa/outcome.md": True, "documents/new.txt": True,
            "private/plan.md": True,
            "cover_letters/cover.cls": False, "cover_letters/cover_example.tex": False,
            "documents/README.md": False, "templates/profile/CLAUDE.local.md": False,
        }
        for rel, ignored in cases.items():
            r = subprocess.run(["git", "check-ignore", "-q", "--no-index", rel], cwd=REPO)
            self.assertEqual(r.returncode == 0, ignored, rel)


class TermsTests(unittest.TestCase):
    def test_terms_from_identity(self):
        terms = privacy_check.profile_terms_from_text(PROFILE)
        self.assertIn("Jane Example", terms)
        self.assertIn("jane.example@mail.test", terms)
        self.assertIn("+44 7700 900123", terms)
        self.assertIn("7700900123", terms)  # phone without spaces or country code
        self.assertIn("linkedin.com/in/jane-example-123", terms)

    def test_placeholders_and_short_terms_skipped(self):
        text = "- **Name:** [YOUR_NAME]\n- **Contact:** [YOUR_EMAIL] | Bob\n"
        self.assertEqual(privacy_check.profile_terms_from_text(text), [])


@unittest.skipUnless(HAS_GIT, "git not installed")
class ScanTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        _git(self.root, "init", "-q")
        (self.root / ".gitignore").write_text("CLAUDE.local.md\nprivate/\ncv/*\n.claude/\n", encoding="utf-8")
        (self.root / "CLAUDE.local.md").write_text(PROFILE, encoding="utf-8")
        (self.root / "cv").mkdir()
        (self.root / "cv" / "main_example.tex").write_text("Jane Example", encoding="utf-8")
        (self.root / "README.md").write_text("A generic readme\n", encoding="utf-8")
        # the profile-file ignore check needs every path ignored; .claude/ and cv/* cover them here
        (self.root / "templates").mkdir()

    def run_check(self, *args):
        return privacy_check.main(["--root", str(self.root), *args])

    def test_clean_repo_passes(self):
        self.assertEqual(self.run_check(), 0)

    def test_leak_in_untracked_file_fails(self):
        (self.root / "notes.md").write_text("call me on 7700900123\n", encoding="utf-8")
        self.assertEqual(self.run_check(), 1)

    def test_leak_in_ignored_file_is_fine(self):
        (self.root / "private").mkdir()
        (self.root / "private" / "plan.md").write_text("Jane Example\n", encoding="utf-8")
        self.assertEqual(self.run_check(), 0)

    def test_extra_terms_file(self):
        (self.root / "private").mkdir()
        (self.root / "private" / "privacy-terms.txt").write_text("# employer\nAcme Widgets\n", encoding="utf-8")
        (self.root / "README.md").write_text("Worked at acme widgets\n", encoding="utf-8")
        self.assertEqual(self.run_check(), 1)

    def test_staged_mode_scans_only_staged(self):
        (self.root / "notes.md").write_text("jane.example@mail.test\n", encoding="utf-8")
        _git(self.root, "add", "README.md")
        self.assertEqual(self.run_check("--staged"), 0)
        _git(self.root, "add", "notes.md")
        self.assertEqual(self.run_check("--staged"), 1)

    def test_staged_version_is_scanned_not_the_file_on_disk(self):
        notes = self.root / "notes.md"
        notes.write_text("Jane Example\n", encoding="utf-8")
        _git(self.root, "add", "notes.md")
        notes.write_text("clean\n", encoding="utf-8")
        self.assertEqual(self.run_check("--staged"), 1)
        self.assertEqual(self.run_check(), 1)  # the default mode covers what is staged too
        notes.unlink()
        self.assertEqual(self.run_check("--staged"), 1)

    def test_unstaged_edit_does_not_fail_staged_mode(self):
        notes = self.root / "notes.md"
        notes.write_text("clean\n", encoding="utf-8")
        _git(self.root, "add", "notes.md")
        notes.write_text("Jane Example\n", encoding="utf-8")
        self.assertEqual(self.run_check("--staged"), 0)
        self.assertEqual(self.run_check(), 1)

    def test_personal_data_in_a_file_name_fails(self):
        (self.root / "cv_jane-example.md").write_text("clean\n", encoding="utf-8")
        self.assertEqual(self.run_check(), 1)
        _git(self.root, "add", "cv_jane-example.md")
        self.assertEqual(self.run_check("--staged"), 1)

    def test_non_ascii_file_name_is_scanned(self):
        (self.root / "r\u00e9sum\u00e9_\u0a97.md").write_text("Jane Example\n", encoding="utf-8")
        self.assertEqual(self.run_check(), 1)
        _git(self.root, "add", "-A")
        self.assertEqual(self.run_check("--staged"), 1)

    def test_other_text_encodings_are_scanned(self):
        # PowerShell's ">" can write UTF-16; one odd byte must not hide a whole file
        for name, data in {"a.txt": "Jane Example".encode("utf-16"), "b.txt": b"caf\xe9 Jane Example"}.items():
            with self.subTest(name=name):
                (self.root / name).write_bytes(data)
                self.assertEqual(self.run_check(), 1)
                (self.root / name).unlink()

    def _commit(self, message):
        _git(self.root, "add", "-A")
        _git(self.root, "-c", "user.name=dev", "-c", "user.email=dev@noreply.test", "commit", "-q",
             "--allow-empty", "-m", message)

    def test_range_scans_messages_and_content_of_each_commit(self):
        self._commit("start")
        _git(self.root, "tag", "base")
        self._commit("tidy up")
        self.assertEqual(self.run_check("--range", "base..HEAD"), 0)
        self._commit("notes from Jane Example")
        self.assertEqual(self.run_check("--range", "base..HEAD"), 1)
        self.assertEqual(self.run_check("--range", "HEAD~1..HEAD~1"), 0)  # nothing to push

    def test_range_finds_data_added_then_removed(self):
        self._commit("start")
        _git(self.root, "tag", "base")
        (self.root / "notes.md").write_text("Jane Example\n", encoding="utf-8")
        self._commit("add notes")
        (self.root / "notes.md").unlink()
        self._commit("remove notes")
        self.assertEqual(self.run_check(), 0)
        self.assertEqual(self.run_check("--range", "base..HEAD"), 1)

    def test_bad_range_is_an_error_not_a_pass(self):
        self._commit("start")
        self.assertEqual(self.run_check("--range", "nope..HEAD"), 2)

    def test_profile_file_not_ignored_fails(self):
        (self.root / ".gitignore").write_text("private/\ncv/*\n.claude/\n", encoding="utf-8")
        self.assertEqual(self.run_check(), 1)

    def test_no_terms_exits_2(self):
        (self.root / "CLAUDE.local.md").unlink()
        self.assertEqual(self.run_check(), 2)


if __name__ == "__main__":
    unittest.main()
