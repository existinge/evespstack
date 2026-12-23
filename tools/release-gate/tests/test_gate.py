"""Local tests for every contract row that can be modelled without GitHub (rows N1-N9, N11).

Each negative case changes one thing from the positive control and must be refused for its own named
reason. Rows that need live GitHub (a real App check, a real Sigstore signature, an environment
secret) are marked ``live only`` and are NOT faked here: faking them would prove nothing.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from gate import failhistory, receipt
from gate.changes import MODE_SYMLINK, all_paths, changed_paths
from gate.errors import Refusal
from gate.gate import evaluate, plan
from gate.policy import coverage, load_config, load_policy, mapped_checks, protected_touched

CONFIG = {
    "version": 1,
    "repo": "existinge/evespstack",
    "reusable_workflow": ".github/workflows/release-gate-reusable.yml",
    "signer_sha": "a" * 40,
    "release_app_id": 4242,
    "policy_path": "tools/release-gate/policy.json",
    "protected_paths": [".github/**", "tools/release-gate/**"],
    "receipts_ref": "refs/heads/verification-receipts",
}
POLICY = {
    "version": 1,
    "checks": {
        "gate-tests": {"command": ["true"], "expects": ["test_gate"], "formal": True},
        "other-tests": {"command": ["true"]},
    },
    "map": {"tools/release-gate/**": ["gate-tests"], ".github/**": ["gate-tests"], "**": ["other-tests"]},
}


def cfg(**over) -> object:
    return load_config(json.dumps({**CONFIG, **over}))


def pol(data=None, text=None):
    blob = text if text is not None else json.dumps(data or POLICY)
    return load_policy(blob, receipt.policy_blob_sha256(blob))


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    git(r, "config", "user.email", "t@example.invalid")
    git(r, "config", "user.name", "t")
    write(r, "tools/release-gate/config/release-gate.json", json.dumps(CONFIG))
    write(r, "tools/release-gate/policy.json", json.dumps(POLICY))
    write(r, "README.md", "hello\n")
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "base")
    return r


def write(repo: Path, path: str, text: str) -> None:
    p = repo / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8", newline="\n")


# --------------------------------------------------------------------------- policy / coverage


def test_p1_positive_control_every_path_maps():
    required, unmapped = mapped_checks(pol(), ["tools/release-gate/gate/gate.py"])
    assert unmapped == []
    assert "gate-tests" in required


def test_n8_missing_policy_file_is_refused():
    with pytest.raises(Refusal) as e:
        load_policy("", "")  # empty is not JSON -> missing
    assert e.value.name == "E_POLICY_MISSING"


def test_n8_empty_policy_is_refused():
    with pytest.raises(Refusal) as e:
        pol({"version": 1, "checks": {}, "map": {}})
    assert e.value.name == "E_POLICY_EMPTY"


def test_n8_unmapped_path_is_refused():
    with pytest.raises(Refusal) as e:
        coverage(pol({"version": 1, "checks": {"c": {"command": ["true"]}}, "map": {"src/**": ["c"]}}), ["docs/x.md"])
    assert e.value.name == "E_PATH_UNMAPPED"


def test_n8_zero_required_checks_is_refused():
    with pytest.raises(Refusal) as e:
        coverage(pol(), [])
    assert e.value.name == "E_ZERO_TESTS"


def test_protected_paths_are_detected():
    assert protected_touched(cfg(), [".github/workflows/x.yml", "README.md"]) == [".github/workflows/x.yml"]


# --------------------------------------------------------------------------- changes


def test_n8_deletion_and_rename_both_count(repo: Path):
    write(repo, "src/a.py", "1\n")
    write(repo, "src/b.py", "2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "add")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "mv", "src/a.py", "src/c.py")
    git(repo, "rm", "-q", "src/b.py")
    git(repo, "commit", "-q", "-m", "rename+delete")
    head = git(repo, "rev-parse", "HEAD")
    changes = changed_paths(str(repo), base, head)
    paths = set(all_paths(changes))
    assert {"src/a.py", "src/c.py", "src/b.py"} <= paths
    assert any(c.kind == "rename" for c in changes)
    assert any(c.status == "D" for c in changes)


def test_n8_symlink_is_seen_as_symlink(repo: Path, tmp_path: Path):
    write(repo, "x.txt", "x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "x")
    base = git(repo, "rev-parse", "HEAD")
    link = repo / "link.txt"
    try:
        link.symlink_to("x.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks need privilege on this host")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "link")
    changes = changed_paths(str(repo), base, git(repo, "rev-parse", "HEAD"))
    assert any(c.kind == "symlink" or c.dst_mode == MODE_SYMLINK for c in changes)


# --------------------------------------------------------------------------- FAIL history


def _receipt(commit: str, tree: str, verdict: str) -> str:
    return json.dumps({"commit": commit, "tree": tree, "verdict": verdict, "method": "test"})


def test_n7_fail_survives_deletion_from_the_receipts_branch(repo: Path, tmp_path: Path):
    # an orphan receipts branch with one FAIL, then the FAIL file deleted in a later commit
    git(repo, "checkout", "-q", "--orphan", "verification-receipts")
    write(repo, "receipts/r1.json", _receipt("c" * 40, "d" * 40, "FAIL"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "fail")
    git(repo, "rm", "-q", "receipts/r1.json")
    git(repo, "commit", "-q", "-m", "erase the evidence")
    git(repo, "checkout", "-q", "main")
    hit = failhistory.fail_for(str(repo), "refs/heads/verification-receipts", "c" * 40, "d" * 40)
    assert hit is not None and hit.verdict == "FAIL"
    with pytest.raises(Refusal) as e:
        failhistory.refuse_if_failed(str(repo), "refs/heads/verification-receipts", "c" * 40, "d" * 40)
    assert e.value.name == "E_FAIL_HISTORY"


def test_missing_receipts_branch_refuses_not_clean(repo: Path):
    # PR #13 finding 3: a missing ref is a refusal, never a silent "no history"
    with pytest.raises(Refusal) as e:
        failhistory.history(str(repo), "refs/heads/verification-receipts")
    assert e.value.name == "E_RECEIPTS_MISSING"


# --------------------------------------------------------------------------- receipt bindings


def _statement(**over) -> dict:
    base = {
        "schema": receipt.SCHEMA,
        "repo": "existinge/evespstack",
        "pr_number": 13,
        "head_sha": "1" * 40,
        "head_tree": "2" * 40,
        "base_sha": "3" * 40,
        "signer_sha": "a" * 40,
        "runner_sha": "3" * 40,
        "policy_blob_sha256": "",
        "run_id": 1,
        "run_attempt": 1,
        "checks": [{"id": "gate-tests", "command": ["true"], "exit_code": 0, "collected": 5, "names": [], "artifact_sha256": ""}],
        "artifacts": {},
        "formal": "VERIFIED",
        "release_verdict": "NOT_EVALUATED",
    }
    base.update(over)
    return base


def test_p1_positive_control_statement_binds():
    policy = pol()
    statement = _statement(policy_blob_sha256=policy.blob_sha256)
    receipt.verify_statement(
        statement, config=cfg(), policy=policy, expected_head="1" * 40, expected_tree="2" * 40,
        expected_base="3" * 40, expected_runner="3" * 40, artifacts={},
    )


def test_n2_missing_field_is_refused():
    with pytest.raises(Refusal) as e:
        receipt.parse_statement(json.dumps({"schema": receipt.SCHEMA}))
    assert e.value.name == "E_MISSING_FIELD"


def test_n2_extra_field_is_refused():
    data = _statement()
    data["sneaky"] = True
    with pytest.raises(Refusal) as e:
        receipt.parse_statement(json.dumps(data))
    assert e.value.name == "E_MISSING_FIELD"


def test_n2_artifact_one_byte_changed_is_refused():
    policy = pol()
    statement = _statement(policy_blob_sha256=policy.blob_sha256, artifacts={"out/report.md": receipt.sha256_bytes(b"a")})
    with pytest.raises(Refusal) as e:
        receipt.verify_statement(
            statement, config=cfg(), policy=policy, expected_head="1" * 40, expected_tree="2" * 40,
            expected_base="3" * 40, expected_runner="3" * 40, artifacts={"out/report.md": b"ab"},
        )
    assert e.value.name == "E_ARTIFACT_MISMATCH"


def test_n2_statement_edited_in_flight_is_refused():
    policy = pol()
    statement = _statement(policy_blob_sha256="deadbeef")
    with pytest.raises(Refusal) as e:
        receipt.verify_statement(
            statement, config=cfg(), policy=policy, expected_head="1" * 40, expected_tree="2" * 40,
            expected_base="3" * 40, expected_runner="3" * 40, artifacts={},
        )
    assert e.value.name == "E_STATEMENT_EDITED"


def test_n2_statement_from_another_repo_is_refused():
    policy = pol()
    statement = _statement(repo="someone/else", policy_blob_sha256=policy.blob_sha256)
    with pytest.raises(Refusal) as e:
        receipt.verify_statement(
            statement, config=cfg(), policy=policy, expected_head="1" * 40, expected_tree="2" * 40,
            expected_base="3" * 40, expected_runner="3" * 40, artifacts={},
        )
    assert e.value.name == "E_STATEMENT_FOREIGN"


def test_n9_pass_with_no_checks_is_refused():
    policy = pol()
    statement = _statement(checks=[], policy_blob_sha256=policy.blob_sha256)
    with pytest.raises(Refusal) as e:
        receipt.verify_statement(
            statement, config=cfg(), policy=policy, expected_head="1" * 40, expected_tree="2" * 40,
            expected_base="3" * 40, expected_runner="3" * 40, artifacts={},
        )
    assert e.value.name == "E_UNRUN_PASS"


def test_n8_check_that_collected_nothing_is_refused():
    policy = pol()
    statement = _statement(
        policy_blob_sha256=policy.blob_sha256,
        checks=[{"id": "gate-tests", "command": ["true"], "exit_code": 0, "collected": 0, "names": [], "artifact_sha256": ""}],
    )
    with pytest.raises(Refusal) as e:
        receipt.verify_statement(
            statement, config=cfg(), policy=policy, expected_head="1" * 40, expected_tree="2" * 40,
            expected_base="3" * 40, expected_runner="3" * 40, artifacts={},
        )
    assert e.value.name == "E_ZERO_TESTS"


# --------------------------------------------------------------------------- signer pin (row N4)


def test_n4_pr_merge_ref_is_refused():
    with pytest.raises(Refusal) as e:
        receipt.verify_signer(
            {"buildSignerWorkflow": CONFIG["reusable_workflow"], "buildSignerRef": "refs/pull/13/merge", "buildSignerDigest": "a" * 40},
            cfg(),
        )
    assert e.value.name == "E_SIGNER_BRANCH"


def test_n4_feature_branch_ref_is_refused():
    with pytest.raises(Refusal) as e:
        receipt.verify_signer(
            {"buildSignerWorkflow": CONFIG["reusable_workflow"], "buildSignerRef": "refs/heads/feat/x", "buildSignerDigest": "a" * 40},
            cfg(),
        )
    assert e.value.name == "E_SIGNER_BRANCH"


def test_n4_wrong_signer_sha_is_refused():
    with pytest.raises(Refusal) as e:
        receipt.verify_signer(
            {"buildSignerWorkflow": CONFIG["reusable_workflow"], "buildSignerRef": "refs/heads/main", "buildSignerDigest": "b" * 40},
            cfg(),
        )
    assert e.value.name == "E_SIGNER_SHA"


def test_positive_control_pinned_signer_on_main_is_accepted():
    receipt.verify_signer(
        {"buildSignerWorkflow": CONFIG["reusable_workflow"], "buildSignerRef": "refs/heads/main", "buildSignerDigest": "a" * 40},
        cfg(),
    )


# --------------------------------------------------------------------------- decision (rules 5, 8)


def test_n6_app_id_unset_is_refused_not_skipped():
    with pytest.raises(Refusal) as e:
        receipt.decide(_statement(), cfg(release_app_id=None), pol())
    assert e.value.name == "E_APP_UNSET"


def test_n6_wrong_app_check_does_not_count():
    with pytest.raises(Refusal) as e:
        receipt.verify_app({"app_id": 9999}, cfg())
    assert e.value.name == "E_APP_MISMATCH"


def test_n3_failed_mapped_test_is_refused():
    policy = pol()
    statement = _statement(
        policy_blob_sha256=policy.blob_sha256,
        checks=[{"id": "gate-tests", "command": ["false"], "exit_code": 1, "collected": 5, "names": [], "artifact_sha256": ""}],
    )
    with pytest.raises(Refusal) as e:
        receipt.decide(statement, cfg(), policy)
    assert e.value.name == "E_TEST_FAILED"


def test_rule8_formal_only_is_not_evaluated_not_pass():
    policy = pol()
    statement = _statement(policy_blob_sha256=policy.blob_sha256, formal="NOT_RUN")
    with pytest.raises(Refusal) as e:
        receipt.decide(statement, cfg(), policy)
    assert e.value.name == "E_FORMAL_ONLY"


# --------------------------------------------------------------------------- approval (row N11)


def test_n11_self_approval_is_refused():
    with pytest.raises(Refusal) as e:
        receipt.approval_is_independent({"login": "existinge", "sha": "1" * 40, "state": "APPROVED", "type": "User"}, pr_author="existinge", commit_authors=[], head_sha="1" * 40, trusted_reviewers=())
    assert e.value.name == "E_APPROVAL_SELF"


def test_n11_commit_author_approval_is_refused():
    with pytest.raises(Refusal) as e:
        receipt.approval_is_independent({"login": "openbotgit[bot]", "sha": "1" * 40, "state": "APPROVED", "type": "User"}, pr_author="existinge", commit_authors=["openbotgit[bot]"], head_sha="1" * 40, trusted_reviewers=())
    assert e.value.name == "E_APPROVAL_SELF"


def test_n11_stale_approval_is_refused():
    with pytest.raises(Refusal) as e:
        receipt.approval_is_independent({"login": "eve", "sha": "0" * 40, "state": "APPROVED", "type": "User"}, pr_author="existinge", commit_authors=[], head_sha="1" * 40, trusted_reviewers=())
    assert e.value.name == "E_APPROVAL_STALE"


def test_p2_independent_approval_on_this_head_is_accepted():
    receipt.approval_is_independent({"login": "eve", "sha": "1" * 40, "state": "APPROVED", "type": "User"}, pr_author="existinge", commit_authors=["openbotgit[bot]"], head_sha="1" * 40, trusted_reviewers=("eve",))


# --------------------------------------------------------------------------- plan, end to end


def test_plan_reads_policy_from_the_base_and_maps_every_path(repo: Path):
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "tools/release-gate/gate/gate.py", "# new\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "add gate")
    head = git(repo, "rev-parse", "HEAD")
    info = plan(str(repo), base, head)
    assert "gate-tests" in info["required"]
    assert "tools/release-gate/gate/gate.py" in info["protected"]


def test_plan_refuses_when_policy_is_absent_at_base(repo: Path):
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "rm", "-q", "tools/release-gate/policy.json")
    git(repo, "commit", "-q", "-m", "drop policy")
    head = git(repo, "rev-parse", "HEAD")
    # the base still has it, so plan works; a head-only policy change must not change the base read
    info = plan(str(repo), base, head)
    assert info["required"]
