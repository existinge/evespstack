#!/usr/bin/env python3
"""Offline, fail-closed, zero-leak privacy and secret lint.

Extends repo-hygiene (.repo-hygiene/ config directory and --config-dir trust
boundary) and verification-gate (tools/verification-gate/gate/ and pre-push).
Requires Python standard library only: no network, no model, no account.

Exit codes:
  0  PASS: all required coverages scanned, zero blocking or unreviewed items
  1  FAIL: confirmed secret, unreviewed sensitive finding, or unreviewed binary/archive
  2  CONFIG ERROR: usage error, missing/unknown policy, or invalid allowlist
  3  INCOMPLETE SCAN: shallow clone, non-git target, or any coverage NOT SCANNED
  4  RUNTIME ERROR: unreadable file, corrupt archive, or git/scanner failure
"""

from __future__ import annotations

import argparse
import datetime
import gzip
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import subprocess
import sys
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

POLICY_SCHEMA = "privacy-lint/policy@1"
ALLOWLIST_SCHEMA = "privacy-lint/allowlist@1"
INCIDENTS_SCHEMA = "privacy-lint/incidents@1"
REPORT_SCHEMA = "privacy-lint/report@1"
RECEIPT_SCHEMA = "privacy-lint/receipt@1"

PBKDF2_MIN_ITERATIONS = 200_000
PBKDF2_DEFAULT_ITERATIONS = 600_000

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_CONFIG_ERROR = 2
EXIT_INCOMPLETE_SCAN = 3
EXIT_RUNTIME_ERROR = 4

SCANNED = "SCANNED"
NOT_SCANNED = "NOT SCANNED"

COVERAGE_KEYS = (
    "current_tree",
    "history_and_refs",
    "metadata",
    "binaries_and_archives",
)

ALL_CATEGORIES = frozenset(
    {
        "confirmed_secret",
        "personal_data",
        "internal_identifier",
        "sensitive_filename",
        "binary_or_archive",
    }
)

ALL_SCOPES = frozenset(COVERAGE_KEYS)

SKIP_WALK_DIRS = frozenset({".git", "__pycache__", ".pytest_cache"})

MAX_ARCHIVE_ENTRIES = 500
MAX_ARCHIVE_MEMBER_BYTES = 2 * 1024 * 1024
MAX_ARCHIVE_TOTAL_BYTES = 16 * 1024 * 1024
MAX_TEXT_SCAN_BYTES = 8 * 1024 * 1024

SCREENSHOT_EXTS = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tif", ".tiff", ".avif", ".heic"}
)
ARCHIVE_EXTS = frozenset(
    {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".jar", ".whl", ".zst"}
)
BINARY_EXTS = frozenset(
    {
        ".pdf",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".sqlite",
        ".sqlite3",
        ".db",
        ".glb",
        ".bin",
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".wasm",
        ".mp4",
        ".mov",
        ".mkv",
        ".mp3",
        ".wav",
        ".ogg",
        ".ttf",
        ".otf",
        ".woff",
        ".woff2",
        ".pyc",
        ".class",
    }
)

SAFE_EMAIL_DOMAINS = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "example.invalid",
        "example.test",
        "localhost",
        "localhost.localdomain",
        "users.noreply.github.com",
        "noreply.github.com",
        "openbot.local",
        "domain.com",
        "domain.tld",
        "test.invalid",
    }
)

SAFE_EMAIL_EXACT = frozenset(
    {
        "noreply@github.com",
        "noreply@anthropic.com",
        "bot@github.com",
    }
)

SAFE_USERNAMES = frozenset(
    {
        "user",
        "username",
        "example",
        "runner",
        "runneradmin",
        "ubuntu",
        "github",
        "ci",
        "someone",
        "alice",
        "bob",
        "name",
        "you",
    }
)

SAFE_WEBHOOK_HOSTS = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "example.invalid",
        "localhost",
        "127.0.0.1",
    }
)

PLACEHOLDER_TOKENS = (
    "your_",
    "replace_",
    "dummy_",
    "example_",
    "placeholder",
    "changeme",
    "redacted",
    "xxxxxx",
    "00000000-0000-0000-0000-000000000000",
    "11111111-1111-1111-1111-111111111111",
)

SENSITIVE_FILENAME_EXACT = frozenset(
    {
        ".env",
        ".env.local",
        ".env.dev",
        ".env.development",
        ".env.prod",
        ".env.production",
        ".env.staging",
        ".env.keys",
        ".netrc",
        ".pypirc",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "credentials.json",
        "secrets.json",
        "service-account.json",
    }
)

SENSITIVE_FILENAME_EXTS = frozenset(
    {".env", ".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".kdbx", ".secret", ".secrets"}
)

SAFE_ENV_FILENAMES = frozenset(
    {".env.example", ".env.sample", ".env.template", ".env.schema"}
)

SENSITIVE_PATH_HINT_RE = re.compile(
    r"(?i)(?:secret|token|apikey|api_key|passwd|password|credential|private_key|webhook|auth_key)"
)

ALLOWED_ALLOWLIST_PATH_RE = re.compile(r"^[A-Za-z0-9._/@:-]+$")
INCIDENT_ID_RE = re.compile(r"^[A-Za-z0-9._-]{3,64}$")
ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
PBKDF2_HASH_RE = re.compile(r"^pbkdf2-sha256:(\d+):([0-9a-f]{32,64}):([0-9a-f]{64})$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
LIVE_PROBE_BAD_PHRASES = (
    "signature refused",
    "invalid signature",
    "unauthorized",
    "forbidden",
    "401",
    "403",
)


@dataclass(frozen=True)
class DetectionRule:
    rule_id: str
    category: str
    severity: str
    pattern: re.Pattern[str]
    group: int = 0


RULES: tuple[DetectionRule, ...] = (
    DetectionRule(
        rule_id="webhook_openbot",
        category="confirmed_secret",
        severity="critical",
        pattern=re.compile(
            r"https?://[A-Za-z0-9.-]*openbot\.run/[^\s'\"`<>)]*webhooks?/[A-Za-z0-9._-]{8,}"
        ),
    ),
    DetectionRule(
        rule_id="webhook_cursor",
        category="confirmed_secret",
        severity="critical",
        pattern=re.compile(
            r"https?://api\d*\.cursor\.sh/automations/webhook/[A-Za-z0-9._-]{8,}"
        ),
    ),
    DetectionRule(
        rule_id="webhook_slack",
        category="confirmed_secret",
        severity="critical",
        pattern=re.compile(
            r"https?://hooks\.slack\.com/services/[A-Za-z0-9/_-]{16,}"
        ),
    ),
    DetectionRule(
        rule_id="webhook_discord",
        category="confirmed_secret",
        severity="critical",
        pattern=re.compile(
            r"https?://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9._-]{20,}"
        ),
    ),
    DetectionRule(
        rule_id="webhook_generic",
        category="confirmed_secret",
        severity="critical",
        pattern=re.compile(
            r"https?://[A-Za-z0-9.-]+(?::\d+)?/(?:[^\s'\"`<>)]*/)?webhooks?/"
            r"(?:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|"
            r"[A-Za-z0-9._-]{20,})"
        ),
    ),
    DetectionRule(
        rule_id="pem_private_key",
        category="confirmed_secret",
        severity="critical",
        pattern=re.compile(
            r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----"
        ),
    ),
    DetectionRule(
        rule_id="github_token",
        category="confirmed_secret",
        severity="critical",
        pattern=re.compile(
            r"\b(?:(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{30,})\b"
        ),
    ),
    DetectionRule(
        rule_id="aws_access_key",
        category="confirmed_secret",
        severity="critical",
        pattern=re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ),
    DetectionRule(
        rule_id="provider_api_key",
        category="confirmed_secret",
        severity="critical",
        pattern=re.compile(
            r"\b(?:(?:sk_live|rk_live)_[A-Za-z0-9]{16,}|"
            r"sk-(?:proj-|ant-|or-v1-)[A-Za-z0-9_-]{16,}|"
            r"AIza[0-9A-Za-z_-]{35}|"
            r"xox[baprs]-[0-9A-Za-z-]{16,})\b"
        ),
    ),
    DetectionRule(
        rule_id="bearer_token",
        category="confirmed_secret",
        severity="critical",
        pattern=re.compile(
            r"\bBearer\s+([A-Za-z0-9._~+/-]{24,}={0,2})\b"
        ),
        group=1,
    ),
    DetectionRule(
        rule_id="credential_url",
        category="confirmed_secret",
        severity="critical",
        pattern=re.compile(
            r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp|https?)://"
            r"[^/\s:@'\"`<>]{2,}:[^/\s@'\"`<>]{8,}@[A-Za-z0-9.-]+(?::\d+)?(?:/[^\s'\"`<>]*)?"
        ),
    ),
    DetectionRule(
        rule_id="secret_assignment",
        category="confirmed_secret",
        severity="critical",
        pattern=re.compile(
            r"(?i)\b(?:api[_-]?key|api[_-]?secret|access[_-]?token|auth[_-]?token|"
            r"client[_-]?secret|signing[_-]?key|webhook[_-]?secret|private[_-]?key|"
            r"secret[_-]?key|db[_-]?password|database[_-]?password)\b"
            r"\s*[:=]\s*(['\"]?)([A-Za-z0-9+/=._-]{16,})['\"]?"
        ),
        group=2,
    ),
    DetectionRule(
        rule_id="secret_assignment",
        category="confirmed_secret",
        severity="critical",
        pattern=re.compile(
            r"(?i)\b(?:api[_-]?key|api[_-]?secret|access[_-]?token|auth[_-]?token|"
            r"client[_-]?secret|signing[_-]?key|webhook[_-]?secret|private[_-]?key|"
            r"secret[_-]?key|db[_-]?password|database[_-]?password)\b"
            r"\s*[:=][^\n;,]{0,240}?(?:\|\||\?\?|\bor\b)\s*['\"]([A-Za-z0-9+/=._-]{16,})['\"]"
        ),
        group=1,
    ),
    DetectionRule(
        rule_id="personal_email",
        category="personal_data",
        severity="high",
        pattern=re.compile(
            r"(?<![A-Za-z0-9._%+-/])([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})(?!\w)"
        ),
        group=1,
    ),
    DetectionRule(
        rule_id="phone_number",
        category="personal_data",
        severity="high",
        pattern=re.compile(
            r"(?<![A-Za-z0-9.-])(?:\+1[-.\s]|\(\d{3}\)[-.\s]|\+4[48][-.\s])"
            r"(?:\(?\d{3}\)?[-.\s]?)?\d{3}[-.\s]\d{4}(?![A-Za-z0-9.-])"
        ),
    ),
    DetectionRule(
        rule_id="ssn_us",
        category="personal_data",
        severity="high",
        pattern=re.compile(
            r"(?<![A-Za-z0-9-])(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}(?![A-Za-z0-9-])"
        ),
    ),
    DetectionRule(
        rule_id="agent_id",
        category="internal_identifier",
        severity="high",
        pattern=re.compile(
            r"\bagent-[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
        ),
    ),
    DetectionRule(
        rule_id="local_user_path_win",
        category="internal_identifier",
        severity="high",
        pattern=re.compile(
            r"\b[A-Za-z]:\\Users\\([A-Za-z0-9._-]{2,})(?:\\[^\s'\"`<>|)]*)?"
        ),
    ),
    DetectionRule(
        rule_id="local_user_path_posix",
        category="internal_identifier",
        severity="high",
        pattern=re.compile(
            r"(?<![A-Za-z0-9._-])(?:/Users/|/home/)([A-Za-z0-9._-]{2,})(?:/[^\s'\"`<>|)]*)?"
        ),
    ),
    DetectionRule(
        rule_id="private_ipv4",
        category="internal_identifier",
        severity="high",
        pattern=re.compile(
            r"(?<![A-Za-z0-9._-])(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
            r"192\.168\.\d{1,3}\.\d{1,3}|"
            r"172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}|"
            r"100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3})(?![A-Za-z0-9._-])"
        ),
    ),
)


class PrivacyLintConfigError(Exception):
    pass


class PrivacyLintRuntimeError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def keyed_hmac(key_bytes: bytes, namespace: str, value: str) -> str:
    payload = f"{namespace}\0{value}".encode("utf-8", errors="surrogateescape")
    digest = hmac.new(key_bytes, payload, hashlib.sha256).hexdigest()
    return f"hmac-sha256:{digest}"


def sha256_bytes(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def make_salted_match_hash(
    category: str,
    scope: str,
    location: str,
    matched_value: str,
    iterations: int = PBKDF2_DEFAULT_ITERATIONS,
    salt_hex: str | None = None,
) -> str:
    if iterations < PBKDF2_MIN_ITERATIONS:
        raise PrivacyLintConfigError("pbkdf2_iterations_too_low")
    if salt_hex is None:
        salt = secrets.token_bytes(16)
    else:
        if len(salt_hex) < 32 or len(salt_hex) > 64 or not re.fullmatch(r"[0-9a-f]+", salt_hex):
            raise PrivacyLintConfigError("invalid_pbkdf2_salt")
        salt = bytes.fromhex(salt_hex)
    payload = f"{category}\0{scope}\0{location}\0{matched_value}".encode("utf-8", errors="surrogateescape")
    digest = hashlib.pbkdf2_hmac("sha256", payload, salt, iterations).hex()
    return f"pbkdf2-sha256:{iterations}:{salt.hex()}:{digest}"


def is_valid_pbkdf2_hash(match_hash: str) -> bool:
    m = PBKDF2_HASH_RE.match(match_hash)
    if not m:
        return False
    iterations = int(m.group(1))
    return iterations >= PBKDF2_MIN_ITERATIONS


def verify_salted_match_hash(
    match_hash: str,
    category: str,
    scope: str,
    location: str,
    matched_value: str,
) -> bool:
    m = PBKDF2_HASH_RE.match(match_hash)
    if not m:
        return False
    iterations = int(m.group(1))
    if iterations < PBKDF2_MIN_ITERATIONS:
        return False
    salt = bytes.fromhex(m.group(2))
    expected_hex = m.group(3)
    payload = f"{category}\0{scope}\0{location}\0{matched_value}".encode("utf-8", errors="surrogateescape")
    computed = hashlib.pbkdf2_hmac("sha256", payload, salt, iterations).hex()
    return hmac.compare_digest(computed, expected_hex)


def load_key(key_file: str | None) -> tuple[bytes, str]:
    if key_file:
        path = Path(key_file)
        try:
            raw = path.read_bytes().strip()
        except OSError as exc:
            raise PrivacyLintConfigError("unreadable_key_file") from exc
        if len(raw) < 16:
            raise PrivacyLintConfigError("key_too_short")
        return raw, "key_file"
    env_key = os.environ.get("PRIVACY_LINT_KEY", "").strip()
    if env_key:
        raw = env_key.encode("utf-8")
        if len(raw) < 16:
            raise PrivacyLintConfigError("key_too_short")
        return raw, "env"
    return secrets.token_bytes(32), "ephemeral"


def is_placeholder_value(val: str) -> bool:
    low = val.lower()
    if any(tok in low for tok in PLACEHOLDER_TOKENS):
        return True
    if "<" in val or ">" in val or "${" in val or "{{" in val:
        return True
    stripped = re.sub(r"[^A-Za-z0-9]", "", val)
    if len(set(stripped.lower())) <= 2 and len(stripped) >= 6:
        return True
    return False


def looks_like_high_entropy_secret(val: str) -> bool:
    if is_placeholder_value(val):
        return False
    if val.startswith(("/", "./", "../", "http://", "https://")):
        return False
    if "_" in val and val.lower() == val and not any(ch.isdigit() for ch in val):
        return False
    if "." in val and val.lower() == val and not any(ch.isdigit() for ch in val):
        return False
    classes = sum(
        (
            any(c.islower() for c in val),
            any(c.isupper() for c in val),
            any(c.isdigit() for c in val),
            any(c in "+/=_-" for c in val),
        )
    )
    return classes >= 2 and len(set(val)) >= 6


def is_valid_ipv4(val: str) -> bool:
    parts = val.split(".")
    if len(parts) != 4:
        return False
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return False
    return all(0 <= n <= 255 for n in nums)


def extract_host(url: str) -> str:
    without_scheme = url.split("://", 1)[1]
    host_port = without_scheme.split("/", 1)[0]
    if "@" in host_port:
        host_port = host_port.rsplit("@", 1)[1]
    return host_port.split(":", 1)[0].lower()


def is_code_property_reference(val: str) -> bool:
    if "." not in val or val.startswith("eyJ"):
        return False
    if any(ch in "+/=-" for ch in val):
        return False
    parts = val.split(".")
    if len(parts) < 2 or any(not p or len(p) > 32 for p in parts):
        return False
    for part in parts:
        if re.fullmatch(r"[a-z_][a-z_]*", part):
            continue
        if re.fullmatch(r"[A-Z_][A-Z_]*", part):
            continue
        if re.fullmatch(r"[A-Z][A-Z0-9]*_[A-Z0-9_]+", part):
            continue
        if re.fullmatch(r"[a-z]+(?:[A-Z][a-z]+){1,3}|[A-Z][a-z]+(?:[A-Z][a-z]+){0,3}", part):
            continue
        return False
    return True


def filter_match(rule: DetectionRule, match: re.Match[str], val: str) -> bool:
    if rule.rule_id in ("webhook_openbot", "webhook_cursor", "webhook_slack", "webhook_discord"):
        return not is_placeholder_value(val)
    if rule.rule_id == "webhook_generic":
        if is_placeholder_value(val):
            return False
        host = extract_host(val)
        return host not in SAFE_WEBHOOK_HOSTS
    if rule.rule_id == "credential_url":
        if is_placeholder_value(val):
            return False
        userinfo = val.split("://", 1)[1].split("@", 1)[0]
        password = userinfo.split(":", 1)[1] if ":" in userinfo else ""
        if re.fullmatch(r"\$[A-Za-z_][A-Za-z0-9_]*", password):
            return False
        host = extract_host(val)
        if host in SAFE_WEBHOOK_HOSTS:
            return False
        return True
    if rule.rule_id == "bearer_token":
        return looks_like_high_entropy_secret(val)
    if rule.rule_id == "secret_assignment":
        if rule.group == 2 and match.group(1) == "" and is_code_property_reference(val):
            return False
        return looks_like_high_entropy_secret(val)
    if rule.rule_id == "personal_email":
        low = val.lower()
        if low in SAFE_EMAIL_EXACT:
            return False
        if low.startswith("git@") and match.string[match.end() : match.end() + 1] == ":":
            return False
        local_part, domain = low.rsplit("@", 1)
        before = match.string[: match.start()]
        if before.endswith("$"):
            return False
        if local_part in ("n", "r", "t") and before.endswith("\\"):
            trailing_backslashes = len(before) - len(before.rstrip("\\"))
            if trailing_backslashes % 2 == 1:
                return False
        last_token_start = max(before.rfind(" "), before.rfind("\t"), before.rfind('"'), before.rfind("'")) + 1
        if "://" in before[last_token_start:]:
            return False
        if domain in SAFE_EMAIL_DOMAINS:
            return False
        if domain.endswith(
            (
                ".example",
                ".example.com",
                ".example.org",
                ".example.net",
                ".invalid",
                ".localhost",
                ".local",
                ".test",
            )
        ):
            return False
        return True
    if rule.rule_id == "agent_id":
        return not is_placeholder_value(val)
    if rule.rule_id in ("local_user_path_win", "local_user_path_posix"):
        username = match.group(1).lower()
        return username not in SAFE_USERNAMES and not is_placeholder_value(val)
    if rule.rule_id == "private_ipv4":
        return is_valid_ipv4(val)
    if rule.rule_id in ("github_token", "aws_access_key", "provider_api_key"):
        return not is_placeholder_value(val)
    return True


def detect_text_matches(text: str) -> list[tuple[DetectionRule, str]]:
    found: list[tuple[DetectionRule, str]] = []
    seen: set[tuple[str, str]] = set()
    for rule in RULES:
        for match in rule.pattern.finditer(text):
            val = match.group(rule.group)
            if not filter_match(rule, match, val):
                continue
            dedup = (rule.rule_id, val)
            if dedup in seen:
                continue
            seen.add(dedup)
            found.append((rule, val))
    return found


def is_sensitive_filename(name: str) -> bool:
    low = name.lower()
    if low in SAFE_ENV_FILENAMES:
        return False
    if low in SENSITIVE_FILENAME_EXACT:
        return True
    if low.startswith(".env.") and low not in SAFE_ENV_FILENAMES:
        return True
    suffix = Path(low).suffix
    if suffix in SENSITIVE_FILENAME_EXTS:
        return True
    return False


def sanitize_path(
    rel_path: str,
    key_bytes: bytes,
    force_redact_basename: bool = False,
) -> str:
    norm = rel_path.replace("\\", "/").strip("/")
    if not norm:
        return "<root>"
    parts = norm.split("/")
    out: list[str] = []
    last_idx = len(parts) - 1
    for idx, part in enumerate(parts):
        must_redact = (
            (force_redact_basename and idx == last_idx)
            or is_sensitive_filename(part)
            or bool(SENSITIVE_PATH_HINT_RE.search(part))
            or bool(detect_text_matches(part))
        )
        if must_redact:
            fp = keyed_hmac(key_bytes, "path_segment", part).split(":", 1)[1][:12]
            tag = "redacted-unreadable" if (force_redact_basename and idx == last_idx) else "redacted-path"
            out.append(f"<{tag}:{fp}>")
        else:
            out.append(part)
    return "/".join(out)


def sanitize_ref_name(ref_name: str, key_bytes: bytes) -> str:
    if detect_text_matches(ref_name) or SENSITIVE_PATH_HINT_RE.search(ref_name):
        fp = keyed_hmac(key_bytes, "ref_name", ref_name).split(":", 1)[1][:12]
        return f"<redacted-ref:{fp}>"
    return ref_name


def classify_binary_or_archive(rel_path: str, data: bytes) -> str | None:
    low = rel_path.lower()
    suffix = Path(low).suffix
    if suffix in SCREENSHOT_EXTS:
        return "screenshot"
    if low.endswith((".tar.gz", ".tar.bz2", ".tar.xz")) or suffix in ARCHIVE_EXTS:
        return "archive"
    if suffix in BINARY_EXTS:
        return "binary"
    head = data[:8192]
    if b"\x00" in head:
        return "binary"
    try:
        head.decode("utf-8")
    except UnicodeDecodeError:
        return "binary"
    return None


def load_policy(
    policy_name: str,
    config_root: Path,
    explicit_policy_file: str | None,
) -> tuple[dict[str, Any], Path]:
    policy_path = (
        Path(explicit_policy_file).resolve()
        if explicit_policy_file
        else (config_root / ".repo-hygiene" / "privacy-policy.json").resolve()
    )
    if not policy_path.is_file():
        raise PrivacyLintConfigError("missing_policy_file")
    try:
        raw = json.loads(policy_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PrivacyLintConfigError("invalid_policy_json") from exc
    if not isinstance(raw, dict) or raw.get("schema") != POLICY_SCHEMA:
        raise PrivacyLintConfigError("invalid_policy_schema")
    policies = raw.get("policies")
    if not isinstance(policies, dict) or policy_name not in policies:
        raise PrivacyLintConfigError("unknown_policy")
    pol = policies[policy_name]
    if not isinstance(pol, dict):
        raise PrivacyLintConfigError("invalid_policy_entry")
    for field in ("block_categories", "warn_categories", "review_categories", "required_coverages"):
        vals = pol.get(field)
        if not isinstance(vals, list) or not all(isinstance(v, str) for v in vals):
            raise PrivacyLintConfigError("invalid_policy_fields")
    if not set(pol["required_coverages"]).issubset(ALL_SCOPES):
        raise PrivacyLintConfigError("invalid_required_coverages")
    forbidden = pol.get("allowlist_forbidden_categories", ["confirmed_secret"])
    if not isinstance(forbidden, list) or "confirmed_secret" not in forbidden:
        raise PrivacyLintConfigError("confirmed_secret_must_remain_unallowlistable")
    return pol, policy_path


def validate_allowlist_entry(
    entry: Any,
    forbidden_categories: set[str],
    key_mode: str = "ephemeral",
) -> dict[str, str]:
    if not isinstance(entry, dict):
        raise PrivacyLintConfigError("allowlist_entry_not_object")
    required = ("category", "scope", "location", "match_hash", "reason", "reviewer")
    for key in required:
        val = entry.get(key)
        if not isinstance(val, str) or not val.strip():
            raise PrivacyLintConfigError(f"allowlist_missing_{key}")
    category = entry["category"].strip()
    scope = entry["scope"].strip()
    location = entry["location"].strip()
    match_hash = entry["match_hash"].strip()
    reason = entry["reason"].strip()
    reviewer = entry["reviewer"].strip()

    if category not in ALL_CATEGORIES:
        raise PrivacyLintConfigError("allowlist_invalid_category")
    if category in forbidden_categories:
        raise PrivacyLintConfigError("allowlist_forbidden_category")
    if scope not in ALL_SCOPES:
        raise PrivacyLintConfigError("allowlist_invalid_scope")
    if len(reason) < 8:
        raise PrivacyLintConfigError("allowlist_reason_too_short")
    if len(reviewer) < 2:
        raise PrivacyLintConfigError("allowlist_reviewer_too_short")
    if any(ch in location for ch in ("*", "?", "[", "]", "{", "}", "\\")):
        raise PrivacyLintConfigError("allowlist_wildcard_forbidden")
    if location.endswith("/") or location in (".", "..") or "/../" in location or location.startswith("../"):
        raise PrivacyLintConfigError("allowlist_folder_or_traversal_forbidden")
    if not ALLOWED_ALLOWLIST_PATH_RE.match(location):
        raise PrivacyLintConfigError("allowlist_invalid_location")
    if scope == "binaries_and_archives":
        if not (match_hash.startswith("sha256:") and HEX64_RE.match(match_hash.split(":", 1)[1])):
            raise PrivacyLintConfigError("allowlist_invalid_binary_hash")
    else:
        if is_valid_pbkdf2_hash(match_hash):
            pass
        elif match_hash.startswith("hmac-sha256:") and HEX64_RE.match(match_hash.split(":", 1)[1]):
            if key_mode == "ephemeral":
                raise PrivacyLintConfigError("allowlist_hmac_requires_explicit_key")
        else:
            raise PrivacyLintConfigError("allowlist_invalid_match_hash")
    return {
        "category": category,
        "scope": scope,
        "location": location,
        "match_hash": match_hash,
        "reason": reason,
        "reviewer": reviewer,
    }


def load_allowlist(
    config_root: Path,
    explicit_allowlist_file: str | None,
    forbidden_categories: set[str],
    key_mode: str = "ephemeral",
) -> tuple[list[dict[str, str]], Path | None]:
    if explicit_allowlist_file:
        path = Path(explicit_allowlist_file).resolve()
        if not path.is_file():
            raise PrivacyLintConfigError("missing_allowlist_file")
    else:
        path = (config_root / ".repo-hygiene" / "privacy-allowlist.json").resolve()
        if not path.is_file():
            return [], None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PrivacyLintConfigError("invalid_allowlist_json") from exc
    if not isinstance(raw, dict) or raw.get("schema") != ALLOWLIST_SCHEMA:
        raise PrivacyLintConfigError("invalid_allowlist_schema")
    entries = raw.get("entries")
    if not isinstance(entries, list):
        raise PrivacyLintConfigError("invalid_allowlist_entries")
    validated = [validate_allowlist_entry(e, forbidden_categories, key_mode=key_mode) for e in entries]
    return validated, path


def validate_incident_entry(entry: Any) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise PrivacyLintConfigError("incident_entry_not_object")
    required = ("incident_id", "state", "category", "scope", "commit", "location", "match_hash", "reason", "recorded_by")
    for key in required:
        val = entry.get(key)
        if not isinstance(val, str) or not val.strip():
            raise PrivacyLintConfigError(f"incident_missing_{key}")
    incident_id = entry["incident_id"].strip()
    state = entry["state"].strip()
    category = entry["category"].strip()
    scope = entry["scope"].strip()
    commit = entry["commit"].strip().lower()
    location = entry["location"].strip()
    match_hash = entry["match_hash"].strip()
    reason = entry["reason"].strip()
    recorded_by = entry["recorded_by"].strip()

    if not INCIDENT_ID_RE.match(incident_id):
        raise PrivacyLintConfigError("incident_invalid_id")
    if state not in ("open", "revoked"):
        raise PrivacyLintConfigError("incident_invalid_state")
    if category not in ALL_CATEGORIES:
        raise PrivacyLintConfigError("incident_invalid_category")
    if scope not in ("history_and_refs", "metadata"):
        raise PrivacyLintConfigError("incident_history_scope_only")
    if not SHA40_RE.match(commit):
        raise PrivacyLintConfigError("incident_invalid_commit")
    if any(ch in location for ch in ("*", "?", "[", "]", "{", "}", "\\")):
        raise PrivacyLintConfigError("incident_wildcard_forbidden")
    if location.endswith("/") or location in (".", "..") or "/../" in location or location.startswith("../"):
        raise PrivacyLintConfigError("incident_folder_or_traversal_forbidden")
    if not location.startswith(f"commit:{commit[:12]}:") or not ALLOWED_ALLOWLIST_PATH_RE.match(location):
        raise PrivacyLintConfigError("incident_invalid_location")
    if not is_valid_pbkdf2_hash(match_hash):
        raise PrivacyLintConfigError("incident_invalid_match_hash")
    if len(reason) < 8:
        raise PrivacyLintConfigError("incident_reason_too_short")
    if len(recorded_by) < 2:
        raise PrivacyLintConfigError("incident_recorded_by_too_short")

    revocation_proof: dict[str, str] | None = None
    if state == "revoked":
        proof = entry.get("revocation_proof")
        if not isinstance(proof, dict):
            raise PrivacyLintConfigError("incident_missing_revocation_proof")
        proof_fields = ("issuer", "issuer_state", "probe_result", "verified_at", "verified_by", "evidence_ref")
        cleaned_proof: dict[str, str] = {}
        for pkey in proof_fields:
            pval = proof.get(pkey)
            if not isinstance(pval, str) or not pval.strip():
                raise PrivacyLintConfigError(f"incident_revocation_proof_missing_{pkey}")
            cleaned_proof[pkey] = pval.strip()
        if len(cleaned_proof["issuer"]) < 2 or len(cleaned_proof["issuer_state"]) < 4:
            raise PrivacyLintConfigError("incident_revocation_proof_incomplete")
        if len(cleaned_proof["probe_result"]) < 4 or len(cleaned_proof["evidence_ref"]) < 4:
            raise PrivacyLintConfigError("incident_revocation_proof_incomplete")
        if len(cleaned_proof["verified_by"]) < 2 or not ISO_UTC_RE.match(cleaned_proof["verified_at"]):
            raise PrivacyLintConfigError("incident_revocation_proof_invalid_timestamp")
        probe_low = cleaned_proof["probe_result"].lower()
        if any(bad in probe_low for bad in LIVE_PROBE_BAD_PHRASES):
            raise PrivacyLintConfigError("incident_revocation_proof_still_live")
        revocation_proof = cleaned_proof

    return {
        "incident_id": incident_id,
        "state": state,
        "category": category,
        "scope": scope,
        "commit": commit,
        "location": location,
        "match_hash": match_hash,
        "reason": reason,
        "recorded_by": recorded_by,
        "revocation_proof": revocation_proof,
    }


def load_incidents(
    config_root: Path,
    explicit_incidents_file: str | None,
) -> tuple[list[dict[str, Any]], Path | None]:
    if explicit_incidents_file:
        path = Path(explicit_incidents_file).resolve()
        if not path.is_file():
            raise PrivacyLintConfigError("missing_incidents_file")
    else:
        path = (config_root / ".repo-hygiene" / "privacy-incidents.json").resolve()
        if not path.is_file():
            return [], None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PrivacyLintConfigError("invalid_incidents_json") from exc
    if not isinstance(raw, dict) or raw.get("schema") != INCIDENTS_SCHEMA:
        raise PrivacyLintConfigError("invalid_incidents_schema")
    entries = raw.get("entries")
    if not isinstance(entries, list):
        raise PrivacyLintConfigError("invalid_incidents_entries")
    return [validate_incident_entry(e) for e in entries], path


def run_git_bytes(repo: Path, *args: str, input_bytes: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
            "-C",
            str(repo),
            *args,
        ],
        input=input_bytes,
        capture_output=True,
        check=False,
    )


def resolve_base_ref(repo: Path, base_ref: str) -> tuple[str, set[str]]:
    res = run_git_bytes(repo, "rev-parse", "--verify", f"{base_ref}^{{commit}}")
    if res.returncode != 0:
        raise PrivacyLintConfigError("invalid_base_ref")
    base_sha = res.stdout.decode("ascii", errors="ignore").strip().lower()
    if not SHA40_RE.match(base_sha):
        raise PrivacyLintConfigError("invalid_base_ref")
    pr_list = run_git_bytes(repo, "rev-list", f"{base_sha}..HEAD")
    if pr_list.returncode != 0:
        raise PrivacyLintConfigError("base_ref_rev_list_failed")
    pr_commits = {
        line.decode("ascii", errors="ignore").strip().lower()
        for line in pr_list.stdout.splitlines()
        if SHA40_RE.match(line.decode("ascii", errors="ignore").strip().lower())
    }
    return base_sha, pr_commits


def git_repo_state(repo: Path) -> tuple[bool, bool, str | None, str | None]:
    inside = run_git_bytes(repo, "rev-parse", "--is-inside-work-tree")
    if inside.returncode != 0 or inside.stdout.strip() != b"true":
        return False, False, None, None
    shallow = run_git_bytes(repo, "rev-parse", "--is-shallow-repository")
    is_shallow = shallow.returncode != 0 or shallow.stdout.strip() == b"true"
    head = run_git_bytes(repo, "rev-parse", "--verify", "HEAD^{commit}")
    head_sha = head.stdout.decode("ascii", errors="ignore").strip() if head.returncode == 0 else None
    tree_sha: str | None = None
    if head_sha and SHA40_RE.match(head_sha):
        ls = run_git_bytes(repo, "ls-tree", "-r", "--full-tree", head_sha)
        if ls.returncode == 0:
            tree_sha = hashlib.sha256(ls.stdout).hexdigest()
    return True, is_shallow, head_sha, tree_sha


class Scanner:
    def __init__(
        self,
        root: Path,
        policy: dict[str, Any],
        allowlist: list[dict[str, str]],
        key_bytes: bytes,
        incidents: list[dict[str, Any]] | None = None,
        base_sha: str | None = None,
        pr_commits: set[str] | None = None,
    ) -> None:
        self.root = root
        self.policy = policy
        self.allowlist = allowlist
        self.incidents = incidents or []
        self.base_sha = base_sha
        self.pr_commits = pr_commits or set()
        self.key_bytes = key_bytes
        self.findings: list[dict[str, Any]] = []
        self.new_findings: list[dict[str, Any]] = []
        self.known_incidents: list[dict[str, Any]] = []
        self.review_list: list[dict[str, Any]] = []
        self.errors: list[dict[str, str]] = []
        self._seen_findings: set[tuple[str, str, str, str]] = set()
        self._seen_reviews: set[tuple[str, str, str]] = set()
        self.coverage: dict[str, dict[str, Any]] = {
            key: {"status": NOT_SCANNED, "reason": "not_run", "items_scanned": 0}
            for key in COVERAGE_KEYS
        }

    def _is_allowlisted(
        self,
        category: str,
        scope: str,
        location: str,
        match_hash: str,
        matched_value: str | None = None,
    ) -> bool:
        for entry in self.allowlist:
            if (
                entry["category"] != category
                or entry["scope"] != scope
                or entry["location"] != location
            ):
                continue
            if scope == "binaries_and_archives":
                if hmac.compare_digest(entry["match_hash"], match_hash):
                    return True
                continue
            if entry["match_hash"].startswith("pbkdf2-sha256:"):
                if matched_value is not None and verify_salted_match_hash(
                    entry["match_hash"],
                    category,
                    scope,
                    location,
                    matched_value,
                ):
                    return True
                continue
            if hmac.compare_digest(entry["match_hash"], match_hash):
                return True
        return False

    def _match_incident(
        self,
        category: str,
        scope: str,
        location: str,
        matched_value: str,
        commit_sha: str | None,
    ) -> dict[str, Any] | None:
        if commit_sha is None or scope not in ("history_and_refs", "metadata"):
            return None
        if commit_sha in self.pr_commits:
            return None
        for entry in self.incidents:
            if (
                entry["category"] == category
                and entry["scope"] == scope
                and entry["commit"] == commit_sha
                and entry["location"] == location
                and verify_salted_match_hash(
                    entry["match_hash"],
                    category,
                    scope,
                    location,
                    matched_value,
                )
            ):
                return entry
        return None

    def _status_for_finding(
        self,
        category: str,
        scope: str,
        location: str,
        fingerprint: str,
        matched_value: str,
    ) -> str:
        forbidden = set(self.policy.get("allowlist_forbidden_categories", ["confirmed_secret"]))
        if category not in forbidden and self._is_allowlisted(
            category, scope, location, fingerprint, matched_value=matched_value
        ):
            return "allowlisted"
        if category in set(self.policy["block_categories"]):
            return "blocked" if category == "confirmed_secret" else "unreviewed"
        if category in set(self.policy["warn_categories"]):
            return "reported"
        return "unreviewed"

    def _origin_for_finding(self, scope: str, commit_sha: str | None) -> str:
        if commit_sha is None:
            return "current_tree" if scope == "current_tree" else "new_in_pr"
        if self.base_sha is not None and commit_sha in self.pr_commits:
            return "new_in_pr"
        return "preexisting_history"

    def add_finding(
        self,
        rule_id: str,
        category: str,
        severity: str,
        scope: str,
        location: str,
        matched_value: str,
        commit_sha: str | None = None,
    ) -> None:
        fingerprint = keyed_hmac(self.key_bytes, category, matched_value)
        dedup = (category, scope, location, fingerprint)
        if dedup in self._seen_findings:
            return
        self._seen_findings.add(dedup)
        origin = self._origin_for_finding(scope, commit_sha)
        incident = self._match_incident(category, scope, location, matched_value, commit_sha)
        if incident is not None:
            state = incident["state"]
            status = "revoked_incident" if state == "revoked" else "open_incident"
            record = {
                "category": category,
                "rule_id": rule_id,
                "scope": scope,
                "location": location,
                "severity": severity,
                "keyed_fingerprint": fingerprint,
                "status": status,
                "origin": origin,
                "incident_id": incident["incident_id"],
                "incident_state": state,
            }
            self.known_incidents.append(record)
            self.findings.append(record)
            return

        status = self._status_for_finding(category, scope, location, fingerprint, matched_value)
        record = {
            "category": category,
            "rule_id": rule_id,
            "scope": scope,
            "location": location,
            "severity": severity,
            "keyed_fingerprint": fingerprint,
            "status": status,
            "origin": origin,
        }
        self.new_findings.append(record)
        self.findings.append(record)

    def add_review_item(
        self,
        kind: str,
        location: str,
        data: bytes,
        origin_scope: str,
    ) -> None:
        file_hash = sha256_bytes(data)
        fingerprint = keyed_hmac(self.key_bytes, "binary_or_archive", file_hash)
        dedup = (kind, location, file_hash)
        if dedup in self._seen_reviews:
            return
        self._seen_reviews.add(dedup)
        allowlisted = self._is_allowlisted(
            "binary_or_archive",
            "binaries_and_archives",
            location,
            file_hash,
        )
        status = "allowlisted" if allowlisted else "unreviewed"
        self.review_list.append(
            {
                "category": "binary_or_archive",
                "kind": kind,
                "scope": "binaries_and_archives",
                "origin_scope": origin_scope,
                "location": location,
                "severity": "review",
                "file_sha256": file_hash,
                "keyed_fingerprint": fingerprint,
                "size_bytes": len(data),
                "status": status,
            }
        )

    def add_error(self, code: str, location: str, scope: str) -> None:
        self.errors.append({"code": code, "location": location, "scope": scope})

    def scan_text_blob(
        self,
        text: str,
        scope: str,
        base_location: str,
        commit_sha: str | None = None,
    ) -> None:
        for line_no, line in enumerate(text.splitlines(), start=1):
            for rule, val in detect_text_matches(line):
                self.add_finding(
                    rule_id=rule.rule_id,
                    category=rule.category,
                    severity=rule.severity,
                    scope=scope,
                    location=f"{base_location}:{line_no}",
                    matched_value=val,
                    commit_sha=commit_sha,
                )

    def scan_filename(
        self,
        rel_path: str,
        prefix: str = "",
        commit_sha: str | None = None,
    ) -> str:
        safe_path = sanitize_path(rel_path, self.key_bytes)
        loc = f"{prefix}{safe_path}" if prefix else safe_path
        norm = rel_path.replace("\\", "/").strip("/")
        basename = norm.rsplit("/", 1)[-1] if norm else ""
        if is_sensitive_filename(basename):
            self.add_finding(
                rule_id="sensitive_filename",
                category="sensitive_filename",
                severity="high",
                scope="metadata",
                location=f"path:{loc}",
                matched_value=norm,
                commit_sha=commit_sha,
            )
        for rule, val in detect_text_matches(norm):
            self.add_finding(
                rule_id=rule.rule_id,
                category=rule.category,
                severity=rule.severity,
                scope="metadata",
                location=f"path:{loc}",
                matched_value=val,
                commit_sha=commit_sha,
            )
        return safe_path

    def _scan_archive_bytes(self, rel_path: str, safe_path: str, data: bytes, origin_scope: str) -> None:
        low = rel_path.lower()
        total_read = 0
        try:
            if low.endswith((".zip", ".jar", ".whl")):
                with zipfile.ZipFile(io.BytesIO(data)) as zf:
                    infos = zf.infolist()
                    if len(infos) > MAX_ARCHIVE_ENTRIES:
                        self.add_error("E_ARCHIVE_LIMIT", safe_path, "binaries_and_archives")
                        return
                    for info in infos:
                        if info.is_dir():
                            continue
                        member_safe = self.scan_filename(info.filename, prefix=f"{safe_path}!")
                        if info.file_size > MAX_ARCHIVE_MEMBER_BYTES:
                            self.add_error(
                                "E_ARCHIVE_MEMBER_TOO_LARGE",
                                f"{safe_path}!{member_safe}",
                                "binaries_and_archives",
                            )
                            continue
                        raw = zf.read(info)
                        total_read += len(raw)
                        if total_read > MAX_ARCHIVE_TOTAL_BYTES:
                            self.add_error("E_ARCHIVE_SIZE_LIMIT", safe_path, "binaries_and_archives")
                            return
                        if classify_binary_or_archive(info.filename, raw) is None:
                            self.scan_text_blob(
                                raw.decode("utf-8", errors="replace"),
                                scope="binaries_and_archives",
                                base_location=f"{safe_path}!{member_safe}",
                            )
                return
            if low.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz")):
                with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
                    members = tf.getmembers()
                    if len(members) > MAX_ARCHIVE_ENTRIES:
                        self.add_error("E_ARCHIVE_LIMIT", safe_path, "binaries_and_archives")
                        return
                    for member in members:
                        if not member.isfile():
                            continue
                        member_safe = self.scan_filename(member.name, prefix=f"{safe_path}!")
                        if member.size > MAX_ARCHIVE_MEMBER_BYTES:
                            self.add_error(
                                "E_ARCHIVE_MEMBER_TOO_LARGE",
                                f"{safe_path}!{member_safe}",
                                "binaries_and_archives",
                            )
                            continue
                        fh = tf.extractfile(member)
                        if fh is None:
                            continue
                        raw = fh.read(MAX_ARCHIVE_MEMBER_BYTES + 1)
                        total_read += len(raw)
                        if len(raw) > MAX_ARCHIVE_MEMBER_BYTES or total_read > MAX_ARCHIVE_TOTAL_BYTES:
                            self.add_error("E_ARCHIVE_SIZE_LIMIT", safe_path, "binaries_and_archives")
                            return
                        if classify_binary_or_archive(member.name, raw) is None:
                            self.scan_text_blob(
                                raw.decode("utf-8", errors="replace"),
                                scope="binaries_and_archives",
                                base_location=f"{safe_path}!{member_safe}",
                            )
                return
            if low.endswith(".gz"):
                raw = gzip.decompress(data)
                if len(raw) > MAX_ARCHIVE_TOTAL_BYTES:
                    self.add_error("E_ARCHIVE_SIZE_LIMIT", safe_path, "binaries_and_archives")
                    return
                inner = rel_path[:-3]
                if classify_binary_or_archive(inner, raw) is None:
                    self.scan_text_blob(
                        raw.decode("utf-8", errors="replace"),
                        scope="binaries_and_archives",
                        base_location=f"{safe_path}!gunzip",
                    )
        except (zipfile.BadZipFile, tarfile.TarError, gzip.BadGzipFile, OSError, EOFError, ValueError):
            self.add_error("E_ARCHIVE_UNREADABLE", safe_path, "binaries_and_archives")

    def scan_blob_content(
        self,
        rel_path: str,
        data: bytes,
        scope: str,
        location_prefix: str = "",
        commit_sha: str | None = None,
    ) -> None:
        safe_path = self.scan_filename(rel_path, prefix=location_prefix, commit_sha=commit_sha)
        full_loc = f"{location_prefix}{safe_path}" if location_prefix else safe_path
        kind = classify_binary_or_archive(rel_path, data)
        if kind is not None:
            self.add_review_item(kind=kind, location=full_loc, data=data, origin_scope=scope)
            self.coverage["binaries_and_archives"]["items_scanned"] += 1
            if kind == "archive":
                self._scan_archive_bytes(rel_path, full_loc, data, origin_scope=scope)
            return
        if len(data) > MAX_TEXT_SCAN_BYTES:
            self.add_error("E_TEXT_FILE_TOO_LARGE", full_loc, scope)
            return
        text = data.decode("utf-8", errors="replace")
        self.scan_text_blob(text, scope=scope, base_location=full_loc, commit_sha=commit_sha)

    def scan_current_tree(self, is_git: bool) -> None:
        paths: list[tuple[str, Path]] = []
        if is_git:
            res = run_git_bytes(
                self.root,
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
            )
            if res.returncode != 0:
                self.coverage["current_tree"] = {
                    "status": NOT_SCANNED,
                    "reason": "git_ls_files_failed",
                    "items_scanned": 0,
                }
                self.add_error("E_GIT_LS_FILES", "<repo>", "current_tree")
                return
            for raw_item in res.stdout.split(b"\0"):
                if not raw_item:
                    continue
                rel = raw_item.decode("utf-8", errors="surrogateescape")
                full = self.root / rel
                if full.is_dir() and not full.is_symlink():
                    continue
                paths.append((rel, full))
        else:
            for dirpath, dirnames, filenames in os.walk(self.root):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_WALK_DIRS)
                for fname in sorted(filenames):
                    full = Path(dirpath) / fname
                    rel = full.relative_to(self.root).as_posix()
                    paths.append((rel, full))

        scanned = 0
        for rel, full in sorted(paths, key=lambda pair: pair[0]):
            try:
                if full.is_symlink() and not full.exists():
                    raise OSError("broken_symlink")
                data = full.read_bytes()
            except OSError:
                safe_unreadable = sanitize_path(rel, self.key_bytes, force_redact_basename=True)
                self.add_error("E_UNREADABLE_FILE", safe_unreadable, "current_tree")
                continue
            self.scan_blob_content(rel, data, scope="current_tree")
            scanned += 1

        self.coverage["current_tree"] = {
            "status": SCANNED,
            "reason": "ok",
            "items_scanned": scanned,
        }
        self.coverage["binaries_and_archives"]["status"] = SCANNED
        self.coverage["binaries_and_archives"]["reason"] = "ok"

    def _read_git_blobs_batch(self, oids: list[str]) -> dict[str, bytes | None]:
        if not oids:
            return {}
        payload = ("\n".join(oids) + "\n").encode("ascii")
        proc = run_git_bytes(self.root, "cat-file", "--batch", input_bytes=payload)
        if proc.returncode != 0:
            raise PrivacyLintRuntimeError("E_GIT_CAT_FILE")
        out: dict[str, bytes | None] = {}
        stream = io.BytesIO(proc.stdout)
        for oid in oids:
            header = stream.readline()
            if not header:
                raise PrivacyLintRuntimeError("E_GIT_CAT_FILE_EOF")
            header_str = header.decode("ascii", errors="replace").strip()
            parts = header_str.split()
            if len(parts) >= 2 and parts[1] == "missing":
                out[oid] = None
                continue
            if len(parts) < 3:
                raise PrivacyLintRuntimeError("E_GIT_CAT_FILE_PARSE")
            size = int(parts[2])
            body = stream.read(size)
            stream.read(1)
            out[oid] = body
        return out

    def scan_history_and_metadata(self, is_git: bool, is_shallow: bool) -> None:
        if not is_git:
            self.coverage["history_and_refs"] = {
                "status": NOT_SCANNED,
                "reason": "not_a_git_repository",
                "items_scanned": 0,
            }
            self.coverage["metadata"] = {
                "status": NOT_SCANNED,
                "reason": "not_a_git_repository",
                "items_scanned": 0,
            }
            return
        if is_shallow:
            self.coverage["history_and_refs"] = {
                "status": NOT_SCANNED,
                "reason": "shallow_clone",
                "items_scanned": 0,
            }
            self.coverage["metadata"] = {
                "status": NOT_SCANNED,
                "reason": "shallow_clone",
                "items_scanned": 0,
            }
            return

        refs_res = run_git_bytes(
            self.root,
            "for-each-ref",
            "--format=%(refname)%00%(objecttype)%00%(objectname)",
        )
        if refs_res.returncode != 0:
            self.add_error("E_GIT_FOR_EACH_REF", "<refs>", "metadata")
            return
        ref_count = 0
        for line in refs_res.stdout.splitlines():
            if not line:
                continue
            parts = line.split(b"\0")
            if len(parts) < 3:
                continue
            ref_name = parts[0].decode("utf-8", errors="replace")
            ref_count += 1
            safe_ref = sanitize_ref_name(ref_name, self.key_bytes)
            for rule, val in detect_text_matches(ref_name):
                self.add_finding(
                    rule_id=rule.rule_id,
                    category=rule.category,
                    severity=rule.severity,
                    scope="metadata",
                    location=f"ref:{safe_ref}",
                    matched_value=val,
                )

        tags_res = run_git_bytes(
            self.root,
            "tag",
            "-l",
            "--format=%(refname:short)%00%(contents)%1e",
        )
        if tags_res.returncode != 0:
            self.add_error("E_GIT_TAGS", "<tags>", "metadata")
            return
        for rec in tags_res.stdout.split(b"\x1e"):
            rec = rec.strip(b"\r\n")
            if not rec or b"\0" not in rec:
                continue
            raw_tag, raw_body = rec.split(b"\0", 1)
            tag_name = raw_tag.decode("utf-8", errors="replace")
            safe_tag = sanitize_ref_name(tag_name, self.key_bytes)
            body = raw_body.decode("utf-8", errors="replace")
            for rule, val in detect_text_matches(body):
                self.add_finding(
                    rule_id=rule.rule_id,
                    category=rule.category,
                    severity=rule.severity,
                    scope="metadata",
                    location=f"tag:{safe_tag}:message",
                    matched_value=val,
                )

        meta_res = run_git_bytes(
            self.root,
            "log",
            "--all",
            "--format=%H%x00%an%x00%ae%x00%cn%x00%ce%x00%B%x1e",
        )
        if meta_res.returncode != 0:
            self.add_error("E_GIT_LOG_META", "<history>", "metadata")
            return
        commit_count = 0
        for rec in meta_res.stdout.split(b"\x1e"):
            rec = rec.strip(b"\r\n")
            if not rec:
                continue
            fields = rec.split(b"\0", 5)
            if len(fields) < 6:
                continue
            sha = fields[0].decode("ascii", errors="ignore").strip()
            if not SHA40_RE.match(sha):
                continue
            commit_count += 1
            author_name = fields[1].decode("utf-8", errors="replace")
            author_email = fields[2].decode("utf-8", errors="replace")
            committer_name = fields[3].decode("utf-8", errors="replace")
            committer_email = fields[4].decode("utf-8", errors="replace")
            message = fields[5].decode("utf-8", errors="replace")

            for field_label, text in (
                ("author", f"{author_name} <{author_email}>"),
                ("committer", f"{committer_name} <{committer_email}>"),
                ("message", message),
            ):
                for rule, val in detect_text_matches(text):
                    self.add_finding(
                        rule_id=rule.rule_id,
                        category=rule.category,
                        severity=rule.severity,
                        scope="metadata",
                        location=f"commit:{sha[:12]}:{field_label}",
                        matched_value=val,
                        commit_sha=sha,
                    )

        self.coverage["metadata"] = {
            "status": SCANNED,
            "reason": "ok",
            "items_scanned": commit_count + ref_count,
            "commits_scanned": commit_count,
            "refs_scanned": ref_count,
        }

        raw_res = run_git_bytes(
            self.root,
            "log",
            "--all",
            "--root",
            "--reverse",
            "--raw",
            "--no-abbrev",
            "--no-renames",
            "-m",
            "--diff-filter=AM",
            "-z",
            "--format=%x00COMMIT:%H%x00",
        )
        if raw_res.returncode != 0:
            self.add_error("E_GIT_LOG_RAW", "<history>", "history_and_refs")
            return

        blob_first_seen: dict[tuple[str, bool], tuple[str, str]] = {}
        blob_keys: list[tuple[str, bool]] = []
        unique_oids: list[str] = []
        seen_oids: set[str] = set()
        tokens = raw_res.stdout.split(b"\0")
        current_sha: str | None = None
        i = 0
        while i < len(tokens):
            tok = tokens[i].lstrip(b"\r\n")
            if not tok:
                i += 1
                continue
            if tok.startswith(b"COMMIT:"):
                cand = tok[7:].strip().decode("ascii", errors="ignore")
                if SHA40_RE.match(cand):
                    current_sha = cand
                i += 1
                continue
            if tok.startswith(b":") and current_sha:
                header_parts = tok[1:].decode("ascii", errors="replace").split()
                if len(header_parts) >= 5 and i + 1 < len(tokens):
                    new_mode = header_parts[1]
                    new_oid = header_parts[3]
                    path_str = tokens[i + 1].decode("utf-8", errors="surrogateescape")
                    i += 2
                    if new_mode == "160000" or new_oid == ("0" * 40):
                        continue
                    in_pr = current_sha in self.pr_commits
                    key = (new_oid, in_pr)
                    if key not in blob_first_seen:
                        blob_first_seen[key] = (current_sha, path_str)
                        blob_keys.append(key)
                    if new_oid not in seen_oids:
                        seen_oids.add(new_oid)
                        unique_oids.append(new_oid)
                    continue
            i += 1

        try:
            blobs = self._read_git_blobs_batch(unique_oids)
        except PrivacyLintRuntimeError as exc:
            self.add_error(exc.code, "<git-objects>", "history_and_refs")
            return

        scanned_blobs = 0
        for oid, in_pr in blob_keys:
            data = blobs.get(oid)
            sha, rel_path = blob_first_seen[(oid, in_pr)]
            if data is None:
                safe_p = sanitize_path(rel_path, self.key_bytes, force_redact_basename=True)
                self.add_error("E_MISSING_GIT_BLOB", f"commit:{sha[:12]}:{safe_p}", "history_and_refs")
                continue
            self.scan_blob_content(
                rel_path,
                data,
                scope="history_and_refs",
                location_prefix=f"commit:{sha[:12]}:",
                commit_sha=sha,
            )
            scanned_blobs += 1

        self.coverage["history_and_refs"] = {
            "status": SCANNED,
            "reason": "ok",
            "items_scanned": scanned_blobs,
            "commits_scanned": commit_count,
            "refs_scanned": ref_count,
        }


def determine_outcome(
    scanner: Scanner,
    policy: dict[str, Any],
    base_sha: str | None = None,
) -> tuple[int, str]:
    if scanner.errors:
        return EXIT_RUNTIME_ERROR, "ERROR"

    required = set(policy["required_coverages"])
    incomplete = [
        cov for cov in COVERAGE_KEYS if cov in required and scanner.coverage[cov]["status"] != SCANNED
    ]

    blocking_new = [
        f for f in scanner.new_findings if f["status"] in ("blocked", "unreviewed")
    ]
    unreviewed_reviews = [
        r for r in scanner.review_list if r["status"] != "allowlisted"
    ]
    open_incidents = [
        f for f in scanner.known_incidents if f["incident_state"] == "open"
    ]
    fail_on_review = bool(policy.get("fail_on_unreviewed_review_list", True))

    if incomplete:
        return EXIT_INCOMPLETE_SCAN, "INCOMPLETE"
    if blocking_new or (fail_on_review and unreviewed_reviews):
        return EXIT_FINDINGS, "FAIL"
    if open_incidents:
        if base_sha is None:
            return EXIT_FINDINGS, "FAIL"
        return EXIT_OK, "PASS_WITH_OPEN_INCIDENTS"
    return EXIT_OK, "PASS"


def build_report(
    root: Path,
    policy_name: str,
    policy_path: Path,
    allowlist_path: Path | None,
    incidents_path: Path | None,
    key_mode: str,
    head_sha: str | None,
    tree_sha: str | None,
    base_sha: str | None,
    scanner: Scanner,
    exit_code: int,
    verdict: str,
) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for finding in scanner.findings:
        cat = finding["category"]
        counts[cat] = counts.get(cat, 0) + 1
    counts["new_findings"] = len(scanner.new_findings)
    counts["known_open_incidents"] = sum(1 for i in scanner.known_incidents if i["incident_state"] == "open")
    counts["known_revoked_incidents"] = sum(1 for i in scanner.known_incidents if i["incident_state"] == "revoked")
    counts["binary_or_archive_review"] = len(scanner.review_list)
    return {
        "schema": REPORT_SCHEMA,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "target_name": root.name,
        "mode": "pr-diff" if base_sha else "full",
        "base_ref": base_sha,
        "commit": head_sha,
        "artifacts_sha256": tree_sha,
        "policy": policy_name,
        "policy_source": policy_path.name,
        "allowlist_source": allowlist_path.name if allowlist_path else None,
        "incidents_source": incidents_path.name if incidents_path else None,
        "key_mode": key_mode,
        "verdict": verdict,
        "exit_code": exit_code,
        "coverage": scanner.coverage,
        "counts": counts,
        "findings": scanner.findings,
        "new_findings": scanner.new_findings,
        "known_incidents": scanner.known_incidents,
        "review_list": scanner.review_list,
        "errors": scanner.errors,
    }


def build_receipt(report: dict[str, Any]) -> dict[str, Any]:
    report_bytes = json.dumps(report, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "schema": RECEIPT_SCHEMA,
        "timestamp": report["timestamp"],
        "target_name": report["target_name"],
        "mode": report["mode"],
        "base_ref": report["base_ref"],
        "commit": report["commit"],
        "artifacts_sha256": report["artifacts_sha256"],
        "policy": report["policy"],
        "verdict": report["verdict"],
        "exit_code": report["exit_code"],
        "coverage": {k: v["status"] for k, v in report["coverage"].items()},
        "counts": report["counts"],
        "error_count": len(report["errors"]),
        "report_sha256": sha256_bytes(report_bytes),
    }


def render_text_summary(report: dict[str, Any]) -> str:
    lines: list[str] = [
        f"privacy-lint: {report['verdict']} (mode={report['mode']} policy={report['policy']} exit={report['exit_code']})",
        "coverage:",
    ]
    for cov_key in COVERAGE_KEYS:
        info = report["coverage"][cov_key]
        status = info["status"]
        detail = (
            f"items={info.get('items_scanned', 0)}"
            if status == SCANNED
            else f"reason={info.get('reason', 'unknown')}"
        )
        lines.append(f"  {cov_key}: {status} ({detail})")
    if report["new_findings"]:
        lines.append(f"findings ({len(report['new_findings'])}):")
        for f in report["new_findings"]:
            lines.append(
                f"  [{f['severity']}] {f['category']} ({f['rule_id']}) "
                f"scope={f['scope']} loc={f['location']} "
                f"fp={f['keyed_fingerprint']} status={f['status']}"
            )
    if report["known_incidents"]:
        lines.append(f"known_incidents ({len(report['known_incidents'])}):")
        for inc in report["known_incidents"]:
            lines.append(
                f"  [{inc['severity']}] {inc['category']} ({inc['rule_id']}) "
                f"incident={inc['incident_id']} state={inc['incident_state']} "
                f"scope={inc['scope']} loc={inc['location']} "
                f"fp={inc['keyed_fingerprint']} status={inc['status']}"
            )
    if report["review_list"]:
        lines.append(f"review_list ({len(report['review_list'])}):")
        for r in report["review_list"]:
            lines.append(
                f"  [{r['kind']}] scope={r['origin_scope']} loc={r['location']} "
                f"hash={r['file_sha256']} fp={r['keyed_fingerprint']} status={r['status']}"
            )
    if report["errors"]:
        lines.append(f"errors ({len(report['errors'])}):")
        for err in report["errors"]:
            lines.append(f"  {err['code']} scope={err['scope']} loc={err['location']}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(prog="privacy_lint.py", description=__doc__)
    parser.add_argument("--root", required=True, help="repository or export directory to scan")
    parser.add_argument("--policy", required=True, help="named policy from privacy-policy.json")
    parser.add_argument(
        "--config-dir",
        default=None,
        help="trusted directory providing .repo-hygiene/privacy-policy.json, privacy-allowlist.json, and privacy-incidents.json",
    )
    parser.add_argument("--policy-file", default=None, help="explicit path to privacy-policy.json")
    parser.add_argument("--allowlist-file", default=None, help="explicit path to privacy-allowlist.json")
    parser.add_argument("--incidents-file", default=None, help="explicit path to privacy-incidents.json")
    parser.add_argument(
        "--base-ref",
        default=None,
        help="target branch base commit/ref for PR differential mode (blocks new findings, reports recorded base-history incidents separately)",
    )
    parser.add_argument("--key-file", default=None, help="private key file for HMAC fingerprints")
    parser.add_argument("--report", default=None, help="write zero-leak JSON report to this path")
    parser.add_argument("--receipt", default=None, help="write zero-leak JSON receipt to this path")
    parser.add_argument("--json", action="store_true", dest="as_json", help="emit JSON report on stdout")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    if not root.is_dir():
        sys.stderr.write("privacy-lint: CONFIG_ERROR (target_not_directory)\n")
        return EXIT_CONFIG_ERROR

    config_root = Path(args.config_dir).resolve() if args.config_dir else root
    if not config_root.is_dir():
        sys.stderr.write("privacy-lint: CONFIG_ERROR (config_dir_not_directory)\n")
        return EXIT_CONFIG_ERROR

    try:
        key_bytes, key_mode = load_key(args.key_file)
        policy, policy_path = load_policy(args.policy, config_root, args.policy_file)
        forbidden = set(policy.get("allowlist_forbidden_categories", ["confirmed_secret"]))
        allowlist, allowlist_path = load_allowlist(
            config_root, args.allowlist_file, forbidden, key_mode=key_mode
        )
        incidents, incidents_path = load_incidents(config_root, args.incidents_file)
    except PrivacyLintConfigError as exc:
        sys.stderr.write(f"privacy-lint: CONFIG_ERROR ({exc})\n")
        return EXIT_CONFIG_ERROR

    try:
        is_git, is_shallow, head_sha, tree_sha = git_repo_state(root)
        base_sha: str | None = None
        pr_commits: set[str] = set()
        if args.base_ref:
            if not is_git or is_shallow:
                base_sha = None
            else:
                try:
                    base_sha, pr_commits = resolve_base_ref(root, args.base_ref)
                except PrivacyLintConfigError as exc:
                    sys.stderr.write(f"privacy-lint: CONFIG_ERROR ({exc})\n")
                    return EXIT_CONFIG_ERROR
        scanner = Scanner(
            root=root,
            policy=policy,
            allowlist=allowlist,
            key_bytes=key_bytes,
            incidents=incidents,
            base_sha=base_sha,
            pr_commits=pr_commits,
        )
        scanner.scan_current_tree(is_git=is_git)
        scanner.scan_history_and_metadata(is_git=is_git, is_shallow=is_shallow)
        exit_code, verdict = determine_outcome(scanner, policy, base_sha=base_sha)
        report = build_report(
            root=root,
            policy_name=args.policy,
            policy_path=policy_path,
            allowlist_path=allowlist_path,
            incidents_path=incidents_path,
            key_mode=key_mode,
            head_sha=head_sha,
            tree_sha=tree_sha,
            base_sha=base_sha,
            scanner=scanner,
            exit_code=exit_code,
            verdict=verdict,
        )
    except Exception:
        sys.stderr.write("privacy-lint: RUNTIME_ERROR (scanner_exception)\n")
        return EXIT_RUNTIME_ERROR

    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if args.receipt:
        receipt_path = Path(args.receipt)
        receipt_path.parent.mkdir(parents=True, exist_ok=True)
        receipt = build_receipt(report)
        receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    output = json.dumps(report, indent=2) + "\n" if args.as_json else render_text_summary(report)
    stream = sys.stdout if exit_code == EXIT_OK else sys.stderr
    stream.write(output)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
