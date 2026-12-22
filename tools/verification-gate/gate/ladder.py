#!/usr/bin/env python3
"""Run a repo's mapped checks on the parent and the pull request head.

The manifest is data (``.verification/checks.json`` by default)::

    {
      "schema": "verification-gate/checks@1",
      "checks": [
        {
          "id": "app.login",
          "command": ["python", "-m", "pytest", "-q", "tests/test_login.py"],
          "paths": ["src/auth/login.py", "tests/test_login.py"],
          "required": true,
          "timeout": 300,
          "compare": "same_exit"
        }
      ]
    }

Each check runs twice, in a detached worktree of the base commit and of the
head, so a mapped feature is exercised on both revisions and a check that only
passes because the head changed its own test is visible: ``paths`` must exist
at the head, and ``compare`` is ``same_exit`` (default, both must exit 0),
``same_stdout`` (both must exit 0 and print identical bytes), or
``red_to_green`` (opt-in bug reproduction: the parent must exit non-zero and
the head must exit 0, so a fix that also keeps the other checks passing is
proven to have changed the failing behaviour).

When ``--require-map-for-code`` is set and the manifest is absent, the run
passes only if the diff between the base and the head touches no code file: a
code diff with no trusted map is a hard error (exit 4), a prose/docs-only diff
has nothing to map and exits 0.

Nothing here parses a receipt: check text is never executed, only the manifest
commands, and only in the two worktrees. That does execute the repository's own
code, so run it where untrusted code is acceptable (no secrets, no write token).

Exit:
  0  every required check passed on the parent and the head
  7  a required check failed (on either revision, or the comparison differs)
  4  usage / manifest / git error (including a missing or invalid manifest)

Usage:
  python ladder.py --repo <path> --base <sha-or-ref> --head <sha-or-ref> \
      [--manifest .verification/checks.json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gate import core  # noqa: E402

SCHEMA = "verification-gate/checks@1"
COMPARISONS = ("same_exit", "same_stdout", "red_to_green")
PROSE_SUFFIXES = frozenset({".md", ".markdown", ".rst", ".adoc"})


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_manifest(path: Path) -> list[dict]:
    try:
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise core.GateError(f"cannot read manifest {path}: {exc}") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise core.GateError(f"manifest {path} is not valid JSON: {exc}") from exc
    if not isinstance(obj, dict) or obj.get("schema") != SCHEMA:
        raise core.GateError(f"manifest schema must be {SCHEMA!r}")
    checks = obj.get("checks")
    if not isinstance(checks, list) or not checks:
        raise core.GateError("manifest must list at least one check")
    seen: set[str] = set()
    for i, check in enumerate(checks):
        where = f"checks[{i}]"
        if not isinstance(check, dict):
            raise core.GateError(f"{where} is not an object")
        cid = check.get("id")
        if not isinstance(cid, str) or not cid.strip():
            raise core.GateError(f"{where}.id must be a non-empty string")
        if cid in seen:
            raise core.GateError(f"{where}.id {cid!r} is duplicated")
        seen.add(cid)
        command = check.get("command")
        if (not isinstance(command, list) or not command
                or not all(isinstance(a, str) and a for a in command)):
            raise core.GateError(f"{where}.command must be a non-empty list of strings")
        paths = check.get("paths")
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p for p in paths):
            raise core.GateError(f"{where}.paths must be a non-empty list of repo paths")
        if not isinstance(check.get("required", True), bool):
            raise core.GateError(f"{where}.required must be a boolean")
        timeout = check.get("timeout", 300)
        if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout < 1:
            raise core.GateError(f"{where}.timeout must be a positive integer")
        if check.get("compare", "same_exit") not in COMPARISONS:
            raise core.GateError(f"{where}.compare must be one of {COMPARISONS}")
    return checks


def is_prose_path(path: str) -> bool:
    """True only for a prose/docs path, so an unknown extension counts as code."""
    if path.startswith("docs/") or "/docs/" in path:
        return True
    return Path(path).suffix.lower() in PROSE_SUFFIXES


def changed_code_paths(repo: Path, base_sha: str, head_sha: str) -> list[str]:
    """Changed paths between two commits that are not prose/docs-only."""
    p = _git(repo, "diff", "--name-only", base_sha, head_sha)
    if p.returncode != 0:
        raise core.GateError(
            f"cannot diff {base_sha[:12]}..{head_sha[:12]}: {p.stderr.strip()}"
        )
    return [line.strip() for line in p.stdout.splitlines()
            if line.strip() and not is_prose_path(line.strip())]


def require_map_for_code(repo: Path, base: str, head: str) -> int:
    """Missing manifest: pass only when the diff is prose/docs-only."""
    base_sha = core.resolve_commit(repo, base)
    head_sha = core.resolve_commit(repo, head)
    code = changed_code_paths(repo, base_sha, head_sha)
    if code:
        print(
            "ladder: ERROR: no trusted manifest but this diff changes code, which "
            f"must be mapped to checks: {', '.join(code)}",
            file=sys.stderr,
        )
        return core.EXIT_ERROR
    print("ladder: no trusted manifest and the diff is prose/docs only; nothing mapped to run")
    return core.EXIT_OK


def _run(check: dict, tree: Path) -> tuple[int | None, bytes, str]:
    """Run one check in *tree*; return (exit code or None on timeout, stdout, note)."""
    timeout = check.get("timeout", 300)
    try:
        p = subprocess.run(
            list(check["command"]), cwd=str(tree), capture_output=True, timeout=timeout
        )
    except FileNotFoundError as exc:
        return None, b"", f"cannot run {check['command'][0]!r}: {exc}"
    except subprocess.TimeoutExpired:
        return None, b"", f"timed out after {timeout}s"
    return p.returncode, p.stdout, ""


def run(repo: Path, base: str, head: str, manifest: Path) -> tuple[int, list[str]]:
    base_sha = core.resolve_commit(repo, base)
    head_sha = core.resolve_commit(repo, head)
    checks = load_manifest(manifest)
    lines: list[str] = []
    failed: list[str] = []

    tmp = Path(tempfile.mkdtemp(prefix="gate-ladder-"))
    trees = {"base": tmp / "base", "head": tmp / "head"}
    added: list[str] = []
    try:
        for name, sha in (("base", base_sha), ("head", head_sha)):
            p = _git(repo, "worktree", "add", "--detach", str(trees[name]), sha)
            if p.returncode != 0:
                raise core.GateError(f"cannot create a worktree at {sha[:12]}: {p.stderr.strip()}")
            added.append(str(trees[name]))

        for check in checks:
            cid = check["id"]
            required = check.get("required", True)
            compare = check.get("compare", "same_exit")
            missing = [p for p in check["paths"] if not (trees["head"] / p).exists()]
            if missing:
                failed.append(f"{cid}: path(s) not at head: {', '.join(missing)}")
                lines.append(f"FAIL {cid}: mapped path(s) absent at head {head_sha[:12]}: "
                             f"{', '.join(missing)}")
                continue
            changed = _git(repo, "diff", "--quiet", base_sha, head_sha, "--",
                           *check["paths"]).returncode != 0
            base_code, base_out, base_note = _run(check, trees["base"])
            head_code, head_out, head_note = _run(check, trees["head"])
            detail = (
                f"{cid}: base exit {base_code}, head exit {head_code}, "
                f"mapped paths {'changed' if changed else 'unchanged'}"
            )
            if compare == "red_to_green":
                ok = base_code is not None and base_code != 0 and head_code == 0
                detail += ", red_to_green (parent must fail, head must pass)"
            else:
                ok = base_code == 0 and head_code == 0
                if ok and compare == "same_stdout":
                    same = _sha256(base_out) == _sha256(head_out)
                    if not same:
                        detail += f", stdout differs ({_sha256(base_out)[:12]} != {_sha256(head_out)[:12]})"
                    ok = same
            note = "; ".join(n for n in (base_note, head_note) if n)
            if note:
                detail += f", {note}"
            if ok:
                lines.append(f"PASS {detail}")
            elif required:
                failed.append(detail)
                lines.append(f"FAIL {detail}")
            else:
                lines.append(f"WARN (optional) {detail}")
    finally:
        for tree in added:
            _git(repo, "worktree", "remove", "--force", tree)
        _git(repo, "worktree", "prune")

    return (core.EXIT_CHECK_FAILED if failed else core.EXIT_OK), lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ladder.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--base", required=True, help="parent revision (base SHA or ref)")
    parser.add_argument("--head", required=True, help="change under test (head SHA or ref)")
    parser.add_argument("--manifest", default=".verification/checks.json",
                        help="repo-relative manifest path (default: .verification/checks.json)")
    parser.add_argument("--require-map-for-code", action="store_true",
                        help="a missing manifest is a pass only for a prose/docs-only diff")
    args = parser.parse_args(argv)

    repo = Path(args.repo)
    manifest = repo / args.manifest
    try:
        if not manifest.is_file():
            if args.require_map_for_code:
                return require_map_for_code(repo, args.base, args.head)
            print(f"ladder: ERROR: no manifest at {manifest}; nothing mapped to run",
                  file=sys.stderr)
            return core.EXIT_ERROR
        code, lines = run(repo, args.base, args.head, manifest)
    except core.GateError as exc:
        print(f"ladder: ERROR: {exc}", file=sys.stderr)
        return core.EXIT_ERROR
    for line in lines:
        print(f"ladder: {line}", file=sys.stdout if code == core.EXIT_OK else sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
