#!/usr/bin/env python3
"""Tests for the independent-approval rule on the pull request path.

Run:
  uv run --no-project python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GATE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GATE_DIR))

from gate import core, pr_review  # noqa: E402

HEAD = "a" * 40
OLD = "b" * 40
AUTHOR = "eve-cos"
REVIEWER = "sre"


def pr(author: str = AUTHOR, head: str = HEAD) -> dict:
    return {"user": {"login": author}, "head": {"sha": head}}


def review(login: str, state: str = "APPROVED", commit_id: str = HEAD,
           when: str = "2026-01-01T00:00:00Z") -> dict:
    return {"user": {"login": login}, "state": state, "commit_id": commit_id,
            "submitted_at": when}


def commit(login: str) -> dict:
    return {"author": {"login": login}, "committer": {"login": login},
            "commit": {"author": {"name": login}, "committer": {"name": login}}}


class PrReviewTests(unittest.TestCase):
    def evaluate(self, reviews: list[dict], commits: list[dict] | None = None,
                 reviewer: str | None = REVIEWER, pr_obj: dict | None = None) -> tuple[int, str]:
        return pr_review.evaluate(pr_obj or pr(), reviews, commits or [], reviewer)

    # -- the rule holds ----------------------------------------------------

    def test_non_author_approval_on_the_exact_head_passes(self) -> None:
        code, reason = self.evaluate([review(REVIEWER)])
        self.assertEqual(code, core.EXIT_OK)
        self.assertIn("independent approval", reason)

    def test_approval_on_an_older_commit_is_stale(self) -> None:
        code, reason = self.evaluate([review(REVIEWER, commit_id=OLD)])
        self.assertEqual(code, core.EXIT_NO_APPROVAL, reason)
        self.assertIn("no authenticated non-author approval", reason)

    def test_a_later_changes_requested_supersedes_an_approval(self) -> None:
        code, reason = self.evaluate([
            review(REVIEWER, when="2026-01-01T00:00:00Z"),
            review(REVIEWER, state="CHANGES_REQUESTED", when="2026-01-02T00:00:00Z"),
        ])
        self.assertEqual(code, core.EXIT_NO_APPROVAL, reason)

    def test_a_dismissed_review_is_not_an_approval(self) -> None:
        code, reason = self.evaluate([review(REVIEWER, state="DISMISSED")])
        self.assertEqual(code, core.EXIT_NO_APPROVAL, reason)

    # -- self-approval is refused -----------------------------------------

    def test_author_cannot_approve_their_own_change(self) -> None:
        code, reason = self.evaluate([review(AUTHOR)], reviewer=AUTHOR)
        self.assertEqual(code, core.EXIT_NO_APPROVAL, reason)
        self.assertIn("self-approval refused", reason)

    def test_author_approval_never_counts_for_anyone_else(self) -> None:
        # The only approval is by an author; a receipt naming another verifier
        # must not borrow it.
        code, reason = self.evaluate([review(AUTHOR)], reviewer=REVIEWER)
        self.assertEqual(code, core.EXIT_NO_APPROVAL, reason)
        self.assertIn("no authenticated non-author approval", reason)

    def test_a_commit_author_is_also_excluded(self) -> None:
        code, reason = self.evaluate(
            [review("co-author")], commits=[commit("co-author")], reviewer="co-author"
        )
        self.assertEqual(code, core.EXIT_NO_APPROVAL, reason)
        self.assertIn("self-approval refused", reason)

    def test_a_bot_review_never_counts_as_the_human_approval(self) -> None:
        bot = {"user": {"login": "some-other-agent[bot]", "type": "Bot"},
               "state": "APPROVED", "commit_id": HEAD,
               "submitted_at": "2026-01-01T00:00:00Z"}
        code, reason = self.evaluate([bot], reviewer="some-other-agent[bot]")
        self.assertEqual(code, core.EXIT_NO_APPROVAL, reason)
        self.assertIn("no authenticated non-author approval", reason)

    def test_an_unlinked_commit_author_is_refused(self) -> None:
        unlinked = [{
            "author": None, "committer": None,
            "commit": {"author": {"name": "forge", "email": "forge@openbot.local"},
                       "committer": {"name": "forge", "email": "forge@openbot.local"}},
        }]
        code, reason = self.evaluate([review("accomplice")], commits=unlinked,
                                     reviewer="accomplice")
        self.assertEqual(code, core.EXIT_NO_APPROVAL, reason)
        self.assertIn("no linked GitHub account", reason)

    # -- the receipt's verifier must be the approver ----------------------

    def test_verifier_must_match_an_eligible_approver(self) -> None:
        code, reason = self.evaluate([review(REVIEWER)], reviewer="someone-else")
        self.assertEqual(code, core.EXIT_NO_APPROVAL, reason)
        self.assertIn("does not match an approval", reason)

    def test_receipt_store_supplies_the_verifier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)
            obj = {
                "schema": core.SCHEMA, "repo": "x", "commit": HEAD,
                "verifier": REVIEWER, "method": "review", "timestamp": "2026-01-01T00:00:00Z",
                "verdict": "PASS", "artifacts_sha256": "0" * 64, "proof": [], "notes": "",
            }
            (store / f"{HEAD}.json").write_text(json.dumps(obj), encoding="utf-8")
            self.assertEqual(pr_review.receipt_verifier(store, HEAD), REVIEWER)

    # -- the CLI (what CI runs) -------------------------------------------

    def run_cli(self, tmp: Path, reviews: list[dict], commits: list[dict] | None,
                reviewer: str | None = REVIEWER, event: bool = False) -> subprocess.CompletedProcess[str]:
        pr_path = tmp / "pr.json"
        pr_path.write_text(json.dumps({"pull_request": pr()} if event else pr()), encoding="utf-8")
        reviews_path = tmp / "reviews.json"
        reviews_path.write_text(json.dumps([reviews]), encoding="utf-8")  # a page
        tool_without_evidence_app = tmp / "tool"
        shutil.copytree(GATE_DIR / "gate", tool_without_evidence_app / "gate",
                        ignore=shutil.ignore_patterns("__pycache__"))
        args = [sys.executable, str(tool_without_evidence_app / "gate" / "pr_review.py"), "--pr", str(pr_path), "--reviews", str(reviews_path)]
        if commits is not None:
            commits_path = tmp / "commits.json"
            commits_path.write_text(json.dumps(commits), encoding="utf-8")
            args += ["--commits", str(commits_path)]
        if reviewer is not None:
            args += ["--reviewer", reviewer]
        return subprocess.run(args, capture_output=True, text=True)

    def test_cli_passes_a_non_author_approval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_cli(Path(tmp), [review(REVIEWER)], [commit(AUTHOR)], event=True)
            self.assertEqual(r.returncode, core.EXIT_OK, r.stderr)
            self.assertIn("independent approval", r.stdout)

    def test_cli_refuses_self_approval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_cli(Path(tmp), [review(AUTHOR)], [commit(AUTHOR)], reviewer=AUTHOR)
            self.assertEqual(r.returncode, core.EXIT_NO_APPROVAL, r.stderr)
            self.assertIn("self-approval refused", r.stderr)

    def test_cli_needs_a_verifier_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_cli(Path(tmp), [review(REVIEWER)], None, reviewer=None)
            self.assertEqual(r.returncode, core.EXIT_ERROR, r.stderr)
            self.assertIn("--reviewer or --receipt-store", r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
