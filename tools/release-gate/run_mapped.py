#!/usr/bin/env python3
"""Run exactly the mapped checks (job `test`). Never runs anything the policy did not name.

Kept as a thin wrapper so the reusable workflow calls one file, and the rule lives in the tested
package (`gate.run_mapped`).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gate import receipt  # noqa: E402
from gate.errors import Refusal  # noqa: E402
from gate.gate import run_mapped  # noqa: E402
from gate.policy import load_policy  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", required=True)
    p.add_argument("--policy", required=True)
    p.add_argument("--required", required=True, help="JSON list of check ids")
    p.add_argument("--out", required=True, type=Path)
    a = p.parse_args(argv)
    try:
        text = Path(a.policy).read_text(encoding="utf-8")
        policy = load_policy(text, receipt.policy_blob_sha256(text))
        results = run_mapped(a.repo, policy, json.loads(a.required))
        a.out.write_text(json.dumps([r.__dict__ for r in results], indent=2) + "\n", encoding="utf-8")
    except Refusal as refusal:
        print(f"run-mapped: REFUSED: {refusal}", file=sys.stderr)
        return refusal.exit_code
    return 0


if __name__ == "__main__":
    sys.exit(main())
