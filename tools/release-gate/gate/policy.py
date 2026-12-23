"""The trusted policy and config, read from the base revision, never from the head.

Two files, both protected paths:

* ``config/release-gate.json`` - the pinned signer revision, the release App id, and where the policy
  lives. ``release_app_id`` is committed unset; unset means refuse (row N6), never skip.
* ``policy.json`` - maps every changed path to at least one named check, and names the command each
  check runs. A missing file, an empty map, or an unmapped path is a stop (rule 3, row N8).

The reader is pure: it takes file *text*, so it can be tested without a checkout and can never be
tricked into reading the head by accident.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Iterable

from .errors import Refusal


@dataclass(frozen=True)
class Check:
    id: str
    command: tuple[str, ...]
    # the names that must appear in the collected test list; an empty tuple means "any count > 0"
    expects: tuple[str, ...] = ()
    # a formal check is one whose PASS also requires the signed attestation to verify. Formal success
    # is demanded ONLY where the policy maps a formal check (rule 8), never as a blanket default.
    formal: bool = False


@dataclass(frozen=True)
class Config:
    version: int
    repo: str
    reusable_workflow: str
    signer_sha: str
    release_app_id: int | None
    policy_path: str
    protected_paths: tuple[str, ...]
    receipts_ref: str
    # rule 5: only these people may approve a protected change (compared without case)
    trusted_reviewers: tuple[str, ...] = ()


@dataclass(frozen=True)
class Policy:
    version: int
    checks: dict[str, Check]
    # ordered (glob, [check id]); first match wins so a narrow rule can sit above a broad one
    mapping: tuple[tuple[str, tuple[str, ...]], ...]
    blob_sha256: str

    @property
    def check_ids(self) -> frozenset[str]:
        return frozenset(self.checks)

    @property
    def formal_required(self) -> bool:
        """True when at least one mapped check is a formal check (decide then demands VERIFIED)."""
        return any(c.formal for c in self.checks.values())


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a path glob to a regex. ``**`` crosses directories, ``*`` does not."""
    out = ["^"]
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if c == "*":
            if pattern[i : i + 2] == "**":
                out.append(".*")
                i += 2
                # swallow a following slash so "a/**" also matches "a"
                if pattern[i : i + 1] == "/":
                    i += 1
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(c))
        i += 1
    out.append("$")
    return re.compile("".join(out))


def load_config(text: str) -> Config:
    data = json.loads(text)
    for key in ("repo", "reusable_workflow", "policy_path", "protected_paths", "receipts_ref"):
        if key not in data:
            raise Refusal("E_POLICY_MISSING", f"config is missing {key}")
    app_id = data.get("release_app_id")
    if app_id is not None and not isinstance(app_id, int):
        raise Refusal("E_APP_MISMATCH", "release_app_id must be an integer or null")
    signer_sha = str(data.get("signer_sha", ""))
    # a present signer_sha must be a full 40-character commit; a placeholder or a short ref is refused
    # here, before it can reach the signer pin (findings 1 and 3, Riemann). Empty is allowed at load:
    # PR #13 ships no caller, and the follow-up PR sets the pin and signer_sha to one on-main commit.
    if signer_sha and not re.fullmatch(r"[0-9a-fA-F]{40}", signer_sha):
        raise Refusal("E_SIGNER_SHA", "signer_sha is not a 40-character hex commit")
    return Config(
        version=int(data.get("version", 1)),
        repo=str(data["repo"]),
        reusable_workflow=str(data["reusable_workflow"]),
        signer_sha=signer_sha,
        release_app_id=app_id,
        policy_path=str(data["policy_path"]),
        protected_paths=tuple(str(p) for p in data["protected_paths"]),
        receipts_ref=str(data["receipts_ref"]),
        trusted_reviewers=tuple(str(t) for t in data.get("trusted_reviewers", [])),
    )


def load_policy(text: str, blob_sha256: str) -> Policy:
    if text is None:
        raise Refusal("E_POLICY_MISSING")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise Refusal("E_POLICY_MISSING", f"policy is not JSON: {exc}") from exc
    raw_checks = data.get("checks")
    raw_map = data.get("map")
    if not isinstance(raw_checks, dict) or not raw_checks:
        raise Refusal("E_POLICY_EMPTY", "no checks are defined")
    if not isinstance(raw_map, dict) or not raw_map:
        raise Refusal("E_POLICY_EMPTY", "no path is mapped to a check")
    checks: dict[str, Check] = {}
    for cid, spec in raw_checks.items():
        command = spec.get("command") if isinstance(spec, dict) else None
        if not isinstance(command, list) or not command or not all(isinstance(a, str) for a in command):
            raise Refusal("E_POLICY_EMPTY", f"check {cid!r} has no command")
        expects = spec.get("expects", [])
        if not isinstance(expects, list) or not all(isinstance(e, str) for e in expects):
            raise Refusal("E_POLICY_EMPTY", f"check {cid!r} has a bad expects list")
        formal = spec.get("formal", False)
        if not isinstance(formal, bool):
            raise Refusal("E_POLICY_EMPTY", f"check {cid!r} has a non-boolean formal flag")
        checks[cid] = Check(id=cid, command=tuple(command), expects=tuple(expects), formal=formal)
    mapping: list[tuple[str, tuple[str, ...]]] = []
    for glob, ids in raw_map.items():
        if not isinstance(ids, list) or not ids:
            raise Refusal("E_POLICY_EMPTY", f"map entry {glob!r} names no check")
        for cid in ids:
            if cid not in checks:
                raise Refusal("E_POLICY_EMPTY", f"map entry {glob!r} names unknown check {cid!r}")
        mapping.append((glob, tuple(ids)))
    return Policy(version=int(data.get("version", 1)), checks=checks, mapping=tuple(mapping), blob_sha256=blob_sha256)


def mapped_checks(policy: Policy, paths: Iterable[str]) -> tuple[set[str], list[str]]:
    """Return (check ids required by these paths, paths that map to nothing)."""
    required: set[str] = set()
    unmapped: list[str] = []
    for path in paths:
        hit = False
        for glob, ids in policy.mapping:
            if _glob_to_regex(glob).match(path):
                required.update(ids)
                hit = True
        if not hit:
            unmapped.append(path)
    return required, unmapped


def coverage(policy: Policy, paths: list[str]) -> set[str]:
    """Rule 3: every changed path must map, or the caller stops. Returns the required check ids."""
    required, unmapped = mapped_checks(policy, paths)
    if unmapped:
        raise Refusal("E_PATH_UNMAPPED", ", ".join(sorted(unmapped)[:5]))
    if not required:
        # no changed paths at all: nothing to run, and nothing may be claimed
        raise Refusal("E_ZERO_TESTS", "no changed path requires a check")
    return required


def protected_touched(config: Config, paths: Iterable[str]) -> list[str]:
    """Rule 5: which changed paths are protected (need an independent approval)."""
    protected = tuple(_glob_to_regex(g) for g in config.protected_paths)
    return [p for p in paths if any(r.match(p) for r in protected)]
