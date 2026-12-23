"""Tests for the PR #13 fixes (findings 1-5), each failing on ad7a3977 and passing now.

A1/A2 the gate runs as a module; A4 the real certificate fields; A6 formal gated by policy;
C1 the isolated runner; C2/C3 the evidence must equal the policy; B2/B3 the live FAIL layout;
D3/D4/D5 approval is a real APPROVED review by a trusted person; and one end-to-end run of all four
jobs with the workflow's own commands.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent  # tools/release-gate
sys.path.insert(0, str(ROOT))

from gate import failhistory, receipt  # noqa: E402
from gate.errors import Refusal  # noqa: E402
from gate.gate import evaluate, render_caller, run_mapped  # noqa: E402
from gate.policy import load_config, load_policy  # noqa: E402

SIGNER = "a" * 40
APP = 4242


def _config(**over) -> object:
    base = {"version": 1, "repo": "existinge/evespstack",
            "reusable_workflow": ".github/workflows/release-gate-reusable.yml",
            "signer_sha": SIGNER, "release_app_id": APP, "policy_path": "tools/release-gate/policy.json",
            "protected_paths": [".github/**"], "receipts_ref": "refs/heads/verification-receipts",
            "trusted_reviewers": ["eve"]}
    base.update(over)
    return load_config(json.dumps(base))


def _policy(*, formal=True, command=None, expects=("test_gate",)) -> object:
    cmd = command or [sys.executable, "-P", "-c", "print('test_gate::x'); print('1 passed')"]
    text = json.dumps({"version": 1,
                       "checks": {"release-gate-tests": {"command": cmd, "expects": list(expects), "formal": formal}},
                       "map": {"tools/release-gate/**": ["release-gate-tests"]}})
    return load_policy(text, receipt.policy_blob_sha256(text))


def _statement(policy, **over) -> dict:
    cmd = policy.checks["release-gate-tests"].command
    base = {"schema": receipt.SCHEMA, "repo": "existinge/evespstack", "pr_number": 13,
            "head_sha": "1" * 40, "head_tree": "2" * 40, "base_sha": "3" * 40, "signer_sha": SIGNER,
            "runner_sha": "3" * 40, "policy_blob_sha256": policy.blob_sha256, "run_id": 7, "run_attempt": 1,
            "checks": [{"id": "release-gate-tests", "command": list(cmd), "exit_code": 0, "collected": 1,
                        "names": ["test_gate"], "artifact_sha256": ""}],
            "artifacts": {}, "formal": "VERIFIED", "release_verdict": "NOT_EVALUATED"}
    base.update(over)
    return base


def _verify(policy, statement, **over):
    kwargs = dict(config=_config(), policy=policy, expected_head="1" * 40, expected_tree="2" * 40,
                  expected_base="3" * 40, expected_runner="3" * 40, artifacts={},
                  required_checks={"release-gate-tests"})
    kwargs.update(over)
    receipt.verify_statement(statement, **kwargs)


# -- A1/A2: the gate runs as a module ----------------------------------------

def _gate_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    dest = repo / "tools" / "release-gate"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ROOT, dest)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.invalid"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, check=True)
    return repo


def test_a1_a2_gate_runs_as_a_module(tmp_path):
    repo = _gate_repo(tmp_path)
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    (repo / "tools" / "release-gate" / "x.py").write_text("# a change\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "add"], check=True)
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    # the workflow runs `python3 -m gate.gate`; as a bare path it raised ImportError (finding 1)
    proc = subprocess.run(
        [sys.executable, "-m", "gate.gate", "plan", "--repo", str(repo / "tools" / "release-gate"),
         "--base", base, "--head", head],
        cwd=repo / "tools" / "release-gate", capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "release-gate-tests" in proc.stdout


# -- A4: the real certificate fields -----------------------------------------

def test_a4_real_certificate_uri_is_read():
    cert = {"buildSignerURI": "https://github.com/existinge/evespstack/.github/workflows/release-gate-reusable.yml@refs/heads/main",
            "buildSignerDigest": SIGNER}
    receipt.verify_signer(cert, _config())  # must not raise


def test_a4_certificate_pull_ref_is_refused():
    cert = {"buildSignerURI": "https://github.com/existinge/evespstack/.github/workflows/release-gate-reusable.yml@refs/pull/13/merge",
            "buildSignerDigest": SIGNER}
    with pytest.raises(Refusal) as e:
        receipt.verify_signer(cert, _config())
    assert e.value.name == "E_SIGNER_BRANCH"


# -- A6: formal is gated by the policy ---------------------------------------

def test_a6_formal_not_run_is_refused_when_a_formal_check_is_mapped():
    policy = _policy(formal=True)
    with pytest.raises(Refusal) as e:
        receipt.decide(_statement(policy, formal="NOT_RUN"), _config(), policy)
    assert e.value.name == "E_FORMAL_ONLY"


def test_a6_formal_not_run_is_accepted_when_no_formal_check_is_mapped():
    policy = _policy(formal=False)
    assert receipt.decide(_statement(policy, formal="NOT_RUN"), _config(), policy) == "PASS"


def test_build_statement_does_not_hardcode_verified(tmp_path):
    # the sign job passes --formal; NOT_RUN must survive into the statement (finding 1)
    policy = _policy()
    checks = [{"id": "release-gate-tests", "command": list(policy.checks["release-gate-tests"].command),
               "exit_code": 0, "collected": 1, "names": ["test_gate"], "artifact_sha256": ""}]
    repo = _gate_repo(tmp_path)
    cfg = {"version": 1, "repo": "existinge/evespstack",
           "reusable_workflow": ".github/workflows/release-gate-reusable.yml", "signer_sha": SIGNER,
           "release_app_id": None, "policy_path": "tools/release-gate/policy.json",
           "protected_paths": [".github/**"], "receipts_ref": "refs/heads/verification-receipts",
           "trusted_reviewers": []}
    (repo / "tools" / "release-gate" / "config" / "release-gate.json").write_text(json.dumps(cfg), encoding="utf-8")
    (repo / "tools" / "release-gate" / "policy.json").write_text(json.dumps(
        {"version": 1, "checks": {"release-gate-tests": {"command": checks[0]["command"], "expects": ["test_gate"]}},
         "map": {"tools/release-gate/**": ["release-gate-tests"]}}), encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "cfg"], check=True)
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    (repo / "tools" / "release-gate" / "y.py").write_text("# c\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "y"], check=True)
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    (tmp_path / "checks.json").write_text(json.dumps(checks), encoding="utf-8")
    out = tmp_path / "statement.json"
    proc = subprocess.run(
        [sys.executable, "build_statement.py", "--repo", str(repo), "--base", base, "--head", head,
         "--pr", "13", "--run-id", "7", "--run-attempt", "1", "--checks", str(tmp_path / "checks.json"),
         "--formal", "not-run", "--out", str(out)],
        cwd=repo / "tools" / "release-gate", capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(out.read_text())["formal"] == "NOT_RUN"


# -- C1: the isolated runner -------------------------------------------------

def test_c1_policy_commands_use_isolated_mode():
    real = json.loads((ROOT / "policy.json").read_text(encoding="utf-8"))
    for name, spec in real["checks"].items():
        assert "-P" in spec["command"], f"{name} must run python3 -P (finding 2)"


def test_c1_isolated_mode_ignores_a_root_pytest_module(tmp_path):
    # a root pytest.py printing a fake pass; -P must not import it
    (tmp_path / "pytest.py").write_text("print('999 passed'); raise SystemExit(0)\n", encoding="utf-8")
    (tmp_path / "test_real.py").write_text("def test_real():\n    assert True\n", encoding="utf-8")
    fake = subprocess.run([sys.executable, "-m", "pytest", "-q", "test_real.py"], cwd=tmp_path,
                          capture_output=True, text=True)
    real = subprocess.run([sys.executable, "-P", "-m", "pytest", "-q", "test_real.py"], cwd=tmp_path,
                          capture_output=True, text=True)
    assert "999 passed" in (fake.stdout + fake.stderr), "control: the fake must win without -P"
    assert "1 passed" in (real.stdout + real.stderr) and "999" not in (real.stdout + real.stderr)


def test_c1_no_catch_all_in_the_real_policy():
    real = json.loads((ROOT / "policy.json").read_text(encoding="utf-8"))
    assert "**" not in real["map"], "a '**' catch-all would wave unknown paths through (finding 2)"


# -- C2/C3: evidence must equal the policy -----------------------------------

def test_c2_evidence_missing_a_required_check_is_refused():
    policy = _policy()
    statement = _statement(policy, checks=[{"id": "echo", "command": ["echo"], "exit_code": 0,
                                            "collected": 1, "names": ["x"], "artifact_sha256": ""}])
    with pytest.raises(Refusal) as e:
        _verify(policy, statement)
    assert e.value.name == "E_EVIDENCE_MISMATCH"


def test_c2_evidence_with_a_different_command_is_refused():
    policy = _policy()
    statement = _statement(policy, checks=[{"id": "release-gate-tests", "command": ["echo"], "exit_code": 0,
                                            "collected": 1, "names": ["test_gate"], "artifact_sha256": ""}])
    with pytest.raises(Refusal) as e:
        _verify(policy, statement)
    assert e.value.name == "E_EVIDENCE_MISMATCH"


def test_c2_expected_names_must_be_present():
    policy = _policy(expects=("test_other",))
    with pytest.raises(Refusal) as e:
        _verify(policy, _statement(policy))
    assert e.value.name == "E_EVIDENCE_MISMATCH"


def test_c3_wrong_pr_number_is_refused():
    policy = _policy()
    with pytest.raises(Refusal) as e:
        _verify(policy, _statement(policy, pr_number=12345), expected_pr=13)
    assert e.value.name == "E_RUN_MISMATCH"


def test_c3_wrong_run_attempt_is_refused():
    policy = _policy()
    with pytest.raises(Refusal) as e:
        _verify(policy, _statement(policy, run_attempt=2), expected_run_attempt=1)
    assert e.value.name == "E_RUN_MISMATCH"


# -- B2/B3: the live FAIL layout ---------------------------------------------

def _receipts_ref(repo: Path, files: dict[str, dict]) -> None:
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "--orphan", "verification-receipts"], check=True)
    for path, data in files.items():
        p = repo / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data), encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "receipt"], check=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "main"], check=True)


def test_b2_top_level_receipt_with_artifacts_sha256_is_seen(tmp_path):
    repo = _gate_repo(tmp_path)
    _receipts_ref(repo, {"a333.json": {"commit": "c" * 40, "artifacts_sha256": "d" * 64,
                                       "verdict": "FAIL", "method": "test"}})
    hit = failhistory.fail_for(str(repo), "refs/heads/verification-receipts", "c" * 40, "d" * 64)
    assert hit is not None and hit.verdict == "FAIL"


def test_b2_a_fail_buried_at_a_depth_is_seen(tmp_path):
    repo = _gate_repo(tmp_path)
    _receipts_ref(repo, {"deep/nested/c.json": {"commit": "c" * 40, "artifacts_sha256": "e" * 64,
                                                "verdict": "FAIL", "method": "test"}})
    assert failhistory.fail_for(str(repo), "refs/heads/verification-receipts", "c" * 40, "e" * 64) is not None


def test_b3_missing_receipts_ref_refuses(tmp_path):
    repo = _gate_repo(tmp_path)
    with pytest.raises(Refusal) as e:
        failhistory.history(str(repo), "refs/heads/verification-receipts")
    assert e.value.name == "E_RECEIPTS_MISSING"


# -- D3/D4/D5: independent approval ------------------------------------------

def test_d3_changes_requested_latest_is_refused():
    with pytest.raises(Refusal) as e:
        receipt.approval_is_independent({"login": "eve", "state": "CHANGES_REQUESTED", "type": "User",
                                         "sha": "1" * 40},
                                        pr_author="existinge", commit_authors=[], head_sha="1" * 40,
                                        trusted_reviewers=("eve",))
    assert e.value.name == "E_NOT_APPROVED"


def test_d4_bot_comment_is_refused():
    with pytest.raises(Refusal) as e:
        receipt.approval_is_independent({"login": "eveverifier[bot]", "state": "APPROVED", "type": "Bot",
                                         "sha": "1" * 40},
                                        pr_author="existinge", commit_authors=[], head_sha="1" * 40,
                                        trusted_reviewers=("eveverifier[bot]",))
    assert e.value.name == "E_NOT_APPROVED"


def test_d5_author_in_different_capitals_is_refused():
    with pytest.raises(Refusal) as e:
        receipt.approval_is_independent({"login": "ExistingE", "state": "APPROVED", "type": "User",
                                         "sha": "1" * 40},
                                        pr_author="existinge", commit_authors=[], head_sha="1" * 40,
                                        trusted_reviewers=("ExistingE",))
    assert e.value.name == "E_APPROVAL_SELF"


# -- the four jobs, end to end, with the workflow's own commands -------------

def test_all_four_jobs_produce_a_pass(tmp_path):
    repo = _gate_repo(tmp_path)
    checks_cmd = [sys.executable, "-P", "-c", "print('test_gate::x'); print('1 passed')"]
    cfg = {"version": 1, "repo": "existinge/evespstack",
           "reusable_workflow": ".github/workflows/release-gate-reusable.yml", "signer_sha": SIGNER,
           "release_app_id": APP, "policy_path": "tools/release-gate/policy.json",
           "protected_paths": [".github/**"], "receipts_ref": "refs/heads/verification-receipts",
           "trusted_reviewers": ["eve"]}
    pol = {"version": 1, "checks": {"release-gate-tests": {"command": checks_cmd, "expects": ["test_gate"],
                                                           "formal": True}},
           "map": {"tools/release-gate/**": ["release-gate-tests"]}}
    (repo / "tools" / "release-gate" / "config" / "release-gate.json").write_text(json.dumps(cfg), encoding="utf-8")
    (repo / "tools" / "release-gate" / "policy.json").write_text(json.dumps(pol), encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "cfg"], check=True)
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    (repo / "tools" / "release-gate" / "z.py").write_text("# change\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "z"], check=True)
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    work = repo / "tools" / "release-gate"
    # job plan (as the workflow runs it)
    plan = subprocess.run([sys.executable, "-m", "gate.gate", "plan", "--repo", str(repo),
                           "--base", base, "--head", head, "--out", str(tmp_path / "plan.json")],
                          cwd=work, capture_output=True, text=True)
    assert plan.returncode == 0, plan.stderr
    # job test
    test = subprocess.run([sys.executable, "-m", "gate.gate", "test", "--repo", str(repo),
                           "--base", base, "--head", head, "--out", str(tmp_path / "checks.json")],
                          cwd=work, capture_output=True, text=True)
    assert test.returncode == 0, test.stderr
    # job sign
    signed = subprocess.run([sys.executable, "build_statement.py", "--repo", str(repo), "--base", base,
                             "--head", head, "--pr", "13", "--run-id", "7", "--run-attempt", "1",
                             "--checks", str(tmp_path / "checks.json"), "--formal", "verified",
                             "--out", str(tmp_path / "statement.json")],
                            cwd=work, capture_output=True, text=True)
    assert signed.returncode == 0, signed.stderr
    # job publish: the real certificate shape, on main, at the pinned digest
    _receipts_ref(repo, {"readme.md": {"note": "no verdicts yet"}})
    cert = {"buildSignerURI": "https://github.com/existinge/evespstack/.github/workflows/release-gate-reusable.yml@refs/heads/main",
            "buildSignerDigest": SIGNER}
    verdict = evaluate(str(repo), base=base, head=head,
                       statement_text=(tmp_path / "statement.json").read_text(encoding="utf-8"),
                       cert=cert, artifacts={}, approval=None, commit_authors=[], pr_author="existinge",
                       check_run=None, expected_pr=13, expected_run_id=7, expected_run_attempt=1)
    assert verdict == "PASS"


# -- Riemann's pre-push items: the signer SHA and the caller pin --------------------------------

_BASE_CFG = {"version": 1, "repo": "existinge/evespstack",
             "reusable_workflow": ".github/workflows/release-gate-reusable.yml", "signer_sha": "a" * 40,
             "release_app_id": 4242, "policy_path": "tools/release-gate/policy.json",
             "protected_paths": [".github/**"], "receipts_ref": "refs/heads/verification-receipts",
             "trusted_reviewers": ["eve"]}
_MAIN_CERT = {"buildSignerURI": "https://github.com/existinge/evespstack/.github/workflows/release-gate-reusable.yml@refs/heads/main",
              "buildSignerDigest": "a" * 40}


def test_signer_sha_placeholder_or_short_is_refused():
    for bad in ("__SIGNER_SHA__", "abc", "a" * 39, "g" * 40):
        with pytest.raises(Refusal) as e:
            load_config(json.dumps({**_BASE_CFG, "signer_sha": bad}))
        assert e.value.name == "E_SIGNER_SHA", bad


def test_signer_sha_missing_is_refused_at_the_signer_pin():
    cfg = load_config(json.dumps({**_BASE_CFG, "signer_sha": ""}))
    with pytest.raises(Refusal) as e:
        receipt.verify_signer(_MAIN_CERT, cfg)
    assert e.value.name == "E_SIGNER_SHA"


def test_caller_pin_and_signer_sha_are_one_value():
    template = (ROOT / "caller.template.yml").read_text(encoding="utf-8")
    sha = "b" * 40
    rendered, cfg = render_caller(template, sha, json.dumps(dict(_BASE_CFG)))
    assert "release-gate-reusable.yml@" + sha in rendered
    assert cfg["signer_sha"] == sha
    with pytest.raises(Refusal) as e:
        render_caller(template, "__SIGNER_SHA__", json.dumps(dict(_BASE_CFG)))
    assert e.value.name == "E_SIGNER_SHA"


def test_caller_has_no_direct_pull_request_triggers():
    template = (ROOT / "caller.template.yml").read_text(encoding="utf-8")
    assert "pull_request_target:" in template
    assert "pull_request_review" not in template
    assert "pull_request:" not in template
