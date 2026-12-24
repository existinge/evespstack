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
    (hyg / "privacy-incidents.json").write_text(
        json.dumps({"schema": privacy_lint.INCIDENTS_SCHEMA, "entries": []}, indent=2) + "\n",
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
                    "@pytest.hookimpl(tryfirst=True)",
                    "  @pytest.mark.parametrize('x', [1])",
                    "wrapper()@pytest.hookimpl(tryfirst=True)",
                    r'hook = "import pytest\n@pytest.hookimpl(hookwrapper=True)\ndef run(): pass"',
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

    def test_email_before_paren_caught_while_decorators_pass(self) -> None:
        email = "".join(["jane.roe", "@", "realcompany.com"])
        escaped_addr = "".join(["n", "@", "realcompany.com"])
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            dec_repo = init_clean_repo(base, "decorators_only")
            (dec_repo / "decorators.py").write_text(
                "\n".join(
                    [
                        "@pytest.hookimpl(tryfirst=True)",
                        "  @pytest.mark.parametrize('x', [1])",
                        "wrapper()@pytest.hookimpl(tryfirst=True)",
                        r'hook = "import pytest\n@pytest.hookimpl(hookwrapper=True)\ndef run(): pass"',
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            git(dec_repo, "add", ".")
            git(dec_repo, "commit", "-m", "add decorator look-alikes")

            dec_res = run_cli("--root", str(dec_repo), "--policy", "public-source", "--json")
            self.assertEqual(dec_res.returncode, privacy_lint.EXIT_OK, msg=dec_res.stderr)
            self.assertEqual(json.loads(dec_res.stdout)["findings"], [])

            mail_repo = init_clean_repo(base, "email_paren_cases")
            (mail_repo / "contacts.txt").write_text(
                f"{email}(work)\n{email} (work)\n{email}\n\\\\{escaped_addr}\n",
                encoding="utf-8",
            )
            git(mail_repo, "add", ".")
            git(mail_repo, "commit", "-m", "add email paren and line-end cases")

            report_p = base / "email-paren-report.json"
            mail_res = run_cli(
                "--root",
                str(mail_repo),
                "--policy",
                "public-source",
                "--report",
                str(report_p),
            )
            self.assertEqual(mail_res.returncode, privacy_lint.EXIT_FINDINGS)
            report_text = report_p.read_text(encoding="utf-8")
            self.assertNotIn(email, report_text)
            self.assertNotIn(escaped_addr, report_text)
            self.assertNotIn(email, mail_res.stdout + mail_res.stderr)
            report = json.loads(report_text)
            tree_locs = {
                f["location"]
                for f in report["findings"]
                if f["scope"] == "current_tree" and f["rule_id"] == "personal_email"
            }
            self.assertEqual(
                tree_locs,
                {"contacts.txt:1", "contacts.txt:2", "contacts.txt:3", "contacts.txt:4"},
            )

    def test_text_allowlist_pbkdf2_stable_across_two_ephemeral_runs(self) -> None:
        vals = synthetic_values()
        agent_val = vals["agent_id"]
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = init_clean_repo(base, "pbkdf2_repo")
            (repo / "receipt.json").write_text(f'{{"verifier": "{agent_val}"}}\n', encoding="utf-8")
            git(repo, "add", "receipt.json")
            git(repo, "commit", "-m", "add synthetic agent id fixture")
            commit_sha = git(repo, "rev-parse", "HEAD").stdout.strip()

            before = run_cli("--root", str(repo), "--policy", "public-source", "--json")
            self.assertEqual(before.returncode, privacy_lint.EXIT_FINDINGS)
            before_data = json.loads(before.stderr)
            self.assertTrue(
                any(
                    f["location"] == "receipt.json:1" and f["status"] == "unreviewed"
                    for f in before_data["findings"]
                )
            )

            tree_hash = privacy_lint.make_salted_match_hash(
                "internal_identifier",
                "current_tree",
                "receipt.json:1",
                agent_val,
                iterations=privacy_lint.PBKDF2_MIN_ITERATIONS,
            )
            hist_loc = f"commit:{commit_sha[:12]}:receipt.json:1"
            hist_hash = privacy_lint.make_salted_match_hash(
                "internal_identifier",
                "history_and_refs",
                hist_loc,
                agent_val,
                iterations=privacy_lint.PBKDF2_MIN_ITERATIONS,
            )
            allowlist_p = repo / ".repo-hygiene" / "privacy-allowlist.json"
            allowlist_payload = {
                "schema": privacy_lint.ALLOWLIST_SCHEMA,
                "entries": [
                    {
                        "category": "internal_identifier",
                        "scope": "current_tree",
                        "location": "receipt.json:1",
                        "match_hash": tree_hash,
                        "reason": "Reviewed temporary fixture waiver pending synthetic swap",
                        "reviewer": "Riemann",
                    },
                    {
                        "category": "internal_identifier",
                        "scope": "history_and_refs",
                        "location": hist_loc,
                        "match_hash": hist_hash,
                        "reason": "Reviewed initial commit of temporary fixture waiver",
                        "reviewer": "Riemann",
                    },
                ],
            }
            allowlist_text = json.dumps(allowlist_payload, indent=2) + "\n"
            allowlist_p.write_text(allowlist_text, encoding="utf-8")
            plain_sha = hashlib.sha256(agent_val.encode("utf-8")).hexdigest()
            self.assertNotIn(agent_val, allowlist_text)
            self.assertNotIn(plain_sha, allowlist_text)
            git(repo, "add", ".repo-hygiene/privacy-allowlist.json")
            git(repo, "commit", "-m", "add salted pbkdf2 allowlist entries")

            r1 = run_cli("--root", str(repo), "--policy", "public-source", "--json")
            r2 = run_cli("--root", str(repo), "--policy", "public-source", "--json")
            self.assertEqual(r1.returncode, privacy_lint.EXIT_OK, msg=r1.stderr)
            self.assertEqual(r2.returncode, privacy_lint.EXIT_OK, msg=r2.stderr)
            d1 = json.loads(r1.stdout)
            d2 = json.loads(r2.stdout)
            self.assertEqual(d1["key_mode"], "ephemeral")
            self.assertEqual(d2["key_mode"], "ephemeral")
            self.assertTrue(all(f["status"] == "allowlisted" for f in d1["findings"]))
            self.assertTrue(all(f["status"] == "allowlisted" for f in d2["findings"]))
            fp1 = {f["keyed_fingerprint"] for f in d1["findings"]}
            fp2 = {f["keyed_fingerprint"] for f in d2["findings"]}
            self.assertNotEqual(fp1, fp2)

            other_agent = "".join(["agent-", "11223344-5566-7788-99aa-bbccddeeff00"])
            (repo / "receipt.json").write_text(f'{{"verifier": "{other_agent}"}}\n', encoding="utf-8")
            changed = run_cli("--root", str(repo), "--policy", "public-source")
            self.assertEqual(changed.returncode, privacy_lint.EXIT_FINDINGS)
            (repo / "receipt.json").write_text(f'{{"verifier": "{agent_val}"}}\n', encoding="utf-8")

            bad_hashes = [
                f"sha256:{plain_sha}",
                f"pbkdf2-sha256:1000:{'0' * 32}:{'a' * 64}",
                f"hmac-sha256:{'b' * 64}",
            ]
            for idx, bad_hash in enumerate(bad_hashes):
                bad_file = base / f"bad-text-allow-{idx}.json"
                bad_file.write_text(
                    json.dumps(
                        {
                            "schema": privacy_lint.ALLOWLIST_SCHEMA,
                            "entries": [
                                {
                                    "category": "internal_identifier",
                                    "scope": "current_tree",
                                    "location": "receipt.json:1",
                                    "match_hash": bad_hash,
                                    "reason": "Must be rejected by config validation",
                                    "reviewer": "Riemann",
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                bad_res = run_cli(
                    "--root",
                    str(repo),
                    "--policy",
                    "public-source",
                    "--allowlist-file",
                    str(bad_file),
                )
                self.assertEqual(bad_res.returncode, privacy_lint.EXIT_CONFIG_ERROR, msg=f"bad_hash {idx}")

    def test_known_open_incidents_vs_new_pr_findings_and_revocation_proof(self) -> None:
        vals = synthetic_values()
        webhook = vals["webhook_openbot"]
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = init_clean_repo(base, "incident_repo")
            (repo / "legacy.txt").write_text(webhook + "\n", encoding="utf-8")
            git(repo, "add", "legacy.txt")
            git(repo, "commit", "-m", "historical exposure commit")
            exposure_sha = git(repo, "rev-parse", "HEAD").stdout.strip()

            (repo / "legacy.txt").unlink()
            git(repo, "add", "-A")
            git(repo, "commit", "-m", "remove exposed line from latest tree")

            inc_loc = f"commit:{exposure_sha[:12]}:legacy.txt:1"
            inc_hash = privacy_lint.make_salted_match_hash(
                "confirmed_secret",
                "history_and_refs",
                inc_loc,
                webhook,
                iterations=privacy_lint.PBKDF2_MIN_ITERATIONS,
            )
            open_incident = {
                "incident_id": "INC-2026-12-24-SYNTH-WEBHOOK",
                "state": "open",
                "category": "confirmed_secret",
                "scope": "history_and_refs",
                "commit": exposure_sha,
                "location": inc_loc,
                "match_hash": inc_hash,
                "reason": "Known historical webhook exposure awaiting revocation",
                "recorded_by": "Security Reviewer",
            }
            inc_path = repo / ".repo-hygiene" / "privacy-incidents.json"
            inc_path.write_text(
                json.dumps({"schema": privacy_lint.INCIDENTS_SCHEMA, "entries": [open_incident]}, indent=2) + "\n",
                encoding="utf-8",
            )
            git(repo, "add", ".repo-hygiene/privacy-incidents.json")
            git(repo, "commit", "-m", "record open historical incident on target branch")
            base_sha = git(repo, "rev-parse", "HEAD").stdout.strip()

            trusted = base / "trusted"
            shutil.copytree(repo / ".repo-hygiene", trusted / ".repo-hygiene")

            full_res = run_cli(
                "--root",
                str(repo),
                "--config-dir",
                str(trusted),
                "--policy",
                "public-source",
                "--json",
            )
            self.assertEqual(full_res.returncode, privacy_lint.EXIT_FINDINGS)
            full_data = json.loads(full_res.stderr)
            self.assertEqual(full_data["verdict"], "FAIL")
            self.assertEqual(full_data["new_findings"], [])
            self.assertEqual(len(full_data["known_incidents"]), 1)
            self.assertEqual(full_data["known_incidents"][0]["incident_state"], "open")
            self.assertEqual(full_data["known_incidents"][0]["status"], "open_incident")

            git(repo, "checkout", "-b", "clean-pr")
            (repo / "feature.txt").write_text("clean new feature line\n", encoding="utf-8")
            git(repo, "add", "feature.txt")
            git(repo, "commit", "-m", "add clean feature")
            clean_pr = run_cli(
                "--root",
                str(repo),
                "--config-dir",
                str(trusted),
                "--policy",
                "public-source",
                "--base-ref",
                base_sha,
                "--json",
            )
            self.assertEqual(clean_pr.returncode, privacy_lint.EXIT_OK, msg=clean_pr.stderr)
            clean_data = json.loads(clean_pr.stdout)
            self.assertEqual(clean_data["verdict"], "PASS_WITH_OPEN_INCIDENTS")
            self.assertEqual(clean_data["new_findings"], [])
            self.assertEqual(len(clean_data["known_incidents"]), 1)
            for cov in privacy_lint.COVERAGE_KEYS:
                self.assertEqual(clean_data["coverage"][cov]["status"], "SCANNED")

            git(repo, "checkout", "-b", "reintroduce-pr", base_sha)
            (repo / "reintroduced.txt").write_text(webhook + "\n", encoding="utf-8")
            git(repo, "add", "reintroduced.txt")
            git(repo, "commit", "-m", "reintroduce identical blob in PR history")
            (repo / "reintroduced.txt").unlink()
            git(repo, "add", "-A")
            git(repo, "commit", "-m", "delete reintroduced blob before PR head")
            reintro_res = run_cli(
                "--root",
                str(repo),
                "--config-dir",
                str(trusted),
                "--policy",
                "public-source",
                "--base-ref",
                base_sha,
                "--json",
            )
            self.assertEqual(reintro_res.returncode, privacy_lint.EXIT_FINDINGS)
            reintro_data = json.loads(reintro_res.stderr)
            self.assertTrue(
                any(f["origin"] == "new_in_pr" and f["rule_id"] == "webhook_openbot" for f in reintro_data["new_findings"])
            )

            reintro_sha = git(repo, "rev-parse", "HEAD~1").stdout.strip()
            forged_loc = f"commit:{reintro_sha[:12]}:reintroduced.txt:1"
            forged_entry = dict(
                open_incident,
                incident_id="INC-FORGED-BY-PR",
                commit=reintro_sha,
                location=forged_loc,
                match_hash=privacy_lint.make_salted_match_hash(
                    "confirmed_secret",
                    "history_and_refs",
                    forged_loc,
                    webhook,
                    iterations=privacy_lint.PBKDF2_MIN_ITERATIONS,
                ),
            )
            (repo / ".repo-hygiene" / "privacy-incidents.json").write_text(
                json.dumps(
                    {"schema": privacy_lint.INCIDENTS_SCHEMA, "entries": [open_incident, forged_entry]},
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            git(repo, "add", ".repo-hygiene/privacy-incidents.json")
            git(repo, "commit", "-m", "PR attempts to self-record incident in PR head")
            forged_res = run_cli(
                "--root",
                str(repo),
                "--config-dir",
                str(trusted),
                "--policy",
                "public-source",
                "--base-ref",
                base_sha,
            )
            self.assertEqual(forged_res.returncode, privacy_lint.EXIT_FINDINGS)

            git(repo, "checkout", "main")
            git(repo, "branch", "-D", "reintroduce-pr")
            no_proof = dict(open_incident, state="revoked")
            no_proof_file = base / "no-proof.json"
            no_proof_file.write_text(
                json.dumps({"schema": privacy_lint.INCIDENTS_SCHEMA, "entries": [no_proof]}),
                encoding="utf-8",
            )
            r_no_proof = run_cli(
                "--root",
                str(repo),
                "--policy",
                "public-source",
                "--incidents-file",
                str(no_proof_file),
            )
            self.assertEqual(r_no_proof.returncode, privacy_lint.EXIT_CONFIG_ERROR)

            bad_probe = dict(
                open_incident,
                state="revoked",
                revocation_proof={
                    "issuer": "OpenBot",
                    "issuer_state": "disabled",
                    "probe_result": "401 signature refused",
                    "verified_at": "2026-12-24T20:00:00Z",
                    "verified_by": "Security Reviewer",
                    "evidence_ref": "ledger/results/revocation-2026-12-24.md",
                },
            )
            bad_probe_file = base / "bad-probe.json"
            bad_probe_file.write_text(
                json.dumps({"schema": privacy_lint.INCIDENTS_SCHEMA, "entries": [bad_probe]}),
                encoding="utf-8",
            )
            r_bad_probe = run_cli(
                "--root",
                str(repo),
                "--policy",
                "public-source",
                "--incidents-file",
                str(bad_probe_file),
            )
            self.assertEqual(r_bad_probe.returncode, privacy_lint.EXIT_CONFIG_ERROR)

            revoked = dict(
                open_incident,
                state="revoked",
                revocation_proof={
                    "issuer": "OpenBot",
                    "issuer_state": "disabled and rotated",
                    "probe_result": "HTTP 404 Not Found",
                    "verified_at": "2026-12-24T20:00:00Z",
                    "verified_by": "Security Reviewer",
                    "evidence_ref": "ledger/results/revocation-2026-12-24.md",
                },
            )
            revoked_file = base / "revoked.json"
            revoked_file.write_text(
                json.dumps({"schema": privacy_lint.INCIDENTS_SCHEMA, "entries": [revoked]}),
                encoding="utf-8",
            )
            r_revoked = run_cli(
                "--root",
                str(repo),
                "--policy",
                "public-source",
                "--incidents-file",
                str(revoked_file),
                "--json",
            )
            self.assertEqual(r_revoked.returncode, privacy_lint.EXIT_OK, msg=r_revoked.stderr)
            rev_data = json.loads(r_revoked.stdout)
            self.assertEqual(rev_data["known_incidents"][0]["incident_state"], "revoked")
            self.assertEqual(rev_data["known_incidents"][0]["status"], "revoked_incident")

    def test_ci_workflow_trust_boundary_and_no_green_without_scan(self) -> None:
        wf_path = REPO_ROOT / ".github" / "workflows" / "privacy-lint.yml"
        tests_wf_path = REPO_ROOT / ".github" / "workflows" / "privacy-lint-tests.yml"
        wf = wf_path.read_text(encoding="utf-8")
        tests_wf = tests_wf_path.read_text(encoding="utf-8")

        self.assertIn("pull_request_target:", wf)
        self.assertNotIn("\n  pull_request:", wf)
        self.assertIn("contents: read", wf)
        self.assertNotIn(": write", wf)
        self.assertNotIn("secrets.", wf)
        self.assertIn("persist-credentials: false", wf)
        self.assertIn("submodules: false", wf)
        self.assertIn("--config-dir \"$GITHUB_WORKSPACE/trusted\"", wf)
        self.assertIn("--base-ref \"$BASE_SHA\"", wf)
        self.assertIn("NOT SCANNED", wf)
        self.assertIn("exit 3", wf)
        self.assertNotIn("head/tools/", wf)
        self.assertNotIn("unittest", wf)

        self.assertIn("privacy-lint-unit-tests:", tests_wf)
        self.assertNotIn("\n  privacy-lint:", tests_wf)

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
