# release gate: evidence to verdict

A change merges with no human click only when tests chosen by the **trusted base** really ran on
that commit and passed.

A `pull_request_target` caller, pinned by commit SHA, forwards the facts here. Four jobs:

| Job | Runs PR code | Token |
|---|---|---|
| `plan` | no | `contents: read` - reads config and policy from the base, maps every path |
| `test` | yes | `contents: read`, no secrets, no write - base harness restored, `-P` |
| `sign` | no | `id-token` + `attestations: write` (public) - never checks the head |
| `publish` | no | environment `release-gate` - writes the receipt (`contents: write`), then posts `release-verdict` |

## The two-PR split

PR #13 adds the reusable workflow, the package and the tests, with **no active caller**. A follow-up
adds the caller and `signer_sha`, the full 40-character commit on `main`; rebase and squash rewrite
a pinned commit, so the split does not depend on the merge button.

## Refusal codes

| Row | Code | Refuses |
|---|---|---|
| N1 | `E_NO_RECEIPT`, `E_RECEIPT_STALE`, `E_HEAD_NOT_FRESH` | a new commit after a PASS |
| N2 | `E_MISSING_FIELD`, `E_ARTIFACT_MISMATCH`, `E_STATEMENT_EDITED`, `E_STATEMENT_FOREIGN`, `E_EVIDENCE_MISMATCH`, `E_RUN_MISMATCH` | a changed byte, or evidence that is not this run's policy checks |
| N3 | `E_TEST_FAILED` | a mapped test that fails |
| N4 | `E_SIGNER_MISMATCH`, `E_SIGNER_BRANCH`, `E_SIGNER_SHA` | the PR's own workflow, a feature branch, another signer |
| N5 | `E_APPROVAL_MISSING`, `E_HARNESS_LINK` | no independent approval, or a linked test harness |
| N6 | `E_APP_UNSET`, `E_APP_MISMATCH` | the App id unset (refuse, not skip), or the wrong App |
| N7 | `E_FAIL_HISTORY`, `E_RECEIPTS_MISSING` | a FAIL deleted, or a receipts branch that cannot be read |
| N8 | `E_POLICY_MISSING`, `E_POLICY_EMPTY`, `E_PATH_UNMAPPED`, `E_ZERO_TESTS`, `E_SIGNATURE_REQUIRED` | no policy, an unmapped path, a check that ran nothing |
| N9 | `E_UNRUN_PASS` | a hand-typed PASS with no bound run |
| N11 | `E_APPROVAL_SELF`, `E_APPROVAL_STALE`, `E_NOT_APPROVED`, `E_TRUSTED_UNSET`, `E_AUTHOR_UNLINKED` | the author approving, an older head, no trusted APPROVED review, an empty list, or an unlinked author |

## Rules

1. The certificate must name the policy's workflow and pinned SHA; a `refs/pull/...` ref is refused
   and a commit pin (`@<sha>`) is accepted with an equal digest.
2. `BOUND_FIELDS` is exact; a missing or extra field refuses.
3. Every changed path: both sides of a rename, deletions, mode changes, symlinks, submodules.
4. Recorded check ids and commands must equal the policy's; expected names present; PR, run and attempt
   must match.
5. A protected path needs an APPROVED review by a trusted human USER on this head. Tests run with a
   trusted `-c` file and `--confcutdir=<tests>`, so a conftest above the tests cannot relabel failures.
6. The receipts ref is fetched fully, read at any depth.
7. The head must contain the base, and is re-read before posting.
8. `SIGNED` (the statement was signed) is demanded only where the policy maps a formal check; a repo
   set `signing: optional` in trusted policy skips signing and records `attestation: unavailable`.

## What Eve must set

- Release App (not `eveverifier`): *checks: write*, *pull requests: read*, *metadata: read*; the
  Actions token writes the receipts branch. Id into `release_app_id` and variable `RELEASE_APP_ID`.
- Its private key as `RELEASE_APP_PRIVATE_KEY` on environment `release-gate` (token minted per run).
- `signer_sha`, `trusted_reviewers`; a ruleset requiring the checks plus `release-verdict`.

## Credit

The machine-receipt bridge is PR #12 `dbac7675` (hash, tree, runner and FAIL refusals reused), with
the signer pin, repo and App id from trusted policy. Live only: a real App check, real Sigstore
signing and verify, the environment private key, and a real merge-button call. Code under test can
influence its own process; recording the collected count lowers that, it does not remove it. `PASS`
means the mapped tests passed, not that the change is correct.
