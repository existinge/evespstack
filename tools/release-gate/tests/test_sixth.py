"""Version 6, finding A: a FAIL receipt must carry a true FAIL note, not the PASS note."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import publish  # noqa: E402
from gate import receipt  # noqa: E402


def test_a_fail_receipt_does_not_claim_the_tests_passed(tmp_path):
    path = publish.write_receipt("existinge/evespstack", "1" * 40, "FAIL", "E_TEST_FAILED", "2" * 64,
                                 tmp_path / "out")
    obj = json.loads(path.read_text())
    assert "failed" in obj["notes"] and "passed" not in obj["notes"]
    assert "permanent" in obj["notes"]
    assert receipt.DERIVED_FAIL_NOTES in publish.fail_notes("required")


def test_a_pass_receipt_still_carries_the_pass_note(tmp_path):
    proof = [{"kind": "file", "file": "a.txt", "line": 1, "sha256": "a" * 64}]
    path = publish.write_receipt("existinge/evespstack", "3" * 40, "PASS", "release-gate", "4" * 64,
                                 tmp_path / "out", proof=proof)
    assert "passed" in json.loads(path.read_text())["notes"]


def test_a_fail_note_records_skipped_signing_too():
    note = publish.fail_notes("optional")
    assert "attestation: unavailable" in note
    assert "passed" not in note
