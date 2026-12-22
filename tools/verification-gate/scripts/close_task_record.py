#!/usr/bin/env python3
"""Close a task with a linked completion record.

Build a completion record that joins a task id, its acceptance, an exact
commit's revision receipt (with cited proof), the commit's artifacts hash and a
handoff ref, in the shape of the shared ``kernel_receipts`` row. Verify a saved
record against a repo and receipt store. The gate's own verdict must be
EXIT_OK and the cited proof must match the revision, so an unlinked, stale or
unproved closure is refused.

Usage:
  python close_task_record.py --repo <path> --commit <sha> --store <dir> \
      --task-id <id> --acceptance "<text>" --handoff-ref <ref> --actor <who> \
      [--out <file>]
  python close_task_record.py --verify-record <file> --repo <path> --store <dir>

Exit 0 on success; the gate's own code when the receipt is missing, FAIL, stale
or unproved (1/2/3/5), and 4 on usage or a link mismatch.
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gate import core  # noqa: E402

LINK_FIELDS = ("task_id", "acceptance", "handoff_ref", "commit", "artifacts_sha256")


def _required(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise core.GateError(f"{name} is required and must not be blank")
    return value.strip()


def _linked_receipt(repo: str, sha: str, store: str) -> tuple[dict, Path]:
    rid = core.repo_id(repo)
    candidates = [
        (path, obj)
        for path, obj in core.load_receipts(store)
        if "_invalid" not in obj
        and core.normalize_repo(obj.get("repo", "")) == rid
        and obj.get("commit") == sha
        and obj.get("verdict") in core.PASS_VERDICTS
    ]
    if not candidates:
        raise core.GateError(f"no PASS / PASS+NOTES receipt for {sha[:12]} in {store}")
    path, obj = max(candidates, key=lambda po: (po[1]["timestamp"], po[0].name))
    return obj, path


def _record_notes(record: dict) -> dict:
    meta = record.get("notes")
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except json.JSONDecodeError as exc:
            raise core.GateError(f"record notes are not JSON: {exc}") from exc
    return meta if isinstance(meta, dict) else {}


def _new_record(sha: str, receipt_path: Path, meta: dict, actor: str) -> dict:
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    return {
        "id": f"closure:{meta['task_id']}:{sha[:12]}",
        "natural_key": f"closure:{meta['task_id']}:{sha[:12]}",
        "task_id": meta["task_id"],
        "actor": actor,
        "outcome": "success",
        "artifact": str(receipt_path),
        "notes": json.dumps(meta, sort_keys=True, separators=(",", ":")),
        "created_at": stamp,
    }


def build(args: argparse.Namespace) -> int:
    task_id = _required(args.task_id, "task_id")
    acceptance = _required(args.acceptance, "acceptance")
    handoff_ref = _required(args.handoff_ref, "handoff_ref")
    actor = _required(args.actor, "actor")
    store = args.store or str(core.default_store(args.repo))

    code, reason = core.evaluate(args.repo, args.commit, store)
    if code != core.EXIT_OK:
        print(f"close: ERROR: {reason}", file=sys.stderr)
        return code

    sha = core.resolve_commit(args.repo, args.commit)
    receipt, receipt_path = _linked_receipt(args.repo, sha, store)
    for field, value in (("task_id", task_id), ("handoff_ref", handoff_ref)):
        if field in receipt and receipt[field] != value:
            print(
                f"close: ERROR: receipt {field} {receipt[field]!r} disagrees with {value!r}",
                file=sys.stderr,
            )
            return core.EXIT_ERROR

    meta = {
        "task_id": task_id,
        "acceptance": acceptance,
        "repo": core.repo_id(args.repo),
        "commit": sha,
        "artifacts_sha256": core.artifacts_sha256(args.repo, sha),
        "verdict": receipt["verdict"],
        "verifier": receipt.get("verifier", ""),
        "receipt_path": str(receipt_path),
        "handoff_ref": handoff_ref,
    }
    record = _new_record(sha, receipt_path, meta, actor)
    text = json.dumps(record, sort_keys=True, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"close: wrote closure {record['natural_key']} -> {args.out}")
    else:
        print(text, end="")
    return core.EXIT_OK


def verify(args: argparse.Namespace) -> int:
    store = args.store or str(core.default_store(args.repo))
    record = json.loads(Path(args.verify_record).read_text(encoding="utf-8"))
    meta = _record_notes(record)
    for field in LINK_FIELDS:
        if not isinstance(meta.get(field), str) or not meta[field].strip():
            print(f"close: ERROR: record is missing {field}", file=sys.stderr)
            return core.EXIT_ERROR
    if record.get("task_id") != meta["task_id"]:
        print("close: ERROR: record task_id disagrees with its linked notes", file=sys.stderr)
        return core.EXIT_ERROR

    commit = meta["commit"]
    code, reason = core.evaluate(args.repo, commit, store)
    if code != core.EXIT_OK:
        print(f"close: ERROR: {reason}", file=sys.stderr)
        return code

    sha = core.resolve_commit(args.repo, commit)
    if core.artifacts_sha256(args.repo, sha) != meta["artifacts_sha256"]:
        print(f"close: ERROR: stale artifacts hash for {sha[:12]}", file=sys.stderr)
        return core.EXIT_STALE

    receipt_path = Path(str(meta.get("receipt_path", "")))
    if not receipt_path.is_file():
        print(f"close: ERROR: linked receipt {receipt_path} is missing", file=sys.stderr)
        return core.EXIT_NO_RECEIPT
    linked = json.loads(receipt_path.read_text(encoding="utf-8"))
    try:
        core.validate_receipt(linked)
    except core.GateError as exc:
        print(f"close: ERROR: linked receipt is invalid: {exc}", file=sys.stderr)
        return core.EXIT_ERROR
    if linked.get("verdict") not in core.PASS_VERDICTS:
        print("close: ERROR: linked receipt is not a PASS / PASS+NOTES", file=sys.stderr)
        return core.EXIT_ERROR
    if core.normalize_repo(linked.get("repo", "")) != core.repo_id(args.repo):
        print("close: ERROR: linked receipt names a different repo", file=sys.stderr)
        return core.EXIT_ERROR
    if linked.get("commit") != sha or linked.get("artifacts_sha256") != meta["artifacts_sha256"]:
        print("close: ERROR: linked receipt no longer matches the revision", file=sys.stderr)
        return core.EXIT_STALE
    for field in ("task_id", "handoff_ref"):
        if field in linked and linked[field] != meta[field]:
            print(f"close: ERROR: linked receipt {field} disagrees with the record", file=sys.stderr)
            return core.EXIT_ERROR

    print(f"close: OK closure {record.get('natural_key', '')} links {meta['task_id']} at {sha[:12]}")
    return core.EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="close_task_record.py", description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--commit", default=None)
    parser.add_argument("--store", default=None)
    parser.add_argument("--task-id", default=None)
    parser.add_argument("--acceptance", default=None)
    parser.add_argument("--handoff-ref", default=None)
    parser.add_argument("--actor", default=None)
    parser.add_argument("--out", default=None)
    parser.add_argument("--verify-record", default=None)
    args = parser.parse_args(argv)

    try:
        if args.verify_record:
            return verify(args)
        if not args.commit:
            parser.error("--commit is required unless --verify-record is given")
        return build(args)
    except core.GateError as exc:
        print(f"close: ERROR: {exc}", file=sys.stderr)
        return core.EXIT_ERROR
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
        print(f"close: ERROR: {exc}", file=sys.stderr)
        return core.EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
