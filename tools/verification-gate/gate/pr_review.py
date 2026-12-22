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
  * the PASS receipt's ``verifier`` must be one of the eligible non-author
    approvers, so the receipt is bound to the independent approval;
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
        if not login:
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


def receipt_verifier(store: str | Path, head: str) -> str:
    """The verifier of the latest PASS receipt for *head* in *store*."""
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
    _path, latest = max(passes, key=lambda po: (po[1].get("timestamp") or "", po[0].name))
    verifier = latest.get("verifier")
    if not isinstance(verifier, str) or not verifier.strip():
        raise core.GateError(f"receipt for {head[:12]} has no verifier")
    return verifier.strip()


def evaluate(
    pr: dict,
    reviews: list[dict],
    commits: list[dict],
    reviewer: str | None = None,
    head: str | None = None,
) -> tuple[int, str]:
    """Return (exit code, reason). Exit 0 only with an eligible approval."""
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
    args = parser.parse_args(argv)

    try:
        pr = _read_json(args.pr)
        if isinstance(pr, dict) and isinstance(pr.get("pull_request"), dict):
            pr = pr["pull_request"]  # the Actions event payload
        reviews = _rows(_read_json(args.reviews))
        commits = _rows(_read_json(args.commits)) if args.commits else []
        reviewer = args.reviewer
        if reviewer is None:
            if not args.receipt_store:
                raise core.GateError("pass --reviewer or --receipt-store to bind the verifier")
            reviewer = receipt_verifier(args.receipt_store, head_sha(pr, args.head_sha))
        code, reason = evaluate(pr, reviews, commits, reviewer, args.head_sha)
    except core.GateError as exc:
        print(f"pr-review: ERROR: {exc}", file=sys.stderr)
        return core.EXIT_ERROR

    print(f"pr-review: {reason}", file=sys.stdout if code == core.EXIT_OK else sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
