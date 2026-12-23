#!/usr/bin/env python3
"""Build the statement from what the `test` job recorded (job `sign`).

The statement binds: repo, PR, head SHA, head tree, base SHA, signer SHA (from trusted policy), runner
SHA, policy blob hash, run id and attempt, each check's id/command/exit code/names/artifact hash.

PR #13 finding 1: ``formal`` is NOT hardcoded. It is ``VERIFIED`` only when the sign job actually
produced a signed attestation (``--formal verified``); otherwise ``NOT_RUN``. The gate's ``decide``
demands ``VERIFIED`` only where the policy maps a formal check.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gate import receipt  # noqa: E402
from gate.errors import Refusal  # noqa: E402
from gate.gate import read_base_file  # noqa: E402
from gate.policy import load_config  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--pr", required=True, type=int)
    p.add_argument("--run-id", required=True, type=int)
    p.add_argument("--run-attempt", required=True, type=int)
    p.add_argument("--checks", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--formal", choices=["verified", "not-run", "unavailable"], default="not-run")
    a = p.parse_args(argv)
    try:
        config = load_config(read_base_file(a.repo, a.base, "tools/release-gate/config/release-gate.json"))
        if not config.signer_sha:
            raise Refusal("E_SIGNER_SHA", "the trusted policy pins no signer revision")
        policy_text = read_base_file(a.repo, a.base, config.policy_path)
        checks_raw = json.loads(a.checks.read_text(encoding="utf-8"))
        checks = tuple(
            receipt.CheckResult(
                id=c["id"], command=tuple(c["command"]), exit_code=int(c["exit_code"]),
                collected=int(c["collected"]), names=tuple(c.get("names", [])),
                artifact_sha256=str(c.get("artifact_sha256", "")),
            )
            for c in checks_raw
        )
        if not checks:
            raise Refusal("E_UNRUN_PASS", "the test job recorded no check")
        tree = subprocess.run(["git", "-C", a.repo, "rev-parse", f"{a.head}^{{tree}}"],
                              capture_output=True).stdout.decode().strip()
        formal = {"verified": "VERIFIED", "not-run": "NOT_RUN", "unavailable": "unavailable"}[a.formal]
        statement = receipt.Statement(
            schema=receipt.SCHEMA, repo=config.repo, pr_number=a.pr, head_sha=a.head, head_tree=tree,
            base_sha=a.base, signer_sha=config.signer_sha, runner_sha=a.base,
            policy_blob_sha256=receipt.policy_blob_sha256(policy_text), run_id=a.run_id,
            run_attempt=a.run_attempt, checks=checks,
            artifacts={c.id: c.artifact_sha256 for c in checks}, formal=formal,
            release_verdict="NOT_EVALUATED",
        )
        a.out.write_text(statement.to_json(), encoding="utf-8")
    except Refusal as refusal:
        print(f"build-statement: REFUSED: {refusal}", file=sys.stderr)
        return refusal.exit_code
    print(f"build-statement: bound {len(checks)} check(s) to {a.head[:12]} (formal={formal})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
