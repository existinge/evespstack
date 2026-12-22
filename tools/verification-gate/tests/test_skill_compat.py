"""Tests for the deterministic skill/gate compatibility check.

Each case fails the check for the reason it names: a valid receipt@2 doc passes,
while a stale receipt@1 schema, a PASS with no proof, a PASS with only a command
citation, and a verified-loop seat with neither the kernel sibling nor the
declared alternative all fail.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

GATE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GATE_DIR / "scripts"))
sys.path.insert(0, str(GATE_DIR))

import check_skill_compat as compat  # noqa: E402

COMMIT = "0123456789abcdef0123456789abcdef01234567"
ARTIFACTS_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
LINE_SHA256 = "a" * 64
OUTPUT_SHA256 = "b" * 64


def receipt_doc(body: dict) -> str:
    return "# gate details\n\n```json\n" + json.dumps(body, indent=2) + "\n```\n"


def valid_receipt() -> dict:
    return {
        "schema": "verification-gate/receipt@2",
        "repo": "git@github.com:example/repo.git",
        "commit": COMMIT,
        "verifier": "SRE <agent-id>",
        "method": "unittest + review",
        "timestamp": "2026-12-22T12:00:00Z",
        "verdict": "PASS",
        "artifacts_sha256": ARTIFACTS_SHA256,
        "proof": [
            {"kind": "file", "file": "gate/core.py", "line": 1, "sha256": LINE_SHA256},
            {
                "kind": "command",
                "command": "python -m unittest discover -s tests -v",
                "output_sha256": OUTPUT_SHA256,
                "artifact": "gate/core.py",
            },
        ],
        "notes": "",
    }


class GateDetailsTests(unittest.TestCase):
    def _check(self, doc: str) -> list[str]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "gate-details.md"
        path.write_text(doc, encoding="utf-8")
        return compat.check_gate_details(path)

    def test_valid_receipt2_doc_passes(self) -> None:
        self.assertEqual(self._check(receipt_doc(valid_receipt())), [])

    def test_stale_receipt1_fails(self) -> None:
        body = valid_receipt()
        body["schema"] = "verification-gate/receipt@1"
        problems = self._check(receipt_doc(body))
        self.assertTrue(any("does not validate" in p for p in problems), problems)

    def test_missing_proof_fails(self) -> None:
        body = valid_receipt()
        del body["proof"]
        problems = self._check(receipt_doc(body))
        self.assertTrue(any("must carry proof" in p for p in problems), problems)

    def test_command_only_proof_fails(self) -> None:
        body = valid_receipt()
        body["proof"] = [dict(body["proof"][1])]
        problems = self._check(receipt_doc(body))
        self.assertTrue(any("at least one file citation" in p for p in problems), problems)


class VerifiedLoopSeatTests(unittest.TestCase):
    def _seat(self, loop_text: str, with_kernel: bool) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        skills = Path(tmp.name)
        loop = skills / "verified-loop"
        loop.mkdir(parents=True)
        (loop / "SKILL.md").write_text(loop_text, encoding="utf-8")
        if with_kernel:
            kernel = skills / "eve-workforce-kernel"
            kernel.mkdir()
            (kernel / "SKILL.md").write_text("# kernel\n", encoding="utf-8")
        return skills

    def test_seat_without_kernel_or_alternative_fails(self) -> None:
        problems = compat.check_verified_loop_seat(self._seat("# Verified loop\n", False))
        self.assertTrue(problems, problems)

    def test_seat_with_kernel_sibling_passes(self) -> None:
        self.assertEqual(compat.check_verified_loop_seat(self._seat("# Verified loop\n", True)), [])

    def test_seat_with_declared_alternative_passes(self) -> None:
        text = "# Verified loop\n\nkernel-alternative: use the shared OpenBot kernel tables.\n"
        self.assertEqual(compat.check_verified_loop_seat(self._seat(text, False)), [])


if __name__ == "__main__":
    unittest.main()
