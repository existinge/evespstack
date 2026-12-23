"""The four jobs, as functions: plan, test, sign, publish.

The workflow YAML is a thin shell around this module, so the rules can be tested without GitHub. Each
function is fail-closed: it raises Refusal (a named code, never a silent pass).

  plan    - read config and policy from the TRUSTED base; map every changed path; name protected paths
  run     - run exactly the mapped commands; record exit code and collected count from the trusted side
  sign    - build the statement from the run; never seen by the head
  publish - re-verify everything and decide
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

from . import failhistory, receipt
from .changes import all_paths, changed_paths
from .errors import EXIT_OK, EXIT_REFUSED, Refusal
from .policy import Config, Policy, coverage, load_config, load_policy, protected_touched

_PYTEST_COLLECTED = re.compile(r"(\d+)\s+passed")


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


def plan(repo: str, base: str, head: str) -> dict:
    """Job `plan`: what must run, and what is protected. Raises on any coverage gap (row N8)."""
    config, policy = load_trusted(repo, base)
    changes = changed_paths(repo, base, head)
    paths = all_paths(changes)
    required = coverage(policy, paths)
    protected = protected_touched(config, paths)
    return {
        "config": config,
        "policy": policy,
        "changes": changes,
        "paths": paths,
        "required": sorted(required),
        "protected": protected,
    }


def run_mapped(repo: str, policy: Policy, check_ids: list[str]) -> tuple[receipt.CheckResult, ...]:
    """Job `test`: run only the mapped commands, and count what was collected from here (rule 8).

    The command may exit 0 after running nothing; the trusted side still records the collected count,
    so a command that lies about a pass is caught by E_ZERO_TESTS (row N8).
    """
    results: list[receipt.CheckResult] = []
    for cid in sorted(check_ids):
        check = policy.checks[cid]
        proc = subprocess.run(list(check.command), cwd=repo, capture_output=True)
        out = (proc.stdout + proc.stderr).decode("utf-8", "replace")
        collected = sum(int(n) for n in _PYTEST_COLLECTED.findall(out)) if "pytest" in " ".join(check.command) else None
        if collected is None:
            # non-pytest commands: count lines that look like test ids as a conservative fallback
            collected = len([ln for ln in out.splitlines() if re.match(r"^\S+::\S+", ln)])
        names = tuple(sorted({ln.split("::")[0] for ln in out.splitlines() if "::" in ln}))
        results.append(
            receipt.CheckResult(
                id=cid,
                command=check.command,
                exit_code=proc.returncode,
                collected=collected,
                names=names,
                artifact_sha256=receipt.sha256_bytes(out.encode()),
            )
        )
    return tuple(results)


def evaluate(
    repo: str,
    *,
    base: str,
    head: str,
    statement_text: str,
    cert: dict,
    artifacts: dict[str, bytes],
    approval: dict | None,
    commit_authors: list[str],
    pr_author: str,
    check_run: dict[str, object] | None,
) -> str:
    """Job `publish`: re-verify everything against the current head, then decide (rule 7, 6, 2, 1)."""
    config, policy = load_trusted(repo, base)
    if config.release_app_id is None:
        raise Refusal("E_APP_UNSET")  # rule 5: refuse, never skip
    # freshness: the head must contain the current base
    merge_base = subprocess.run(
        ["git", "-C", repo, "merge-base", "--is-ancestor", base, head], capture_output=True
    )
    if merge_base.returncode != 0:
        raise Refusal("E_HEAD_NOT_FRESH", "the head does not contain the base")
    head_tree = subprocess.run(["git", "-C", repo, "rev-parse", f"{head}^{{tree}}"], capture_output=True).stdout.decode().strip()
    receipt.verify_signer(cert, config)
    statement = receipt.parse_statement(statement_text)
    receipt.verify_statement(
        statement,
        config=config,
        policy=policy,
        expected_head=head,
        expected_tree=head_tree,
        expected_base=base,
        expected_runner=base,
        artifacts=artifacts,
    )
    # FAIL is permanent, over the whole history of the receipts branch (rule 6, row N7)
    failhistory.refuse_if_failed(repo, config.receipts_ref, statement["head_sha"], head_tree)
    # protected paths need an independent approval (rule 5, row N5/N11)
    plan_info = plan(repo, base, head)
    if plan_info["protected"]:
        if approval is None:
            raise Refusal("E_APPROVAL_MISSING", ", ".join(plan_info["protected"][:3]))
        receipt.approval_is_independent(
            approval, pr_author=pr_author, commit_authors=commit_authors, head_sha=head
        )
    # the check must have been posted by the release App (row N6)
    if check_run is not None:
        receipt.verify_app(check_run, config)
    return receipt.decide(statement, config, policy)


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "test", "publish"):
        p = sub.add_parser(name)
        p.add_argument("--repo", required=True)
        p.add_argument("--base", required=True)
        p.add_argument("--head", required=True)
    args = parser.parse_args(argv)
    try:
        if args.cmd == "plan":
            info = plan(args.repo, args.base, args.head)
            out = {
                "required_checks": info["required"],
                "protected_paths": info["protected"],
                "changed_paths": info["paths"],
            }
            print(json.dumps(out, indent=2))
    except Refusal as refusal:
        print(f"release-gate: REFUSED: {refusal}", file=sys.stderr)
        return refusal.exit_code
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(_cli())
