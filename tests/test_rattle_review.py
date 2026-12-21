import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rattle_review.cli import main  # noqa: E402
from rattle_review.review import review_diff  # noqa: E402

FIX = ROOT / "tests" / "fixtures"


class TestReview(unittest.TestCase):
    def test_weakening_categories(self):
        findings = review_diff((FIX / "weakening.diff").read_text())
        cats = {f.category for f in findings}
        self.assertIn("contract-changed", cats)
        self.assertIn("contract-decorator-removed", cats)
        self.assertIn("assert-removed", cats)
        self.assertIn("skip-added", cats)
        self.assertIn("deleted-test-file", cats)
        self.assertIn("threshold-lowered", cats)
        self.assertIn("removed-evidence", cats)

    def test_clean_diff_passes(self):
        self.assertEqual(review_diff((FIX / "clean.diff").read_text()), [])

    def test_contract_removed_without_replacement(self):
        diff = (
            "diff --git a/contracts/auth.md b/contracts/auth.md\n"
            "--- a/contracts/auth.md\n+++ b/contracts/auth.md\n"
            "@@ -1,2 +1,1 @@\n"
            "-Ensures: expired tokens are always rejected\n"
            " # Auth\n")
        cats = [f.category for f in review_diff(diff)]
        self.assertEqual(cats, ["contract-removed"])

    def test_xfail_and_unittest_skip(self):
        diff = (
            "diff --git a/tests/test_x.py b/tests/test_x.py\n"
            "--- a/tests/test_x.py\n+++ b/tests/test_x.py\n"
            "@@ -1,1 +1,3 @@\n"
            "+@pytest.mark.xfail\n"
            "+@unittest.skip('later')\n"
            " def test_x(): pass\n")
        cats = [f.category for f in review_diff(diff)]
        self.assertEqual(cats, ["skip-added", "skip-added"])

    def test_cli_exit_codes_and_json(self):
        self.assertEqual(
            main(["--diff-file", str(FIX / "weakening.diff")]), 1)
        self.assertEqual(
            main(["--diff-file", str(FIX / "clean.diff")]), 0)
        self.assertEqual(main(["--diff-file", "/nonexistent.diff"]), 2)

    def test_missing_diff_file_suggests_stdin(self):
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "missing.diff"
            proc = subprocess.run(
                [sys.executable, "-m", "rattle_review", "--json",
                 "--diff-file", str(missing)],
                cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertIn("missing.diff", proc.stderr)
        self.assertIn("--diff-file -", proc.stderr)

    def test_git_diff_failure_suggests_checking_base(self):
        with tempfile.TemporaryDirectory() as td:
            subprocess.run(["git", "init", "-q", td], check=True)
            proc = subprocess.run(
                [sys.executable, "-m", "rattle_review", "--base", "missing-ref"],
                cwd=td, env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT)},
                capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertIn("missing-ref...HEAD", proc.stderr)
        self.assertIn("--base", proc.stderr)

    def test_diff_read_error_hints(self):
        cases = [
            (["--diff-file", "-"], OSError("pipe failed"),
             "--diff-file FILE", "--diff-file -"),
            ([], FileNotFoundError("missing git"), "PATH", "--base"),
            ([], PermissionError("cannot execute git"), "execute", "PATH"),
        ]
        for args, error, expected, misleading in cases:
            with self.subTest(error=error):
                out, err = io.StringIO(), io.StringIO()
                with patch("rattle_review.cli._get_diff", side_effect=error), \
                        redirect_stdout(out), redirect_stderr(err):
                    self.assertEqual(main(args + ["--json"]), 2)
                self.assertEqual(out.getvalue(), "")
                self.assertIn(str(error), err.getvalue())
                hint = err.getvalue().split("Hint: ")[-1]
                self.assertIn(expected, hint)
                self.assertNotIn(misleading, hint)

    def test_allow_with_reason(self):
        with tempfile.TemporaryDirectory() as td:
            reason = Path(td) / "reason.txt"
            reason.write_text("Contract moved to specs/money.md, PR #12.\n")
            self.assertEqual(main([
                "--diff-file", str(FIX / "weakening.diff"),
                "--allow", str(reason)]), 0)
            reason.write_text("   \n")
            self.assertEqual(main([
                "--diff-file", str(FIX / "weakening.diff"),
                "--allow", str(reason)]), 2)

    def test_json_output(self):
        proc = subprocess.run(
            [sys.executable, "-m", "rattle_review", "--diff-file",
             str(FIX / "weakening.diff"), "--json"],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        self.assertFalse(data["ok"])
        self.assertGreaterEqual(len(data["findings"]), 7)

    def test_git_base_mode(self):
        with tempfile.TemporaryDirectory() as td:
            def git(*a):
                subprocess.run(["git", "-C", td, *a], check=True,
                               capture_output=True)
            git("init", "-q", "-b", "main")
            git("config", "user.email", "t@example.com")
            git("config", "user.name", "T")
            (Path(td) / "tests").mkdir()
            (Path(td) / "tests" / "test_a.py").write_text(
                "def test_a():\n    assert 1 == 1\n")
            git("add", "-A"); git("commit", "-qm", "base")
            git("checkout", "-qb", "feature")
            (Path(td) / "tests" / "test_a.py").write_text(
                "def test_a():\n    pass\n")
            git("add", "-A"); git("commit", "-qm", "weaken")
            proc = subprocess.run(
                [sys.executable, "-m", "rattle_review", "--base", "main"],
                cwd=td, env={"PATH": "/usr/bin:/bin",
                             "PYTHONPATH": str(ROOT)},
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("assert-removed", proc.stdout)


if __name__ == "__main__":
    unittest.main()
