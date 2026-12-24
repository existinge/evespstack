# Privacy lint

Offline, fail-closed, zero-leak secret and personal-data scanner extending
`.repo-hygiene/` configuration and `tools/verification-gate/`. Uses Python
standard library only: no network, no model, and no account.

## Minimal command

```sh
uv run --no-project python -I -B tools/verification-gate/gate/privacy_lint.py \
  --root <target-dir> \
  --policy public-source \
  --config-dir <trusted-dir>
```

Optional flags: `--report <path>`, `--receipt <path>`, `--key-file <path>`,
`--policy-file <path>`, `--allowlist-file <path>`, `--incidents-file <path>`,
`--base-ref <ref>`, `--json`. Set `PRIVACY_LINT_KEY` (or `--key-file`) for
repeatable keyed HMAC-SHA256 report fingerprints; otherwise a fresh 32-byte
random key is generated per run.

## Named policies

Defined in `.repo-hygiene/privacy-policy.json`:

| Policy | Blocks | Warnings | Review list |
| --- | --- | --- | --- |
| `public-source` | confirmed secrets, personal data, internal IDs, sensitive filenames | none | binaries, screenshots, archives block unless allowlisted |
| `private-runtime-config` | confirmed secrets | personal data, internal IDs, sensitive filenames | binaries, screenshots, archives block unless allowlisted |
| `sanitized-evidence-export` | confirmed secrets, personal data, internal IDs, sensitive filenames | none | binaries, screenshots, archives block unless allowlisted |

## Coverages and exit codes

Every run reports four coverages separately: `current_tree`,
`history_and_refs`, `metadata`, and `binaries_and_archives`. Anything not
scanned reads `NOT SCANNED`, and the run is never a pass.

- `0`: PASS (all four coverages scanned, zero blocking or unreviewed items)
- `1`: FAIL (confirmed secret, unreviewed sensitive finding, or unreviewed binary/archive)
- `2`: CONFIG ERROR (missing/unknown policy, bad flags, or invalid allowlist)
- `3`: INCOMPLETE SCAN (shallow clone, non-git target, or any coverage `NOT SCANNED`)
- `4`: RUNTIME ERROR (unreadable file, corrupt archive, or git/scanner failure)

## Trust boundary, allowlist, and known incidents

In CI (`.github/workflows/privacy-lint.yml`), the workflow runs on
`pull_request_target` with `contents: read` and no secrets, so the workflow,
scanner, policy, allowlist, and incident records come from the target branch
(`trusted`), never the PR head. The PR head is checked out as passive data only
and never executed; if the trusted scanner or policy is absent, the job exits
`3` (`NOT SCANNED`) rather than turning green. Unit tests run under a separate
job name (`privacy-lint-unit-tests`).

Allowlist entries in `.repo-hygiene/privacy-allowlist.json` must name an exact
category, scope, file location, match hash, reason, and reviewer. Text scopes
use per-entry salted PBKDF2-HMAC-SHA256 (`pbkdf2-sha256:<iter>=200000+:<salt>:<digest>`)
so entries match stably in CI without exposing a guessable hash or needing a
shared key. Wildcards, directories, category-wide waivers, plain text hashes,
and `confirmed_secret` waivers fail closed with exit `2`.

Named historical exposures live in `.repo-hygiene/privacy-incidents.json` on
the target branch (exact historical commit, location, and salted PBKDF2 hash).
In PR differential mode (`--base-ref <base>`), recorded pre-existing history
incidents are reported separately under `known_incidents` while any new finding
blocks. A full scan (no `--base-ref`) still exits `1` (`FAIL`) while any
incident is `open`. Marking an incident `revoked` requires full
`revocation_proof` (issuer state, non-live probe result, timestamp, verifier,
and evidence ref) and fails closed with exit `2` without it.

Pre-publication enforcement hooks into `tools/verification-gate/hooks/pre-push`
whenever `.repo-hygiene/privacy-policy.json` is present.
