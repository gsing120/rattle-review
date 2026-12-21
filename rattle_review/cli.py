"""CLI: rattle-review [--base REF | --diff-file FILE] [--json] [--allow FILE]"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from .review import review_diff


def _get_diff(args) -> str:
    if args.diff_file:
        if args.diff_file == "-":
            return sys.stdin.read()
        return Path(args.diff_file).read_text(encoding="utf-8", errors="replace")
    base = args.base or "HEAD~1"
    proc = subprocess.run(
        ["git", "diff", f"{base}...HEAD"],
        capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"git diff {base}...HEAD failed: {proc.stderr.strip()}")
    return proc.stdout


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="rattle-review",
        description="Flag contract weakening in a git diff: removed "
                    "Requires/Ensures, deleted tests or asserts, added "
                    "skips, lowered thresholds, removed evidence.")
    p.add_argument("--base", help="Base ref; diff is BASE...HEAD "
                                  "(default HEAD~1).")
    p.add_argument("--diff-file", help="Read a unified diff from FILE "
                                       "('-' for stdin) instead of git.")
    p.add_argument("--json", action="store_true", help="JSON output.")
    p.add_argument("--allow", metavar="REASON_FILE",
                   help="File containing a written reason for the "
                        "weakening. Non-empty file downgrades findings "
                        "to a warning and exits 0.")
    args = p.parse_args(argv)

    try:
        diff = _get_diff(args)
    except (OSError, RuntimeError) as e:
        print(f"rattle-review: {e}", file=sys.stderr)
        if args.diff_file == "-":
            hint = "Save the diff to a readable file and use --diff-file FILE."
        elif args.diff_file:
            hint = "Check that the diff is readable or pipe it via --diff-file -."
        elif isinstance(e, FileNotFoundError):
            hint = "Check that git is on PATH or use --diff-file FILE."
        elif isinstance(e, OSError):
            hint = "Check that you can execute git or use --diff-file FILE."
        else:
            hint = "Run inside a Git repository and choose an existing ref with --base REF."
        print(f"Hint: {hint}", file=sys.stderr)
        return 2

    findings = review_diff(diff)

    allowed_reason = ""
    if args.allow:
        try:
            allowed_reason = Path(args.allow).read_text(
                encoding="utf-8").strip()
        except OSError as e:
            print(f"rattle-review: cannot read --allow file: {e}",
                  file=sys.stderr)
            return 2
        if not allowed_reason:
            print("rattle-review: --allow file is empty; a written "
                  "reason is required.", file=sys.stderr)
            return 2

    ok = not findings or bool(allowed_reason)
    if args.json:
        print(json.dumps({
            "ok": ok,
            "allowed": bool(allowed_reason) and bool(findings),
            "allow_reason": allowed_reason or None,
            "findings": [f.to_dict() for f in findings],
        }, indent=2))
    elif not findings:
        print("rattle-review: no contract weakening found. Pass.")
    else:
        for f in findings:
            print(f"[{f.category}] {f.file}: {f.detail}")
            if f.line:
                print(f"    - {f.line}")
        if allowed_reason:
            print(f"rattle-review: {len(findings)} finding(s) allowed "
                  f"with reason: {allowed_reason}")
        else:
            print(f"rattle-review: {len(findings)} weakening "
                  "finding(s). Restore the contract/test, or pass "
                  "--allow REASON_FILE with a written justification.")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
