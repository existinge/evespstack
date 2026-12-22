#!/usr/bin/env python3
"""Tests for the kernel-registry drift checker."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GATE_DIR = Path(__file__).resolve().parent.parent
DRIFT = GATE_DIR / "scripts" / "check_registry_drift.py"

RUNTIMES = (
    "evespstack",
    "yeobaek",
    "telstar",
    "verification-gate",
    "repo-hygiene",
    "eval-harness",
    "loop-judge",
)


def runtime_row(name: str, spec: str = "runtime note") -> dict:
    return {
        "id": f"runtime:{name}",
        "natural_key": f"runtime:{name}",
        "kind": "runtime",
        "name": name,
        "spec": spec,
        "status": "active",
        "updated_at": "2026-12-22 00:00:00",
    }


class RegistryDriftTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.registry = self.dir / "registry.json"
        self.rulesets = self.dir / "rulesets.json"
        self.rollout = self.dir / "rollout.md"
        self.write_valid()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write_valid(self) -> None:
        rows = [runtime_row(name) for name in RUNTIMES]
        for row in rows:
            if row["name"] == "evespstack":
                row["spec"] = "existinge/evespstack; Ruleset 30224973 active on main; checks active"
        self.registry.write_text(json.dumps(rows), encoding="utf-8")
        self.rulesets.write_text(
            json.dumps({"rulesets": [
                {"repo": "existinge/evespstack", "id": "30224973",
                 "enforcement": "active", "verified": True,
                 "required_checks": ["hygiene", "formal-models", "verdict-receipt"]},
                {"repo": "existinge/yeobaek", "id": None,
                 "enforcement": "unknown", "verified": False},
                {"repo": "existinge/telstar", "id": None,
                 "enforcement": "unknown", "verified": False},
            ]}),
            encoding="utf-8",
        )
        self.rollout.write_text(
            "# Fleet rollout\n\n"
            "| existinge/evespstack | required check active via Ruleset 30224973 on main |\n",
            encoding="utf-8",
        )

    def run_drift(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(DRIFT), "--registry-json", str(self.registry),
             "--rulesets-json", str(self.rulesets), "--rollout-md", str(self.rollout)],
            capture_output=True, text=True,
        )

    def test_valid_snapshot_is_clean(self) -> None:
        r = self.run_drift()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_missing_runtime_is_drift(self) -> None:
        rows = json.loads(self.registry.read_text(encoding="utf-8"))
        rows = [row for row in rows if row["name"] != "eval-harness"]
        self.registry.write_text(json.dumps(rows), encoding="utf-8")
        r = self.run_drift()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("eval-harness", r.stdout)

    def test_registry_blocked_while_ruleset_active_is_drift(self) -> None:
        rows = json.loads(self.registry.read_text(encoding="utf-8"))
        for row in rows:
            if row["name"] == "evespstack":
                row["spec"] = "existinge/evespstack; required checks blocked - needs sign-in"
        self.registry.write_text(json.dumps(rows), encoding="utf-8")
        r = self.run_drift()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("blocked", r.stdout)

    def test_rollout_blocked_while_ruleset_active_is_drift(self) -> None:
        self.rollout.write_text(
            "# Fleet rollout\n\n"
            "| existinge/evespstack | required check blocked - needs sign-in or token |\n",
            encoding="utf-8",
        )
        r = self.run_drift()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("rollout", r.stdout)

    def test_ruleset_repo_without_runtime_is_drift(self) -> None:
        data = json.loads(self.rulesets.read_text(encoding="utf-8"))
        data["rulesets"].append({"repo": "existinge/unknown-repo", "enforcement": "active",
                                 "verified": True})
        self.rulesets.write_text(json.dumps(data), encoding="utf-8")
        r = self.run_drift()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("unknown-repo", r.stdout)


if __name__ == "__main__":
    unittest.main()
