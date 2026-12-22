# repo-hygiene

A small, offline check pack that makes the wrong code and the wrong prose hard
to express: dependency boundaries (JS/TS and Python), Python linting (Ruff), a
comment guard, and a markdown budget. Rung D of the Grok-Bot-loop program.
Local only, $0, no deploy, no global install; dependencies are installed into
this folder or run on demand via `uv`.

## Checks

| Check | Tool (licence) | Rule |
| --- | --- | --- |
| JS/TS imports (graph) | dependency-cruiser (MIT) | `.../renderer/**` must not import `.../main/**` |
| JS/TS imports (ESLint) | eslint + eslint-plugin-import + @typescript-eslint/parser (MIT) | same boundary, as an ESLint error |
| Python imports | import-linter (BSD-2) | `myapp.web` must not import `myapp.db` |
| Python lint | ruff (MIT, via `uv`) | syntax, pyflakes, bugbear, and style errors (`ruff.toml`) |
| Comments | `scripts/comment_guard.py` | fail on inline comments; the why goes in the code or a test |
| Docs | markdownlint-cli2 (MIT) + `scripts/markdown_budget.py` | lint must pass (`.markdownlint.json`); docs stay under a byte budget |

Installed / cached versions: dependency-cruiser 18.9.1, eslint 9.39.5,
eslint-plugin-import 2.32.0, @typescript-eslint/parser 8.77.0, typescript 5.9.3,
eslint-import-resolver-typescript 4.4.6, markdownlint-cli2 0.25.0
(markdownlint 0.42.2), import-linter 2.18, ruff 0.17.8 (via `uv`).

## What runs when (on-write to pre-commit to CI)

Every stage runs the **same** unified runner (`scripts/run_hygiene.py`) and the
**same** repo-hygiene configs. No rules are duplicated; feedback simply arrives
earlier while the blocking gates stay authoritative.

| Stage | Trigger | Command / Mechanism | Mode | Scope |
| --- | --- | --- | --- | --- |
| On-write (pre-editor) | File write while editing | `scripts/watch_hygiene.py` -> `run_hygiene.py --root <repo> --files <changed>` | Advisory (warns and writes report) | Changed files only |
| Editor (when installed) | Open / save in VS Code or Cursor | Drop-in `.vscode/` (`settings.json`, `extensions.json`) for ESLint, markdownlint, and Ruff | Advisory / fix-on-save | Active editor files |
| Pre-commit | `git commit` | `hooks/pre-commit` -> `run_hygiene.py --root <repo> --staged` | Blocking (exit 1 stops commit) | Repo boundaries + Ruff + markdown + staged comments |
| CI | Pull request | `.github/workflows/repo-hygiene.yml` -> `run_hygiene.py --root <head> --base <base>` | Blocking (trusted base checkout) | Full PR head + new comments since base |

## Start the on-write watcher (pre-editor)

`scripts/watch_hygiene.py` uses only the Python standard library (zero new
dependencies). It polls a target tree for file writes, runs `run_hygiene.py`
over the changed files, and writes a short report naming each finding and its
fix (default: `<repo>/.repo-hygiene/on-write-report.txt`):

```sh
uv run --no-project python -B scripts/watch_hygiene.py --root /path/to/repo
```

Useful options:

```sh
uv run --no-project python -B scripts/watch_hygiene.py --root /path/to/repo --interval 0.5 --report /tmp/hygiene.txt
uv run --no-project python -B scripts/watch_hygiene.py --root /path/to/repo --once
uv run --no-project python -B scripts/watch_hygiene.py --root /path/to/repo --once --files src/app.py
```

The watcher stays advisory (it warns and refreshes the report without blocking
the editor or agent loop) so pre-commit and CI remain the unbypassable gates.

## Drop-in editor config (`.vscode/`)

`.vscode/extensions.json` and `.vscode/settings.json` are ready to drop into any
repo (Cursor reads `.vscode/` as well). They activate ESLint (flat config),
Ruff, and markdownlint the day an editor is installed, pointing directly at
`eslint.config.mjs`, `ruff.toml`, and `.markdownlint.json`. SonarLint is
intentionally omitted because it has no headless CLI for editor-free workflows.

## Adopt in one move (fleet default)

Any repository can adopt the per-stack configs, markdown byte budget, `.vscode/`
editor config, pre-commit hook, and CI workflow in one command (existing files
are kept unless `--force` is passed):

```sh
uv run --no-project python -B <path-to-repo-hygiene>/scripts/adopt.py /path/to/repo
```

`adopt.py` detects stacks automatically (`--stack auto|ts|py|all` overrides it,
`--py-package <pkg>` sets the Python root package) and drops in:

| Stack / layer | Drop-in default in `repo-hygiene` | Installed into target repo |
| --- | --- | --- |
| JS / TS | `defaults/ts/.dependency-cruiser.cjs`, `defaults/ts/eslint.config.mjs` | `.dependency-cruiser.cjs`, `eslint.config.mjs` |
| Python | `defaults/py/.importlinter`, `defaults/py/ruff.toml` | `.importlinter`, `ruff.toml` (skipped if `pyproject.toml` already configures them) |
| Docs | `defaults/docs/budgets.json`, `defaults/docs/.markdownlint.json` | `.repo-hygiene/budgets.json`, `.markdownlint.json` |
| Editor (`.vscode/`) | `.vscode/settings.json`, `.vscode/extensions.json` | `.vscode/settings.json`, `.vscode/extensions.json` |
| Pre-commit loop | `hooks/pre-commit` | `.git/hooks/pre-commit` (wired to this `repo-hygiene` install via `REPO_HYGIENE_DIR`) |
| CI loop | `.github/workflows/repo-hygiene.yml` | `.github/workflows/repo-hygiene.yml` |

Every check follows the **error names the fix** convention:

- `dependency-cruiser` runs with `--output-type err-long` so the rule `comment`
  naming the target module (`src/shared`) prints on every failure.
- `eslint` prints the restricted-path `message` naming `src/shared`, and the
  drop-in `eslint.config.mjs` resolves plugins locally first, then falls back to
  `REPO_HYGIENE_DIR/node_modules` so adopting repos need no extra `npm install`.
- `import-linter` names the fix in the contract `name` (`web must not import db;
  call <pkg>.service or move shared code to <pkg>.shared instead`).
- `ruff` runs via `uv run --no-project --with ruff ruff check` (MIT), printing
  per-finding `help:` fixes and the exact `ruff check --fix` command on failure.
- `comment_guard.py` prints fix guidance on every hit (move the why into code
  names/types or tests) and supports `--staged` for pre-commit.
- `markdown_budget.py` names the fix on per-file cap, always-on cap, and
  `markdownlint` failures.

## Run in the loop (pre-commit and CI)

Unified runner (detects stacks, uses the repo's adopted configs, runs all
applicable checks):

```sh
uv run --no-project python -B scripts/run_hygiene.py --root /path/to/repo
uv run --no-project python -B scripts/run_hygiene.py --root /path/to/repo --files path/to/changed.py
uv run --no-project python -B scripts/run_hygiene.py --root /path/to/repo --staged
uv run --no-project python -B scripts/run_hygiene.py --root /path/to/repo --base origin/main
```

Pre-commit snippet (installed automatically by `adopt.py`, or copy
`hooks/pre-commit` to `<repo>/.git/hooks/pre-commit` and `chmod +x`):

```sh
#!/bin/sh
set -u
repo="$(git rev-parse --show-toplevel)"
hygiene_dir="${REPO_HYGIENE_DIR:-$repo/tools/repo-hygiene}"
uv run --no-project python -B "$hygiene_dir/scripts/run_hygiene.py" --root "$repo" --staged
```

CI snippet (`.github/workflows/repo-hygiene.yml`, installed by `adopt.py`;
actions pinned by commit SHA, checks out `repo-hygiene` from the trusted PR base
so a PR cannot weaken its own checker):

```yaml
name: repo-hygiene
on:
  pull_request:
permissions:
  contents: read
env:
  REPO_HYGIENE_DIR: tools/repo-hygiene
jobs:
  hygiene:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262
        with:
          ref: ${{ github.event.pull_request.head.sha }}
          fetch-depth: 0
          path: head
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262
        with:
          ref: ${{ github.event.pull_request.base.sha }}
          fetch-depth: 1
          path: trusted
      - uses: actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020
        with:
          node-version: '24'
      - run: npm --prefix "$GITHUB_WORKSPACE/trusted/$REPO_HYGIENE_DIR" ci
      - env:
          BASE_SHA: ${{ github.event.pull_request.base.sha }}
        run: |
          python3 -B "$GITHUB_WORKSPACE/trusted/$REPO_HYGIENE_DIR/scripts/run_hygiene.py" \
            --root "$GITHUB_WORKSPACE/head" --base "$BASE_SHA"
```

## Layout

```text
repo-hygiene/
  .dependency-cruiser.cjs     the dependency-cruiser boundary rule
  eslint.config.mjs           the ESLint boundary rule (.js/.mjs/.cjs/.ts/.tsx)
  ruff.toml                   default Ruff rules for Python
  .markdownlint.json          default markdownlint config
  .vscode/                    drop-in editor config (settings.json, extensions.json)
  defaults/                   drop-in per-stack configs (ts/, py/, docs/)
  hooks/pre-commit            local git pre-commit hook (runs inside the loop)
  .github/workflows/repo-hygiene.yml  PR CI check (runs from trusted base)
  scripts/adopt.py            one-move adoption CLI for any repository
  scripts/run_hygiene.py      unified runner for boundaries, Ruff, comments, and docs
  scripts/watch_hygiene.py    stdlib-only on-write watcher (advisory pre-editor loop)
  scripts/boundary_check.py   run both JS/TS boundary tools on one tree
  scripts/comment_guard.py    inline-comment guard (files, --staged, --base)
  scripts/markdown_budget.py  markdownlint + byte budget + always-on cap
  scripts/budgets.json        byte budgets, keyed by glob
  samples/                    violation + clean trees for every check
  tests/test_hygiene.py       proves each check on a violation and a clean pass
  Pilot6-repo-hygiene-2026-12-22.md            first report
  Pilot6.1-repo-hygiene-hardening-2026-12-22.md  hardening after the SRE audit
```

## Install

```sh
npm install          # installs the JS tools into ./node_modules (local)
```

import-linter and ruff run through `uv` on demand (nothing global):

```sh
uv run --no-project --with import-linter lint-imports --no-cache
uv run --no-project --with ruff ruff check --no-cache .
```

## Run

Tests (each check proven on a violation and a clean pass):

```sh
uv run --no-project python -B tests/test_hygiene.py
```

Boundaries - run both tools on one tree, from any working directory:

```sh
python scripts/boundary_check.py samples/ts/violation           # exit 1
python scripts/boundary_check.py samples/ts/nested/packages/app # exit 1
python scripts/boundary_check.py samples/ts/clean               # exit 0
python scripts/boundary_check.py samples/ts/type-only           # exit 1 (import type)
python scripts/boundary_check.py samples/ts/type-only/src/renderer/leak.ts  # exit 1 (same)
python scripts/boundary_check.py some/html-only/dir             # N/A, exit 0
```

A tree with no JS/TS source file has no module graph to check; the wrapper
reports `N/A ... no JS/TS module graph, skipped` and exits 0, so a rule that does
not apply never reads as a failure (a missing tree is still a usage error, exit 2).
A single JS/TS file argument counts as a graph and is checked (depcruise on the
file, eslint from the file's project root - the directory above its nearest
`src` - so it agrees with running the whole tree). Only a `node_modules`
directory *inside* the tree is skipped; an ancestor folder merely named
`node_modules` does not suppress the check (the test is relative to the tree).
dependency-cruiser is asked to follow type-only imports
(`tsPreCompilationDeps: true`), so an `import type` breach counts as a
dependency in both tools, not just ESLint.

The wrapper points dependency-cruiser at the tree and sets ESLint's cwd to the
same tree, so a breach is a breach in both, including nested layouts. Run ESLint
directly only from the tree root (its `basePath` is `process.cwd()`):

```sh
npx depcruise --config .dependency-cruiser.cjs samples/ts/violation
(cd samples/ts/violation && eslint --config ../../eslint.config.mjs .)
```

Python boundary and lint:

```sh
(cd samples/py/violation && uv run --no-project --with import-linter lint-imports --no-cache)
uv run --no-project --with ruff ruff check --no-cache --config ruff.toml samples/py/clean
```

Anti-patterns:

```sh
uv run --no-project python scripts/comment_guard.py samples/comments/with_comment.py
uv run --no-project python scripts/comment_guard.py --base HEAD src   # only NEW comments
uv run --no-project python scripts/markdown_budget.py --root .
```

## The comment guard and "new" comments

By default the guard scans the files you pass. With `--base <git-ref>` it reads
`git diff` (and untracked files), reads each whole new file, and flags a comment
when any of its lines was added - so a line added inside an open `/* */` block is
still caught. A pre-existing comment is grandfathered.

Detection is heuristic: for JS/TS it skips strings, template literals and regex
literals (so a comment hidden inside a regex, e.g. `/'/; // x`, is still found)
and handles the Annex B `<!--` / `-->` line comments; it skips Python
triple-quoted blocks and Ruby `=begin/=end`, and allows only real tool directives
(`# noqa`, `# type: ignore`, `// eslint-disable-next-line rule`, ...), so prose
cannot ride after a directive. It is not a parser: a Python triple-quoted block
used as a comment can still slip. For strict enforcement use the language linters.

`.html`/`.htm` are covered: HTML comments (`<!-- -->`, including the `--!>` short
close and an unterminated comment to EOF) and JS `//` / `/* */` comments inside
`<script>` blocks fail; the `<script>` start/end tags are quote-aware, so a `>`
inside an attribute or a `</script >` with a space does not hide the body (a
`<!-- -->` inside a JS string is not a false hit, and CSS in `<style>` is not
scanned). A file with no token rule is a SKIP, not a pass: it is reported as
`no rule ... (skipped)` in both FILE and `--base` mode instead of silently
reading as clean.

## The markdown budget

`scripts/budgets.json` keys a byte budget on a case-insensitive repo-relative
glob (first match wins), e.g. `**/agents.md: 512`, with a default `**/*.md` cap.
It also caps the combined size of the always-on docs
(`AGENTS.md`/`CLAUDE.md`/`RULES.md`) plus one hop of their local `.md` links, so
a doc cannot be split by linking out to a large file. Docs are discovered with
`git ls-files` when the root is a repo, else a walk.
