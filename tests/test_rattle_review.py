import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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

    def test_imperative_skip(self):
        for method in ("pytest.skip", "self.skipTest"):
            for gap in ("", " ", "\t"):
                with self.subTest(method=method, gap=gap):
                    diff = (
                        "diff --git a/tests/test_y.py b/tests/test_y.py\n"
                        "@@ -1 +1,2 @@\n def test_y():\n"
                        f"+    {method}{gap}('needs network')\n")
                    self.assertEqual([f.category for f in review_diff(diff)], ["skip-added"])

    def test_expected_failure_decorators(self):
        for decorator in ("expectedFailure", "unittest.expectedFailure"):
            with self.subTest(decorator=decorator):
                diff = (
                    "diff --git a/tests/test_y.py b/tests/test_y.py\n"
                    f"@@ -1 +1,2 @@\n+@{decorator}\n def test_y(): pass\n")
                self.assertEqual([f.category for f in review_diff(diff)], ["skip-added"])

    def test_removing_skip_is_not_flagged(self):
        method = "pytest.skip"
        diff = (
            "diff --git a/tests/test_y.py b/tests/test_y.py\n"
            "--- a/tests/test_y.py\n+++ b/tests/test_y.py\n"
            "@@ -1,3 +1,2 @@\n"
            " def test_y():\n"
            f"-    {method}('needs network')\n"
            "     assert y() == 1\n")
        self.assertEqual(review_diff(diff), [])

    def test_cli_exit_codes_and_json(self):
        self.assertEqual(
            main(["--diff-file", str(FIX / "weakening.diff")]), 1)
        self.assertEqual(
            main(["--diff-file", str(FIX / "clean.diff")]), 0)
        self.assertEqual(main(["--diff-file", "/nonexistent.diff"]), 2)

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
                cwd=td, env={"PATH": os.environ.get("PATH", os.defpath),
                             "PYTHONPATH": str(ROOT)},
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("assert-removed", proc.stdout)


if __name__ == "__main__":
    unittest.main()
