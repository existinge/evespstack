"""Tests for Riemann's seventh-version findings on PR #13.

1. the receipt push retries a race, checks every git result, verifies remote state, and a FAIL wins
2. the workflow's real receipt step handles two overlapping runs (different commits, and same commit
   with PASS first and with FAIL first)
3. a mixed failure is a test failure through publish.main in any check order, not ZERO_TESTS or a
   missing-name mismatch
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parents[1]
sys.path.insert(0, str(ROOT))

import receipts_push  # noqa: E402
from gate import failhistory, receipt  # noqa: E402
from gate.policy import load_policy  # noqa: E402

SIGNER = "a" * 40
APP = 4242
REF = "refs/heads/verification-receipts"
REAL_CERT = {"buildSignerURI": f"https://github.com/existinge/evespstack/.github/workflows/release-gate-reusable.yml@{SIGNER}",
             "buildSignerDigest": SIGNER}


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _bare(tmp_path: Path) -> Path:
    org = tmp_path / "o.git"
    subprocess.run(["git", "init", "-q", "--bare", str(org)], check=True)
    seed = tmp_path / "seed"
    (seed / "x").mkdir(parents=True)
    _git(seed, "init", "-q", "-b", "main")
    _git(seed, "config", "user.email", "t@example.invalid")
    _git(seed, "config", "user.name", "t")
    (seed / "README.md").write_text("x\n", encoding="utf-8")
    _git(seed, "add", "-A")
    _git(seed, "commit", "-q", "-m", "seed")
    _git(seed, "push", "-q", str(org), f"HEAD:{REF}")
    return org


def _checkout(org: Path, d: Path) -> None:
    d.mkdir()
    _git(d, "init", "-q")
    _git(d, "remote", "add", "origin", str(org))
    _git(d, "fetch", "-q", "origin", f"+{REF}:{REF}")
    _git(d, "checkout", "-q", "verification-receipts")


def _write(path: Path, commit: str, verdict: str, artifacts: str = "b" * 64) -> None:
    path.write_text(json.dumps({"commit": commit, "artifacts_sha256": artifacts, "verdict": verdict}),
                    encoding="utf-8")


def _find_posix_shell() -> str:
    for name in ("bash", "sh"):
        found = shutil.which(name)
        if found:
            probe = subprocess.run([found, "-c", "set -euo pipefail; echo ok"],
                                   capture_output=True, text=True)
            if probe.returncode == 0:
                return found
    git_exe = shutil.which("git")
    if git_exe:
        git_root = Path(git_exe).resolve().parent.parent
        for rel in ("usr/bin/bash.exe", "usr/bin/sh.exe", "bin/bash.exe", "bin/sh.exe"):
            cand = git_root / rel
            if cand.is_file():
                probe = subprocess.run([str(cand), "-c", "set -euo pipefail; echo ok"],
                                       capture_output=True, text=True)
                if probe.returncode == 0:
                    return str(cand)
    pytest.fail("no POSIX shell supporting pipefail found")


def _workflow_receipt_step_script(remote_url: str) -> str:
    yaml = pytest.importorskip("yaml")
    wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "release-gate-reusable.yml").read_text(encoding="utf-8"))
    for step in wf["jobs"]["publish"]["steps"]:
        if "receipts branch" in str(step.get("name", "")):
            script = str(step["run"])
            old = "https://x-access-token:$GH_TOKEN@github.com/${{ steps.cfg.outputs.repo }}.git"
            assert old in script
            return script.replace(old, remote_url)
    pytest.fail("receipt write step not found in release-gate-reusable.yml")


def _make_python3_shim(bin_dir: Path) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    exe = Path(sys.executable).as_posix()
    shim = bin_dir / "python3"
    shim.write_text(f"#!/bin/sh\nexec \"{exe}\" \"$@\"\n", encoding="utf-8", newline="\n")
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _setup_workspace(tmp_path: Path) -> tuple[Path, Path]:
    workspace = tmp_path / "ws"
    trusted_rg = workspace / "trusted" / "tools" / "release-gate"
    shutil.copytree(ROOT, trusted_rg, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    head_dir = workspace / "head"
    head_dir.mkdir(parents=True)
    return workspace, head_dir


def _run_overlap_workflow_step(
    tmp_path: Path,
    *,
    run1_receipt: tuple[str, str, str],
    run2_receipt: tuple[str, str, str],
) -> tuple[int, Path, Path]:
    shell = _find_posix_shell()
    org = _bare(tmp_path)
    workspace, head_dir = _setup_workspace(tmp_path)
    bin_dir = tmp_path / "bin"
    _make_python3_shim(bin_dir)

    script_text = _workflow_receipt_step_script(org.as_posix())
    step_script = tmp_path / "receipt_step.sh"
    step_script.write_text(script_text, encoding="utf-8", newline="\n")

    rt1 = tmp_path / "rt1"
    (rt1 / "receipts").mkdir(parents=True)
    _write(rt1 / "receipts" / f"{run1_receipt[0][:20]}.json", *run1_receipt)

    rt2 = tmp_path / "rt2"
    (rt2 / "receipts").mkdir(parents=True)
    _write(rt2 / "receipts" / f"{run2_receipt[0][:20]}.json", *run2_receipt)

    marker = tmp_path / "race_triggered"
    run2_rc_file = tmp_path / "run2_rc"
    hook = org / "hooks" / "pre-receive"
    hook_body = "\n".join([
        "#!/bin/sh",
        f'if [ ! -f "{marker.as_posix()}" ]; then',
        f'  touch "{marker.as_posix()}"',
        "  unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_QUARANTINE_PATH",
        f'  RUNNER_TEMP="{rt2.as_posix()}" GITHUB_WORKSPACE="{workspace.as_posix()}" HEAD_SHA="{run2_receipt[0]}" GH_TOKEN="unused" "{Path(shell).as_posix()}" "{step_script.as_posix()}"',
        f'  echo $? > "{run2_rc_file.as_posix()}"',
        "  exit 1",
        "fi",
        "exit 0",
        "",
    ])
    hook.write_text(hook_body, encoding="utf-8", newline="\n")
    hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    shell_dir = str(Path(shell).resolve().parent)
    env = {
        **os.environ,
        "PATH": os.pathsep.join([str(bin_dir), shell_dir, os.environ.get("PATH", "")]),
        "RUNNER_TEMP": rt1.as_posix(),
        "GITHUB_WORKSPACE": workspace.as_posix(),
        "HEAD_SHA": run1_receipt[0],
        "GH_TOKEN": "unused",
    }
    proc = subprocess.run([shell, step_script.as_posix()], cwd=head_dir, env=env,
                          capture_output=True, text=True, encoding="utf-8")
    assert marker.exists(), f"overlap hook never fired: rc={proc.returncode} out={proc.stdout!r} err={proc.stderr!r}"
    assert run2_rc_file.read_text(encoding="utf-8").strip() == "0"
    return proc.returncode, org, tmp_path


def test_apply_fail_replaces_pass_and_pass_never_replaces_fail(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / f"{'a' * 20}.json").write_text(json.dumps({"commit": "a" * 40, "artifacts_sha256": "b" * 64,
                                                        "verdict": "PASS"}), encoding="utf-8")
    rec = tmp_path / "rec"
    rec.mkdir()
    _write(rec / "fail.json", "a" * 40, "FAIL")
    assert receipts_push.apply_receipts(work, rec) is False
    assert json.loads((work / f"{'a' * 20}.json").read_text())["verdict"] == "FAIL"
    rec2 = tmp_path / "rec2"
    rec2.mkdir()
    _write(rec2 / "pass.json", "a" * 40, "PASS")
    assert receipts_push.apply_receipts(work, rec2) is True
    assert json.loads((work / f"{'a' * 20}.json").read_text())["verdict"] == "FAIL"


def test_push_saves_both_receipts_when_two_runs_race(tmp_path):
    org = _bare(tmp_path)
    rec = tmp_path / "rec"
    rec.mkdir()
    _write(rec / "a.json", "a" * 40, "FAIL")
    state = {"done": False}

    def competing():
        if state["done"]:
            return
        state["done"] = True
        d = tmp_path / "other"
        _checkout(org, d)
        _write(d / f"{'b' * 20}.json", "b" * 40, "FAIL", "c" * 64)
        _git(d, "config", "user.email", "t@example.invalid")
        _git(d, "config", "user.name", "t")
        _git(d, "add", "-A")
        _git(d, "commit", "-q", "-m", "competing")
        _git(d, "push", "-q", "origin", f"HEAD:{REF}")

    rc = receipts_push.push_with_retry(str(org), REF, rec, attempts=5, before_push=competing)
    assert rc == 0
    ls = subprocess.run(["git", "--git-dir", str(org), "ls-tree", "--name-only", REF],
                        capture_output=True, text=True).stdout
    assert f"{'a' * 20}.json" in ls and f"{'b' * 20}.json" in ls


def test_push_refuses_a_pass_over_an_existing_fail_for_the_same_commit(tmp_path):
    org = _bare(tmp_path)
    d = tmp_path / "seed2"
    _checkout(org, d)
    _write(d / f"{'a' * 20}.json", "a" * 40, "FAIL")
    _git(d, "config", "user.email", "t@example.invalid")
    _git(d, "config", "user.name", "t")
    _git(d, "add", "-A")
    _git(d, "commit", "-q", "-m", "fail")
    _git(d, "push", "-q", "origin", f"HEAD:{REF}")
    rec = tmp_path / "rec"
    rec.mkdir()
    _write(rec / "pass.json", "a" * 40, "PASS")
    assert receipts_push.push_with_retry(str(org), REF, rec, attempts=5) == 1
    content = subprocess.run(["git", "--git-dir", str(org), "show", f"{REF}:{'a' * 20}.json"],
                             capture_output=True, text=True).stdout
    assert json.loads(content)["verdict"] == "FAIL"


def test_push_returns_nonzero_when_commit_or_checkout_fails(tmp_path, monkeypatch):
    org = _bare(tmp_path)
    rec = tmp_path / "rec"
    rec.mkdir()
    _write(rec / "fail.json", "a" * 40, "FAIL")
    real_git = receipts_push._git

    def fail_commit(cwd, *args):
        if args and args[0] == "commit":
            return subprocess.CompletedProcess(["git", *args], 1, b"", b"forced commit failure")
        return real_git(cwd, *args)

    monkeypatch.setattr(receipts_push, "_git", fail_commit)
    assert receipts_push.push_with_retry(str(org), REF, rec, attempts=2) == 1
    ls = subprocess.run(["git", "--git-dir", str(org), "ls-tree", "--name-only", REF],
                        capture_output=True, text=True).stdout
    assert f"{'a' * 20}.json" not in ls

    def fail_checkout(cwd, *args):
        if args and args[0] == "checkout":
            return subprocess.CompletedProcess(["git", *args], 1, b"", b"forced checkout failure")
        return real_git(cwd, *args)

    monkeypatch.setattr(receipts_push, "_git", fail_checkout)
    assert receipts_push.push_with_retry(str(org), REF, rec, attempts=2) == 1
    ls = subprocess.run(["git", "--git-dir", str(org), "ls-tree", "--name-only", REF],
                        capture_output=True, text=True).stdout
    assert f"{'a' * 20}.json" not in ls


def test_push_returns_nonzero_if_remote_lacks_receipt_after_push(tmp_path, monkeypatch):
    org = _bare(tmp_path)
    rec = tmp_path / "rec"
    rec.mkdir()
    _write(rec / "fail.json", "a" * 40, "FAIL")
    real_git = receipts_push._git

    def fake_push(cwd, *args):
        if args and args[0] == "push":
            return subprocess.CompletedProcess(["git", *args], 0, b"", b"")
        return real_git(cwd, *args)

    monkeypatch.setattr(receipts_push, "_git", fake_push)
    assert receipts_push.push_with_retry(str(org), REF, rec, attempts=2) == 1


def test_push_refuses_pass_when_fail_was_deleted_in_history(tmp_path):
    org = _bare(tmp_path)
    d = tmp_path / "hist"
    _checkout(org, d)
    _write(d / f"{'a' * 20}.json", "a" * 40, "FAIL")
    _git(d, "config", "user.email", "t@example.invalid")
    _git(d, "config", "user.name", "t")
    _git(d, "add", "-A")
    _git(d, "commit", "-q", "-m", "fail")
    _git(d, "rm", "-q", f"{'a' * 20}.json")
    _git(d, "commit", "-q", "-m", "delete fail")
    _git(d, "push", "-q", "origin", f"HEAD:{REF}")
    rec = tmp_path / "rec"
    rec.mkdir()
    _write(rec / "pass.json", "a" * 40, "PASS")
    assert receipts_push.push_with_retry(str(org), REF, rec, attempts=2) == 1


def test_push_creates_orphan_branch_when_remote_ref_is_absent(tmp_path):
    org = tmp_path / "empty.git"
    subprocess.run(["git", "init", "-q", "--bare", str(org)], check=True)
    rec = tmp_path / "rec"
    rec.mkdir()
    _write(rec / "fail.json", "a" * 40, "FAIL")
    assert receipts_push.push_with_retry(str(org), REF, rec, attempts=2) == 0
    shown = subprocess.run(["git", "--git-dir", str(org), "show", f"{REF}:{'a' * 20}.json"],
                           capture_output=True, text=True)
    assert shown.returncode == 0 and json.loads(shown.stdout)["verdict"] == "FAIL"


def test_push_never_prints_remote_token_on_failure(tmp_path, capsys):
    rec = tmp_path / "rec"
    rec.mkdir()
    _write(rec / "fail.json", "a" * 40, "FAIL")
    token = "SECRET_TOKEN_NEVER_LOG_987654"
    bad_remote = f"file://{tmp_path.as_posix()}/missing-{token}.git"
    assert receipts_push.push_with_retry(bad_remote, REF, rec, attempts=1) == 1
    captured = capsys.readouterr()
    assert token not in captured.out and token not in captured.err


def test_workflow_receipt_step_overlap_different_commits(tmp_path):
    commit_a, commit_b = "a" * 40, "b" * 40
    rc, org, _ = _run_overlap_workflow_step(
        tmp_path,
        run1_receipt=(commit_a, "FAIL", "1" * 64),
        run2_receipt=(commit_b, "FAIL", "2" * 64),
    )
    assert rc == 0
    ls = subprocess.run(["git", "--git-dir", str(org), "ls-tree", "--name-only", REF],
                        capture_output=True, text=True).stdout
    assert f"{commit_a[:20]}.json" in ls and f"{commit_b[:20]}.json" in ls
    verify_dir = tmp_path / "verify"
    _checkout(org, verify_dir)
    hit = failhistory.fail_for(str(verify_dir), REF, commit_a, "1" * 64)
    assert hit is not None and hit.verdict == "FAIL"


def test_workflow_receipt_step_overlap_same_commit_pass_first(tmp_path):
    commit_a = "a" * 40
    rc, org, _ = _run_overlap_workflow_step(
        tmp_path,
        run1_receipt=(commit_a, "FAIL", "1" * 64),
        run2_receipt=(commit_a, "PASS", "1" * 64),
    )
    assert rc == 0
    shown = subprocess.run(["git", "--git-dir", str(org), "show", f"{REF}:{commit_a[:20]}.json"],
                           capture_output=True, text=True)
    assert shown.returncode == 0 and json.loads(shown.stdout)["verdict"] == "FAIL"
    verify_dir = tmp_path / "verify"
    _checkout(org, verify_dir)
    hit = failhistory.fail_for(str(verify_dir), REF, commit_a, "1" * 64)
    assert hit is not None and hit.verdict == "FAIL"


def test_workflow_receipt_step_overlap_same_commit_fail_first(tmp_path):
    commit_a = "a" * 40
    rc, org, _ = _run_overlap_workflow_step(
        tmp_path,
        run1_receipt=(commit_a, "PASS", "1" * 64),
        run2_receipt=(commit_a, "FAIL", "1" * 64),
    )
    assert rc != 0
    shown = subprocess.run(["git", "--git-dir", str(org), "show", f"{REF}:{commit_a[:20]}.json"],
                           capture_output=True, text=True)
    assert shown.returncode == 0 and json.loads(shown.stdout)["verdict"] == "FAIL"
    verify_dir = tmp_path / "verify"
    _checkout(org, verify_dir)
    hit = failhistory.fail_for(str(verify_dir), REF, commit_a, "1" * 64)
    assert hit is not None and hit.verdict == "FAIL"


def _repo(tmp_path: Path) -> Path:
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
        "receipts_ref": REF, "trusted_reviewers": ["eve"]}), encoding="utf-8")
    (repo / "tools" / "release-gate" / "policy.json").write_text(json.dumps({
        "version": 1, "checks": {"gate-a": {"command": ["true"], "expects": ["test_gate.py"]},
                                 "gate-b": {"command": ["true"]}},
        "map": {"tools/release-gate/**": ["gate-a", "gate-b"]}}), encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "checkout", "-q", "--orphan", "verification-receipts")
    (repo / "README.md").write_text("no verdicts yet\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "receipts")
    _git(repo, "checkout", "-q", "main")
    return repo


def _publish_mixed(tmp_path: Path, checks: list[dict]) -> tuple[int, dict, list]:
    repo = _repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "tools" / "release-gate" / "zzz.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "change")
    head = _git(repo, "rev-parse", "HEAD")
    text = (repo / "tools" / "release-gate" / "policy.json").read_text(encoding="utf-8")
    policy = load_policy(text, receipt.policy_blob_sha256(text))
    statement = {"schema": receipt.SCHEMA, "repo": "existinge/evespstack", "pr_number": 13,
                 "head_sha": head, "head_tree": _git(repo, "rev-parse", "HEAD^{tree}"), "base_sha": base,
                 "signer_sha": SIGNER, "runner_sha": base, "policy_blob_sha256": policy.blob_sha256,
                 "run_id": 7, "run_attempt": 1, "checks": checks, "artifacts": {}, "signed": "SIGNED",
                 "release_verdict": "NOT_EVALUATED"}
    (tmp_path / "st.json").write_text(json.dumps(statement), encoding="utf-8")
    (tmp_path / "cert.json").write_text(json.dumps(REAL_CERT), encoding="utf-8")
    work = repo / "tools" / "release-gate"
    proc = subprocess.run([sys.executable, "publish.py", "--repo", str(repo), "--base", base, "--head", head,
                           "--pr", "13", "--pr-author", "existinge", "--statement", str(tmp_path / "st.json"),
                           "--cert", str(tmp_path / "cert.json"), "--receipt-out", str(tmp_path / "rec"),
                           "--verdict-out", str(tmp_path / "v.json")], cwd=work, capture_output=True, text=True)
    verdict = json.loads((tmp_path / "v.json").read_text())
    recs = [json.loads(p.read_text()) for p in (tmp_path / "rec").glob("*.json")]
    return proc.returncode, verdict, recs


def test_mixed_failure_is_a_test_failure_through_publish(tmp_path):
    checks = [{"id": "gate-a", "command": ["true"], "exit_code": 1, "collected": 1,
               "names": ["test_gate.py"], "artifact_sha256": ""},
              {"id": "gate-b", "command": ["true"], "exit_code": 0, "collected": 0,
               "names": [], "artifact_sha256": ""}]
    code, verdict, recs = _publish_mixed(tmp_path, checks)
    assert code == 1 and verdict["refusal"] == "E_TEST_FAILED"
    assert len(recs) == 1 and recs[0]["verdict"] == "FAIL"


def test_mixed_failure_zero_tests_first_is_still_a_test_failure(tmp_path):
    checks = [{"id": "gate-a", "command": ["true"], "exit_code": 0, "collected": 0,
               "names": [], "artifact_sha256": ""},
              {"id": "gate-b", "command": ["true"], "exit_code": 1, "collected": 1,
               "names": ["test_other.py"], "artifact_sha256": ""}]
    code, verdict, recs = _publish_mixed(tmp_path, checks)
    assert code == 1 and verdict["refusal"] == "E_TEST_FAILED"
    assert len(recs) == 1 and recs[0]["verdict"] == "FAIL"


def test_mixed_failure_exit_five_first_is_still_a_test_failure(tmp_path):
    checks = [{"id": "gate-a", "command": ["true"], "exit_code": 5, "collected": 0,
               "names": [], "artifact_sha256": ""},
              {"id": "gate-b", "command": ["true"], "exit_code": 1, "collected": 1,
               "names": ["test_other.py"], "artifact_sha256": ""}]
    code, verdict, recs = _publish_mixed(tmp_path, checks)
    assert code == 1 and verdict["refusal"] == "E_TEST_FAILED"
    assert len(recs) == 1 and recs[0]["verdict"] == "FAIL"


def test_a_mixed_failure_with_a_missing_name_is_a_test_failure(tmp_path):
    checks = [{"id": "gate-a", "command": ["true"], "exit_code": 1, "collected": 1,
               "names": [], "artifact_sha256": ""},
              {"id": "gate-b", "command": ["true"], "exit_code": 0, "collected": 1,
               "names": [], "artifact_sha256": ""}]
    code, verdict, recs = _publish_mixed(tmp_path, checks)
    assert code == 1 and verdict["refusal"] == "E_TEST_FAILED"
    assert len(recs) == 1 and recs[0]["verdict"] == "FAIL"


def test_mixed_failure_missing_name_first_is_still_a_test_failure(tmp_path):
    checks = [{"id": "gate-a", "command": ["true"], "exit_code": 0, "collected": 1,
               "names": [], "artifact_sha256": ""},
              {"id": "gate-b", "command": ["true"], "exit_code": 1, "collected": 1,
               "names": ["test_other.py"], "artifact_sha256": ""}]
    code, verdict, recs = _publish_mixed(tmp_path, checks)
    assert code == 1 and verdict["refusal"] == "E_TEST_FAILED"
    assert len(recs) == 1 and recs[0]["verdict"] == "FAIL"
