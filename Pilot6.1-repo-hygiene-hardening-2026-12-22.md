# Pilot 6.1 - repo-hygiene hardening after the SRE audit (2026-12-22)

Hardening pass for the Pilot 6 rung-D check pack, driven by the SRE audit
`C:\Users\exist\OpenBot\Shared\ledger\audit\sr\grok-bot-loop-pilot6-repo-hygiene-2026-12-22.md`
and Eve COS's steer. Local, $0, no deploy, no global install. Pilots 1-5 and the
verification-gate are untouched apart from the earlier, separately-verified UTF-8
fix. The first report (`Pilot6-repo-hygiene-2026-12-22.md`) is left intact.

**One line:** the "TS boundary" now really checks TypeScript and fails the same
way in both tools on nested trees; the comment guard closes the practical
bypasses and says it is heuristic; the markdown budget keys on globs and caps
always-on docs plus one hop of links.

## 1. Fix 1 - the TypeScript boundary (was the serious overstatement)

The old pack had no `typescript`, so `depcruise` cruised 0 `.ts` modules and
ESLint was limited to `.js/.mjs/.cjs`; a real `src/renderer/leak.ts ->
../main/secret.ts` failed open with exit 0 in both.

Changes: installed `typescript@5.9.3`, `@typescript-eslint/parser@8.77.0`,
`eslint-import-resolver-typescript@4.4.6` (local dev deps); added `.ts` samples
(`samples/ts/violation|clean/src/{main,renderer,shared}/*.ts`); added a nested
tree `samples/ts/nested/packages/app/src/...`; extended `eslint.config.mjs` to
`.ts/.tsx/.mts/.cts` with the TS parser and resolver; added
`scripts/boundary_check.py`, which runs both tools on the SAME tree so they
agree (dependency-cruiser takes the tree as its argument, ESLint gets the tree
as its cwd).

Proven commands (from `Shared\projects\repo-hygiene`):

```
> npx depcruise --config .dependency-cruiser.cjs samples/ts/violation
  error renderer-must-not-import-main: samples/ts/violation/src/renderer/leak.ts -> samples/ts/violation/src/main/secret.js
  error renderer-must-not-import-main: samples/ts/violation/src/renderer/leak.js -> samples/ts/violation/src/main/secret.js
x 2 dependency violations (2 errors, 0 warnings). 6 modules, 2 dependencies cruised.
exit=2

> npx depcruise --config .dependency-cruiser.cjs samples/ts/clean
✔ no dependency violations found (6 modules, 2 dependencies cruised)
exit=0

> (cd samples/ts/violation && eslint --config <root>/eslint.config.mjs .)
samples/ts/violation/src/renderer/leak.js  1:24  error  ... import/no-restricted-paths
samples/ts/violation/src/renderer/leak.ts  1:24  error  ... import/no-restricted-paths
x 2 problems (2 errors, 0 warnings)
exit=1

> python scripts/boundary_check.py samples/ts/nested/packages/app     # nested JS
... depcruise error renderer-must-not-import-main ...
... eslint error import/no-restricted-paths ...
boundary-check: FAIL (depcruise=1, eslint=1)
exit=1

> python scripts/boundary_check.py samples/ts/clean
boundary-check: clean (clean).
exit=0
```

The nested case now agrees: dependency-cruiser and ESLint both report the breach
(the audit saw depcruise 1 vs root-run eslint 0; the wrapper removes that gap by
giving both the same base). Dynamic `import()` is caught by both:

```
> depcruise on a renderer that does () => import('../main/secret.js'):
  error renderer-must-not-import-main: .../src/renderer/leak.js -> .../src/main/secret.js
exit=1
> eslint cwd=that tree:
  1:34  error  Unexpected path "../main/secret.js" imported in restricted zone ... import/no-restricted-paths
exit=1
```

## 2. Fix 2 - the comment guard

Changes (`scripts/comment_guard.py`):

- `ALLOW` is now full-string so prose cannot ride after a directive:
  `# noqa this is prose` and `// eslint-disable-next-line this is a long
  explanation of why we did it` now FAIL; `# noqa`, `# noqa: F401`,
  `# type: ignore`, `// eslint-disable-next-line no-unused-vars` still pass.
- multi-line JS template literals are handled, so a URL inside a template is no
  longer a false positive; the dead `^https?://` allow-rule was removed.
- Ruby `=begin ... =end` blocks are now detected.
- `--base` now reads the whole new file and flags a comment when ANY of its lines
  was added (so a line added inside an open `/* */` block is caught), includes
  untracked files, and reads git output as UTF-8 with `core.quotepath=false`, so
  a non-ASCII path such as `café.py` is no longer skipped.
- the diagnostic now states plainly that the guard is a heuristic text scan and
  names the known limits.

Proven commands (findings, exit code):

```
> python scripts/comment_guard.py bad_prose.py     # "# noqa this is prose smuggling"   -> 1
> python scripts/comment_guard.py bad_eslint.js    # "...a long explanation..."        -> 1
> python scripts/comment_guard.py ok_directives.py # "# noqa / # type: ignore"         -> 0
> python scripts/comment_guard.py template.js      # multi-line `https://...`          -> 0
> python scripts/comment_guard.py block.rb         # =begin/=end                       -> 1
> python scripts/comment_guard.py --root REPO --base HEAD
   app.py:3: comment: # new comment
   block.js:1: comment: /* start existing added-inside */
   new.py:1: comment: # brand new
   café.py:1: comment: # café comment
   (the old comment is NOT reported)
   exit=1
```

Still heuristic (documented in the script and README): a comment hidden inside a
regex literal such as `/'/; // hidden`, and a Python triple-quoted block used as
a comment, are not detected; short prose (<= 5 tokens) after `eslint-disable` is
not distinguished from rule names. For strict enforcement use Biome/ESLint for
JS/TS and `tokenize` for Python.

## 3. Fix 3 - the markdown budget

Changes (`scripts/markdown_budget.py`, `scripts/budgets.json`):

- budgets are keyed on case-insensitive repo-relative globs (first match wins):
  `**/agents.md: 512`, `**/claude.md: 512`, `**/rules.md: 1024`, default
  `**/*.md: 4096`. So `CLAUDE.md`, `RULES.md`, and a lowercase `agents.md` are
  no longer free.
- docs are discovered with `git ls-files --cached --others --exclude-standard`
  when the root is a repo, else a walk.
- a combined cap covers the always-on docs plus one hop of their local `.md`
  links (`always_on_budget`), so a doc cannot be split by linking out.
- a missing or unreadable file is a clean failure, not a traceback.

Proven commands (`python scripts/markdown_budget.py --root samples/docs/<x>`):

```
ok        -> exit 0   (AGENTS.md 33 + linked extra.md 224 = 257 <= 1024; both under budget)
over      -> exit 1   AGENTS.md: 943 bytes exceeds the 512-byte budget (**/agents.md)
lintfail  -> exit 1   markdownlint MD001 (heading-increment)
claude    -> exit 1   CLAUDE.md: 817 bytes exceeds the 512-byte budget (**/claude.md)
lower     -> exit 1   agents.md: 910 bytes exceeds the 512-byte budget (**/agents.md)
linkout   -> exit 1   always-on docs total 1245 bytes exceeds 1024 (files: AGENTS.md)
missing   -> exit 1   "nope.md: cannot read (...)" (no Traceback)
```

## 4. Tests

`uv run --no-project python -B tests/test_hygiene.py` -> **Ran 27 tests, OK**
(7.4 s). The suite now covers: depcruise/eslint on TS, on nested trees, and
through the wrapper; the directive-smuggling, template-literal, Ruby and
`--base` (new + untracked) comment cases; and every markdown scenario above.
The verification-gate suite is unchanged: `... -m unittest discover -s tests -v`
-> **Ran 14 tests, OK**.

## 5. Files changed

```
added  samples/ts/violation/src/{main/secret.ts, renderer/leak.ts, shared/util.ts}
added  samples/ts/clean/src/{main/secret.ts, renderer/ok.ts, shared/util.ts}
added  samples/ts/nested/packages/app/src/{main/secret.js, renderer/leak.js, shared/util.js}
added  scripts/boundary_check.py
added  samples/docs/{ok,claude,lower,linkout}/...
rewrite scripts/comment_guard.py
rewrite scripts/markdown_budget.py
rewrite scripts/budgets.json
rewrite eslint.config.mjs
rewrite tests/test_hygiene.py
rewrite README.md
update package.json / package-lock.json (typescript, @typescript-eslint/parser, eslint-import-resolver-typescript)
```

`verification-gate\gate\core.py` and `tests\test_gate.py` carry only the earlier
UTF-8 fix. Pilots 1-5 untouched.

## 6. Unverified / remaining limits

- A fresh online `npm install` into an empty folder and live CI wiring were not
  run (same as the first audit's "could not check"); the pack is verified against
  the local `node_modules` and `uv` cache.
- ESLint must run with the tree as its cwd (its `basePath` is `process.cwd()`);
  `boundary_check.py` does that. Running ESLint from another directory on a
  nested tree will not see that nested breach.
- The comment guard remains heuristic (limits above).
- `samples/py/*` are minimal packages, not a real application.
- The always-on combined cap uses a one-hop local link only; deeper chains or
  remote links are not counted.

## 7. Reproduce

```powershell
cd Shared\projects\repo-hygiene
uv run --no-project python -B tests\test_hygiene.py
python scripts\boundary_check.py samples/ts/nested/packages/app
python scripts\markdown_budget.py --root samples/docs/linkout
```
