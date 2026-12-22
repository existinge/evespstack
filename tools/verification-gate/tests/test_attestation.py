#!/usr/bin/env python3
"""Tests: the machine-verifiable evidence is bound to the exact commit.

Run:
  uv run --no-project python -m unittest discover -s tests -v
"""

from __future__ import annotations

import fnmatch
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GATE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GATE_DIR))

from gate import core, evidence, pr_review  # noqa: E402

RUNNER = "f" * 40


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def _head(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


class EvidenceBindingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        _git(self.repo, "init", "-q")
        _git(self.repo, "config", "user.email", "a@b.c")
        _git(self.repo, "config", "user.name", "t")
        (self.repo / "f.txt").write_text("hello\n")
        _git(self.repo, "add", "f.txt")
        _git(self.repo, "commit", "-q", "-m", "one")
        self.head = _head(self.repo)
        self.out = root / "formal-out"
        (self.out / "out-lean").mkdir(parents=True)
        (self.out / "out-honest").mkdir()
        (self.out / "out-broken").mkdir()
        (self.out / "out-lean" / "report.md").write_text("Clean. Closed proof resting on no axioms\n")
        (self.out / "out-lean" / "facts.json").write_text('{"theorem":"Gate.reachable_safe"}\n')
        (self.out / "out-honest" / "tlc.out").write_text("TLC honest model: 0 violations\n")
        (self.out / "out-broken" / "tlc.out").write_text("broken model caught\n")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _statement(self) -> dict:
        return evidence.build_statement(self.repo, self.head, RUNNER, self.out)

    def _commit(self, text: str) -> str:
        (self.repo / "f.txt").write_text(text)
        _git(self.repo, "add", "f.txt")
        _git(self.repo, "commit", "-q", "-m", "next")
        return _head(self.repo)

    def test_subject_binds_to_the_tree_and_verifies(self) -> None:
        st = self._statement()
        self.assertEqual(st["subject"][0]["digest"]["sha256"], core.artifacts_sha256(self.repo, self.head))
        self.assertEqual(st["predicate"]["head_sha"], self.head)
        self.assertEqual(st["predicate"]["tree_sha256"], core.artifacts_sha256(self.repo, self.head))
        self.assertEqual(st["predicate"]["theorem"], evidence.THEOREM)
        self.assertEqual(st["predicate"]["runner_sha"], RUNNER)
        self.assertIsNone(evidence.verify_statement(st, self.repo, self.head))
        self.assertIsNone(evidence.verify_artifacts(st, self.out))

    def test_all_runner_artifacts_are_recorded(self) -> None:
        st = self._statement()
        artifacts = st["predicate"]["artifacts"]
        for rel in evidence.REQUIRED_ARTIFACTS:
            self.assertIn(rel, artifacts)
        self.assertIn("out-broken/tlc.out", artifacts)

    def test_omitting_the_caught_broken_model_is_refused(self) -> None:
        (self.out / "out-broken" / "tlc.out").unlink()
        (self.out / "out-broken").rmdir()
        with self.assertRaises(core.GateError):
            self._statement()

    def test_a_statement_missing_the_broken_model_is_refused(self) -> None:
        st = self._statement()
        st["predicate"]["artifacts"] = {
            name: entry for name, entry in st["predicate"]["artifacts"].items()
            if not fnmatch.fnmatch(name, evidence._BROKEN_TLC_OUT)
        }
        self.assertIn("caught-broken-model", evidence.verify_statement(st, self.repo, self.head))

    def test_scanning_one_subdirectory_drops_an_artifact_and_is_refused(self) -> None:
        with self.assertRaises(core.GateError):
            evidence.build_statement(self.repo, self.head, RUNNER, self.out / "out-lean")

    def test_a_statement_cannot_be_replayed_for_a_different_revision(self) -> None:
        st = self._statement()
        other = self._commit("changed\n")
        self.assertIn("not bound", evidence.verify_statement(st, self.repo, other))

    def test_a_tampered_subject_digest_is_refused(self) -> None:
        st = self._statement()
        st["subject"][0]["digest"]["sha256"] = "0" * 64
        self.assertIn("not bound", evidence.verify_statement(st, self.repo, self.head))

    def test_a_predicate_naming_another_head_is_refused(self) -> None:
        st = self._statement()
        st["predicate"]["head_sha"] = "b" * 40
        self.assertIn("different head", evidence.verify_statement(st, self.repo, self.head))

    def test_a_predicate_naming_another_theorem_is_refused(self) -> None:
        st = self._statement()
        st["predicate"]["theorem"] = "Other.theorem"
        self.assertIn("theorem", evidence.verify_statement(st, self.repo, self.head))

    def test_a_wrong_predicate_type_is_refused(self) -> None:
        st = self._statement()
        st["predicateType"] = "https://example.com/other"
        self.assertIn("predicateType", evidence.verify_statement(st, self.repo, self.head))

    def test_a_missing_required_artifact_is_refused(self) -> None:
        (self.out / "out-lean" / "facts.json").unlink()
        with self.assertRaises(core.GateError):
            self._statement()

    def test_an_empty_artifact_is_refused(self) -> None:
        (self.out / "out-lean" / "facts.json").write_text("")
        with self.assertRaises(core.GateError):
            self._statement()

    def test_artifact_drift_after_signing_is_refused(self) -> None:
        st = self._statement()
        (self.out / "out-lean" / "report.md").write_text("tampered\n")
        self.assertIn("does not match", evidence.verify_artifacts(st, self.out))

    def test_a_traversal_artifact_name_is_refused(self) -> None:
        st = self._statement()
        st["predicate"]["artifacts"]["../outside.txt"] = {"sha256": "0" * 64, "bytes": 1}
        self.assertIn("clean relative path", evidence.verify_artifacts(st, self.out))

    def test_a_non_dict_artifact_entry_is_refused_not_crashed(self) -> None:
        st = self._statement()
        st["predicate"]["artifacts"]["out-lean/extra"] = "not-a-dict"
        self.assertIn("no digest entry", evidence.verify_artifacts(st, self.out))

    def test_an_expected_runner_sha_must_match(self) -> None:
        st = self._statement()
        self.assertIn("runner SHA", evidence.verify_statement(st, self.repo, self.head, "0" * 40))
        self.assertIsNone(evidence.verify_statement(st, self.repo, self.head, RUNNER))


class LowFixTests(unittest.TestCase):
    def test_a_login_ending_in_bot_is_never_an_approver(self) -> None:
        head = "a" * 40
        pr = {"user": {"login": "builder[bot]"}, "head": {"sha": head}}
        review = {
            "user": {"login": "helper[bot]", "type": "User"}, "state": "APPROVED",
            "commit_id": head, "submitted_at": "2026-01-01T00:00:00Z", "body": "",
        }
        code, reason = pr_review.evaluate(pr, [review], [], reviewer="helper[bot]")
        self.assertEqual(code, core.EXIT_NO_APPROVAL, reason)

    def test_a_receipt_with_a_stale_tree_is_refused_in_the_pass_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _git(repo, "init", "-q")
            _git(repo, "config", "user.email", "a@b.c")
            _git(repo, "config", "user.name", "t")
            (repo / "f.txt").write_text("x\n")
            _git(repo, "add", "f.txt")
            _git(repo, "commit", "-q", "-m", "one")
            head = _head(repo)
            store = Path(tmp) / "store"
            store.mkdir()
            obj = {
                "schema": core.SCHEMA, "repo": "x", "commit": head, "verifier": "eve",
                "method": "review", "timestamp": "2026-01-01T00:00:00Z", "verdict": "PASS",
                "artifacts_sha256": "0" * 64, "proof": [], "notes": "",
            }
            (store / f"{head}.json").write_text(json.dumps(obj), encoding="utf-8")
            with self.assertRaises(core.GateError):
                pr_review.latest_pass(store, head, repo)
            self.assertEqual(pr_review.latest_pass(store, head)["verifier"], "eve")


if __name__ == "__main__":
    unittest.main()
