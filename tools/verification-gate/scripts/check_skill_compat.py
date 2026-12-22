#!/usr/bin/env python3
"""Deterministic skill/gate compatibility check.

The verification-gate skill ships a receipt example in
references/gate-details.md, and the verified-loop skill assumes either the
sibling eve-workforce-kernel skill or a declared alternative. Both are prose
today, so either can drift from the gate code that must accept it. This script
reads the doc example back through the real gate (gate.core.validate_receipt
and gate.core.validate_citation), requires a PASS / PASS+NOTES example to carry
at least one file citation, and requires every installed verified-loop seat to
have the sibling kernel skill or to declare the supported alternative.

Standard library only. The gate package is imported from the sibling
tools/verification-gate tree, not installed.

Usage:
  python scripts/check_skill_compat.py --gate-details PATH
  python scripts/check_skill_compat.py --verified-loop-seat DIR
  python scripts/check_skill_compat.py --agents-root DIR
Exit 0 compatible, 1 drift, 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

GATE_DIR = Path(__file__).resolve().parent.parent
if str(GATE_DIR) not in sys.path:
    sys.path.insert(0, str(GATE_DIR))

from gate import core  # noqa: E402

PASS_VERDICTS = ("PASS", "PASS+NOTES")
KERNEL_ALTERNATIVE_MARKER = "kernel-alternative:"

_JSON_FENCE = re.compile(r"^```json\s*$", re.IGNORECASE)
_ANY_FENCE = re.compile(r"^```\s*$")


def extract_json_blocks(text: str) -> list[tuple[int, object]]:
    """Return (opening-fence line number, parsed object) for every ```json block."""
    blocks: list[tuple[int, object]] = []
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        if not _JSON_FENCE.match(lines[index]):
            index += 1
            continue
        start = index + 1
        body: list[str] = []
        index += 1
        while index < len(lines) and not _ANY_FENCE.match(lines[index]):
            body.append(lines[index])
            index += 1
        if index >= len(lines):
            raise ValueError(f"unterminated ```json fence opened at line {start}")
        try:
            blocks.append((start, json.loads("\n".join(body))))
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSON in the block at line {start}: {exc}") from exc
        index += 1
    return blocks


def check_gate_details(path: Path | str) -> list[str]:
    """Return one problem per receipt example that the real gate would refuse."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        return [f"{path}: cannot read: {exc}"]
    try:
        blocks = extract_json_blocks(text)
    except ValueError as exc:
        return [f"{path}: {exc}"]
    if not blocks:
        return [f"{path}: no fenced ```json receipt example to validate"]
    problems: list[str] = []
    for line, obj in blocks:
        where = f"{path}:{line}"
        try:
            core.validate_receipt(obj)
        except core.GateError as exc:
            problems.append(f"{where}: receipt@2 does not validate: {exc}")
            continue
        verdict = obj.get("verdict") if isinstance(obj, dict) else None
        if verdict not in PASS_VERDICTS:
            continue
        proof = obj.get("proof")
        if not isinstance(proof, list) or not proof:
            problems.append(f"{where}: a {verdict} receipt must carry proof")
            continue
        for index, citation in enumerate(proof):
            try:
                core.validate_citation(citation, index)
            except core.GateError as exc:
                problems.append(f"{where}: proof[{index}] is invalid: {exc}")
        if not any(isinstance(c, dict) and c.get("kind") == "file" for c in proof):
            problems.append(
                f"{where}: a {verdict} receipt needs at least one file citation "
                f"(a command citation is attested, not checked)"
            )
    return problems


def declares_kernel_alternative(text: str) -> bool:
    """True when the text declares the kernel-alternative marker with a value."""
    for line in text.splitlines():
        stripped = line.strip()
        at = stripped.lower().find(KERNEL_ALTERNATIVE_MARKER)
        if at != -1 and stripped[at + len(KERNEL_ALTERNATIVE_MARKER):].strip():
            return True
    return False


def check_verified_loop_seat(skills_dir: Path | str) -> list[str]:
    """Return a problem when a seat has neither the kernel sibling nor the marker."""
    skills_dir = Path(skills_dir)
    loop = skills_dir / "verified-loop" / "SKILL.md"
    if not loop.is_file():
        return [f"{skills_dir}: verified-loop/SKILL.md is missing"]
    if (skills_dir / "eve-workforce-kernel" / "SKILL.md").is_file():
        return []
    try:
        text = loop.read_text(encoding="utf-8")
    except OSError as exc:
        return [f"{loop}: cannot read: {exc}"]
    if declares_kernel_alternative(text):
        return []
    return [
        f"{loop}: no sibling eve-workforce-kernel/SKILL.md and no "
        f"{KERNEL_ALTERNATIVE_MARKER!r} declaration"
    ]


def audit_agents_root(root: Path | str) -> tuple[list[str], int]:
    """Audit every installed seat under *root*. Returns (problems, seats checked)."""
    root = Path(root)
    if not root.is_dir():
        return [f"--agents-root {root} is not a directory"], 0
    problems: list[str] = []
    seats_checked = 0
    for seat in sorted(path for path in root.iterdir() if path.is_dir()):
        for skills_dir in (seat / ".agents" / "skills", seat / ".claude" / "skills"):
            if not (skills_dir / "verification-gate").is_dir() and not (
                skills_dir / "verified-loop"
            ).is_dir():
                continue
            seats_checked += 1
            details = skills_dir / "verification-gate" / "references" / "gate-details.md"
            if details.is_file():
                problems.extend(check_gate_details(details))
            else:
                problems.append(f"{details}: gate-details.md is missing")
            problems.extend(check_verified_loop_seat(skills_dir))
    return problems, seats_checked


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--gate-details", type=Path, action="append", default=[],
        help="validate one gate-details.md (repeatable)",
    )
    parser.add_argument(
        "--verified-loop-seat", type=Path, action="append", default=[],
        help="check one skills directory's verified-loop seat (repeatable)",
    )
    parser.add_argument(
        "--agents-root", type=Path,
        help="audit every installed seat under a directory of agents",
    )
    args = parser.parse_args(argv)

    if not (args.gate_details or args.verified_loop_seat or args.agents_root):
        parser.error("give --gate-details, --verified-loop-seat or --agents-root")

    problems: list[str] = []
    checked = 0
    for path in args.gate_details:
        problems.extend(check_gate_details(path))
        checked += 1
    for skills_dir in args.verified_loop_seat:
        problems.extend(check_verified_loop_seat(skills_dir))
        checked += 1
    if args.agents_root:
        root_problems, seats = audit_agents_root(args.agents_root)
        problems.extend(root_problems)
        checked += seats

    for problem in problems:
        print(f"DRIFT {problem}", file=sys.stderr)
    if problems:
        print(f"{len(problems)} skill/gate compatibility problem(s)", file=sys.stderr)
        return 1
    print(f"skill/gate schema compatible ({checked} target(s) checked)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
