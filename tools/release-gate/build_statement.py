#!/usr/bin/env python3
"""Build the statement from what the `test` job recorded (job `sign`).

The statement binds: repo, PR, head SHA, head tree, base SHA, signer SHA (from trusted policy), runner
SHA, policy blob hash, run id and attempt, each check's id/command/exit code/names/artifact hash.

PR #13 finding 1: ``signed`` is NOT hardcoded. It is ``SIGNED`` only when the sign job actually
produced a signed attestation (``--signed signed``); otherwise ``NOT_RUN``. The gate's ``decide``
demands ``SIGNED`` only where the policy maps a formal check.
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


def _parse_int(value: object, check_id: object, field: str) -> int:
    if isinstance(value, bool) or value is None:
        raise Refusal("E_MISSING_FIELD", f"check {check_id!r} names an invalid {field}")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise Refusal("E_MISSING_FIELD", f"check {check_id!r} names an invalid {field}") from exc


def _parse_checks(raw_text: str) -> tuple[receipt.CheckResult, ...]:
    try:
        checks_raw = json.loads(raw_text)
    except ValueError as exc:
        raise Refusal("E_MISSING_FIELD", f"checks file is not JSON: {exc}") from exc
    if not isinstance(checks_raw, list):
        raise Refusal("E_MISSING_FIELD", "checks file is not a list")
    parsed: list[receipt.CheckResult] = []
    for item in checks_raw:
        if not isinstance(item, dict):
            raise Refusal("E_MISSING_FIELD", "check entry is not an object")
        cid = item.get("id")
        if not isinstance(cid, str) or not cid:
            raise Refusal("E_MISSING_FIELD", "check entry names no id")
        command = item.get("command")
        if not isinstance(command, list) or not all(isinstance(part, str) for part in command):
            raise Refusal("E_MISSING_FIELD", f"check {cid!r} names an invalid command")
        names_raw = item.get("names", [])
        if not isinstance(names_raw, list):
            raise Refusal("E_MISSING_FIELD", f"check {cid!r} names an invalid names list")
        parsed.append(
            receipt.CheckResult(
                id=cid,
                command=tuple(command),
                exit_code=_parse_int(item.get("exit_code"), cid, "exit_code"),
                collected=_parse_int(item.get("collected"), cid, "collected"),
                names=tuple(str(n) for n in names_raw),
                artifact_sha256=str(item.get("artifact_sha256", "")),
            )
        )
    return tuple(parsed)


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
    p.add_argument("--signed", choices=["signed", "not-run", "unavailable"], default="not-run")
    a = p.parse_args(argv)
    try:
        config = load_config(read_base_file(a.repo, a.base, "tools/release-gate/config/release-gate.json"))
        if not config.signer_sha:
            raise Refusal("E_SIGNER_SHA", "the trusted policy pins no signer revision")
        policy_text = read_base_file(a.repo, a.base, config.policy_path)
        checks = _parse_checks(a.checks.read_text(encoding="utf-8"))
        if not checks:
            raise Refusal("E_UNRUN_PASS", "the test job recorded no check")
        tree = subprocess.run(["git", "-C", a.repo, "rev-parse", f"{a.head}^{{tree}}"],
                              capture_output=True).stdout.decode().strip()
        formal = {"signed": "SIGNED", "not-run": "NOT_RUN", "unavailable": "UNAVAILABLE"}[a.signed]
        statement = receipt.Statement(
            schema=receipt.SCHEMA, repo=config.repo, pr_number=a.pr, head_sha=a.head, head_tree=tree,
            base_sha=a.base, signer_sha=config.signer_sha, runner_sha=a.base,
            policy_blob_sha256=receipt.policy_blob_sha256(policy_text), run_id=a.run_id,
            run_attempt=a.run_attempt, checks=checks,
            artifacts={c.id: c.artifact_sha256 for c in checks}, signed=formal,
            release_verdict="NOT_EVALUATED",
        )
        a.out.write_text(statement.to_json(), encoding="utf-8")
    except Refusal as refusal:
        print(f"build-statement: REFUSED: {refusal}", file=sys.stderr)
        return refusal.exit_code
    print(f"build-statement: bound {len(checks)} check(s) to {a.head[:12]} (signed={formal})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
