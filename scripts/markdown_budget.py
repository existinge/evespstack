#!/usr/bin/env python3
"""Markdown budget: markdownlint plus byte budgets for always-on docs.

Discovers Markdown under --root (git ls-files when it is a repo, else a walk),
applies a per-file byte budget from a case-insensitive repo-relative glob
(first match wins), and caps the combined size of the always-on docs plus one
hop of their local Markdown links. Always-on docs such as AGENTS.md / CLAUDE.md
should stay small, so a doc cannot be split by linking out to a huge file.

Usage:
  python scripts/markdown_budget.py [--root DIR] [--config budgets.json] [FILE...]

With FILEs it checks just those; without them it discovers every `*.md` under
--root. Exit 0 clean, 1 on any failure (over a budget or markdownlint failing).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKIP_DIRS = {"node_modules", ".git", ".hg", ".svn", "dist", "build", "vendor"}

LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
REF_RE = re.compile(r"^\s*\[[^\]]+\]:\s*(\S+)", re.M)


MARKDOWNLINT_CONFIGS = (
    ".markdownlint.json",
    ".markdownlint.jsonc",
    ".markdownlint.yaml",
    ".markdownlint.yml",
    ".markdownlint-cli2.jsonc",
    ".markdownlint-cli2.yaml",
    ".markdownlint-cli2.cjs",
    ".markdownlint-cli2.mjs",
)


def resolve_markdownlint_config(root: Path) -> Path | None:
    for name in MARKDOWNLINT_CONFIGS:
        if (root / name).is_file():
            return None
    fallback = HERE.parent / "defaults" / "docs" / ".markdownlint.json"
    return fallback if fallback.is_file() else None


def lint_command(files: list[str], config: Path | None = None) -> list[str]:
    cfg_args = ["--config", str(config)] if config else []
    if os.name == "nt":
        shim = HERE.parent / "node_modules" / ".bin" / "markdownlint-cli2.cmd"
        if shim.exists():
            return ["cmd", "/c", str(shim), *cfg_args, *files]
    shim = HERE.parent / "node_modules" / ".bin" / "markdownlint-cli2"
    if shim.exists():
        return [str(shim), *cfg_args, *files]
    return ["npx", "markdownlint-cli2", *cfg_args, *files]


def glob_match(path: str, pattern: str) -> bool:
    """Case-insensitive repo-relative glob; `**/` matches zero or more dirs."""
    path = path.replace("\\", "/").lower()
    pattern = pattern.replace("\\", "/").lower()
    rx, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            rx += "(?:.*/)?"
            i += 3
        elif pattern[i] == "*":
            rx += ".*"
            i += 1
        elif pattern[i] == "?":
            rx += "."
            i += 1
        else:
            rx += re.escape(pattern[i])
            i += 1
    return re.fullmatch(rx, path) is not None


def discover(root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    rels: list[str] = []
    if out.returncode == 0:
        for item in out.stdout.split("\0"):
            if item and item.lower().endswith(".md"):
                rels.append(item)
    else:
        for p in root.rglob("*.md"):
            if any(part in SKIP_DIRS for part in p.parts):
                continue
            rels.append(p.relative_to(root).as_posix())
    return sorted(set(rels))


def budget_for(rel: str, globs: list[dict], default: int) -> tuple[int, str]:
    for g in globs:
        if glob_match(rel, g.get("pattern", "")):
            return int(g.get("budget", default)), g.get("pattern", "")
    return default, "**/*.md"


def matches_any(rel: str, patterns: list[str]) -> bool:
    return any(glob_match(rel, p) for p in patterns)


def linked_md(full: Path) -> list[Path]:
    try:
        text = full.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    found: list[Path] = []
    for target in LINK_RE.findall(text) + REF_RE.findall(text):
        target = target.split()[0].strip("<>").split("#", 1)[0]
        if not target or re.match(r"^[a-z]+:", target, re.I) or not target.lower().endswith(".md"):
            continue
        p = (full.parent / target).resolve()
        if p.is_file():
            found.append(p)
    return found


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="markdown_budget.py", description=__doc__)
    ap.add_argument("files", nargs="*")
    ap.add_argument("--root", default=".")
    ap.add_argument("--config", default=str(HERE / "budgets.json"))
    args = ap.parse_args(argv)

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    globs = cfg.get("globs", [])
    default = int(cfg.get("default_budget", 4096))
    always_on = cfg.get("always_on", [])
    always_on_budget = cfg.get("always_on_budget")
    one_hop = bool(cfg.get("one_hop", False))
    root = Path(args.root).resolve()

    if args.files:
        rels = []
        for f in args.files:
            p = Path(f)
            if not p.is_absolute():
                p = root / f
            try:
                rels.append(p.resolve().relative_to(root).as_posix())
            except ValueError:
                rels.append(p.as_posix())
    else:
        rels = discover(root)
        if not rels:
            print("markdown-budget: no markdown found.")
            return 0

    failures: list[str] = []
    always_on_files: list[str] = []

    for rel in rels:
        full = root / rel
        try:
            size = full.stat().st_size
        except OSError as exc:
            failures.append(
                f"{rel}: cannot read ({exc}). Verify the path exists and is readable."
            )
            continue
        budget, pattern = budget_for(rel, globs, default)
        status = "over budget" if size > budget else "ok"
        print(f"budget {rel}: {size} bytes (limit {budget}) {status}")
        if size > budget:
            failures.append(
                f"{rel}: {size} bytes exceeds the {budget}-byte budget ({pattern}). "
                "Trim the file or move detail to a separate doc (or raise its glob budget in budgets.json if intentional)."
            )
        if always_on and matches_any(rel, always_on):
            always_on_files.append(rel)

    if always_on and always_on_budget is not None:
        seen: set[str] = set()
        total = 0
        for rel in always_on_files:
            full = root / rel
            seen.add(rel)
            try:
                total += full.stat().st_size
            except OSError:
                pass
            if one_hop:
                for lp in linked_md(full):
                    try:
                        lrel = lp.relative_to(root).as_posix()
                    except ValueError:
                        lrel = str(lp)
                    if lrel in seen:
                        continue
                    seen.add(lrel)
                    try:
                        total += lp.stat().st_size
                    except OSError:
                        pass
        print(f"always-on total: {total} bytes (limit {always_on_budget})")
        if total > always_on_budget:
            failures.append(
                f"always-on docs total {total} bytes exceeds {always_on_budget} "
                f"(files: {', '.join(always_on_files)}). "
                "Trim always-on docs and their directly linked .md files, or move reference detail beyond one hop."
            )

    md_config = resolve_markdownlint_config(root)
    lint = subprocess.run(lint_command([str(root / r) for r in rels], md_config),
                          capture_output=True, text=True)
    if lint.returncode != 0:
        failures.append(
            "markdownlint failed. Fix the Markdown lint errors listed above (or run markdownlint-cli2 --fix)."
        )
        sys.stderr.write(lint.stdout)
        sys.stderr.write(lint.stderr)
    else:
        print("markdownlint: clean")

    for f in failures:
        print(f"FAIL {f}", file=sys.stderr)
    if failures:
        print(f"markdown-budget: {len(failures)} failure(s).", file=sys.stderr)
        return 1
    print("markdown-budget: clean.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
