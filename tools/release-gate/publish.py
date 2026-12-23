#!/usr/bin/env python3
"""Re-verify everything against the current head, write the receipt, post `release-verdict` (job `publish`).

This is the trusted decision. It:
  1. reads the statement, the verified certificate fields, the latest review per person, the commit
     authors and (optionally) the existing check run;
  2. calls ``gate.evaluate`` - which re-reads the policy from the base, checks the head is fresh,
     verifies the signer, binds the statement to the head, walks the FULL FAIL history, checks the
     approval, and decides;
  3. writes the verdict receipt and posts ``release-verdict`` through the release App token.

Steps 1 and 3 touch GitHub (``live only``); step 2 is the tested core. The App token is minted per run
from the App private key in the protected environment, because installation tokens expire after 1 hour.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gate.errors import Refusal  # noqa: E402
from gate.gate import evaluate  # noqa: E402


def _read_json(path: str | None) -> dict | None:
    if not path:
        return None
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def latest_review_per_user(reviews: list[dict]) -> list[dict]:
    """The LATEST review per person, so a later CHANGES_REQUESTED overrides an earlier approval."""
    latest: dict[str, dict] = {}
    for r in reviews:
        login = str(r.get("login", "")).lower()
        if not login:
            continue
        prev = latest.get(login)
        if prev is None or str(r.get("submitted_at", "")) >= str(prev.get("submitted_at", "")):
            latest[login] = r
    return list(latest.values())


def write_receipt(head: str, verdict: str, method: str, artifacts_sha256: str, out_dir: Path) -> Path:
    """Write one verdict receipt, keyed by head commit. The live field is artifacts_sha256 (rule 6)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{head[:20]}.json"
    path.write_text(json.dumps({
        "commit": head, "artifacts_sha256": artifacts_sha256, "verdict": verdict, "method": method,
    }, indent=2) + "\n", encoding="utf-8")
    return path


def post_check(repo: str, token: str, head: str, verdict: str, summary: str) -> None:
    """Post the `release-verdict` check run through the release App. Live only; needs a real token."""
    conclusion = "success" if verdict == "PASS" else "failure"
    body = {
        "name": "release-verdict", "head_sha": head, "status": "completed", "conclusion": conclusion,
        "output": {"title": f"release-verdict: {verdict}", "summary": summary[:65535]},
    }
    proc = subprocess.run(
        ["gh", "api", "-X", "POST", f"/repos/{repo}/check-runs", "--input", "-"],
        input=json.dumps(body).encode(), capture_output=True,
        env={**os.environ, "GH_TOKEN": token},
    )
    if proc.returncode != 0:
        raise Refusal("E_APP_MISMATCH", f"could not post the check: {proc.stderr.decode(errors='replace').strip()}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--pr", required=True, type=int)
    p.add_argument("--pr-author", required=True)
    p.add_argument("--statement", required=True, type=Path)
    p.add_argument("--cert", type=Path, help="verified certificate fields, JSON (live, from gh)")
    p.add_argument("--reviews", type=Path, help="the PR reviews, JSON (live, from gh)")
    p.add_argument("--check-run", type=Path, help="the existing release-verdict check, JSON, if any")
    p.add_argument("--commit-authors", default="", help="comma-separated commit author logins")
    p.add_argument("--run-id", type=int)
    p.add_argument("--run-attempt", type=int)
    p.add_argument("--receipt-out", type=Path, help="where to write the verdict receipt (live)")
    p.add_argument("--post", action="store_true", help="post release-verdict through the App (live)")
    a = p.parse_args(argv)

    cert = _read_json(str(a.cert)) if a.cert else {}
    check_run = _read_json(str(a.check_run)) if a.check_run else None
    reviews_raw = _read_json(str(a.reviews)) if a.reviews else None
    approval = None
    if isinstance(reviews_raw, list):
        latest = latest_review_per_user(reviews_raw)
        # the approval only matters if a protected path changed; evaluate asks for it then
        approval = next((r for r in latest if str(r.get("state", "")) == "APPROVED"), None)
        if approval is None and latest:
            approval = latest[0]  # a non-approved latest review is refused with E_NOT_APPROVED
    authors = [x for x in a.commit_authors.split(",") if x]
    verdict = "FAIL"
    try:
        verdict = evaluate(
            a.repo, base=a.base, head=a.head, statement_text=a.statement.read_text(encoding="utf-8"),
            cert=cert or {}, artifacts={}, approval=approval, commit_authors=authors,
            pr_author=a.pr_author, check_run=check_run, expected_pr=a.pr,
            expected_run_id=a.run_id, expected_run_attempt=a.run_attempt,
        )
    except Refusal as refusal:
        print(f"publish: REFUSED: {refusal}", file=sys.stderr)
        summary = f"{refusal.name}: {refusal.detail}"
        if a.receipt_out:
            write_receipt(a.head, "FAIL", str(refusal.name), a.head, a.receipt_out)
        if a.post and os.environ.get("GH_TOKEN"):
            post_check(a.repo, os.environ["GH_TOKEN"], a.head, "FAIL", summary)
        return refusal.exit_code
    print(f"publish: release-verdict = {verdict} for {a.head[:12]}")
    if a.receipt_out:
        write_receipt(a.head, verdict, "release-gate-reusable", a.head, a.receipt_out)
    if a.post and os.environ.get("GH_TOKEN"):
        post_check(a.repo, os.environ["GH_TOKEN"], a.head, verdict, f"the mapped checks passed on {a.head[:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
