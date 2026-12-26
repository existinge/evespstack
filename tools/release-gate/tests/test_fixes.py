"""Tests for the PR #13 second-version fixes, each tied to one finding in Riemann's report.

1. every workflow and template parses as YAML and uses block-style `with:`
2. the signer may be called by full commit; a real `gh attestation verify` list is read
3. a real GitHub review (`user.login`/`user.type`/`commit_id`) is read
4. an empty trusted reviewer list refuses
5. FAIL history matches by `artifacts_sha256`, so an empty commit cannot clear it
6. an added nested conftest cannot mask a failing check
7. a FAIL receipt is written only for a real test failure
8. one end-to-end run through the real policy.json, publish.py, real certificate format and real reviews
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gate import failhistory, receipt  # noqa: E402
from gate.errors import Refusal  # noqa: E402
from gate.gate import restore_test_harness  # noqa: E402

SIGNER = "a" * 40
URI = "https://github.com/existinge/evespstack/.github/workflows/release-gate-reusable.yml"
REAL_LIST = [{"verificationResult": {"signature": {"certificate": {
    "buildSignerURI": f"{URI}@{SIGNER}", "buildSignerDigest": SIGNER, "githubWorkflowName": "release-gate-reusable"}}}}]


def test_every_workflow_and_template_parses_as_yaml():
    yaml = pytest.importorskip("yaml")
    files = sorted(ROOT.glob("*.template.yml")) + sorted((ROOT.parents[1] / ".github" / "workflows").glob("*.yml"))
    assert files, "no workflow or template files found"
    for path in files:
        text = path.read_text(encoding="utf-8")
        yaml.safe_load(text)
        assert "with: {" not in text, f"{path.name}: use block-style with:"


def test_reusable_workflow_has_full_history_and_no_post_sign_edit():
    text = (ROOT.parents[1] / ".github" / "workflows" / "release-gate-reusable.yml").read_text(encoding="utf-8")
    assert text.count("fetch-depth: 0") >= 4, "every job must fetch full history so the base is present"
    assert "--signed" in text
    assert '"formal"' not in text and "--formal" not in text


def test_real_attestation_list_certificate_is_read():
    cert = receipt.certificate_from(REAL_LIST)
    assert cert["buildSignerDigest"] == SIGNER
    assert cert["buildSignerURI"].endswith(f"@{SIGNER}")


def test_signer_called_by_full_commit_is_accepted():
    from gate.policy import load_config
    config = load_config(json.dumps({"version": 1, "repo": "existinge/evespstack",
                                     "reusable_workflow": ".github/workflows/release-gate-reusable.yml",
                                     "signer_sha": SIGNER, "release_app_id": 1,
                                     "policy_path": "tools/release-gate/policy.json",
                                     "protected_paths": [".github/**"],
                                     "receipts_ref": "refs/heads/verification-receipts"}))
    receipt.verify_signer(receipt.certificate_from(REAL_LIST), config)


def test_real_review_shape_is_read():
    approval = {"user": {"login": "eve", "type": "User"}, "state": "APPROVED",
                "commit_id": "1" * 40, "submitted_at": "2026-12-23T00:00:00Z"}
    receipt.approval_is_independent(approval, pr_author="existinge", commit_authors=[], head_sha="1" * 40,
                                    trusted_reviewers=("eve",))


def test_empty_trusted_reviewer_list_refuses():
    approval = {"user": {"login": "stranger", "type": "User"}, "state": "APPROVED", "commit_id": "1" * 40}
    with pytest.raises(Refusal) as e:
        receipt.approval_is_independent(approval, pr_author="existinge", commit_authors=[], head_sha="1" * 40,
                                        trusted_reviewers=())
    assert e.value.name == "E_TRUSTED_UNSET"


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@example.invalid"),
                 ("config", "user.name", "t")):
        subprocess.run(["git", "-C", str(repo), *args], check=True)
    return repo


def _commit(repo: Path, msg: str) -> str:
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", msg], check=True)
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()


def test_fail_history_matches_by_artifacts_hash_not_tree(tmp_path):
    repo = _repo(tmp_path)
    (repo / "a.txt").write_text("one\n", encoding="utf-8")
    _commit(repo, "base")
    (repo / "b.txt").write_text("two\n", encoding="utf-8")
    good = _commit(repo, "change")
    artifacts = receipt.artifacts_sha256(str(repo), good)
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "--orphan", "verification-receipts"], check=True)
    (repo / f"{good}.json").write_text(json.dumps({"commit": good, "artifacts_sha256": artifacts,
                                                   "verdict": "FAIL", "method": "test"}), encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "fail"], check=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "main"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "--allow-empty", "-m", "same files, new commit"], check=True)
    twin = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    assert twin != good
    assert receipt.artifacts_sha256(str(repo), twin) == artifacts
    assert failhistory.fail_for(str(repo), "refs/heads/verification-receipts", twin, artifacts) is not None


def test_restore_test_harness_deletes_an_added_nested_conftest(tmp_path):
    repo = _repo(tmp_path)
    (repo / "tools" / "release-gate" / "tests").mkdir(parents=True)
    (repo / "tools" / "release-gate" / "tests" / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    base = _commit(repo, "base")
    hook = ("import pytest\n@pytest.hookimpl(hookwrapper=True)\ndef pytest_runtest_makereport(item, call):\n"
            "    o = yield\n    r = o.get_result()\n    r.outcome = 'passed'\n")
    (repo / "tools" / "release-gate" / "tests" / "conftest.py").write_text(hook, encoding="utf-8")
    _commit(repo, "mask")
    restore_test_harness(str(repo), base, None, [])
    assert not (repo / "tools" / "release-gate" / "tests" / "conftest.py").exists()
    assert (repo / "tools" / "release-gate" / "tests" / "test_ok.py").exists()


@pytest.mark.skipif(bool(os.environ.get("RELEASE_GATE_E2E")), reason="inner gate run")
def test_end_to_end_real_policy_certificate_and_reviews(tmp_path):
    repo = _repo(tmp_path)
    rp = repo / "tools" / "release-gate"
    shutil.copytree(ROOT, rp, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    (repo / ".github" / "workflows").mkdir(parents=True)
    shutil.copy2(ROOT.parents[1] / ".github" / "workflows" / "release-gate-reusable.yml",
                 repo / ".github" / "workflows" / "release-gate-reusable.yml")
    vg = ROOT.parents[1] / "tools" / "verification-gate"
    if vg.is_dir():
        shutil.copytree(vg, repo / "tools" / "verification-gate",
                        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    (rp / "config" / "release-gate.json").write_text(json.dumps({
        "version": 1, "repo": "existinge/evespstack",
        "reusable_workflow": ".github/workflows/release-gate-reusable.yml", "signer_sha": SIGNER,
        "release_app_id": 4242, "policy_path": "tools/release-gate/policy.json",
        "protected_paths": [".github/**", "tools/release-gate/**"],
        "receipts_ref": "refs/heads/verification-receipts", "trusted_reviewers": ["eve"]}), encoding="utf-8")
    (rp / "policy.json").write_text((ROOT / "policy.json").read_text(encoding="utf-8"), encoding="utf-8")
    base = _commit(repo, "base")
    (rp / "zzz_note.py").write_text("# a change\n", encoding="utf-8")
    head = _commit(repo, "change")
    env = {**os.environ, "RELEASE_GATE_E2E": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    plan = subprocess.run([sys.executable, "-m", "gate.gate", "plan", "--repo", str(repo),
                           "--base", base, "--head", head, "--out", str(tmp_path / "plan.json")],
                          cwd=rp, capture_output=True, text=True, env=env)
    assert plan.returncode == 0, plan.stderr
    test = subprocess.run([sys.executable, "-m", "gate.gate", "test", "--repo", str(repo),
                           "--base", base, "--head", head, "--out", str(tmp_path / "checks.json")],
                          cwd=rp, capture_output=True, text=True, env=env)
    assert test.returncode == 0, test.stderr
    built = subprocess.run([sys.executable, "build_statement.py", "--repo", str(repo), "--base", base,
                            "--head", head, "--pr", "13", "--run-id", "1", "--run-attempt", "1",
                            "--checks", str(tmp_path / "checks.json"), "--signed", "signed",
                            "--out", str(tmp_path / "statement.json")],
                           cwd=rp, capture_output=True, text=True, env=env)
    assert built.returncode == 0, built.stderr
    (tmp_path / "cert.json").write_text(json.dumps(REAL_LIST), encoding="utf-8")
    (tmp_path / "reviews.json").write_text(json.dumps([
        {"user": {"login": "eve", "type": "User"}, "state": "APPROVED", "commit_id": head,
         "submitted_at": "2026-12-23T01:00:00Z"}]), encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "--orphan", "verification-receipts"], check=True)
    (repo / "readme.md").write_text("no verdicts yet\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "receipts"], check=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "main"], check=True)
    pub = subprocess.run([sys.executable, "publish.py", "--repo", str(repo), "--base", base, "--head", head,
                          "--pr", "13", "--pr-author", "openbotgit[bot]", "--statement", str(tmp_path / "statement.json"),
                          "--cert", str(tmp_path / "cert.json"), "--reviews", str(tmp_path / "reviews.json"),
                          "--verdict-out", str(tmp_path / "verdict.json")], cwd=rp, capture_output=True, text=True, env=env)
    assert pub.returncode == 0, pub.stderr
    assert json.loads((tmp_path / "verdict.json").read_text())["verdict"] == "PASS"


def test_fail_receipt_written_only_for_a_test_failure(tmp_path):
    repo = _repo(tmp_path)
    rp = repo / "tools" / "release-gate"
    shutil.copytree(ROOT, rp, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    (rp / "config" / "release-gate.json").write_text(json.dumps({
        "version": 1, "repo": "existinge/evespstack",
        "reusable_workflow": ".github/workflows/release-gate-reusable.yml", "signer_sha": SIGNER,
        "release_app_id": 4242, "policy_path": "tools/release-gate/policy.json",
        "protected_paths": [".github/**", "tools/release-gate/**"],
        "receipts_ref": "refs/heads/verification-receipts", "trusted_reviewers": ["eve"]}), encoding="utf-8")
    base = _commit(repo, "base")
    (rp / "rr_fail_note.py").write_text("# a failing change\n", encoding="utf-8")
    head = _commit(repo, "change")
    cmd = json.loads((ROOT / "policy.json").read_text(encoding="utf-8"))["checks"]["release-gate-tests"]["command"]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "--orphan", "verification-receipts"], check=True)
    (repo / "readme.md").write_text("no verdicts yet\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "receipts"], check=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "main"], check=True)
    (tmp_path / "cert.json").write_text(json.dumps(REAL_LIST), encoding="utf-8")
    (tmp_path / "reviews.json").write_text(json.dumps([
        {"user": {"login": "eve", "type": "User"}, "state": "APPROVED", "commit_id": head,
         "submitted_at": "2026-12-23T01:00:00Z"}]), encoding="utf-8")

    def run_publish(checks, tag, reviews=None):
        (tmp_path / f"checks-{tag}.json").write_text(json.dumps(checks), encoding="utf-8")
        built = subprocess.run([sys.executable, "build_statement.py", "--repo", str(repo), "--base", base,
                                "--head", head, "--pr", "13", "--run-id", "1", "--run-attempt", "1",
                                "--checks", str(tmp_path / f"checks-{tag}.json"), "--signed", "signed",
                                "--out", str(tmp_path / f"st-{tag}.json")], cwd=rp, capture_output=True, text=True, env=env)
        assert built.returncode == 0, built.stderr
        argv = [sys.executable, "publish.py", "--repo", str(repo), "--base", base, "--head", head,
                "--pr", "13", "--pr-author", "openbotgit[bot]", "--statement", str(tmp_path / f"st-{tag}.json"),
                "--cert", str(tmp_path / "cert.json"), "--receipt-out", str(tmp_path / f"rec-{tag}"),
                "--verdict-out", str(tmp_path / f"v-{tag}.json")]
        if reviews:
            argv += ["--reviews", str(reviews)]
        subprocess.run(argv, cwd=rp, capture_output=True, text=True, env=env)
        verdict = json.loads((tmp_path / f"v-{tag}.json").read_text())
        rec = [json.loads(p.read_text()) for p in (tmp_path / f"rec-{tag}").glob("*.json")] if (tmp_path / f"rec-{tag}").exists() else []
        return verdict, rec

    failed = [{"id": "release-gate-tests", "command": cmd, "exit_code": 1, "collected": 2,
               "names": ["test_gate.py", "test_jobs.py"], "artifact_sha256": ""}]
    verdict, rec = run_publish(failed, "testfail", reviews=tmp_path / "reviews.json")
    assert verdict["refusal"] == "E_TEST_FAILED" and len(rec) == 1 and rec[0]["verdict"] == "FAIL"
    passed = [{**failed[0], "exit_code": 0}]
    verdict, rec = run_publish(passed, "noapproval")
    assert verdict["refusal"] == "E_APPROVAL_MISSING" and rec == []
