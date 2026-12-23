"""Tests for Riemann's sixth-version findings on PR #13.

1. a PASS receipt records config.repo, and today's check.py reads it (real check.py, B11/B23)
2. an unlinked commit author is checked after the test decision (B21/B22)
3. a non-English test file name is restored and run (real pytest, C19)
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parents[1]
sys.path.insert(0, str(ROOT))

from gate import receipt  # noqa: E402
from gate.gate import restore_test_harness, run_mapped  # noqa: E402
from gate.policy import load_policy  # noqa: E402

SIGNER = "a" * 40
APP = 4242
ORIGIN = "https://github.com/existinge/evespstack.git"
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


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    shutil.copytree(ROOT, repo / "tools" / "release-gate",
                    ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "remote", "add", "origin", ORIGIN)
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


def _statement(repo: Path, base: str, head: str, exit_code: int, names: list[str]) -> dict:
    text = (repo / "tools" / "release-gate" / "policy.json").read_text(encoding="utf-8")
    policy = load_policy(text, receipt.policy_blob_sha256(text))
    tree = _git(repo, "rev-parse", f"{head}^{{tree}}")
    return {"schema": receipt.SCHEMA, "repo": "existinge/evespstack", "pr_number": 13,
            "head_sha": head, "head_tree": tree, "base_sha": base, "signer_sha": SIGNER,
            "runner_sha": base, "policy_blob_sha256": policy.blob_sha256, "run_id": 7, "run_attempt": 1,
            "checks": [{"id": "release-gate-tests", "command": ["true"], "exit_code": exit_code,
                        "collected": 1, "names": names, "artifact_sha256": ""}],
            "artifacts": {}, "signed": "SIGNED", "release_verdict": "NOT_EVALUATED"}


def _approval(head: str) -> str:
    return json.dumps([{"user": {"login": "eve", "type": "User"}, "state": "APPROVED",
                        "commit_id": head, "submitted_at": "2026-12-23T01:00:00Z"}])


def _publish(repo: Path, base: str, head: str, statement: dict, extra: list[str]) -> subprocess.CompletedProcess:
    (repo.parent / "st.json").write_text(json.dumps(statement), encoding="utf-8")
    (repo.parent / "cert.json").write_text(json.dumps(REAL_CERT), encoding="utf-8")
    work = repo / "tools" / "release-gate"
    return subprocess.run([sys.executable, "publish.py", "--repo", str(repo), "--base", base,
                           "--head", head, "--pr", "13", "--pr-author", "existinge",
                           "--statement", str(repo.parent / "st.json"), "--cert", str(repo.parent / "cert.json"),
                           "--receipt-out", str(repo.parent / "rec"), "--verdict-out", str(repo.parent / "v.json"),
                           *extra], cwd=work, capture_output=True, text=True)


def test_b11_a_pass_receipt_uses_config_repo_and_check_py_reads_it(tmp_path):
    repo = _repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "tools" / "release-gate" / "zzz.py").write_text("x = 1\n", encoding="utf-8")
    head = _commit(repo, "change")
    (repo.parent / "reviews.json").write_text(_approval(head), encoding="utf-8")
    statement = _statement(repo, base, head, 0, ["tools/release-gate/README.md"])
    pub = _publish(repo, base, head, statement, ["--reviews", str(repo.parent / "reviews.json")])
    assert pub.returncode == 0, pub.stderr
    recs = list((repo.parent / "rec").glob("*.json"))
    assert len(recs) == 1
    assert json.loads(recs[0].read_text())["repo"] == "https://github.com/existinge/evespstack"
    check = REPO_ROOT / "tools" / "verification-gate" / "gate" / "check.py"
    proc = subprocess.run([sys.executable, str(check), "--repo", str(repo), "--commit", head,
                           "--store", str(repo.parent / "rec")], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_b21_b22_unlinked_author_is_checked_after_the_test_decision(tmp_path):
    repo = _repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "tools" / "release-gate" / "zzz.py").write_text("x = 1\n", encoding="utf-8")
    head = _commit(repo, "change")
    failed = _publish(repo, base, head, _statement(repo, base, head, 1, ["test_gate.py"]),
                      ["--commit-authors", "?"])
    assert failed.returncode == 1, failed.stderr
    assert json.loads((repo.parent / "v.json").read_text())["refusal"] == "E_TEST_FAILED"
    recs = list((repo.parent / "rec").glob("*.json"))
    assert len(recs) == 1 and json.loads(recs[0].read_text())["verdict"] == "FAIL"
    _git(repo, "checkout", "-q", "verification-receipts")
    (repo / "r.json").write_text(recs[0].read_text(), encoding="utf-8")
    _commit(repo, "fail")
    _git(repo, "checkout", "-q", "main")
    (repo.parent / "reviews.json").write_text(_approval(head), encoding="utf-8")
    green = _publish(repo, base, head, _statement(repo, base, head, 0, ["test_gate.py"]),
                     ["--reviews", str(repo.parent / "reviews.json")])
    assert green.returncode == 1, green.stderr
    assert json.loads((repo.parent / "v.json").read_text())["refusal"] == "E_FAIL_HISTORY"
    (repo / "tools" / "release-gate" / "yyy.py").write_text("y = 1\n", encoding="utf-8")
    head2 = _commit(repo, "a second, passing change with no FAIL yet")
    passing = _publish(repo, base, head2, _statement(repo, base, head2, 0, ["test_gate.py"]),
                       ["--commit-authors", "?", "--reviews", str(repo.parent / "reviews.json")])
    assert passing.returncode == 1, passing.stderr
    assert json.loads((repo.parent / "v.json").read_text())["refusal"] == "E_AUTHOR_UNLINKED"


def test_c19_a_non_english_test_file_name_is_restored_and_run(tmp_path):
    repo = tmp_path / "repo"
    (repo / "tools" / "release-gate" / "tests").mkdir(parents=True)
    (repo / "tools" / "release-gate" / "tests" / "test_caf\u00e9.py").write_text(
        "def test_cafe():\n    assert False, 'still broken'\n", encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _commit(repo, "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "tools" / "release-gate" / "tests" / "test_caf\u00e9.py").unlink()
    _commit(repo, "delete the accented test")
    text = json.dumps({"version": 1, "checks": {"release-gate-tests": {
        "command": ["python3", "-P", "-m", "pytest", "-q", "-rA", "tools/release-gate/tests"]}},
        "map": {"tools/release-gate/**": ["release-gate-tests"]}})
    policy = load_policy(text, receipt.policy_blob_sha256(text))
    restore_test_harness(str(repo), base, policy, ["release-gate-tests"])
    assert (repo / "tools" / "release-gate" / "tests" / "test_caf\u00e9.py").exists()
    result = run_mapped(str(repo), policy, ["release-gate-tests"])[0]
    assert result.exit_code != 0, result.exit_code
