"""Tests for Riemann's fifth-version findings on PR #13, each tied to its lab row.

B16/B17 the exit code precedes the approval; B15 a real failing run is a test failure (real pytest);
C16/C18 a non-ASCII symlink name is still seen; B19 no receipt means no PASS; B20 real paths are cited.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parents[1]
sys.path.insert(0, str(ROOT))

import publish  # noqa: E402
from gate import receipt  # noqa: E402
from gate.errors import Refusal  # noqa: E402
from gate.gate import evaluate, plan, run_mapped  # noqa: E402
from gate.policy import load_policy  # noqa: E402

SIGNER = "a" * 40
APP = 4242
REAL_CERT = {"buildSignerURI": f"https://github.com/existinge/evespstack/.github/workflows/release-gate-reusable.yml@{SIGNER}",
             "buildSignerDigest": SIGNER}


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _commit(repo: Path, msg: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


def _base_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    shutil.copytree(ROOT, repo / "tools" / "release-gate",
                    ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    (repo / "tools" / "release-gate" / "config" / "release-gate.json").write_text(json.dumps({
        "version": 1, "repo": "existinge/evespstack",
        "reusable_workflow": ".github/workflows/release-gate-reusable.yml", "signer_sha": SIGNER,
        "release_app_id": APP, "policy_path": "tools/release-gate/policy.json",
        "protected_paths": ["tools/release-gate/**"],
        "receipts_ref": "refs/heads/verification-receipts", "trusted_reviewers": ["eve"]}), encoding="utf-8")
    (repo / "tools" / "release-gate" / "policy.json").write_text(json.dumps({
        "version": 1, "checks": {"release-gate-tests": {"command": ["true"]}},
        "map": {"tools/release-gate/**": ["release-gate-tests"]}}), encoding="utf-8")
    _commit(repo, "base")
    _git(repo, "checkout", "-q", "--orphan", "verification-receipts")
    (repo / "README.md").write_text("no verdicts yet\n", encoding="utf-8")
    _commit(repo, "receipts")
    _git(repo, "checkout", "-q", "main")
    return repo


def _policy_text(repo: Path) -> str:
    return (repo / "tools" / "release-gate" / "policy.json").read_text(encoding="utf-8")


def _statement(repo: Path, base: str, head: str, **over) -> dict:
    text = _policy_text(repo)
    policy = load_policy(text, receipt.policy_blob_sha256(text))
    tree = _git(repo, "rev-parse", f"{head}^{{tree}}")
    base_stmt = {"schema": receipt.SCHEMA, "repo": "existinge/evespstack", "pr_number": 13,
                 "head_sha": head, "head_tree": tree, "base_sha": base, "signer_sha": SIGNER,
                 "runner_sha": base, "policy_blob_sha256": policy.blob_sha256, "run_id": 7,
                 "run_attempt": 1,
                 "checks": [{"id": "release-gate-tests", "command": ["true"], "exit_code": 1,
                             "collected": 2, "names": ["test_gate.py"], "artifact_sha256": ""}],
                 "artifacts": {}, "signed": "SIGNED", "release_verdict": "NOT_EVALUATED"}
    base_stmt.update(over)
    return base_stmt


def _evaluate(repo: Path, base: str, head: str, statement: dict, reviews: list[dict]) -> str:
    return evaluate(str(repo), base=base, head=head, statement_text=json.dumps(statement), cert=REAL_CERT,
                    artifacts={}, reviews=reviews, commit_authors=[], pr_author="existinge",
                    check_run=None, expected_pr=13, expected_run_id=7, expected_run_attempt=1)


def _approval(head: str) -> list[dict]:
    return [{"user": {"login": "eve", "type": "User"}, "state": "APPROVED", "commit_id": head,
             "submitted_at": "2026-12-23T01:00:00Z"}]


def test_b16_b17_failing_tests_refuse_before_the_approval(tmp_path):
    repo = _base_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "tools" / "release-gate" / "zzz.py").write_text("x = 1\n", encoding="utf-8")
    head = _commit(repo, "change")
    failed = _statement(repo, base, head)
    with pytest.raises(Refusal) as e:
        _evaluate(repo, base, head, failed, reviews=[])
    assert e.value.name == "E_TEST_FAILED"
    green = _statement(repo, base, head, checks=[{**failed["checks"][0], "exit_code": 0}])
    assert _evaluate(repo, base, head, green, reviews=_approval(head)) == "PASS"


def test_b16_b17_a_failed_run_writes_a_fail_receipt_that_blocks_a_later_pass(tmp_path):
    repo = _base_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "tools" / "release-gate" / "zzz.py").write_text("x = 1\n", encoding="utf-8")
    head = _commit(repo, "change")
    failed = _statement(repo, base, head)
    (tmp_path / "st.json").write_text(json.dumps(failed), encoding="utf-8")
    (tmp_path / "cert.json").write_text(json.dumps(REAL_CERT), encoding="utf-8")
    work = repo / "tools" / "release-gate"
    pub = subprocess.run([sys.executable, "publish.py", "--repo", str(repo), "--base", base, "--head", head,
                          "--pr", "13", "--pr-author", "existinge", "--statement", str(tmp_path / "st.json"),
                          "--cert", str(tmp_path / "cert.json"), "--receipt-out", str(tmp_path / "rec"),
                          "--verdict-out", str(tmp_path / "v.json")], cwd=work, capture_output=True, text=True)
    assert pub.returncode == 1, pub.stderr
    assert json.loads((tmp_path / "v.json").read_text())["refusal"] == "E_TEST_FAILED"
    recs = list((tmp_path / "rec").glob("*.json"))
    assert len(recs) == 1 and json.loads(recs[0].read_text())["verdict"] == "FAIL"
    _git(repo, "checkout", "-q", "verification-receipts")
    (repo / "r.json").write_text(recs[0].read_text(), encoding="utf-8")
    _commit(repo, "fail")
    _git(repo, "checkout", "-q", "main")
    green = _statement(repo, base, head, checks=[{**failed["checks"][0], "exit_code": 0}])
    (tmp_path / "st2.json").write_text(json.dumps(green), encoding="utf-8")
    (tmp_path / "reviews.json").write_text(json.dumps(_approval(head)), encoding="utf-8")
    pub2 = subprocess.run([sys.executable, "publish.py", "--repo", str(repo), "--base", base, "--head", head,
                           "--pr", "13", "--pr-author", "existinge", "--statement", str(tmp_path / "st2.json"),
                           "--cert", str(tmp_path / "cert.json"), "--reviews", str(tmp_path / "reviews.json"),
                           "--receipt-out", str(tmp_path / "rec2"), "--verdict-out", str(tmp_path / "v2.json")],
                          cwd=work, capture_output=True, text=True)
    assert pub2.returncode == 1, pub2.stderr
    assert json.loads((tmp_path / "v2.json").read_text())["refusal"] == "E_FAIL_HISTORY"


def _full_repo(tmp_path: Path) -> Path:
    repo = _base_repo(tmp_path)
    shutil.copytree(REPO_ROOT / "tools" / "verification-gate", repo / "tools" / "verification-gate",
                    ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    _commit(repo, "verification-gate")
    return repo


def _real_policy() -> object:
    text = (ROOT / "policy.json").read_text(encoding="utf-8")
    return load_policy(text, receipt.policy_blob_sha256(text))


def test_b15_a_real_syntax_error_is_a_test_failure_not_an_evidence_mismatch(tmp_path):
    repo = _full_repo(tmp_path)
    (repo / "tools" / "release-gate" / "policy.json").write_text(
        (ROOT / "policy.json").read_text(encoding="utf-8"), encoding="utf-8"
    )
    base = _commit(repo, "real policy")
    (repo / "tools" / "release-gate" / "gate" / "receipt.py").write_text("def broken(:\n", encoding="utf-8")
    head = _commit(repo, "break receipt")
    policy = _real_policy()
    result = run_mapped(str(repo), policy, ["release-gate-tests"])[0]
    assert result.exit_code != 0 and result.collected == 0, (result.exit_code, result.collected)
    spec = policy.checks["release-gate-tests"]
    statement = {"schema": receipt.SCHEMA, "repo": "existinge/evespstack", "pr_number": 13,
                 "head_sha": head, "head_tree": _git(repo, "rev-parse", f"{head}^{{tree}}"),
                 "base_sha": base, "signer_sha": SIGNER,
                 "runner_sha": base, "policy_blob_sha256": policy.blob_sha256,
                 "run_id": 7, "run_attempt": 1,
                 "checks": [{"id": "release-gate-tests", "command": list(spec.command),
                             "exit_code": result.exit_code, "collected": result.collected,
                             "names": list(result.names), "artifact_sha256": ""}],
                 "artifacts": {}, "signed": "SIGNED", "release_verdict": "NOT_EVALUATED"}
    from gate.policy import load_config
    config = load_config(json.dumps({"version": 1, "repo": "existinge/evespstack",
        "reusable_workflow": ".github/workflows/release-gate-reusable.yml", "signer_sha": SIGNER,
        "release_app_id": APP, "policy_path": "tools/release-gate/policy.json",
        "protected_paths": ["tools/release-gate/**"], "receipts_ref": "refs/heads/verification-receipts"}))
    with pytest.raises(Refusal) as e:
        receipt.verify_statement(statement, config=config, policy=policy, expected_head=statement["head_sha"],
                                 expected_tree=statement["head_tree"], expected_base=statement["base_sha"],
                                 expected_runner=statement["base_sha"], artifacts={},
                                 required_checks={"release-gate-tests"})
    assert e.value.name == "E_TEST_FAILED"
    with pytest.raises(Refusal) as e:
        receipt.decide(statement, config, policy)
    assert e.value.name == "E_TEST_FAILED"
    st_path = tmp_path / "st.json"
    cert_path = tmp_path / "cert.json"
    rec_dir = tmp_path / "rec"
    verdict_path = tmp_path / "v.json"
    st_path.write_text(json.dumps(statement), encoding="utf-8")
    cert_path.write_text(json.dumps(REAL_CERT), encoding="utf-8")
    rc = publish.main([
        "--repo", str(repo), "--base", base, "--head", head, "--pr", "13",
        "--pr-author", "existinge", "--statement", str(st_path), "--cert", str(cert_path),
        "--receipt-out", str(rec_dir), "--verdict-out", str(verdict_path),
    ])
    assert rc == 1
    assert json.loads(verdict_path.read_text(encoding="utf-8"))["refusal"] == "E_TEST_FAILED"
    recs = [json.loads(p.read_text(encoding="utf-8")) for p in rec_dir.glob("*.json")]
    assert len(recs) == 1 and recs[0]["verdict"] == "FAIL"


def test_c16_c18_a_non_ascii_symlink_name_is_still_seen(tmp_path):
    repo = tmp_path / "repo"
    (repo / "tools" / "release-gate" / "config").mkdir(parents=True)
    (repo / "tools" / "release-gate" / "config" / "release-gate.json").write_text(json.dumps({
        "version": 1, "repo": "existinge/evespstack",
        "reusable_workflow": ".github/workflows/release-gate-reusable.yml", "signer_sha": SIGNER,
        "release_app_id": APP, "policy_path": "tools/release-gate/policy.json",
        "protected_paths": ["tools/verification-gate/**"],
        "receipts_ref": "refs/heads/verification-receipts"}), encoding="utf-8")
    (repo / "tools" / "release-gate" / "policy.json").write_text(json.dumps({
        "version": 1, "checks": {"vg-tests": {"command": ["true"]}},
        "map": {"tools/verification-gate/**": ["vg-tests"]}}), encoding="utf-8")
    (repo / "tools" / "verification-gate" / "gate").mkdir(parents=True)
    (repo / "tools" / "verification-gate" / "gate" / "core.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _commit(repo, "base")
    base = _git(repo, "rev-parse", "HEAD")
    blob = _git(repo, "rev-parse", "HEAD:tools/verification-gate/gate/core.py")
    _git(repo, "update-index", "--add", "--cacheinfo",
         f"120000,{blob},tools/verification-gate/gate/link\u00e9")
    _git(repo, "commit", "-q", "--no-verify", "-m", "a non-ascii link")
    head = _git(repo, "rev-parse", "HEAD")
    assert "120000 " in _git(repo, "ls-tree", "-r", head)
    with pytest.raises(Refusal) as e:
        plan(str(repo), base, head)
    assert e.value.name == "E_HARNESS_LINK"


def test_b19_no_mapped_test_line_means_no_pass_receipt(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    head = _commit(repo, "base")
    (tmp_path / "st.json").write_text(json.dumps({"checks": [{"names": ["gone.py"]}]}), encoding="utf-8")
    failed = publish.write_pass_receipt(str(repo), head, "b" * 64, tmp_path / "st.json",
                                        tmp_path / "rec", publish.derived_notes("required"))
    assert failed == "E_NO_RECEIPT"
    assert not list((tmp_path / "rec").glob("*.json"))


def test_b20_a_real_verification_gate_run_records_mapped_test_paths(tmp_path):
    repo = _full_repo(tmp_path)
    head = _git(repo, "rev-parse", "HEAD")
    policy = _real_policy()
    result = run_mapped(str(repo), policy, ["verification-gate-tests"])[0]
    assert result.exit_code == 0, result
    assert any(n.startswith("tools/verification-gate/tests/") for n in result.names), result.names
    proof = receipt.proof_from_tests(str(repo), head, list(result.names))
    assert proof and all(c["file"].startswith("tools/verification-gate/tests/") for c in proof)
