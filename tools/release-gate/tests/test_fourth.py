"""Tests for Riemann's fourth-version findings on PR #13, each tied to its lab row.

C14 a symlinked code folder touching a mapped path is refused (B13/B14 the exit code outranks the count)
D15/D16 a self approval does not block a trusted one (B14 citing a removed file) (A13 attestation note)
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import publish  # noqa: E402
from gate import receipt  # noqa: E402
from gate.errors import Refusal  # noqa: E402
from gate.gate import plan  # noqa: E402
from gate.policy import load_config, load_policy  # noqa: E402

SIGNER = "a" * 40
APP = 4242


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    return repo


def _commit(repo: Path, msg: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


def test_c14_a_symlinked_mapped_folder_is_refused(tmp_path):
    repo = _repo(tmp_path)
    (repo / "tools" / "release-gate" / "config").mkdir(parents=True)
    (repo / "tools" / "release-gate" / "config" / "release-gate.json").write_text(json.dumps({
        "version": 1, "repo": "existinge/evespstack",
        "reusable_workflow": ".github/workflows/release-gate-reusable.yml", "signer_sha": SIGNER,
        "release_app_id": APP, "policy_path": "tools/release-gate/policy.json",
        "protected_paths": ["tools/verification-gate/**"],
        "receipts_ref": "refs/heads/verification-receipts"}), encoding="utf-8")
    (repo / "tools" / "release-gate" / "policy.json").write_text(json.dumps({
        "version": 1, "checks": {"vg-tests": {"command": ["true"]}},
        "map": {"tools/verification-gate/**": ["vg-tests"], "tools/release-gate/**": ["vg-tests"]}}),
        encoding="utf-8")
    (repo / "tools" / "verification-gate" / "gate").mkdir(parents=True)
    (repo / "tools" / "verification-gate" / "gate" / "core.py").write_text("x = 1\n", encoding="utf-8")
    _commit(repo, "base")
    base = _git(repo, "rev-parse", "HEAD")
    blob = _git(repo, "rev-parse", "HEAD:tools/verification-gate/gate/core.py")
    _git(repo, "rm", "-r", "--cached", "tools/verification-gate/gate")
    shutil.rmtree(repo / "tools" / "verification-gate" / "gate")
    _git(repo, "update-index", "--add", "--cacheinfo", f"120000,{blob},tools/verification-gate/gate")
    _git(repo, "commit", "-q", "--no-verify", "-m", "replace the code folder with a link")
    head = _git(repo, "rev-parse", "HEAD")
    assert "120000 " in _git(repo, "ls-tree", "-r", head)
    with pytest.raises(Refusal) as e:
        plan(str(repo), base, head)
    assert e.value.name == "E_HARNESS_LINK"


def _cfg() -> object:
    return load_config(json.dumps({
        "version": 1, "repo": "existinge/evespstack",
        "reusable_workflow": ".github/workflows/release-gate-reusable.yml", "signer_sha": SIGNER,
        "release_app_id": APP, "policy_path": "tools/release-gate/policy.json",
        "protected_paths": [".github/**"], "receipts_ref": "refs/heads/verification-receipts"}))


def _policy() -> object:
    text = json.dumps({"version": 1, "checks": {"gate-tests": {"command": ["true"]}},
                       "map": {"tools/release-gate/**": ["gate-tests"]}})
    return load_policy(text, receipt.policy_blob_sha256(text))


def _statement(policy, **over) -> dict:
    base = {"schema": receipt.SCHEMA, "repo": "existinge/evespstack", "pr_number": 13,
            "head_sha": "1" * 40, "head_tree": "2" * 40, "base_sha": "3" * 40, "signer_sha": SIGNER,
            "runner_sha": "3" * 40, "policy_blob_sha256": policy.blob_sha256, "run_id": 7, "run_attempt": 1,
            "checks": [{"id": "gate-tests", "command": ["true"], "exit_code": 0, "collected": 1,
                        "names": ["test_x.py"], "artifact_sha256": ""}],
            "artifacts": {}, "signed": "SIGNED", "release_verdict": "NOT_EVALUATED"}
    base.update(over)
    return base


def _verify(policy, statement):
    receipt.verify_statement(statement, config=_cfg(), policy=policy, expected_head="1" * 40,
                             expected_tree="2" * 40, expected_base="3" * 40, expected_runner="3" * 40,
                             artifacts={}, required_checks={"gate-tests"})


def test_b13_every_test_failed_is_a_test_failure_and_writes_a_fail(tmp_path):
    policy = _policy()
    failed = _statement(policy, checks=[{"id": "gate-tests", "command": ["true"], "exit_code": 1,
                                         "collected": 0, "names": ["test_x.py"], "artifact_sha256": ""}])
    with pytest.raises(Refusal) as e:
        _verify(policy, failed)
    assert e.value.name == "E_TEST_FAILED"
    with pytest.raises(Refusal) as e:
        receipt.decide(failed, _cfg(), policy)
    assert e.value.name == "E_TEST_FAILED"
    repo = _repo(tmp_path)
    (repo / "tools" / "release-gate" / "config").mkdir(parents=True)
    (repo / "tools" / "release-gate" / "config" / "release-gate.json").write_text(json.dumps({
        "version": 1, "repo": "existinge/evespstack",
        "reusable_workflow": ".github/workflows/release-gate-reusable.yml", "signer_sha": SIGNER,
        "release_app_id": APP, "policy_path": "tools/release-gate/policy.json",
        "protected_paths": [".github/**"], "receipts_ref": "refs/heads/verification-receipts",
        "trusted_reviewers": ["eve"]}), encoding="utf-8")
    (repo / "tools" / "release-gate" / "policy.json").write_text(json.dumps({
        "version": 1, "checks": {"gate-tests": {"command": ["true"]}},
        "map": {"tools/release-gate/**": ["gate-tests"]}}), encoding="utf-8")
    base = _commit(repo, "base")
    _git(repo, "checkout", "-q", "--orphan", "verification-receipts")
    (repo / "README.md").write_text("no verdicts yet\n", encoding="utf-8")
    _commit(repo, "receipts")
    _git(repo, "checkout", "-q", "main")
    (repo / "tools" / "release-gate" / "x.py").write_text("x = 1\n", encoding="utf-8")
    head = _commit(repo, "change")
    pol_text = (repo / "tools" / "release-gate" / "policy.json").read_text(encoding="utf-8")
    real_pol = load_policy(pol_text, receipt.policy_blob_sha256(pol_text))
    stmt = _statement(
        real_pol,
        head_sha=head,
        head_tree=_git(repo, "rev-parse", f"{head}^{{tree}}"),
        base_sha=base,
        runner_sha=base,
        checks=[{"id": "gate-tests", "command": ["true"], "exit_code": 1,
                 "collected": 0, "names": ["test_x.py"], "artifact_sha256": ""}],
    )
    st_path = tmp_path / "st.json"
    cert_path = tmp_path / "cert.json"
    rec_dir = tmp_path / "rec"
    verdict_path = tmp_path / "v.json"
    st_path.write_text(json.dumps(stmt), encoding="utf-8")
    cert_path.write_text(json.dumps({
        "buildSignerURI": f"https://github.com/existinge/evespstack/.github/workflows/release-gate-reusable.yml@{SIGNER}",
        "buildSignerDigest": SIGNER,
    }), encoding="utf-8")
    rc = publish.main([
        "--repo", str(repo), "--base", base, "--head", head, "--pr", "13",
        "--pr-author", "existinge", "--statement", str(st_path), "--cert", str(cert_path),
        "--receipt-out", str(rec_dir), "--verdict-out", str(verdict_path),
    ])
    assert rc == 1
    assert json.loads(verdict_path.read_text(encoding="utf-8"))["refusal"] == "E_TEST_FAILED"
    recs = [json.loads(p.read_text(encoding="utf-8")) for p in rec_dir.glob("*.json")]
    assert len(recs) == 1 and recs[0]["verdict"] == "FAIL"


def test_b13_pytest_exit_five_is_no_tests():
    policy = _policy()
    empty = _statement(policy, checks=[{"id": "gate-tests", "command": ["true"], "exit_code": 5,
                                        "collected": 0, "names": [], "artifact_sha256": ""}])
    with pytest.raises(Refusal) as e:
        _verify(policy, empty)
    assert e.value.name == "E_ZERO_TESTS"


def test_b13_a_pass_that_ran_nothing_is_still_refused():
    policy = _policy()
    nothing = _statement(policy, checks=[{"id": "gate-tests", "command": ["true"], "exit_code": 0,
                                          "collected": 0, "names": [], "artifact_sha256": ""}])
    with pytest.raises(Refusal) as e:
        _verify(policy, nothing)
    assert e.value.name == "E_ZERO_TESTS"


def test_d15_d16_a_self_approval_does_not_block_a_trusted_one():
    head = "1" * 40
    author = {"login": "openbotgit[bot]", "type": "User", "state": "APPROVED", "sha": head}
    trusted = {"login": "eve", "type": "User", "state": "APPROVED", "sha": head}
    receipt.approval_is_independent([author, trusted], pr_author="existinge",
                                    commit_authors=["openbotgit[bot]"], head_sha=head,
                                    trusted_reviewers=("eve",))
    receipt.approval_is_independent([trusted, author], pr_author="existinge",
                                    commit_authors=["openbotgit[bot]"], head_sha=head,
                                    trusted_reviewers=("eve",))
    with pytest.raises(Refusal) as e:
        receipt.approval_is_independent([author], pr_author="existinge",
                                        commit_authors=["openbotgit[bot]"], head_sha=head,
                                        trusted_reviewers=("eve",))
    assert e.value.name == "E_APPROVAL_SELF"


def test_b14_proof_skips_a_file_removed_at_the_head(tmp_path):
    repo = _repo(tmp_path)
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    head = _commit(repo, "base")
    proof = receipt.proof_from_tests(repo, head, ["gone.py", "a.txt"], "also-gone.py")
    assert len(proof) == 1 and proof[0]["file"] == "a.txt"
    assert receipt.proof_from_tests(repo, head, ["gone.py"], "also-gone.py") == []


def test_a13_the_receipt_says_attestation_unavailable_when_signing_was_skipped():
    assert "attestation: unavailable" in publish.derived_notes("optional")
    assert "attestation: unavailable" not in publish.derived_notes("required")
    obj = receipt.derived_receipt("existinge/evespstack", "1" * 40, "FAIL", "E_TEST_FAILED", "2" * 64,
                                  notes=publish.derived_notes("optional"))
    assert "attestation: unavailable" in obj["notes"]
