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

import datetime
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
RECEIPT_SCHEMA = "verification-gate/receipt@2"
DERIVED_VERIFIER = "release-gate"
DERIVED_NOTES = ("the mapped tests passed on this head; code under test can print fake passes and "
                 "exit 0, so PASS means the mapped tests passed, not that the change is correct")
DERIVED_FAIL_NOTES = ("a mapped check failed on this head; this FAIL is permanent for this commit "
                      "and for its tree, so the fix is a new commit")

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


def normalize_repo(url: str) -> str:
    s = (url or "").strip().rstrip("/")
    if not s:
        return s
    if s.endswith(".git"):
        s = s[:-4]
    m = re.match(r"^(?:ssh://)?git@([^:/]+)[:/](.+)$", s)
    if m:
        return f"https://{m.group(1).lower()}/{m.group(2).rstrip('/')}"
    if "://" in s:
        rest = s.split("://", 1)[1]
        host, slash, path = rest.partition("/")
        if "@" in host:
            host = host.rsplit("@", 1)[1]
        host = host.lower()
        return f"https://{host}/{path}" if slash else f"https://{host}"
    return s


def canonical_repo(repo: str) -> str:
    if repo.startswith("http://") or repo.startswith("https://") or "@" in repo or "/" not in repo:
        return normalize_repo(repo)
    return normalize_repo(f"https://github.com/{repo}")


def _blob_lines(text: str) -> list[str]:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]


def file_citation(repo: str | Path, commit: str, path: str, line: int = 1) -> dict:
    proc = subprocess.run(["git", "-C", str(repo), "show", f"{commit}:{path}"], capture_output=True)
    if proc.returncode != 0:
        raise Refusal("E_NO_RECEIPT", f"{path} is not a file at {commit[:12]}")
    lines = _blob_lines(proc.stdout.decode("utf-8", "replace"))
    if line < 1 or line > len(lines):
        raise Refusal("E_NO_RECEIPT", f"{path}:{line} is out of range at {commit[:12]}")
    return {"kind": "file", "file": path, "line": line,
            "sha256": sha256_bytes(lines[line - 1].encode("utf-8"))}


def proof_from_tests(repo: str | Path, commit: str, names: list[str], fallback: str | None = None) -> list[dict]:
    """Citations to the MAPPED test lines at the head, skipping a file absent from that head.

    Only the test files the run actually named are cited, so a receipt cites real mapped test lines
    (rule 9). A removed file is skipped (finding B14). The ``fallback`` argument is kept for callers and
    is not used: a non-test fallback is not a mapped test line, so no proof means no derived receipt.
    """
    out: list[dict] = []
    for f in sorted({n for n in names if n}):
        try:
            out.append(file_citation(repo, commit, f, 1))
        except Refusal:
            continue
        if len(out) >= 8:
            break
    return out


def derived_receipt(
    repo: str,
    commit: str,
    verdict: str,
    method: str,
    artifacts: str,
    proof: list[dict] | None = None,
    notes: str = DERIVED_NOTES,
) -> dict:
    if verdict not in ("PASS", "PASS+NOTES", "FAIL"):
        raise Refusal("E_NO_RECEIPT", f"bad verdict {verdict!r}")
    if not re.fullmatch(r"[0-9a-f]{40}", commit or ""):
        raise Refusal("E_NO_RECEIPT", "the receipt commit is not a 40-character lowercase hex SHA")
    if not re.fullmatch(r"[0-9a-f]{64}", artifacts or ""):
        raise Refusal("E_NO_RECEIPT", "the receipt artifact hash is not a 64-character hex digest")
    if verdict != "FAIL" and not proof:
        raise Refusal("E_NO_RECEIPT", "a PASS receipt must cite at least one mapped test line")
    return {
        "schema": RECEIPT_SCHEMA,
        "repo": canonical_repo(repo),
        "commit": commit,
        "verifier": DERIVED_VERIFIER,
        "method": method,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verdict": verdict,
        "artifacts_sha256": artifacts,
        "proof": list(proof or []),
        "notes": notes,
    }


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
    if required_checks is not None:
        recorded_ids = {c["id"] for c in checks}
        if len(recorded_ids) != len(checks) or recorded_ids != set(required_checks):
            raise Refusal("E_EVIDENCE_MISMATCH",
                          f"recorded {sorted(recorded_ids)} != required {sorted(required_checks)}")
        for check in checks:
            cid = check["id"]
            spec = policy.checks.get(cid)
            if spec is None:
                raise Refusal("E_EVIDENCE_MISMATCH", f"check {cid!r} is not in the policy")
            if tuple(check.get("command", ())) != spec.command:
                raise Refusal("E_EVIDENCE_MISMATCH", f"check {cid!r} ran a different command than the policy")
    for check in checks:
        if not check.get("command"):
            raise Refusal("E_ZERO_TESTS", f"check {check.get('id')!r} names no command")
        if "exit_code" not in check or check["exit_code"] is None:
            raise Refusal("E_MISSING_FIELD", f"check {check.get('id')!r} names no exit_code")
    for check in checks:
        code = int(check["exit_code"])
        if code not in (0, 5):
            raise Refusal("E_TEST_FAILED", f"check {check.get('id')!r} exited {code}")
    for check in checks:
        code = int(check["exit_code"])
        collected = int(check.get("collected", 0))
        if code == 5 or (code == 0 and collected <= 0):
            raise Refusal("E_ZERO_TESTS", f"check {check.get('id')!r} ran nothing")
    if required_checks is not None:
        for check in checks:
            cid = check["id"]
            spec = policy.checks[cid]
            if spec.expects and int(check["exit_code"]) == 0:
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
    if config.signing == "required":
        if policy.formal_required and statement["signed"] != "SIGNED":
            raise Refusal("E_SIGNATURE_REQUIRED", f"signed is {statement['signed']!r}, not SIGNED")
    elif statement["signed"] != "UNAVAILABLE":
        raise Refusal("E_SIGNATURE_REQUIRED",
                      f"the policy allows an unsigned receipt, but signed is {statement['signed']!r}")
    return "PASS"


def _review_login(review: dict) -> str:
    user = review.get("user") if isinstance(review.get("user"), dict) else {}
    return str(review.get("login") or user.get("login") or "")


def _review_state(review: dict) -> str:
    return str(review.get("state", ""))


def _review_type(review: dict) -> str:
    user = review.get("user") if isinstance(review.get("user"), dict) else {}
    return str(review.get("type") or user.get("type") or "")


def _review_sha(review: dict) -> str:
    return str(review.get("sha") or review.get("commit_id") or "")


def latest_decisions(reviews: list[dict]) -> dict[str, dict]:
    """The latest real decision per person, IGNORING a COMMENTED or PENDING review (finding 5)."""
    latest: dict[str, dict] = {}
    for r in reviews:
        if not isinstance(r, dict):
            continue
        login = _review_login(r).lower()
        if not login or _review_state(r) in ("COMMENTED", "PENDING", ""):
            continue
        prev = latest.get(login)
        if prev is None or str(r.get("submitted_at", "")) >= str(prev.get("submitted_at", "")):
            latest[login] = r
    return latest


def approval_is_independent(
    approval: dict | list[dict],
    *,
    pr_author: str,
    commit_authors: list[str],
    head_sha: str,
    trusted_reviewers: tuple[str, ...],
) -> None:
    """Rule 5: ANY trusted person whose latest decision, ignoring comments, is APPROVED on this head.

    A stranger's earlier approval and a later comment from the trusted person must not block a valid
    approval (finding 5). An empty reviewer list refuses (finding 3). Reads GitHub's real review shape
    (``user.login``, ``user.type``, ``commit_id``) and the flat shape.
    """
    reviews = approval if isinstance(approval, list) else [approval]
    if not trusted_reviewers:
        raise Refusal("E_TRUSTED_UNSET", "no trusted reviewer list is configured; refusing, not skipping")
    trusted = {t.lower() for t in trusted_reviewers}
    authors = {pr_author.lower()} | {a.lower() for a in commit_authors}
    latest = latest_decisions([r for r in reviews if isinstance(r, dict)])
    stale = ""
    self_approved = ""
    for login, r in latest.items():
        if _review_state(r) not in ("APPROVED",):
            continue
        if _review_type(r) != "User":
            continue
        sha = _review_sha(r)
        if login in authors:
            self_approved = login
            continue
        if login not in trusted:
            continue
        if sha != head_sha:
            stale = login
            continue
        return
    if stale:
        raise Refusal("E_APPROVAL_STALE", f"the approval by {stale!r} sits on an older head")
    if self_approved:
        raise Refusal("E_APPROVAL_SELF", f"{self_approved!r} is the author")
    raise Refusal("E_NOT_APPROVED", "no trusted person approved this head")


def verify_app(check_run: dict[str, object], config: Config) -> None:
    """Row N6: a check named release-verdict from the wrong App does not count."""
    if config.release_app_id is None:
        raise Refusal("E_APP_UNSET")
    app = check_run.get("app_id")
    if app != config.release_app_id:
        raise Refusal("E_APP_MISMATCH", f"posted by app {app}, not {config.release_app_id}")
