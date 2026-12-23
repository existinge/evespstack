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
import re
import shutil
import subprocess
import sys
import tempfile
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


def push_with_retry(
    remote: str, ref: str, receipts: str | Path, attempts: int = 5, branch: str = "verification-receipts",
    before_push=None,
) -> int:
    """Fetch, apply, commit, push, and verify remote state; retry on race. Return 0 on success, 1 red."""
    items = _load_receipts(receipts)
    if items is None or attempts < 1:
        return 1
    local_branch = _branch_name(ref, branch)
    local_ref = f"refs/heads/{local_branch}"
    for _ in range(attempts):
        work = Path(tempfile.mkdtemp(prefix="receipts-"))
        try:
            if _git(work, "init", "-q").returncode != 0:
                continue
            if _git(work, "remote", "add", "origin", remote).returncode != 0:
                continue
            ls = _git(work, "ls-remote", "--refs", "origin", ref)
            if ls.returncode != 0:
                continue
            has_ref = bool(ls.stdout.strip())
            if has_ref:
                if _git(work, "fetch", "-q", "origin", ref).returncode != 0:
                    continue
                if _git(work, "checkout", "-q", "-B", local_branch, "FETCH_HEAD").returncode != 0:
                    continue
                pre_head_proc = _git(work, "rev-parse", "HEAD")
                if pre_head_proc.returncode != 0:
                    continue
                pre_head = pre_head_proc.stdout.decode("utf-8", "replace").strip()
            else:
                if _git(work, "checkout", "-q", "--orphan", local_branch).returncode != 0:
                    continue
                pre_head = ""
            if _apply_loaded(work, items, history_ref=local_ref if has_ref else None):
                return 1
            if _git(work, "config", "user.name", "openbotgit[bot]").returncode != 0:
                continue
            if _git(work, "config", "user.email", "335604065+openbotgit[bot]@users.noreply.github.com").returncode != 0:
                continue
            if _git(work, "add", "-A").returncode != 0:
                continue
            if has_ref:
                diff = _git(work, "diff", "--cached", "--quiet")
                if diff.returncode == 0:
                    if _remote_has_receipts(work, ref, items):
                        return 0
                    continue
                if diff.returncode != 1:
                    continue
            if _git(work, "commit", "-q", "-m", "receipt").returncode != 0:
                continue
            post_head_proc = _git(work, "rev-parse", "HEAD")
            if post_head_proc.returncode != 0:
                continue
            post_head = post_head_proc.stdout.decode("utf-8", "replace").strip()
            if not post_head or post_head == pre_head:
                continue
            if before_push is not None:
                before_push()
            if _git(work, "push", "-q", "origin", f"HEAD:{ref}").returncode != 0:
                continue
            if _remote_has_receipts(work, ref, items):
                return 0
        finally:
            shutil.rmtree(work, ignore_errors=True)
    print("receipts-push: failed to save receipts on the remote branch", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--remote", required=True, help="the receipts branch remote (may carry a token)")
    p.add_argument("--ref", default="refs/heads/verification-receipts")
    p.add_argument("--receipts", required=True, type=Path, help="the folder of derived receipts to write")
    p.add_argument("--attempts", type=int, default=5)
    a = p.parse_args(argv)
    return push_with_retry(a.remote, a.ref, a.receipts, a.attempts)


if __name__ == "__main__":
    sys.exit(main())
