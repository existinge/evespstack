from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from gate import core, evidence, machine_receipt as bridge

class MachineReceiptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        (self.repo / "f.txt").write_text("original\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.head = self.git("rev-parse", "HEAD").strip()
        self.runner = "a" * 40
        self.signer = "b" * 40
        self.artifacts = root / "artifacts"
        for name in evidence.REQUIRED_ARTIFACTS:
            p = self.artifacts / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("synthetic fixture\n")
        self.statement = root / "evidence.json"
        self.statement.write_text(json.dumps(evidence.build_statement(
            self.repo, self.head, self.runner, self.artifacts)))
        self.store = root / "receipts"
        self.store.mkdir()
        self.out = root / "candidate.json"

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args],
                              check=True, capture_output=True, text=True).stdout

    def derive(self, head=None, signer=None):
        real_run = subprocess.run
        def run(args, *a, **kw):
            if args[0] == "gh":
                self.assertIn("--signer-digest", args)
                self.assertIn(signer or self.signer, args)
                return subprocess.CompletedProcess(args, 0)
            return real_run(args, *a, **kw)
        with patch("gate.machine_receipt.subprocess.run", side_effect=run):
            return bridge.derive(self.repo, head or self.head, self.runner,
                                 signer or self.signer, self.statement,
                                 self.artifacts, self.store)

    def test_formal_receipt_is_not_release_pass(self):
        r = self.derive()
        self.assertEqual(r["commit"], self.head)
        self.assertEqual(r["release_verdict"], "NOT_EVALUATED")
        self.assertEqual(r["formal_evidence"], "VERIFIED")
        self.assertNotEqual(r["schema"], core.SCHEMA)

    def test_signature_failure(self):
        with patch("gate.machine_receipt.subprocess.run", side_effect=subprocess.CalledProcessError(1, "gh")):
            with self.assertRaises(subprocess.CalledProcessError):
                bridge.derive(self.repo, self.head, self.runner, self.signer,
                              self.statement, self.artifacts, self.store)

    def test_unpinned_signer(self):
        with self.assertRaisesRegex(core.GateError, "pinned"):
            self.derive(signer="main")

    def test_mutated_artifact(self):
        (self.artifacts / evidence.REQUIRED_ARTIFACTS[0]).write_text("tampered")
        with self.assertRaisesRegex(core.GateError, "digest"):
            self.derive()

    def test_stale_head(self):
        (self.repo / "f.txt").write_text("changed\n")
        self.git("add", ".")
        self.git("commit", "-qm", "changed")
        with self.assertRaisesRegex(core.GateError, "not bound|different head"):
            self.derive(head=self.git("rev-parse", "HEAD").strip())

    def test_wrong_subject_refuses(self):
        data = json.loads(self.statement.read_text())
        data["subject"][0]["name"] = "other/repo@" + self.head
        self.statement.write_text(json.dumps(data))
        with self.assertRaisesRegex(core.GateError, "another repository"):
            self.derive()

    def test_wrong_runner_refuses(self):
        self.runner = "c" * 40
        with self.assertRaisesRegex(core.GateError, "different runner SHA"):
            self.derive()

    def test_recorded_fail(self):
        core.write_receipt(self.store, core.make_receipt(
            self.repo, self.head, "reviewer", "review", "FAIL"))
        with self.assertRaisesRegex(core.GateError, "FAIL verdict"):
            self.derive()

    def test_candidate_cannot_enter_authoritative_store(self):
        code = bridge.main(["--repo", str(self.repo), "--head", self.head,
            "--runner-sha", self.runner, "--signer-sha", self.signer,
            "--statement", str(self.statement), "--artifacts", str(self.artifacts),
            "--store", str(self.store), "--out", str(self.store / "candidate.json")])
        self.assertNotEqual(code, 0)
        self.assertFalse((self.store / "candidate.json").exists())

if __name__ == "__main__":
    unittest.main()
