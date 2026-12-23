#!/usr/bin/env python3
"""Re-verify everything against the current head, then write the receipt (job `publish`).

This is the trusted decision. It:
  1. reads the statement, the certificate (flat or the real ``gh attestation verify`` list), the latest
     review per person, the commit authors and (optionally) the existing check run;
  2. calls ``gate.gate.evaluate`` - which re-reads the policy from the base, checks the head is fresh,
     verifies the signer, binds the statement to the head, walks the FULL FAIL history, checks the
     approval, and decides;
  3. writes a verdict file and, ONLY for a real test failure (``E_TEST_FAILED``), a FAIL receipt.

Posting the ``release-verdict`` check and pushing the receipt are the workflow's jobs, not this file's:
the receipt must be on the branch BEFORE a green check appears, so a failed push cannot be hidden behind
an already-posted pass (finding 7). The refusal name is written to ``--verdict-out`` either way.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gate import receipt  # noqa: E402
from gate.errors import EXIT_OK, Refusal  # noqa: E402
from gate.gate import evaluate, load_trusted  # noqa: E402


def _read_json(path: str | None) -> object:
    if not path:
        return None
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def latest_review_per_user(reviews: list[dict]) -> list[dict]:
    """The LATEST review per person, so a later CHANGES_REQUESTED overrides an earlier approval.

    Reads GitHub's real shape: ``user.login`` and ``commit_id`` (finding 1/D8).
    """
    latest: dict[str, dict] = {}
    for r in reviews:
        user = r.get("user") if isinstance(r.get("user"), dict) else {}
        login = str(r.get("login") or user.get("login") or "").lower()
        if not login:
            continue
        prev = latest.get(login)
        if prev is None or str(r.get("submitted_at", "")) >= str(prev.get("submitted_at", "")):
            latest[login] = r
    return list(latest.values())


def write_receipt(head: str, verdict: str, method: str, artifacts: str, out_dir: Path) -> Path:
    """Write one verdict receipt, keyed by head commit. ``artifacts_sha256`` is the ls-tree hash."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{head[:20]}.json"
    path.write_text(json.dumps({
        "commit": head, "artifacts_sha256": artifacts, "verdict": verdict, "method": method,
    }, indent=2) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", required=True, help="a checkout of the trusted base (a folder)")
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--pr", required=True, type=int)
    p.add_argument("--pr-author", required=True)
    p.add_argument("--statement", required=True, type=Path)
    p.add_argument("--cert", type=Path, help="verified certificate, JSON (live, from gh)")
    p.add_argument("--reviews", type=Path, help="the PR reviews, JSON (live, from gh)")
    p.add_argument("--check-run", type=Path, help="the existing release-verdict check, JSON, if any")
    p.add_argument("--commit-authors", default="", help="comma-separated commit author logins")
    p.add_argument("--run-id", type=int)
    p.add_argument("--run-attempt", type=int)
    p.add_argument("--receipt-out", type=Path, help="where to write a FAIL receipt (test failures only)")
    p.add_argument("--verdict-out", type=Path, help="where to write the verdict and refusal name")
    a = p.parse_args(argv)

    cert = receipt.certificate_from(_read_json(str(a.cert))) if a.cert else {}
    check_run = _read_json(str(a.check_run)) if a.check_run else None
    reviews_raw = _read_json(str(a.reviews)) if a.reviews else None
    approval = None
    if isinstance(reviews_raw, list):
        latest = latest_review_per_user(reviews_raw)
        approval = next((r for r in latest if str(r.get("state", "")) == "APPROVED"), None)
        if approval is None and latest:
            approval = latest[0]
    authors = [x for x in a.commit_authors.split(",") if x]
    artifacts = ""
    verdict = "FAIL"
    refusal_name = ""
    try:
        config, _policy = load_trusted(a.repo, a.base)
        artifacts = receipt.artifacts_sha256(a.repo, a.head)
        verdict = evaluate(
            a.repo, base=a.base, head=a.head, statement_text=a.statement.read_text(encoding="utf-8"),
            cert=cert, artifacts={}, approval=approval, commit_authors=authors,
            pr_author=a.pr_author, check_run=check_run, expected_pr=a.pr,
            expected_run_id=a.run_id, expected_run_attempt=a.run_attempt,
        )
    except Refusal as refusal:
        refusal_name = refusal.name
        print(f"publish: REFUSED: {refusal}", file=sys.stderr)
        if refusal.name == "E_TEST_FAILED" and a.receipt_out:
            write_receipt(a.head, "FAIL", str(refusal.name), artifacts, a.receipt_out)
    else:
        print(f"publish: release-verdict = {verdict} for {a.head[:12]}")
    if a.verdict_out:
        a.verdict_out.write_text(json.dumps({"verdict": verdict, "refusal": refusal_name,
                                             "artifacts_sha256": artifacts}, indent=2) + "\n", encoding="utf-8")
    return EXIT_OK if not refusal_name else 1


if __name__ == "__main__":
    sys.exit(main())
