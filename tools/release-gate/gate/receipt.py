"""Build and verify the signed statement, binding exactly what ran.

Adapted from PR #12's ``tools/verification-gate/gate/machine_receipt.py`` at head ``dbac7675``: its
hash, tree, runner and FAIL refusals passed the attack lab, so the shape is reused. The changes are the
point: the signer pin, repository and release App id come from the **trusted policy**, every bound
field is required, and the evidence must EQUAL the policy.

PR #13 second-version findings fixed here:
  * the signer may be pinned by full commit, so ``buildSignerURI`` can end ``@<commit>`` (finding 1/A4);
  * a real ``gh attestation verify --format json`` is a LIST; the certificate is read from
    ``[0].verificationResult.signature.certificate`` (finding 1/A9);
  * ``artifacts_sha256`` is the SHA-256 of ``git ls-tree -r --full-tree``, the same definition the
    existing verification gate uses (finding 2);
  * an empty ``trusted_reviewers`` list must refuse (finding 3);
  * the statement field is ``signed`` (values ``SIGNED``/``NOT_RUN``/``UNAVAILABLE``): it only records
    that the statement was signed, so it no longer claims a formal-model result (finding 7).

Credit: the machine-receipt bridge, PR #12 ``dbac7675``.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from .errors import Refusal
from .policy import Config, Policy

SCHEMA = "verification-gate/release-receipt@2"
PREDICATE_TYPE = "https://openbot.dev/verification-evidence/v2"

BOUND_FIELDS = (
    "schema", "repo", "pr_number", "head_sha", "head_tree", "base_sha", "signer_sha", "runner_sha",
    "policy_blob_sha256", "run_id", "run_attempt", "checks", "artifacts", "signed", "release_verdict",
)

_HEX40 = re.compile(r"^[0-9a-fA-F]{40}$")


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
    artifacts: dict[str, str]
    signed: str
    release_verdict: str

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, sort_keys=True) + "\n"

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.to_json().encode()).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def artifacts_sha256(repo: str | Path, sha: str) -> str:
    """SHA-256 over ``git ls-tree -r --full-tree`` for *sha*.

    This is the SAME definition the existing ``tools/verification-gate/gate/core.py`` uses, so a FAIL
    recorded by either gate is visible to the other, and an empty commit that keeps the same files keeps
    the same hash (finding 2). It is NOT the commit id and NOT the git tree id.
    """
    proc = subprocess.run(["git", "-C", str(repo), "ls-tree", "-r", "--full-tree", sha], capture_output=True)
    if proc.returncode != 0:
        raise Refusal("E_NO_RECEIPT", f"cannot read the tree of {sha[:12]}")
    return hashlib.sha256(proc.stdout).hexdigest()


def artifact_hashes(items: dict[str, bytes]) -> dict[str, str]:
    return {path: sha256_bytes(blob) for path, blob in sorted(items.items())}


def policy_blob_sha256(text: str) -> str:
    return sha256_bytes(text.encode())


def certificate_from(data: object) -> dict:
    """Return the flat certificate fields from either shape ``gh`` produces.

    ``gh attestation verify --format json`` writes a LIST whose entries carry
    ``verificationResult.signature.certificate`` (finding 1/A9). The simulated control passes the flat
    dict directly, so both are accepted.
    """
    if isinstance(data, list):
        for entry in data:
            if isinstance(entry, dict):
                cert = (entry.get("verificationResult") or {}).get("signature", {}).get("certificate")
                if isinstance(cert, dict):
                    return cert
        return {}
    if isinstance(data, dict):
        vr = data.get("verificationResult")
        if isinstance(vr, dict):
            cert = (vr.get("signature") or {}).get("certificate")
            if isinstance(cert, dict):
                return cert
    return data if isinstance(data, dict) else {}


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
        raise Refusal("E_MISSING_FIELD", f"unexpected {', '.join(extra)}")
    return data


def _signer_from_certificate(cert: dict, config: Config) -> tuple[str, str, str]:
    """Read (workflow, ref, digest) from either the bridge fields or the real Sigstore certificate."""
    workflow = cert.get("buildSignerWorkflow") or cert.get("githubWorkflowName") or ""
    ref = cert.get("buildSignerRef") or cert.get("githubWorkflowRef") or ""
    digest = cert.get("buildSignerDigest") or cert.get("githubWorkflowSHA") or cert.get("signer_digest") or ""
    uri = cert.get("buildSignerURI") or cert.get("buildConfigURI") or ""
    if uri:
        left, _, uri_ref = uri.partition("@")
        if uri_ref:
            ref = uri_ref
        marker = f"/{config.repo}/"
        workflow = left.split(marker, 1)[1] if marker in left else left
    return workflow, ref, digest


def verify_signer(cert: dict, config: Config) -> None:
    """Rule 1 and row N4: the pinned signer, at the pinned digest.

    The reusable workflow may be pinned by full commit (finding 1/A4), so a signer URI that ends
    ``@<signer_sha>`` is accepted, provided the digest is exactly that commit. A ``refs/pull/...`` merge
    ref is still refused, and a protected-branch ref must match when one is used.
    """
    workflow, ref, digest = _signer_from_certificate(cert, config)
    if workflow != config.reusable_workflow:
        raise Refusal("E_SIGNER_MISMATCH", f"{workflow!r} is not the pinned reusable workflow")
    if not config.signer_sha:
        raise Refusal("E_SIGNER_SHA", "the trusted policy pins no signer revision")
    if ref.startswith("refs/pull/"):
        raise Refusal("E_SIGNER_BRANCH", f"signed from the pull-request merge ref {ref!r}")
    if ref.startswith("refs/heads/"):
        if ref[len("refs/heads/") :] not in ("main", "master"):
            raise Refusal("E_SIGNER_BRANCH", f"signed from branch {ref!r}, not the default branch")
    elif _HEX40.match(ref):
        if ref.lower() != config.signer_sha.lower():
            raise Refusal("E_SIGNER_SHA", f"the signer commit {ref[:12]} is not the pinned {config.signer_sha[:12]}")
    else:
        raise Refusal("E_SIGNER_BRANCH", f"signed from {ref!r}, not the default branch or the pinned commit")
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
    """Every binding, in one place. Any mismatch is a refusal with its own code."""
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
    if expected_pr is not None and int(statement["pr_number"]) != expected_pr:
        raise Refusal("E_RUN_MISMATCH", f"statement PR {statement['pr_number']} is not {expected_pr}")
    if expected_run_id is not None and int(statement["run_id"]) != expected_run_id:
        raise Refusal("E_RUN_MISMATCH", f"statement run {statement['run_id']} is not {expected_run_id}")
    if expected_run_attempt is not None and int(statement["run_attempt"]) != expected_run_attempt:
        raise Refusal("E_RUN_MISMATCH", f"statement attempt {statement['run_attempt']} is not {expected_run_attempt}")
    if artifacts:
        if artifact_hashes(artifacts) != statement["artifacts"]:
            raise Refusal("E_ARTIFACT_MISMATCH", "an artifact hash does not match the statement")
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
    """The verdict, from what ran. Formal success alone is NOT_EVALUATED, never PASS."""
    if config.release_app_id is None:
        raise Refusal("E_APP_UNSET")
    for check in statement["checks"]:
        if int(check["exit_code"]) != 0:
            raise Refusal("E_TEST_FAILED", f"check {check['id']!r} exited {check['exit_code']}")
    if policy.formal_required and statement["signed"] != "SIGNED":
        raise Refusal("E_SIGNATURE_REQUIRED", f"signed is {statement['signed']!r}, not SIGNED")
    return "PASS"


def approval_is_independent(
    approval: dict,
    *,
    pr_author: str,
    commit_authors: list[str],
    head_sha: str,
    trusted_reviewers: tuple[str, ...],
) -> None:
    """Rule 5: a real APPROVED review, by a trusted USER, not an author, on this head.

    Reads GitHub's real review shape (``user.login``, ``user.type``, ``commit_id``) and the flat shape.
    An empty reviewer list refuses (finding 3): one forgotten setting must not open the protected paths.
    """
    if not trusted_reviewers:
        raise Refusal("E_TRUSTED_UNSET", "no trusted reviewer list is configured; refusing, not skipping")
    user = approval.get("user") if isinstance(approval.get("user"), dict) else {}
    login = str(approval.get("login") or user.get("login") or "")
    lower = login.lower()
    if str(approval.get("state", "")) != "APPROVED":
        raise Refusal("E_NOT_APPROVED", f"the latest review by {login!r} is {approval.get('state')!r}")
    reviewer_type = str(approval.get("type") or user.get("type") or "")
    if reviewer_type != "User":
        raise Refusal("E_NOT_APPROVED", f"{login!r} is a {reviewer_type!r}, not a person")
    if lower not in {t.lower() for t in trusted_reviewers}:
        raise Refusal("E_NOT_APPROVED", f"{login!r} is not on the trusted reviewer list")
    if lower == pr_author.lower() or lower in {a.lower() for a in commit_authors}:
        raise Refusal("E_APPROVAL_SELF", f"{login!r} is the author")
    sha = approval.get("sha") or approval.get("commit_id")
    if sha != head_sha:
        raise Refusal("E_APPROVAL_STALE", "the approval sits on an older head")


def verify_app(check_run: dict[str, object], config: Config) -> None:
    """Row N6: a check named release-verdict from the wrong App does not count."""
    if config.release_app_id is None:
        raise Refusal("E_APP_UNSET")
    app = check_run.get("app_id")
    if app != config.release_app_id:
        raise Refusal("E_APP_MISMATCH", f"posted by app {app}, not {config.release_app_id}")
