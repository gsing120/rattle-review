"""Heuristic unified-diff scanner for contract weakening.

This is a tripwire, not a proof. It looks for the edits an agent (or a
tired human) makes when the code will not pass: weaken the contract,
delete the test, skip the case, lower the bar.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field


@dataclass
class Finding:
    category: str
    file: str
    detail: str
    line: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class FileDiff:
    path: str
    deleted: bool = False
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)


def parse_diff(text: str) -> list[FileDiff]:
    files: list[FileDiff] = []
    current: FileDiff | None = None
    for raw in text.splitlines():
        if raw.startswith("diff --git "):
            m = re.match(r"diff --git a/(.+?) b/(.+)$", raw)
            path = m.group(2) if m else raw.split()[-1]
            current = FileDiff(path=path)
            files.append(current)
            continue
        if current is None:
            continue
        if raw.startswith("deleted file mode"):
            current.deleted = True
        elif raw.startswith("+++ ") or raw.startswith("--- "):
            if raw.startswith("+++ /dev/null"):
                current.deleted = True
            continue
        elif raw.startswith("+"):
            current.added.append(raw[1:])
        elif raw.startswith("-"):
            current.removed.append(raw[1:])
    return files


CONTRACT_LINE = re.compile(
    r"^\s*(?:[-*]\s*)?(requires|ensures|precondition|postcondition)\b\s*[:{]",
    re.IGNORECASE,
)
CONTRACT_HEADING = re.compile(
    r"^\s*#{1,6}\s*(requires|ensures|assumptions)\b", re.IGNORECASE
)
DECORATOR = re.compile(r"^\s*@(?:\w+\.)?(requires|ensures|contract)\b")
ASSERT_LINE = re.compile(
    r"^\s*(assert\b|self\.assert\w*\(|assert_\w+\(|expect\(|.*\.should\b)"
)
SKIP_MARKER = re.compile(
    r"(pytest\.mark\.(skip|xfail)|@unittest\.skip|@pytest\.mark\.skip|"
    r"\b(it|test|describe)\.skip\(|\bxit\(|\bxdescribe\(|@Ignore\b|"
    r"\[Ignore\]|t\.Skip\(|\b(?:pytest\.skip|self\.skipTest)\s*\(|"
    r"@(?:unittest\.)?expectedFailure\b)"
)
PROOF_HEADING = re.compile(r"^\s*#{1,6}\s*.*\b(proof|evidence)\b", re.IGNORECASE)
THRESHOLD = re.compile(
    r"(fail[-_ ]?under|coverage|fail_under|cov[-_ ]?fail[-_ ]?under|"
    r"minimum[-_ ]?coverage|threshold)\D{0,20}?(\d+(?:\.\d+)?)\s*%?",
    re.IGNORECASE,
)
TEST_PATH = re.compile(
    r"(^|/)(tests?|spec|__tests__)/|(^|/)(test_[^/]+|[^/]+_test\.[^/]+|"
    r"[^/]+\.(test|spec)\.[^/]+)$",
    re.IGNORECASE,
)
EVIDENCE_PATH = re.compile(r"(^|/)(PROOF|EVIDENCE)(\.md)?$|proofs?/|specs?/", re.I)


def _is_contract_file(path: str) -> bool:
    p = path.lower()
    return p.endswith(".md") and (
        "contract" in p or "spec" in p or "proof" in p or "evidence" in p
    ) or p.endswith((".rt", ".antt"))


def review_diff(text: str) -> list[Finding]:
    findings: list[Finding] = []
    for fd in parse_diff(text):
        path = fd.path

        if fd.deleted and TEST_PATH.search(path):
            findings.append(Finding(
                "deleted-test-file", path, "Test file deleted in this diff."))
        if fd.deleted and EVIDENCE_PATH.search(path):
            findings.append(Finding(
                "removed-evidence", path,
                "Proof/evidence file deleted in this diff."))

        added_contract = any(
            CONTRACT_LINE.search(l) or CONTRACT_HEADING.search(l)
            for l in fd.added)
        for line in fd.removed:
            if _is_contract_file(path) and (
                    CONTRACT_LINE.search(line) or CONTRACT_HEADING.search(line)):
                kind = "contract-changed" if added_contract else "contract-removed"
                findings.append(Finding(
                    kind, path,
                    "Requires/Ensures contract line removed or changed; "
                    "confirm it was not weakened to make code pass.",
                    line.strip()))
            elif DECORATOR.search(line):
                findings.append(Finding(
                    "contract-decorator-removed", path,
                    "@requires/@ensures decorator removed.", line.strip()))
            elif PROOF_HEADING.search(line):
                findings.append(Finding(
                    "removed-evidence", path,
                    "PROOF/EVIDENCE section heading removed.", line.strip()))
            elif ASSERT_LINE.search(line) and (
                    TEST_PATH.search(path) or path.endswith(".py")):
                findings.append(Finding(
                    "assert-removed", path,
                    "Assertion removed; the test now checks less.",
                    line.strip()))

        for line in fd.added:
            if SKIP_MARKER.search(line):
                findings.append(Finding(
                    "skip-added", path,
                    "Skip/xfail marker added; a failing case was silenced "
                    "instead of fixed.", line.strip()))

        # Threshold lowering: same key, smaller number added than removed.
        removed_t = {}
        for line in fd.removed:
            m = THRESHOLD.search(line)
            if m:
                removed_t[m.group(1).lower().replace(" ", "-")] = float(m.group(2))
        for line in fd.added:
            m = THRESHOLD.search(line)
            if m:
                key = m.group(1).lower().replace(" ", "-")
                new = float(m.group(2))
                old = removed_t.get(key)
                if old is not None and new < old:
                    findings.append(Finding(
                        "threshold-lowered", path,
                        f"{key} lowered from {old:g} to {new:g}.",
                        line.strip()))
    return findings
