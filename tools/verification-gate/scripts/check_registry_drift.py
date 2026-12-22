#!/usr/bin/env python3
"""Deterministic drift check between the kernel registry, live rulesets and the
fleet-standards rollout note.

Reads a ``kernel_registry`` snapshot JSON and a live-rulesets snapshot JSON and,
optionally, the fleet-standards rollout markdown, then exits non-zero when a
covered runtime is missing or a live ruleset disagrees with the registry or the
rollout note.

Snapshot shapes:
  registry  : a JSON list of rows, or {"kernel_registry" | "rows" | "registry": [...]}
  rulesets  : a JSON list of objects, or {"rulesets": [...]}; each object is
              {"repo": "owner/name", "id": "30224973", "enforcement": "active",
               "verified": true, "required_checks": [...]}
  rollout-md: the markdown file, scanned for a covered repo marked blocked.

Usage:
  python check_registry_drift.py --registry-json reg.json \
      --rulesets-json rulesets.json [--rollout-md rollout.md]

Exit 0 when there is no drift, 1 when drift is found, 2 on usage error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

COVERED_RUNTIMES = (
    "evespstack",
    "yeobaek",
    "telstar",
    "verification-gate",
    "repo-hygiene",
    "eval-harness",
    "loop-judge",
)

ACTIVE_ENFORCEMENT = ("active", "enabled")


def _load_json(path: str) -> object:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _rows(data: object, keys: tuple[str, ...]) -> list[dict]:
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if isinstance(data, dict):
        for key in keys:
            value = data.get(key)
            if isinstance(value, list):
                return [row for row in value if isinstance(row, dict)]
        mapped = []
        for name, value in data.items():
            if isinstance(value, dict):
                mapped.append({**value, "repo": value.get("repo", name)})
        return mapped
    return []


def _runtime_index(rows: list[dict]) -> dict[str, dict]:
    index: dict[str, dict] = {}
    for row in rows:
        key = str(row.get("natural_key", "")).strip()
        name = str(row.get("name", "")).strip()
        if row.get("kind") == "runtime" or key.startswith("runtime:"):
            index[name or key.split(":", 1)[-1]] = row
    return index


def _runtime_for_repo(repo: str, index: dict[str, dict]) -> dict | None:
    tail = repo.rstrip("/").rsplit("/", 1)[-1]
    if tail.endswith(".git"):
        tail = tail[:-4]
    return index.get(tail)


def check(registry_rows: list[dict], ruleset_rows: list[dict], rollout_text: str | None) -> list[str]:
    problems: list[str] = []
    index = _runtime_index(registry_rows)

    for name in COVERED_RUNTIMES:
        if name not in index:
            problems.append(
                f"runtime {name!r} is missing from kernel_registry (kind='runtime', "
                f"natural_key='runtime:{name}')"
            )

    for ruleset in ruleset_rows:
        repo = str(ruleset.get("repo", "")).strip()
        if not repo:
            continue
        runtime = _runtime_for_repo(repo, index)
        if runtime is None:
            problems.append(f"ruleset repo {repo!r} has no kernel_registry runtime row")
            continue
        enforcement = str(ruleset.get("enforcement", "")).strip().lower()
        enforced = enforcement in ACTIVE_ENFORCEMENT
        verified = bool(ruleset.get("verified"))
        spec = str(runtime.get("spec", ""))
        ruleset_id = str(ruleset.get("id", "")).strip()
        if enforced and verified:
            if re.search(r"\bblocked\b", spec, re.IGNORECASE):
                problems.append(
                    f"runtime {repo!r} spec still marks checks blocked while ruleset "
                    f"{ruleset_id or '?'} is {enforcement}"
                )
            if ruleset_id and ruleset_id not in spec:
                problems.append(
                    f"runtime {repo!r} spec does not reference live ruleset {ruleset_id}"
                )
            if rollout_text is not None:
                for line in rollout_text.splitlines():
                    if repo in line and re.search(r"\bblocked\b", line, re.IGNORECASE):
                        problems.append(
                            f"rollout marks {repo!r} blocked while its ruleset is active: "
                            f"{line.strip()}"
                        )
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="check_registry_drift.py", description=__doc__)
    parser.add_argument("--registry-json", required=True)
    parser.add_argument("--rulesets-json", required=True)
    parser.add_argument("--rollout-md", default=None)
    args = parser.parse_args(argv)

    try:
        registry_rows = _rows(_load_json(args.registry_json), ("kernel_registry", "rows", "registry"))
        ruleset_rows = _rows(_load_json(args.rulesets_json), ("rulesets",))
        rollout_text = (
            Path(args.rollout_md).read_text(encoding="utf-8") if args.rollout_md else None
        )
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        print(f"registry-drift: ERROR: {exc}", file=sys.stderr)
        return 2

    problems = check(registry_rows, ruleset_rows, rollout_text)
    if problems:
        for problem in problems:
            print(f"DRIFT: {problem}")
        print(f"registry-drift: {len(problems)} drift(s) found")
        return 1
    print(
        f"registry-drift: OK ({len(COVERED_RUNTIMES)} runtimes, "
        f"{len(ruleset_rows)} ruleset snapshot(s))"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
