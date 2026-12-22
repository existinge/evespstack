#!/usr/bin/env python3
"""Tests: agent evidence and the human approval are two separate facts.

Run:
  uv run --no-project python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GATE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GATE_DIR))

from gate import core, pr_review, publish_evidence  # noqa: E402

HEAD = "a" * 40
OLD = "b" * 40
APP = "eveverifier[bot]"
AGENT = "Security Reviewer <agent-b990e5da-903b-4b53-b30e-04e2c0e9b1bb>"
PR = {"user": {"login": "builder[bot]"}, "head": {"sha": HEAD}}


def receipt(verifier: str = AGENT, commit: str = HEAD, verdict: str = "PASS") -> dict:
    return {
        "schema": core.SCHEMA, "repo": "x", "commit": commit, "verifier": verifier,
        "method": "review", "timestamp": "2026-01-01T00:00:00Z", "verdict": verdict,
        "artifacts_sha256": "0" * 64, "proof": [], "notes": "",
    }


def human(login: str = "eve", state: str = "APPROVED", commit_id: str = HEAD) -> dict:
    return {"user": {"login": login, "type": "User"}, "state": state,
            "commit_id": commit_id, "submitted_at": "2026-01-01T02:00:00Z", "body": ""}


def attest(rec: dict | None = None, login: str = APP, kind: str = "Bot", state: str = "COMMENTED",
           commit_id: str = HEAD, when: str = "2026-01-01T01:00:00Z", body: str | None = None) -> dict:
    return {"user": {"login": login, "type": kind}, "state": state, "commit_id": commit_id,
            "submitted_at": when,
            "body": pr_review.evidence_marker(rec or receipt()) if body is None else body}


class TwoFactsTests(unittest.TestCase):
    def run_rule(self, reviews: list[dict], rec: dict | None = None,
                 pr: dict | None = None) -> tuple[int, str]:
        rec = rec or receipt()
        return pr_review.evaluate(pr or PR, reviews, [], rec["verifier"], None, APP, rec)

    def refused(self, reviews: list[dict], text: str, rec: dict | None = None,
                pr: dict | None = None) -> None:
        code, reason = self.run_rule(reviews, rec, pr)
        self.assertEqual(code, core.EXIT_NO_APPROVAL, reason)
        self.assertIn(text, reason)

    def test_attested_evidence_plus_a_human_approval_passes(self) -> None:
        code, reason = self.run_rule([attest(), human()])
        self.assertEqual(code, core.EXIT_OK, reason)
        self.assertIn("separately approved by eve", reason)

    def test_evidence_without_a_human_approval_is_refused(self) -> None:
        self.refused([attest()], "no authenticated non-author approval by a person")

    def test_a_human_approval_without_evidence_is_refused(self) -> None:
        self.refused([human()], "no evidence attestation")

    def test_a_receipt_relabelled_to_the_approver_is_refused(self) -> None:
        self.refused([attest(), human()], "must name the agent", receipt(verifier="eve"))

    def test_a_receipt_changed_after_the_attestation_is_refused(self) -> None:
        other = receipt(verifier="QA Tester <agent-a9a6f735>")
        self.refused([attest(), human()], "is not the one", other)

    def test_the_app_can_never_be_the_approver(self) -> None:
        self.refused([attest(), attest(state="APPROVED", when="2026-01-01T03:00:00Z")],
                     "not a COMMENTED attestation")
        self.refused([attest(), human(login="other[bot]") | {"user": {"login": "o[bot]", "type": "Bot"}}],
                     "no authenticated non-author approval by a person")

    def test_only_the_configured_app_can_attest(self) -> None:
        self.refused([attest(login="builder[bot]"), human()], "no evidence attestation")
        self.refused([attest(kind="User"), human()], "no evidence attestation")

    def test_an_attestation_or_approval_of_another_commit_is_stale(self) -> None:
        self.refused([attest(commit_id=OLD), human()], "no evidence attestation")
        self.refused([attest(), human(commit_id=OLD)], "no authenticated non-author approval")

    def test_a_later_objection_by_the_app_blocks(self) -> None:
        later = attest(state="CHANGES_REQUESTED", when="2026-01-01T03:00:00Z", body="found a defect")
        self.refused([attest(), later, human()], "CHANGES_REQUESTED")

    def test_a_malformed_or_doubled_marker_is_refused(self) -> None:
        line = pr_review.evidence_marker(receipt())
        self.refused([attest(body=line + "\n" + line), human()], "malformed")
        self.refused([attest(body="verification-evidence: v1 looks good"), human()], "malformed")

    def test_the_author_cannot_approve_and_the_app_cannot_attest_its_own_change(self) -> None:
        self.refused([attest(), human()], "no authenticated non-author approval",
                     pr={"user": {"login": "eve"}, "head": {"sha": HEAD}})
        self.refused([attest(), human()], "cannot attest it",
                     pr={"user": {"login": APP}, "head": {"sha": HEAD}})

    def test_the_digest_ignores_layout_but_not_values(self) -> None:
        again = json.loads(json.dumps(receipt(), indent=8))
        self.assertEqual(core.receipt_digest(again), core.receipt_digest(receipt()))
        self.assertNotEqual(core.receipt_digest(receipt("eve")), core.receipt_digest(receipt()))


class PublisherTests(unittest.TestCase):
    def test_the_review_is_a_comment_and_the_gate_accepts_its_marker(self) -> None:
        payload = publish_evidence.review_payload(receipt())
        self.assertEqual(payload["event"], "COMMENT")
        self.assertEqual(payload["commit_id"], HEAD)
        self.assertIsNone(pr_review.attestation_reason(
            APP, receipt(), HEAD, [attest(body=payload["body"])]))

    def test_it_refuses_to_publish_in_a_persons_name(self) -> None:
        with self.assertRaisesRegex(core.GateError, "never published in a person's name"):
            publish_evidence.review_payload(receipt(verifier="eve"))


class ConfigTests(unittest.TestCase):
    def test_this_repo_names_the_app(self) -> None:
        self.assertEqual(pr_review.evidence_app(), APP)

    def test_a_broken_config_is_an_error_not_a_downgrade(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "evidence-app.json"
            bad.write_text('{"login": "eve"}', encoding="utf-8")
            with self.assertRaises(core.GateError):
                pr_review.evidence_app(bad)

    def test_the_cli_enforces_the_app_and_reviewer_cannot_skip_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            repo = d / "repo"
            repo.mkdir()
            git = ["git", "-C", str(repo)]
            for args in (["init", "-q"], ["config", "user.email", "a@b.c"],
                         ["config", "user.name", "t"]):
                subprocess.run([*git, *args], check=True, capture_output=True)
            (repo / "f.txt").write_text("x\n")
            subprocess.run([*git, "add", "f.txt"], check=True, capture_output=True)
            subprocess.run([*git, "commit", "-q", "-m", "one"], check=True, capture_output=True)
            sha = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
            rec = receipt(commit=sha)
            rec["artifacts_sha256"] = core.artifacts_sha256(repo, sha)
            (d / "store").mkdir()
            (d / "store" / f"{sha}.json").write_text(json.dumps(rec), encoding="utf-8")
            (d / "pr.json").write_text(
                json.dumps({"user": {"login": "builder[bot]"}, "head": {"sha": sha}}), encoding="utf-8")

            def cli(reviews: list[dict], *extra: str) -> subprocess.CompletedProcess[str]:
                (d / "reviews.json").write_text(json.dumps([reviews]), encoding="utf-8")
                return subprocess.run(
                    [sys.executable, str(GATE_DIR / "gate" / "pr_review.py"), "--pr", str(d / "pr.json"),
                     "--reviews", str(d / "reviews.json"), "--repo", str(repo), *extra],
                    capture_output=True, text=True)

            store = ("--receipt-store", str(d / "store"))
            self.assertEqual(
                cli([attest(rec=rec, commit_id=sha), human(commit_id=sha)], *store).returncode, core.EXIT_OK)
            self.assertEqual(
                cli([human(commit_id=sha)], *store, "--reviewer", "eve").returncode, core.EXIT_NO_APPROVAL)
            self.assertEqual(cli([human(commit_id=sha)], "--reviewer", "eve").returncode, core.EXIT_ERROR)


if __name__ == "__main__":
    unittest.main(verbosity=2)
