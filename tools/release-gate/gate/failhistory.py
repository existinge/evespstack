"""FAIL is permanent.

Rule 6: before any PASS, read the FULL history of ``refs/heads/verification-receipts``, not just its
tip. A failed test writes a FAIL; an outage writes nothing. Deleting the FAIL file in a later commit
must not erase it (row N7), so we walk every commit that ever touched the receipts branch and collect
each FAIL it names. The ref is always fully qualified (rule 13).

Riemann's PR #13 finding 3 (fixed here):
  * live receipts sit at the TOP LEVEL of the branch, not under ``receipts/``; every JSON at any depth
    is read now;
  * they carry ``artifacts_sha256``, not ``tree``; the match key is the artifact hash;
  * a workflow checkout only has ``refs/remotes/origin/...``, and a missing ref returned "no history"
    (a silent clean). The full ref is fetched first, and a ref that is still missing is a REFUSAL.
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass

from .errors import Refusal

SHORT_REF = "refs/heads/verification-receipts"


@dataclass(frozen=True)
class Verdict:
    commit: str
    artifacts_sha256: str  # the live key (rule 6); empty when the record predates the field
    verdict: str  # "PASS" or "FAIL"
    method: str
    path: str  # where on the branch it was found, for the log line


def _git(repo: str, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", "-C", repo, *args], capture_output=True)


def resolve_ref(repo: str, ref: str) -> str:
    """Return the ref to walk, fetching it fully if only a remote-tracking ref exists.

    A missing ref is a REFUSAL, not a clean history: without the branch there is no evidence that a
    FAIL never happened, so a PASS cannot be claimed (finding 3).
    """
    if _git(repo, "rev-parse", "--verify", "--quiet", ref).returncode == 0:
        return ref
    # a workflow checkout only has refs/remotes/origin/<branch>; fetch the full ref first
    short = ref[len("refs/heads/") :] if ref.startswith("refs/heads/") else ref
    _git(repo, "fetch", "--no-tags", "origin", f"+{ref}:{ref}")
    if _git(repo, "rev-parse", "--verify", "--quiet", ref).returncode == 0:
        return ref
    remote = f"refs/remotes/origin/{short}"
    if _git(repo, "rev-parse", "--verify", "--quiet", remote).returncode == 0:
        return remote
    raise Refusal("E_RECEIPTS_MISSING", f"{ref} is absent and could not be fetched")


def _json_files(repo: str, ref: str) -> list[str]:
    """Every JSON file in the branch's tip tree, at ANY depth (finding 3)."""
    out = _git(repo, "ls-tree", "-r", "--name-only", ref)
    if out.returncode != 0:
        return []
    return [p for p in out.stdout.decode("utf-8", "replace").splitlines() if p.endswith(".json")]


def _show(repo: str, commit: str, path: str) -> str | None:
    out = _git(repo, "show", f"{commit}:{path}")
    return out.stdout.decode("utf-8", "replace") if out.returncode == 0 else None


def _parse(text: str, path: str) -> Verdict | None:
    try:
        data = json.loads(text)
    except ValueError:
        return None
    commit = data.get("commit")
    verdict = data.get("verdict")
    if not isinstance(commit, str) or verdict not in ("PASS", "FAIL"):
        return None
    # the live key is artifacts_sha256; `tree` is read only as a legacy fallback
    artifacts = data.get("artifacts_sha256")
    if not isinstance(artifacts, str):
        tree = data.get("tree")
        artifacts = tree if isinstance(tree, str) else ""
    return Verdict(commit=commit, artifacts_sha256=artifacts, verdict=verdict,
                   method=str(data.get("method", "")), path=path)


def history(repo: str, ref: str) -> list[Verdict]:
    """Every verdict ever recorded on the receipts branch, across all its commits and depths."""
    ref = resolve_ref(repo, ref)
    commits = [c for c in _git(repo, "log", "--format=%H", ref).stdout.decode().split() if c]
    verdicts: list[Verdict] = []
    by_path: dict[str, Verdict] = {}
    for commit in commits:
        # read the whole tree of this commit, so a FAIL is found at any depth
        out = _git(repo, "ls-tree", "-r", "--name-only", commit)
        paths = [p for p in out.stdout.decode("utf-8", "replace").splitlines() if p.endswith(".json")]
        for path in paths:
            text = _show(repo, commit, path)
            if text is None:
                continue
            parsed = _parse(text, path)
            if parsed is not None:
                # dedupe on commit+artifact: the same record seen from several commits is one verdict
                by_path[f"{parsed.commit}:{parsed.artifacts_sha256}:{parsed.verdict}"] = parsed
    verdicts = list(by_path.values())
    return verdicts


def fail_for(repo: str, ref: str, commit: str, artifacts_sha256: str) -> Verdict | None:
    """The first FAIL ever recorded for this commit or this artifact hash, if any. Rule 6."""
    for verdict in history(repo, ref):
        if verdict.verdict != "FAIL":
            continue
        if verdict.commit == commit or (artifacts_sha256 and verdict.artifacts_sha256 == artifacts_sha256):
            return verdict
    return None


def refuse_if_failed(repo: str, ref: str, commit: str, artifacts_sha256: str) -> None:
    hit = fail_for(repo, ref, commit, artifacts_sha256)
    if hit is not None:
        raise Refusal("E_FAIL_HISTORY",
                      f"{hit.commit[:12]} was recorded FAIL ({hit.method or 'unknown method'})")
