"""Enumerate exactly what a change touches, so coverage cannot be fooled by a missing case.

Rule 3 lists the cases that must count: deletions, both sides of a rename, mode changes, symlinks and
submodules. We read ``git diff --raw -z`` between base and head and keep every one of them, rather
than the friendlier ``--name-only`` that hides deletions and renames.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass

from .errors import Refusal

# git file modes we care about
MODE_SYMLINK = "120000"
MODE_SUBMODULE = "160000"
MODE_TREE = "040000"


@dataclass(frozen=True)
class Change:
    status: str  # A, M, D, R, C, T
    path: str  # the head-side path (or the only path)
    old_path: str | None  # the base-side path, for a rename or copy
    src_mode: str
    dst_mode: str
    score: str | None  # rename/copy similarity, e.g. "100"

    @property
    def kind(self) -> str:
        if self.dst_mode == MODE_SYMLINK or self.src_mode == MODE_SYMLINK:
            return "symlink"
        if self.dst_mode == MODE_SUBMODULE or self.src_mode == MODE_SUBMODULE:
            return "submodule"
        if self.status == "R" or self.status == "C":
            return "rename" if self.status == "R" else "copy"
        if self.src_mode and self.dst_mode and self.src_mode != self.dst_mode:
            return "mode"
        return "file"

    @property
    def paths(self) -> tuple[str, ...]:
        """Every path this change covers, for coverage: both sides of a rename."""
        return (self.path,) if self.old_path is None else (self.old_path, self.path)


def _git(repo: str, *args: str) -> bytes:
    proc = subprocess.run(
        ["git", "-C", repo, *args],
        capture_output=True,
    )
    if proc.returncode != 0:
        raise Refusal("E_NO_RECEIPT", f"git {' '.join(args)} failed: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout


def changed_paths(repo: str, base: str, head: str) -> list[Change]:
    """Raw diff between two commits, with every awkward case preserved."""
    out = _git(repo, "diff", "--raw", "-z", "--find-renames", "--find-copies", base, head)
    # records are NUL-separated: ":<srcmode> <dstmode> <srcsha> <dstsha> <status>[score]"
    fields = out.split(b"\0")
    changes: list[Change] = []
    i = 0
    while i < len(fields):
        header = fields[i].decode("utf-8", "replace")
        i += 1
        if not header.startswith(":"):
            continue
        parts = header[1:].split(" ")
        if len(parts) < 5:
            continue
        src_mode, dst_mode, _src_sha, _dst_sha, raw_status = parts[0], parts[1], parts[2], parts[3], parts[4]
        status_letter = raw_status[:1]
        score = raw_status[1:] or None
        if status_letter in ("R", "C"):
            old = fields[i].decode("utf-8", "replace")
            new = fields[i + 1].decode("utf-8", "replace")
            i += 2
            changes.append(Change(status_letter, new, old, src_mode, dst_mode, score))
        else:
            path = fields[i].decode("utf-8", "replace")
            i += 1
            changes.append(Change(status_letter, path, None, src_mode, dst_mode, score))
    return changes


def all_paths(changes: list[Change]) -> list[str]:
    seen: list[str] = []
    for change in changes:
        for path in change.paths:
            if path not in seen:
                seen.append(path)
    return seen
