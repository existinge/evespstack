#!/usr/bin/env python3
"""Machine-verifiable evidence bound to the exact commit.

The trusted formal runner (formal/run_formal.ps1, run from the base revision)
produces the artifacts that back a verdict: out-lean/report.md, out-lean/
facts.json and out-honest/tlc.out. This module wraps those artifacts in one
in-toto Statement whose subject digest is ``core.artifacts_sha256(head)``, so the
statement is bound to the exact revision and cannot be replayed for a different
tree. CI signs the statement with ``actions/attest`` (keyless Sigstore); this
module builds the statement and verifies its BINDING only.

Two things this module deliberately does not do:

  * it does not verify the signature. That is ``gh attestation verify`` against
    the GitHub attestations API, a trusted tool, so no signing scheme is built
    or trusted here;
  * it does not re-prove the Lean theorem, nor parse the runner's private
    facts.json schema. The runner already fails closed on exit code, a
    "Clean. Closed proof" report and a non-empty facts.json; a bound statement
    is evidence about that run, not a re-derivation of it.

Hard caveat (must not be overstated by a receipt): Gate.lean proves a rule about
an abstract model, not that check.py implements it and not that a change is
safe; there is no refinement proof. A verified statement shows the trusted
runner ran over this exact tree and emitted these artifacts. It does not show the
change is correct.

Usage:
  python evidence.py build --repo <path> --head <sha> --runner-sha <sha> \\
      --artifact-dir <dir> [--toolchain ...] [--out <file>]
  python evidence.py verify --statement <file> --repo <path> --head <sha> \\
      [--artifact-dir <dir>]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gate import core  # noqa: E402

STATEMENT_TYPE = "https://in-toto.io/Statement/v1"
PREDICATE_TYPE = "https://openbot.dev/verification-evidence/v1"
THEOREM = "Gate.reachable_safe"
REQUIRED_ARTIFACTS = ("report.md", "facts.json")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def artifact_digest(path: Path) -> dict:
    """SHA-256 and byte length of one artifact file; refuses an empty file."""
    data = path.read_bytes()
    if not data:
        raise core.GateError(f"artifact {path.name} is empty")
    return {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def collect_artifacts(artifact_dir: Path) -> dict:
    """Digest every required artifact from *artifact_dir*; refuse a missing one."""
    out: dict[str, dict] = {}
    for name in REQUIRED_ARTIFACTS:
        path = artifact_dir / name
        if not path.is_file():
            raise core.GateError(f"required artifact {name} is missing from {artifact_dir}")
        out[name] = artifact_digest(path)
    for path in sorted(artifact_dir.glob("*.out")):
        out[path.name] = artifact_digest(path)
    return out


def build_statement(
    repo: str | Path,
    head: str,
    runner_sha: str,
    artifact_dir: str | Path,
    toolchain: dict | None = None,
) -> dict:
    """One in-toto Statement binding the runner's artifacts to the exact head.

    The subject digest is ``artifacts_sha256(head)``, the same tree hash a receipt
    carries, so the statement and the receipt both fail if the tree drifts.
    """
    sha = core.resolve_commit(repo, head)
    tree = core.artifacts_sha256(repo, sha)
    artifacts = collect_artifacts(Path(artifact_dir))
    return {
        "_type": STATEMENT_TYPE,
        "subject": [
            {"name": f"{core.repo_id(repo)}@{sha}", "digest": {"sha256": tree}}
        ],
        "predicateType": PREDICATE_TYPE,
        "predicate": {
            "head_sha": sha,
            "tree_sha256": tree,
            "runner_sha": runner_sha,
            "theorem": THEOREM,
            "toolchain": dict(toolchain or {}),
            "artifacts": artifacts,
        },
    }


def verify_statement(statement: object, repo: str | Path, head: str) -> str | None:
    """None when *statement* is bound to *head*'s tree, else a reason."""
    if not isinstance(statement, dict):
        return "statement is not a JSON object"
    if statement.get("_type") != STATEMENT_TYPE:
        return f"statement _type is not {STATEMENT_TYPE!r}"
    if statement.get("predicateType") != PREDICATE_TYPE:
        return f"statement predicateType is not {PREDICATE_TYPE!r}"
    sha = core.resolve_commit(repo, head)
    tree = core.artifacts_sha256(repo, sha)

    subject = statement.get("subject")
    if not isinstance(subject, list) or len(subject) != 1 or not isinstance(subject[0], dict):
        return "statement must carry exactly one subject"
    digest = subject[0].get("digest")
    if not isinstance(digest, dict) or not isinstance(digest.get("sha256"), str):
        return "statement subject has no sha256 digest"
    if not _HEX64.match(digest["sha256"]):
        return "statement subject digest is not a 64-character lowercase hex digest"
    if digest["sha256"] != tree:
        return (
            f"statement is not bound to this revision: subject digest "
            f"{digest['sha256'][:12]} != tree {tree[:12]} of {sha[:12]}"
        )

    predicate = statement.get("predicate")
    if not isinstance(predicate, dict):
        return "statement has no predicate object"
    if predicate.get("head_sha") != sha:
        return "statement predicate names a different head SHA"
    if predicate.get("tree_sha256") != tree:
        return "statement predicate names a different tree hash"
    if predicate.get("theorem") != THEOREM:
        return f"statement predicate must name the theorem {THEOREM!r}"

    artifacts = predicate.get("artifacts")
    if not isinstance(artifacts, dict):
        return "statement predicate has no artifacts map"
    for name in REQUIRED_ARTIFACTS:
        entry = artifacts.get(name)
        if not isinstance(entry, dict) or not _HEX64.match(str(entry.get("sha256", ""))):
            return f"statement is missing a hashed {name}"
        if not isinstance(entry.get("bytes"), int) or entry["bytes"] <= 0:
            return f"statement records {name} as empty"
    return None


def verify_artifacts(statement: dict, artifact_dir: str | Path) -> str | None:
    """None when the files on disk match the statement's digests, else a reason."""
    artifacts = (statement.get("predicate") or {}).get("artifacts") or {}
    for name, entry in artifacts.items():
        path = Path(artifact_dir) / name
        if not path.is_file():
            return f"artifact {name} is missing from {artifact_dir}"
        if artifact_digest(path)["sha256"] != entry.get("sha256"):
            return f"artifact {name} does not match the statement digest"
    return None


def _load_json(path: str | Path) -> object:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise core.GateError(f"cannot read {path}: {exc}") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise core.GateError(f"{path} is not valid JSON: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="evidence.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build", help="write the in-toto statement for a head")
    build.add_argument("--repo", required=True)
    build.add_argument("--head", required=True)
    build.add_argument("--runner-sha", required=True)
    build.add_argument("--artifact-dir", required=True)
    build.add_argument("--toolchain", default=None, help="JSON object of tool versions")
    build.add_argument("--out", default="-", help="output path, or - for stdout")

    verify = sub.add_parser("verify", help="verify a statement's binding")
    verify.add_argument("--statement", required=True)
    verify.add_argument("--repo", required=True)
    verify.add_argument("--head", required=True)
    verify.add_argument("--artifact-dir", default=None)

    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            toolchain = _load_json(args.toolchain) if args.toolchain else {}
            if not isinstance(toolchain, dict):
                raise core.GateError("--toolchain must be a JSON object")
            statement = build_statement(
                args.repo, args.head, args.runner_sha, args.artifact_dir, toolchain
            )
            text = json.dumps(statement, indent=2) + "\n"
            if args.out == "-":
                sys.stdout.write(text)
            else:
                Path(args.out).write_text(text, encoding="utf-8")
                print(f"evidence: wrote {args.out}")
            return core.EXIT_OK
        statement = _load_json(args.statement)
        reason = verify_statement(statement, args.repo, args.head)
        if reason is None and args.artifact_dir:
            reason = verify_artifacts(statement, args.artifact_dir)
    except core.GateError as exc:
        print(f"evidence: ERROR: {exc}", file=sys.stderr)
        return core.EXIT_ERROR
    if reason is not None:
        print(f"evidence: {reason}", file=sys.stderr)
        return core.EXIT_NO_PROOF
    print(f"evidence: bound to {core.resolve_commit(args.repo, args.head)[:12]} tree")
    return core.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
