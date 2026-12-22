#!/usr/bin/env python3
"""Tests for the verification gate, on a real local git repository.

Run:
  uv run --no-project python -m unittest discover -s tests -v
  (or)  uv run --no-project python tests/test_gate.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GATE_DIR = Path(__file__).resolve().parent.parent
CHECK = GATE_DIR / "gate" / "check.py"
RECORD = GATE_DIR / "gate" / "record.py"
sys.path.insert(0, str(GATE_DIR))

from gate import core  # noqa: E402


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} -> {p.returncode}\n{p.stdout}\n{p.stderr}")
    return p


class GateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "scratch-repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.email", "gate@example.test")
        git(self.repo, "config", "user.name", "Gate Test")
        (self.repo / "app.txt").write_text("v1\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "initial")
        self.sha_a = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        self.store = self.repo / ".git" / "verification-receipts"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_check(self, commit: str, store: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(CHECK), "--repo", str(self.repo), "--commit", commit,
             "--store", str(store if store is not None else self.store)],
            capture_output=True, text=True,
        )

    def run_record(
        self, commit: str, verdict: str, store: Path | None = None,
        cite: bool = True, cite_json: list[str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        args = [sys.executable, str(RECORD), "--repo", str(self.repo), "--commit", commit,
                "--verifier", "test-verifier", "--method", "unit-test", "--verdict", verdict,
                "--store", str(store if store is not None else self.store)]
        if cite:
            args += ["--cite-file", "app.txt:1"]
        for raw in (cite_json or []):
            args += ["--cite-json", raw]
        return subprocess.run(args, capture_output=True, text=True)

    def edit_and_commit(self, message: str) -> str:
        (self.repo / "app.txt").write_text(f"{message}\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", message)
        return git(self.repo, "rev-parse", "HEAD").stdout.strip()

    # -- the three cases the brief names -----------------------------------

    def test_unverified_commit_is_blocked(self) -> None:
        r = self.run_check(self.sha_a, store=self.repo / "does-not-exist-store")
        self.assertEqual(r.returncode, core.EXIT_NO_RECEIPT, r.stderr)
        self.assertIn("no verification receipt", r.stderr)

    def test_verified_commit_passes(self) -> None:
        self.run_record(self.sha_a, "PASS")
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_OK, r.stderr)
        self.assertIn("verified PASS", r.stdout)

    def test_edit_after_verdict_is_stale(self) -> None:
        self.run_record(self.sha_a, "PASS")
        sha_b = self.edit_and_commit("edit after the verdict")
        self.assertNotEqual(sha_b, self.sha_a)
        r = self.run_check(sha_b)
        self.assertEqual(r.returncode, core.EXIT_STALE, r.stderr)
        self.assertIn("stale", r.stderr)
        self.assertIn(self.sha_a[:12], r.stderr)

    # -- more coverage ------------------------------------------------------

    def test_fail_verdict_blocks(self) -> None:
        self.run_record(self.sha_a, "FAIL")
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_FAIL, r.stderr)
        self.assertIn("FAIL verdict", r.stderr)

    def test_pass_with_notes_passes(self) -> None:
        self.run_record(self.sha_a, "PASS+NOTES")
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_OK, r.stderr)

    def test_tampered_receipt_is_stale(self) -> None:
        self.run_record(self.sha_a, "PASS")
        path = self.store / f"{self.sha_a}.json"
        obj = json.loads(path.read_text(encoding="utf-8"))
        obj["artifacts_sha256"] = "0" * 64
        path.write_text(json.dumps(obj), encoding="utf-8")
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_STALE, r.stderr)
        self.assertIn("artifact hash mismatch", r.stderr)

    def test_receipt_does_not_change_the_tree(self) -> None:
        # A receipt must never alter the commit it describes.
        before = core.artifacts_sha256(self.repo, self.sha_a)
        self.run_record(self.sha_a, "PASS")
        after = core.artifacts_sha256(self.repo, self.sha_a)
        self.assertEqual(before, after)

    def test_unknown_commit_is_error(self) -> None:
        r = self.run_check("0" * 40)
        self.assertEqual(r.returncode, core.EXIT_ERROR, r.stderr)

    # -- regression tests for the SRE Pilot 5 hardening audit --------------

    def pass_receipt(self) -> dict:
        """A valid PASS receipt for sha_a, with one file citation that matches."""
        return core.make_receipt(
            self.repo, self.sha_a, "test-verifier", "unit-test", "PASS",
            timestamp="2026-01-01T00:00:00Z",
            proof=[core.make_file_citation(self.repo, self.sha_a, "app.txt", 1)],
        )

    def write_obj(self, name: str, obj: dict) -> Path:
        self.store.mkdir(parents=True, exist_ok=True)
        path = self.store / name
        path.write_text(json.dumps(obj), encoding="utf-8")
        return path

    def write_raw_receipt(self, name: str, **overrides: object) -> Path:
        obj = self.pass_receipt()
        obj.update(overrides)
        return self.write_obj(name, obj)

    def test_duplicate_pass_cannot_shadow_fail(self) -> None:
        # An earlier-sorted PASS file must never shadow a FAIL for the exact SHA.
        self.write_raw_receipt("000_shadow_pass.json", verdict="PASS",
                               timestamp="2026-01-01T00:00:00Z")
        self.write_raw_receipt(f"{self.sha_a}.json", verdict="FAIL",
                               timestamp="2026-01-02T00:00:00Z")
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_FAIL, r.stderr)
        self.assertIn("FAIL verdict", r.stderr)

    def test_latest_receipt_wins(self) -> None:
        self.write_raw_receipt("a.json", verdict="PASS",
                               timestamp="2026-01-01T00:00:00Z")
        self.write_raw_receipt("b.json", verdict="PASS+NOTES",
                               timestamp="2026-06-01T00:00:00Z")
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_OK, r.stderr)
        self.assertIn("verified PASS+NOTES", r.stdout)

    def test_corrupt_receipt_is_error(self) -> None:
        self.store.mkdir(parents=True, exist_ok=True)
        (self.store / f"{self.sha_a}.json").write_text("{not json", encoding="utf-8")
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_ERROR, r.stderr)
        self.assertIn("unreadable receipt", r.stderr)

    def test_receipt_for_other_repo_is_ignored(self) -> None:
        self.write_raw_receipt(f"{self.sha_a}.json", repo="some-other-repo")
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_NO_RECEIPT, r.stderr)

    def test_receipt_with_wrong_types_is_error(self) -> None:
        self.write_raw_receipt(f"{self.sha_a}.json", commit=12345)
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_ERROR, r.stderr)
        self.assertIn("unreadable receipt", r.stderr)

    def test_invalid_utf8_receipt_is_error(self) -> None:
        self.store.mkdir(parents=True, exist_ok=True)
        (self.store / f"{self.sha_a}.json").write_bytes(b"{\xff\xfe not utf-8}")
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_ERROR, r.stderr)
        self.assertIn("unreadable receipt", r.stderr)

    # -- cited proof (standing rule: a change must carry cited proof) -------

    def test_receipt_with_cited_proof_passes(self) -> None:
        r = self.run_record(self.sha_a, "PASS")
        self.assertEqual(r.returncode, core.EXIT_OK, r.stderr)
        obj = json.loads((self.store / f"{self.sha_a}.json").read_text(encoding="utf-8"))
        self.assertEqual(obj["schema"], "verification-gate/receipt@2")
        self.assertEqual(obj["proof"][0]["kind"], "file")
        self.assertEqual(obj["proof"][0]["file"], "app.txt")
        self.assertEqual(obj["proof"][0]["line"], 1)
        chk = self.run_check(self.sha_a)
        self.assertEqual(chk.returncode, core.EXIT_OK, chk.stderr)
        self.assertIn("cited proof", chk.stdout)

    def test_receipt_with_no_proof_is_refused(self) -> None:
        obj = self.pass_receipt()
        del obj["proof"]
        self.write_obj(f"{self.sha_a}.json", obj)
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_NO_PROOF, r.stderr)
        self.assertIn("no cited proof", r.stderr)

    def test_empty_proof_is_refused(self) -> None:
        obj = self.pass_receipt()
        obj["proof"] = []
        self.write_obj(f"{self.sha_a}.json", obj)
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_NO_PROOF, r.stderr)
        self.assertIn("no cited proof", r.stderr)

    def test_citation_not_matching_revision_is_refused(self) -> None:
        obj = self.pass_receipt()
        obj["proof"] = [dict(obj["proof"][0], sha256="0" * 64)]
        self.write_obj(f"{self.sha_a}.json", obj)
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_NO_PROOF, r.stderr)
        self.assertIn("does not match revision", r.stderr)

    def test_citation_to_absent_file_is_refused(self) -> None:
        obj = self.pass_receipt()
        obj["proof"] = [dict(obj["proof"][0], file="does/not/exist.py")]
        self.write_obj(f"{self.sha_a}.json", obj)
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_NO_PROOF, r.stderr)
        self.assertIn("does not match revision", r.stderr)

    def test_citation_line_out_of_range_is_refused(self) -> None:
        obj = self.pass_receipt()
        obj["proof"] = [dict(obj["proof"][0], line=999)]
        self.write_obj(f"{self.sha_a}.json", obj)
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_NO_PROOF, r.stderr)
        self.assertIn("out of range", r.stderr)

    def test_citation_path_escaping_repo_is_unreadable(self) -> None:
        obj = self.pass_receipt()
        obj["proof"] = [dict(obj["proof"][0], file="../../etc/passwd")]
        self.write_obj(f"{self.sha_a}.json", obj)
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_ERROR, r.stderr)
        self.assertIn("unreadable receipt", r.stderr)

    def test_command_only_proof_is_refused(self) -> None:
        cit = core.make_command_citation(
            self.repo, self.sha_a, "python -m unittest", "ab" * 32, "app.txt"
        )
        obj = self.pass_receipt()
        obj["proof"] = [cit]
        self.write_obj(f"{self.sha_a}.json", obj)
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_NO_PROOF, r.stderr)
        self.assertIn("file + line", r.stderr)

    def test_command_citation_alongside_a_file_citation_passes(self) -> None:
        cit = core.make_command_citation(
            self.repo, self.sha_a, "python -m unittest", "ab" * 32, "app.txt"
        )
        obj = self.pass_receipt()
        obj["proof"] = [obj["proof"][0], cit]
        self.write_obj(f"{self.sha_a}.json", obj)
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_OK, r.stderr)

    def test_command_citation_absent_artifact_is_refused(self) -> None:
        obj = self.pass_receipt()
        obj["proof"] = [obj["proof"][0], {
            "kind": "command", "command": "python -m unittest",
            "output_sha256": "ab" * 32, "artifact": "does/not/exist.py",
        }]
        self.write_obj(f"{self.sha_a}.json", obj)
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_NO_PROOF, r.stderr)
        self.assertIn("does not match revision", r.stderr)

    def test_record_refuses_a_pass_without_proof(self) -> None:
        r = self.run_record(self.sha_a, "PASS", cite=False)
        self.assertEqual(r.returncode, core.EXIT_ERROR, r.stderr)
        self.assertIn("must cite proof", r.stderr)
        self.assertFalse((self.store / f"{self.sha_a}.json").exists())

    def test_record_refuses_a_citation_that_does_not_match(self) -> None:
        r = self.run_record(self.sha_a, "PASS", cite=False, cite_json=[
            json.dumps({"kind": "file", "file": "app.txt", "line": 1, "sha256": "0" * 64})
        ])
        self.assertEqual(r.returncode, core.EXIT_ERROR, r.stderr)
        self.assertIn("does not match revision", r.stderr)

    # -- a FAIL on a commit is irreversible (Grok Bot loop, 2026-12-22) ------

    def test_fail_on_a_commit_cannot_be_cleared_by_a_later_pass(self) -> None:
        self.assertEqual(self.run_record(self.sha_a, "FAIL").returncode, core.EXIT_OK)
        r = self.run_record(self.sha_a, "PASS")
        self.assertEqual(r.returncode, core.EXIT_ERROR, r.stderr)
        self.assertIn("irreversible", r.stderr)
        chk = self.run_check(self.sha_a)
        self.assertEqual(chk.returncode, core.EXIT_FAIL, chk.stderr)

    def test_fail_receipt_keeps_its_own_immutable_file(self) -> None:
        self.run_record(self.sha_a, "FAIL")
        fail_files = list(self.store.glob(f"{self.sha_a}.fail*.json"))
        self.assertEqual(len(fail_files), 1)
        self.run_record(self.sha_a, "PASS")
        self.assertEqual(len(list(self.store.glob(f"{self.sha_a}.fail*.json"))), 1)
        self.assertFalse((self.store / f"{self.sha_a}.json").exists())

    def test_two_fails_for_one_commit_never_overwrite_each_other(self) -> None:
        self.run_record(self.sha_a, "FAIL")
        self.run_record(self.sha_a, "FAIL")
        self.assertEqual(len(list(self.store.glob(f"{self.sha_a}.fail*.json"))), 2)
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_FAIL, r.stderr)

    def test_a_later_pass_file_still_cannot_clear_a_fail(self) -> None:
        self.run_record(self.sha_a, "FAIL")
        obj = self.pass_receipt()
        obj["timestamp"] = "2099-01-01T00:00:00Z"
        self.write_obj(f"{self.sha_a}.json", obj)
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_FAIL, r.stderr)

    def test_legacy_fail_in_the_pass_slot_cannot_be_overwritten(self) -> None:
        # A store written before this fix kept the FAIL at <sha>.json; a PASS
        # must still refuse to erase it.
        self.write_raw_receipt(f"{self.sha_a}.json", verdict="FAIL")
        r = self.run_record(self.sha_a, "PASS")
        self.assertEqual(r.returncode, core.EXIT_ERROR, r.stderr)
        self.assertIn("irreversible", r.stderr)
        chk = self.run_check(self.sha_a)
        self.assertEqual(chk.returncode, core.EXIT_FAIL, chk.stderr)

    def test_normalize_repo_gives_one_form_for_one_repo(self) -> None:
        self.assertEqual(
            core.normalize_repo("https://github.com/example/repo.git"),
            "https://github.com/example/repo",
        )
        self.assertEqual(
            core.normalize_repo("git@github.com:example/repo.git"),
            "https://github.com/example/repo",
        )
        self.assertEqual(
            core.normalize_repo("https://GitHub.com/example/repo"),
            "https://github.com/example/repo",
        )

    def test_a_fail_recorded_with_the_git_suffix_still_blocks(self) -> None:
        self.write_raw_receipt(f"{self.sha_a}.json", repo=core.repo_id(self.repo) + ".git",
                               verdict="FAIL")
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_FAIL, r.stderr)

    def test_a_fail_blocks_an_empty_commit_with_the_same_tree(self) -> None:
        self.run_record(self.sha_a, "FAIL")
        git(self.repo, "commit", "--allow-empty", "-q", "-m", "empty")
        empty = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        self.assertNotEqual(empty, self.sha_a)
        self.assertEqual(core.artifacts_sha256(self.repo, empty),
                         core.artifacts_sha256(self.repo, self.sha_a))
        r = self.run_check(empty)
        self.assertEqual(r.returncode, core.EXIT_FAIL, r.stderr)

    def test_a_pass_for_an_empty_commit_with_a_failed_tree_is_refused(self) -> None:
        self.run_record(self.sha_a, "FAIL")
        git(self.repo, "commit", "--allow-empty", "-q", "-m", "empty")
        empty = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        r = self.run_record(empty, "PASS")
        self.assertEqual(r.returncode, core.EXIT_ERROR, r.stderr)
        self.assertIn("irreversible", r.stderr)

    def test_fail_receipt_needs_no_proof(self) -> None:
        obj = core.make_receipt(
            self.repo, self.sha_a, "test-verifier", "unit-test", "FAIL",
            timestamp="2026-01-01T00:00:00Z",
        )
        self.assertEqual(obj["proof"], [])
        self.write_obj(f"{self.sha_a}.json", obj)
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_FAIL, r.stderr)

    def test_receipt_omits_task_and_handoff_by_default(self) -> None:
        obj = self.pass_receipt()
        self.assertNotIn("task_id", obj)
        self.assertNotIn("handoff_ref", obj)
        core.validate_receipt(obj)

    def test_receipt_carries_stripped_task_and_handoff(self) -> None:
        obj = core.make_receipt(
            self.repo, self.sha_a, "test-verifier", "unit-test", "PASS",
            timestamp="2026-01-01T00:00:00Z",
            proof=[core.make_file_citation(self.repo, self.sha_a, "app.txt", 1)],
            task_id="  task-1  ", handoff_ref="  handoff-xyz  ",
        )
        self.assertEqual(obj["task_id"], "task-1")
        self.assertEqual(obj["handoff_ref"], "handoff-xyz")
        core.validate_receipt(obj)
        self.write_obj(f"{self.sha_a}.json", obj)
        r = self.run_check(self.sha_a)
        self.assertEqual(r.returncode, core.EXIT_OK, r.stderr)

    def test_blank_task_or_handoff_is_refused(self) -> None:
        for field in ("task_id", "handoff_ref"):
            with self.assertRaises(core.GateError):
                core.make_receipt(
                    self.repo, self.sha_a, "test-verifier", "unit-test", "PASS",
                    timestamp="2026-01-01T00:00:00Z",
                    proof=[core.make_file_citation(self.repo, self.sha_a, "app.txt", 1)],
                    **{field: "   "},
                )

    def test_non_string_task_or_handoff_is_refused(self) -> None:
        with self.assertRaises(core.GateError):
            core.make_receipt(
                self.repo, self.sha_a, "test-verifier", "unit-test", "PASS",
                timestamp="2026-01-01T00:00:00Z",
                proof=[core.make_file_citation(self.repo, self.sha_a, "app.txt", 1)],
                task_id=123,
            )

    def test_validate_receipt_refuses_blank_link(self) -> None:
        obj = self.pass_receipt()
        obj["task_id"] = "   "
        with self.assertRaises(core.GateError):
            core.validate_receipt(obj)
        obj["task_id"] = "ok"
        obj["handoff_ref"] = ""
        with self.assertRaises(core.GateError):
            core.validate_receipt(obj)

    def test_record_forwards_task_and_handoff_flags(self) -> None:
        r = subprocess.run(
            [sys.executable, str(RECORD), "--repo", str(self.repo), "--commit", self.sha_a,
             "--verifier", "test-verifier", "--method", "unit-test", "--verdict", "PASS",
             "--store", str(self.store), "--cite-file", "app.txt:1",
             "--task-id", "task-1", "--handoff-ref", "handoff-xyz"],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, core.EXIT_OK, r.stderr)
        obj = json.loads((self.store / f"{self.sha_a}.json").read_text(encoding="utf-8"))
        self.assertEqual(obj["task_id"], "task-1")
        self.assertEqual(obj["handoff_ref"], "handoff-xyz")


if __name__ == "__main__":
    unittest.main(verbosity=2)
