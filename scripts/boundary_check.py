#!/usr/bin/env python3
"""Run both boundary tools on one tree, so they always agree.

dependency-cruiser's rule is path-based (any `.../renderer/** -> .../main/**`),
while ESLint's basePath is the working directory. This wrapper points both at
the SAME tree - the dependency-cruiser argument and ESLint's cwd - so a breach
is a breach in both, including nested layouts such as
`packages/app/src/renderer`. For a SINGLE file it uses the file's project root
(the directory above its nearest `src`) as ESLint's base, so a single file and
its directory agree; dependency-cruiser is asked to follow type-only imports
(`tsPreCompilationDeps`) so `import type` counts as a dependency in both.

Usage:
  python scripts/boundary_check.py TREE

Exit 1 if either tool reports a breach, 0 when both pass, and 0 with an
"N/A" line when the tree has no JS/TS module graph to check (a rule that does
not apply must not read as a failure).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

JS_TS_EXTS = {".js", ".jsx", ".ts", ".tsx", ".mts", ".cts", ".mjs", ".cjs"}


def resolve_config(explicit: str | None, search_dirs: list[Path], filename: str) -> Path:
    if explicit:
        return Path(explicit).resolve()
    for directory in search_dirs:
        candidate = directory / filename
        if candidate.is_file():
            return candidate
    return ROOT / filename


def project_root_for(path: Path) -> Path:
    """The base the ESLint zones (`./src/renderer`, `./src/main`) resolve
    against. For a single file that is the directory holding its nearest `src`
    ancestor, so `.../app/src/renderer/leak.ts` -> `.../app` - the same base as
    running the whole tree, so the two agree. Falls back to the file's own
    directory when the path has no `src` segment."""
    for parent in path.parents:
        if parent.name == "src":
            return parent.parent
    return path.parent


def has_js_ts(tree: Path) -> bool:
    """True when the tree holds at least one JS/TS source file, i.e. there is a
    module graph for the boundary tools to read. A single file argument counts.
    A node_modules directory INSIDE the tree is skipped, but an ancestor folder
    merely named node_modules is not - the check is relative to the tree."""
    if tree.is_file():
        return tree.suffix.lower() in JS_TS_EXTS
    for p in tree.rglob("*"):
        rel = p.relative_to(tree)
        if "node_modules" in rel.parts:
            continue
        if p.is_file() and p.suffix.lower() in JS_TS_EXTS:
            return True
    return False


def local_bin(name: str) -> list[str]:
    ext = ".cmd" if os.name == "nt" else ""
    shim = ROOT / "node_modules" / ".bin" / (name + ext)
    if shim.exists():
        return ["cmd", "/c", str(shim)] if os.name == "nt" else [str(shim)]
    return ["npx", name]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="boundary_check.py", description=__doc__)
    ap.add_argument("tree")
    ap.add_argument("--depcruise-config", default=None)
    ap.add_argument("--eslint-config", default=None)
    args = ap.parse_args(argv)
    tree = Path(args.tree).resolve()

    if not tree.exists():
        sys.stderr.write(f"boundary-check: no such tree: {tree}\n")
        return 2

    if not has_js_ts(tree):
        print(f"boundary-check: N/A ({tree.name}: no JS/TS module graph, skipped)")
        return 0

    if tree.is_file():
        esl_cwd = project_root_for(tree)
        esl_target = os.path.relpath(tree, esl_cwd)
        search_dirs = [esl_cwd]
    else:
        esl_cwd, esl_target = tree, "."
        search_dirs = [tree]

    dep_cfg = resolve_config(args.depcruise_config, search_dirs, ".dependency-cruiser.cjs")
    esl_cfg = resolve_config(args.eslint_config, search_dirs, "eslint.config.mjs")

    env = os.environ.copy()
    env.setdefault("REPO_HYGIENE_DIR", str(ROOT))

    dep = subprocess.run(
        [
            *local_bin("depcruise"),
            "--config",
            str(dep_cfg),
            "--output-type",
            "err-long",
            str(tree),
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        env=env,
    )
    esl = subprocess.run(
        [*local_bin("eslint"), "--config", str(esl_cfg), esl_target],
        cwd=str(esl_cwd),
        capture_output=True,
        text=True,
        env=env,
    )

    sys.stdout.write(dep.stdout)
    sys.stderr.write(dep.stderr)
    sys.stdout.write(esl.stdout)
    sys.stderr.write(esl.stderr)

    if dep.returncode != 0 or esl.returncode != 0:
        print(
            f"boundary-check: FAIL (depcruise={dep.returncode}, eslint={esl.returncode}). "
            "Fix the forbidden import(s) named above before committing."
        )
        return 1
    print(f"boundary-check: clean ({tree.name}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
