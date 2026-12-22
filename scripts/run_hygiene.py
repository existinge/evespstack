#!/usr/bin/env python3
"""Unified fleet runner for repo-hygiene checks.

Runs all applicable checks for a repository in one command:
  1. JS/TS module boundaries (dependency-cruiser + ESLint)
  2. Python module boundaries (import-linter)
  3. Python lint (Ruff via uv)
  4. Inline comment guard (--staged for pre-commit, --base for CI, or full/file scan)
  5. Markdown lint and byte budget (markdownlint-cli2 + budgets.json)

Usage:
  python scripts/run_hygiene.py --root REPO [--staged | --base REF | --files FILE ...] [--budgets FILE]

Exit 0 when all applicable checks pass, 1 when any check fails, 2 on usage error.
"""

from __future__ import annotations

import argparse
import importlib
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

SKIP_DIRS = {
    "node_modules", ".git", ".hg", ".svn", "dist", "build",
    "vendor", ".venv", "venv", "__pycache__",
}
JS_TS_EXTS = {".js", ".jsx", ".ts", ".tsx", ".mts", ".cts", ".mjs", ".cjs"}
PY_EXTS = {".py", ".pyi"}
JS_TS_CONFIG_NAMES = {".dependency-cruiser.cjs", "eslint.config.mjs"}
PY_BOUNDARY_CONFIG_NAMES = {".importlinter", "pyproject.toml"}
RUFF_CONFIG_NAMES = {"ruff.toml", ".ruff.toml", "pyproject.toml"}
MD_CONFIG_NAMES = {
    "budgets.json",
    ".markdownlint.json",
    ".markdownlint.jsonc",
    ".markdownlint.yaml",
    ".markdownlint.yml",
    ".markdownlint-cli2.jsonc",
}


def load_script(name: str):
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    return importlib.import_module(name)


def has_import_linter_config(repo: Path) -> bool:
    if (repo / ".importlinter").is_file():
        return True
    pyproject = repo / "pyproject.toml"
    if pyproject.is_file():
        try:
            text = pyproject.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return False
        if "[tool.importlinter]" in text:
            return True
    return False


def has_ruff_config(repo: Path) -> bool:
    if (repo / "ruff.toml").is_file() or (repo / ".ruff.toml").is_file():
        return True
    pyproject = repo / "pyproject.toml"
    if pyproject.is_file():
        try:
            text = pyproject.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return False
        if "[tool.ruff]" in text:
            return True
    return False


def has_python_package(repo: Path) -> bool:
    if (repo / "pyproject.toml").is_file() or (repo / "setup.py").is_file():
        return True
    for p in repo.rglob("__init__.py"):
        rel = p.relative_to(repo)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        return True
    return False


def discover_repo_files(repo: Path) -> list[Path]:
    git_ls = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    candidates: list[Path] = []
    if git_ls.returncode == 0:
        for item in git_ls.stdout.split("\0"):
            if item:
                p = repo / item
                if p.is_file():
                    candidates.append(p)
    else:
        for p in repo.rglob("*"):
            rel = p.relative_to(repo)
            if any(part in SKIP_DIRS for part in rel.parts):
                continue
            if p.is_file():
                candidates.append(p)
    return sorted(set(candidates))


def run_js_ts_boundary(repo: Path, changed_files: list[Path] | None) -> int:
    boundary_check = load_script("boundary_check")
    if changed_files is None:
        return boundary_check.main([str(repo)])
    if any(p.name in JS_TS_CONFIG_NAMES for p in changed_files):
        return boundary_check.main([str(repo)])
    js_files = [p for p in changed_files if p.suffix.lower() in JS_TS_EXTS]
    if not js_files:
        print(f"boundary-check: N/A ({repo.name}: no changed JS/TS files, skipped)")
        return 0
    rc = 0
    for f in js_files:
        if boundary_check.main([str(f)]) != 0:
            rc = 1
    return rc


def run_python_boundary(repo: Path, changed_files: list[Path] | None = None) -> int:
    if changed_files is not None and not any(
        p.suffix.lower() in PY_EXTS or p.name in PY_BOUNDARY_CONFIG_NAMES
        for p in changed_files
    ):
        print(f"python-boundary: N/A ({repo.name}: no changed Python files, skipped)")
        return 0

    configured = has_import_linter_config(repo)
    if not configured:
        if has_python_package(repo):
            print(
                "python-boundary: FAIL (Python package found with no import-linter config). "
                f"Run `python {ROOT / 'scripts' / 'adopt.py'} --stack py {repo}` or add "
                ".importlinter with a contract whose name states the fix.",
                file=sys.stderr,
            )
            return 1
        print(f"python-boundary: N/A ({repo.name}: no Python package or import-linter config, skipped)")
        return 0

    if shutil.which("uv"):
        cmd = ["uv", "run", "--no-project", "--with", "import-linter", "lint-imports", "--no-cache"]
    elif shutil.which("lint-imports"):
        cmd = ["lint-imports", "--no-cache"]
    else:
        print(
            "python-boundary: FAIL (neither uv nor lint-imports is installed). "
            "Install uv or import-linter so Python boundary contracts run.",
            file=sys.stderr,
        )
        return 1

    res = subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True, check=False)
    sys.stdout.write(res.stdout)
    sys.stderr.write(res.stderr)
    if res.returncode != 0:
        print(
            f"python-boundary: FAIL (import-linter={res.returncode}). "
            "Fix the broken import contract(s) named above (or update module names in .importlinter / pyproject.toml) before committing.",
            file=sys.stderr,
        )
        return 1
    print(f"python-boundary: clean ({repo.name}).")
    return 0


def run_python_lint(repo: Path, changed_files: list[Path] | None = None) -> int:
    if changed_files is None or any(p.name in RUFF_CONFIG_NAMES for p in changed_files):
        py_files = [p for p in discover_repo_files(repo) if p.suffix.lower() in PY_EXTS]
    else:
        py_files = [p for p in changed_files if p.suffix.lower() in PY_EXTS]

    if not py_files:
        scope = "changed Python files" if changed_files is not None else "Python files"
        print(f"python-lint: N/A ({repo.name}: no {scope}, skipped)")
        return 0

    config_args: list[str] = []
    if not has_ruff_config(repo):
        config_args = ["--config", str(ROOT / "defaults" / "py" / "ruff.toml")]

    targets = [str(p) for p in py_files]
    if shutil.which("uv"):
        cmd = ["uv", "run", "--no-project", "--with", "ruff", "ruff", "check", "--no-cache", *config_args, *targets]
    elif shutil.which("ruff"):
        cmd = ["ruff", "check", "--no-cache", *config_args, *targets]
    else:
        print(
            "python-lint: FAIL (neither uv nor ruff is installed). "
            "Install uv or ruff (`uv tool install ruff`) so Python lint checks run.",
            file=sys.stderr,
        )
        return 1

    res = subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True, check=False)
    sys.stdout.write(res.stdout)
    sys.stderr.write(res.stderr)
    if res.returncode != 0:
        print(
            f"python-lint: FAIL (ruff={res.returncode}). "
            "Fix the Ruff findings named above (or run `uv run --no-project --with ruff ruff check --fix <file>`) before committing.",
            file=sys.stderr,
        )
        return 1
    print(f"python-lint: clean ({repo.name}).")
    return 0


def discover_code_files(repo: Path) -> list[str]:
    comment_guard = load_script("comment_guard")
    return [str(p) for p in discover_repo_files(repo) if comment_guard._token_ext(str(p))]


def run_comment_check(
    repo: Path,
    staged: bool,
    base: str | None,
    changed_files: list[Path] | None = None,
) -> int:
    comment_guard = load_script("comment_guard")
    if staged:
        return comment_guard.main(["--root", str(repo), "--staged"])
    if base:
        return comment_guard.main(["--root", str(repo), "--base", base])
    if changed_files is not None:
        files = [str(p) for p in changed_files if comment_guard._token_ext(str(p))]
        if not files:
            print(f"comment-guard: N/A ({repo.name}: no changed scannable code files, skipped)")
            return 0
        return comment_guard.main(files)
    files = discover_code_files(repo)
    if not files:
        print(f"comment-guard: N/A ({repo.name}: no scannable code files, skipped)")
        return 0
    return comment_guard.main(files)


def resolve_budgets_config(repo: Path, explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).resolve()
    for rel in (".repo-hygiene/budgets.json", "scripts/budgets.json", "budgets.json"):
        candidate = repo / rel
        if candidate.is_file():
            return candidate
    return ROOT / "defaults" / "docs" / "budgets.json"


def run_markdown_check(
    repo: Path,
    budgets_cfg: Path,
    changed_files: list[Path] | None = None,
) -> int:
    markdown_budget = load_script("markdown_budget")
    if changed_files is None or any(p.name in MD_CONFIG_NAMES for p in changed_files):
        return markdown_budget.main(["--root", str(repo), "--config", str(budgets_cfg)])
    md_files = [str(p) for p in changed_files if p.suffix.lower() == ".md"]
    if not md_files:
        print(f"markdown-budget: N/A ({repo.name}: no changed markdown files, skipped)")
        return 0
    return markdown_budget.main(["--root", str(repo), "--config", str(budgets_cfg), *md_files])


def resolve_changed_files(repo: Path, raw_files: list[str]) -> list[Path]:
    resolved: list[Path] = []
    for raw in raw_files:
        p = Path(raw)
        if not p.is_absolute():
            p = repo / p
        p = p.resolve()
        if not p.is_file():
            continue
        if p.is_relative_to(repo) and any(part in SKIP_DIRS for part in p.relative_to(repo).parts):
            continue
        resolved.append(p)
    return sorted(set(resolved))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="run_hygiene.py", description=__doc__)
    ap.add_argument("--root", default=".", help="repository root to check")
    ap.add_argument("--staged", action="store_true", help="check staged lines in comment guard (pre-commit)")
    ap.add_argument("--base", default=None, help="git ref for comment guard diff (CI)")
    ap.add_argument(
        "--files",
        nargs="*",
        default=None,
        help="limit checks to specific changed files (used by watch_hygiene.py)",
    )
    ap.add_argument("--budgets", default=None, help="path to budgets.json")
    args = ap.parse_args(argv)

    if args.staged and args.base:
        ap.error("choose either --staged or --base, not both")
    if args.files is not None and (args.staged or args.base):
        ap.error("cannot combine --files with --staged or --base")

    repo = Path(args.root).resolve()
    if not repo.is_dir():
        print(
            f"repo-hygiene: no such directory: {repo}. Pass an existing repo path to --root.",
            file=sys.stderr,
        )
        return 2

    changed_files: list[Path] | None = None
    if args.files is not None:
        changed_files = resolve_changed_files(repo, args.files)
        if not changed_files:
            print(f"repo-hygiene: N/A ({repo.name}: no changed files to check, skipped)")
            return 0

    budgets_cfg = resolve_budgets_config(repo, args.budgets)
    results: list[tuple[str, int]] = [
        ("js-ts-boundary", run_js_ts_boundary(repo, changed_files)),
        ("python-boundary", run_python_boundary(repo, changed_files)),
        ("python-lint", run_python_lint(repo, changed_files)),
        ("comment-guard", run_comment_check(repo, args.staged, args.base, changed_files)),
        ("markdown-budget", run_markdown_check(repo, budgets_cfg, changed_files)),
    ]

    failed = [name for name, rc in results if rc != 0]
    if failed:
        print(
            f"repo-hygiene: FAIL ({', '.join(failed)}). "
            "Fix the errors named above and re-run repo-hygiene.",
            file=sys.stderr,
        )
        return 1
    print(f"repo-hygiene: PASS ({repo.name}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
