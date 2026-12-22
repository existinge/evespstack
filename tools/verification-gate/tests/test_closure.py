#!/usr/bin/env python3
"""Tests for the linked task-closure helper, on a real local git repository."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GATE_DIR = Path(__file__).resolve().parent.parent
CLOSE = GATE_DIR / "scripts" / "close_task_record.py"
RECORD = GATE_DIR / "gate" / "record.py"
sys.path.insert(0, str(GATE_DIR))

from gate import core  # noqa: E402


def git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} -> {p.returncode}\n{p.stdout}\n{p.stderr}")
    return p


class ClosureTests(unittest.TestCase):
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

    def record(self, commit: str, verdict: str, proof: bool = True, **extra: str) -> None:
        args = [sys.executable, str(RECORD), "--repo", str(self.repo), "--commit", commit,
                "--verifier", "test-verifier", "--method", "unit-test", "--verdict", verdict,
                "--store", str(self.store)]
        if proof:
            args += ["--cite-file", "app.txt:1"]
        for key, value in extra.items():
            args += [f"--{key.replace('_', '-')}", value]
        r = subprocess.run(args, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(r.stderr)

    def close(self, *args: str) -> subprocess.CompletedProcess[str]:
        base = [sys.executable, str(CLOSE), "--repo", str(self.repo), "--store", str(self.store)]
        return subprocess.run(base + list(args), capture_output=True, text=True)

    def build(self, out: Path, commit: str | None = None, **over: str) -> subprocess.CompletedProcess[str]:
        fields = {
            "--task-id": "task-1",
            "--acceptance": "all green",
            "--handoff-ref": "handoff-xyz",
            "--actor": "Forge",
        }
        fields.update(over)
        args = ["--commit", commit or self.sha_a, "--out", str(out)]
        for key, value in fields.items():
            args += [key, value]
        return self.close(*args)

    def write_raw(self, name: str, **overrides: object) -> Path:
        obj = core.make_receipt(
            self.repo, self.sha_a, "test-verifier", "unit-test", "PASS",
            timestamp="2026-01-01T00:00:00Z",
            proof=[core.make_file_citation(self.repo, self.sha_a, "app.txt", 1)],
        )
        obj.update(overrides)
        self.store.mkdir(parents=True, exist_ok=True)
        path = self.store / name
        path.write_text(json.dumps(obj), encoding="utf-8")
        return path

    def edit_and_commit(self, message: str) -> str:
        (self.repo / "app.txt").write_text(f"{message}\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", message)
        return git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def test_build_and_verify_valid_closure(self) -> None:
        self.record(self.sha_a, "PASS", task_id="task-1", handoff_ref="handoff-xyz")
        out = self.repo / "closure.json"
        b = self.build(out)
        self.assertEqual(b.returncode, core.EXIT_OK, b.stderr)
        record = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(record["natural_key"], f"closure:task-1:{self.sha_a[:12]}")
        meta = json.loads(record["notes"])
        self.assertEqual(meta["acceptance"], "all green")
        self.assertEqual(meta["handoff_ref"], "handoff-xyz")
        self.assertEqual(meta["artifacts_sha256"], core.artifacts_sha256(self.repo, self.sha_a))
        v = self.close("--verify-record", str(out))
        self.assertEqual(v.returncode, core.EXIT_OK, v.stderr)

    def test_build_refuses_missing_receipt(self) -> None:
        b = self.build(self.repo / "closure.json")
        self.assertEqual(b.returncode, core.EXIT_NO_RECEIPT, b.stderr)

    def test_build_refuses_fail_receipt(self) -> None:
        self.record(self.sha_a, "FAIL", proof=False)
        b = self.build(self.repo / "closure.json")
        self.assertEqual(b.returncode, core.EXIT_FAIL, b.stderr)

    def test_build_refuses_stale_receipt(self) -> None:
        self.record(self.sha_a, "PASS")
        sha_b = self.edit_and_commit("moved on")
        b = self.build(self.repo / "closure.json", commit=sha_b)
        self.assertEqual(b.returncode, core.EXIT_STALE, b.stderr)

    def test_build_refuses_unproved_receipt(self) -> None:
        self.write_raw(f"{self.sha_a}.json", proof=[])
        b = self.build(self.repo / "closure.json")
        self.assertEqual(b.returncode, core.EXIT_NO_PROOF, b.stderr)

    def test_build_refuses_blank_acceptance_or_handoff(self) -> None:
        self.record(self.sha_a, "PASS")
        blank = self.build(self.repo / "c1.json", **{"--acceptance": "   "})
        self.assertEqual(blank.returncode, core.EXIT_ERROR, blank.stderr)
        missing = self.build(self.repo / "c2.json", **{"--handoff-ref": ""})
        self.assertEqual(missing.returncode, core.EXIT_ERROR, missing.stderr)

    def test_build_refuses_receipt_link_mismatch(self) -> None:
        self.record(self.sha_a, "PASS", task_id="task-1", handoff_ref="handoff-xyz")
        b = self.build(self.repo / "closure.json", **{"--task-id": "task-2"})
        self.assertEqual(b.returncode, core.EXIT_ERROR, b.stderr)

    def test_verify_record_refuses_missing_link_field(self) -> None:
        self.record(self.sha_a, "PASS")
        out = self.repo / "closure.json"
        self.build(out)
        record = json.loads(out.read_text(encoding="utf-8"))
        meta = json.loads(record["notes"])
        del meta["acceptance"]
        record["notes"] = json.dumps(meta)
        out.write_text(json.dumps(record), encoding="utf-8")
        v = self.close("--verify-record", str(out))
        self.assertEqual(v.returncode, core.EXIT_ERROR, v.stderr)

    def test_verify_record_refuses_task_mismatch(self) -> None:
        self.record(self.sha_a, "PASS")
        out = self.repo / "closure.json"
        self.build(out)
        record = json.loads(out.read_text(encoding="utf-8"))
        record["task_id"] = "some-other-task"
        out.write_text(json.dumps(record), encoding="utf-8")
        v = self.close("--verify-record", str(out))
        self.assertEqual(v.returncode, core.EXIT_ERROR, v.stderr)

    def test_verify_record_after_commit_edit_is_stale(self) -> None:
        self.record(self.sha_a, "PASS")
        out = self.repo / "closure.json"
        self.build(out)
        sha_b = self.edit_and_commit("edited after closure")
        record = json.loads(out.read_text(encoding="utf-8"))
        meta = json.loads(record["notes"])
        meta["commit"] = sha_b
        meta["artifacts_sha256"] = core.artifacts_sha256(self.repo, sha_b)
        record["notes"] = json.dumps(meta)
        out.write_text(json.dumps(record), encoding="utf-8")
        v = self.close("--verify-record", str(out))
        self.assertEqual(v.returncode, core.EXIT_STALE, v.stderr)

    def test_build_matches_a_repo_spelled_by_ssh_or_https(self) -> None:
        git(self.repo, "remote", "add", "origin", "git@github.com:example/scratch-repo.git")
        self.assertEqual(core.repo_id(self.repo), "https://github.com/example/scratch-repo")
        for spelling in (
            "https://github.com/example/scratch-repo",
            "https://github.com/example/scratch-repo.git",
            "git@github.com:example/scratch-repo.git",
        ):
            self.store.mkdir(parents=True, exist_ok=True)
            for old in self.store.glob("*.json"):
                old.unlink()
            self.write_raw(f"{self.sha_a}.json", repo=spelling)
            out = self.repo / "closure.json"
            b = self.build(out)
            self.assertEqual(b.returncode, core.EXIT_OK, f"{spelling}: {b.stderr}")

    def test_verify_record_refuses_a_null_task_id_row(self) -> None:
        self.record(self.sha_a, "PASS")
        out = self.repo / "closure.json"
        self.build(out)
        record = json.loads(out.read_text(encoding="utf-8"))
        record["task_id"] = None
        out.write_text(json.dumps(record), encoding="utf-8")
        v = self.close("--verify-record", str(out))
        self.assertEqual(v.returncode, core.EXIT_ERROR, v.stderr)


if __name__ == "__main__":
    unittest.main()
