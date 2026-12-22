#!/usr/bin/env python3
"""Standard-library on-write watcher for repo-hygiene (advisory).

Polls a target tree for changed files and invokes scripts/run_hygiene.py on
those files, writing a short report that names each finding and its fix.
Keeps pre-commit and CI as the blocking gates while giving early feedback.

Usage:
  uv run --no-project python -B scripts/watch_hygiene.py --root REPO [--interval 0.5] [--report FILE] [--once]
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNNER = HERE / "run_hygiene.py"

SKIP_DIRS = {
    "node_modules", ".git", ".hg", ".svn", "dist", "build",
    "vendor", ".venv", "venv", "__pycache__",
}
QUIET_MARKERS = (
    ": N/A (",
    ": clean (",
    ": clean.",
    "markdownlint: clean",
    "All checks passed!",
    "repo-hygiene: PASS (",
)


def snapshot_tree(root: Path, ignore: Path | None = None) -> dict[Path, tuple[int, int]]:
    snap: dict[Path, tuple[int, int]] = {}
    resolved_ignore = ignore.resolve() if ignore else None
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        base = Path(dirpath)
        for name in filenames:
            p = (base / name).resolve()
            if resolved_ignore is not None and p == resolved_ignore:
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            snap[p] = (st.st_mtime_ns, st.st_size)
    return snap


def diff_snapshots(
    prev: dict[Path, tuple[int, int]],
    curr: dict[Path, tuple[int, int]],
) -> list[Path]:
    return sorted(p for p, sig in curr.items() if prev.get(p) != sig)


BANNER_CHARS = set("╔╗╚╝║═╦╩╠╣─│┌┐└┘▶◀▲▼ ")


def extract_findings(stdout: str, stderr: str) -> list[str]:
    lines: list[str] = []
    for chunk in (stdout, stderr):
        for raw in chunk.splitlines():
            line = raw.rstrip()
            if not line.strip():
                continue
            if all(ch in BANNER_CHARS for ch in line):
                continue
            if any(marker in line for marker in QUIET_MARKERS):
                continue
            if line.startswith("budget ") and line.endswith(" ok"):
                continue
            if line.startswith("always-on total:"):
                continue
            lines.append(line)
    return lines


def format_rel(path: Path, repo: Path) -> str:
    if path.is_relative_to(repo):
        return path.relative_to(repo).as_posix()
    return str(path)


def write_report(
    report_path: Path,
    repo: Path,
    changed: list[Path],
    returncode: int,
    stdout: str,
    stderr: str,
) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    status = "PASS (exit 0)" if returncode == 0 else f"WARN (exit {returncode})"
    out: list[str] = [
        "repo-hygiene on-write report (advisory)",
        f"time: {stamp}",
        f"root: {repo}",
        f"status: {status}",
    ]
    if changed:
        out.append("changed:")
        for p in changed:
            out.append(f"  - {format_rel(p, repo)}")
    else:
        out.append("changed: (full tree)")
    out.append("findings and fixes:")
    if returncode == 0:
        out.append("  - none (all applicable checks passed)")
    else:
        findings = extract_findings(stdout, stderr)
        if findings:
            for line in findings:
                out.append(f"  {line}")
        else:
            out.append(f"  - run_hygiene.py exited {returncode}; re-run it directly for full output.")
    body = "\n".join(out) + "\n"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(body, encoding="utf-8", newline="\n")
    return body


def run_check(
    repo: Path,
    report_path: Path,
    changed: list[Path],
    budgets: str | None = None,
) -> int:
    cmd = [sys.executable, "-B", str(RUNNER), "--root", str(repo)]
    if changed:
        cmd.extend(["--files", *[str(p) for p in changed]])
    if budgets:
        cmd.extend(["--budgets", budgets])
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    report = write_report(report_path, repo, changed, res.returncode, res.stdout, res.stderr)
    if res.returncode == 0:
        print(f"watch-hygiene: PASS ({len(changed) or 'all'} file(s)) -> {report_path}")
    else:
        print(
            f"watch-hygiene: WARN (exit {res.returncode}) -> {report_path}",
            file=sys.stderr,
        )
        sys.stderr.write(report)
    return res.returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="watch_hygiene.py", description=__doc__)
    ap.add_argument("--root", default=".", help="target tree to watch")
    ap.add_argument("--interval", type=float, default=0.5, help="poll interval in seconds")
    ap.add_argument(
        "--report",
        default=None,
        help="report path (default: <root>/.repo-hygiene/on-write-report.txt)",
    )
    ap.add_argument("--budgets", default=None, help="path to budgets.json")
    ap.add_argument("--once", action="store_true", help="check once, write report, and exit")
    ap.add_argument("--files", nargs="*", default=None, help="specific files to check with --once")
    ap.add_argument("--max-cycles", type=int, default=0, help="stop after N poll cycles (0 = forever)")
    args = ap.parse_args(argv)

    if args.interval <= 0:
        ap.error("--interval must be positive")
    if args.max_cycles < 0:
        ap.error("--max-cycles must be >= 0")

    repo = Path(args.root).resolve()
    if not repo.is_dir():
        print(
            f"watch-hygiene: no such directory: {repo}. Pass an existing path to --root.",
            file=sys.stderr,
        )
        return 2

    report_path = (
        Path(args.report).resolve()
        if args.report
        else (repo / ".repo-hygiene" / "on-write-report.txt").resolve()
    )

    if args.once:
        explicit = [
            (Path(f) if Path(f).is_absolute() else repo / f).resolve()
            for f in (args.files or [])
        ]
        run_check(repo, report_path, explicit, args.budgets)
        return 0

    print(
        f"watch-hygiene: watching {repo} (interval={args.interval}s, report={report_path}, advisory)"
    )
    prev = snapshot_tree(repo, report_path)
    cycles = 0
    try:
        while args.max_cycles == 0 or cycles < args.max_cycles:
            time.sleep(args.interval)
            cycles += 1
            curr = snapshot_tree(repo, report_path)
            changed = diff_snapshots(prev, curr)
            prev = curr
            if changed:
                run_check(repo, report_path, changed, args.budgets)
    except KeyboardInterrupt:
        print("watch-hygiene: stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
