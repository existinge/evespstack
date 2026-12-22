# Formal-verification pilot 6 - rung D: boundaries and anti-pattern checks (2026-12-22)

Grok-Bot-loop program, Pilot 6. Local, $0, no deploy, no global install; new folder
`Shared\projects\repo-hygiene\`; the verification-gate and Pilots 1-5 untouched except one
requested robustness fix (below). Dependencies are installed into the folder.

**One line:** a small, offline check pack makes the wrong imports, the wrong comments, and the
wrong-size docs fail - each check proven on a real violation and a clean pass.

## 1. File tree

```
repo-hygiene/
  README.md
  Pilot6-repo-hygiene-2026-12-22.md          (this report)
  package.json / package-lock.json           local dev deps
  .dependency-cruiser.cjs                    dependency-cruiser boundary rule
  eslint.config.mjs                          ESLint boundary rule
  scripts/
    comment_guard.py                         inline-comment guard
    markdown_budget.py                       markdownlint + byte budget
    budgets.json                             byte budgets (basename -> bytes)
  samples/
    ts/violation/src/{main/secret.js, renderer/leak.js, shared/util.js}
    ts/clean/src/{main/secret.js, renderer/ok.js, shared/util.js}
    py/violation/{pyproject.toml, myapp/{__init__,db,web}.py}
    py/clean/{pyproject.toml, myapp/{__init__,db,service,web}.py}
    comments/{with_comment.py, clean.py, with_comment.js, clean.js}
    docs/over/AGENTS.md, docs/clean/AGENTS.md, docs/lintfail/AGENTS.md
  tests/test_hygiene.py                      proves each check both ways
```

Tools and licences (from Scholar's section D): dependency-cruiser MIT, eslint +
eslint-plugin-import MIT, import-linter BSD-2, markdownlint-cli2 MIT. Installed versions:
dependency-cruiser 18.9.1, eslint 9.39.5, eslint-plugin-import 2.32.0, markdownlint-cli2 0.25.0
(markdownlint 0.42.2), import-linter 2.18. `node_modules` is 34.8 MB, inside the folder.

## 2. How to run

```powershell
cd Shared\projects\repo-hygiene
npm install                     # once; local, no global install
uv run --no-project python -B tests\test_hygiene.py
```

Result: **14 tests, OK** (3.3 s). Each check is proven on a violation and a clean pass.

## 3. Exact command and output for each proof

### 3.1 dependency-cruiser boundary (MIT)

```
> npx depcruise --config .dependency-cruiser.cjs samples/ts/violation/src
  error renderer-must-not-import-main: samples/ts/violation/src/renderer/leak.js -> samples/ts/violation/src/main/secret.js
x 1 dependency violations (1 errors, 0 warnings). 3 modules, 1 dependencies cruised.
exit=1

> npx depcruise --config .dependency-cruiser.cjs samples/ts/clean/src
✔ no dependency violations found (3 modules, 1 dependencies cruised)
exit=0
```

### 3.2 ESLint boundary (MIT)

Run from inside the tree (the rule's basePath is the working directory).

```
> (cd samples/ts/violation && eslint --config <root>/eslint.config.mjs src)
samples/ts/violation/src/renderer/leak.js
  1:24  error  Unexpected path "../main/secret.js" imported in restricted zone. renderer must not import main; move shared code to src/shared  import/no-restricted-paths
x 1 problem (1 error, 0 warnings)
exit=1

> (cd samples/ts/clean && eslint --config <root>/eslint.config.mjs src)
exit=0
```

### 3.3 import-linter boundary (BSD-2)

```
> (cd samples/py/violation && uv run --no-project --with import-linter lint-imports --no-cache)
web must not import db BROKEN
myapp.web is not allowed to import myapp.db:
-   myapp.web -> myapp.db (l.1)
Contracts: 0 kept, 1 broken.
exit=1

> (cd samples/py/clean && uv run --no-project --with import-linter lint-imports --no-cache)
web must not import db KEPT
Contracts: 1 kept, 0 broken.
exit=0
```

### 3.4 Comment guard

```
> python scripts/comment_guard.py samples/comments/with_comment.py
samples/comments/with_comment.py:2: comment: # add everything up
comment-guard: 1 comment(s). Put the why in the code (a clear name or type) or in a test, not in prose next to the code. Tool directives (noqa, eslint-disable, ...) are allowed.
exit=1

> python scripts/comment_guard.py samples/comments/clean.py
comment-guard: clean.
exit=0

> python scripts/comment_guard.py samples/comments/with_comment.js
samples/comments/with_comment.js:2: comment: // add everything up
exit=1

> python scripts/comment_guard.py samples/comments/clean.js
comment-guard: clean.
exit=0
```

The "NEW comment" mode uses `git diff`, so a pre-existing comment is grandfathered:

```
> python scripts/comment_guard.py --root <scratch-repo> --base HEAD app.py
app.py:2: comment: # add everything up
exit=1
```

Tool directives are allowed (`# noqa: F401`, `# type: () -> int`, `// eslint-disable`, ...);
string and triple-quoted literals are skipped.

### 3.5 Markdown budget (markdownlint-cli2 + byte budget)

```
> python scripts/markdown_budget.py samples/docs/over/AGENTS.md
budget AGENTS.md: 943 bytes (limit 512) over budget
markdownlint: clean
FAIL samples/docs/over/AGENTS.md: 943 bytes exceeds the 512-byte budget for AGENTS.md
exit=1

> python scripts/markdown_budget.py samples/docs/clean/AGENTS.md
budget AGENTS.md: 103 bytes (limit 512) ok
markdownlint: clean
exit=0

> python scripts/markdown_budget.py samples/docs/lintfail/AGENTS.md
budget AGENTS.md: 112 bytes (limit 512) ok
samples/docs/lintfail/AGENTS.md:3 error MD001/heading-increment Heading levels should only increment by one level at a time [Expected: h2; Actual: h3]
FAIL markdownlint failed on 1 file(s)
exit=1
```

Budget keys on the file **basename** (`AGENTS.md: 512`), so the over-budget doc is caught while
the same-named clean doc passes; the lint-fail doc is caught by markdownlint, not the budget.

## 4. Requested fix in the verification gate

`Shared\projects\verification-gate\gate\core.py`: a receipt file with raw invalid UTF-8 raised an
uncaught `UnicodeDecodeError` (it still failed closed, exit 1, with a traceback).
`load_receipts` now catches `UnicodeDecodeError` too, so a malformed-byte receipt is a clean
**exit 4** naming the file, matching the other malformed cases. New test
`test_invalid_utf8_receipt_is_error` writes `b"{\xff\xfe not utf-8}"` and asserts exit 4.
The gate suite is now **14 tests, OK** (`uv run --no-project python -B -m unittest discover -s
tests -v`). No other verification-gate file changed.

## 5. What the checks are (one sentence each)

- **dependency-cruiser / ESLint / import-linter:** a dependency edge the design forbids - renderer
  to main, or web to db - is an error with a message that names the fix (move the code to
  `src/shared`).
- **comment guard:** a code comment is a failure; the diagnostic says to put the why in a clear
  name or type or in a test, and tool directives are exempt.
- **markdown budget:** markdownlint must pass and an always-on doc such as `AGENTS.md` must stay
  under its byte budget.

## 6. What is unverified

- The ESLint rule needs a per-tree run (`cwd` is the basePath); the shipped config is one rule,
  not a suite. It was proven on the sample trees only.
- The comment guard is heuristic: it does not parse the language. It skips string and
  triple-quoted literals, but unusual formatting (e.g. a `#` inside a raw string it misreads, or a
  regex literal) could still fool it. The `--base` mode reports the new-side line number and does
  not reconstruct multi-line strings across diff hunks.
- The markdown budget check runs markdownlint with its default rule set; no project markdownlint
  config is shipped.
- `samples/py/*` are minimal packages for the contract; they are not a real application.
- The JS tools were installed from npm (network once); the checks run offline afterwards. No
  global install, no deploy. Nothing was added to a real repository's CI.

## 7. Reproduce

```powershell
cd Shared\projects\repo-hygiene
npm install
uv run --no-project python -B tests\test_hygiene.py
cd ..\verification-gate
uv run --no-project python -B -m unittest discover -s tests -v
```
