"""Guard the .importlinter contract that keeps gate/core.py standard-library only.

The forbidden contract names every CLI module, but a new CLI added later would
not be forbidden until someone edits the list. These tests read the contract
back and cross-check it against the modules actually present, so an omitted CLI
fails here, and they AST-check core.py so the rule holds even without the
import-linter dependency installed.
"""

from __future__ import annotations

import ast
import configparser
import unittest
from pathlib import Path

GATE_DIR = Path(__file__).resolve().parent.parent
PACKAGE_DIR = GATE_DIR / "gate"
REPO_ROOT = GATE_DIR.parent.parent


def find_importlinter() -> Path:
    """Return the .importlinter that governs gate/, at the tool or the repo root."""
    for candidate in (GATE_DIR / ".importlinter", REPO_ROOT / ".importlinter"):
        if candidate.is_file():
            return candidate
    raise AssertionError("no .importlinter found next to gate/ or at the repo root")


def load_forbidden_contract(path: Path) -> configparser.SectionProxy:
    """Return the first `forbidden` contract section in an .importlinter file."""
    parser = configparser.ConfigParser()
    parser.read(path, encoding="utf-8")
    for section in parser.sections():
        if section.startswith("importlinter:contract:") and parser[section].get("type") == "forbidden":
            return parser[section]
    raise AssertionError(f"no forbidden contract in {path}")


def listed_modules(contract: configparser.SectionProxy, key: str) -> set[str]:
    return set(contract.get(key, "").split())


def cli_module_names() -> set[str]:
    """Every gate/ module except core and the package __init__, as gate.<name>."""
    names = set()
    for path in PACKAGE_DIR.glob("*.py"):
        if path.stem in ("__init__", "core"):
            continue
        names.add(f"gate.{path.stem}")
    return names


def imported_module_names(source: Path) -> set[str]:
    """Every module name core.py imports, resolving relative imports to gate.*."""
    tree = ast.parse(source.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module is None:
                base = "gate"
            elif node.level:
                base = f"gate.{node.module}"
            else:
                base = node.module
            found.add(base)
            if base == "gate":
                found.update(f"gate.{alias.name}" for alias in node.names)
    return found


class ImportBoundaryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.contract = load_forbidden_contract(find_importlinter())

    def test_core_import_ban_is_transitive(self) -> None:
        value = self.contract.get("allow_indirect_imports", "").strip().lower()
        self.assertEqual(value, "false")

    def test_core_is_the_only_source_module(self) -> None:
        self.assertEqual(listed_modules(self.contract, "source_modules"), {"gate.core"})

    def test_every_cli_module_is_forbidden(self) -> None:
        forbidden = listed_modules(self.contract, "forbidden_modules")
        missing = cli_module_names() - forbidden
        self.assertEqual(missing, set(), f"forbidden_modules is missing: {sorted(missing)}")

    def test_core_imports_no_forbidden_module(self) -> None:
        forbidden = listed_modules(self.contract, "forbidden_modules")
        imported = imported_module_names(PACKAGE_DIR / "core.py")
        self.assertEqual(imported & forbidden, set())


if __name__ == "__main__":
    unittest.main()
