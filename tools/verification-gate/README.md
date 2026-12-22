# verification-gate

A small, real gate that refuses to let a change land unless a verification
verdict exists for that **exact commit** - the Pilot 2 rule ("a verdict only
counts if it still describes the code") made executable.

Local only, standard-library Python, no deploy. Dependency-light: `gate/` uses
only `subprocess`, `json`, `hashlib`, `datetime`, `argparse`.

In **evespstack** this package lives at `tools/verification-gate/`, enforced by
`.github/workflows/verify-gate.yml` and (when installed) the hook at
`tools/verification-gate/hooks/pre-push`.

## How it works

- A **receipt** is a JSON verdict bound to a full commit SHA and to the SHA-256
  of that commit's tracked tree.
- A `PASS` / `PASS+NOTES` receipt must also carry **cited proof**: at least one
  citation of the exact source (file + line) or a command's output. Every
  citation is checked against the cited commit, so a citation that does not
  match the revision is refused.
- The **check** (`gate/check.py`) exits `0` only when a receipt exists whose
  `commit` is exactly the requested head SHA, whose `verdict` is `PASS` or
  `PASS+NOTES`, whose `artifacts_sha256` still matches the head's tree, and
  whose cited proof matches the revision.
- Receipts live **outside** the audited tree (default: `.git/verification-receipts/`),
  so a receipt never changes the commit it describes.

## Layout

```
tools/verification-gate/
  gate/
    core.py      receipt schema, cited proof, artifact hashing, evaluate(), exit codes
    check.py     CLI: the gate (exit 0 only on a matching PASS receipt with cited proof)
    record.py    CLI: record a verdict, with --cite-file / --cite-json proof
  hooks/pre-push        local hook: block an unverified push (not auto-installed)
  examples/receipt.example.json
  tests/test_gate.py    tests on a real local git repo (unittest)
  formal/               the gate's rule, checked live with TLC and Lean 4
```

The PR check is at the repo root: `.github/workflows/verify-gate.yml`.

## Receipt format

```json
{
  "schema": "verification-gate/receipt@2",
  "repo": "git@github.com:example/repo.git",
  "commit": "<full 40-hex commit SHA>",
  "verifier": "SRE <agent-id>",
  "method": "TLA+/TLC + manual review",
  "timestamp": "2026-12-22T12:00:00Z",
  "verdict": "PASS",
  "artifacts_sha256": "<sha256 of `git ls-tree -r --full-tree <commit>`>",
  "proof": [
    { "kind": "file", "file": "gate/core.py", "line": 42,
      "sha256": "<sha256 of that exact line's content at <commit>>" }
  ],
  "notes": ""
}
```

`verdict` is one of `PASS`, `PASS+NOTES`, `FAIL`.

### Cited proof

A `PASS` / `PASS+NOTES` receipt must carry `proof`: a non-empty list of
citations. There are two kinds:

- `{"kind": "file", "file": <path>, "line": <int>, "sha256": <hex>}` - the
  exact source. `sha256` is the SHA-256 of that line's content as committed (a
  trailing CR is dropped, so LF and CRLF agree). The gate reads the line from
  the cited commit's own tree and refuses a file that is not there, a line out
  of range, or a content hash that does not match.
- `{"kind": "command", "command": <str>, "output_sha256": <hex>, "artifact": <path>}`
  - a command and the SHA-256 of its output, anchored to a repo path it
    exercised. The output is attested, not re-run: the gate executes no command.
    The named `artifact` must exist at the cited commit, which is how the
    citation is bound to the revision (the receipt's `commit` and
    `artifacts_sha256` bind the whole thing).

A FAIL receipt needs no proof. A receipt whose top-level `proof` is absent,
empty, or a citation that does not match the revision is refused (exit `5`).

## Use

```sh
# from the repo root; record a verdict for the head, citing the exact source
python tools/verification-gate/gate/record.py --repo . --commit HEAD \
  --verifier "SRE <agent-id>" --method "TLA+/TLC + review" --verdict PASS \
  --cite-file tools/verification-gate/gate/core.py:42

# run the gate against a commit (0 = verified, non-zero = blocked)
python tools/verification-gate/gate/check.py --repo . --commit "$(git rev-parse HEAD)"
echo "exit=$?"
```

`--cite-file PATH:LINE` hashes that line at the commit for you (and refuses it
if it is not there). `--cite-json '<object>'` records a raw citation, e.g. a
command citation. A `PASS` recorded with neither is refused with exit `4`.

Exit codes: `0` verified, `1` no receipt, `2` FAIL verdict, `3` stale
(receipt for a different revision, or the artifact hash drifted), `4`
usage/git/receipt error, `5` a matching PASS carries no cited proof or a
citation that does not match the revision. The reason is printed to stderr
unless it is a pass.

`--store <dir>` overrides the receipt directory; `VERIFICATION_RECEIPTS` sets the
default. `VERIFICATION_GATE_DIR` points the hook at `gate/check.py`.

## Enforcement

- **Local:** copy `hooks/pre-push` to `<repo>/.git/hooks/pre-push`, `chmod +x`,
  and set `VERIFICATION_GATE_DIR`. It blocks any push whose head has no matching
  PASS receipt, and (because it runs `check.py`) a PASS with no cited proof or
  with a citation that does not match the revision. Bypass with
  `git push --no-verify` (deliberate).
- **CI:** `.github/workflows/verify-gate.yml` checks a PR's head SHA against
  receipts fetched from a `verification-receipts` branch, and enforces the same
  cited-proof rule through `check.py`. Files only; nothing is deployed.
  - The runner and the formal checker are taken from the **base** revision, so a
    PR cannot edit them to pass itself. The first PR that adds the gate (the
    bootstrap PR) therefore reports a notice instead of running; later PRs are
    enforced.
  - Prerequisite: after this lands, create the `verification-receipts` branch
    (an empty orphan branch is enough) and record a PASS receipt with cited
    proof for each head that should land. Until the branch exists, every
    non-bootstrap PR is refused (fail closed).

## Formal models (live)

`formal/` checks the gate's real rule with TLC and proves its core in Lean 4,
live, reusing a VENDORED copy of the pstack `statechart` skill (under
`formal/tool/statechart/`):

| File | Role |
| --- | --- |
| `formal/gate.tla` + `gate.cfg` | the rule: a PASS counts only on an exact SHA + tree-hash match, a FAIL for a SHA blocks, and an edit, a SHA-only move or a tree-only move makes a PASS stale. FAILs are an **append-only set** of SHAs (`failed_shas`), so a SHA that failed once can never be merged even if `EditSha` revisits it. Rules: `TypeOK`, `VerifiedOnlyIfReceiptMatches`, `FailedNeverMerges`, `StaleBlocks`, `NoDeadlock`. |
| `formal/gate_broken.tla` + `gate_broken.cfg` | the same model with the binding and FAIL checks removed from `Merge`. |
| `formal/gate_broken_sha.tla` + cfg | drops only the SHA check, so `EditSha` (SHA moves, tree stays) is the witness. |
| `formal/gate_broken_tree.tla` + cfg | drops only the tree check, so `EditTree` (tree moves, SHA stays) is the witness. |
| `formal/Gate.lean` | Lean 4 proof: FAILs are keyed by (repo, SHA) in an append-only list (never overwritten); a merged change has a matching PASS and no FAIL for its own (repo, SHA). No `sorry`, no custom axioms. |
| `formal/gate.view.ts` | plain-English state and arrow labels. |
| `formal/run_formal.ps1` | one runner: 4 TLC checks + the Lean proof; the expected hold/break rule sets are exact; `-SpecRoot <dir>` runs the checks over a separate spec tree; the Lean file is compiled from a copy in an empty temp dir. Exits non-zero if any expectation fails. |
| `formal/tests/runner_selftest.ps1` | proves the runner fails closed (deleted-invariant config, a broken model that breaks only TypeOK, a broader broken model with an extra break, a broken spec root, a broken spec-root Lean file, a fake STATECHART). |

```sh
# from tools/verification-gate/ (needs node, mise for TLC, and Lean 4.34.1)
pwsh -NoProfile -File formal/run_formal.ps1
pwsh -NoProfile -File formal/tests/runner_selftest.ps1
```

The runner is fail-closed: the expected rules are pinned in the runner (not read
from the config under test), each check's hold and break sets must match EXACTLY
(an extra broken rule fails), each rule must really hold or really break, the real
artifacts (`tlc.out`, `facts.json`) must exist, and the tool is the vendored
statechart copy (a `STATECHART` env override is refused unless it resolves to that
copy). `-SpecRoot <dir>` points the `.tla`/`.cfg`/`.lean` checks at a separate
tree, e.g. a PR head, while the runner, the vendored tool and the view stay
trusted; an untrusted Lean file that evaluates at elaboration time (`#eval`,
`run_cmd`, `@[extern]`, ...) is refused rather than compiled.

**CI trust boundary.** The `formal-models` job compiles the PR's Lean, and Lean
can run IO at elaboration time, so that job executes untrusted code on the
runner. It runs with `permissions: contents: read` and no secrets, and it must
never be given write permissions or secrets, must not use
`pull_request_target`, and must not run on a self-hosted runner. As defence in
depth, the runner compiles the Lean file from a copy in an EMPTY temp dir, so a
neighbouring `lakefile.lean`/`lakefile.toml`/`lean-toolchain` cannot be
discovered and run, and it refuses a file whose code uses evaluation. That
refusal is a heuristic, not a sandbox: treat the compile step itself as
untrusted. The toolchain comes from the environment when not local: `LEAN_SYSROOT`
(Lean 4.34.1), `OPENBOT_MISE` and `MISE_DATA_DIR` (TLC + Java via mise). The CI
job `formal-models` runs the TRUSTED base revision's copy of the runner; the
pre-push hook runs it too (skip deliberately with `VERIFICATION_SKIP_FORMAL=1`).

## Known limits of the real gate (unmodeled)

These are real risks the model does NOT cover, so a green formal run is not a
proof of the live gate:

- **`repo_id()` URL mismatch.** The gate compares the repo identity exactly, so a
  local `git@github.com:org/repo.git` remote and the CI HTTPS remote are
  different strings and the comparison fails closed (blocks) instead of matching.
  Normalize the remote before relying on it.
- **Concurrent / partial receipt writes.** Receipts are plain files with no
  locking; two writers, or a process killed mid-write, can leave a torn file.
  The check treats an unreadable receipt as a hard error, but there is no
  atomicity guarantee.
- **PASS+NOTES tie-breaking.** With several receipts for one (repo, SHA), any
  FAIL refuses; otherwise the latest wins. `PASS+NOTES` counts like `PASS`;
  there is no separate policy for conflicting notes.
- **Dirty working tree vs `git ls-tree`.** The gate hashes the committed tree
  (`git ls-tree`), so uncommitted edits are invisible to it; a verdict describes
  the commit, not the working directory.
- **Cited proof is enforced in code, not modelled.** The TLA+/Lean models check
  the verdict/SHA/tree binding and the FAIL rule; they do NOT model the proof
  requirement or citation matching. A green formal run does not cover exit `5`.
- **A command citation's output is attested, not re-run.** The gate refuses to
  execute commands from a receipt, so a `command` citation is bound to the
  revision only by the artifact path it names. Only a `file` citation is fully
  checked against the tree.

## Tests

```sh
uv run --no-project python -m unittest discover -s tests -v
```

They create a real scratch git repo and prove: an unverified commit is blocked;
a verified commit passes; editing after the verdict yields a new SHA that is
blocked as stale; a receipt with cited proof passes; a receipt with no proof (or
an empty proof) is refused; a citation that does not match the revision, names
an absent file, or points past the last line is refused; a citation path that
escapes the repo is unreadable; a command citation with a matching artifact
passes and with an absent artifact is refused; `record.py` refuses to write a
PASS without proof or with a citation that does not match.
