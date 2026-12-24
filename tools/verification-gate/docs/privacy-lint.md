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
`--policy-file <path>`, `--allowlist-file <path>`, `--json`. Set
`PRIVACY_LINT_KEY` (or `--key-file`) for repeatable keyed HMAC-SHA256
fingerprints; otherwise a fresh 32-byte random key is generated per run.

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

## Trust boundary and allowlist

In CI (`.github/workflows/privacy-lint.yml`), the scanner, policy, and
allowlist are read from the target branch (`trusted`), never the PR head.
Allowlist entries in `.repo-hygiene/privacy-allowlist.json` must name an exact
category, scope, file location, hash/fingerprint, reason, and reviewer.
Wildcards, directories, category-wide waivers, and `confirmed_secret` waivers
fail closed with exit `2`.

Pre-publication enforcement hooks into `tools/verification-gate/hooks/pre-push`
whenever `.repo-hygiene/privacy-policy.json` is present.
