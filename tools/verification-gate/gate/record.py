#!/usr/bin/env python3
"""Record a verification verdict (a receipt) for an exact commit.

Usage:
  python record.py --repo <path> --commit <sha-or-ref> \
      --verifier "SRE <agent-id>" --method "TLA+/TLC + review" \
      --verdict PASS --cite-file gate/core.py:42 --notes "..." [--store <dir>]

Verdicts: PASS, PASS+NOTES, FAIL. The receipt binds to the full commit SHA and
to the SHA-256 of that commit's tracked tree.

A PASS / PASS+NOTES receipt must carry cited proof, so at least one citation is
required and each is checked to match the commit:
  --cite-file PATH:LINE   a repo-relative source file and a 1-based line number
  --cite-json JSON        a raw citation object, e.g. a command citation
Citations are data; record.py runs no command.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gate import core  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="record.py", description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--verifier", required=True)
    parser.add_argument("--method", required=True)
    parser.add_argument("--verdict", required=True, choices=list(core.ALL_VERDICTS))
    parser.add_argument("--notes", default="")
    parser.add_argument("--store", default=None)
    parser.add_argument("--task-id", default=None)
    parser.add_argument("--handoff-ref", default=None)
    parser.add_argument(
        "--cite-file", action="append", metavar="PATH:LINE", default=[],
        help="cited source: a repo-relative path and a 1-based line number (repeatable)",
    )
    parser.add_argument(
        "--cite-json", action="append", metavar="JSON", default=[],
        help="a citation object as JSON, e.g. a command citation (repeatable)",
    )
    args = parser.parse_args(argv)

    try:
        proof: list[dict] = []
        for spec in args.cite_file or []:
            path, sep, line_s = spec.rpartition(":")
            if not sep or not line_s.isdigit():
                raise core.GateError(f"--cite-file must be PATH:LINE, got {spec!r}")
            proof.append(core.make_file_citation(args.repo, args.commit, path, int(line_s)))
        for raw in args.cite_json or []:
            proof.append(json.loads(raw))
        receipt = core.make_receipt(
            args.repo, args.commit, args.verifier, args.method, args.verdict,
            args.notes, proof=proof, task_id=args.task_id,
            handoff_ref=args.handoff_ref,
        )
        store = args.store or core.default_store(args.repo)
        path = core.write_receipt(store, receipt)
    except json.JSONDecodeError as exc:
        print(f"record: ERROR: --cite-json is not valid JSON: {exc}", file=sys.stderr)
        return core.EXIT_ERROR
    except core.GateError as exc:
        print(f"record: ERROR: {exc}", file=sys.stderr)
        return core.EXIT_ERROR

    print(
        f"recorded {receipt['verdict']} for {receipt['commit']} "
        f"with {len(receipt['proof'])} cited proof -> {path}"
    )
    return core.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
