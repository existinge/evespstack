#!/usr/bin/env python3
"""Require one authenticated non-author approval for a pull request head.

Input is data, never network calls: the ``pull_request`` object (the Actions
event payload, or a pull object from the API), the reviews list and the commits
list as returned by the authenticated GitHub API. The workflow fetches those
with its read-only token, so a ``login`` here is the identity GitHub
authenticated for that token, not a name typed by a contributor.

Rules, fail closed:
  * an approval counts only when its state is APPROVED, its ``commit_id`` is the
    exact head SHA (an approval of an older revision is stale), and it is that
    reviewer's latest review (a later CHANGES_REQUESTED or DISMISSED supersedes
    an earlier APPROVED);
  * a review by a GitHub App (``user.type == "Bot"``) never counts as the human
    approval;
  * the PR author and every author of the head's commits are excluded, so an
    author can never approve their own change, and a self-approval is reported
    as such instead of being silently ignored; a change whose commit author has
    no linked GitHub account is refused, because an unlinked author cannot be
    excluded and so the approval is not demonstrably independent;
  * with no evidence App configured, the PASS receipt's ``verifier`` must be one
    of the eligible non-author approvers;
  * with an evidence App configured (``evidence-app.json`` beside ``gate/``), the
    receipt must name the AGENT that produced it, and that App must have attested
    those exact receipt contents in a COMMENT review on the exact head. The
    attestation is evidence only: the human approval is still required as well;
  * at least one eligible approver is required.

Exit:
  0  one authenticated non-author approval on the exact head, matching the receipt
  6  no such approval (including "the only approval is by an author")
  4  usage / input error

Usage:
  python pr_review.py --pr event.json --reviews reviews.json \
      --commits commits.json --receipt-store <dir>
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gate import core  # noqa: E402

PASS_VERDICTS = ("PASS", "PASS+NOTES")
_HEX40 = re.compile(r"^[0-9a-f]{40}$")
EVIDENCE_CONFIG = Path(__file__).resolve().parent.parent / "evidence-app.json"
_AGENT = re.compile(r"^[^<>\r\n]+ <agent-[0-9a-f-]{8,}>$")
_MARKER = re.compile(
    r"^verification-evidence: v1 commit=([0-9a-f]{40}) "
    r"verdict=(PASS|PASS\+NOTES|FAIL) receipt-sha256=([0-9a-f]{64})$"
)


def _read_json(path: str) -> object:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise core.GateError(f"cannot read {path}: {exc}") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise core.GateError(f"{path} is not valid JSON: {exc}") from exc


def _rows(obj: object) -> list[dict]:
    """Flatten a list, or a list of pages (``gh api --slurp``), into dicts."""
    if not isinstance(obj, list):
        raise core.GateError("expected a JSON array")
    out: list[dict] = []
    for item in obj:
        if isinstance(item, list):
            out.extend(x for x in item if isinstance(x, dict))
        elif isinstance(item, dict):
            out.append(item)
    return out


def _login(obj: object) -> str | None:
    if isinstance(obj, dict):
        login = obj.get("login")
        if isinstance(login, str) and login.strip():
            return login.strip().lower()
    return None


def _is_bot(obj: object) -> bool:
    """True for a GitHub App actor, whose approval is not a human approval."""
    return isinstance(obj, dict) and obj.get("type") == "Bot"


def unattributed_authors(commits: list[dict]) -> list[str]:
    """Commit author/committer emails that have no linked GitHub account.

    An unlinked identity cannot be added to the excluded author set, so a single
    non-author approval cannot be shown to be independent of it; fail closed.
    """
    out: set[str] = set()
    for commit in commits:
        inner = commit.get("commit") if isinstance(commit, dict) else None
        if not isinstance(inner, dict):
            continue
        for role in ("author", "committer"):
            who = inner.get(role)
            if not isinstance(who, dict):
                continue
            email = who.get("email")
            if isinstance(email, str) and email.strip() and _login(commit.get(role)) is None:
                out.add(email.strip())
    return sorted(out)


def head_sha(pr: dict, override: str | None = None) -> str:
    sha = override or ((pr.get("head") or {}).get("sha") if isinstance(pr, dict) else None)
    if not isinstance(sha, str) or not _HEX40.match(sha):
        raise core.GateError("cannot determine the pull request head SHA")
    return sha


def authors(pr: dict, commits: list[dict]) -> set[str]:
    """Every author identity of the change: the PR author and commit authors.

    Only authenticated logins count; a commit whose author has no GitHub login
    adds nothing here, so it can never widen the excluded set by accident.
    """
    found: set[str] = set()
    pr_author = _login(pr.get("user"))
    if pr_author:
        found.add(pr_author)
    for commit in commits:
        found.add(_login(commit.get("author")) or "")
        found.add(_login(commit.get("committer")) or "")
        inner = commit.get("commit")
        if isinstance(inner, dict):
            found.add(_login(inner.get("author")) or "")
            found.add(_login(inner.get("committer")) or "")
    found.discard("")
    return found


def latest_reviews(reviews: list[dict]) -> dict[str, dict]:
    """One review per login: the latest by ``submitted_at`` (stable on ties).

    A review by a GitHub App is skipped, so a bot can never be the approver.
    """
    latest: dict[str, dict] = {}
    for review in reviews:
        user = review.get("user")
        if _is_bot(user):
            continue
        login = _login(user)
        if not login or login.endswith("[bot]"):
            continue
        when = review.get("submitted_at") or ""
        if login not in latest or when >= (latest[login].get("submitted_at") or ""):
            latest[login] = review
    return latest


def approvals_on_head(pr: dict, reviews: list[dict], commits: list[dict],
                      override: str | None = None) -> tuple[str, set[str], set[str]]:
    """Return (head, eligible non-author approvers, self-approvers)."""
    head = head_sha(pr, override)
    excluded = authors(pr, commits)
    latest = latest_reviews(reviews)
    approved = {
        login for login, review in latest.items()
        if review.get("state") == "APPROVED" and review.get("commit_id") == head
    }
    return head, approved - excluded, approved & excluded


def evidence_app(path: Path = EVIDENCE_CONFIG) -> str | None:
    """The App login allowed to attest agent evidence; None when not configured."""
    if not path.exists():
        return None
    cfg = _read_json(str(path))
    login = cfg.get("login") if isinstance(cfg, dict) else None
    if not isinstance(login, str) or not login.endswith("[bot]"):
        raise core.GateError(f"{path.name} must name an App login ending in [bot]")
    return login.lower()


def is_agent(name: str) -> bool:
    """True for ``Role <agent-id>``. A GitHub login cannot hold a space or ``<``,
    so an agent name is never mistaken for a login."""
    return bool(_AGENT.match(name))


def evidence_marker(receipt: dict) -> str:
    """The one line an attestation must contain for *receipt*."""
    return (f"verification-evidence: v1 commit={receipt['commit']} "
            f"verdict={receipt['verdict']} receipt-sha256={core.receipt_digest(receipt)}")


def attestation_reason(app: str, receipt: dict, sha: str, reviews: list[dict]) -> str | None:
    """None when *app* attested exactly *receipt* on *sha*, else the reason."""
    rows: list[tuple[str, int, str, list[str]]] = []
    for index, review in enumerate(reviews):
        user = review.get("user")
        if not _is_bot(user) or _login(user) != app or review.get("commit_id") != sha:
            continue
        markers = [line.strip() for line in str(review.get("body") or "").splitlines()
                   if line.startswith("verification-evidence:")]
        state = str(review.get("state"))
        if markers or state == "CHANGES_REQUESTED":
            rows.append((review.get("submitted_at") or "", index, state, markers))
    if not rows:
        return f"no evidence attestation by {app} on {sha[:12]}"
    _when, _index, state, markers = max(rows)
    if state != "COMMENTED":
        return f"the latest {app} review on {sha[:12]} is {state}, not a COMMENTED attestation"
    if len(markers) != 1 or not _MARKER.match(markers[0]):
        return f"the latest {app} attestation on {sha[:12]} is malformed"
    if markers[0] != evidence_marker(receipt):
        return (f"the receipt for {sha[:12]} is not the one {app} attested; "
                f"it was changed after the attestation, or never attested")
    return None


def latest_pass(store: str | Path, head: str, repo: str | Path | None = None) -> dict:
    """The latest PASS receipt for *head* in *store*, with its verifier.

    With *repo*, the receipt's ``artifacts_sha256`` must equal the head tree's
    hash, so a receipt that names the head commit but a different tree is refused
    even when this program is run without check.py (the tree binding lives here
    too, not only in check.py).
    """
    receipts = core.load_receipts(store)
    passes = [
        (path, obj) for path, obj in receipts
        if "_invalid" not in obj and obj.get("commit") == head
        and obj.get("verdict") in PASS_VERDICTS
    ]
    invalid = [(p, o) for p, o in receipts if "_invalid" in o]
    if invalid:
        raise core.GateError(f"unreadable receipt {invalid[0][0].name}: {invalid[0][1]['_invalid']}")
    if not passes:
        raise core.GateError(f"no PASS receipt for {head[:12]} in {store}")
    latest = max(passes, key=lambda po: (po[1].get("timestamp") or "", po[0].name))[1]
    if repo is not None:
        tree = core.artifacts_sha256(repo, head)
        if latest["artifacts_sha256"] != tree:
            raise core.GateError(
                f"the PASS receipt for {head[:12]} names tree "
                f"{latest['artifacts_sha256'][:12]}, not the head tree {tree[:12]}"
            )
    return latest


def receipt_verifier(store: str | Path, head: str, repo: str | Path | None = None) -> str:
    """The verifier of the latest PASS receipt for *head* in *store*."""
    return latest_pass(store, head, repo)["verifier"].strip()


def _evaluate_two_facts(app: str, receipt: dict | None, sha: str, eligible: set[str],
                        excluded: set[str], reviews: list[dict]) -> tuple[int, str]:
    """Agent evidence attested by *app*, and a separate human approval."""
    if receipt is None or receipt.get("commit") != sha:
        raise core.GateError("the receipt for the exact head is required with an evidence App")
    who = receipt["verifier"].strip()
    if not is_agent(who):
        return core.EXIT_NO_APPROVAL, (
            f"the receipt for {sha[:12]} names {who!r}; it must name the agent that produced "
            f"the evidence ('Role <agent-id>'), because a human approves on GitHub instead"
        )
    if app in excluded:
        return core.EXIT_NO_APPROVAL, f"{app} is an author of {sha[:12]} and cannot attest it"
    reason = attestation_reason(app, receipt, sha, reviews)
    if reason is not None:
        return core.EXIT_NO_APPROVAL, reason
    if not eligible:
        return core.EXIT_NO_APPROVAL, (
            f"evidence by {who!r} is attested on {sha[:12]}, but there is no authenticated "
            f"non-author approval by a person on this exact revision"
        )
    return core.EXIT_OK, (
        f"evidence on {sha[:12]} by {who!r}, attested by {app}; separately approved by "
        f"{', '.join(sorted(eligible))}, who is not an author"
    )


def evaluate(
    pr: dict,
    reviews: list[dict],
    commits: list[dict],
    reviewer: str | None = None,
    head: str | None = None,
    app: str | None = None,
    receipt: dict | None = None,
) -> tuple[int, str]:
    """Return (exit code, reason). Exit 0 only with an eligible approval.

    With *app*, the receipt is agent evidence and needs that App's attestation
    IN ADDITION to the human approval; neither stands in for the other.
    """
    if not isinstance(pr, dict) or not isinstance(pr.get("user"), dict):
        raise core.GateError("--pr must be a pull_request object with a user")
    sha, eligible, self_approved = approvals_on_head(pr, reviews, commits, head)
    who = reviewer.strip().lower() if isinstance(reviewer, str) and reviewer.strip() else None
    if who is None:
        raise core.GateError("a verifier is required (--reviewer or --receipt-store)")

    unlinked = unattributed_authors(commits)
    if unlinked:
        return core.EXIT_NO_APPROVAL, (
            f"unattributed change on {sha[:12]}: commit author(s) with no linked "
            f"GitHub account ({', '.join(unlinked)}); a linked human author is required"
        )
    if app is not None:
        return _evaluate_two_facts(app, receipt, sha, eligible, authors(pr, commits), reviews)
    if who in authors(pr, commits):
        return core.EXIT_NO_APPROVAL, (
            f"self-approval refused for {sha[:12]}: the verifier {who!r} is an author "
            f"of this change; one authenticated non-author must approve it"
        )
    if who in self_approved:
        return core.EXIT_NO_APPROVAL, (
            f"self-approval refused for {sha[:12]}: {who!r} approved their own change; "
            f"an author's approval never counts"
        )
    if who not in eligible:
        if eligible:
            return core.EXIT_NO_APPROVAL, (
                f"the verifier {who!r} does not match an approval on {sha[:12]}; "
                f"eligible non-author approvers: {', '.join(sorted(eligible))}"
            )
        return core.EXIT_NO_APPROVAL, (
            f"no authenticated non-author approval on head {sha[:12]}; at least one "
            f"reviewer who is not an author must approve this exact revision"
        )
    return core.EXIT_OK, (
        f"independent approval on {sha[:12]}: {who!r} approved this exact head "
        f"and is not an author"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pr_review.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pr", required=True, help="pull_request object, or the Actions event payload")
    parser.add_argument("--reviews", required=True, help="reviews array from the authenticated API")
    parser.add_argument("--commits", default=None, help="commits array from the authenticated API")
    parser.add_argument("--receipt-store", default=None,
                        help="receipt directory; the PASS receipt for the head names the verifier")
    parser.add_argument("--reviewer", default=None, help="verifier login (overrides --receipt-store)")
    parser.add_argument("--head-sha", default=None, help="head SHA override")
    parser.add_argument("--repo", default=None, help="checkout of the head, so the receipt's tree hash is re-checked")
    args = parser.parse_args(argv)

    try:
        pr = _read_json(args.pr)
        if isinstance(pr, dict) and isinstance(pr.get("pull_request"), dict):
            pr = pr["pull_request"]  # the Actions event payload
        reviews = _rows(_read_json(args.reviews))
        commits = _rows(_read_json(args.commits)) if args.commits else []
        reviewer = args.reviewer
        app = evidence_app()
        receipt = None
        if app is not None:
            if not args.receipt_store:
                raise core.GateError("--receipt-store is required with an evidence App")
            if not args.repo:
                raise core.GateError(
                    "--repo is required with an evidence App, so the receipt's tree is re-checked"
                )
            receipt = latest_pass(args.receipt_store, head_sha(pr, args.head_sha), args.repo)
            reviewer = receipt["verifier"]
        elif reviewer is None:
            if not args.receipt_store:
                raise core.GateError("pass --reviewer or --receipt-store to bind the verifier")
            reviewer = receipt_verifier(args.receipt_store, head_sha(pr, args.head_sha), args.repo)
        code, reason = evaluate(pr, reviews, commits, reviewer, args.head_sha, app, receipt)
    except core.GateError as exc:
        print(f"pr-review: ERROR: {exc}", file=sys.stderr)
        return core.EXIT_ERROR

    print(f"pr-review: {reason}", file=sys.stdout if code == core.EXIT_OK else sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
