# verification-gate

A small, real gate that refuses to let a change land unless a verification
verdict exists for that **exact commit** - the Pilot 2 rule ("a verdict only
counts if it still describes the code") made executable.

Local only, standard-library Python, no deploy. Dependency-light: `gate/` uses
only `subprocess`, `json`, `hashlib`, `datetime`, `argparse`.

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

```text
tools/verification-gate/
  gate/
    core.py      receipt schema, artifact hashing, evaluate() and exit codes
    check.py     CLI: the gate (exit 0 only on a matching PASS receipt)
    record.py    CLI: record a verdict for a commit
    pr_review.py CLI: require one authenticated non-author approval on a PR head
    publish_evidence.py CLI: attest an agent's receipt on a PR, as the evidence App
    ladder.py    CLI: run mapped checks on the parent and the head
  hooks/pre-push        example local hook: block an unverified push
  .github/workflows/verify-gate.yml   example PR check on the head SHA
  examples/receipt.example.json
  evidence-app.json     the App allowed to attest agent evidence (its ids, no secret)
  tests/test_gate.py    tests on a real local git repo (unittest)
  formal/               the gate's rule, checked live with TLC and Lean 4
  Pilot5-verification-gate-2026-12-22.md   report
```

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
# record a verdict for the current head, citing the exact source that proves it
python gate/record.py --repo /path/to/repo --commit HEAD \
  --verifier "SRE <agent-id>" --method "TLA+/TLC + review" --verdict PASS \
  --cite-file gate/core.py:42

# run the gate against a commit (0 = verified, non-zero = blocked)
python gate/check.py --repo /path/to/repo --commit "$(git -C /path/to/repo rev-parse HEAD)"
echo "exit=$?"
```

`--cite-file PATH:LINE` hashes that line at the commit for you (and refuses it
if it is not there). `--cite-json '<object>'` records a raw citation, e.g. a
command citation. A `PASS` recorded with neither is refused with exit `4`.

Exit codes: `0` verified, `1` no receipt, `2` FAIL verdict, `3` stale
(receipt for a different revision, or the artifact hash drifted), `4`
usage/git/receipt error, `5` a matching PASS carries no cited proof or a
citation that does not match the revision, `6` no authenticated non-author
approval on the PR head, `7` a mapped check failed on the parent or the head.
The reason is printed to stderr unless it is a pass.

### A FAIL is terminal for its commit

A FAIL receipt is written to its own immutable file (`<sha>.fail.json`) and is
never overwritten. `record.py` refuses to write a PASS for a commit that already
carries a FAIL, and `check.py` refuses it even if such a PASS file is written by
hand: a FAIL describes a defect in that exact tree, so it cannot be cleared by a
later PASS on the same commit. The fix is a new commit, which has its own SHA.

### One authenticated non-author approval (PR path)

`gate/pr_review.py` requires one approval for the exact head SHA from a reviewer
who is not an author of the change (the PR author and every commit author are
excluded). An approval of an older `commit_id` is stale, and a later
`CHANGES_REQUESTED`/`DISMISSED` supersedes an earlier approval. The reviews and
commits are read from the authenticated GitHub API with the workflow's read-only
token, so a `login` is the identity GitHub authenticated; the PASS receipt's
`verifier` must be that approver's login when the repo has no evidence App (see
below for one that does). A self-approval is reported and
refused (exit `6`), never silently ignored. This guards recorded and synthetic
approvals; GitHub itself already blocks a user from approving their own PR, so
that block alone is not the evidence. GitHub's own reviews are data: they cannot
substitute for the receipt, and the receipt cannot substitute for the approval.

### Agent evidence and human approval are two facts

An agent signs a receipt as `Role <agent-id>`; a person approves under a GitHub
login. The two can never match, so when `evidence-app.json` exists the gate asks
for each one separately, and refuses with exit `6` if either is missing:

1. **Evidence:** the receipt names the agent, and the App in `evidence-app.json`
   has posted a COMMENT review on the exact head with the receipt's SHA-256.
   Changing any value afterwards, such as the verifier, breaks the match.
2. **Approval:** a person who is not an author approved that exact head.

Never rename a receipt's verifier to the approver: that is refused. The App
only comments, and an approval by any App never counts.

```sh
uv run --no-project --with "pyjwt[crypto]" python gate/publish_evidence.py \
  --repo . --store <receipts dir> --pr <number> --key <private-key.pem> --dry-run   # drop --dry-run to post
```

Post the evidence and approve first, then re-run the check: it does not start by
itself on a review. Whoever holds the App key can attest, and an approval made
with a person's saved token looks the same as their own, so keep both away from
the agents that write the code.

### Mapped checks on parent and head

`gate/ladder.py` reads `.verification/checks.json` and runs each mapped check in
a detached worktree of the base commit and of the head. A required check must
exit `0` on both revisions (a test that only passes after the change proves
nothing about the parent), its mapped `paths` must exist at the head, and
`compare: "same_stdout"` also requires identical output. A missing manifest is
an error, not a pass; CI runs this step only when the manifest exists and says
so plainly when there is nothing mapped. The commands are the repository's own
code, so run this where untrusted code is acceptable (no secrets, no write
token).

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
# from the repo root (needs node, mise for TLC, and Lean 4.34.1)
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
PASS without proof or with a citation that does not match. On the loop findings
(2026-12-22): a FAIL then a PASS on one commit is refused and the CHECK stays
FAIL, a later PASS file cannot clear a FAIL, a legacy FAIL in the PASS slot
cannot be overwritten, and two FAILs never overwrite each other. `test_pr_review`
proves an author's approval is refused for them and never counts for anyone
else, a commit author is excluded, a stale or superseded approval is not an
approval, and the receipt's verifier must be the eligible approver.
`test_ladder` proves a mapped check runs on parent and head, a head-only pass is
caught, stdout drift is caught, an absent mapped path blocks, and the manifest
is required.


## Machine receipt bridge (staged pilot)

`gate/machine_receipt.py` converts an externally authenticated, exact-head
formal evidence statement into a scoped, machine-readable candidate receipt.
It requires a full, independently approved signer-workflow SHA as well as the
trusted runner SHA, verifies the Sigstore attestation with GitHub CLI, rechecks
the tree and every required artifact digest, and refuses an existing FAIL or
malformed receipt. The output is deliberately not `receipt@2`: it records
formal evidence VERIFIED and release verdict NOT_EVALUATED. It cannot be
written to the authoritative receipt store. No existing CI check is weakened.

Run it only in a protected CI context with a read-only token:

```text
python gate/machine_receipt.py --repo <checkout> --head <full-head-sha> \
  --runner-sha <trusted-runner-sha> --signer-sha <approved-signer-workflow-sha> \
  --statement <evidence.json> --artifacts <formal-out> \
  --store <trusted-receipt-store> --out <candidate.json>
```

### Before enabling automatic release receipts

1. Pin and enforce the actual signing/check-producing workflow outside PR-head
   control. A signer workflow path alone does not prove the workflow version;
   the current `pull_request` definition can itself be edited in a PR. Use a
   separately protected trusted builder/check identity. Do not give a runner
   that executes untrusted Lean/application code write credentials.
2. Define a trusted-base change-coverage policy: changed paths must map to
   relevant, independently controlled tests/specifications. An abstract proof
   of Gate.reachable_safe alone does not establish application correctness;
   absent mapping remains ineligible for automatic release. The current repo
   has no .verification/checks.json in main. Never let a PR weaken its own
   test manifest or authorise itself by editing the policy.
3. Only the protected CI authority may combine verified formal evidence and
   successful scoped change checks into a full receipt@2, using the existing
   immutable FAIL rule. Changes to workflows, tests, verifier, policy, or
   formal specifications require separate independent review rather than self-
   attestation. GitHub's required checks must remain enforced.
4. Prove positive and negative paths on a disposable PR (valid covered change,
   stale/tampered evidence, missing coverage, failed check, changed verifier,
   spoofed signer, and same-tree FAIL), then port the proven path to Telstar
   and Yeobaek. Do not record synthetic PASS receipts or bypass required checks.

The pilot tests use synthetic artifacts and a mocked GitHub signature check;
real signing and full end-to-end CI are not established by those tests.
