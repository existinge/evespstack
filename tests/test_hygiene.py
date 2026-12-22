#!/usr/bin/env python3
"""Tests for the repo-hygiene check pack.

Every check is proven on a real violation and a clean pass, plus the bypasses
SRE found in the Pilot 6 audit. Run from the repo-hygiene folder:

  uv run --no-project python -B tests/test_hygiene.py

Needs the tools from `npm install` and (for import-linter) `uv`.
"""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from comment_guard import main as comment_main  # noqa: E402
from markdown_budget import main as markdown_main  # noqa: E402

PY = sys.executable


def run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


def local_bin(name: str) -> str:
    ext = ".cmd" if os.name == "nt" else ""
    return str(ROOT / "node_modules" / ".bin" / (name + ext))


def run_local(name: str, args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    cmd = [local_bin(name), *args]
    if os.name == "nt":
        cmd = ["cmd", "/c", *cmd]
    return run(cmd, cwd)


def capture(fn, *args) -> tuple[int, str]:
    err = io.StringIO()
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
        code = fn(*args)
    return code, err.getvalue()


class BoundaryTests(unittest.TestCase):
    def test_depcruise_flags_forbidden_import(self) -> None:
        r = run_local("depcruise", ["--config", ".dependency-cruiser.cjs",
                                    "samples/ts/violation"], ROOT)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("renderer-must-not-import-main", r.stdout + r.stderr)

    def test_depcruise_cruises_typescript(self) -> None:
        r = run_local("depcruise", ["--config", ".dependency-cruiser.cjs",
                                    "samples/ts/violation"], ROOT)
        self.assertIn("leak.ts", r.stdout + r.stderr)

    def test_depcruise_passes_clean_tree(self) -> None:
        r = run_local("depcruise", ["--config", ".dependency-cruiser.cjs",
                                    "samples/ts/clean"], ROOT)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_depcruise_flags_nested_layout(self) -> None:
        r = run_local("depcruise", ["--config", ".dependency-cruiser.cjs",
                                    "samples/ts/nested/packages/app"], ROOT)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_eslint_flags_forbidden_import(self) -> None:
        tree = ROOT / "samples" / "ts" / "violation"
        r = run_local("eslint", ["--config", str(ROOT / "eslint.config.mjs"), "."], tree)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("restricted", (r.stdout + r.stderr).lower())

    def test_eslint_covers_typescript(self) -> None:
        tree = ROOT / "samples" / "ts" / "violation"
        r = run_local("eslint", ["--config", str(ROOT / "eslint.config.mjs"), "."], tree)
        self.assertIn("leak.ts", r.stdout + r.stderr)

    def test_eslint_passes_clean_tree(self) -> None:
        tree = ROOT / "samples" / "ts" / "clean"
        r = run_local("eslint", ["--config", str(ROOT / "eslint.config.mjs"), "."], tree)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_eslint_flags_nested_layout(self) -> None:
        tree = ROOT / "samples" / "ts" / "nested" / "packages" / "app"
        r = run_local("eslint", ["--config", str(ROOT / "eslint.config.mjs"), "."], tree)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_wrapper_makes_both_agree(self) -> None:
        nested = ROOT / "samples" / "ts" / "nested" / "packages" / "app"
        r = run([PY, str(ROOT / "scripts" / "boundary_check.py"), str(nested)], ROOT)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("depcruise=1", r.stdout + r.stderr)

    def test_import_linter_flags_forbidden_import(self) -> None:
        r = run(["uv", "run", "--no-project", "--with", "import-linter",
                 "lint-imports", "--no-cache"], ROOT / "samples" / "py" / "violation")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("BROKEN", r.stdout)

    def test_import_linter_passes_clean_tree(self) -> None:
        r = run(["uv", "run", "--no-project", "--with", "import-linter",
                 "lint-imports", "--no-cache"], ROOT / "samples" / "py" / "clean")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_html_only_tree_reports_na(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "page.html").write_text(
                "<!DOCTYPE html><html><body>hi</body></html>\n", encoding="utf-8")
            r = run([PY, str(ROOT / "scripts" / "boundary_check.py"), d], ROOT)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("N/A", r.stdout + r.stderr)

    def test_single_ts_file_is_checked(self) -> None:
        f = ROOT / "samples" / "ts" / "violation" / "src" / "renderer" / "leak.ts"
        r = run([PY, str(ROOT / "scripts" / "boundary_check.py"), str(f)], ROOT)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_single_ts_file_and_its_dir_agree_on_type_only(self) -> None:
        # A single file and its tree must give the same verdict for a type-only
        # breach (`import type`), and both tools must catch it. This was the bug:
        # the single file exited 0 because ESLint's basePath was the file's own
        # directory and dependency-cruiser skipped the type-only edge.
        tree = ROOT / "samples" / "ts" / "type-only"
        f = tree / "src" / "renderer" / "leak.ts"
        one = run([PY, str(ROOT / "scripts" / "boundary_check.py"), str(f)], ROOT)
        many = run([PY, str(ROOT / "scripts" / "boundary_check.py"), str(tree)], ROOT)
        self.assertNotEqual(one.returncode, 0, one.stdout + one.stderr)
        self.assertEqual(one.returncode, many.returncode, one.stdout + one.stderr)
        self.assertIn("depcruise=1", one.stdout + one.stderr)
        self.assertIn("eslint=1", one.stdout + one.stderr)

    def test_depcruise_follows_type_only_import(self) -> None:
        r = run_local("depcruise", ["--config", ".dependency-cruiser.cjs",
                                    "samples/ts/type-only"], ROOT)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("renderer-must-not-import-main", r.stdout + r.stderr)
        self.assertIn("leak.ts", r.stdout + r.stderr)

    def test_ancestor_node_modules_dir_still_checked(self) -> None:
        import shutil
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "node_modules" / "proj"
            shutil.copytree(ROOT / "samples" / "ts" / "violation", dest)
            r = run([PY, str(ROOT / "scripts" / "boundary_check.py"), str(dest)], ROOT)
            self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_missing_tree_is_an_error(self) -> None:
        r = run([PY, str(ROOT / "scripts" / "boundary_check.py"),
                 str(ROOT / "samples" / "does-not-exist")], ROOT)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)


class CommentGuardTests(unittest.TestCase):
    def test_flags_python_comment(self) -> None:
        self.assertEqual(comment_main([str(ROOT / "samples/comments/with_comment.py")]), 1)

    def test_passes_clean_python(self) -> None:
        self.assertEqual(comment_main([str(ROOT / "samples/comments/clean.py")]), 0)

    def test_flags_js_comment(self) -> None:
        self.assertEqual(comment_main([str(ROOT / "samples/comments/with_comment.js")]), 1)

    def test_passes_clean_js(self) -> None:
        self.assertEqual(comment_main([str(ROOT / "samples/comments/clean.js")]), 0)

    def test_flags_html_comment(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.html"
            p.write_text("<div><!-- a reasoning comment --></div>\n", encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 1)

    def test_flags_inline_script_line_comment(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.html"
            p.write_text("<script>var a = 1; // why\n</script>\n", encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 1)

    def test_flags_inline_script_block_comment(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.html"
            p.write_text("<script>/* why */ var a = 1;\n</script>\n", encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 1)

    def test_passes_clean_html_with_url(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.html"
            p.write_text(
                '<a href="https://x.test/a">x</a>\n'
                "<style>.a{color:#fff}</style>\n"
                "<script>var u = 'https://x.test/a';\n</script>\n",
                encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 0)

    def test_skip_is_reported_not_a_clean_pass(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "notes.txt"
            p.write_text("# not scanned\n", encoding="utf-8")
            code, err = capture(comment_main, [str(p)])
            self.assertEqual(code, 0, err)
            self.assertIn("skipped", err)

    def test_flags_script_close_with_space(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.html"
            p.write_text("<script>var a=1;\n// x\n</script >", encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 1)

    def test_flags_unterminated_html_comment(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.html"
            p.write_text("<div><!-- leak\n", encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 1)

    def test_flags_html_bang_close(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.html"
            p.write_text("<div><!-- x --!>\n", encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 1)

    def test_flags_gt_inside_script_attribute(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.html"
            p.write_text('<script data-x=">">var a=1; // x</script>', encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 1)

    def test_flags_comment_after_quoted_attribute_tag(self) -> None:
        # A `<style` inside an attribute value must not start a style tag and
        # hide the real comment that follows.
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.html"
            p.write_text('<div title="<style>">x</div>\n<!-- leak -->\n', encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 1)

    def test_quoted_attribute_comment_is_not_a_comment(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.html"
            p.write_text('<div title="<!-- x -->">y</div>\n', encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 0)

    def test_flags_annexb_script_comment(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.html"
            p.write_text("<script>\n<!-- leak\nvar a=1;\n</script>", encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 1)

    def test_flags_annexb_close_comment(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.html"
            p.write_text("<script>\nvar a=1;\n--> trailing\n</script>", encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 1)

    def test_arrow_not_a_comment(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.html"
            p.write_text("<script>\nconst f = x --> y;\n</script>", encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 0)

    def test_html_comment_string_in_script_not_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.html"
            p.write_text('<script>var s = "<!-- x -->";\n</script>', encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 0)

    def test_flags_regex_with_quote_comment(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.js"
            p.write_text("var r = /'/; // x\n", encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 1)

    def test_regex_literal_not_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.js"
            p.write_text("var r = /https:\\/\\/x/;\n", encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 0)

    def test_flags_js_comment_after_postfix_increment(self) -> None:
        # `a++` leaves a division, not a regex, so the following `//` is a
        # comment. (JS lexer heuristic: regex-vs-division from the last token.)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.js"
            p.write_text("let a = 1;\na++ / b; // why\n", encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 1)

    def test_flags_comment_inside_template_expression(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            for body in ("/* why */", "// why\n", "<!-- why\n"):
                p = Path(d) / "t.js"
                p.write_text(f"const s = `${{x {body} y}}`;\n", encoding="utf-8")
                self.assertEqual(comment_main([str(p)]), 1, body)

    def test_base_reports_skipped_file(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def g(*a: str) -> None:
                subprocess.run(["git", "-C", str(repo), *a], capture_output=True)
            g("init", "-q"); g("config", "user.email", "t@e.test"); g("config", "user.name", "t")
            (repo / "app.css").write_text(".a { color: red; }\n", encoding="utf-8")
            g("add", "."); g("commit", "-q", "-m", "base")
            (repo / "app.css").write_text(".a { color: red; }\n/* why */\n", encoding="utf-8")
            code, err = capture(comment_main, ["--root", str(repo), "--base", "HEAD"])
            self.assertEqual(code, 0, err)
            self.assertIn("app.css", err)
            self.assertIn("skipped", err)

    def test_allows_real_directives(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "ok.py"
            p.write_text("# noqa\n# noqa: F401\n# type: ignore\nimport os\n", encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 0)
            q = Path(d) / "ok.js"
            q.write_text("// eslint-disable-next-line no-unused-vars\n", encoding="utf-8")
            self.assertEqual(comment_main([str(q)]), 0)

    def test_flags_directive_prose_smuggling(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.py"
            p.write_text("# noqa this is prose smuggling\n", encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 1)
            q = Path(d) / "bad.js"
            q.write_text("// eslint-disable-next-line this is a long explanation of why we did it\n",
                         encoding="utf-8")
            self.assertEqual(comment_main([str(q)]), 1)

    def test_multiline_template_url_not_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t.js"
            p.write_text("const html = `\nhttps://example.com/a\n`;\n", encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 0)

    def test_flags_ruby_block(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "b.rb"
            p.write_text("=begin\nthis is a comment block\n=end\n", encoding="utf-8")
            self.assertEqual(comment_main([str(p)]), 1)

    def test_base_flags_new_and_untracked(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def g(*a: str) -> None:
                subprocess.run(["git", "-C", str(repo), *a], capture_output=True)
            g("init", "-q"); g("config", "user.email", "t@e.test"); g("config", "user.name", "t")
            (repo / "app.py").write_text("def a():\n    # old comment\n    return 1\n", encoding="utf-8")
            g("add", "."); g("commit", "-q", "-m", "base")
            (repo / "app.py").write_text(
                "def a():\n    # old comment\n    # new comment\n    return 1\n", encoding="utf-8")
            (repo / "new.py").write_text("# brand new\nx = 1\n", encoding="utf-8")
            code, err = capture(comment_main, ["--root", str(repo), "--base", "HEAD"])
            self.assertEqual(code, 1, err)
            self.assertIn("# new comment", err)
            self.assertNotIn("# old comment", err)
            self.assertIn("# brand new", err)


class MarkdownBudgetTests(unittest.TestCase):
    def md(self, scenario: str) -> int:
        return markdown_main(["--root", str(ROOT / "samples" / "docs" / scenario)])

    def test_passes_clean_tree(self) -> None:
        self.assertEqual(self.md("ok"), 0)

    def test_flags_over_budget(self) -> None:
        self.assertEqual(self.md("over"), 1)

    def test_flags_lint_failure(self) -> None:
        self.assertEqual(self.md("lintfail"), 1)

    def test_flags_unbudgeted_basename(self) -> None:
        self.assertEqual(self.md("claude"), 1)

    def test_flags_lowercase_basename(self) -> None:
        self.assertEqual(self.md("lower"), 1)

    def test_flags_link_out_split(self) -> None:
        self.assertEqual(self.md("linkout"), 1)

    def test_missing_file_is_clean_failure(self) -> None:
        code, err = capture(markdown_main,
                            ["--root", str(ROOT / "samples" / "docs" / "ok"), "nope.md"])
        self.assertEqual(code, 1, err)
        self.assertIn("cannot read", err)
        self.assertNotIn("Traceback", err)

    def test_errors_name_the_fix(self) -> None:
        code, err = capture(markdown_main,
                            ["--root", str(ROOT / "samples" / "docs" / "over")])
        self.assertEqual(code, 1, err)
        self.assertIn("Trim", err)

        code, err = capture(markdown_main,
                            ["--root", str(ROOT / "samples" / "docs" / "linkout")])
        self.assertEqual(code, 1, err)
        self.assertIn("Trim always-on docs", err)

        code, err = capture(markdown_main,
                            ["--root", str(ROOT / "samples" / "docs" / "lintfail")])
        self.assertEqual(code, 1, err)
        self.assertIn("Fix the Markdown lint errors", err)


class FleetDefaultTests(unittest.TestCase):
    def _init_git(self, repo: Path) -> None:
        for args in (
            ["init", "-q"],
            ["config", "user.email", "t@e.test"],
            ["config", "user.name", "t"],
        ):
            r = run(["git", *args], repo)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_depcruise_wrapper_prints_fix_message(self) -> None:
        r = run([PY, str(ROOT / "scripts" / "boundary_check.py"),
                 str(ROOT / "samples" / "ts" / "violation")], ROOT)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        combined = r.stdout + r.stderr
        self.assertIn("Move the shared code to", combined)
        self.assertIn("src/shared", combined)
        self.assertIn("Fix the forbidden import(s)", combined)

    def test_comment_guard_staged_initial_and_subsequent_commits(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            self._init_git(repo)
            (repo / "init.ts").write_text("export const a = 1; // initial comment\n", encoding="utf-8")
            run(["git", "add", "init.ts"], repo)
            code, err = capture(comment_main, ["--root", str(repo), "--staged"])
            self.assertEqual(code, 1, err)
            self.assertIn("initial comment", err)

            (repo / "init.ts").write_text("export const a = 1;\n", encoding="utf-8")
            run(["git", "add", "init.ts"], repo)
            code, err = capture(comment_main, ["--root", str(repo), "--staged"])
            self.assertEqual(code, 0, err)
            run(["git", "commit", "-q", "--no-verify", "-m", "base"], repo)

            (repo / "init.ts").write_text("export const a = 1;\nexport const b = 2;\n", encoding="utf-8")
            run(["git", "add", "init.ts"], repo)
            (repo / "init.ts").write_text(
                "export const a = 1;\nexport const b = 2; // unstaged comment\n", encoding="utf-8")
            code, err = capture(comment_main, ["--root", str(repo), "--staged"])
            self.assertEqual(code, 0, err)

            run(["git", "add", "init.ts"], repo)
            code, err = capture(comment_main, ["--root", str(repo), "--staged"])
            self.assertEqual(code, 1, err)
            self.assertIn("unstaged comment", err)

    def test_comment_guard_covers_mts_and_cts(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            for name in ("mod.mts", "mod.cts"):
                p = Path(d) / name
                p.write_text("export const x = 1; // why\n", encoding="utf-8")
                self.assertEqual(comment_main([str(p)]), 1, name)

    def test_adopt_ts_repo_and_run_hygiene_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            self._init_git(repo)
            (repo / "src" / "main").mkdir(parents=True)
            (repo / "src" / "renderer").mkdir(parents=True)
            (repo / "src" / "shared").mkdir(parents=True)
            (repo / "src" / "main" / "secret.ts").write_text("export const secret = 1;\n", encoding="utf-8")
            (repo / "src" / "shared" / "util.ts").write_text("export const util = 2;\n", encoding="utf-8")
            (repo / "src" / "renderer" / "ok.ts").write_text(
                "import { util } from '../shared/util';\nexport const v = util;\n", encoding="utf-8")
            (repo / "AGENTS.md").write_text("# Agents\n\nKeep instructions short.\n", encoding="utf-8")

            ad = run([PY, str(ROOT / "scripts" / "adopt.py"), str(repo)], ROOT)
            self.assertEqual(ad.returncode, 0, ad.stdout + ad.stderr)
            self.assertTrue((repo / ".dependency-cruiser.cjs").is_file())
            self.assertTrue((repo / "eslint.config.mjs").is_file())
            self.assertTrue((repo / ".repo-hygiene" / "budgets.json").is_file())
            self.assertTrue((repo / ".github" / "workflows" / "repo-hygiene.yml").is_file())
            self.assertTrue((repo / ".git" / "hooks" / "pre-commit").is_file())
            self.assertFalse((repo / ".importlinter").exists())

            clean = run([PY, str(ROOT / "scripts" / "run_hygiene.py"), "--root", str(repo)], ROOT)
            self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
            self.assertIn("repo-hygiene: PASS", clean.stdout)

            (repo / "src" / "renderer" / "leak.ts").write_text(
                "import { secret } from '../main/secret';\nexport const leak = secret;\n", encoding="utf-8")
            bad = run([PY, str(ROOT / "scripts" / "run_hygiene.py"), "--root", str(repo)], ROOT)
            self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
            combined = bad.stdout + bad.stderr
            self.assertIn("src/shared", combined)
            self.assertIn("js-ts-boundary", combined)

    def test_adopt_py_repo_and_run_hygiene_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            self._init_git(repo)
            (repo / "billing").mkdir()
            (repo / "billing" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "billing" / "db.py").write_text("def fetch():\n    return 1\n", encoding="utf-8")
            (repo / "billing" / "service.py").write_text(
                "from billing import db\n\n\ndef read():\n    return db.fetch()\n", encoding="utf-8")
            (repo / "billing" / "web.py").write_text(
                "from billing import service\n\n\ndef handler():\n    return service.read()\n", encoding="utf-8")

            ad = run([PY, str(ROOT / "scripts" / "adopt.py"), str(repo)], ROOT)
            self.assertEqual(ad.returncode, 0, ad.stdout + ad.stderr)
            self.assertTrue((repo / ".importlinter").is_file())
            self.assertTrue((repo / "ruff.toml").is_file())
            self.assertTrue((repo / ".markdownlint.json").is_file())
            self.assertTrue((repo / ".vscode" / "settings.json").is_file())
            self.assertTrue((repo / ".vscode" / "extensions.json").is_file())
            self.assertIn("root_package = billing", (repo / ".importlinter").read_text(encoding="utf-8"))
            self.assertFalse((repo / ".dependency-cruiser.cjs").exists())

            clean = run([PY, str(ROOT / "scripts" / "run_hygiene.py"), "--root", str(repo)], ROOT)
            self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
            self.assertIn("python-boundary: clean", clean.stdout)
            self.assertIn("python-lint: clean", clean.stdout)

            (repo / "billing" / "web.py").write_text(
                "from billing import db\n\n\ndef handler():\n    return db.fetch()\n", encoding="utf-8")
            bad = run([PY, str(ROOT / "scripts" / "run_hygiene.py"), "--root", str(repo)], ROOT)
            self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
            combined = bad.stdout + bad.stderr
            self.assertIn("BROKEN", combined)
            self.assertIn("call billing.service", combined)

    def test_adopt_preserves_custom_config_unless_forced(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            self._init_git(repo)
            custom = "module.exports = { forbidden: [] };\n"
            (repo / ".dependency-cruiser.cjs").write_text(custom, encoding="utf-8")
            ad = run([PY, str(ROOT / "scripts" / "adopt.py"), "--stack", "ts", str(repo)], ROOT)
            self.assertEqual(ad.returncode, 0, ad.stdout + ad.stderr)
            self.assertIn("kept: .dependency-cruiser.cjs", ad.stdout)
            self.assertEqual((repo / ".dependency-cruiser.cjs").read_text(encoding="utf-8"), custom)

            forced = run([PY, str(ROOT / "scripts" / "adopt.py"), "--stack", "ts", "--force", str(repo)], ROOT)
            self.assertEqual(forced.returncode, 0, forced.stdout + forced.stderr)
            self.assertIn("updated: .dependency-cruiser.cjs", forced.stdout)
            self.assertIn("renderer-must-not-import-main", (repo / ".dependency-cruiser.cjs").read_text(encoding="utf-8"))

    def test_adopted_files_pass_comment_guard(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            self._init_git(repo)
            ad = run([PY, str(ROOT / "scripts" / "adopt.py"), "--stack", "all", str(repo)], ROOT)
            self.assertEqual(ad.returncode, 0, ad.stdout + ad.stderr)
            code, err = capture(
                comment_main,
                [
                    str(repo / ".dependency-cruiser.cjs"),
                    str(repo / "eslint.config.mjs"),
                    str(repo / ".github" / "workflows" / "repo-hygiene.yml"),
                ],
            )
            self.assertEqual(code, 0, err)

    def test_pre_commit_hook_blocks_violation_and_allows_clean_commit(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            self._init_git(repo)
            (repo / "src" / "main").mkdir(parents=True)
            (repo / "src" / "renderer").mkdir(parents=True)
            (repo / "src" / "shared").mkdir(parents=True)
            (repo / "src" / "main" / "secret.ts").write_text("export const secret = 1;\n", encoding="utf-8")
            (repo / "src" / "shared" / "util.ts").write_text("export const util = 2;\n", encoding="utf-8")
            (repo / "src" / "renderer" / "ok.ts").write_text(
                "import { util } from '../shared/util';\nexport const v = util;\n", encoding="utf-8")
            (repo / "AGENTS.md").write_text("# Agents\n\nKeep instructions short.\n", encoding="utf-8")

            ad = run([PY, str(ROOT / "scripts" / "adopt.py"), str(repo)], ROOT)
            self.assertEqual(ad.returncode, 0, ad.stdout + ad.stderr)

            run(["git", "add", "."], repo)
            ok_commit = run(["git", "commit", "-q", "-m", "clean initial commit"], repo)
            self.assertEqual(ok_commit.returncode, 0, ok_commit.stdout + ok_commit.stderr)

            (repo / "src" / "renderer" / "ok.ts").write_text(
                "import { util } from '../shared/util';\nexport const v = util; // sneaky comment\n",
                encoding="utf-8",
            )
            run(["git", "add", "src/renderer/ok.ts"], repo)
            blocked = run(["git", "commit", "-q", "-m", "should fail"], repo)
            self.assertNotEqual(blocked.returncode, 0, blocked.stdout + blocked.stderr)
            self.assertIn("blocked by repo-hygiene", blocked.stdout + blocked.stderr)

            (repo / "src" / "renderer" / "ok.ts").write_text(
                "import { secret } from '../main/secret';\nexport const v = secret;\n",
                encoding="utf-8",
            )
            run(["git", "add", "src/renderer/ok.ts"], repo)
            blocked_boundary = run(["git", "commit", "-q", "-m", "should fail boundary"], repo)
            self.assertNotEqual(blocked_boundary.returncode, 0, blocked_boundary.stdout + blocked_boundary.stderr)
            self.assertIn("src/shared", blocked_boundary.stdout + blocked_boundary.stderr)


class PreEditorLinterTests(unittest.TestCase):
    def _init_git(self, repo: Path) -> None:
        for args in (
            ["init", "-q"],
            ["config", "user.email", "t@e.test"],
            ["config", "user.name", "t"],
        ):
            r = run(["git", *args], repo)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_ruff_in_unified_runner_flags_violation_and_names_fix(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            self._init_git(repo)
            (repo / "billing").mkdir()
            (repo / "billing" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "billing" / "db.py").write_text("import os\n\n\ndef fetch():\n    return 1\n", encoding="utf-8")
            (repo / "billing" / "service.py").write_text(
                "from billing import db\n\n\ndef read():\n    return db.fetch()\n", encoding="utf-8")
            (repo / "billing" / "web.py").write_text(
                "from billing import service\n\n\ndef handler():\n    return service.read()\n", encoding="utf-8")

            ad = run([PY, str(ROOT / "scripts" / "adopt.py"), str(repo)], ROOT)
            self.assertEqual(ad.returncode, 0, ad.stdout + ad.stderr)

            bad = run([PY, str(ROOT / "scripts" / "run_hygiene.py"), "--root", str(repo)], ROOT)
            self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
            combined = bad.stdout + bad.stderr
            self.assertIn("F401", combined)
            self.assertIn("help:", combined)
            self.assertIn("ruff check --fix", combined)
            self.assertIn("python-lint", combined)

            (repo / "billing" / "db.py").write_text("def fetch():\n    return 1\n", encoding="utf-8")
            clean = run([PY, str(ROOT / "scripts" / "run_hygiene.py"), "--root", str(repo)], ROOT)
            self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
            self.assertIn("python-lint: clean", clean.stdout)

    def test_run_hygiene_files_mode_scopes_to_changed_files(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            self._init_git(repo)
            (repo / "src" / "main").mkdir(parents=True)
            (repo / "src" / "renderer").mkdir(parents=True)
            (repo / "src" / "shared").mkdir(parents=True)
            (repo / "src" / "main" / "secret.ts").write_text("export const secret = 1;\n", encoding="utf-8")
            (repo / "src" / "shared" / "util.ts").write_text("export const util = 2;\n", encoding="utf-8")
            (repo / "src" / "renderer" / "ok.ts").write_text(
                "import { util } from '../shared/util';\nexport const v = util;\n", encoding="utf-8")
            (repo / "src" / "renderer" / "leak.ts").write_text(
                "import { secret } from '../main/secret';\nexport const leak = secret;\n", encoding="utf-8")

            ad = run([PY, str(ROOT / "scripts" / "adopt.py"), str(repo)], ROOT)
            self.assertEqual(ad.returncode, 0, ad.stdout + ad.stderr)

            ok_only = run(
                [PY, str(ROOT / "scripts" / "run_hygiene.py"), "--root", str(repo), "--files", "src/renderer/ok.ts"],
                ROOT,
            )
            self.assertEqual(ok_only.returncode, 0, ok_only.stdout + ok_only.stderr)

            leak_only = run(
                [PY, str(ROOT / "scripts" / "run_hygiene.py"), "--root", str(repo), "--files", "src/renderer/leak.ts"],
                ROOT,
            )
            self.assertEqual(leak_only.returncode, 1, leak_only.stdout + leak_only.stderr)
            self.assertIn("src/shared", leak_only.stdout + leak_only.stderr)

    def test_watch_hygiene_uses_stdlib_only(self) -> None:
        import ast

        tree = ast.parse((ROOT / "scripts" / "watch_hygiene.py").read_text(encoding="utf-8"))
        stdlib = sys.stdlib_module_names
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertIn(alias.name.split(".")[0], stdlib)
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertIn(node.module.split(".")[0], stdlib)

    def test_watch_hygiene_once_writes_advisory_report_with_finding_and_fix(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            self._init_git(repo)
            (repo / "app").mkdir()
            (repo / "app" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "app" / "db.py").write_text("def fetch():\n    return 1\n", encoding="utf-8")
            (repo / "app" / "web.py").write_text("def index():\n    return 2\n", encoding="utf-8")
            (repo / "app" / "calc.py").write_text("import json\n\n\ndef add(a, b):\n    return a + b\n", encoding="utf-8")
            ad = run([PY, str(ROOT / "scripts" / "adopt.py"), str(repo)], ROOT)
            self.assertEqual(ad.returncode, 0, ad.stdout + ad.stderr)

            report_file = repo / ".repo-hygiene" / "on-write-report.txt"
            warn = run(
                [
                    PY,
                    str(ROOT / "scripts" / "watch_hygiene.py"),
                    "--root",
                    str(repo),
                    "--once",
                    "--files",
                    "app/calc.py",
                ],
                ROOT,
            )
            self.assertEqual(warn.returncode, 0, warn.stdout + warn.stderr)
            self.assertTrue(report_file.is_file())
            report_text = report_file.read_text(encoding="utf-8")
            self.assertIn("status: WARN (exit 1)", report_text)
            self.assertIn("app/calc.py", report_text)
            self.assertIn("F401", report_text)
            self.assertIn("ruff check --fix", report_text)

            (repo / "app" / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            clean = run(
                [
                    PY,
                    str(ROOT / "scripts" / "watch_hygiene.py"),
                    "--root",
                    str(repo),
                    "--once",
                    "--files",
                    "app/calc.py",
                ],
                ROOT,
            )
            self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
            clean_text = report_file.read_text(encoding="utf-8")
            self.assertIn("status: PASS (exit 0)", clean_text)
            self.assertIn("none (all applicable checks passed)", clean_text)

    def test_watch_hygiene_polling_detects_live_write_without_self_trigger(self) -> None:
        import time

        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            self._init_git(repo)
            (repo / "app").mkdir()
            (repo / "app" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "app" / "db.py").write_text("def fetch():\n    return 1\n", encoding="utf-8")
            (repo / "app" / "web.py").write_text("def index():\n    return 2\n", encoding="utf-8")
            target = repo / "app" / "mod.py"
            target.write_text("def ok():\n    return 1\n", encoding="utf-8")
            ad = run([PY, str(ROOT / "scripts" / "adopt.py"), str(repo)], ROOT)
            self.assertEqual(ad.returncode, 0, ad.stdout + ad.stderr)

            report_file = repo / ".repo-hygiene" / "on-write-report.txt"
            proc = subprocess.Popen(
                [
                    PY,
                    "-B",
                    str(ROOT / "scripts" / "watch_hygiene.py"),
                    "--root",
                    str(repo),
                    "--interval",
                    "0.1",
                    "--max-cycles",
                    "12",
                ],
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                time.sleep(0.25)
                target.write_text("import sys\n\n\ndef ok():\n    return 1\n", encoding="utf-8")
                stdout, stderr = proc.communicate(timeout=20)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

            self.assertEqual(proc.returncode, 0, stdout + stderr)
            self.assertTrue(report_file.is_file(), stdout + stderr)
            report_text = report_file.read_text(encoding="utf-8")
            self.assertIn("status: WARN (exit 1)", report_text)
            self.assertIn("app/mod.py", report_text)
            self.assertIn("F401", report_text)
            self.assertEqual(stderr.count("watch-hygiene: WARN"), 1, stderr)

    def test_vscode_dropin_configs_valid_and_point_to_real_configs(self) -> None:
        import json

        ext = json.loads((ROOT / ".vscode" / "extensions.json").read_text(encoding="utf-8"))
        recs = ext["recommendations"]
        self.assertEqual(
            recs,
            ["dbaeumer.vscode-eslint", "charliermarsh.ruff", "DavidAnson.vscode-markdownlint"],
        )
        self.assertNotIn("SonarSource.sonarlint-vscode", recs)

        settings = json.loads((ROOT / ".vscode" / "settings.json").read_text(encoding="utf-8"))
        self.assertTrue(settings["eslint.useFlatConfig"])
        self.assertTrue(settings["ruff.enable"])
        self.assertTrue((ROOT / settings["eslint.options"]["overrideConfigFile"]).is_file())
        self.assertTrue((ROOT / settings["ruff.configuration"]).is_file())
        self.assertTrue((ROOT / settings["markdownlint.config"]["extends"]).is_file())

        with tempfile.TemporaryDirectory() as d:
            ts_repo = Path(d) / "ts_only"
            ts_repo.mkdir()
            (ts_repo / "package.json").write_text('{"name":"demo"}\n', encoding="utf-8")
            ad = run([PY, str(ROOT / "scripts" / "adopt.py"), str(ts_repo)], ROOT)
            self.assertEqual(ad.returncode, 0, ad.stdout + ad.stderr)
            ts_settings = json.loads((ts_repo / ".vscode" / "settings.json").read_text(encoding="utf-8"))
            self.assertTrue((ts_repo / ts_settings["eslint.options"]["overrideConfigFile"]).is_file())
            self.assertTrue((ts_repo / ts_settings["markdownlint.config"]["extends"]).is_file())
            self.assertNotIn("ruff.configuration", ts_settings)


if __name__ == "__main__":
    unittest.main(verbosity=2)
