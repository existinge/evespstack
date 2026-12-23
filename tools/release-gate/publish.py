#!/usr/bin/env python3
"""Re-verify everything against the current head, then decide (job `publish`).

Reads the statement, re-checks the head, walks the full FAIL history of the receipts branch, checks
the independent approval for protected paths, and (with the release App token) posts the check
`release-verdict`. The App id is read from trusted config; unset refuses (row N6).

The live GitHub calls (attestation verification, approvals, posting the check) are `live only` and are
not exercised by the local tests.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gate.errors import Refusal  # noqa: E402
from gate.gate import evaluate  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--pr", required=True, type=int)
    p.add_argument("--pr-author", required=True)
    p.add_argument("--statement", required=True, type=Path)
    p.add_argument("--cert", type=Path, help="the verified certificate fields, JSON")
    p.add_argument("--approval", type=Path, help="the latest review, JSON, if any")
    p.add_argument("--check-run", type=Path, help="the release-verdict check, JSON, if any")
    p.add_argument("--commit-authors", default="", help="comma-separated commit author logins")
    a = p.parse_args(argv)
    try:
        cert = json.loads(a.cert.read_text(encoding="utf-8")) if a.cert else {}
        approval = json.loads(a.approval.read_text(encoding="utf-8")) if a.approval else None
        check_run = json.loads(a.check_run.read_text(encoding="utf-8")) if a.check_run else None
        authors = [x for x in a.commit_authors.split(",") if x]
        verdict = evaluate(
            a.repo,
            base=a.base,
            head=a.head,
            statement_text=a.statement.read_text(encoding="utf-8"),
            cert=cert,
            artifacts={},
            approval=approval,
            commit_authors=authors,
            pr_author=a.pr_author,
            check_run=check_run,
        )
    except Refusal as refusal:
        print(f"publish: REFUSED: {refusal}", file=sys.stderr)
        return refusal.exit_code
    print(f"publish: release-verdict = {verdict} for {a.head[:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
