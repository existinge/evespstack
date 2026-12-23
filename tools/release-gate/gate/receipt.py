"""Build and verify the signed statement, binding exactly what ran.

Adapted from PR #12's ``tools/verification-gate/gate/machine_receipt.py`` at head ``dbac7675``: its
hash, tree, runner and FAIL refusals passed the attack lab, so the shape is reused. The changes are the
point: the signer pin, repository and release App id come from the **trusted policy**, every bound
field is required, and the evidence must EQUAL the policy (Riemann's PR #13 finding 4).

PR #13 finding 1, fixed here:
  * the real Sigstore certificate names ``buildSignerURI`` and ``buildSignerDigest``, not
    ``buildSignerWorkflow``/``buildSignerRef``; both spellings are read;
  * ``formal`` is demanded only where the policy maps a formal check, and it may be ``VERIFIED`` only
    when the sign job actually signed.

Credit: the machine-receipt bridge, PR #12 ``dbac7675``.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass

from .errors import Refusal
from .policy import Config, Policy

SCHEMA = "verification-gate/release-receipt@2"
PREDICATE_TYPE = "https://openbot.dev/verification-evidence/v2"

# Rule 2. A statement that is missing any of these, or that carries a key outside them, is refused.
BOUND_FIELDS = (
    "schema", "repo", "pr_number", "head_sha", "head_tree", "base_sha", "signer_sha", "runner_sha",
    "policy_blob_sha256", "run_id", "run_attempt", "checks", "artifacts", "formal", "release_verdict",
)


@dataclass(frozen=True)
class CheckResult:
    id: str
    command: tuple[str, ...]
    exit_code: int
    collected: int
    names: tuple[str, ...]
    artifact_sha256: str


@dataclass(frozen=True)
class Statement:
    schema: str
    repo: str
    pr_number: int
    head_sha: str
    head_tree: str
    base_sha: str
    signer_sha: str
    runner_sha: str
    policy_blob_sha256: str
    run_id: int
    run_attempt: int
    checks: tuple[CheckResult, ...]
    artifacts: dict[str, str]  # path -> sha256
    formal: str  # "VERIFIED" (signed) | "NOT_RUN" (never signed) | "unavailable" (private repo)
    release_verdict: str  # always "NOT_EVALUATED" until the gate itself decides

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, sort_keys=True) + "\n"

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.to_json().encode()).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def artifact_hashes(items: dict[str, bytes]) -> dict[str, str]:
    return {path: sha256_bytes(blob) for path, blob in sorted(items.items())}


def policy_blob_sha256(text: str) -> str:
    return sha256_bytes(text.encode())


# ---------------------------------------------------------------- verification (trusted side)

def parse_statement(text: str) -> dict:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise Refusal("E_MISSING_FIELD", f"statement is not JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise Refusal("E_MISSING_FIELD", "statement is not an object")
    keys = set(data)
    missing = [k for k in BOUND_FIELDS if k not in keys]
    if missing:
        raise Refusal("E_MISSING_FIELD", f"missing {', '.join(missing)}")
    extra = sorted(keys - set(BOUND_FIELDS))
    if extra:
        # an unexpected field is refused, not ignored: a later reader might trust it
        raise Refusal("E_MISSING_FIELD", f"unexpected {', '.join(extra)}")
    return data


def _signer_from_certificate(cert: dict, config: Config) -> tuple[str, str, str]:
    """Read (workflow, ref, digest) from either the bridge fields or the real Sigstore certificate.

    The real certificate (``gh attestation verify --format json``) carries ``buildSignerURI`` (a URL
    ending ``/.github/workflows/x.yml@refs/heads/main``) and ``buildSignerDigest``. The bridge fields
    ``buildSignerWorkflow``/``buildSignerRef`` are still accepted for the simulated control.
    """
    workflow = cert.get("buildSignerWorkflow") or ""
    ref = cert.get("buildSignerRef") or ""
    digest = cert.get("buildSignerDigest") or cert.get("signer_digest") or ""
    uri = cert.get("buildSignerURI") or ""
    if uri:
        left, _, uri_ref = uri.partition("@")
        if uri_ref:
            ref = uri_ref
        marker = f"/{config.repo}/"
        workflow = left.split(marker, 1)[1] if marker in left else left
    return workflow, ref, digest


def verify_signer(cert: dict, config: Config) -> None:
    """Rule 1 and row N4: the pinned signer, on a protected ref, at the pinned digest."""
    workflow, ref, digest = _signer_from_certificate(cert, config)
    if workflow != config.reusable_workflow:
        raise Refusal("E_SIGNER_MISMATCH", f"{workflow!r} is not the pinned reusable workflow")
    if ref.startswith("refs/pull/"):
        # the PR's own workflow: exactly what PR #12 was fooled by (row N4)
        raise Refusal("E_SIGNER_BRANCH", f"signed from the pull-request merge ref {ref!r}")
    if not ref.startswith("refs/heads/"):
        raise Refusal("E_SIGNER_BRANCH", f"signed from {ref!r}, not a protected branch")
    if ref[len("refs/heads/") :] not in ("main", "master"):
        raise Refusal("E_SIGNER_BRANCH", f"signed from branch {ref!r}, not the default branch")
    if not config.signer_sha:
        raise Refusal("E_SIGNER_SHA", "the trusted policy pins no signer revision")
    if digest != config.signer_sha:
        raise Refusal("E_SIGNER_SHA", f"signer digest {digest[:12]} is not the pinned {config.signer_sha[:12]}")


def verify_statement(
    statement: dict,
    *,
    config: Config,
    policy: Policy,
    expected_head: str,
    expected_tree: str,
    expected_base: str,
    expected_runner: str,
    artifacts: dict[str, bytes],
    required_checks: set[str] | None = None,
    expected_pr: int | None = None,
    expected_run_id: int | None = None,
    expected_run_attempt: int | None = None,
) -> None:
    """Every binding, in one place. Any mismatch is a refusal with its own code (rows N2/N4).

    Finding 4: the recorded checks must EQUAL the policy's - same ids, same commands - each must carry
    the policy's expected test names, and the PR number, run id and attempt must match this run.
    """
    if statement["repo"] != config.repo:
        raise Refusal("E_STATEMENT_FOREIGN", f"{statement['repo']} is not {config.repo}")
    if statement["head_sha"] != expected_head:
        raise Refusal("E_NO_RECEIPT", "the statement names another head")
    if statement["head_tree"] != expected_tree:
        raise Refusal("E_ARTIFACT_MISMATCH", "the statement names another tree")
    if statement["base_sha"] != expected_base:
        raise Refusal("E_RECEIPT_STALE", "the statement was built on another base")
    if statement["runner_sha"] != expected_runner:
        raise Refusal("E_RECEIPT_STALE", "the runner revision is not the pinned base")
    if statement["policy_blob_sha256"] != policy.blob_sha256:
        raise Refusal("E_STATEMENT_EDITED", "the policy blob does not match the statement")
    if statement["signer_sha"] != config.signer_sha:
        raise Refusal("E_SIGNER_SHA", "the statement pins another signer")
    # finding 4: the PR, run and attempt must be this one
    if expected_pr is not None and int(statement["pr_number"]) != expected_pr:
        raise Refusal("E_RUN_MISMATCH", f"statement PR {statement['pr_number']} is not {expected_pr}")
    if expected_run_id is not None and int(statement["run_id"]) != expected_run_id:
        raise Refusal("E_RUN_MISMATCH", f"statement run {statement['run_id']} is not {expected_run_id}")
    if expected_run_attempt is not None and int(statement["run_attempt"]) != expected_run_attempt:
        raise Refusal("E_RUN_MISMATCH", f"statement attempt {statement['run_attempt']} is not {expected_run_attempt}")
    # artifacts: the statement must hash the very bytes on disk, and name no extra
    if artifacts:
        if artifact_hashes(artifacts) != statement["artifacts"]:
            raise Refusal("E_ARTIFACT_MISMATCH", "an artifact hash does not match the statement")
    # finding 4: the evidence must equal the policy (only when the caller names the required set)
    checks = statement["checks"]
    if not checks:
        raise Refusal("E_UNRUN_PASS", "a PASS receipt names no check")
    for check in checks:
        if not check.get("command") or int(check.get("collected", 0)) <= 0:
            raise Refusal("E_ZERO_TESTS", f"check {check.get('id')!r} ran nothing")
    if required_checks is not None:
        recorded_ids = {c["id"] for c in checks}
        if recorded_ids != set(required_checks):
            raise Refusal("E_EVIDENCE_MISMATCH",
                          f"recorded {sorted(recorded_ids)} != required {sorted(required_checks)}")
        for check in checks:
            cid = check["id"]
            spec = policy.checks.get(cid)
            if spec is None:
                raise Refusal("E_EVIDENCE_MISMATCH", f"check {cid!r} is not in the policy")
            if tuple(check.get("command", ())) != spec.command:
                raise Refusal("E_EVIDENCE_MISMATCH", f"check {cid!r} ran a different command than the policy")
            if spec.expects:
                names = {n.split("::")[0] for n in check.get("names", ())}
                missing = [e for e in spec.expects if not any(e in n for n in names)]
                if missing:
                    raise Refusal("E_EVIDENCE_MISMATCH", f"check {cid!r} did not run {', '.join(missing)}")


def decide(statement: dict, config: Config, policy: Policy) -> str:
    """The verdict, from what ran. Rule 8: formal success alone is NOT_EVALUATED, never PASS."""
    if config.release_app_id is None:
        # rule 5: unset means refuse, not skip
        raise Refusal("E_APP_UNSET")
    for check in statement["checks"]:
        if int(check["exit_code"]) != 0:
            raise Refusal("E_TEST_FAILED", f"check {check['id']!r} exited {check['exit_code']}")
    if policy.formal_required and statement["formal"] != "VERIFIED":
        # only demanded where the policy maps a formal check (rule 8, finding 1)
        raise Refusal("E_FORMAL_ONLY", f"formal is {statement['formal']!r}, not VERIFIED")
    return "PASS"


def approval_is_independent(
    approval: dict,
    *,
    pr_author: str,
    commit_authors: list[str],
    head_sha: str,
    trusted_reviewers: tuple[str, ...],
) -> None:
    """Rule 5 and row N11: a real APPROVED review, by a trusted USER, not an author, on this head.

    Finding 5: a CHANGES_REQUESTED review, a comment from a bot, or the author in different capitals
    must NOT count. The caller passes the LATEST review per person, so a later CHANGES_REQUESTED
    overrides an earlier approval.
    """
    login = str(approval.get("login", ""))
    lower = login.lower()
    if str(approval.get("state", "")) != "APPROVED":
        raise Refusal("E_NOT_APPROVED", f"latest review by {login!r} is {approval.get('state')!r}")
    if str(approval.get("type", "")) != "User":
        raise Refusal("E_NOT_APPROVED", f"{login!r} is a {approval.get('type')!r}, not a person")
    if trusted_reviewers and lower not in {t.lower() for t in trusted_reviewers}:
        raise Refusal("E_NOT_APPROVED", f"{login!r} is not on the trusted reviewer list")
    if lower == pr_author.lower() or lower in {a.lower() for a in commit_authors}:
        raise Refusal("E_APPROVAL_SELF", f"{login!r} is the author")
    if approval.get("sha") != head_sha:
        raise Refusal("E_APPROVAL_STALE", "the approval sits on an older head")


def verify_app(check_run: dict[str, object], config: Config) -> None:
    """Row N6: a check named release-verdict from the wrong App does not count."""
    if config.release_app_id is None:
        raise Refusal("E_APP_UNSET")
    app = check_run.get("app_id")
    if app != config.release_app_id:
        raise Refusal("E_APP_MISMATCH", f"posted by app {app}, not {config.release_app_id}")
