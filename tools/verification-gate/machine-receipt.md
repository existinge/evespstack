# Machine receipt bridge (staged pilot)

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

## Before enabling automatic release receipts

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
