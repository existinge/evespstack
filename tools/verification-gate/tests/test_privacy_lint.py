from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

GATE_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = GATE_ROOT.parent.parent
sys.path.insert(0, str(GATE_ROOT))

from gate import privacy_lint  # noqa: E402

POLICY_SRC = REPO_ROOT / ".repo-hygiene" / "privacy-policy.json"
PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
    b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


def git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"git {args} failed ({res.returncode}): {res.stderr}")
    return res


def init_clean_repo(tmp: Path, name: str = "repo") -> Path:
    repo = tmp / name
    repo.mkdir(parents=True, exist_ok=True)
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Synthetic Tester")
    git(repo, "config", "user.email", "tester@example.com")
    hyg = repo / ".repo-hygiene"
    hyg.mkdir(parents=True, exist_ok=True)
    shutil.copy2(POLICY_SRC, hyg / "privacy-policy.json")
    (hyg / "privacy-allowlist.json").write_text(
        json.dumps({"schema": privacy_lint.ALLOWLIST_SCHEMA, "entries": []}, indent=2) + "\n",
        encoding="utf-8",
    )
    (repo / "README.md").write_text("# Clean repo\n\nNo sensitive values here.\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "initial clean commit")
    return repo


def run_cli(
    *args: str,
    env_extra: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("PRIVACY_LINT_KEY", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-I", "-B", str(GATE_ROOT / "gate" / "privacy_lint.py"), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )


def synthetic_values() -> dict[str, str]:
    return {
        "webhook_openbot": "".join(
            ["https://signal.", "openbot.run/v1/web", "hooks/", "9f8e7d6c-5b4a-3210-fedc-ba9876543210"]
        ),
        "webhook_cursor": "".join(
            ["https://api2.", "cursor.sh/automations/web", "hook/", "1a2b3c4d-5e6f-7081-92a3-b4c5d6e7f809"]
        ),
        "webhook_generic": "".join(
            ["https://hooks.", "acme-ops.io/v2/web", "hooks/", "7a8b9c0d-1e2f-3a4b-5c6d-7e8f9a0b1c2d"]
        ),
        "github_token": "".join(["ghp", "_", "ZyXwVuTsRqPoNmLkJiHgFeDcBa123456"]),
        "aws_access_key": "".join(["AKIA", "9876543210ABCDEF"]),
        "provider_api_key": "".join(["sk_live", "_", "SyntheticTestKey9988776655443322"]),
        "pem_private_key": "".join(["-----BEGIN ", "RSA PRIVATE KEY-----"]),
        "credential_url": "".join(["postgres://", "svcuser:", "SuperSecret99!", "@db.acmecorp.io:5432/app"]),
        "secret_assignment": "".join(["signing_key = '", "Q9mN2pL5xR8vK3wZ7yB4cF1hJ6tD0sA2", "'"]),
        "personal_email": "".join(["taylor.synthetic", "@", "acmecorp.io"]),
        "phone_number": "".join(["+1-202-", "555-0194"]),
        "ssn_us": "".join(["123", "-45-", "6789"]),
        "agent_id": "".join(["agent-", "98765432-10fe-dcba-9876-543210fedcba"]),
        "local_user_path_win": "".join(["C:\\", "Users\\", "syntheticdev\\workspace\\notes.txt"]),
        "local_user_path_posix": "".join(["/home/", "syntheticdev/private/notes.txt"]),
        "private_ipv4": "".join(["192.", "168.44.19"]),
    }


class PrivacyLintTests(unittest.TestCase):
    def test_clean_repo_passes_all_three_policies(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_clean_repo(Path(td))
            for policy in ("public-source", "private-runtime-config", "sanitized-evidence-export"):
                report_p = Path(td) / f"report-{policy}.json"
                receipt_p = Path(td) / f"receipt-{policy}.json"
                res = run_cli(
                    "--root",
                    str(repo),
                    "--policy",
                    policy,
                    "--report",
                    str(report_p),
                    "--receipt",
                    str(receipt_p),
                )
                self.assertEqual(res.returncode, 0, msg=res.stderr)
                report = json.loads(report_p.read_text(encoding="utf-8"))
                receipt = json.loads(receipt_p.read_text(encoding="utf-8"))
                self.assertEqual(report["verdict"], "PASS")
                for cov in privacy_lint.COVERAGE_KEYS:
                    self.assertEqual(report["coverage"][cov]["status"], "SCANNED")
                    self.assertEqual(receipt["coverage"][cov], "SCANNED")

    def test_harmless_lookalikes_pass_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_clean_repo(Path(td))
            safe_doc = "\n".join(
                [
                    "Contact: user@example.com or bot@users.noreply.github.com",
                    "Reserved test/example emails: gate@example.test, ladder@example.test, dev@sub.example.org, qa@unit.test, ci@team.example",
                    "Decorator call text: fn@pytest.hookimpl(tryfirst=True)",
                    "SSH remote: git@github.com:example/repo.git",
                    "Env-var git URL: https://x-access-token:$GH_TOKEN@github.com/$GITHUB_REPOSITORY.git",
                    "Template webhook: https://example.com/webhooks/00000000-0000-0000-0000-000000000000",
                    "Placeholder key: api_key = YOUR_API_KEY_PLACEHOLDER",
                    "Config/env lookup: const apiKey = config.llm.apiKey || process.env.OPENROUTER_API_KEY || process.env.OPENAI_API_KEY;",
                    "Nullish lookup: const authToken = settings.auth.authToken ?? process.env.V2_AUTH_TOKEN;",
                    "Loopback: 127.0.0.1 and 0.0.0.0",
                    "Doc path: /home/runner/work/project or C:\\Users\\example\\repo",
                    "Commit SHA: e4f10b4c1234567890abcdef1234567890abcdef",
                    "Date: 2026-12-24",
                ]
            )
            (repo / "docs.md").write_text(safe_doc + "\n", encoding="utf-8")
            (repo / ".env.example").write_text("API_KEY=REPLACE_WITH_REAL_KEY\n", encoding="utf-8")
            git(repo, "add", ".")
            git(repo, "commit", "-m", "add harmless look-alikes")

            res = run_cli("--root", str(repo), "--policy", "public-source", "--json")
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            report = json.loads(res.stdout)
            self.assertEqual(report["findings"], [])
            self.assertEqual(report["review_list"], [])

    def test_synthetic_examples_for_every_category_and_policy_differences(self) -> None:
        vals = synthetic_values()
        with tempfile.TemporaryDirectory() as td:
            repo = init_clean_repo(Path(td))
            lines = [f"item_{idx} = {val}" for idx, val in enumerate(vals.values())]
            (repo / "samples.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
            (repo / ".env.local").write_text("PLAIN_FLAG=1\n", encoding="utf-8")
            git(repo, "add", ".")
            git(repo, "commit", "-m", "plant synthetic categories")

            report_p = Path(td) / "report.json"
            res = run_cli("--root", str(repo), "--policy", "public-source", "--report", str(report_p))
            self.assertEqual(res.returncode, privacy_lint.EXIT_FINDINGS)
            report = json.loads(report_p.read_text(encoding="utf-8"))
            found_rules = {f["rule_id"] for f in report["findings"]}
            for rule_name in vals:
                self.assertIn(rule_name, found_rules, msg=f"missing rule {rule_name}")
            self.assertIn("sensitive_filename", found_rules)
            raw_json = report_p.read_text(encoding="utf-8")
            for val in vals.values():
                self.assertNotIn(val, raw_json)
                self.assertNotIn(val, res.stdout)
                self.assertNotIn(val, res.stderr)

        with tempfile.TemporaryDirectory() as td:
            repo = init_clean_repo(Path(td))
            (repo / "runtime.txt").write_text(
                f"owner={vals['agent_id']}\npath={vals['local_user_path_posix']}\n",
                encoding="utf-8",
            )
            git(repo, "add", ".")
            git(repo, "commit", "-m", "runtime identifiers only")

            pub = run_cli("--root", str(repo), "--policy", "public-source")
            self.assertEqual(pub.returncode, privacy_lint.EXIT_FINDINGS)

            exp = run_cli("--root", str(repo), "--policy", "sanitized-evidence-export")
            self.assertEqual(exp.returncode, privacy_lint.EXIT_FINDINGS)

            priv_report = Path(td) / "priv.json"
            priv = run_cli(
                "--root",
                str(repo),
                "--policy",
                "private-runtime-config",
                "--report",
                str(priv_report),
            )
            self.assertEqual(priv.returncode, privacy_lint.EXIT_OK, msg=priv.stderr)
            priv_data = json.loads(priv_report.read_text(encoding="utf-8"))
            self.assertTrue(all(f["status"] == "reported" for f in priv_data["findings"]))

    def test_old_history_only_and_other_branch_only_are_caught(self) -> None:
        vals = synthetic_values()
        with tempfile.TemporaryDirectory() as td:
            repo = init_clean_repo(Path(td))

            (repo / "old_secret.txt").write_text(vals["webhook_openbot"] + "\n", encoding="utf-8")
            git(repo, "add", "old_secret.txt")
            git(repo, "commit", "-m", "add temporary webhook")
            (repo / "old_secret.txt").unlink()
            git(repo, "add", "-A")
            git(repo, "commit", "-m", "delete temporary webhook from latest tree")

            git(repo, "checkout", "-b", "side-exposure")
            (repo / "branch_only.txt").write_text(vals["webhook_cursor"] + "\n", encoding="utf-8")
            git(repo, "add", "branch_only.txt")
            git(repo, "commit", "-m", "branch only secret")
            git(repo, "checkout", "main")

            report_p = Path(td) / "history.json"
            res = run_cli("--root", str(repo), "--policy", "public-source", "--report", str(report_p))
            self.assertEqual(res.returncode, privacy_lint.EXIT_FINDINGS)
            report = json.loads(report_p.read_text(encoding="utf-8"))
            hist_rules = {f["rule_id"] for f in report["findings"] if f["scope"] == "history_and_refs"}
            self.assertIn("webhook_openbot", hist_rules)
            self.assertIn("webhook_cursor", hist_rules)
            tree_rules = {f["rule_id"] for f in report["findings"] if f["scope"] == "current_tree"}
            self.assertEqual(tree_rules, set())

    def test_binaries_screenshots_and_archives_never_pass_silently(self) -> None:
        vals = synthetic_values()
        with tempfile.TemporaryDirectory() as td:
            repo = init_clean_repo(Path(td))
            (repo / "shot.png").write_bytes(PNG_BYTES)

            zip_path = repo / "bundle.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("notes.txt", "clean archived text\n")
                zf.writestr("hidden.txt", vals["github_token"] + "\n")

            tar_buf = io.BytesIO()
            with tarfile.open(fileobj=tar_buf, mode="w:gz") as tf:
                payload = b"harmless archive text\n"
                info = tarfile.TarInfo(name="readme.txt")
                info.size = len(payload)
                tf.addfile(info, io.BytesIO(payload))
            (repo / "pack.tar.gz").write_bytes(tar_buf.getvalue())

            git(repo, "add", ".")
            git(repo, "commit", "-m", "add screenshot and archives")

            report_p = Path(td) / "bin.json"
            res = run_cli("--root", str(repo), "--policy", "public-source", "--report", str(report_p))
            self.assertEqual(res.returncode, privacy_lint.EXIT_FINDINGS)
            report = json.loads(report_p.read_text(encoding="utf-8"))
            kinds = {item["kind"] for item in report["review_list"]}
            self.assertIn("screenshot", kinds)
            self.assertIn("archive", kinds)
            archive_secrets = [
                f
                for f in report["findings"]
                if f["scope"] == "binaries_and_archives" and f["rule_id"] == "github_token"
            ]
            self.assertTrue(archive_secrets)
            self.assertNotIn(vals["github_token"], report_p.read_text(encoding="utf-8"))

    def test_keyed_fingerprints_depend_on_private_key_not_plain_hash(self) -> None:
        vals = synthetic_values()
        with tempfile.TemporaryDirectory() as td:
            repo = init_clean_repo(Path(td))
            (repo / "mail.txt").write_text(vals["personal_email"] + "\n", encoding="utf-8")
            git(repo, "add", ".")
            git(repo, "commit", "-m", "add synthetic email")

            r1 = Path(td) / "r1.json"
            r2 = Path(td) / "r2.json"
            run_cli(
                "--root",
                str(repo),
                "--policy",
                "public-source",
                "--report",
                str(r1),
                env_extra={"PRIVACY_LINT_KEY": "alpha-private-key-0001"},
            )
            run_cli(
                "--root",
                str(repo),
                "--policy",
                "public-source",
                "--report",
                str(r2),
                env_extra={"PRIVACY_LINT_KEY": "beta-private-key-0002"},
            )
            fp1 = json.loads(r1.read_text(encoding="utf-8"))["findings"][0]["keyed_fingerprint"]
            fp2 = json.loads(r2.read_text(encoding="utf-8"))["findings"][0]["keyed_fingerprint"]
            plain = hashlib.sha256(vals["personal_email"].encode("utf-8")).hexdigest()
            self.assertNotEqual(fp1, fp2)
            self.assertNotIn(plain, fp1)
            self.assertNotIn(plain, fp2)

    def test_allowlist_exact_review_and_strict_rejections(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = init_clean_repo(Path(td))
            (repo / "logo.png").write_bytes(PNG_BYTES)
            git(repo, "add", "logo.png")
            git(repo, "commit", "-m", "add logo")

            blocked = run_cli("--root", str(repo), "--policy", "public-source")
            self.assertEqual(blocked.returncode, privacy_lint.EXIT_FINDINGS)

            blob_hash = privacy_lint.sha256_bytes(PNG_BYTES)
            head_sha = git(repo, "rev-parse", "HEAD").stdout.strip()
            allowlist_p = repo / ".repo-hygiene" / "privacy-allowlist.json"
            allowlist_p.write_text(
                json.dumps(
                    {
                        "schema": privacy_lint.ALLOWLIST_SCHEMA,
                        "entries": [
                            {
                                "category": "binary_or_archive",
                                "scope": "binaries_and_archives",
                                "location": "logo.png",
                                "match_hash": blob_hash,
                                "reason": "Verified public logo asset with no metadata",
                                "reviewer": "Eve Williams",
                            },
                            {
                                "category": "binary_or_archive",
                                "scope": "binaries_and_archives",
                                "location": f"commit:{head_sha[:12]}:logo.png",
                                "match_hash": blob_hash,
                                "reason": "Verified initial commit of public logo asset",
                                "reviewer": "Eve Williams",
                            },
                        ],
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            git(repo, "add", ".repo-hygiene/privacy-allowlist.json")
            git(repo, "commit", "-m", "allowlist verified public logo")

            allowed = run_cli("--root", str(repo), "--policy", "public-source")
            self.assertEqual(allowed.returncode, privacy_lint.EXIT_OK, msg=allowed.stderr)

            bad_entries = [
                {
                    "category": "binary_or_archive",
                    "scope": "binaries_and_archives",
                    "location": "assets/*",
                    "match_hash": blob_hash,
                    "reason": "Wildcard must be refused",
                    "reviewer": "Eve Williams",
                },
                {
                    "category": "binary_or_archive",
                    "scope": "binaries_and_archives",
                    "location": "assets/",
                    "match_hash": blob_hash,
                    "reason": "Folder entry must be refused",
                    "reviewer": "Eve Williams",
                },
                {
                    "category": "binary_or_archive",
                    "scope": "binaries_and_archives",
                    "location": "logo.png",
                    "match_hash": blob_hash,
                    "reason": "",
                    "reviewer": "Eve Williams",
                },
                {
                    "category": "binary_or_archive",
                    "scope": "binaries_and_archives",
                    "location": "logo.png",
                    "match_hash": blob_hash,
                    "reason": "Missing reviewer must fail",
                    "reviewer": "",
                },
                {
                    "category": "confirmed_secret",
                    "scope": "current_tree",
                    "location": "config.txt:1",
                    "match_hash": "hmac-sha256:" + ("a" * 64),
                    "reason": "Secrets can never be allowlisted",
                    "reviewer": "Eve Williams",
                },
            ]
            for idx, entry in enumerate(bad_entries):
                bad_file = Path(td) / f"bad-{idx}.json"
                bad_file.write_text(
                    json.dumps({"schema": privacy_lint.ALLOWLIST_SCHEMA, "entries": [entry]}),
                    encoding="utf-8",
                )
                res = run_cli(
                    "--root",
                    str(repo),
                    "--policy",
                    "public-source",
                    "--allowlist-file",
                    str(bad_file),
                )
                self.assertEqual(res.returncode, privacy_lint.EXIT_CONFIG_ERROR, msg=f"case {idx}")

    def test_fail_closed_on_shallow_clone_missing_policy_and_non_git(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            origin_repo = init_clean_repo(base, "origin_repo")
            (origin_repo / "second.txt").write_text("second commit\n", encoding="utf-8")
            git(origin_repo, "add", ".")
            git(origin_repo, "commit", "-m", "second commit")

            shallow_repo = base / "shallow_repo"
            subprocess.run(
                ["git", "clone", "--depth=1", f"file://{origin_repo.as_posix()}", str(shallow_repo)],
                capture_output=True,
                check=True,
            )
            shallow_report = base / "shallow.json"
            res = run_cli(
                "--root",
                str(shallow_repo),
                "--policy",
                "public-source",
                "--report",
                str(shallow_report),
            )
            self.assertEqual(res.returncode, privacy_lint.EXIT_INCOMPLETE_SCAN)
            data = json.loads(shallow_report.read_text(encoding="utf-8"))
            self.assertEqual(data["coverage"]["history_and_refs"]["status"], "NOT SCANNED")

            synthetic_email = "".join(["pat.reviewer", "@", "acmecorp.io"])
            (shallow_repo / "finding.txt").write_text(f"contact={synthetic_email}\n", encoding="utf-8")
            shallow_with_finding_report = base / "shallow-with-finding.json"
            res_both = run_cli(
                "--root",
                str(shallow_repo),
                "--policy",
                "public-source",
                "--report",
                str(shallow_with_finding_report),
            )
            self.assertEqual(res_both.returncode, privacy_lint.EXIT_INCOMPLETE_SCAN)
            both_data = json.loads(shallow_with_finding_report.read_text(encoding="utf-8"))
            self.assertEqual(both_data["verdict"], "INCOMPLETE")
            self.assertTrue(any(f["rule_id"] == "personal_email" for f in both_data["findings"]))

            plain_dir = base / "plain_export"
            plain_dir.mkdir()
            (plain_dir / "note.txt").write_text("clean export text\n", encoding="utf-8")
            plain_report = base / "plain.json"
            plain_res = run_cli(
                "--root",
                str(plain_dir),
                "--policy",
                "sanitized-evidence-export",
                "--config-dir",
                str(origin_repo),
                "--report",
                str(plain_report),
            )
            self.assertEqual(plain_res.returncode, privacy_lint.EXIT_INCOMPLETE_SCAN)
            plain_data = json.loads(plain_report.read_text(encoding="utf-8"))
            self.assertEqual(plain_data["coverage"]["history_and_refs"]["status"], "NOT SCANNED")

            missing_pol = run_cli("--root", str(origin_repo), "--policy", "nonexistent-policy")
            self.assertEqual(missing_pol.returncode, privacy_lint.EXIT_CONFIG_ERROR)

            no_pol_dir = base / "no_pol"
            no_pol_dir.mkdir()
            missing_file = run_cli("--root", str(origin_repo), "--policy", "public-source", "--config-dir", str(no_pol_dir))
            self.assertEqual(missing_file.returncode, privacy_lint.EXIT_CONFIG_ERROR)

    def test_pr_head_cannot_weaken_trusted_target_policy_or_allowlist(self) -> None:
        vals = synthetic_values()
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            trusted = init_clean_repo(base, "trusted")
            head = init_clean_repo(base, "head")
            (head / "note.txt").write_text(f"owner={vals['agent_id']}\n", encoding="utf-8")
            weak_policy = json.loads((head / ".repo-hygiene" / "privacy-policy.json").read_text(encoding="utf-8"))
            weak_policy["policies"]["public-source"]["block_categories"] = []
            weak_policy["policies"]["public-source"]["warn_categories"] = ["internal_identifier"]
            (head / ".repo-hygiene" / "privacy-policy.json").write_text(
                json.dumps(weak_policy, indent=2) + "\n",
                encoding="utf-8",
            )
            git(head, "add", ".")
            git(head, "commit", "-m", "attempt to weaken policy in PR head")

            res = run_cli(
                "--root",
                str(head),
                "--config-dir",
                str(trusted),
                "--policy",
                "public-source",
            )
            self.assertEqual(res.returncode, privacy_lint.EXIT_FINDINGS)

    def test_config_env_lookup_allows_clean_and_blocks_fallback_literal(self) -> None:
        synthetic_fallback = "".join(["K9mN2pL5xR8v", "K3wZ7yB4cF1hJ6tD0sA2"])
        synthetic_provider = "".join(["sk-proj-", "SyntheticFallback9988776655443322"])
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            clean_repo = init_clean_repo(base, "clean_lookup")
            (clean_repo / "llm.ts").write_text(
                "const apiKey = config.llm.apiKey || process.env.OPENROUTER_API_KEY || process.env.OPENAI_API_KEY;\n"
                "const signingKey = ctx.config.signingKey ?? process.env.S3_SIGNING_KEY;\n",
                encoding="utf-8",
            )
            git(clean_repo, "add", ".")
            git(clean_repo, "commit", "-m", "add env and config property lookups")

            clean_res = run_cli("--root", str(clean_repo), "--policy", "sanitized-evidence-export", "--json")
            self.assertEqual(clean_res.returncode, privacy_lint.EXIT_OK, msg=clean_res.stderr)
            self.assertEqual(json.loads(clean_res.stdout)["findings"], [])

            bad_repo = init_clean_repo(base, "bad_lookup")
            (bad_repo / "fallback.ts").write_text(
                f'const apiKey = process.env.OPENROUTER_API_KEY || "{synthetic_fallback}";\n'
                f'const backupKey = config.llm.apiKey ?? process.env.OPENAI_API_KEY ?? "{synthetic_provider}";\n',
                encoding="utf-8",
            )
            git(bad_repo, "add", ".")
            git(bad_repo, "commit", "-m", "add fallback literal secret after env lookup")

            report_p = base / "bad-lookup.json"
            bad_res = run_cli(
                "--root",
                str(bad_repo),
                "--policy",
                "sanitized-evidence-export",
                "--report",
                str(report_p),
            )
            self.assertEqual(bad_res.returncode, privacy_lint.EXIT_FINDINGS)
            report_text = report_p.read_text(encoding="utf-8")
            self.assertNotIn(synthetic_fallback, report_text)
            self.assertNotIn(synthetic_provider, report_text)
            report = json.loads(report_text)
            rules = {f["rule_id"] for f in report["findings"] if f["scope"] == "current_tree"}
            self.assertIn("secret_assignment", rules)
            self.assertIn("provider_api_key", rules)

    def test_reserved_example_domains_safe_and_real_domains_blocked(self) -> None:
        real_looking = "".join(["pat.reviewer", "@", "testcompany.io"])
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            safe_repo = init_clean_repo(base, "safe_domains")
            (safe_repo / "fixtures.py").write_text(
                'EMAILS = ["gate@example.test", "ladder@example.test", "qa@sub.example.com", "ci@unit.test"]\n',
                encoding="utf-8",
            )
            git(safe_repo, "add", ".")
            git(safe_repo, "commit", "-m", "add reserved RFC 2606 example domains")

            safe_res = run_cli("--root", str(safe_repo), "--policy", "public-source", "--json")
            self.assertEqual(safe_res.returncode, privacy_lint.EXIT_OK, msg=safe_res.stderr)
            self.assertEqual(json.loads(safe_res.stdout)["findings"], [])

            bad_repo = init_clean_repo(base, "bad_domains")
            (bad_repo / "contact.txt").write_text(f"owner={real_looking}\n", encoding="utf-8")
            git(bad_repo, "add", ".")
            git(bad_repo, "commit", "-m", "add non-reserved email")

            report_p = base / "bad-domain.json"
            bad_res = run_cli(
                "--root",
                str(bad_repo),
                "--policy",
                "public-source",
                "--report",
                str(report_p),
            )
            self.assertEqual(bad_res.returncode, privacy_lint.EXIT_FINDINGS)
            self.assertNotIn(real_looking, report_p.read_text(encoding="utf-8"))
            report = json.loads(report_p.read_text(encoding="utf-8"))
            self.assertTrue(any(f["rule_id"] == "personal_email" for f in report["findings"]))

    def test_zero_leak_across_content_filename_commit_message_and_unreadable_file(self) -> None:
        m_content = "Q7X9CONTENTMARKER8421"
        m_filename = "Z4K2FILENAMEMARKER6391"
        m_commit = "W8V5COMMITMARKER7153"
        m_unreadable = "M3P6UNREADMARKER9284"

        secret_content = "".join(["sk_live", "_", m_content, "99887766"])
        secret_fname = "".join(["token_", m_filename, ".env"])
        secret_commit_msg = "".join(["commit carrying https://signal.", "openbot.run/v1/web", "hooks/", m_commit])
        unreadable_name = f"opaque_{m_unreadable}.txt"

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = init_clean_repo(base, "leak_repo")
            (repo / "content.txt").write_text(f"value={secret_content}\n", encoding="utf-8")
            (repo / secret_fname).write_text("FLAG=1\n", encoding="utf-8")
            unreadable_path = repo / unreadable_name
            unreadable_path.write_text(f"inside_{m_unreadable}\n", encoding="utf-8")
            git(repo, "add", ".")
            git(repo, "commit", "-m", secret_commit_msg)

            report_p = base / "leak-report.json"
            receipt_p = base / "leak-receipt.json"
            orig_read_bytes = Path.read_bytes

            def fail_on_unreadable(path_self: Path) -> bytes:
                if path_self.name == unreadable_name:
                    raise PermissionError(13, f"Permission denied: {path_self} {m_unreadable}")
                return orig_read_bytes(path_self)

            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()
            with (
                mock.patch.object(Path, "read_bytes", fail_on_unreadable),
                mock.patch.object(sys, "stdout", stdout_buf),
                mock.patch.object(sys, "stderr", stderr_buf),
            ):
                rc = privacy_lint.main(
                    [
                        "--root",
                        str(repo),
                        "--policy",
                        "public-source",
                        "--report",
                        str(report_p),
                        "--receipt",
                        str(receipt_p),
                    ]
                )

            self.assertEqual(rc, privacy_lint.EXIT_RUNTIME_ERROR)
            blobs = {
                "stdout": stdout_buf.getvalue(),
                "stderr": stderr_buf.getvalue(),
                "report": report_p.read_text(encoding="utf-8"),
                "receipt": receipt_p.read_text(encoding="utf-8"),
            }
            for marker in (m_content, m_filename, m_commit, m_unreadable):
                for surface, text in blobs.items():
                    self.assertNotIn(marker, text, msg=f"marker {marker} leaked into {surface}")

            report = json.loads(blobs["report"])
            self.assertTrue(any(e["code"] == "E_UNREADABLE_FILE" for e in report["errors"]))
            self.assertTrue(any(f["rule_id"] == "provider_api_key" for f in report["findings"]))
            self.assertTrue(any(f["rule_id"] == "sensitive_filename" for f in report["findings"]))
            self.assertTrue(any(f["rule_id"] == "webhook_openbot" for f in report["findings"]))


if __name__ == "__main__":
    unittest.main()
