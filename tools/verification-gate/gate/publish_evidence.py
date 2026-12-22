#!/usr/bin/env python3
"""Attest an agent's receipt on a pull request, as the evidence App.

It posts a COMMENT review on the exact head. It has no approve option: a person
approves on GitHub. The receipt must already pass gate/check.py and must name an
agent, never a person. The key is read from a file and is never printed. Only
this publisher needs PyJWT; the gate itself stays standard-library.

Usage:
  uv run --no-project --with "pyjwt[crypto]" python gate/publish_evidence.py \\
      --repo <path> --store <receipts dir> \\
      --pr <number> --key <private-key.pem> [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gate import core, pr_review  # noqa: E402

API = "https://api.github.com"


def call(method: str, path: str, auth: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(
        API + path, method=method,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers={"Authorization": f"Bearer {auth}", "Accept": "application/vnd.github+json",
                 "User-Agent": "verification-gate"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise core.GateError(f"GitHub refused {method} {path}: {exc.code} {detail}") from exc
    except urllib.error.URLError as exc:
        raise core.GateError(f"GitHub is unreachable: {exc.reason}") from exc
    return json.loads(raw) if raw else {}


def review_payload(receipt: dict) -> dict:
    """The review to post. The event is fixed: this tool can never approve."""
    if not pr_review.is_agent(receipt["verifier"].strip()):
        raise core.GateError(
            f"the receipt names {receipt['verifier']!r}, not an agent; evidence is never "
            f"published in a person's name")
    body = (f"Agent evidence, not an approval. Produced by {receipt['verifier'].strip()}.\n"
            f"A person must still review and approve this exact commit.\n\n"
            f"{pr_review.evidence_marker(receipt)}")
    return {"commit_id": receipt["commit"], "event": "COMMENT", "body": body}


def app_jwt(app_id: int, key_file: str) -> str:
    import jwt

    now = int(time.time())
    claims = {"iat": now - 60, "exp": now + 300, "iss": str(app_id)}
    return jwt.encode(claims, Path(key_file).read_text(encoding="ascii"), algorithm="RS256")


def publish(cfg: dict, number: int, payload: dict, key_file: str) -> str:
    owner_repo = cfg["repository"]
    signed = app_jwt(cfg["app_id"], key_file)
    token = call("POST", f"/app/installations/{cfg['installation_id']}/access_tokens", signed, {
        "repositories": [owner_repo.split("/")[1]], "permissions": {"pull_requests": "write"},
    })["token"]
    try:
        live = call("GET", f"/repos/{owner_repo}/pulls/{number}", token)["head"]["sha"]
        if live != payload["commit_id"]:
            raise core.GateError(f"PR {number} is at {live[:12]}, the receipt is for "
                                 f"{payload['commit_id'][:12]}")
        posted = call("POST", f"/repos/{owner_repo}/pulls/{number}/reviews", token, payload)
    finally:
        call("DELETE", "/installation/token", token)
    return posted["html_url"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="publish_evidence.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", required=True, help="local clone that has the PR head")
    parser.add_argument("--store", required=True, help="receipt directory")
    parser.add_argument("--pr", required=True, type=int)
    parser.add_argument("--commit", default="HEAD")
    parser.add_argument("--key", help="the App's private key file")
    parser.add_argument("--dry-run", action="store_true", help="print the review, post nothing")
    args = parser.parse_args(argv)
    try:
        sha = core.resolve_commit(args.repo, args.commit)
        code, reason = core.evaluate(args.repo, sha, args.store)
        if code != core.EXIT_OK:
            raise core.GateError(f"the receipt does not verify (exit {code}): {reason}")
        payload = review_payload(pr_review.latest_pass(args.store, sha))
        if args.dry_run:
            print(json.dumps(payload, indent=2))
            return core.EXIT_OK
        if not args.key:
            raise core.GateError("--key is required to post")
        cfg = json.loads(pr_review.EVIDENCE_CONFIG.read_text(encoding="utf-8-sig"))
        print(f"attested: {publish(cfg, args.pr, payload, args.key)}")
    except (core.GateError, OSError) as exc:
        print(f"publish-evidence: ERROR: {exc}", file=sys.stderr)
        return core.EXIT_ERROR
    return core.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
