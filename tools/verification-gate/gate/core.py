"""Core of the verification gate: receipts, artifact hashing, and the check.

Dependency-light: standard library only (subprocess, json, hashlib, datetime).
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

SCHEMA = "verification-gate/receipt@2"
PASS_VERDICTS = ("PASS", "PASS+NOTES")
FAIL_VERDICT = "FAIL"
ALL_VERDICTS = ("PASS", "PASS+NOTES", "FAIL")

# A PASS / PASS+NOTES receipt must carry cited proof: a non-empty list of
# citations. A citation names the exact source (file + line + the SHA-256 of
# that line's content at the commit) or a command (the command, the SHA-256 of
# its output, and a repo path it exercised). Every citation is checked against
# the commit's own tree, so a citation that does not match the revision is
# refused. A FAIL receipt needs none. These citations are data, not run: the
# gate executes no untrusted command.
PROOF_KINDS = ("file", "command")

# Exit codes of the check program (gate/check.py).
EXIT_OK = 0          # a matching PASS / PASS+NOTES receipt with cited proof exists for this exact commit
EXIT_NO_RECEIPT = 1  # no receipt at all for this commit
EXIT_FAIL = 2        # a receipt exists but its verdict is FAIL
EXIT_STALE = 3       # a receipt exists for a different revision (or the artifact hash drifted)
EXIT_ERROR = 4       # usage / git / receipt-parse error (including a malformed receipt)
EXIT_NO_PROOF = 5    # a matching PASS receipt carries no cited proof, or a citation does not match the revision
EXIT_NO_APPROVAL = 6 # the pull request has no authenticated non-author approval on its head
EXIT_CHECK_FAILED = 7 # a mapped check failed on the parent or on the head (gate/ladder.py)

REQUIRED_FIELDS = (
    "schema",
    "repo",
    "commit",
    "verifier",
    "method",
    "timestamp",
    "verdict",
    "artifacts_sha256",
)


class GateError(Exception):
    """A recoverable gate error (bad input, missing commit, bad receipt)."""


def _git(repo: str | os.PathLike[str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True
    )


def resolve_commit(repo: str | os.PathLike[str], rev: str) -> str:
    """Return the full commit SHA for *rev* in *repo*, or raise GateError."""
    p = _git(repo, "rev-parse", "--verify", f"{rev}^{{commit}}")
    if p.returncode != 0:
        raise GateError(f"cannot resolve {rev!r} as a commit in {repo}: {p.stderr.strip()}")
    return p.stdout.strip()


def artifacts_sha256(repo: str | os.PathLike[str], sha: str) -> str:
    """SHA-256 over the canonical, content-addressed tree listing of *sha*.

    ``git ls-tree -r --full-tree`` lists (mode, type, blob-oid, path) for every
    file, so this hash changes when any tracked file's content or path changes.
    """
    p = _git(repo, "ls-tree", "-r", "--full-tree", sha)
    if p.returncode != 0:
        raise GateError(f"cannot read the tree of {sha}: {p.stderr.strip()}")
    return hashlib.sha256(p.stdout.encode("utf-8")).hexdigest()


_SSH_REMOTE = re.compile(r"^(?:ssh://)?git@([^:/]+)[:/](.+)$")


def normalize_repo(url: str) -> str:
    """One canonical repo identity, so two spellings of one repo compare equal.

    The CI checkout writes the origin without ``.git``, a normal clone with it,
    and an SSH remote uses ``git@host:owner/repo``. All of them become
    ``https://<lowercase-host>/<path>`` with no trailing ``.git`` or ``/``, so a
    FAIL recorded under one spelling is visible to a reader using another. A
    path with no scheme (a local toplevel) is returned unchanged.
    """
    s = (url or "").strip().rstrip("/")
    if not s:
        return s
    if s.endswith(".git"):
        s = s[:-4]
    m = _SSH_REMOTE.match(s)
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


def repo_id(repo: str | os.PathLike[str]) -> str:
    """A stable identity for the repo: its origin URL, else its toplevel path."""
    p = _git(repo, "config", "--get", "remote.origin.url")
    if p.returncode == 0 and p.stdout.strip():
        return normalize_repo(p.stdout.strip())
    p = _git(repo, "rev-parse", "--show-toplevel")
    if p.returncode == 0 and p.stdout.strip():
        return p.stdout.strip()
    return str(Path(repo).resolve())


def default_store(repo: str | os.PathLike[str]) -> Path:
    """Where receipts live. Inside .git by default, so the audited tree is
    unaffected (a receipt can never change the commit it describes)."""
    env = os.environ.get("VERIFICATION_RECEIPTS")
    if env:
        return Path(env)
    # --git-common-dir is shared across linked worktrees, so a verdict recorded
    # in one worktree is seen in the others; --git-dir would be per-worktree.
    p = _git(repo, "rev-parse", "--git-common-dir")
    if p.returncode == 0 and p.stdout.strip():
        gitdir = Path(p.stdout.strip())
        if not gitdir.is_absolute():
            gitdir = (Path(repo) / gitdir).resolve()
        return gitdir / "verification-receipts"
    p = _git(repo, "rev-parse", "--absolute-git-dir")
    if p.returncode == 0 and p.stdout.strip():
        return Path(p.stdout.strip()) / "verification-receipts"
    return Path(repo) / ".verification-receipts"


def _optional_link(value: object, name: str) -> str | None:
    """A stripped optional link value; None when omitted, else a non-empty str."""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise GateError(f"{name} must be a non-empty string when provided")
    return value.strip()


def make_receipt(
    repo: str | os.PathLike[str],
    commit: str,
    verifier: str,
    method: str,
    verdict: str,
    notes: str = "",
    timestamp: str | None = None,
    proof: list[dict] | None = None,
    task_id: str | None = None,
    handoff_ref: str | None = None,
) -> dict:
    """Build a receipt dict for *commit* (resolved to its full SHA).

    A PASS / PASS+NOTES receipt must carry *proof*: a non-empty list of
    citations. Each citation is checked to match *commit* here, so a PASS whose
    proof does not match the revision cannot be recorded by accident.

    An optional *task_id* and *handoff_ref* link the receipt to a task closure.
    Each is stored stripped when provided and omitted when None, so existing
    receipt@2 records are unchanged.
    """
    if verdict not in ALL_VERDICTS:
        raise GateError(f"verdict must be one of {ALL_VERDICTS}, got {verdict!r}")
    sha = resolve_commit(repo, commit)
    proof = list(proof or [])
    if verdict in PASS_VERDICTS:
        if not proof:
            raise GateError(
                f"a {verdict} receipt must cite proof: give at least one "
                f"--cite-file or --cite-json citation"
            )
        for i, cit in enumerate(proof):
            validate_citation(cit, i)
        reason = proof_reason(repo, sha, {"proof": proof})
        if reason is not None:
            raise GateError(reason)
    if timestamp is None:
        timestamp = (
            datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        )
    receipt = {
        "schema": SCHEMA,
        "repo": repo_id(repo),
        "commit": sha,
        "verifier": verifier,
        "method": method,
        "timestamp": timestamp,
        "verdict": verdict,
        "artifacts_sha256": artifacts_sha256(repo, sha),
        "proof": proof,
        "notes": notes,
    }
    task_id = _optional_link(task_id, "task_id")
    handoff_ref = _optional_link(handoff_ref, "handoff_ref")
    if task_id is not None:
        receipt["task_id"] = task_id
    if handoff_ref is not None:
        receipt["handoff_ref"] = handoff_ref
    return receipt


_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _repo_path(path: object) -> str:
    """Normalize and check a repo-relative path used by a citation."""
    if not isinstance(path, str) or not path.strip():
        raise GateError("citation path must be a non-empty string")
    p = path.strip().replace("\\", "/")
    if p.startswith("/") or re.match(r"^[A-Za-z]:", p):
        raise GateError(f"citation path must be repo-relative, got {path!r}")
    if any(seg in ("", ".", "..") for seg in p.split("/")):
        raise GateError(f"citation path is not a clean repo-relative path: {path!r}")
    return p


def _blob_text(repo: str | os.PathLike[str], sha: str, path: str) -> str:
    """The committed bytes of *path* at *sha*, decoded as UTF-8.

    Raises GateError when the path is not a file at that commit, so a citation
    that names a path the revision does not contain is refused.
    """
    p = subprocess.run(
        ["git", "-C", str(repo), "show", f"{sha}:{path}"], capture_output=True
    )
    if p.returncode != 0:
        raise GateError(f"{path} is not a file at {sha[:12]}")
    try:
        return p.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise GateError(f"{path} at {sha[:12]} is not valid UTF-8: {exc}") from exc


def _blob_lines(text: str) -> list[str]:
    """Split committed text into lines; a trailing newline adds no line, and a
    trailing CR is dropped, so the line content is the same on LF and CRLF."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]


def _line_sha256(lines: list[str], line: int) -> str:
    return hashlib.sha256(lines[line - 1].encode("utf-8")).hexdigest()


def validate_citation(cit: object, index: int = 0) -> None:
    """Check one citation's shape (not yet whether it matches a revision)."""
    where = f"proof[{index}]"
    if not isinstance(cit, dict):
        raise GateError(f"{where} is not an object")
    kind = cit.get("kind")
    if kind not in PROOF_KINDS:
        raise GateError(f"{where}.kind must be one of {PROOF_KINDS}, got {kind!r}")
    if kind == "file":
        _repo_path(cit.get("file"))
        line = cit.get("line")
        if not isinstance(line, int) or isinstance(line, bool) or line < 1:
            raise GateError(f"{where}.line must be a positive integer")
        if not isinstance(cit.get("sha256"), str) or not _HEX64.match(cit["sha256"]):
            raise GateError(f"{where}.sha256 must be a 64-character lowercase hex digest")
    else:  # command
        if not isinstance(cit.get("command"), str) or not cit["command"].strip():
            raise GateError(f"{where}.command must be a non-empty string")
        if not isinstance(cit.get("output_sha256"), str) or not _HEX64.match(cit["output_sha256"]):
            raise GateError(f"{where}.output_sha256 must be a 64-character lowercase hex digest")
        _repo_path(cit.get("artifact"))


def make_file_citation(
    repo: str | os.PathLike[str], commit: str, path: str, line: int
) -> dict:
    """Build a file citation, hashing the cited line as read from the commit."""
    sha = resolve_commit(repo, commit)
    p = _repo_path(path)
    lines = _blob_lines(_blob_text(repo, sha, p))
    if not isinstance(line, int) or isinstance(line, bool) or line < 1 or line > len(lines):
        raise GateError(f"{p}:{line} is out of range at {sha[:12]} ({len(lines)} line(s))")
    return {"kind": "file", "file": p, "line": line, "sha256": _line_sha256(lines, line)}


def make_command_citation(
    repo: str | os.PathLike[str], commit: str, command: str, output_sha256: str, artifact: str
) -> dict:
    """Build a command citation. The named *artifact* must exist at the commit."""
    sha = resolve_commit(repo, commit)
    cit = {
        "kind": "command",
        "command": command,
        "output_sha256": output_sha256,
        "artifact": artifact,
    }
    validate_citation(cit)
    _blob_text(repo, sha, cit["artifact"])  # refuses an artifact the commit does not contain
    cit["command"] = cit["command"].strip()
    return cit


def _citation_reason(repo: str | os.PathLike[str], sha: str, cit: dict) -> str | None:
    """None when *cit* matches the revision *sha*, else a human reason."""
    if cit["kind"] == "file":
        path = cit["file"]
        try:
            lines = _blob_lines(_blob_text(repo, sha, path))
        except GateError as exc:
            return f"citation does not match revision {sha[:12]}: {exc}"
        if cit["line"] > len(lines):
            return (
                f"citation does not match revision {sha[:12]}: "
                f"{path}:{cit['line']} is out of range ({len(lines)} line(s))"
            )
        if _line_sha256(lines, cit["line"]) != cit["sha256"]:
            return (
                f"citation does not match revision {sha[:12]}: "
                f"{path}:{cit['line']} content does not match the recorded hash"
            )
        return None
    # command: the output is attested, not re-run (the gate runs no untrusted
    # command); it is bound to the revision by the artifact path it names.
    try:
        _blob_text(repo, sha, cit["artifact"])
    except GateError as exc:
        return f"citation does not match revision {sha[:12]}: {exc}"
    return None


def proof_reason(repo: str | os.PathLike[str], sha: str, obj: dict) -> str | None:
    """None when *obj* carries cited proof that matches *sha*, else a reason."""
    proof = obj.get("proof")
    if not proof:
        return (
            f"no cited proof for {sha[:12]}: a PASS receipt must cite at least one "
            f"source (file + line) or command"
        )
    if not isinstance(proof, list):
        return "receipt 'proof' must be a list of citations"
    for i, cit in enumerate(proof):
        try:
            validate_citation(cit, i)
        except GateError as exc:
            return f"invalid citation for {sha[:12]}: {exc}"
    if not any(isinstance(cit, dict) and cit.get("kind") == "file" for cit in proof):
        return (
            f"no verifiable proof for {sha[:12]}: a command citation's output is "
            f"attested, not checked, so a PASS must also cite at least one file + line"
        )
    for cit in proof:
        reason = _citation_reason(repo, sha, cit)
        if reason is not None:
            return reason
    return None


def validate_receipt(obj: object) -> dict:
    if not isinstance(obj, dict):
        raise GateError("receipt is not a JSON object")
    for field in REQUIRED_FIELDS:
        if field not in obj:
            raise GateError(f"receipt is missing field {field!r}")
    if obj["schema"] != SCHEMA:
        raise GateError(f"receipt schema {obj['schema']!r} != {SCHEMA!r}")
    for field in ("repo", "verifier", "method", "timestamp"):
        if not isinstance(obj[field], str) or not obj[field].strip():
            raise GateError(f"receipt field {field!r} must be a non-empty string")
    if not isinstance(obj["commit"], str) or not _HEX40.match(obj["commit"]):
        raise GateError("receipt 'commit' must be a 40-character lowercase hex SHA")
    if obj["verdict"] not in ALL_VERDICTS:
        raise GateError(f"receipt verdict {obj['verdict']!r} is not one of {ALL_VERDICTS}")
    if not isinstance(obj["artifacts_sha256"], str) or not _HEX64.match(obj["artifacts_sha256"]):
        raise GateError("receipt 'artifacts_sha256' must be a 64-character lowercase hex digest")
    if "proof" in obj:
        proof = obj["proof"]
        if not isinstance(proof, list):
            raise GateError("receipt 'proof' must be a list of citations")
        for i, cit in enumerate(proof):
            validate_citation(cit, i)
    for link in ("task_id", "handoff_ref"):
        if link in obj and (not isinstance(obj[link], str) or not obj[link].strip()):
            raise GateError(f"receipt field {link!r} must be a non-empty string")
    return obj


def load_receipts(store: str | os.PathLike[str]) -> list[tuple[Path, dict]]:
    """Load all receipts in *store*. Unparseable ones are returned with
    ``{"_invalid": <reason>}`` so a bad file is visible, not silently skipped."""
    store = Path(store)
    out: list[tuple[Path, dict]] = []
    if not store.is_dir():
        return out
    for path in sorted(store.glob("*.json")):
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
            out.append((path, validate_receipt(obj)))
        except (json.JSONDecodeError, UnicodeDecodeError, GateError) as exc:
            out.append((path, {"_invalid": str(exc)}))
    return out


def _existing_fail(store: Path, repo: str, commit: str, tree: str | None = None) -> Path | None:
    """The first FAIL receipt already recorded for this (repo, commit), or, when
    *tree* is given, for the same content at another commit.

    Fail-closed: a file named ``<commit>.fail*.json`` counts even if it does not
    parse, so an unreadable terminal FAIL still cannot be cleared by a PASS. The
    repo is compared in normal form, so a FAIL recorded from a clone (``.git``)
    blocks a reader using the CI address. A FAIL is keyed to the tree as well as
    the SHA, so an empty commit with the same tree opens no fresh PASS slot.
    """
    rid = normalize_repo(repo)
    for path in sorted(store.glob("*.json")):
        if path.name.startswith(f"{commit}.fail"):
            return path
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(obj, dict) or obj.get("verdict") != FAIL_VERDICT:
            continue
        if normalize_repo(obj.get("repo", "")) != rid:
            continue
        if obj.get("commit") == commit or (tree is not None and obj.get("artifacts_sha256") == tree):
            return path
    return None


def _unique_path(store: Path, name: str) -> Path:
    """A path for a new receipt file that never overwrites an existing one."""
    path = store / name
    n = 1
    while path.exists():
        path = store / f"{name[:-5]}-{n}.json"
        n += 1
    return path


def write_receipt(store: str | os.PathLike[str], receipt: dict) -> Path:
    """Store *receipt* without ever erasing a FAIL for the same (repo, commit).

    A FAIL is terminal for its exact commit and for its content: it is written
    to its own immutable file (``<commit>.fail.json``), never the PASS slot, so
    a later PASS cannot overwrite it, and recording a PASS for a commit that
    already carries a FAIL, or for an empty commit with the same tree, is
    refused. A fixed change is a new commit with new content.
    """
    store = Path(store)
    store.mkdir(parents=True, exist_ok=True)
    commit = receipt["commit"]
    if receipt["verdict"] == FAIL_VERDICT:
        path = _unique_path(store, f"{commit}.fail.json")
        with open(path, "x", encoding="utf-8") as fh:
            fh.write(json.dumps(receipt, indent=2) + "\n")
        return path
    prior = _existing_fail(store, receipt["repo"], commit, receipt["artifacts_sha256"])
    if prior is not None:
        raise GateError(
            f"a FAIL for {commit[:12]} is already recorded in {prior.name} and is "
            f"irreversible for that exact commit, so this {receipt['verdict']} "
            f"cannot clear it. Fix the code and verify the new commit."
        )
    path = store / f"{commit}.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return path


def is_ancestor(repo: str | os.PathLike[str], older: str, newer: str) -> bool:
    return _git(repo, "merge-base", "--is-ancestor", older, newer).returncode == 0


def evaluate(
    repo: str | os.PathLike[str], commit: str, store: str | os.PathLike[str]
) -> tuple[int, str]:
    """The gate. Returns ``(exit_code, reason)``.

    Exit 0 only when a receipt exists whose ``commit`` is exactly the resolved
    head SHA, whose verdict is PASS / PASS+NOTES, whose ``artifacts_sha256``
    still matches that commit's tree, and which carries cited proof that matches
    the revision. A PASS without proof, or with a citation that does not match
    the revision, is refused (EXIT_NO_PROOF).
    """
    sha = resolve_commit(repo, commit)
    actual = artifacts_sha256(repo, sha)
    rid = repo_id(repo)
    receipts = load_receipts(store)

    # 0. A receipt that cannot be read is a hard error, never a silent skip.
    for path, obj in receipts:
        if "_invalid" in obj:
            return EXIT_ERROR, f"unreadable receipt {path.name}: {obj['_invalid']}"

    pairs = [(path, obj) for path, obj in receipts
             if normalize_repo(obj.get("repo", "")) == rid]
    exact = [(path, obj) for path, obj in pairs if obj["commit"] == sha]

    # 1. A FAIL for this exact revision always refuses, even if a PASS also
    #    matches. This is order-independent, so no file can shadow it.
    fails = [(p, o) for p, o in pairs
             if o["verdict"] == FAIL_VERDICT
             and (o["commit"] == sha or o.get("artifacts_sha256") == actual)]
    if fails:
        return EXIT_FAIL, f"FAIL verdict for {sha[:12]} by {fails[0][1].get('verifier', '?')}"

    # 2. Otherwise the LATEST receipt for this (repo, sha) wins.
    if exact:
        path, latest = max(exact, key=lambda po: (po[1]["timestamp"], po[0].name))
        if latest["verdict"] not in PASS_VERDICTS:
            return EXIT_ERROR, f"unrecognised verdict {latest['verdict']!r} in {path.name}"
        if latest["artifacts_sha256"] != actual:
            return EXIT_STALE, (
                f"artifact hash mismatch for {sha[:12]}: receipt "
                f"{latest['artifacts_sha256'][:12]} != head {actual[:12]}"
            )
        reason = proof_reason(repo, sha, latest)
        if reason is not None:
            return EXIT_NO_PROOF, reason
        return EXIT_OK, (
            f"verified {latest['verdict']} for {sha[:12]} by {latest.get('verifier', '?')} "
            f"with {len(latest['proof'])} cited proof"
        )

    # 3. No exact receipt: is there a verdict for a different revision (stale)?
    if pairs:
        ancestor = None
        for _p, obj in pairs:
            if obj["commit"] != sha and is_ancestor(repo, obj["commit"], sha):
                ancestor = obj
        if ancestor is not None:
            return EXIT_STALE, (
                f"stale: a {ancestor['verdict']} verdict exists for ancestor "
                f"{ancestor['commit'][:12]}, not for head {sha[:12]}; the head changed "
                f"after the verdict"
            )
        return EXIT_STALE, (
            f"stale: {len(pairs)} receipt(s) exist for this repo but none for "
            f"head {sha[:12]}"
        )

    # 4. Nothing at all.
    return EXIT_NO_RECEIPT, f"no verification receipt for {sha[:12]}"
