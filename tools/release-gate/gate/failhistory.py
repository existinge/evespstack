"""FAIL is permanent.

Rule 6: before any PASS, read the FULL history of ``refs/heads/verification-receipts``, not just its
tip. A failed test writes a FAIL; an outage writes nothing. Deleting the FAIL file in a later commit
must not erase it (row N7), so we walk every commit that ever touched the receipts branch and collect
each FAIL by the commit and tree it names. The ref is always fully qualified (rule 13); a short name
could resolve to a different ref in a different clone.
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass

from .errors import Refusal

RECEIPT_GLOB = "receipts/*.json"


@dataclass(frozen=True)
class Verdict:
    commit: str
    tree: str
    verdict: str  # "PASS" or "FAIL"
    method: str


def _git(repo: str, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", "-C", repo, *args], capture_output=True)


def _receipt_files(repo: str, ref: str, commit: str) -> list[str]:
    out = _git(repo, "ls-tree", "-r", "--name-only", commit, "--", "receipts")
    if out.returncode != 0:
        return []
    return [line for line in out.stdout.decode("utf-8", "replace").splitlines() if line.endswith(".json")]


def _show(repo: str, commit: str, path: str) -> str | None:
    out = _git(repo, "show", f"{commit}:{path}")
    return out.stdout.decode("utf-8", "replace") if out.returncode == 0 else None


def _parse(text: str) -> Verdict | None:
    try:
        data = json.loads(text)
    except ValueError:
        return None
    commit = data.get("commit")
    verdict = data.get("verdict")
    if not isinstance(commit, str) or verdict not in ("PASS", "FAIL"):
        return None
    return Verdict(
        commit=commit,
        tree=str(data.get("tree", "")),
        verdict=verdict,
        method=str(data.get("method", "")),
    )


def history(repo: str, ref: str) -> list[Verdict]:
    """Every verdict ever recorded on the receipts branch, across all its commits.

    A missing ref is not an error here: it is simply no history, and the caller refuses for the
    absence of a receipt (E_NO_RECEIPT) rather than pretending the branch is clean.
    """
    exists = _git(repo, "rev-parse", "--verify", "--quiet", ref)
    if exists.returncode != 0:
        return []
    log = _git(repo, "log", "--format=%H", ref)
    commits = [c for c in log.stdout.decode().split() if c]
    verdicts: list[Verdict] = []
    for commit in commits:
        for path in _receipt_files(repo, ref, commit):
            text = _show(repo, commit, path)
            if text is None:
                continue
            parsed = _parse(text)
            if parsed is not None:
                verdicts.append(parsed)
    return verdicts


def fail_for(repo: str, ref: str, commit: str, tree: str) -> Verdict | None:
    """The first FAIL ever recorded for this commit or this tree, if any. Rule 6."""
    for verdict in history(repo, ref):
        if verdict.verdict != "FAIL":
            continue
        if verdict.commit == commit or (tree and verdict.tree == tree):
            return verdict
    return None


def refuse_if_failed(repo: str, ref: str, commit: str, tree: str) -> None:
    hit = fail_for(repo, ref, commit, tree)
    if hit is not None:
        raise Refusal("E_FAIL_HISTORY", f"{hit.commit[:12]} was recorded FAIL ({hit.method or 'unknown method'})")
