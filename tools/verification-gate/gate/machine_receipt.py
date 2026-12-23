#!/usr/bin/env python3
"""Derive a scoped candidate receipt from authenticated formal CI evidence.

A formal receipt is not a release PASS. Run this in trusted CI with a
read-only token and an independently pinned signer workflow revision.
The existing release gate remains untouched until change coverage and
the protected signer are independently approved.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from gate import core, evidence  # noqa: E402

SCHEMA = "verification-gate/formal-evidence-receipt@1"
SIGNER = "existinge/evespstack/.github/workflows/verify-gate.yml"
REPO = "existinge/evespstack"
_SHA = re.compile(r"^[0-9a-f]{40}$")


def derive(repo: Path, head: str, runner_sha: str, signer_sha: str,
           statement: Path, artifacts: Path, store: Path) -> dict:
    """Check signed provenance, exact head, runner and artifacts before issuing."""
    if not _SHA.fullmatch(runner_sha) or not _SHA.fullmatch(signer_sha):
        raise core.GateError("runner and signer must be pinned full commit SHAs")
    if not store.is_dir():
        raise core.GateError("trusted receipt store is missing")
    raw = statement.read_bytes()
    subprocess.run(
        ["gh", "attestation", "verify", str(statement), "--repo", REPO,
         "--signer-workflow", SIGNER, "--signer-digest", signer_sha,
         "--predicate-type", evidence.PREDICATE_TYPE, "--deny-self-hosted-runners"],
        check=True, capture_output=True, timeout=60,
    )
    if statement.read_bytes() != raw:
        raise core.GateError("statement changed during signature verification")
    parsed = json.loads(raw)
    reason = evidence.verify_statement(parsed, repo, head, runner_sha)
    if reason is None:
        reason = evidence.verify_artifacts(parsed, artifacts)
    if reason:
        raise core.GateError(reason)
    code, reason = core.evaluate(repo, head, store)
    if code not in (core.EXIT_OK, core.EXIT_NO_RECEIPT, core.EXIT_STALE):
        raise core.GateError(f"existing gate refuses: {reason}")
    sha = core.resolve_commit(repo, head)
    rid = core.repo_id(repo)
    if parsed["subject"][0].get("name") != f"{rid}@{sha}":
        raise core.GateError("statement subject names another repository or commit")
    if code == core.EXIT_STALE and any(
        core.normalize_repo(old.get("repo", "")) == rid and old.get("commit") == sha
        for _, old in core.load_receipts(store)
    ):
        raise core.GateError(f"existing exact-head receipt is stale: {reason}")
    return {
        "schema": SCHEMA, "repo": rid, "commit": sha,
        "artifacts_sha256": core.artifacts_sha256(repo, sha),
        "runner_sha": runner_sha, "signer_workflow": SIGNER, "signer_sha": signer_sha,
        "statement_sha256": hashlib.sha256(raw).hexdigest(),
        "theorem": evidence.THEOREM,
        "verified_artifacts": parsed["predicate"]["artifacts"],
        "formal_evidence": "VERIFIED", "release_verdict": "NOT_EVALUATED",
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    for flag in ("repo", "statement", "artifacts", "store", "out"):
        p.add_argument(f"--{flag}", required=True, type=Path)
    for flag in ("head", "runner-sha", "signer-sha"):
        p.add_argument(f"--{flag}", required=True)
    a = p.parse_args(argv)
    try:
        if a.out.resolve().is_relative_to(a.store.resolve()):
            raise core.GateError("candidate must stay outside authoritative receipt store")
        result = derive(a.repo, a.head, a.runner_sha, a.signer_sha,
                        a.statement, a.artifacts, a.store)
        with a.out.open("x", encoding="utf-8") as f:
            f.write(json.dumps(result, indent=2) + "\n")
    except (core.GateError, OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"machine-receipt: REFUSED: {exc}", file=sys.stderr)
        return core.EXIT_ERROR
    print(f"machine-receipt: verified formal evidence for {result['commit'][:12]}; release not evaluated")
    return core.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
