"""Tests for Riemann's eighth-version findings on PR #13.

1. the workflow's real receipt and check-posting steps from release-gate-reusable.yml with a stub gh:
   lone green run (success), R6 finish in order (failure), R7 late green post re-read (failure),
   R8 unsaved FAIL still posts failure, failed re-read posts failure without leaking token,
   and more than five lost races succeeding on retry
2. receipts_push.push_with_retry uses a growing, random pause up to ten attempts with injectable sleep
3. build_statement.py refuses a null or invalid exit_code with E_MISSING_FIELD instead of TypeError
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
from gate.errors import CODES  # noqa: E402

REF = "refs/heads/verification-receipts"
REPO_SLUG = "existinge/evespstack"
SIGNER = "a" * 40


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "core.autocrlf=false", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _bare(tmp_path: Path, name: str = "o.git") -> Path:
    org = tmp_path / name
    subprocess.run(["git", "init", "-q", "--bare", str(org)], check=True)
    seed = tmp_path / f"seed-{name}"
    seed.mkdir(parents=True)
    _git(seed, "init", "-q", "-b", "main")
    (seed / "README.md").write_text("x\n", encoding="utf-8")
    _git(seed, "add", "-A")
    _git(seed, "commit", "-q", "-m", "seed")
    _git(seed, "push", "-q", str(org), f"HEAD:{REF}")
    return org


def _checkout(org: Path, dest: Path) -> None:
    dest.mkdir(parents=True)
    _git(dest, "init", "-q")
    _git(dest, "remote", "add", "origin", str(org))
    _git(dest, "fetch", "-q", "origin", f"+{REF}:{REF}")
    _git(dest, "checkout", "-q", "verification-receipts")


def _write_receipt(path: Path, commit: str, verdict: str, artifacts: str = "b" * 64) -> None:
    path.write_text(
        json.dumps({"commit": commit, "artifacts_sha256": artifacts, "verdict": verdict}),
        encoding="utf-8",
    )


def _stored_verdicts(org: Path) -> dict[str, str]:
    ls = subprocess.run(
        ["git", "--git-dir", str(org), "ls-tree", "--name-only", REF],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout.splitlines()
    out: dict[str, str] = {}
    for name in ls:
        if not name.endswith(".json"):
            continue
        raw = subprocess.run(
            ["git", "--git-dir", str(org), "show", f"{REF}:{name}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        ).stdout
        out[name] = json.loads(raw)["verdict"]
    return out


def _find_posix_shell() -> str:
    for name in ("bash", "sh"):
        found = shutil.which(name)
        if found:
            probe = subprocess.run([found, "-c", "set -euo pipefail; echo ok"], capture_output=True, text=True)
            if probe.returncode == 0:
                return found
    git_exe = shutil.which("git")
    if git_exe:
        git_root = Path(git_exe).resolve().parent.parent
        for rel in ("usr/bin/bash.exe", "usr/bin/sh.exe", "bin/bash.exe", "bin/sh.exe"):
            cand = git_root / rel
            if cand.is_file():
                probe = subprocess.run([str(cand), "-c", "set -euo pipefail; echo ok"], capture_output=True, text=True)
                if probe.returncode == 0:
                    return str(cand)
    pytest.fail("no POSIX shell supporting pipefail found")


def _load_publish_steps() -> list[dict]:
    yaml = pytest.importorskip("yaml")
    wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "release-gate-reusable.yml").read_text(encoding="utf-8"))
    return wf["jobs"]["publish"]["steps"]


def _step_script(steps: list[dict], prefix: str) -> str:
    step = next(s for s in steps if str(s.get("name", "")).startswith(prefix))
    script = str(step["run"]).replace("${{ steps.cfg.outputs.repo }}", REPO_SLUG)
    assert "${{" not in script, f"unexpanded expression in {prefix!r}"
    return script


def _make_shims(bin_dir: Path) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    exe = Path(sys.executable).as_posix()
    py_shim = bin_dir / "python3"
    py_shim.write_text(f'#!/bin/sh\nexec "{exe}" "$@"\n', encoding="utf-8", newline="\n")
    py_shim.chmod(py_shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    gh_shim = bin_dir / "gh"
    gh_shim.write_text(
        '#!/bin/sh\nfor a in "$@"; do case "$a" in conclusion=*) echo "$WHO ${a#conclusion=}" >> "$GHLOG";; esac; done\n',
        encoding="utf-8",
        newline="\n",
    )
    gh_shim.chmod(gh_shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class _WorkflowHarness:
    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path
        self.shell = _find_posix_shell()
        self.workspace = tmp_path / "ws"
        shutil.copytree(
            ROOT,
            self.workspace / "trusted" / "tools" / "release-gate",
            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"),
        )
        self.head_dir = self.workspace / "head"
        self.head_dir.mkdir(parents=True)
        self.bin_dir = tmp_path / "bin"
        _make_shims(self.bin_dir)
        steps = _load_publish_steps()
        self.receipt_sh = tmp_path / "receipt.sh"
        self.post_sh = tmp_path / "post.sh"
        self.receipt_sh.write_text(_step_script(steps, "Write the derived receipt"), encoding="utf-8", newline="\n")
        self.post_sh.write_text(_step_script(steps, "Post the release-verdict"), encoding="utf-8", newline="\n")
        self.ghlog = tmp_path / "checks.log"

    def checks(self) -> list[str]:
        if not self.ghlog.exists():
            return []
        return [line for line in self.ghlog.read_text(encoding="utf-8").splitlines() if line]

    def run_step(
        self,
        script: Path,
        *,
        who: str,
        runner_temp: Path,
        head_sha: str,
        remote_target: Path,
        receipts_outcome: str = "success",
        token: str = "none",
        hooks_dir: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        cfg = [
            ("core.autocrlf", "false"),
            (
                f"url.{remote_target.as_uri()}.insteadOf",
                f"https://x-access-token:{token}@github.com/{REPO_SLUG}.git",
            ),
        ]
        if hooks_dir is not None:
            cfg.append(("core.hooksPath", hooks_dir.as_posix()))
        git_cfg_env = {
            f"GIT_CONFIG_{kind}_{idx}": pair[pos]
            for idx, pair in enumerate(cfg)
            for pos, kind in enumerate(("KEY", "VALUE"))
        }
        shell_dir = str(Path(self.shell).resolve().parent)
        env = {
            **os.environ,
            "PATH": os.pathsep.join([str(self.bin_dir), shell_dir, os.environ.get("PATH", "")]),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUTF8": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GITHUB_WORKSPACE": self.workspace.as_posix(),
            "RUNNER_TEMP": runner_temp.as_posix(),
            "HEAD_SHA": head_sha,
            "GH_TOKEN": token,
            "RECEIPTS_TOKEN": token,
            "RECEIPTS_OUTCOME": receipts_outcome,
            "WHO": who,
            "GHLOG": self.ghlog.as_posix(),
            "GIT_CONFIG_COUNT": str(len(cfg)),
            **git_cfg_env,
        }
        return subprocess.run(
            [self.shell, script.as_posix()],
            cwd=self.head_dir,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def stage_run(self, who: str, commit: str, verdict: str, artifacts: str = "b" * 64) -> Path:
        rt = self.root / f"rt-{who}"
        (rt / "receipts").mkdir(parents=True)
        _write_receipt(rt / "receipts" / f"{commit[:20]}.json", commit, verdict, artifacts)
        (rt / "verdict.json").write_text(
            json.dumps({"verdict": verdict, "refusal": "" if verdict == "PASS" else "E_TEST_FAILED",
                        "artifacts_sha256": artifacts}),
            encoding="utf-8",
        )
        return rt


def test_workflow_post_step_gate_and_retry_count():
    steps = _load_publish_steps()
    rec_step = next(s for s in steps if str(s.get("name", "")).startswith("Write the derived receipt"))
    post_step = next(s for s in steps if str(s.get("name", "")).startswith("Post the release-verdict"))
    assert rec_step.get("id") == "receipts"
    assert "--attempts 10" in str(rec_step["run"])
    post_if = str(post_step.get("if", ""))
    assert "!cancelled()" in post_if
    assert "steps.live.outcome == 'success'" in post_if
    post_env = post_step.get("env") or {}
    assert post_env.get("GH_TOKEN") == "${{ steps.app.outputs.token }}"
    assert post_env.get("RECEIPTS_TOKEN") == "${{ github.token }}"
    assert post_env.get("RECEIPTS_OUTCOME") == "${{ steps.receipts.outcome }}"
    assert "--verify-no-fail" in str(post_step["run"])


def test_workflow_lone_green_run_ends_on_success(tmp_path):
    h = _WorkflowHarness(tmp_path)
    org = _bare(tmp_path)
    sha = "a" * 40
    rt = h.stage_run("green-run", sha, "PASS")
    r_proc = h.run_step(h.receipt_sh, who="green-run", runner_temp=rt, head_sha=sha, remote_target=org)
    assert r_proc.returncode == 0, r_proc.stderr
    p_proc = h.run_step(h.post_sh, who="green-run", runner_temp=rt, head_sha=sha, remote_target=org,
                        receipts_outcome="success")
    assert p_proc.returncode == 0, p_proc.stderr
    assert _stored_verdicts(org) == {f"{sha[:20]}.json": "PASS"}
    assert h.checks() == ["green-run success"]


def test_workflow_r6_finish_in_order_ends_on_failure(tmp_path):
    h = _WorkflowHarness(tmp_path)
    org = _bare(tmp_path)
    sha = "a" * 40
    rt_a = h.stage_run("green-run", sha, "PASS")
    rt_b = h.stage_run("failing-run", sha, "FAIL")
    assert h.run_step(h.receipt_sh, who="green-run", runner_temp=rt_a, head_sha=sha, remote_target=org).returncode == 0
    assert h.run_step(h.post_sh, who="green-run", runner_temp=rt_a, head_sha=sha, remote_target=org,
                      receipts_outcome="success").returncode == 0
    assert h.run_step(h.receipt_sh, who="failing-run", runner_temp=rt_b, head_sha=sha, remote_target=org).returncode == 0
    assert h.run_step(h.post_sh, who="failing-run", runner_temp=rt_b, head_sha=sha, remote_target=org,
                      receipts_outcome="success").returncode == 0
    assert _stored_verdicts(org) == {f"{sha[:20]}.json": "FAIL"}
    assert h.checks() == ["green-run success", "failing-run failure"]


def test_workflow_r7_late_green_post_re_reads_and_posts_failure(tmp_path):
    h = _WorkflowHarness(tmp_path)
    org = _bare(tmp_path)
    sha = "a" * 40
    rt_a = h.stage_run("green-run", sha, "PASS")
    rt_b = h.stage_run("failing-run", sha, "FAIL")
    assert h.run_step(h.receipt_sh, who="green-run", runner_temp=rt_a, head_sha=sha, remote_target=org).returncode == 0
    assert h.run_step(h.receipt_sh, who="failing-run", runner_temp=rt_b, head_sha=sha, remote_target=org).returncode == 0
    assert h.run_step(h.post_sh, who="failing-run", runner_temp=rt_b, head_sha=sha, remote_target=org,
                      receipts_outcome="success").returncode == 0
    p_a = h.run_step(h.post_sh, who="green-run", runner_temp=rt_a, head_sha=sha, remote_target=org,
                     receipts_outcome="success")
    assert p_a.returncode == 0, p_a.stderr
    assert _stored_verdicts(org) == {f"{sha[:20]}.json": "FAIL"}
    assert h.checks() == ["failing-run failure", "green-run success", "green-run failure"]


def test_workflow_r7_artifact_hash_fail_on_other_commit_posts_failure(tmp_path):
    h = _WorkflowHarness(tmp_path)
    org = _bare(tmp_path)
    sha_a = "a" * 40
    sha_b = "d" * 40
    shared_artifacts = "e" * 64
    rt_a = h.stage_run("green-run", sha_a, "PASS", shared_artifacts)
    rt_b = h.stage_run("failing-run", sha_b, "FAIL", shared_artifacts)
    assert h.run_step(h.receipt_sh, who="green-run", runner_temp=rt_a, head_sha=sha_a, remote_target=org).returncode == 0
    assert h.run_step(h.receipt_sh, who="failing-run", runner_temp=rt_b, head_sha=sha_b, remote_target=org).returncode == 0
    assert h.run_step(h.post_sh, who="failing-run", runner_temp=rt_b, head_sha=sha_b, remote_target=org,
                      receipts_outcome="success").returncode == 0
    p_a = h.run_step(h.post_sh, who="green-run", runner_temp=rt_a, head_sha=sha_a, remote_target=org,
                     receipts_outcome="success")
    assert p_a.returncode == 0, p_a.stderr
    assert h.checks() == ["failing-run failure", "green-run success", "green-run failure"]


def test_workflow_r8_unsaved_fail_still_posts_failure(tmp_path):
    h = _WorkflowHarness(tmp_path)
    org = _bare(tmp_path)
    missing = tmp_path / "gone.git"
    sha = "a" * 40
    rt_a = h.stage_run("green-run", sha, "PASS")
    rt_b = h.stage_run("failing-run", sha, "FAIL")
    assert h.run_step(h.receipt_sh, who="green-run", runner_temp=rt_a, head_sha=sha, remote_target=org).returncode == 0
    assert h.run_step(h.post_sh, who="green-run", runner_temp=rt_a, head_sha=sha, remote_target=org,
                      receipts_outcome="success").returncode == 0
    r_b = h.run_step(h.receipt_sh, who="failing-run", runner_temp=rt_b, head_sha=sha, remote_target=missing)
    assert r_b.returncode != 0
    p_b = h.run_step(h.post_sh, who="failing-run", runner_temp=rt_b, head_sha=sha, remote_target=missing,
                     receipts_outcome="failure")
    assert p_b.returncode == 0, p_b.stderr
    assert h.checks() == ["green-run success", "failing-run failure"]


def test_workflow_failed_reread_ends_on_failure_without_leaking_token(tmp_path):
    h = _WorkflowHarness(tmp_path)
    org = _bare(tmp_path)
    missing = tmp_path / "unreachable.git"
    sha = "a" * 40
    secret = "SECRET_REREAD_TOKEN_551234"
    rt_a = h.stage_run("green-run", sha, "PASS")
    r_a = h.run_step(h.receipt_sh, who="green-run", runner_temp=rt_a, head_sha=sha, remote_target=org, token=secret)
    assert r_a.returncode == 0, r_a.stderr
    p_a = h.run_step(h.post_sh, who="green-run", runner_temp=rt_a, head_sha=sha, remote_target=missing,
                     receipts_outcome="success", token=secret)
    assert p_a.returncode == 0, p_a.stderr
    assert h.checks() == ["green-run success", "green-run failure"]
    assert secret not in p_a.stdout and secret not in p_a.stderr


def test_workflow_survives_more_than_five_lost_races(tmp_path):
    h = _WorkflowHarness(tmp_path)
    org = _bare(tmp_path)
    sha = "a" * 40
    rt = h.stage_run("failing-run", sha, "FAIL")
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    counter = tmp_path / "pushes"
    git_cmd = f"git --git-dir='{org.as_posix()}' -c user.name=lab -c user.email=lab@example.invalid"
    hook = hooks / "pre-push"
    hook.write_text(
        "\n".join([
            "#!/bin/sh",
            "unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_PREFIX",
            f"echo x >> '{counter.as_posix()}'",
            f"[ $(wc -l < '{counter.as_posix()}') -le 6 ] || exit 0",
            f"t=$({git_cmd} rev-parse {REF})",
            f"{git_cmd} update-ref {REF} $({git_cmd} commit-tree -p $t -m other $t^{{tree}})",
            "",
        ]),
        encoding="utf-8",
        newline="\n",
    )
    hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    r_proc = h.run_step(h.receipt_sh, who="failing-run", runner_temp=rt, head_sha=sha, remote_target=org,
                        hooks_dir=hooks)
    assert r_proc.returncode == 0, r_proc.stderr
    p_proc = h.run_step(h.post_sh, who="failing-run", runner_temp=rt, head_sha=sha, remote_target=org,
                        receipts_outcome="success")
    assert p_proc.returncode == 0, p_proc.stderr
    assert len(counter.read_text(encoding="utf-8").splitlines()) == 7
    assert _stored_verdicts(org) == {f"{sha[:20]}.json": "FAIL"}
    assert h.checks() == ["failing-run failure"]


def test_push_retry_uses_growing_random_pause_up_to_ten_attempts(tmp_path):
    org = _bare(tmp_path)
    rec = tmp_path / "rec"
    rec.mkdir()
    sha = "a" * 40
    _write_receipt(rec / "fail.json", sha, "FAIL")

    def make_racer(target_org: Path, lost_races: int):
        state = {"count": 0}

        def racer():
            if state["count"] >= lost_races:
                return
            state["count"] += 1
            tip = subprocess.run(
                ["git", "--git-dir", str(target_org), "rev-parse", REF],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
            tree = f"{tip}^{{tree}}"
            new_commit = subprocess.run(
                ["git", "--git-dir", str(target_org), "-c", "user.name=r", "-c", "user.email=r@example.invalid",
                 "commit-tree", "-p", tip, "-m", f"race-{state['count']}", tree],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
            subprocess.run(["git", "--git-dir", str(target_org), "update-ref", REF, new_commit], check=True)

        return racer

    delays_9: list[float] = []
    draws = iter([0.6, 0.9, 0.55, 0.85, 0.7, 0.95, 0.65, 0.8, 0.75])

    def fake_uniform(low: float, high: float) -> float:
        frac = next(draws)
        return low + (high - low) * frac

    rc = receipts_push.push_with_retry(
        str(org),
        REF,
        rec,
        before_push=make_racer(org, 9),
        sleep=delays_9.append,
        uniform=fake_uniform,
    )
    assert rc == 0
    assert len(delays_9) == 9
    expected_caps = [min(5.0, 0.1 * (2 ** i)) for i in range(9)]
    for delay, cap in zip(delays_9, expected_caps, strict=True):
        assert cap / 2.0 <= delay <= cap
    assert delays_9[0] < delays_9[2] < delays_9[4] < delays_9[6]
    assert _stored_verdicts(org) == {f"{sha[:20]}.json": "FAIL"}

    org2 = _bare(tmp_path, "o2.git")
    delays_10: list[float] = []
    rc2 = receipts_push.push_with_retry(
        str(org2),
        REF,
        rec,
        before_push=make_racer(org2, 10),
        sleep=delays_10.append,
        uniform=lambda lo, hi: (lo + hi) / 2.0,
    )
    assert rc2 == 1
    assert len(delays_10) == 9
    assert _stored_verdicts(org2) == {}

    rec_pass = tmp_path / "rec-pass"
    rec_pass.mkdir()
    _write_receipt(rec_pass / "pass.json", sha, "PASS")
    delays_refused: list[float] = []
    assert receipts_push.push_with_retry(
        str(org),
        REF,
        rec_pass,
        sleep=delays_refused.append,
        uniform=lambda lo, hi: hi,
    ) == 1
    assert delays_refused == []


def test_build_statement_refuses_null_or_invalid_exit_code(tmp_path):
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    shutil.copytree(
        ROOT,
        repo / "tools" / "release-gate",
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"),
    )
    _git(repo, "init", "-q", "-b", "main")
    (repo / "tools" / "release-gate" / "config" / "release-gate.json").write_text(
        json.dumps({
            "version": 1,
            "repo": REPO_SLUG,
            "reusable_workflow": ".github/workflows/release-gate-reusable.yml",
            "signer_sha": SIGNER,
            "release_app_id": 4242,
            "policy_path": "tools/release-gate/policy.json",
            "protected_paths": ["tools/release-gate/**"],
            "receipts_ref": REF,
            "trusted_reviewers": ["eve"],
        }),
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")

    for tag, bad_checks in (
        ("null-exit", [{"id": "c1", "command": ["true"], "exit_code": None, "collected": 1, "names": []}]),
        ("bool-exit", [{"id": "c1", "command": ["true"], "exit_code": True, "collected": 1, "names": []}]),
        ("null-collected", [{"id": "c1", "command": ["true"], "exit_code": 0, "collected": None, "names": []}]),
    ):
        checks_path = tmp_path / f"{tag}.json"
        out_path = tmp_path / f"{tag}-out.json"
        checks_path.write_text(json.dumps(bad_checks), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "build_statement.py", "--repo", str(repo), "--base", base, "--head", base,
             "--pr", "13", "--run-id", "1", "--run-attempt", "1", "--checks", str(checks_path),
             "--signed", "signed", "--out", str(out_path)],
            cwd=repo / "tools" / "release-gate",
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert proc.returncode == CODES["E_MISSING_FIELD"].exit_code, proc.stderr
        assert "REFUSED: E_MISSING_FIELD" in proc.stderr
        assert "TypeError" not in proc.stderr
        assert not out_path.exists()
