#!/usr/bin/env python3
"""Machine-verifiable evidence bound to the exact commit.

The trusted formal runner (formal/run_formal.ps1, run from the base revision)
produces its artifacts as sibling subdirectories under its OutRoot: the Lean
proof at ``out-lean/report.md`` and ``out-lean/facts.json``, and the TLC run at
``out-honest/tlc.out`` (plus ``out-broken*/tlc.out`` for the negative models).
This module wraps those artifacts in one in-toto Statement whose subject digest
is ``core.artifacts_sha256(head)``, so the statement is bound to the exact
revision and cannot be replayed for a different tree. CI signs the statement with
``actions/attest`` (keyless Sigstore); this module builds the statement and
verifies its BINDING only.

Three things this module deliberately does not do, stated so a receipt never
claims more than was checked:

  * it does not verify the signature. That is ``gh attestation verify`` against
    the GitHub attestations API, a trusted tool, so no signing scheme is built
    or trusted here;
  * it does not re-prove the Lean theorem, and it checks the artifacts are
    present and non-empty, NOT that report.md says "Clean. Closed proof". The
    runner already gates on that text; the binding here is only trustworthy once
    ``gh attestation verify`` confirms the trusted workflow identity produced it;
  * it does not re-run the proof under a second, independent kernel. The runner
    uses Lean's built-in kernel only; ``lake comparator --paranoid`` (con-leche,
    con-ron, nanoda, lean4lean) is not run today, so an attacker who can fool the
    built-in kernel is not caught here;
  * it records the runner SHA, the toolchain and the subject name, but does not
    verify them: they are self-declared metadata unless a caller passes the
    expected runner SHA. The trusted identity is what ``gh attestation verify``
    checks against the workflow's OIDC identity, so a bound statement alone is
    not authenticated and must not stand in for a verified signature.

Hard caveat (must not be overstated by a receipt): Gate.lean proves a rule about
an abstract model, not that check.py implements it and not that a change is
safe; there is no refinement proof. A verified statement shows the trusted
runner ran over this exact tree and emitted these artifacts. It does not show the
change is correct.

Usage:
  python evidence.py build --repo <path> --head <sha> --runner-sha <sha> \\
      --out-root <dir> [--toolchain <file>] [--out <file>]
  python evidence.py verify --statement <file> --repo <path> --head <sha> \\
      [--out-root <dir>]
"""

from __future__ import annotations

import argparse
import fnmatch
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
REQUIRED_ARTIFACTS = ("out-lean/report.md", "out-lean/facts.json", "out-honest/tlc.out")
_BROKEN_TLC_OUT = "out-broken*/tlc.out"
REQUIRED_ARTIFACT_GLOBS = (_BROKEN_TLC_OUT,)
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def artifact_digest(path: Path) -> dict:
    """SHA-256 and byte length of one artifact file; refuses an empty file."""
    data = path.read_bytes()
    if not data:
        raise core.GateError(f"artifact {path.name} is empty")
    return {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def collect_artifacts(out_root: Path) -> dict:
    """Digest the runner's artifacts under *out_root*; refuse a missing one.

    The runner writes sibling subdirectories under OutRoot, so a caller must pass
    the OutRoot, not one subdirectory: scanning ``out-lean`` alone would silently
    drop ``out-honest/tlc.out``.
    """
    out: dict[str, dict] = {}
    for rel in REQUIRED_ARTIFACTS:
        path = out_root / rel
        if not path.is_file():
            raise core.GateError(f"required artifact {rel} is missing from {out_root}")
        out[rel] = artifact_digest(path)
    for pattern in REQUIRED_ARTIFACT_GLOBS:
        matched = sorted(out_root.glob(pattern))
        if not matched:
            raise core.GateError(
                f"required artifact matching {pattern} is missing from {out_root}"
            )
        for path in matched:
            out[path.relative_to(out_root).as_posix()] = artifact_digest(path)
    return out


def build_statement(
    repo: str | Path,
    head: str,
    runner_sha: str,
    out_root: str | Path,
    toolchain: dict | None = None,
) -> dict:
    """One in-toto Statement binding the runner's artifacts to the exact head.

    The subject digest is ``artifacts_sha256(head)``, the same tree hash a receipt
    carries, so the statement and the receipt both fail if the tree drifts.
    """
    sha = core.resolve_commit(repo, head)
    tree = core.artifacts_sha256(repo, sha)
    artifacts = collect_artifacts(Path(out_root))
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


def verify_statement(statement: object, repo: str | Path, head: str,
                     expected_runner_sha: str | None = None) -> str | None:
    """None when *statement* is bound to *head*'s tree, else a reason.

    With *expected_runner_sha*, the predicate's self-declared runner_sha must
    match it, so an expected trusted runner identity can be enforced here too.
    """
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
    if expected_runner_sha is not None and predicate.get("runner_sha") != expected_runner_sha:
        return "statement predicate names a different runner SHA"

    artifacts = predicate.get("artifacts")
    if not isinstance(artifacts, dict):
        return "statement predicate has no artifacts map"
    for rel in REQUIRED_ARTIFACTS:
        entry = artifacts.get(rel)
        if not isinstance(entry, dict) or not _HEX64.match(str(entry.get("sha256", ""))):
            return f"statement is missing a hashed {rel}"
        if not isinstance(entry.get("bytes"), int) or entry["bytes"] <= 0:
            return f"statement records {rel} as empty"
    for pattern in REQUIRED_ARTIFACT_GLOBS:
        if not any(fnmatch.fnmatch(name, pattern) for name in artifacts):
            return f"statement is missing a caught-broken-model artifact ({pattern})"
    return None


def verify_artifacts(statement: dict, out_root: str | Path) -> str | None:
    """None when the files on disk match the statement's digests, else a reason."""
    artifacts = (statement.get("predicate") or {}).get("artifacts") or {}
    if not isinstance(artifacts, dict):
        return "statement predicate has no artifacts map"
    for rel, entry in artifacts.items():
        if not isinstance(entry, dict):
            return f"artifact {rel} has no digest entry"
        clean = rel.replace("\\", "/")
        if clean.startswith("/") or re.match(r"^[A-Za-z]:", clean) or any(
            seg in ("", ".", "..") for seg in clean.split("/")
        ):
            return f"artifact {rel} is not a clean relative path"
        path = Path(out_root) / rel
        if not path.is_file():
            return f"artifact {rel} is missing from {out_root}"
        if artifact_digest(path)["sha256"] != entry.get("sha256"):
            return f"artifact {rel} does not match the statement digest"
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
    build.add_argument("--out-root", required=True, help="the runner's OutRoot, holding out-lean/, out-honest/")
    build.add_argument("--toolchain", default=None, help="JSON object of tool versions")
    build.add_argument("--out", default="-", help="output path, or - for stdout")

    verify = sub.add_parser("verify", help="verify a statement's binding")
    verify.add_argument("--statement", required=True)
    verify.add_argument("--repo", required=True)
    verify.add_argument("--head", required=True)
    verify.add_argument("--out-root", default=None)
    verify.add_argument(
        "--runner-sha", "--expected-runner-sha", dest="runner_sha", default=None,
        help="expected trusted runner SHA",
    )

    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            toolchain = _load_json(args.toolchain) if args.toolchain else {}
            if not isinstance(toolchain, dict):
                raise core.GateError("--toolchain must be a JSON object")
            statement = build_statement(
                args.repo, args.head, args.runner_sha, args.out_root, toolchain
            )
            text = json.dumps(statement, indent=2) + "\n"
            if args.out == "-":
                sys.stdout.write(text)
            else:
                Path(args.out).write_text(text, encoding="utf-8")
                print(f"evidence: wrote {args.out}")
            return core.EXIT_OK
        statement = _load_json(args.statement)
        reason = verify_statement(statement, args.repo, args.head, args.runner_sha)
        if reason is None and args.out_root:
            reason = verify_artifacts(statement, args.out_root)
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
