#!/usr/bin/env python3
"""The verification gate.

Exit 0 only when a matching PASS / PASS+NOTES receipt, carrying cited proof that
matches the revision, exists for the exact commit. Otherwise exit non-zero with
a clear reason.

  0  verified (matching PASS receipt, artifacts unchanged, cited proof matches)
  1  no receipt for this commit
  2  a receipt exists but its verdict is FAIL
  3  stale: a receipt exists for a different revision (or the artifact hash drifted)
  4  usage / git / receipt error
  5  a matching PASS receipt carries no cited proof, or a citation does not match
     the revision

Usage:
  python check.py --repo <path> --commit <sha-or-ref> [--store <dir>]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gate import core  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="check.py", description=__doc__)
    parser.add_argument("--repo", required=True, help="path to the git repository")
    parser.add_argument("--commit", required=True, help="commit SHA or ref (the head)")
    parser.add_argument("--store", default=None, help="receipt directory (default: .git/verification-receipts)")
    args = parser.parse_args(argv)

    try:
        store = args.store or core.default_store(args.repo)
        code, reason = core.evaluate(args.repo, args.commit, store)
    except core.GateError as exc:
        print(f"verification-gate: ERROR: {exc}", file=sys.stderr)
        return core.EXIT_ERROR

    stream = sys.stdout if code == core.EXIT_OK else sys.stderr
    print(f"verification-gate: {reason}", file=stream)
    return code


if __name__ == "__main__":
    sys.exit(main())
