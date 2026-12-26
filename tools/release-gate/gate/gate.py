"""The four jobs, as functions: plan, test, sign, publish.

The workflow YAML is a thin shell around this module, so the rules can be tested without GitHub. Each
function is fail-closed: it raises Refusal (a named code, never a silent pass).

  plan    - read config and policy from the TRUSTED base; map every changed path; name protected paths
  run     - run exactly the mapped commands (isolated: ``python3 -P``); record exit code and count
  sign    - build the statement from the run; never seen by the head
  publish - re-verify everything and decide

PR #13 finding 1: run the package as a module (``python3 -m gate.gate``), not a bare path, so the
relative imports resolve. PR #13 finding 2: the mapped commands use ``python3 -P`` and a base-restored
harness, and the policy has no ``**`` catch-all.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import failhistory, receipt
from .changes import all_paths, changed_paths
from .errors import EXIT_OK, Refusal
from .policy import Config, Policy, coverage, load_config, load_policy, protected_touched

_PYTEST_COLLECTED = re.compile(r"(\d+)\s+passed")

HARNESS_PATHS = (
    "tools/release-gate/tests",
    "tools/release-gate/conftest.py",
    "tools/release-gate/pytest.ini",
    "pytest.ini",
    "tox.ini",
    "setup.cfg",
    "pyproject.toml",
)


def _is_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    checker = getattr(path, "is_junction", None)
    return bool(checker and checker())


def head_symlinks(repo: str, head: str) -> list[str]:
    """Every mode 120000 (symlink) entry in the head tree, so a PR cannot replace code with a link."""
    proc = subprocess.run(["git", "-C", repo, "ls-tree", "-r", "-z", "--full-tree", head], capture_output=True)
    if proc.returncode != 0:
        raise Refusal("E_NO_RECEIPT", f"cannot read the tree of {head[:12]}")
    out: list[str] = []
    for entry in proc.stdout.split(b"\x00"):
        if not entry:
            continue
        meta, _, path = entry.partition(b"\t")
        if meta.startswith(b"120000 ") and path:
            out.append(path.decode("utf-8", "replace"))
    return out


def _literal_prefix(glob: str) -> str:
    return glob.split("*", 1)[0].rstrip("/")


def refuse_mapped_symlinks(repo: str, head: str, policy: Policy) -> None:
    """Refuse a head symlink at, above or inside any mapped path (finding C14).

    A PR can replace a tested code folder with a symlink into the runner's trusted checkout, so the
    tests would pass on the trusted copy. Checking only the harness paths misses it.
    """
    symlinks = head_symlinks(repo, head)
    if not symlinks:
        return
    prefixes = {p for p in (_literal_prefix(g) for g, _ in policy.mapping) if p}
    for link in symlinks:
        for pref in prefixes:
            if link == pref or link.startswith(pref + "/") or pref.startswith(link + "/"):
                raise Refusal("E_HARNESS_LINK", f"{link} is a symlink that touches the mapped path {pref}")


def read_base_file(repo: str, base: str, path: str) -> str:
    proc = subprocess.run(["git", "-C", repo, "show", f"{base}:{path}"], capture_output=True)
    if proc.returncode != 0:
        raise Refusal("E_POLICY_MISSING", f"{path} is absent at {base[:12]}")
    return proc.stdout.decode("utf-8", "replace")


def load_trusted(repo: str, base: str) -> tuple[Config, Policy]:
    """Config and policy, both from the trusted base revision, never the head (rule 1, rule 3)."""
    config = load_config(read_base_file(repo, base, "tools/release-gate/config/release-gate.json"))
    policy_text = read_base_file(repo, base, config.policy_path)
    policy = load_policy(policy_text, receipt.policy_blob_sha256(policy_text))
    return config, policy


def render_caller(template_text: str, signer_sha: str, config_text: str) -> tuple[str, dict]:
    """Render the caller for the FOLLOW-UP pull request: one on-main commit is both the `uses:` pin and
    `signer_sha`. A missing, placeholder or non-40-hex SHA is refused here, before a caller is written.

    Riemann (finding 3): PR #13 ships the reusable workflow and the tools with NO active caller; a
    follow-up PR adds the caller, so the pin never depends on the merge button (rebase and squash both
    rewrite the pinned commit, so only "merge commit" would preserve a single-PR pin).
    """
    if not re.fullmatch(r"[0-9a-fA-F]{40}", signer_sha or ""):
        raise Refusal("E_SIGNER_SHA", f"{signer_sha!r} is not a full 40-character commit")
    rendered = template_text.replace("__SIGNER_SHA__", signer_sha)
    config = json.loads(config_text)
    config["signer_sha"] = signer_sha
    return rendered, config


def harness_paths(policy: Policy | None, check_ids: list[str] | None) -> list[str]:
    """Every path a mapped check reads its tests or pytest config from, plus the known config files."""
    paths = set(HARNESS_PATHS)
    if policy is not None:
        for cid in check_ids or ():
            for arg in policy.checks[cid].command:
                if arg.startswith("tools/") and "/" in arg:
                    paths.add(arg.rstrip("/"))
    return sorted(paths)


def restore_test_harness(
    repo: str, base: str, policy: Policy | None = None, check_ids: list[str] | None = None,
    workdir: str | None = None,
) -> list[str]:
    """Delete then restore the base's test harness onto the head working tree before the test job runs.

    A PR could rewrite its own tests to pass; a nested conftest that relabels failures as passes is the
    real attack (finding 4). So the head's copy of every harness path is DELETED first, removing files
    the PR added, then the base's copy is restored. Returns the paths actually restored.
    """
    target = Path(workdir or repo)
    paths = harness_paths(policy, check_ids)
    for rel in paths:
        p = target / rel
        if _is_link(p):
            raise Refusal("E_HARNESS_LINK", f"{rel} is a link; refusing to restore a harness through it")
    for rel in paths:
        p = target / rel
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        elif p.exists():
            p.unlink()
    restored: list[str] = []
    for rel in paths:
        kind = subprocess.run(["git", "-C", repo, "cat-file", "-t", f"{base}:{rel}"], capture_output=True)
        if kind.returncode != 0:
            continue
        if kind.stdout.decode().strip() == "blob":
            blob = subprocess.run(["git", "-C", repo, "show", f"{base}:{rel}"], capture_output=True)
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(blob.stdout)
            restored.append(rel)
        else:
            ls = subprocess.run(["git", "-C", repo, "ls-tree", "-r", "-z", "--name-only", f"{base}:{rel}"],
                                capture_output=True)
            for sub in ls.stdout.decode("utf-8", "replace").split("\x00"):
                if not sub:
                    continue
                blob = subprocess.run(["git", "-C", repo, "show", f"{base}:{rel}/{sub}"], capture_output=True)
                if blob.returncode != 0:
                    raise Refusal("E_HARNESS_RESTORE", f"cannot restore {rel}/{sub} from {base[:12]}")
                d = target / rel / sub
                d.parent.mkdir(parents=True, exist_ok=True)
                d.write_bytes(blob.stdout)
                restored.append(f"{rel}/{sub}")
    return restored


def plan(repo: str, base: str, head: str) -> dict:
    """Job `plan`: what must run, and what is protected. Raises on any coverage gap (row N8)."""
    config, policy = load_trusted(repo, base)
    refuse_mapped_symlinks(repo, head, policy)
    changes = changed_paths(repo, base, head)
    paths = all_paths(changes)
    required = coverage(policy, paths)
    protected = protected_touched(config, paths)
    return {"config": config, "policy": policy, "changes": changes, "paths": paths,
            "required": sorted(required), "protected": protected}


def run_mapped(repo: str, policy: Policy, check_ids: list[str]) -> tuple[receipt.CheckResult, ...]:
    """Job `test`: run only the mapped commands, each as its own process, and count what was collected.

    A command may exit 0 after running nothing; the trusted side still records the count, so a command
    that lies about a pass is caught by E_ZERO_TESTS (finding 2).
    """
    results: list[receipt.CheckResult] = []
    for cid in sorted(check_ids):
        check = policy.checks[cid]
        proc = subprocess.run(list(check.command), cwd=repo, capture_output=True)
        out = (proc.stdout + proc.stderr).decode("utf-8", "replace")
        if "pytest" in " ".join(check.command):
            collected = sum(int(n) for n in _PYTEST_COLLECTED.findall(out))
        else:
            collected = len([ln for ln in out.splitlines() if re.match(r"^\S+::\S+", ln)])
        names = tuple(sorted({ln.split("::")[0].split()[-1] for ln in out.splitlines() if "::" in ln}))
        results.append(receipt.CheckResult(
            id=cid, command=check.command, exit_code=proc.returncode, collected=collected,
            names=names, artifact_sha256=receipt.sha256_bytes(out.encode()),
        ))
    return tuple(results)


def evaluate(
    repo: str,
    *,
    base: str,
    head: str,
    statement_text: str,
    cert: dict,
    artifacts: dict[str, bytes],
    reviews: list[dict] | None,
    commit_authors: list[str],
    pr_author: str,
    check_run: dict[str, object] | None,
    unlinked_author: bool = False,
    expected_pr: int | None = None,
    expected_run_id: int | None = None,
    expected_run_attempt: int | None = None,
) -> str:
    """Job `publish`: re-verify everything against the current head, then decide (rules 1-8)."""
    config, policy = load_trusted(repo, base)
    if config.release_app_id is None:
        raise Refusal("E_APP_UNSET")
    merge_base = subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", base, head], capture_output=True)
    if merge_base.returncode != 0:
        raise Refusal("E_HEAD_NOT_FRESH", "the head does not contain the base")
    head_tree = subprocess.run(["git", "-C", repo, "rev-parse", f"{head}^{{tree}}"], capture_output=True).stdout.decode().strip()
    statement = receipt.parse_statement(statement_text)
    if config.signing == "required":
        if cert.get("_verified_attestation", True):
            receipt.verify_signer(cert, config)
        else:
            raise Refusal("E_SIGNER_MISMATCH", "the attestation was not verified")
    elif str(statement.get("signed", "")).upper() != "UNAVAILABLE":
        raise Refusal("E_SIGNATURE_REQUIRED",
                      "the policy allows an unsigned receipt, but the statement claims a signature")
    plan_info = plan(repo, base, head)
    head_artifacts = receipt.artifacts_sha256(repo, head)
    receipt.verify_statement(
        statement, config=config, policy=policy, expected_head=head, expected_tree=head_tree,
        expected_base=base, expected_runner=base, artifacts=artifacts,
        required_checks=set(plan_info["required"]),
        expected_pr=expected_pr, expected_run_id=expected_run_id, expected_run_attempt=expected_run_attempt,
    )
    failhistory.refuse_if_failed(repo, config.receipts_ref, statement["head_sha"], head_artifacts)
    verdict = receipt.decide(statement, config, policy)
    if unlinked_author:
        raise Refusal("E_AUTHOR_UNLINKED", "a commit author has no linked GitHub account")
    if plan_info["protected"]:
        if not reviews:
            raise Refusal("E_APPROVAL_MISSING", ", ".join(plan_info["protected"][:3]))
        receipt.approval_is_independent(
            reviews, pr_author=pr_author, commit_authors=commit_authors, head_sha=head,
            trusted_reviewers=config.trusted_reviewers,
        )
    if check_run is not None:
        receipt.verify_app(check_run, config)
    return verdict


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "test"):
        p = sub.add_parser(name)
        p.add_argument("--repo", required=True)
        p.add_argument("--base", required=True)
        p.add_argument("--head", required=True)
        p.add_argument("--out")
    p = sub.add_parser("publish")
    p.add_argument("--repo", required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    args = parser.parse_args(argv)
    try:
        if args.cmd == "plan":
            info = plan(args.repo, args.base, args.head)
            out = {"required_checks": info["required"], "protected_paths": info["protected"],
                   "changed_paths": info["paths"]}
            text = json.dumps(out, indent=2)
            if args.out:
                Path(args.out).write_text(text + "\n", encoding="utf-8")
            print(text)
        elif args.cmd == "test":
            config, policy = load_trusted(args.repo, args.base)
            info = plan(args.repo, args.base, args.head)
            restore_test_harness(args.repo, args.base, policy, info["required"])
            results = run_mapped(args.repo, policy, info["required"])
            text = json.dumps([r.__dict__ for r in results], indent=2)
            if args.out:
                Path(args.out).write_text(text + "\n", encoding="utf-8")
            print(text)
    except Refusal as refusal:
        print(f"release-gate: REFUSED: {refusal}", file=sys.stderr)
        return refusal.exit_code
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(_cli())
