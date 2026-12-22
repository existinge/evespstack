#!/usr/bin/env python3
"""Adopt repo-hygiene into any repository in one move.

Detects the repository's stacks (or uses --stack) and installs:
  - per-stack configs (.dependency-cruiser.cjs + eslint.config.mjs for JS/TS,
    .importlinter + ruff.toml for Python)
  - docs configs (.repo-hygiene/budgets.json + .markdownlint.json)
  - drop-in editor config (.vscode/settings.json + .vscode/extensions.json)
  - CI workflow (.github/workflows/repo-hygiene.yml)
  - local pre-commit hook (.git/hooks/pre-commit, when inside a git repo)

Existing files are preserved unless --force is passed.

Usage:
  python scripts/adopt.py [--stack auto|ts|py|all] [--py-package PKG] [--force] [--no-hook] [--no-ci] [--no-vscode] REPO
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DEFAULTS = ROOT / "defaults"

SKIP_DIRS = {
    "node_modules", ".git", ".hg", ".svn", "dist", "build",
    "vendor", ".venv", "venv", "__pycache__",
}
JS_TS_EXTS = {".js", ".jsx", ".ts", ".tsx", ".mts", ".cts", ".mjs", ".cjs"}
IGNORED_PY_PKGS = {"tests", "test", "scripts", "docs"}


def detect_stacks(repo: Path) -> set[str]:
    stacks: set[str] = set()
    if (repo / "package.json").is_file() or (repo / "tsconfig.json").is_file():
        stacks.add("ts")
    if (
        (repo / "pyproject.toml").is_file()
        or (repo / "setup.py").is_file()
        or (repo / ".importlinter").is_file()
        or (repo / "ruff.toml").is_file()
    ):
        stacks.add("py")
    for p in repo.rglob("*"):
        rel = p.relative_to(repo)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        if ext in JS_TS_EXTS and p.name not in {".dependency-cruiser.cjs", "eslint.config.mjs"}:
            stacks.add("ts")
        elif ext == ".py":
            stacks.add("py")
        if stacks == {"ts", "py"}:
            break
    return stacks


def detect_py_package(repo: Path) -> str | None:
    found: list[str] = []
    for base in (repo, repo / "src"):
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            if not child.is_dir():
                continue
            if child.name in SKIP_DIRS or child.name in IGNORED_PY_PKGS or child.name.startswith("."):
                continue
            if (child / "__init__.py").is_file():
                found.append(child.name)
    unique = sorted(set(found))
    return unique[0] if len(unique) == 1 else None


def has_pyproject_section(repo: Path, header: str) -> bool:
    pyproject = repo / "pyproject.toml"
    if not pyproject.is_file():
        return False
    try:
        return header in pyproject.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False


def write_managed_file(dest: Path, content: str, force: bool, executable: bool = False) -> str:
    existed = dest.exists()
    if existed and not force:
        return "kept"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)
    if executable and os.name != "nt":
        mode = dest.stat().st_mode
        dest.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return "updated" if existed else "created"


def resolve_git_hook_path(repo: Path) -> Path | None:
    res = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--git-path", "hooks/pre-commit"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return None
    raw = res.stdout.strip()
    if not raw:
        return None
    hook = Path(raw)
    return hook if hook.is_absolute() else (repo / hook).resolve()


def build_vscode_settings(repo: Path) -> str:
    settings = json.loads((ROOT / ".vscode" / "settings.json").read_text(encoding="utf-8"))
    if not (repo / "eslint.config.mjs").is_file():
        settings.pop("eslint.options", None)
    if not (repo / "ruff.toml").is_file():
        settings.pop("ruff.configuration", None)
    return json.dumps(settings, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="adopt.py", description=__doc__)
    ap.add_argument("repo", help="target repository path")
    ap.add_argument("--stack", choices=["auto", "ts", "py", "all"], default="auto")
    ap.add_argument("--py-package", default=None, help="Python root package name for .importlinter")
    ap.add_argument("--force", action="store_true", help="overwrite existing repo-hygiene files")
    ap.add_argument("--no-hook", action="store_true", help="skip installing .git/hooks/pre-commit")
    ap.add_argument("--no-ci", action="store_true", help="skip writing .github/workflows/repo-hygiene.yml")
    ap.add_argument("--no-vscode", action="store_true", help="skip writing .vscode/ drop-in config")
    args = ap.parse_args(argv)

    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        print(
            f"adopt: no such directory: {repo}. Pass an existing repository path.",
            file=sys.stderr,
        )
        return 2

    if args.stack == "auto":
        stacks = detect_stacks(repo)
    elif args.stack == "all":
        stacks = {"ts", "py"}
    else:
        stacks = {args.stack}

    actions: list[tuple[str, str]] = []

    if "ts" in stacks:
        for name in (".dependency-cruiser.cjs", "eslint.config.mjs"):
            src = DEFAULTS / "ts" / name
            status = write_managed_file(repo / name, src.read_text(encoding="utf-8"), args.force)
            actions.append((status, name))

    if "py" in stacks:
        if has_pyproject_section(repo, "[tool.importlinter]") and not args.force:
            actions.append(("kept (configured in pyproject.toml)", ".importlinter"))
        else:
            pkg = args.py_package or detect_py_package(repo) or "myapp"
            tmpl = (DEFAULTS / "py" / ".importlinter").read_text(encoding="utf-8")
            content = tmpl.replace("myapp", pkg)
            status = write_managed_file(repo / ".importlinter", content, args.force)
            actions.append((status, f".importlinter (root_package={pkg})"))

        if has_pyproject_section(repo, "[tool.ruff]") and not args.force:
            actions.append(("kept (configured in pyproject.toml)", "ruff.toml"))
        else:
            ruff_src = DEFAULTS / "py" / "ruff.toml"
            ruff_status = write_managed_file(
                repo / "ruff.toml",
                ruff_src.read_text(encoding="utf-8"),
                args.force,
            )
            actions.append((ruff_status, "ruff.toml"))

    budgets_src = DEFAULTS / "docs" / "budgets.json"
    budgets_status = write_managed_file(
        repo / ".repo-hygiene" / "budgets.json",
        budgets_src.read_text(encoding="utf-8"),
        args.force,
    )
    actions.append((budgets_status, ".repo-hygiene/budgets.json"))

    md_src = DEFAULTS / "docs" / ".markdownlint.json"
    md_status = write_managed_file(
        repo / ".markdownlint.json",
        md_src.read_text(encoding="utf-8"),
        args.force,
    )
    actions.append((md_status, ".markdownlint.json"))

    if not args.no_vscode:
        ext_src = ROOT / ".vscode" / "extensions.json"
        ext_status = write_managed_file(
            repo / ".vscode" / "extensions.json",
            ext_src.read_text(encoding="utf-8"),
            args.force,
        )
        actions.append((ext_status, ".vscode/extensions.json"))

        settings_status = write_managed_file(
            repo / ".vscode" / "settings.json",
            build_vscode_settings(repo),
            args.force,
        )
        actions.append((settings_status, ".vscode/settings.json"))

    if not args.no_ci:
        ci_src = ROOT / ".github" / "workflows" / "repo-hygiene.yml"
        ci_status = write_managed_file(
            repo / ".github" / "workflows" / "repo-hygiene.yml",
            ci_src.read_text(encoding="utf-8"),
            args.force,
        )
        actions.append((ci_status, ".github/workflows/repo-hygiene.yml"))

    if not args.no_hook:
        hook_dest = resolve_git_hook_path(repo)
        if hook_dest is None:
            actions.append(("skipped (not a git repo)", ".git/hooks/pre-commit"))
        else:
            hook_src = (ROOT / "hooks" / "pre-commit").read_text(encoding="utf-8")
            wired_hook = hook_src.replace("$repo/tools/repo-hygiene", ROOT.as_posix())
            hook_status = write_managed_file(hook_dest, wired_hook, args.force, executable=True)
            actions.append((hook_status, str(hook_dest.relative_to(repo)) if hook_dest.is_relative_to(repo) else str(hook_dest)))

    detected_label = ", ".join(sorted(stacks)) if stacks else "docs-only"
    print(f"adopt: {repo} (stacks: {detected_label})")
    for status, item in actions:
        print(f"  {status}: {item}")
    if not stacks:
        print("  note: no JS/TS or Python files detected; re-run with --stack ts, --stack py, or --stack all when adding code.")
    print(f"  next: uv run --no-project python -B {ROOT / 'scripts' / 'run_hygiene.py'} --root {repo}")
    print(f"  watch: uv run --no-project python -B {ROOT / 'scripts' / 'watch_hygiene.py'} --root {repo}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
