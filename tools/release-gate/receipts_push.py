#!/usr/bin/env python3
"""Push derived receipts onto the receipts branch, retrying when two runs race.

Rule 6: a FAIL must be saved even when two runs finish together. This fetches the branch, applies the
receipts on top of its tip, commits, pushes, and verifies the receipt landed on the remote branch.
A rejected push is retried up to ``--attempts`` times, then the step stops red. A FAIL replaces a
PASS for the same commit or tree; a PASS never replaces a FAIL, so the run stops red instead of
erasing a failure.

The remote URL may carry a token. This never prints it.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gate import failhistory  # noqa: E402

_HEX40 = re.compile(r"^[0-9a-fA-F]{40}$")
_VALID_VERDICTS = ("PASS", "PASS+NOTES", "FAIL")


def _git(cwd: str | Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True)


def _branch_name(ref: str, default: str) -> str:
    if ref.startswith("refs/heads/"):
        name = ref[len("refs/heads/") :]
        if name:
            return name
    return default


def _load_existing(work: str | Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for p in sorted(Path(work).glob("*.json")):
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(obj, dict):
            out[str(p)] = obj
    return out


def _load_receipts(receipts: str | Path) -> list[tuple[str, dict]] | None:
    files = sorted(Path(receipts).glob("*.json"))
    if not files:
        print("receipts-push: no receipt files to write", file=sys.stderr)
        return None
    items: list[tuple[str, dict]] = []
    for p in files:
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            print(f"receipts-push: unreadable receipt file {p.name}", file=sys.stderr)
            return None
        if not isinstance(obj, dict):
            print(f"receipts-push: receipt {p.name} is not a JSON object", file=sys.stderr)
            return None
        commit = str(obj.get("commit", ""))
        verdict = obj.get("verdict")
        if not _HEX40.fullmatch(commit) or verdict not in _VALID_VERDICTS:
            print(f"receipts-push: receipt {p.name} has an invalid commit or verdict", file=sys.stderr)
            return None
        items.append((f"{commit[:20]}.json", obj))
    return items


def fail_for(existing: dict[str, dict], commit: str, artifacts: str) -> str | None:
    """The path of an existing FAIL for this commit or this artifact hash, if any."""
    for path, obj in existing.items():
        if obj.get("verdict") != "FAIL":
            continue
        if obj.get("commit") == commit or (artifacts and obj.get("artifacts_sha256") == artifacts):
            return path
    return None


def _apply_loaded(work: str | Path, items: list[tuple[str, dict]], history_ref: str | None = None) -> bool:
    existing = _load_existing(work)
    for filename, obj in items:
        commit = str(obj["commit"])
        verdict = str(obj["verdict"])
        artifacts = str(obj.get("artifacts_sha256", ""))
        if verdict != "FAIL":
            has_tip_fail = fail_for(existing, commit, artifacts) is not None
            has_history_fail = (
                history_ref is not None
                and failhistory.fail_for(str(work), history_ref, commit, artifacts) is not None
            )
            if has_tip_fail or has_history_fail:
                print(f"receipts-push: a FAIL for {commit[:12]} is already recorded;"
                      " refusing to write a PASS", file=sys.stderr)
                return True
        dest = Path(work) / filename
        dest.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")
        existing[str(dest)] = obj
    return False


def apply_receipts(work: str | Path, receipts: str | Path) -> bool:
    """Write each receipt into the checkout. Return True when a PASS was refused or input is invalid.

    A FAIL is written over a PASS for the same commit or tree. A PASS is not written when a FAIL for the
    same commit or tree is already there.
    """
    items = _load_receipts(receipts)
    if items is None:
        return True
    return _apply_loaded(work, items)


def _remote_has_receipts(work: Path, ref: str, items: list[tuple[str, dict]]) -> bool:
    if _git(work, "fetch", "-q", "origin", ref).returncode != 0:
        return False
    for filename, expected in items:
        shown = _git(work, "show", f"FETCH_HEAD:{filename}")
        if shown.returncode != 0:
            return False
        try:
            remote_obj = json.loads(shown.stdout.decode("utf-8", "replace"))
        except ValueError:
            return False
        if not isinstance(remote_obj, dict):
            return False
        if remote_obj.get("commit") != expected["commit"]:
            return False
        if remote_obj.get("artifacts_sha256", "") != expected.get("artifacts_sha256", ""):
            return False
        if remote_obj.get("verdict") != expected["verdict"]:
            return False
    return True


def _retry_delay(attempt: int, base_delay: float, max_delay: float, uniform) -> float:
    cap = min(max_delay, base_delay * (2 ** attempt))
    if cap <= 0:
        return 0.0
    return float(uniform(cap / 2.0, cap))


def _try_push_once(
    work: Path,
    remote: str,
    ref: str,
    local_branch: str,
    local_ref: str,
    items: list[tuple[str, dict]],
    before_push,
) -> str:
    if _git(work, "init", "-q").returncode != 0:
        return "retry"
    if _git(work, "remote", "add", "origin", remote).returncode != 0:
        return "retry"
    ls = _git(work, "ls-remote", "--refs", "origin", ref)
    if ls.returncode != 0:
        return "retry"
    has_ref = bool(ls.stdout.strip())
    if has_ref:
        if _git(work, "fetch", "-q", "origin", ref).returncode != 0:
            return "retry"
        if _git(work, "checkout", "-q", "-B", local_branch, "FETCH_HEAD").returncode != 0:
            return "retry"
        pre_head_proc = _git(work, "rev-parse", "HEAD")
        if pre_head_proc.returncode != 0:
            return "retry"
        pre_head = pre_head_proc.stdout.decode("utf-8", "replace").strip()
    else:
        if _git(work, "checkout", "-q", "--orphan", local_branch).returncode != 0:
            return "retry"
        pre_head = ""
    if _apply_loaded(work, items, history_ref=local_ref if has_ref else None):
        return "refused"
    if _git(work, "config", "user.name", "openbotgit[bot]").returncode != 0:
        return "retry"
    if _git(work, "config", "user.email", "335604065+openbotgit[bot]@users.noreply.github.com").returncode != 0:
        return "retry"
    if _git(work, "add", "-A").returncode != 0:
        return "retry"
    if has_ref:
        diff = _git(work, "diff", "--cached", "--quiet")
        if diff.returncode == 0:
            if _remote_has_receipts(work, ref, items):
                return "ok"
            return "retry"
        if diff.returncode != 1:
            return "retry"
    if _git(work, "commit", "-q", "-m", "receipt").returncode != 0:
        return "retry"
    post_head_proc = _git(work, "rev-parse", "HEAD")
    if post_head_proc.returncode != 0:
        return "retry"
    post_head = post_head_proc.stdout.decode("utf-8", "replace").strip()
    if not post_head or post_head == pre_head:
        return "retry"
    if before_push is not None:
        before_push()
    if _git(work, "push", "-q", "origin", f"HEAD:{ref}").returncode != 0:
        return "retry"
    if _remote_has_receipts(work, ref, items):
        return "ok"
    return "retry"


def push_with_retry(
    remote: str,
    ref: str,
    receipts: str | Path,
    attempts: int = 10,
    branch: str = "verification-receipts",
    before_push=None,
    sleep=time.sleep,
    uniform=random.uniform,
    base_delay: float = 0.1,
    max_delay: float = 5.0,
) -> int:
    """Fetch, apply, commit, push, and verify remote state; retry on race with backoff. Return 0 ok, 1 red."""
    items = _load_receipts(receipts)
    if items is None or attempts < 1:
        return 1
    local_branch = _branch_name(ref, branch)
    local_ref = f"refs/heads/{local_branch}"
    for attempt in range(attempts):
        work = Path(tempfile.mkdtemp(prefix="receipts-"))
        try:
            outcome = _try_push_once(work, remote, ref, local_branch, local_ref, items, before_push)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        if outcome == "ok":
            return 0
        if outcome == "refused":
            return 1
        if attempt + 1 < attempts:
            delay = _retry_delay(attempt, base_delay, max_delay, uniform)
            if delay > 0:
                sleep(delay)
    print("receipts-push: failed to save receipts on the remote branch", file=sys.stderr)
    return 1


def verify_no_fail(remote: str, ref: str, receipts: str | Path, commit: str | None = None) -> int:
    """Re-fetch the receipts branch and refuse if any FAIL exists for the commit or artifact hash."""
    items = _load_receipts(receipts)
    if items is None:
        return 1
    if commit is not None:
        if not _HEX40.fullmatch(commit):
            print("receipts-push: invalid commit for re-read verification", file=sys.stderr)
            return 1
        if not any(obj["commit"] == commit for _, obj in items):
            print("receipts-push: no staged receipt matches the live head commit", file=sys.stderr)
            return 1
    for _, obj in items:
        artifacts = obj.get("artifacts_sha256")
        if not isinstance(artifacts, str) or not artifacts:
            print("receipts-push: receipt is missing artifacts_sha256", file=sys.stderr)
            return 1
    work = Path(tempfile.mkdtemp(prefix="receipts-verify-"))
    try:
        if _git(work, "init", "-q").returncode != 0:
            print("receipts-push: failed to initialize re-read checkout", file=sys.stderr)
            return 1
        if _git(work, "fetch", "-q", "--no-tags", remote, f"+{ref}:{ref}").returncode != 0:
            print("receipts-push: failed to re-read receipts branch", file=sys.stderr)
            return 1
        for _, obj in items:
            item_commit = str(obj["commit"])
            item_artifacts = str(obj["artifacts_sha256"])
            try:
                hit = failhistory.fail_for(str(work), ref, item_commit, item_artifacts)
            except Exception:
                print("receipts-push: failed to inspect receipts history", file=sys.stderr)
                return 1
            if hit is not None:
                print(
                    f"receipts-push: a FAIL for {item_commit[:12]} is already recorded; refusing PASS",
                    file=sys.stderr,
                )
                return 1
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--remote", required=True, help="the receipts branch remote (may carry a token)")
    p.add_argument("--ref", default="refs/heads/verification-receipts")
    p.add_argument("--receipts", required=True, type=Path, help="the folder of derived receipts to write")
    p.add_argument("--attempts", type=int, default=10)
    p.add_argument(
        "--verify-no-fail",
        action="store_true",
        help="re-fetch the remote receipts branch and fail if a FAIL exists for the receipt",
    )
    p.add_argument("--commit", default=None, help="expected head commit SHA when using --verify-no-fail")
    a = p.parse_args(argv)
    if a.verify_no_fail:
        return verify_no_fail(a.remote, a.ref, a.receipts, commit=a.commit)
    return push_with_retry(a.remote, a.ref, a.receipts, a.attempts)


if __name__ == "__main__":
    sys.exit(main())
