"""Refusals. Every one names a contract row, so a red check is never a mystery.

`exit_code` is the process code; `row` is the acceptance-table row the refusal answers, so a reader
can go from a red log line straight to the case it proves.
"""
from __future__ import annotations

from dataclasses import dataclass

# Stable process exit codes. Anything that is not EXIT_OK is a refusal; the gate never exits 0 unless
# the mapped tests ran on this exact commit and passed.
EXIT_OK = 0
EXIT_REFUSED = 4


@dataclass(frozen=True)
class RefusalCode:
    name: str
    exit_code: int
    row: str
    summary: str


# The catalogue is deliberately explicit: an unknown code is a programming error, not a pass.
CODES: dict[str, RefusalCode] = {
    code.name: code
    for code in (
        # rule 3 / row N8: coverage
        RefusalCode("E_POLICY_MISSING", 10, "N8", "no trusted policy file at the base revision"),
        RefusalCode("E_POLICY_EMPTY", 11, "N8", "the policy maps no checks"),
        RefusalCode("E_PATH_UNMAPPED", 12, "N8", "a changed path has no mapped check"),
        RefusalCode("E_ZERO_TESTS", 13, "N8", "the mapped check collected no tests"),
        # rule 7: freshness
        RefusalCode("E_HEAD_NOT_FRESH", 28, "N1", "the head does not contain the current base"),
        RefusalCode("E_NO_RECEIPT", 14, "N1", "no receipt for this exact head"),
        RefusalCode("E_RECEIPT_STALE", 15, "N1", "the receipt is for an ancestor, not this head"),
        # rule 6 / row N7: FAIL is permanent
        RefusalCode("E_FAIL_HISTORY", 16, "N7", "a FAIL already exists for this commit or tree"),
        RefusalCode("E_RECEIPTS_MISSING", 34, "N7", "the receipts branch is absent, so its history cannot be read"),
        # rule 2 / row N2: bindings
        RefusalCode("E_MISSING_FIELD", 24, "N2", "the statement is missing a bound field"),
        RefusalCode("E_ARTIFACT_MISMATCH", 17, "N2", "an artifact hash does not match the statement"),
        RefusalCode("E_STATEMENT_EDITED", 18, "N2", "the statement changed during verification"),
        RefusalCode("E_STATEMENT_FOREIGN", 30, "N2", "the statement names another repo or commit"),
        # rule 1 / row N4: signer pin
        RefusalCode("E_SIGNER_MISMATCH", 19, "N4", "the signing workflow is not the pinned signer"),
        RefusalCode("E_SIGNER_BRANCH", 20, "N4", "the evidence was signed from a pull-request merge ref"),
        # rule 1 / row N4 (signer sha)
        RefusalCode("E_SIGNER_SHA", 31, "N4", "the signer revision is not the pinned one"),
        # rule 5 / row N6: the App
        RefusalCode("E_APP_UNSET", 21, "N6", "the release App id is not configured; refusing, not skipping"),
        RefusalCode("E_APP_MISMATCH", 22, "N6", "the check was posted by the wrong App"),
        # rule 5 / row N11: independent approval
        RefusalCode("E_APPROVAL_SELF", 27, "N11", "the approval is from the PR or a commit author"),
        RefusalCode("E_APPROVAL_STALE", 26, "N11", "the approval sits on an older head"),
        RefusalCode("E_APPROVAL_MISSING", 32, "N5", "a protected path changed with no independent approval"),
        # row N9: nothing run
        RefusalCode("E_UNRUN_PASS", 25, "N9", "a PASS receipt with no bound run"),
        # row N3: a failing mapped test
        RefusalCode("E_TEST_FAILED", 29, "N3", "a mapped test failed"),
        # rule 8: claim only what ran
        RefusalCode("E_FORMAL_ONLY", 33, "N8", "formal success alone is NOT_EVALUATED, not PASS"),
        # rule 4 / row N2: the evidence must equal the policy
        RefusalCode("E_EVIDENCE_MISMATCH", 35, "N2", "the recorded checks are not the policy's checks"),
        RefusalCode("E_RUN_MISMATCH", 36, "N2", "the evidence is for another PR, run or attempt"),
        # rule 5 / row N11: approval must be a real APPROVED review by a trusted user
        RefusalCode("E_NOT_APPROVED", 37, "N11", "the latest review is not an APPROVED review by a trusted user"),
    )
}


class Refusal(Exception):
    """A refusal with a stable, named reason. Never caught to turn a red into a green."""

    def __init__(self, code: str, detail: str = "") -> None:
        if code not in CODES:
            raise KeyError(f"unknown refusal code: {code}")
        self.code = CODES[code]
        self.detail = detail
        super().__init__(f"{self.code.name}: {self.code.summary}" + (f" ({detail})" if detail else ""))

    @property
    def name(self) -> str:
        return self.code.name

    @property
    def row(self) -> str:
        return self.code.row

    @property
    def exit_code(self) -> int:
        return self.code.exit_code
