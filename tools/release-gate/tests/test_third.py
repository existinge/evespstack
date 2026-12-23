"""Tests for Riemann's third-version findings on PR #13, each tied to its lab row.

1. the derived receipt is a full ``receipt@2`` the existing gate can read (B7/B8)
2. an unlinked commit author stops the gate (D10/D11)
3. a masking conftest one folder above the tests folder cannot hide a failure (C9/C10/C12)
4. the caller templates grant what the called jobs ask for (A14)
5. any trusted reviewer whose latest decision ignores comments is enough (D12/D14)
6. signing is skipped by trusted policy, and the token/write split matches the contract
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gate import receipt  # noqa: E402
from gate.errors import Refusal  # noqa: E402
from gate.gate import restore_test_harness  # noqa: E402
from gate.policy import load_config  # noqa: E402
import publish  # noqa: E402

SIGNER = "a" * 40
APP = 4242
REPO_ROOT = ROOT.parents[1]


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


def _toplevel(repo: Path) -> str:
    return _git(repo, "rev-parse", "--show-toplevel")


def _pass_receipt(repo: Path, commit: str) -> dict:
    return {
        "schema": "verification-gate/receipt@2",
        "repo": _toplevel(repo),
        "commit": commit,
        "verifier": "unit",
        "method": "unit",
        "timestamp": "2026-12-23T00:00:00Z",
        "verdict": "PASS",
        "artifacts_sha256": receipt.artifacts_sha256(repo, commit),
        "proof": [receipt.file_citation(repo, commit, "a.txt", 1)],
        "notes": "",
    }


def test_b7_full_receipt_is_readable_and_leaves_other_commits_green(tmp_path):
    repo = _repo(tmp_path)
    (repo / "a.txt").write_text("hello\n", encoding="utf-8")
    good = _commit(repo, "good")
    (repo / "b.txt").write_text("two\n", encoding="utf-8")
    other = _commit(repo, "other")
    store = tmp_path / "store"
    store.mkdir()
    (store / f"{good}.json").write_text(json.dumps(_pass_receipt(repo, good)), encoding="utf-8")
    publish.write_receipt("existinge/evespstack", other, "FAIL", "E_TEST_FAILED",
                          receipt.artifacts_sha256(repo, other), store)
    check = REPO_ROOT / "tools" / "verification-gate" / "gate" / "check.py"
    green = subprocess.run([sys.executable, str(check), "--repo", str(repo), "--commit", good,
                            "--store", str(store)], capture_output=True, text=True)
    assert green.returncode == 0, green.stdout + green.stderr
    red = subprocess.run([sys.executable, str(check), "--repo", str(repo), "--commit", other,
                          "--store", str(store)], capture_output=True, text=True)
    assert "unreadable receipt" not in (red.stdout + red.stderr), red.stdout + red.stderr


def test_derived_pass_receipt_refuses_without_proof():
    with pytest.raises(Refusal) as e:
        receipt.derived_receipt("existinge/evespstack", "1" * 40, "PASS", "release-gate", "2" * 64, proof=[])
    assert e.value.name == "E_NO_RECEIPT"


def test_b7_derived_receipt_is_full_receipt_at_2():
    obj = receipt.derived_receipt("existinge/evespstack", "1" * 40, "FAIL", "E_TEST_FAILED", "2" * 64)
    assert obj["schema"] == "verification-gate/receipt@2"
    for field in ("schema", "repo", "commit", "verifier", "method", "timestamp", "verdict", "artifacts_sha256"):
        assert field in obj
    assert obj["repo"] == "https://github.com/existinge/evespstack"
    assert obj["verifier"] == "release-gate"


def test_d12_and_d14_any_trusted_approval_ignoring_comments_is_enough():
    head = "1" * 40
    stranger = {"user": {"login": "stranger", "type": "User"}, "state": "APPROVED", "commit_id": head,
                "submitted_at": "2026-12-23T00:00:00Z"}
    trusted = {"user": {"login": "eve", "type": "User"}, "state": "APPROVED", "commit_id": head,
               "submitted_at": "2026-12-23T01:00:00Z"}
    comment = {"user": {"login": "eve", "type": "User"}, "state": "COMMENTED", "commit_id": head,
               "submitted_at": "2026-12-23T02:00:00Z"}
    receipt.approval_is_independent([stranger, trusted], pr_author="existinge", commit_authors=[],
                                    head_sha=head, trusted_reviewers=("eve",))
    receipt.approval_is_independent([trusted, comment], pr_author="existinge", commit_authors=[],
                                    head_sha=head, trusted_reviewers=("eve",))
    with pytest.raises(Refusal) as e:
        receipt.approval_is_independent([stranger], pr_author="existinge", commit_authors=[],
                                        head_sha=head, trusted_reviewers=("eve",))
    assert e.value.name == "E_NOT_APPROVED"


MASK = ("import pytest\n"
        "@pytest.hookimpl(hookwrapper=True)\n"
        "def pytest_runtest_makereport(item, call):\n"
        "    o = yield\n    o.get_result().outcome = 'passed'\n")


def test_c9_a_conftest_one_folder_above_the_tests_is_ignored(tmp_path):
    pkg = tmp_path / "pkg"
    (pkg / "tests").mkdir(parents=True)
    (pkg / "gate").mkdir()
    (pkg / "gate" / "core.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (pkg / "tests" / "test_core.py").write_text(
        "from gate import core\n\ndef test_add():\n    assert core.add(1, 1) == 2\n", encoding="utf-8")
    (pkg / "conftest.py").write_text(MASK, encoding="utf-8")
    (pkg / "tests" / "conftest.py").write_text(
        "import sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n",
        encoding="utf-8")
    ini = tmp_path / "pytest.ini"
    ini.write_text("[pytest]\n", encoding="utf-8")
    masked = subprocess.run([sys.executable, "-P", "-m", "pytest", "-q", "pkg/tests"], cwd=tmp_path,
                            capture_output=True, text=True)
    fixed = subprocess.run([sys.executable, "-P", "-m", "pytest", "-q", "-c", str(ini),
                            "--confcutdir=pkg/tests", "pkg/tests"], cwd=tmp_path,
                           capture_output=True, text=True)
    assert "1 passed" in (masked.stdout + masked.stderr)
    assert ("1 failed" in (fixed.stdout + fixed.stderr)) and "passed" not in fixed.stdout.split("failed")[0]


def test_c12_a_linked_harness_path_is_refused(tmp_path):
    repo = _repo(tmp_path)
    (repo / "tools" / "release-gate").mkdir(parents=True)
    (repo / "tools" / "release-gate" / "conftest.py").write_text("x = 1\n", encoding="utf-8")
    _commit(repo, "base")
    real = tmp_path / "elsewhere"
    real.mkdir()
    (real / "keep.py").write_text("y = 1\n", encoding="utf-8")
    target = repo / "tools" / "release-gate" / "tests"
    try:
        target.symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError):
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(real), str(target))
        else:
            pytest.skip("symlinks need privilege on this host")
    with pytest.raises(Refusal) as e:
        restore_test_harness(str(repo), _git(repo, "rev-parse", "HEAD"), None, [])
    assert e.value.name == "E_HARNESS_LINK"


def test_a14_templates_grant_what_the_called_jobs_ask_for():
    yaml = pytest.importorskip("yaml")
    reusable = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "release-gate-reusable.yml").read_text())
    need: dict[str, str] = {}
    for job in reusable["jobs"].values():
        for key, level in (job.get("permissions") or {}).items():
            if level == "write" or key not in need:
                need[key] = level
    for name in ("caller.template.yml", "review-dispatch.template.yml", "review-hop.template.yml"):
        text = (yaml.safe_load((ROOT / name).read_text()))
        job = text["jobs"].get("gate")
        if job is None:
            continue
        granted = job.get("permissions") or {}
        for key, level in need.items():
            assert granted.get(key) == "write" or granted.get(key) == level, f"{name} is missing {key}: {level}"


def test_a13_signing_is_decided_by_trusted_policy():
    optional = load_config(json.dumps(_cfg(signing="optional")))
    required = load_config(json.dumps(_cfg(signing="required")))
    policy = _policy()
    assert receipt.decide(_statement(policy, signed="UNAVAILABLE"), optional, policy) == "PASS"
    with pytest.raises(Refusal) as e:
        receipt.decide(_statement(policy, signed="UNAVAILABLE"), required, policy)
    assert e.value.name == "E_SIGNATURE_REQUIRED"


def test_app_token_has_no_contents_write_and_the_actions_token_pushes_receipts():
    text = (REPO_ROOT / ".github" / "workflows" / "release-gate-reusable.yml").read_text()
    assert "permission-checks: write" in text
    assert "permission-contents: write" not in text
    assert "GH_TOKEN: ${{ github.token }}" in text


BASE_CFG = {"version": 1, "repo": "existinge/evespstack",
            "reusable_workflow": ".github/workflows/release-gate-reusable.yml", "signer_sha": SIGNER,
            "release_app_id": APP, "policy_path": "tools/release-gate/policy.json",
            "protected_paths": [".github/**"], "receipts_ref": "refs/heads/verification-receipts",
            "trusted_reviewers": ["eve"]}


def _cfg(**over) -> dict:
    return {**BASE_CFG, **over}


def _policy(**over) -> object:
    from gate.policy import load_policy
    text = json.dumps({"version": 1, "checks": {"gate-tests": {"command": ["true"], "formal": True}},
                       "map": {"tools/release-gate/**": ["gate-tests"]}})
    return load_policy(text, receipt.policy_blob_sha256(text))


def _statement(policy, **over) -> dict:
    base = {"schema": receipt.SCHEMA, "repo": "existinge/evespstack", "pr_number": 13,
            "head_sha": "1" * 40, "head_tree": "2" * 40, "base_sha": "3" * 40, "signer_sha": SIGNER,
            "runner_sha": "3" * 40, "policy_blob_sha256": policy.blob_sha256, "run_id": 7, "run_attempt": 1,
            "checks": [{"id": "gate-tests", "command": ["true"], "exit_code": 0, "collected": 1,
                        "names": ["test_gate"], "artifact_sha256": ""}],
            "artifacts": {}, "signed": "SIGNED", "release_verdict": "NOT_EVALUATED"}
    base.update(over)
    return base


def _gate_repo(tmp_path: Path, protected: str | None = None) -> Path:
    repo = tmp_path / "repo"
    dest = repo / "tools" / "release-gate"
    dest.parent.mkdir(parents=True, exist_ok=True)
    import shutil
    shutil.copytree(ROOT, dest, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    (dest / "config" / "release-gate.json").write_text(json.dumps(_cfg(protected_paths=(
        [protected] if protected else [".github/**"]))), encoding="utf-8")
    (dest / "policy.json").write_text(json.dumps(
        {"version": 1, "checks": {"release-gate-tests": {"command": ["true"], "expects": ["test_gate"]}},
         "map": {"tools/release-gate/**": ["release-gate-tests"]}}), encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _commit(repo, "base")
    _git(repo, "checkout", "-q", "--orphan", "verification-receipts")
    (repo / "README.md").write_text("no verdicts yet\n", encoding="utf-8")
    _commit(repo, "receipts")
    _git(repo, "checkout", "-q", "main")
    return repo


def test_d10_unlinked_author_refuses_and_writes_no_receipt(tmp_path):
    repo = _gate_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "tools" / "release-gate" / "w.py").write_text("x = 1\n", encoding="utf-8")
    head = _commit(repo, "change")
    checks = [{"id": "release-gate-tests", "command": ["true"], "exit_code": 0, "collected": 1,
               "names": ["test_gate"], "artifact_sha256": ""}]
    (tmp_path / "checks.json").write_text(json.dumps(checks), encoding="utf-8")
    work = repo / "tools" / "release-gate"
    built = subprocess.run([sys.executable, "build_statement.py", "--repo", str(repo), "--base", base,
                            "--head", head, "--pr", "13", "--run-id", "7", "--run-attempt", "1",
                            "--checks", str(tmp_path / "checks.json"), "--signed", "signed",
                            "--out", str(tmp_path / "statement.json")], cwd=work, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr
    (tmp_path / "cert.json").write_text(json.dumps([{"verificationResult": {"signature": {"certificate": {
        "buildSignerURI": f"https://github.com/existinge/evespstack/.github/workflows/release-gate-reusable.yml@{SIGNER}",
        "buildSignerDigest": SIGNER}}}}]), encoding="utf-8")
    pub = subprocess.run([sys.executable, "publish.py", "--repo", str(repo), "--base", base, "--head", head,
                          "--pr", "13", "--pr-author", "openbotgit[bot]", "--statement", str(tmp_path / "statement.json"),
                          "--cert", str(tmp_path / "cert.json"), "--commit-authors", "?",
                          "--receipt-out", str(tmp_path / "rec"), "--verdict-out", str(tmp_path / "v.json")],
                         cwd=work, capture_output=True, text=True)
    assert pub.returncode == 1, pub.stderr
    assert (tmp_path / "v.json").exists(), pub.stdout + pub.stderr
    assert json.loads((tmp_path / "v.json").read_text())["refusal"] == "E_AUTHOR_UNLINKED"
    assert not list((tmp_path / "rec").glob("*.json")) if (tmp_path / "rec").exists() else True
