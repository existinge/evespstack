#!/usr/bin/env python3
"""Tests for the mapped-check ladder (parent and head).

Run:
  uv run --no-project python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GATE_DIR = Path(__file__).resolve().parent.parent
LADDER = GATE_DIR / "gate" / "ladder.py"
sys.path.insert(0, str(GATE_DIR))

from gate import core  # noqa: E402


def git(repo: Path, *args: str) -> str:
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} -> {p.returncode}\n{p.stdout}\n{p.stderr}")
    return p.stdout.strip()


class LadderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.email", "ladder@example.test")
        git(self.repo, "config", "user.name", "Ladder Test")
        (self.repo / "app.txt").write_text("base\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "base")
        self.base = git(self.repo, "rev-parse", "HEAD")
        (self.repo / "app.txt").write_text("head\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "head")
        self.head = git(self.repo, "rev-parse", "HEAD")
        self.manifest = self.repo / ".verification" / "checks.json"
        self.manifest.parent.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write_manifest(self, checks: list[dict]) -> None:
        self.manifest.write_text(
            json.dumps({"schema": "verification-gate/checks@1", "checks": checks}),
            encoding="utf-8",
        )

    def run_ladder(self, *extra: str, base: str | None = None,
                   head: str | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(LADDER), "--repo", str(self.repo),
             "--base", base or self.base, "--head", head or self.head, *extra],
            capture_output=True, text=True,
        )

    def check(self, command: list[str], **overrides: object) -> dict:
        obj = {"id": "app", "command": command, "paths": ["app.txt"]}
        obj.update(overrides)
        return obj

    def test_a_check_passes_on_parent_and_head(self) -> None:
        self.write_manifest([self.check([sys.executable, "-c", "print('ok')"])])
        r = self.run_ladder()
        self.assertEqual(r.returncode, core.EXIT_OK, r.stderr)
        self.assertIn("base exit 0, head exit 0", r.stdout)
        self.assertIn("mapped paths changed", r.stdout)

    def test_a_failing_head_check_blocks(self) -> None:
        self.write_manifest([self.check([sys.executable, "-c", "import sys; sys.exit(1)"])])
        r = self.run_ladder()
        self.assertEqual(r.returncode, core.EXIT_CHECK_FAILED, r.stderr)
        self.assertIn("FAIL", r.stderr)
        self.assertIn("head exit 1", r.stderr)

    def test_a_check_that_only_passes_on_the_head_is_not_hidden(self) -> None:
        # The command must hold on the parent too: a new test that only works
        # after the change proves nothing about the parent.
        script = "import pathlib,sys; sys.exit(0 if pathlib.Path('app.txt').read_text() == 'head\\n' else 1)"
        self.write_manifest([self.check([sys.executable, "-c", script])])
        r = self.run_ladder()
        self.assertEqual(r.returncode, core.EXIT_CHECK_FAILED, r.stderr)
        self.assertIn("base exit 1", r.stderr)

    def test_same_stdout_comparison_catches_drift(self) -> None:
        self.write_manifest([self.check(
            [sys.executable, "-c", "print(open('app.txt').read().strip())"],
            compare="same_stdout",
        )])
        r = self.run_ladder()
        self.assertEqual(r.returncode, core.EXIT_CHECK_FAILED, r.stderr)
        self.assertIn("stdout differs", r.stderr)

    def test_a_mapped_path_absent_at_head_blocks(self) -> None:
        self.write_manifest([self.check([sys.executable, "-c", "print('ok')"],
                                        paths=["does/not/exist.py"])])
        r = self.run_ladder()
        self.assertEqual(r.returncode, core.EXIT_CHECK_FAILED, r.stderr)
        self.assertIn("absent at head", r.stderr)

    def test_an_optional_failure_is_reported_but_does_not_block(self) -> None:
        self.write_manifest([self.check([sys.executable, "-c", "import sys; sys.exit(1)"],
                                        required=False)])
        r = self.run_ladder()
        self.assertEqual(r.returncode, core.EXIT_OK, r.stderr)
        self.assertIn("WARN (optional)", r.stdout)

    def test_a_missing_manifest_is_an_error_not_a_pass(self) -> None:
        r = self.run_ladder()
        self.assertEqual(r.returncode, core.EXIT_ERROR, r.stderr)
        self.assertIn("no manifest", r.stderr)

    def test_the_command_is_executed_without_a_shell(self) -> None:
        # A shell metacharacter in an argument is a literal argument.
        self.write_manifest([self.check(
            [sys.executable, "-c", "import sys; print(sys.argv[1])", "a && exit 1"]
        )])
        r = self.run_ladder()
        self.assertEqual(r.returncode, core.EXIT_OK, r.stderr)
        self.assertIn("base exit 0, head exit 0", r.stdout)

    def test_worktrees_are_cleaned_up(self) -> None:
        self.write_manifest([self.check([sys.executable, "-c", "print('ok')"])])
        self.assertEqual(self.run_ladder().returncode, core.EXIT_OK)
        listing = git(self.repo, "worktree", "list")
        self.assertEqual(len(listing.splitlines()), 1, listing)

    def test_missing_map_on_a_code_diff_fails_closed(self) -> None:
        r = self.run_ladder("--require-map-for-code")
        self.assertEqual(r.returncode, core.EXIT_ERROR, r.stderr)
        self.assertIn("changes code", r.stderr)
        self.assertIn("app.txt", r.stderr)

    def test_missing_map_on_a_prose_only_diff_passes(self) -> None:
        (self.repo / "notes.md").write_text("prose\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "prose")
        prose_head = git(self.repo, "rev-parse", "HEAD")
        r = self.run_ladder("--require-map-for-code", base=self.head, head=prose_head)
        self.assertEqual(r.returncode, core.EXIT_OK, r.stderr)
        self.assertIn("prose/docs only", r.stdout)

    def test_a_docs_path_with_a_code_suffix_is_code_not_prose(self) -> None:
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "script.py").write_text("print('x')\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "docs script")
        docs_head = git(self.repo, "rev-parse", "HEAD")
        r = self.run_ladder("--require-map-for-code", base=self.head, head=docs_head)
        self.assertEqual(r.returncode, core.EXIT_ERROR, r.stderr)
        self.assertIn("docs/script.py", r.stderr)

    def test_red_to_green_passes_when_parent_fails_and_head_passes(self) -> None:
        script = ("import pathlib,sys; "
                  "sys.exit(0 if pathlib.Path('app.txt').read_text().strip() == 'head' else 1)")
        self.write_manifest([self.check([sys.executable, "-c", script],
                                        compare="red_to_green")])
        r = self.run_ladder()
        self.assertEqual(r.returncode, core.EXIT_OK, r.stderr)
        self.assertIn("red_to_green", r.stdout)
        self.assertIn("base exit 1, head exit 0", r.stdout)

    def test_red_to_green_fails_when_the_parent_also_passes(self) -> None:
        self.write_manifest([self.check([sys.executable, "-c", "print('ok')"],
                                        compare="red_to_green")])
        r = self.run_ladder()
        self.assertEqual(r.returncode, core.EXIT_CHECK_FAILED, r.stderr)
        self.assertIn("base exit 0", r.stderr)

    def test_red_to_green_fails_when_the_head_fails(self) -> None:
        self.write_manifest([self.check([sys.executable, "-c", "import sys; sys.exit(1)"],
                                        compare="red_to_green")])
        r = self.run_ladder()
        self.assertEqual(r.returncode, core.EXIT_CHECK_FAILED, r.stderr)
        self.assertIn("head exit 1", r.stderr)

    def test_red_to_green_keeps_the_other_checks_mandatory(self) -> None:
        repro = ("import pathlib,sys; "
                 "sys.exit(0 if pathlib.Path('app.txt').read_text().strip() == 'head' else 1)")
        self.write_manifest([
            self.check([sys.executable, "-c", repro], compare="red_to_green"),
            self.check([sys.executable, "-c", "import sys; sys.exit(1)"], id="other"),
        ])
        r = self.run_ladder()
        self.assertEqual(r.returncode, core.EXIT_CHECK_FAILED, r.stderr)
        self.assertIn("FAIL other", r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
