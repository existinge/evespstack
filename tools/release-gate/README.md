# release gate: evidence to verdict

A routine change merges with no human click only when tests chosen by the **trusted base** really ran
on that exact commit and passed. Everything else stops.

A small `pull_request_target` caller (added by the follow-up PR) forwards the facts to this reusable
workflow, which it pins by full commit SHA. Four jobs:

| Job | Runs PR code | Token |
|---|---|---|
| `plan` | no | `contents: read` - reads config and policy from the base, maps every path |
| `test` | yes | `contents: read`, no secrets, no write - base harness restored, `-P` |
| `sign` | no | `id-token` + `attestations: write` (public) - never checks the head |
| `publish` | no | environment `release-gate` - writes the receipt, posts `release-verdict` |

The gate runs as a module (`python3 -m gate.gate`); no `**` catch-all.

## The two-PR split

PR #13 adds the reusable workflow, the `tools/` package and the tests, with **no active caller**: no
placeholder pin is ever live. A follow-up adds the caller (`caller.template.yml`), the review hop and
`signer_sha`, all the full 40-character commit on `main`. Rebase and squash rewrite a pinned commit, so
this split does not depend on the merge button.

## Refusal codes

| Row | Code | Refuses |
|---|---|---|
| N1 | `E_NO_RECEIPT`, `E_RECEIPT_STALE`, `E_HEAD_NOT_FRESH` | a new commit after a PASS |
| N2 | `E_MISSING_FIELD`, `E_ARTIFACT_MISMATCH`, `E_STATEMENT_EDITED`, `E_STATEMENT_FOREIGN`, `E_EVIDENCE_MISMATCH`, `E_RUN_MISMATCH` | a changed byte, or evidence that is not the policy's checks for this run |
| N3 | `E_TEST_FAILED` | a mapped test that fails |
| N4 | `E_SIGNER_MISMATCH`, `E_SIGNER_BRANCH`, `E_SIGNER_SHA` | the PR's own workflow, a feature branch, another signer |
| N5 | `E_APPROVAL_MISSING` | a protected path changed with no independent approval |
| N6 | `E_APP_UNSET`, `E_APP_MISMATCH` | the App id unset (refuse, not skip), or the wrong App |
| N7 | `E_FAIL_HISTORY`, `E_RECEIPTS_MISSING` | a FAIL deleted, or a receipts branch that cannot be read |
| N8 | `E_POLICY_MISSING`, `E_POLICY_EMPTY`, `E_PATH_UNMAPPED`, `E_ZERO_TESTS`, `E_FORMAL_ONLY` | no policy, an unmapped path, a check that ran nothing |
| N9 | `E_UNRUN_PASS` | a hand-typed PASS with no bound run |
| N11 | `E_APPROVAL_SELF`, `E_APPROVAL_STALE`, `E_NOT_APPROVED` | the author approving, an older head, or a latest review that is not an APPROVED review by a trusted user |

## Rules

1. The certificate's `buildSignerURI` and `buildSignerDigest` must equal the policy's workflow, the
   default branch and the pinned SHA; a `refs/pull/...` ref is refused.
2. `BOUND_FIELDS` is the whole set; a missing or extra field is a refusal.
3. Every changed path, both sides of a rename, deletions, mode changes, symlinks, submodules.
4. Recorded check ids and commands must equal the policy's; expected names present; PR, run and attempt
   must match.
5. A protected path needs an APPROVED review by a trusted human USER on this head.
6. The full receipts ref is fetched and its whole tree read at any depth.
7. The head must contain the base, and is re-read before posting.
8. `VERIFIED` is demanded only where the policy maps a formal check.

## What Eve must set

- Release App (not `eveverifier`): *checks: write*, *contents: read*, *pull requests: read*,
  *metadata: read*; id into `release_app_id`, app id into repo variable `RELEASE_APP_ID`.
- Its private key as `RELEASE_APP_PRIVATE_KEY` on environment `release-gate` (token minted per run).
- `signer_sha`, `trusted_reviewers`; a ruleset requiring the checks plus `release-verdict`.

## Credit

The machine-receipt bridge is PR #12 `dbac7675`; its hash, tree, runner and FAIL refusals are reused,
with the signer pin, repo and App id now from trusted policy. PR #12 is not modified. Live only: a real
App check, real Sigstore signing and verify, the environment private key, and a real merge-button call.
Code under test can influence its own process; the trusted collected count lowers that, it does not
remove it. `PASS` means the mapped tests passed, not that the change is correct.
