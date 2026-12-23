#!/usr/bin/env python3
"""Re-verify everything against the current head, then write a full ``receipt@2`` (job `publish`).

This is the trusted decision. It reads the statement, the certificate (flat or the real
``gh attestation verify`` list), the reviews, and the commit authors, then calls ``gate.gate.evaluate``,
which re-reads the policy from the base, checks the head is fresh, verifies the signer (unless trusted
policy says this repo is unsigned), binds the statement, walks the FULL FAIL history, checks the
approval, and decides.

Rule 9: a PASS writes a derived ``receipt@2`` under the gate's own honest name, with file citations to
the mapped test lines at the head, so the existing ``verdict-receipt`` check can read it. A FAIL receipt
is written ONLY for a real test failure (``E_TEST_FAILED``); every other refusal writes none, so waiting
for an approval or a missing setting is not a permanent FAIL.

Posting the ``release-verdict`` check and pushing the receipt are the workflow's jobs. The receipt is
pushed BEFORE the check, so a failed push cannot hide behind an already-posted pass.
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

UNLINKED = "?"


def _read_json(path: str | None) -> object:
    if not path:
        return None
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def latest_review_per_user(reviews: list[dict]) -> list[dict]:
    """The LATEST review per person, so a later CHANGES_REQUESTED overrides an earlier approval."""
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


def test_names_in_statement(path: str | Path) -> list[str]:
    """The test file names the test job recorded, the lines the derived receipt cites (rule 9)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    names: list[str] = []
    for check in data.get("checks", []) if isinstance(data, dict) else []:
        names.extend(str(n) for n in check.get("names", []))
    return names


def derived_notes(signing: str) -> str:
    """The PASS receipt notes; a repo whose trusted policy skipped signing must say so (rule 12)."""
    if signing == "required":
        return receipt.DERIVED_NOTES
    return receipt.DERIVED_NOTES + "; attestation: unavailable (trusted policy skipped signing)"


def fail_notes(signing: str) -> str:
    """The FAIL receipt notes: never the PASS text (finding A)."""
    if signing == "required":
        return receipt.DERIVED_FAIL_NOTES
    return receipt.DERIVED_FAIL_NOTES + "; attestation: unavailable (trusted policy skipped signing)"


def default_notes(verdict: str) -> str:
    return receipt.DERIVED_FAIL_NOTES if verdict == "FAIL" else receipt.DERIVED_NOTES


def write_receipt(
    repo: str, head: str, verdict: str, method: str, artifacts: str, out_dir: Path,
    proof: list[dict] | None = None, notes: str | None = None,
) -> Path:
    """Write one full ``receipt@2``, keyed by head commit, that the existing gate can read."""
    out_dir.mkdir(parents=True, exist_ok=True)
    obj = receipt.derived_receipt(repo, head, verdict, method, artifacts, proof=proof,
                                  notes=notes if notes is not None else default_notes(verdict))
    path = out_dir / f"{head[:20]}.json"
    path.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")
    return path


def write_pass_receipt(
    folder: str, head: str, artifacts: str, statement: str | Path, out_dir: Path, notes: str,
    address: str | None = None,
) -> str:
    """Write the derived PASS receipt, or return E_NO_RECEIPT when no mapped test line can be cited.

    ``folder`` is read for the test citations; ``address`` (the trusted config.repo) is written as the
    receipt's repo, so today's check.py can match it (finding 1). A receipt that cannot cite a mapped
    test line is not written; the caller then refuses the verdict (finding B19).
    """
    try:
        proof = receipt.proof_from_tests(folder, head, test_names_in_statement(statement))
        write_receipt(address or folder, head, "PASS", "release-gate", artifacts, out_dir, proof, notes)
        return ""
    except Refusal as refusal:
        print(f"publish: no derived receipt written: {refusal}", file=sys.stderr)
        return "E_NO_RECEIPT"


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
    p.add_argument("--receipt-out", type=Path, help="where to write a derived receipt")
    p.add_argument("--verdict-out", type=Path, help="where to write the verdict and refusal name")
    a = p.parse_args(argv)

    cert = receipt.certificate_from(_read_json(str(a.cert))) if a.cert else {}
    check_run = _read_json(str(a.check_run)) if a.check_run else None
    reviews_raw = _read_json(str(a.reviews)) if a.reviews else None
    reviews = [r for r in reviews_raw if isinstance(r, dict)] if isinstance(reviews_raw, list) else []
    authors = [x.strip() for x in a.commit_authors.split(",")]
    artifacts = ""
    verdict = "FAIL"
    refusal_name = ""
    notes = receipt.DERIVED_NOTES
    try:
        config, _policy = load_trusted(a.repo, a.base)
        artifacts = receipt.artifacts_sha256(a.repo, a.head)
        notes = derived_notes(config.signing)
        verdict = evaluate(
            a.repo, base=a.base, head=a.head, statement_text=a.statement.read_text(encoding="utf-8"),
            cert=cert, artifacts={}, reviews=reviews, commit_authors=[x for x in authors if x],
            unlinked_author=UNLINKED in authors,
            pr_author=a.pr_author, check_run=check_run, expected_pr=a.pr,
            expected_run_id=a.run_id, expected_run_attempt=a.run_attempt,
        )
    except Refusal as refusal:
        refusal_name = refusal.name
        print(f"publish: REFUSED: {refusal}", file=sys.stderr)
        if refusal.name == "E_TEST_FAILED" and a.receipt_out:
            write_receipt(config.repo, a.head, "FAIL", str(refusal.name), artifacts, a.receipt_out,
                          notes=fail_notes(config.signing))
    else:
        print(f"publish: release-verdict = {verdict} for {a.head[:12]}")
        if a.receipt_out:
            failed = write_pass_receipt(a.repo, a.head, artifacts, a.statement, a.receipt_out, notes,
                                        config.repo)
            if failed:
                verdict = "FAIL"
                refusal_name = failed
    if a.verdict_out:
        a.verdict_out.write_text(json.dumps({"verdict": verdict, "refusal": refusal_name,
                                             "artifacts_sha256": artifacts}, indent=2) + "\n", encoding="utf-8")
    return EXIT_OK if not refusal_name else 1


if __name__ == "__main__":
    sys.exit(main())
