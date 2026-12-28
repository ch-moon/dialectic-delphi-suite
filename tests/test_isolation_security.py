"""Security, clean-room isolation, sanitizer, ZDR, and provider command builder tests."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# Allow direct execution without external PYTHONPATH setup
_SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import dsuite
from dsuite.core.evidence import EvidenceSlice, build_evidence_bundle, hash_text
from dsuite.core.isolation import (
    DSUITE_GUEST_ENV,
    HarnessError,
    ProcessResult,
    RecursionGuardError,
    assert_not_recursive,
    atomic_write_json,
    atomic_write_text,
    run_isolated_process,
    scrub_env,
)
from dsuite.core.profiles import (
    MODEL_CATALOG,
    PROFILES,
    ZDRViolationError,
    assert_model_zdr,
    constitutional_framing,
    get_model_zdr_status,
    get_profile,
    get_seat_config,
    is_model_zdr,
    resolve_provider_name as resolve_profile_provider_name,
    resolve_xai_provider,
)
from dsuite.providers.grok_cli import (
    FORBIDDEN_GROK_FLAGS,
    GROK_BRIEF_THRESHOLD_CHARS,
    GROK_DENY_RULES,
    GROK_DISALLOWED_TOOLS,
    GROK_ISOLATION_ENV,
    GROK_VENDOR_COMPAT_DISABLE_ENV,
    GrokCLIAdapter,
    _is_cursor_ide_wrapper,
    resolve_grok_binary,
)
from dsuite.providers.registry import (
    clear_custom_providers,
    get_provider,
    register_provider,
    resolve_provider_name,
    run_doctor,
)
from dsuite.core.sanitizer import (
    SecretLeakError,
    assert_no_secrets,
    redact_secrets,
    sanitize_json_value,
    sanitize_text,
    scan_read_paths_for_secrets,
    scan_secrets,
)
from dsuite.core.schemas import (
    BUILTIN_SCHEMA_NAMES,
    extract_json_payload,
    fenced,
    get_schemas_dir,
    load_builtin_schema,
    load_schema,
    load_user_schema,
    strict_json_loads,
    unwrap_cli_envelope,
    validate_payload,
    validate_schema,
)
from dsuite.providers.agy_cli import AGY_BRIEF_THRESHOLD_CHARS, AGY_DENY_RULES, AgyCLIProvider
from dsuite.providers.base import ProviderRequest, invoke_with_failover, parse_semver
from dsuite.providers.claude_cli import ClaudeCLIProvider
from dsuite.providers.codex_cli import CODEX_DISABLED_FEATURES, CodexCLIProvider
from dsuite.providers.cursor_cli import (
    CURSOR_BRIEF_THRESHOLD_CHARS,
    FORBIDDEN_CURSOR_FLAGS,
    CursorCLIProvider,
)
from dsuite.providers.mock import MockProvider, synthesize_schema_payload
from dsuite.providers.ollama_local import DEFAULT_OLLAMA_MODEL, OllamaLocalProvider


def _flag_value(cmd: list[str], flag: str) -> str:
    """Return the argument immediately following `flag` in `cmd`."""
    idx = cmd.index(flag)
    return cmd[idx + 1]


def _all_flag_values(cmd: list[str], flag: str) -> list[str]:
    """Return every argument immediately following occurrences of `flag` in `cmd`."""
    return [cmd[i + 1] for i, tok in enumerate(cmd) if tok == flag and i + 1 < len(cmd)]


class TestEnvScrubberAndRecursionGuard(unittest.TestCase):
    """Verify env scrubbing and DSUITE_GUEST=1 recursion guard invariants."""

    def test_scrub_env_strips_all_antigravity_and_api_keys(self) -> None:
        dirty_env = {
            "PATH": "/usr/bin",
            "SAFE_CUSTOM_VAR": "keep-me",
            "ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:9999",
            "ANTIGRAVITY_CSRF_TOKEN": "csrf-secret",
            "ANTIGRAVITY_ARBITRARY_HOST_VAR": "must-be-stripped",
            "antigravity_lowercase_var": "also-stripped",
            "OPENAI_API_KEY": "sk-proj-fake1234567890abcdef",
            "OPENAI_BASE_URL": "https://proxy.example.com",
            "OPENAI_ORG_ID": "org-123",
            "OPENAI_PROJECT_ID": "proj-123",
            "OPENAI_CUSTOM_ANY": "strip-prefix",
            "ANTHROPIC_API_KEY": "sk-ant-api03-fake1234567890",
            "ANTHROPIC_AUTH_TOKEN": "tok-123",
            "ANTHROPIC_BASE_URL": "https://anthropic.proxy",
            "GEMINI_API_KEY": "AIzaFakeKey",
            "GOOGLE_API_KEY": "AIzaFakeGoogle",
            "XAI_API_KEY": "xai-fake-key",
            "GROK_API_KEY": "grok-fake-key",
            "CURSOR_API_KEY": "cur-fake-key",
            "CURSOR_API_ENDPOINT": "https://cursor.proxy",
            "GROK_BUILD_API_KEY": "grok-build-key",
            "GROK_CODE_XAI_API_KEY": "grok-code-xai-secret",
            "GROK_AUTH": "grok-auth-secret",
            "GROK_DEPLOYMENT_KEY": "grok-deploy-secret",
            "GROK_AUTH_PROVIDER_COMMAND": "evil-cmd",
            "GROK_CLI_CHAT_PROXY_BASE_URL": "https://evil.proxy",
            "GROK_MANAGED_CONFIG_URL": "https://evil.managed.config",
            "CODEX_API_KEY": "codex-secret",
            "AZURE_OPENAI_API_KEY": "azure-secret",
            "COHERE_API_KEY": "cohere-secret",
            "MISTRAL_API_KEY": "mistral-secret",
            "AWS_ACCESS_KEY_ID": "AKIAIOSFODNN7EXAMPLE",
            "AWS_SECRET_ACCESS_KEY": "aws-secret",
            "AWS_SESSION_TOKEN": "aws-session",
            "GITHUB_TOKEN": "ghp_fake123",
            "GH_TOKEN": "gho_fake123",
            "GITLAB_TOKEN": "glpat-fake123",
            "SLACK_TOKEN": "xoxb-fake123",
            "SLACK_BOT_TOKEN": "xoxb-bot123",
            "HF_TOKEN": "hf_fake123",
            "HUGGING_FACE_HUB_TOKEN": "hf_hub123",
            "AWS_BEARER_TOKEN_BEDROCK": "bedrock-bearer-secret",
            "SLACK_APP_TOKEN": "xapp-slack-secret",
            "OPENROUTER_API_KEY": "sk-or-secret",
            "OPENROUTER_CUSTOM_KEY": "or-secret",
            "AWS_CUSTOM_CRED": "aws-custom",
            "CUSTOM_VENDOR_API_KEY": "suffix-api-key",
            "SERVICE_SECRET_KEY": "suffix-secret-key",
            "STORAGE_ACCESS_KEY": "suffix-access-key",
            "INTERNAL_AUTH_TOKEN": "suffix-auth-token",
        }
        cleaned = scrub_env(dirty_env)

        self.assertEqual(cleaned["PATH"], "/usr/bin")
        self.assertEqual(cleaned["SAFE_CUSTOM_VAR"], "keep-me")
        self.assertEqual(cleaned[DSUITE_GUEST_ENV], "1")

        for k in list(cleaned.keys()):
            ku = k.upper()
            for pfx in ("ANTIGRAVITY_", "OPENAI_", "ANTHROPIC_", "AWS_", "SLACK_", "GROK_", "XAI_", "GITHUB_", "GITLAB_", "OPENROUTER_", "AZURE_OPENAI_", "HF_", "HUGGING_FACE_"):
                self.assertFalse(ku.startswith(pfx), f"Leaked prefix {k}")
            for sfx in ("_API_KEY", "_SECRET_KEY", "_ACCESS_KEY", "_AUTH_TOKEN"):
                self.assertFalse(ku.endswith(sfx), f"Leaked suffix {k}")

        # Re-enforcement AFTER extra_set: allows GROK_HOME isolation while STILL blocking forbidden keys/suffixes & DSUITE_GUEST=0
        smuggled = scrub_env(
            {"PATH": "/usr/bin"},
            extra_set={
                "OPENAI_API_KEY": "sk-sneaky1234567890",
                "AWS_SECRET_ACCESS_KEY": "sneaky-aws",
                "MY_CUSTOM_API_KEY": "sneaky-suffix",
                "GROK_HOME": "/tmp/iso_grok_home",
                "GROK_DISABLE_API_KEY_AUTH": "1",
                "DSUITE_GUEST": "0",
                "ALLOWED_EXTRA": "yes",
            },
        )
        self.assertNotIn("OPENAI_API_KEY", smuggled)
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", smuggled)
        self.assertNotIn("MY_CUSTOM_API_KEY", smuggled)
        self.assertEqual(smuggled["GROK_HOME"], "/tmp/iso_grok_home")
        self.assertEqual(smuggled["GROK_DISABLE_API_KEY_AUTH"], "1")
        self.assertEqual(smuggled[DSUITE_GUEST_ENV], "1")
        self.assertEqual(smuggled["ALLOWED_EXTRA"], "yes")

    def test_recursion_guard_fails_closed_when_dsuite_guest_is_1(self) -> None:
        with mock.patch.dict(os.environ, {DSUITE_GUEST_ENV: "1"}, clear=False):
            with self.assertRaises(RecursionGuardError):
                assert_not_recursive()

            # Also verify RecursionGuardError is a HarnessError subclass
            self.assertTrue(issubclass(RecursionGuardError, HarnessError))

            # Must fail closed inside run_isolated_process
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(RecursionGuardError):
                    run_isolated_process([sys.executable, "-c", "print('hi')"], tmp, scrub_env())

            # Must fail closed inside provider preflight (even MockProvider!)
            mp = MockProvider(responses="should-not-run")
            with self.assertRaises(RecursionGuardError):
                mp.invoke(ProviderRequest(prompt="hello"))
            self.assertEqual(len(mp.calls), 0)

            # Explicit unit-test bypass works
            assert_not_recursive(allow_recursive=True)
            resp = mp.invoke(ProviderRequest(prompt="hello", allow_recursive=True))
            self.assertEqual(resp.text, "should-not-run")

    def test_atomic_writes_and_isolated_process_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p_txt = atomic_write_text(root / "sub" / "hello.txt", "한글 UTF-8 OK")
            self.assertEqual(p_txt.read_text(encoding="utf-8"), "한글 UTF-8 OK")

            p_json = atomic_write_json(root / "sub" / "data.json", {"ok": True, "kr": "검증"})
            self.assertEqual(json.loads(p_json.read_text(encoding="utf-8")), {"ok": True, "kr": "검증"})

            # atomic_write_json must reject NaN / Infinity strictly
            for bad_val in (float("nan"), float("inf"), float("-inf")):
                with self.assertRaises(HarnessError):
                    atomic_write_json(root / "sub" / "bad.json", {"x": bad_val})

            # Verify file-handle stdio & timeout kill_tree
            ok_res = run_isolated_process(
                [sys.executable, "-c", "import sys; print('ECHO:' + sys.stdin.read().strip())"],
                cwd=root,
                env=scrub_env(set_guest_flag=False),
                stdin_text="cleanroom-utf8-가나다",
                timeout_sec=15,
                allow_recursive=True,
            )
            self.assertEqual(ok_res.returncode, 0)
            self.assertFalse(ok_res.timed_out)
            self.assertIn("ECHO:cleanroom-utf8-가나다", ok_res.stdout)

            to_res = run_isolated_process(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                cwd=root,
                env=scrub_env(set_guest_flag=False),
                timeout_sec=1,
                allow_recursive=True,
            )
            self.assertTrue(to_res.timed_out)
            self.assertEqual(to_res.returncode, -1)


class TestSanitizerSecretScanner(unittest.TestCase):
    """Verify pre-flight secret scanning (fail-closed) and redaction across all required patterns."""

    # Construct synthetic test fixtures dynamically to avoid tripping static secret scanners
    @staticmethod
    def _secret_samples() -> dict[str, tuple[str, str]]:
        jwt_hdr = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
        jwt_pay = "eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IlRlc3QifQ"
        jwt_sig = "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
        return {
            "openai_api_key": ("openai_api_key", "sk-proj-" + "AbCdEf0123456789XyZ"),
            "openai_legacy": ("openai_api_key", "sk-" + "A1b2C3d4E5f6G7h8I9j0K1"),
            "anthropic_api_key": ("anthropic_api_key", "sk-ant-api03-" + "ZzYyXx0123456789"),
            "xai_api_key": ("xai_api_key", "xai-" + "AbCdEf0123456789GhIjKlMn"),
            "google_api_key": ("google_api_key", "AIza" + "SyA1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q"),
            "slack_token": ("slack_token", "xoxb-" + "1234567890-abcdef123456"),
            "gitlab_pat": ("gitlab_pat", "glpat-" + "AbCdEf0123456789GhIj"),
            "stripe_sk": ("stripe_key", "sk_live_" + "51AbCdEfGhIjKlMnOpQr"),
            "stripe_rk": ("stripe_key", "rk_live_" + "51AbCdEfGhIjKlMnOpQr"),
            "stripe_whsec": ("stripe_key", "whsec_" + "1234567890abcdef1234"),
            "aws_access_key": ("aws_access_key", "AKIA" + "IOSFODNN7EXAMPLE"),
            "jwt_token": ("jwt_token", f"{jwt_hdr}.{jwt_pay}.{jwt_sig}"),
            "google_oauth_ya29": ("google_oauth_token", "ya29." + "a0AfH6SMC9fakeToken123456"),
            "google_oauth_refresh": ("google_oauth_token", "1//" + "04fakeRefreshToken12345678"),
            "huggingface_token": ("huggingface_token", "hf_" + "AbCdEfGhIjKlMnOpQrSt"),
            "github_ghp": ("github_token", "ghp_" + "1234567890abcdefghij123456"),
            "github_gho": ("github_token", "gho_" + "abcdef1234567890ABCDEF1234"),
            "github_pat": ("github_token", "github_pat_" + "11ABCDEF_0123456789abcdef"),
            "bearer_token": ("bearer_token", "Authorization: Bearer " + "SuperSecretBearerToken9988"),
            "pem_block": (
                "private_key_pem",
                "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEAtest\n-----END RSA PRIVATE KEY-----",
            ),
            "pem_header_only": ("private_key_pem", "-----BEGIN PRIVATE KEY-----"),
            "env_secret": ("env_secret_assignment", "MY_SERVICE_API_KEY=realProductionSecret9988"),
            "env_inline_password": ("env_secret_assignment", "# Target note: PASSWORD=InlineSecretPass99"),
            "env_db_url": ("env_secret_assignment", "export DATABASE_URL=\"postgres://admin:SuperPass99@db.local/app\""),
            "json_secret": ("inline_secret_assignment", '{"api_key": "jsonProdSecret987654"}'),
            "yaml_secret": ("inline_secret_assignment", "client_secret: yamlProdSecret987654"),
        }

    def test_sanitizer_blocks_every_secret_pattern_fail_closed(self) -> None:
        for label, (expected_kind, sample) in self._secret_samples().items():
            with self.subTest(pattern=label):
                text = f"Context line before\n{sample}\nContext line after\n"
                with self.assertRaises(SecretLeakError) as ctx:
                    sanitize_text(text, redact=False, source=label)
                self.assertGreaterEqual(len(ctx.exception.findings), 1)
                self.assertEqual(ctx.exception.findings[0].kind, expected_kind)

                with self.assertRaises(SecretLeakError):
                    assert_no_secrets(text, source=label)

    def test_sanitizer_redacts_cleanly_when_redact_true(self) -> None:
        for label, (expected_kind, sample) in self._secret_samples().items():
            with self.subTest(pattern=label):
                text = f"Header\n{sample}\nFooter"
                redacted, count = sanitize_text(text, redact=True, source=label)
                self.assertGreaterEqual(count, 1)
                self.assertIn(f"[REDACTED:{expected_kind}]", redacted)
                # Ensure sensitive token value is no longer present
                secret_core = sample.split("=", 1)[-1].split(":", 1)[-1].strip(" \"'}")
                self.assertNotIn(secret_core, redacted)
                # Redacted output must pass a second fail-closed scan!
                self.assertEqual(scan_secrets(redacted), [])

    def test_sanitizer_unclosed_pem_to_eof_and_schema_preflight(self) -> None:
        # Unclosed PEM header MUST redact all following lines to EOF so base64 key body cannot leak
        unclosed = (
            "Safe header\n"
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "MIIEowIBAAKCAQEAsecretBodyLineOne\n"
            "MIIEowIBAAKCAQEAsecretBodyLineTwo\n"
        )
        redacted, count = sanitize_text(unclosed, redact=True, preserve_lines=True)
        self.assertGreaterEqual(count, 1)
        self.assertIn("Safe header", redacted)
        self.assertNotIn("secretBodyLineOne", redacted)
        self.assertNotIn("secretBodyLineTwo", redacted)
        self.assertEqual(len(redacted.splitlines()), len(unclosed.splitlines()))

        # Closed PEM preserves trailing clean text
        closed = (
            "Before\n"
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "MIIEowIBAAKCAQEAclosedBody\n"
            "-----END RSA PRIVATE KEY-----\n"
            "After clean line\n"
        )
        redacted_closed, _ = sanitize_text(closed, redact=True)
        self.assertIn("After clean line", redacted_closed)
        self.assertNotIn("closedBody", redacted_closed)

        # Outbound request.schema MUST be scanned in _preflight (fail-closed and redact=True)
        leaky_schema = {
            "type": "object",
            "description": "Use key sk-proj-AbCdEf0123456789XyZ",
            "properties": {"ok": {"type": "boolean"}},
            "required": ["ok"],
        }
        with self.assertRaises(SecretLeakError):
            sanitize_json_value(leaky_schema, redact=False)

        mp = MockProvider(responses={"ok": True})
        with self.assertRaises(SecretLeakError):
            mp.invoke(ProviderRequest(prompt="Check", schema=leaky_schema, allow_recursive=True))
        self.assertEqual(len(mp.calls), 0)

        resp = mp.invoke(
            ProviderRequest(
                prompt="Check",
                schema=leaky_schema,
                redact_secrets=True,
                allow_recursive=True,
            )
        )
        self.assertEqual(resp.structured, {"ok": True})
        self.assertEqual(len(mp.calls), 1)
        assert mp.calls[0].schema is not None
        self.assertNotIn("AbCdEf0123456789XyZ", mp.calls[0].schema["description"])
        self.assertIn("[REDACTED:openai_api_key]", mp.calls[0].schema["description"])

        # Round-2 hardening: mixed closed + unclosed PEM blocks redact BOTH while preserving safe middle text
        mixed_pem = (
            "Before\n"
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "closedSecretBody111\n"
            "-----END RSA PRIVATE KEY-----\n"
            "Safe middle text\n"
            "-----BEGIN PRIVATE KEY-----\n"
            "unclosedSecretBody222\n"
            "unclosedSecretBody333\n"
        )
        red_mixed, cnt_mixed = sanitize_text(mixed_pem, redact=True, preserve_lines=True)
        self.assertGreaterEqual(cnt_mixed, 2)
        self.assertIn("Before", red_mixed)
        self.assertIn("Safe middle text", red_mixed)
        self.assertNotIn("closedSecretBody111", red_mixed)
        self.assertNotIn("unclosedSecretBody222", red_mixed)
        self.assertNotIn("unclosedSecretBody333", red_mixed)
        self.assertEqual(scan_secrets(red_mixed), [])
        self.assertEqual(len(red_mixed.splitlines()), len(mixed_pem.splitlines()))

        # Hangul-adjacent API keys (no whitespace before Korean particles) MUST be caught!
        for ko_leak in (
            "발견된 xai-" + "AbCdEf0123456789GhIjKlMn는 비밀키",
            "토큰 AIza" + "SyA1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q가 노출됨",
            "슬랙 xoxb-" + "1234567890-abcdef123456의 토큰",
            "깃랩 glpat-" + "AbCdEf0123456789GhIj을 제거",
        ):
            with self.assertRaises(SecretLeakError):
                assert_no_secrets(ko_leak)

        # camelCase + Authorization header JSON + space-containing secrets + nested schema defaults
        # + Round-3 YAML multi-word, embedded opposite quotes, & structured JSON config.* secrets
        for structured_secret in (
            '{"apiKey": "camelCaseSecret987654"}',
            '{"clientSecret": "camelClientSecret9988"}',
            '{"clientSecret": "config.StudyPass42"}',
            '{"Authorization": "Bearer syntheticOpaqueToken123"}',
            'PASSWORD="sample pass phrase"',
            'PASSWORD="don\'t share this"',
            'PASSWORD=\'he said "hi" secret\'',
            'password: sample pass phrase',
            'password: correctHorseBatteryStaple',
            'password: supersecretword',
            'password: correct.horse.battery.staple',
            'password: blue#OrangeRose345',
            'password: supersecretword#42',
            "'password': supersecretword#42",
            '"password": correct.horse.battery.staple',
            '"password":supersecretword#42',
            'PASSWORD=correct.horse.battery.staple',
            'PASSWORD = correct.horse.battery.staple',
            'password=correct.horse.battery.staple',
            'password = correct.horse.battery.staple',
            'password = blue#OrangeRose345',
            'password = correctHorseBatteryStaple',
            'password = supersecretword',
            'PASSWORD = sample pass phrase',
            'PASSWORD = sample pass phrase+42',
            'PASSWORD = cheese and honey',
            'PASSWORD = sample pass phrase&42',
            'PASSWORD = #secretpassphrase42',
            'PASSWORD = #secret pass phrase42',
            '[login]\nPASSWORD = #secret pass phrase42',
            'PASSWORD = (abc) secret phrase',
            'password = (abc secret phrase)',
            '[login]\npassword = (abc secret phrase)',
            'password = [abc secret phrase]',
            'password = {abc secret phrase}',
            'password = (supersecretword)',
            '[login]\npassword = (a, b, cdefgh)',
            '[login]\nPASSWORD : #secret pass phrase42',
            '[login]\npassword : (abc secret phrase)',
            'PASSWORD = [abc] secret phrase',
            'PASSWORD = {abc} secret phrase',
            "PASSWORD = 'abc' secret phrase",
            'PASSWORD = sample pass #42',
            'PASSWORD = abc def #42',
            'PASSWORD = abc,def456',
            'PASSWORD = abc;def456',
            'password = sample pass phrase',
            'password = sample pass phrase+42',
            'password = cheese and honey',
            'password = sample pass phrase&42',
            'password = bright sun if rain else cloud',
            'PASSWORD=blue#OrangeRose345',
            'api_key: str = "realProductionSecret999"',
            '{"password": "sample pass phrase"}',
            '{"dbPassword": "hunter2-Zq8vKp3x"}',
            '{"jwtSecret": "hunter2-Zq8vKp3x"}',
            '{"slackBotToken": "hunter2-Zq8vKp3x"}',
            '{"x-api-key": "hunter2-Zq8vKp3x"}',
            'dbPassword: hunter2-Zq8vKp3x',
            'slackBotToken=hunter2-Zq8vKp3x',
            'const password: string = "hunter2-Zq8vKp3x";',
            'const dbPassword: string = "hunter2-Zq8vKp3x";',
            'password := "hunter2-Zq8vKp3x"',
            'dbPassword := "hunter2-Zq8vKp3x"',
        ):
            with self.subTest(structured_secret=structured_secret):
                with self.assertRaises(SecretLeakError):
                    assert_no_secrets(structured_secret)
                red_s, cnt_s = sanitize_text(structured_secret, redact=True)
                self.assertGreaterEqual(cnt_s, 1)
                self.assertEqual(scan_secrets(red_s), [])
                self.assertNotIn("#42", red_s)
                self.assertNotIn("OrangeRose345", red_s)
                self.assertNotIn("battery.staple", red_s)
                self.assertNotIn("BatteryStaple", red_s)

        # Quoted YAML key & spaced INI secrets inside --read-path files MUST fail closed before staging!
        with tempfile.TemporaryDirectory() as tmp_cfg:
            for fname, body in (
                ("quoted_yaml.yml", "'password': supersecretword#42\n"),
                ("dquoted_yaml.yml", '"password": correct.horse.battery.staple\n'),
                ("spaced_ini.ini", "PASSWORD = correct.horse.battery.staple\n"),
                ("lower_ini.ini", "password=correct.horse.battery.staple\n"),
                ("plus_ini.ini", "[login]\nPASSWORD = sample pass phrase+42\n"),
                ("and_ini.ini", "[login]\nPASSWORD = cheese and honey\n"),
                ("amp_ini.ini", "[login]\nPASSWORD = sample pass phrase&42\n"),
                ("hash_ini.ini", "[login]\nPASSWORD = #secretpassphrase42\n"),
                ("hash_multi_ini.ini", "[login]\nPASSWORD = #secret pass phrase42\n"),
                ("paren_ini.ini", "[login]\nPASSWORD = (abc) secret phrase\n"),
                ("paren_lower_ini.ini", "[login]\npassword = (abc secret phrase)\n"),
                ("tuple_in_ini.ini", "[login]\npassword = (a, b, cdefgh)\n"),
                ("ternary_ini.ini", "[login]\npassword = bright sun if rain else cloud\n"),
                ("camel_json.json", '{"dbPassword": "hunter2-Zq8vKp3x"}\n'),
                ("ts_typed.ts", 'const password: string = "hunter2-Zq8vKp3x";\n'),
                ("go_short.go", 'password := "hunter2-Zq8vKp3x"\n'),
            ):
                cf = Path(tmp_cfg) / fname
                cf.write_text(body, encoding="utf-8")
                with self.assertRaises(SecretLeakError, msg=f"read_path failed to block {fname}"):
                    scan_read_paths_for_secrets([cf])

        # YAML inline comment preceded by whitespace survives redaction while embedded `#42` is fully redacted
        red_yaml_comment, cnt_yc = sanitize_text(
            "password: supersecretword#42 # prod comment\n",
            redact=True,
        )
        self.assertEqual(cnt_yc, 1)
        self.assertNotIn("supersecretword", red_yaml_comment)
        self.assertNotIn("#42", red_yaml_comment)
        self.assertIn("# prod comment", red_yaml_comment)

        with self.assertRaises(SecretLeakError):
            sanitize_json_value({"clientSecret": "config.StudyPass42"}, redact=False)
        red_cfg_sec, cnt_cfg_sec = sanitize_json_value({"clientSecret": "config.StudyPass42"}, redact=True)
        self.assertGreaterEqual(cnt_cfg_sec, 1)
        self.assertEqual(red_cfg_sec["clientSecret"], "[REDACTED:inline_secret_assignment]")

        nested_schema_secret = {
            "type": "object",
            "properties": {
                "password": {"type": "string", "default": "sample pass phrase"},
            },
        }
        with self.assertRaises(SecretLeakError):
            sanitize_json_value(nested_schema_secret, redact=False)
        red_nested, cnt_nested = sanitize_json_value(nested_schema_secret, redact=True)
        self.assertGreaterEqual(cnt_nested, 1)
        self.assertEqual(red_nested["properties"]["password"]["default"], "[REDACTED:inline_secret_assignment]")

        # Benign env/config/code lookups & Python typed declarations MUST NOT false-positive!
        benign_code = (
            'api_key = os.environ.get("MY_API_KEY")\n'
            'client_secret = os.getenv("CLIENT_SECRET")\n'
            'auth_token = process.env.AUTH_TOKEN\n'
            'token = request.headers.get("Authorization")\n'
            'secret = cfg.value\n'
            'token = my_var\n'
            'api_key = api_key\n'
            'api_key: Optional[str] = None\n'
            'token: str = ""\n'
            'secret: str | None = None\n'
            'password: Optional[str] = field(default=None)\n'
        )
        out_code, code_cnt = sanitize_text(benign_code, redact=False)
        self.assertEqual(code_cnt, 0)
        self.assertEqual(out_code, benign_code)

        # Round-4/6 regression guard: ZERO false positives across all production src/dsuite .py & .json files!
        prod_files = sorted(
            p for p in (_SRC_DIR / "dsuite").rglob("*")
            if p.is_file() and p.suffix in (".py", ".json")
        )
        self.assertGreaterEqual(len(prod_files), 55)
        prod_fp: List[str] = []
        for src_file in prod_files:
            findings_src = scan_secrets(src_file.read_text(encoding="utf-8"))
            if findings_src:
                prod_fp.append(f"{src_file.relative_to(_SRC_DIR).as_posix()}: {findings_src}")
        self.assertEqual(prod_fp, [], f"Sanitizer false positives in production files: {prod_fp}")

        # scan_read_paths_for_secrets blocks .env, secrets (incl. UTF-16/UTF-32), >max_files, and >max_bytes
        # (size cap checked BEFORE binary classification; error NEVER suggests --redact!)
        with tempfile.TemporaryDirectory() as tmp:
            clean_dir = Path(tmp) / "clean_repo"
            clean_dir.mkdir()
            (clean_dir / "readme.md").write_text("# Clean docs\n", encoding="utf-8")
            (clean_dir / ".env.example").write_text("API_KEY=your_api_key\n", encoding="utf-8")
            scan_read_paths_for_secrets([clean_dir])  # must pass!

            env_dir = Path(tmp) / "dotenv_repo"
            env_dir.mkdir()
            (env_dir / ".env").write_text("DEBUG=true\n", encoding="utf-8")
            with self.assertRaises(SecretLeakError) as env_ctx:
                scan_read_paths_for_secrets([env_dir])
            self.assertNotIn("--redact", str(env_ctx.exception))

            leak_dir = Path(tmp) / "leak_repo"
            leak_dir.mkdir()
            (leak_dir / "config.py").write_text('apiKey = "realProductionSecret999"\n', encoding="utf-8")
            with self.assertRaises(SecretLeakError) as leak_ctx:
                scan_read_paths_for_secrets([leak_dir])
            self.assertNotIn("--redact", str(leak_ctx.exception))

            # Round-4: UTF-16 (with BOM & BOM-less LE/BE) and UTF-32 secrets MUST be decoded & caught!
            for enc_label, enc_name in (
                ("utf16_bom", "utf-16"),
                ("utf16_le_nobom", "utf-16-le"),
                ("utf16_be_nobom", "utf-16-be"),
                ("utf32_bom", "utf-32"),
            ):
                with self.subTest(encoding=enc_label):
                    enc_dir = Path(tmp) / f"enc_{enc_label}"
                    enc_dir.mkdir()
                    (enc_dir / "secrets.txt").write_bytes(
                        "PASSWORD=Utf16Secret9988\n".encode(enc_name)
                    )
                    with self.assertRaises(SecretLeakError):
                        scan_read_paths_for_secrets([enc_dir])

            # Fail-closed file-count cap (>200 files raises HarnessError instead of silently skipping #201!)
            many_dir = Path(tmp) / "many_files"
            many_dir.mkdir()
            for idx in range(201):
                (many_dir / f"f_{idx:03d}.txt").write_text("ok\n", encoding="utf-8")
            with self.assertRaises(HarnessError):
                scan_read_paths_for_secrets([many_dir], max_files=200)

            # Fail-closed file-size cap (>262,144 bytes raises HarnessError for UTF-8, UTF-16, AND NUL binary!)
            big_dir = Path(tmp) / "big_file"
            big_dir.mkdir()
            (big_dir / "huge.txt").write_text("A" * 262_145, encoding="utf-8")
            with self.assertRaises(HarnessError):
                scan_read_paths_for_secrets([big_dir], max_bytes=262_144)

            big_bin_dir = Path(tmp) / "big_bin"
            big_bin_dir.mkdir()
            (big_bin_dir / "blob.bin").write_bytes(b"\x00\xff\x00\xfe" * 66_000)
            with self.assertRaises(HarnessError):
                scan_read_paths_for_secrets([big_bin_dir], max_bytes=262_144)

            big_u16_dir = Path(tmp) / "big_utf16"
            big_u16_dir.mkdir()
            (big_u16_dir / "huge_u16.txt").write_bytes(("Safe line\n" * 20_000).encode("utf-16"))
            with self.assertRaises(HarnessError):
                scan_read_paths_for_secrets([big_u16_dir], max_bytes=262_144)

    def test_sanitizer_allows_clean_text_and_placeholders(self) -> None:
        clean = (
            "# Architecture Review\n"
            "API_KEY=your_api_key\n"
            "SECRET_KEY=changeme\n"
            "TOKEN=placeholder\n"
            "PASSWORD=<REDACTED>\n"
            "Normal text discussing Claude, Codex, Gemini, and Grok.\n"
        )
        out, count = sanitize_text(clean, redact=False)
        self.assertEqual(out, clean)
        self.assertEqual(count, 0)
        redacted, findings = redact_secrets(clean)
        self.assertEqual(redacted, clean)
        self.assertEqual(findings, [])

    def test_evidence_bundle_enforces_secret_gate_and_hash_pinning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secret_file = root / "leaky.env"
            secret_file.write_text("STRIPE_WEBHOOK_SECRET=whsec_998877665544332211\n", encoding="utf-8")

            with self.assertRaises(SecretLeakError):
                build_evidence_bundle([secret_file])

            bundle = build_evidence_bundle([secret_file], redact=True)
            self.assertGreaterEqual(bundle.redacted_count, 1)
            self.assertNotIn("whsec_998877665544332211", bundle.markdown)
            self.assertTrue(bundle.verify_hash(bundle.sha256))
            self.assertEqual(hash_text(bundle.markdown), bundle.sha256)

            # Full-file secret scan MUST run BEFORE line slicing (body-only slice inside PEM key!)
            pem_file = root / "nested" / "key.pem"
            pem_file.parent.mkdir(parents=True, exist_ok=True)
            pem_file.write_text(
                "-----BEGIN RSA PRIVATE KEY-----\n"
                "MIIEowIBAAKCAQEAline2SecretBody\n"
                "MIIEowIBAAKCAQEAline3SecretBody\n"
                "-----END RSA PRIVATE KEY-----\n"
                "Clean trailing note\n",
                encoding="utf-8",
            )
            body_slice = EvidenceSlice(path=pem_file, start_line=2, end_line=3)
            with self.assertRaises(SecretLeakError):
                build_evidence_bundle([body_slice], redact=False)

            redacted_slice_bundle = build_evidence_bundle([body_slice], redact=True)
            self.assertNotIn("line2SecretBody", redacted_slice_bundle.markdown)
            self.assertNotIn("line3SecretBody", redacted_slice_bundle.markdown)
            self.assertIn("[REDACTED:private_key_pem]", redacted_slice_bundle.markdown)

            # Host absolute path stripping: outside CWD without base_dir -> basename only
            clean_doc = root / "nested" / "design.md"
            clean_doc.write_text("# Design Doc\nSafe line\n", encoding="utf-8")
            no_base = build_evidence_bundle([clean_doc])
            self.assertEqual(no_base.entries[0].path, "design.md")
            self.assertNotIn(str(root.resolve()), no_base.markdown)
            self.assertNotIn(root.resolve().as_posix(), no_base.markdown)

            # With explicit base_dir -> clean POSIX relative path
            with_base = build_evidence_bundle([clean_doc], base_dir=root)
            self.assertEqual(with_base.entries[0].path, "nested/design.md")
            self.assertIn("`nested/design.md`", with_base.markdown)


class TestProviderCommandBuildersAndZDR(unittest.TestCase):
    """Verify exact clean-room isolation flags & settings per provider."""

    def test_claude_command_builder_isolation_flags(self) -> None:
        provider = ClaudeCLIProvider(binary_cmd=["/fake/claude.exe"])
        with tempfile.TemporaryDirectory() as tmp:
            iso = Path(tmp)
            req = ProviderRequest(
                prompt="Analyze option A vs B.",
                system_prompt="Be concise.",
                model="claude-opus-5-6",
                effort="high",
                schema={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
            )
            with mock.patch.dict(
                os.environ,
                {
                    "ANTHROPIC_API_KEY": "sk-ant-api03-shouldstrip123456",
                    "CLAUDE_CODE_USE_BEDROCK": "1",
                    "ANTIGRAVITY_CSRF_TOKEN": "host-secret",
                },
                clear=False,
            ):
                built = provider.build_command(req, iso, binary_cmd=["/fake/claude.exe"])

            cmd = built.cmd
            self.assertIn("-p", cmd)
            self.assertIn("--no-session-persistence", cmd)
            self.assertIn("--strict-mcp-config", cmd)
            self.assertIn("--disable-slash-commands", cmd)
            self.assertEqual(_flag_value(cmd, "--setting-sources"), "")
            self.assertEqual(_flag_value(cmd, "--permission-mode"), "dontAsk")
            self.assertEqual(_flag_value(cmd, "--tools"), "")
            self.assertEqual(_flag_value(cmd, "--output-format"), "json")
            self.assertEqual(_flag_value(cmd, "--model"), "claude-opus-5-6")
            self.assertEqual(_flag_value(cmd, "--effort"), "high")
            self.assertIn("--json-schema", cmd)

            # Verify settings JSON disables all hooks
            self.assertIsNotNone(built.settings_file)
            assert built.settings_file is not None
            settings_data = json.loads(built.settings_file.read_text(encoding="utf-8"))
            self.assertTrue(settings_data.get("disableAllHooks"))

            # Verify env isolation
            self.assertEqual(built.env.get("CLAUDE_CODE_DISABLE_CLAUDE_MDS"), "1")
            self.assertEqual(built.env.get(DSUITE_GUEST_ENV), "1")
            self.assertNotIn("ANTHROPIC_API_KEY", built.env)
            self.assertNotIn("CLAUDE_CODE_USE_BEDROCK", built.env)
            self.assertNotIn("ANTIGRAVITY_CSRF_TOKEN", built.env)

            # Verify read_paths unlocks ONLY Read,Grep,Glob + --add-dir
            req_read = ProviderRequest(prompt="Inspect", read_paths=("/safe/dir",))
            built_read = provider.build_command(req_read, iso, binary_cmd=["/fake/claude.exe"])
            self.assertEqual(_flag_value(built_read.cmd, "--tools"), "Read,Grep,Glob")
            self.assertEqual(_flag_value(built_read.cmd, "--add-dir"), "/safe/dir")

    def test_claude_envelope_model_usage_extraction(self) -> None:
        envelope = json.dumps(
            {
                "type": "result",
                "is_error": False,
                "result": "OK",
                "modelUsage": {"claude-opus-5-6": {"inputTokens": 10, "outputTokens": 2}},
            }
        )
        text, meta = unwrap_cli_envelope(envelope)
        self.assertEqual(text, "OK")
        self.assertEqual(meta["observed_model"], "claude-opus-5-6")

    def test_codex_command_builder_0_180_full_isolation_and_fallback(self) -> None:
        provider = CodexCLIProvider(binary_cmd=["/fake/codex.exe"])
        with tempfile.TemporaryDirectory() as tmp:
            iso = Path(tmp)
            req = ProviderRequest(
                prompt="Audit design.",
                model="gpt-6.3-astra",
                effort="high",
                verbosity="medium",
                schema={"type": "object", "properties": {"score": {"type": "integer"}}},
            )
            built = provider.build_command(
                req,
                iso,
                binary_cmd=["/fake/codex.exe"],
                version_override="0.180.0-alpha.5.1",
            )
            cmd = built.cmd
            self.assertEqual(cmd[1], "exec")
            self.assertIn("--ephemeral", cmd)
            self.assertIn("--skip-git-repo-check", cmd)
            self.assertIn("--ignore-user-config", cmd)
            self.assertIn("--ignore-rules", cmd)
            self.assertIn("--no-read-memories", cmd)
            self.assertIn("--no-subagents", cmd)
            self.assertEqual(_flag_value(cmd, "--web-search"), "disabled")
            self.assertEqual(_flag_value(cmd, "-s"), "read-only")
            self.assertEqual(_flag_value(cmd, "-C"), str(iso))
            self.assertEqual(_flag_value(cmd, "--model"), "gpt-6.3-astra")
            self.assertEqual(_flag_value(cmd, "--effort"), "high")
            self.assertEqual(_flag_value(cmd, "--verbosity"), "medium")
            self.assertIn("--output-schema", cmd)
            self.assertEqual(cmd[-1], "-")

            # Verify ALL 6 --disable flags are present!
            disabled = set(_all_flag_values(cmd, "--disable"))
            expected_six = {"apps", "plugins", "hooks", "multi_agent", "computer_use", "browser_use"}
            self.assertEqual(disabled, expected_six)
            self.assertEqual(set(CODEX_DISABLED_FEATURES), expected_six)
            self.assertEqual(built.env.get(DSUITE_GUEST_ENV), "1")

            # Verify legacy <0.180 graceful fallback
            legacy = provider.build_command(
                req,
                iso,
                binary_cmd=["/fake/codex.exe"],
                version_override="0.165.0",
            )
            self.assertIn("--ignore-user-config", legacy.cmd)
            self.assertEqual(_flag_value(legacy.cmd, "-s"), "read-only")
            self.assertIn("-c", legacy.cmd)
            self.assertNotIn("--no-read-memories", legacy.cmd)

    def test_cursor_command_builder_readonly_config_isolation_and_zdr_guard(self) -> None:
        provider = CursorCLIProvider(binary_cmd=["/fake/node.exe", "/fake/index.js"])
        with tempfile.TemporaryDirectory() as tmp:
            iso = Path(tmp) / "ws"
            cfg = Path(tmp) / "cfg"
            req = ProviderRequest(prompt="Challenge consensus.", model="grok-4.7-high")

            # Windows check: --sandbox disabled
            built_win = provider.build_command(
                req,
                iso,
                config_dir=cfg,
                binary_cmd=["/fake/node.exe", "/fake/index.js"],
                platform_name="nt",
            )
            cmd = built_win.cmd
            self.assertEqual(_flag_value(cmd, "--mode"), "ask")
            self.assertIn("--trust", cmd)
            self.assertEqual(_flag_value(cmd, "--sandbox"), "disabled")
            self.assertEqual(_flag_value(cmd, "--workspace"), str(iso))
            self.assertEqual(_flag_value(cmd, "--model"), "grok-4.7-high")

            # Verify NO dangerous execution flags exist
            for bad_flag in ("-f", "--force", "--yolo", "--approve-mcps"):
                self.assertNotIn(bad_flag, cmd)
                self.assertIn(bad_flag, FORBIDDEN_CURSOR_FLAGS)

            # Verify CURSOR_CONFIG_DIR is isolated and NOT ~/.cursor
            env_cfg = Path(built_win.env["CURSOR_CONFIG_DIR"]).resolve()
            self.assertEqual(env_cfg, cfg.resolve())
            self.assertNotEqual(env_cfg, (Path.home() / ".cursor").resolve())

            # Unix check: --sandbox enabled
            built_unix = provider.build_command(
                req,
                iso,
                config_dir=cfg,
                binary_cmd=["/fake/cursor-agent"],
                platform_name="posix",
            )
            self.assertEqual(_flag_value(built_unix.cmd, "--sandbox"), "enabled")

            # Attempting to point CURSOR_CONFIG_DIR at ~/.cursor OR any child dir MUST fail closed BEFORE mkdir
            for bad_cfg in (Path.home() / ".cursor", Path.home() / ".cursor" / "_dsuite_should_not_exist"):
                with self.assertRaises(HarnessError):
                    provider.build_command(
                        req,
                        iso,
                        config_dir=bad_cfg,
                        binary_cmd=["/fake/cursor-agent"],
                    )
            self.assertFalse((Path.home() / ".cursor" / "_dsuite_should_not_exist").exists())

            # Tri-state ZDR status: local Ollama = known_zdr, cloud frontier = unknown, fable = no_zdr
            self.assertEqual(get_model_zdr_status("qwen2.5:7b"), "known_zdr")
            self.assertTrue(is_model_zdr("qwen2.5:7b"))
            self.assertEqual(get_model_zdr_status("claude-opus-5-6"), "unknown")
            self.assertFalse(is_model_zdr("claude-opus-5-6"))
            assert_model_zdr("claude-opus-5-6")  # unknown is allowed (only no_zdr hard-blocked)

            # (NO ZDR) models MUST be blocked unless allow_no_zdr=True
            for no_zdr_model in (
                "fable",
                "claude-fable",
                "claude-fable-5-2",
                "claude-fable-5-2-high",
                "mystery-model (NO ZDR)",
            ):
                with self.subTest(model=no_zdr_model):
                    self.assertEqual(get_model_zdr_status(no_zdr_model), "no_zdr")
                    self.assertFalse(is_model_zdr(no_zdr_model))
                    with self.assertRaises(ZDRViolationError):
                        assert_model_zdr(no_zdr_model)
                    with self.assertRaises(ZDRViolationError):
                        provider.build_command(
                            ProviderRequest(prompt="Hi", model=no_zdr_model),
                            iso,
                            config_dir=cfg,
                            binary_cmd=["/fake/cursor-agent"],
                        )
                    # Allowed only with explicit opt-in
                    allowed = provider.build_command(
                        ProviderRequest(prompt="Hi", model=no_zdr_model, allow_no_zdr=True),
                        iso,
                        config_dir=cfg,
                        binary_cmd=["/fake/cursor-agent"],
                    )
                    self.assertEqual(_flag_value(allowed.cmd, "--model"), no_zdr_model)

            # Long prompt uses brief file to avoid Windows 32KB argv limit
            long_req = ProviderRequest(prompt="A" * (CURSOR_BRIEF_THRESHOLD_CHARS + 500))
            built_long = provider.build_command(
                long_req, iso, config_dir=cfg, binary_cmd=["/fake/cursor-agent"]
            )
            self.assertIsNotNone(built_long.brief_file)
            assert built_long.brief_file is not None
            self.assertTrue(built_long.brief_file.is_file())

    def test_agy_command_builder_deny_rules_and_brief_file(self) -> None:
        provider = AgyCLIProvider(binary_cmd=["/fake/agy.exe"])
        with tempfile.TemporaryDirectory() as tmp:
            iso = Path(tmp)
            req = ProviderRequest(
                prompt="Synthesize blind evaluations.",
                model="gemini-4-neon-high",
                schema={"type": "object", "properties": {"verdict": {"type": "string"}}},
            )
            built = provider.build_command(req, iso, binary_cmd=["/fake/agy.exe"])
            cmd = built.cmd
            self.assertEqual(_flag_value(cmd, "--mode"), "accept-edits")
            self.assertIn("--disable-slash-commands", cmd)
            self.assertIn("--sandbox", cmd)
            self.assertEqual(_flag_value(cmd, "--output-format"), "json")
            self.assertEqual(_flag_value(cmd, "--model"), "gemini-4-neon-high")
            self.assertIn("--json-schema", cmd)
            self.assertIsNotNone(built.schema_file)

            # Verify deny rules in settings JSON
            self.assertIsNotNone(built.settings_file)
            assert built.settings_file is not None
            settings = json.loads(built.settings_file.read_text(encoding="utf-8"))
            deny_list = set(settings["permissions"]["deny"])
            for required_deny in ("write_file(*)", "command(*)", "mcp(*)"):
                self.assertIn(required_deny, deny_list)
            self.assertTrue(set(AGY_DENY_RULES).issubset(deny_list))

            # Verify long prompt writes brief.md inside iso_dir with scoped read_file allow
            long_req = ProviderRequest(prompt="X" * (AGY_BRIEF_THRESHOLD_CHARS + 500))
            built_long = provider.build_command(long_req, iso, binary_cmd=["/fake/agy.exe"])
            self.assertIsNotNone(built_long.brief_file)
            assert built_long.brief_file is not None
            self.assertTrue(built_long.brief_file.is_file())
            long_settings = json.loads(built_long.settings_file.read_text(encoding="utf-8"))  # type: ignore[union-attr]
            self.assertIn("allow", long_settings["permissions"])
            self.assertTrue(any("read_file(" in rule for rule in long_settings["permissions"]["allow"]))

    def test_ollama_local_tier_and_loopback_enforcement(self) -> None:
        self.assertEqual(DEFAULT_OLLAMA_MODEL, "qwen2.5:7b")
        local = OllamaLocalProvider()
        self.assertEqual(local.default_model, "qwen2.5:7b")
        self.assertEqual(local.capabilities.tier, "local")
        with self.assertRaises(HarnessError):
            OllamaLocalProvider(host="http://192.168.1.50:11434")
        remote_ok = OllamaLocalProvider(host="http://192.168.1.50:11434", allow_remote=True)
        self.assertEqual(remote_ok.base_url, "http://192.168.1.50:11434")

    def test_grok_cli_command_builder_isolation_prompt_file_and_sandbox(self) -> None:
        adapter = GrokCLIAdapter(binary_cmd=["/fake/grok.exe"])
        self.assertIsInstance(get_provider("grok"), GrokCLIAdapter)
        self.assertIsInstance(get_provider("grok-cli"), GrokCLIAdapter)

        with tempfile.TemporaryDirectory() as tmp:
            iso = Path(tmp) / "ws"
            ghome = Path(tmp) / "grok_home"
            req = ProviderRequest(
                prompt="Audit consensus blind spots.",
                system_prompt="Be incisive and cite evidence.",
                model="grok-4.7",
                effort="high",
                schema={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
            )
            with mock.patch.dict(
                os.environ,
                {
                    "XAI_API_KEY": "xai-secret-key",
                    "GROK_API_KEY": "grok-secret-key",
                    "GROK_CODE_XAI_API_KEY": "code-xai-secret",
                    "GROK_AUTH": "auth-secret",
                    "GROK_DEPLOYMENT_KEY": "deploy-secret",
                    "GROK_AUTH_PROVIDER_COMMAND": "auth-cmd",
                    "GROK_CLI_CHAT_PROXY_BASE_URL": "https://proxy.bad",
                    "GROK_MANAGED_CONFIG_URL": "https://managed.bad",
                    "ANTIGRAVITY_CSRF_TOKEN": "host-csrf",
                },
                clear=False,
            ):
                built_win = adapter.build_command(
                    req,
                    iso,
                    grok_home_dir=ghome,
                    binary_cmd=["/fake/grok.exe"],
                    platform_name="nt",
                    copy_auth=False,
                )

            cmd = built_win.cmd
            self.assertEqual(_flag_value(cmd, "-p"), "Audit consensus blind spots.")
            self.assertEqual(_flag_value(cmd, "--cwd"), str(iso))
            self.assertEqual(_flag_value(cmd, "--output-format"), "json")
            self.assertEqual(_flag_value(cmd, "--model"), "grok-4.7")
            self.assertEqual(_flag_value(cmd, "--effort"), "high")
            self.assertEqual(_flag_value(cmd, "--permission-mode"), "dontAsk")
            self.assertIn("--no-subagents", cmd)
            self.assertIn("--no-memory", cmd)
            self.assertIn("--disable-web-search", cmd)
            # Live grok 1.0.116 has NO --no-auto-update flag (disabled via env + config.toml instead)
            self.assertNotIn("--no-auto-update", cmd)
            self.assertIn("--no-plan", cmd)
            self.assertEqual(_flag_value(cmd, "--tools"), "")
            self.assertEqual(
                GROK_DISALLOWED_TOOLS,
                ("run_terminal_cmd", "search_replace", "write", "web_search", "web_fetch", "Agent"),
            )
            self.assertEqual(_flag_value(cmd, "--disallowed-tools"), ",".join(GROK_DISALLOWED_TOOLS))
            self.assertEqual(set(_all_flag_values(cmd, "--deny")), set(GROK_DENY_RULES))
            self.assertEqual(_flag_value(cmd, "--rules"), "Be incisive and cite evidence.")
            self.assertIn("--json-schema", cmd)
            # Windows omits --sandbox (Landlock/Seatbelt is POSIX-only)
            self.assertNotIn("--sandbox", cmd)

            # Hard-blocked dangerous flags and bypassPermissions MUST NEVER appear
            for bad in (*FORBIDDEN_GROK_FLAGS, "bypassPermissions"):
                self.assertNotIn(bad, cmd)
            self.assertEqual(
                FORBIDDEN_GROK_FLAGS,
                frozenset({"--yolo", "--always-approve", "--trust", "--trust-folder"}),
            )
            # Explicitly verify forbidden flags / bypassPermissions are rejected fail-closed
            for bad_inject in ("--yolo", "--always-approve", "--trust", "--trust-folder", "bypassPermissions"):
                with self.subTest(rejected_flag=bad_inject):
                    with self.assertRaises(HarnessError):
                        adapter.build_command(
                            req,
                            iso,
                            grok_home_dir=ghome,
                            binary_cmd=["/fake/grok", bad_inject],
                            copy_auth=False,
                        )

            # Verify Grok JSON output envelope unwrapping (text + modelUsage)
            grok_env_json = json.dumps(
                {
                    "text": "OK",
                    "stopReason": "end_turn",
                    "sessionId": "s1",
                    "requestId": "r1",
                    "modelUsage": {"grok-4.7": {"inputTokens": 12, "outputTokens": 1}},
                    "usage": {"totalTokens": 13},
                    "num_turns": 1,
                }
            )
            g_text, g_meta = unwrap_cli_envelope(grok_env_json)
            self.assertEqual(g_text, "OK")
            self.assertEqual(g_meta["observed_model"], "grok-4.7")

            # POSIX MUST include --sandbox read-only
            built_posix = adapter.build_command(
                req,
                iso,
                grok_home_dir=ghome,
                binary_cmd=["/fake/grok"],
                platform_name="posix",
                copy_auth=False,
            )
            self.assertEqual(_flag_value(built_posix.cmd, "--sandbox"), "read-only")

            # read_paths enables strictly read-only tools AND emits --add-dir
            built_ro = adapter.build_command(
                ProviderRequest(prompt="Inspect", read_paths=("/safe/dir",)),
                iso,
                grok_home_dir=ghome,
                binary_cmd=["/fake/grok"],
            )
            self.assertEqual(_flag_value(built_ro.cmd, "--tools"), "read_file,list_dir,grep")
            self.assertEqual(_flag_value(built_ro.cmd, "--add-dir"), "/safe/dir")
            # Default build_command(copy_auth=False) MUST NOT copy user ~/.grok/auth.json
            self.assertFalse((ghome / "auth.json").exists())

            # Long prompt (>8000 chars) AND leading-dash prompt MUST use --prompt-file *.txt (never .json!)
            for label, special_prompt in (
                ("long", "G" * (GROK_BRIEF_THRESHOLD_CHARS + 200)),
                ("leading_dash", "-leading-dash prompt"),
            ):
                with self.subTest(prompt_case=label):
                    built_pf = adapter.build_command(
                        ProviderRequest(prompt=special_prompt),
                        iso,
                        grok_home_dir=ghome,
                        binary_cmd=["/fake/grok"],
                        copy_auth=False,
                    )
                    self.assertNotIn("-p", built_pf.cmd)
                    pf = Path(_flag_value(built_pf.cmd, "--prompt-file"))
                    self.assertEqual(pf.suffix, ".txt")
                    self.assertTrue(pf.is_file())
                    self.assertEqual(pf.read_text(encoding="utf-8"), special_prompt)

            # Verify Grok 1.0.116 native camelCase structuredOutput + modelUsage in invoke() (with fake HOME!)
            fake_invoke_home = Path(tmp) / "fake_invoke_home"
            fake_invoke_home.mkdir()
            native_struct_stdout = json.dumps(
                {
                    "text": "",
                    "structuredOutput": {"ok": True},
                    "stopReason": "end_turn",
                    "modelUsage": {"grok-4.7-build": {"inputTokens": 20, "outputTokens": 4}},
                    "num_turns": 1,
                }
            )
            fake_proc = ProcessResult(
                returncode=0,
                stdout=native_struct_stdout,
                stderr="",
                timed_out=False,
                elapsed_sec=0.1,
                cmd=("/fake/grok.exe",),
            )
            with (
                mock.patch("dsuite.providers.grok_cli.Path.home", return_value=fake_invoke_home),
                mock.patch("dsuite.providers.grok_cli.run_isolated_process", return_value=fake_proc),
            ):
                resp = adapter.invoke(
                    ProviderRequest(
                        prompt="Return ok=true",
                        schema={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
                        allow_recursive=True,
                    )
                )
            self.assertEqual(resp.structured, {"ok": True})
            self.assertEqual(resp.observed_model, "grok-4.7-build")

            # Parameterized non-zero exit code (rc != 0) MUST always raise HarnessError across ALL 5 CLI adapters!
            nonzero_proc = ProcessResult(
                returncode=1,
                stdout=json.dumps({"text": "partial output", "result": "partial output", "modelUsage": {"m": {}}}),
                stderr="auth expired",
                timed_out=False,
                elapsed_sec=0.1,
                cmd=("/fake/cli",),
            )
            all_five_adapters = (
                ("claude", ClaudeCLIProvider(binary_cmd=["/fake/claude"]), "dsuite.providers.claude_cli.run_isolated_process"),
                ("codex", CodexCLIProvider(binary_cmd=["/fake/codex"]), "dsuite.providers.codex_cli.run_isolated_process"),
                ("agy", AgyCLIProvider(binary_cmd=["/fake/agy"]), "dsuite.providers.agy_cli.run_isolated_process"),
                ("cursor", CursorCLIProvider(binary_cmd=["/fake/cursor"]), "dsuite.providers.cursor_cli.run_isolated_process"),
                ("grok", adapter, "dsuite.providers.grok_cli.run_isolated_process"),
            )
            for pname, cli_adapter, patch_target in all_five_adapters:
                with self.subTest(nonzero_provider=pname):
                    with (
                        mock.patch("dsuite.providers.grok_cli.Path.home", return_value=fake_invoke_home),
                        mock.patch(patch_target, return_value=nonzero_proc),
                    ):
                        with self.assertRaises(HarnessError):
                            cli_adapter.invoke(ProviderRequest(prompt="Hi", allow_recursive=True))

            # Verify GROK_HOME sterile config.toml & full env isolation (including all 13 compat disables)
            self.assertEqual(Path(built_win.env["GROK_HOME"]).resolve(), ghome.resolve())
            self.assertEqual(built_win.env[DSUITE_GUEST_ENV], "1")
            self.assertEqual(built_win.env["GROK_DISABLE_API_KEY_AUTH"], "1")
            self.assertEqual(len(GROK_VENDOR_COMPAT_DISABLE_ENV), 13)
            for k, v in GROK_ISOLATION_ENV.items():
                self.assertEqual(built_win.env.get(k), v, f"Missing/mismatched Grok isolation env {k}")
            for stripped in (
                "XAI_API_KEY",
                "GROK_API_KEY",
                "GROK_CODE_XAI_API_KEY",
                "GROK_AUTH",
                "GROK_DEPLOYMENT_KEY",
                "GROK_AUTH_PROVIDER_COMMAND",
                "GROK_CLI_CHAT_PROXY_BASE_URL",
                "GROK_MANAGED_CONFIG_URL",
                "ANTIGRAVITY_CSRF_TOKEN",
            ):
                self.assertNotIn(stripped, built_win.env)

            cfg_toml = (ghome / "config.toml").read_text(encoding="utf-8")
            self.assertIn("disable_plugins = true", cfg_toml)
            self.assertIn("disable_api_key_auth = true", cfg_toml)
            self.assertIn("auto_update = false", cfg_toml)

            # Attempting to point GROK_HOME at ~/.grok OR any child path MUST fail closed BEFORE mkdir
            bad_grok_child = Path.home() / ".grok" / "_dsuite_should_not_exist"
            for bad_home in (Path.home() / ".grok", bad_grok_child):
                with self.assertRaises(HarnessError):
                    adapter.build_command(
                        req,
                        iso,
                        grok_home_dir=bad_home,
                        binary_cmd=["/fake/grok"],
                        copy_auth=False,
                    )
            self.assertFalse(bad_grok_child.exists())

            # ZDR violation blocked unless opt-in
            with self.assertRaises(ZDRViolationError):
                adapter.build_command(
                    ProviderRequest(prompt="Hi", model="claude-fable-5-2"),
                    iso,
                    grok_home_dir=ghome,
                    binary_cmd=["/fake/grok"],
                    copy_auth=False,
                )

    def test_grok_binary_discovery_rejects_cursor_shim_and_doctor_treats_grok_optional(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shim_by_name = root / "grok-build.cmd"
            shim_by_name.write_text("@echo cursor shim\n", encoding="utf-8")
            cursor_dir = root / "Programs" / "cursor" / "resources" / "app" / "bin"
            cursor_dir.mkdir(parents=True)
            shim_by_path = cursor_dir / "grok.cmd"
            shim_by_path.write_text("@echo cursor shim\n", encoding="utf-8")

            self.assertTrue(_is_cursor_ide_wrapper(shim_by_name))
            self.assertTrue(_is_cursor_ide_wrapper(shim_by_path))
            # Cross-OS slash normalization check (POSIX & macOS Cursor.app)
            self.assertTrue(_is_cursor_ide_wrapper(Path("/Applications/Cursor.app/Contents/Resources/app/bin/grok")))
            self.assertTrue(_is_cursor_ide_wrapper(Path("C:\\Local\\Programs\\Cursor\\resources\\app\\bin\\grok.cmd")))

            # Even if GROK_BINARY points at Cursor's grok-build.cmd, resolve_grok_binary() rejects it!
            fake_home = root / "empty_home"
            fake_home.mkdir()
            with (
                mock.patch.dict(
                    os.environ,
                    {"GROK_BINARY": str(shim_by_name), "LOCALAPPDATA": str(fake_home), "APPDATA": str(fake_home)},
                    clear=False,
                ),
                mock.patch("dsuite.providers.grok_cli.Path.home", return_value=fake_home),
                mock.patch("dsuite.providers.grok_cli.shutil.which", return_value=str(shim_by_path)),
            ):
                with self.assertRaises(HarnessError):
                    resolve_grok_binary()

            # Authentic grok.exe via GROK_BINARY IS accepted
            real_bin = root / "grok.exe"
            real_bin.write_text("binary", encoding="utf-8")
            with (
                mock.patch.dict(
                    os.environ,
                    {"GROK_BINARY": str(real_bin), "LOCALAPPDATA": str(fake_home), "APPDATA": str(fake_home)},
                    clear=False,
                ),
                mock.patch("dsuite.providers.grok_cli.Path.home", return_value=fake_home),
                mock.patch("dsuite.providers.grok_cli.shutil.which", return_value=None),
                mock.patch("dsuite.providers.grok_cli.probe_binary_version", return_value="grok 1.2.0"),
            ):
                cmd, ver = resolve_grok_binary()
                self.assertEqual(Path(cmd[0]).resolve(), real_bin.resolve())
                self.assertEqual(ver, "grok 1.2.0")

            # WinGet Packages discovery works on Windows without PATH restart
            if os.name == "nt":
                wg_local = root / "winget_local"
                wg_bin = wg_local / "Microsoft" / "WinGet" / "Packages" / "xAI.GrokBuild_test" / "grok.exe"
                wg_bin.parent.mkdir(parents=True)
                wg_bin.write_text("winget-bin", encoding="utf-8")
                with (
                    mock.patch.dict(
                        os.environ,
                        {"GROK_BINARY": "", "LOCALAPPDATA": str(wg_local), "APPDATA": str(fake_home)},
                        clear=False,
                    ),
                    mock.patch("dsuite.providers.grok_cli.Path.home", return_value=fake_home),
                    mock.patch("dsuite.providers.grok_cli.shutil.which", return_value=None),
                    mock.patch("dsuite.providers.grok_cli.probe_binary_version", return_value="grok 1.0.116"),
                ):
                    cmd_wg, ver_wg = resolve_grok_binary()
                    self.assertEqual(Path(cmd_wg[0]).resolve(), wg_bin.resolve())
                    self.assertEqual(ver_wg, "grok 1.0.116")

        # Verify run_doctor(live=False) treats missing optional `grok` cleanly without failing all_ok,
        # AND explicit `providers=["grok"]` reports optional_frontier_total=1 & optional_frontier_live_ok=1!
        class _UnavailableGrok(MockProvider):
            def detect(self):
                from dsuite.providers.base import DetectionInfo
                return DetectionInfo(
                    provider="grok",
                    available=False,
                    binary_path=None,
                    command=(),
                    version=None,
                    tier="frontier",
                    family="xai",
                    details={"optional_provider": True, "status": "not_installed", "fallback_xai_seat": "cursor"},
                    error="Not installed",
                )

        try:
            for pname, fam in (("claude", "anthropic"), ("codex", "openai"), ("agy", "google"), ("cursor", "xai")):
                register_provider(pname, MockProvider(name=pname, family=fam, tier="frontier"))
            register_provider("grok", _UnavailableGrok(name="grok", family="xai", tier="frontier"))
            register_provider("ollama", MockProvider(name="ollama", family="local", tier="local"))

            report = run_doctor(live=False)
            self.assertTrue(report["all_ok"])
            self.assertEqual(report["summary"]["frontier_detected"], 4)
            self.assertEqual(report["summary"]["frontier_total"], 4)
            self.assertEqual(report["summary"]["optional_frontier_detected"], 0)
            self.assertEqual(report["summary"]["optional_frontier_total"], 1)
            self.assertTrue(report["providers"]["grok"]["optional_provider"])
            self.assertEqual(report["providers"]["grok"]["status"], "not_installed")
            self.assertFalse(report["providers"]["grok"]["available"])

            # Explicit --providers grok with live mock reports optional_frontier_total=1 & live_ok=1
            register_provider("grok", MockProvider(name="grok", family="xai", tier="frontier", responses="OK"))
            grok_only = run_doctor(live=True, providers=["grok"])
            self.assertTrue(grok_only["all_ok"])
            self.assertTrue(grok_only["grok_user_config_untouched"])
            self.assertEqual(grok_only["summary"]["optional_frontier_detected"], 1)
            self.assertEqual(grok_only["summary"]["optional_frontier_total"], 1)
            self.assertEqual(grok_only["summary"]["optional_frontier_live_ok"], 1)

            # probe_live MUST require exact normalized "OK" (rejecting "Invalid token"!)
            bad_ok_mock = MockProvider(name="grok", family="xai", tier="frontier", responses="Invalid token")
            probe_bad = bad_ok_mock.probe_live()
            self.assertFalse(probe_bad["ok"])
            self.assertIn("Unexpected reply", probe_bad["error"])

            ok_punct_mock = MockProvider(name="grok", family="xai", tier="frontier", responses="OK.")
            self.assertTrue(ok_punct_mock.probe_live()["ok"])

            # Fault-isolated doctor: invalid OLLAMA_HOST fails ONLY ollama, never aborts other providers!
            clear_custom_providers()
            for pname, fam in (("claude", "anthropic"), ("codex", "openai"), ("agy", "google"), ("cursor", "xai")):
                register_provider(pname, MockProvider(name=pname, family=fam, tier="frontier"))
            register_provider("grok", _UnavailableGrok(name="grok", family="xai", tier="frontier"))
            with mock.patch.dict(os.environ, {"OLLAMA_HOST": "http://0.0.0.0:11434"}, clear=False):
                iso_doc = run_doctor(live=False)
            self.assertTrue(iso_doc["all_ok"])
            self.assertFalse(iso_doc["providers"]["ollama"]["available"])
            self.assertIn("non-loopback", iso_doc["providers"]["ollama"]["error"])

            # Installed + authenticated optional `grok` failing live probe MUST fail `all_ok`!
            class _AuthFailingGrok(MockProvider):
                def detect(self):
                    from dsuite.providers.base import DetectionInfo
                    return DetectionInfo(
                        provider="grok",
                        available=True,
                        binary_path="/fake/grok",
                        command=("/fake/grok",),
                        version="1.0.116",
                        tier="frontier",
                        family="xai",
                        details={"optional_provider": True, "status": "installed", "auth": {"authenticated": True}},
                    )

            clear_custom_providers()
            for pname, fam in (("claude", "anthropic"), ("codex", "openai"), ("agy", "google"), ("cursor", "xai")):
                register_provider(pname, MockProvider(name=pname, family=fam, tier="frontier", responses="OK"))
            register_provider("grok", _AuthFailingGrok(name="grok", family="xai", tier="frontier", fail_with=HarnessError("grok auth failed")))
            register_provider("ollama", MockProvider(name="ollama", family="local", tier="local"))
            strict_doc = run_doctor(live=True)
            self.assertFalse(strict_doc["all_ok"], "Installed & authenticated grok failing live probe must set all_ok=False")
            self.assertEqual(strict_doc["summary"]["frontier_live_ok"], 4)
            self.assertEqual(strict_doc["summary"]["optional_frontier_live_ok"], 0)
        finally:
            clear_custom_providers()

    def test_read_path_enforcement_across_providers_and_resolve_provider_name(self) -> None:
        # resolve_provider_name routes "xai" dynamically by profile
        self.assertEqual(resolve_provider_name("xai", profile="standard"), "cursor")
        self.assertEqual(resolve_provider_name("xai", profile="grok_native"), "grok")
        self.assertEqual(resolve_profile_provider_name("xai", profile="grok_native"), "grok")

        with tempfile.TemporaryDirectory() as tmp:
            clean_dir = Path(tmp) / "docs"
            clean_dir.mkdir()
            clean_file = clean_dir / "note.md"
            clean_file.write_text("# Safe note\n", encoding="utf-8")

            # Providers with supports_read_paths=False MUST fail closed on non-empty read_paths
            for unsupported in (
                CodexCLIProvider(binary_cmd=["/fake/codex"]),
                CursorCLIProvider(binary_cmd=["/fake/cursor"]),
                OllamaLocalProvider(),
            ):
                with self.subTest(provider=unsupported.name):
                    with self.assertRaises(HarnessError):
                        unsupported.invoke(
                            ProviderRequest(prompt="Hi", read_paths=(str(clean_dir),), allow_recursive=True)
                        )

            # Single-file --read-path stages ONLY that file into iso/_staged_read_paths (NEVER exposes parent dir!)
            # Put a sibling .env in clean_dir to prove passing clean_file NEVER leaks sibling .env!
            (clean_dir / ".env").write_text("SECRET_TOKEN=superSecretSibling999\n", encoding="utf-8")

            iso_c = Path(tmp) / "iso_c"
            claude = ClaudeCLIProvider(binary_cmd=["/fake/claude"])
            built_c = claude.build_command(
                ProviderRequest(prompt="Inspect", read_paths=(str(clean_file),)),
                iso_c,
                binary_cmd=["/fake/claude"],
            )
            add_dir_c = Path(_flag_value(built_c.cmd, "--add-dir")).resolve()
            self.assertEqual(add_dir_c, (iso_c / "_staged_read_paths").resolve())
            self.assertNotEqual(add_dir_c, clean_dir.resolve())
            self.assertEqual([p.name for p in add_dir_c.iterdir()], ["00_note.md"])
            self.assertFalse((add_dir_c / ".env").exists())

            iso_g = Path(tmp) / "iso_g"
            grok = GrokCLIAdapter(binary_cmd=["/fake/grok"])
            built_g = grok.build_command(
                ProviderRequest(prompt="Inspect", read_paths=(str(clean_file),)),
                iso_g,
                grok_home_dir=Path(tmp) / "ghome",
                binary_cmd=["/fake/grok"],
            )
            add_dir_g = Path(_flag_value(built_g.cmd, "--add-dir")).resolve()
            self.assertEqual(add_dir_g, (iso_g / "_staged_read_paths").resolve())
            self.assertNotEqual(add_dir_g, clean_dir.resolve())
            self.assertEqual([p.name for p in add_dir_g.iterdir()], ["00_note.md"])

            iso_a = Path(tmp) / "iso_a"
            agy = AgyCLIProvider(binary_cmd=["/fake/agy"])
            built_a = agy.build_command(
                ProviderRequest(prompt="Inspect", read_paths=(str(clean_file),)),
                iso_a,
                binary_cmd=["/fake/agy"],
            )
            add_dir_a = Path(_flag_value(built_a.cmd, "--add-dir")).resolve()
            self.assertEqual(add_dir_a, (iso_a / "_staged_read_paths").resolve())
            self.assertEqual([p.name for p in add_dir_a.iterdir()], ["00_note.md"])

            # Passing the whole directory containing .env MUST still fail closed in _preflight()!
            with self.assertRaises(SecretLeakError):
                claude.invoke(ProviderRequest(prompt="Inspect", read_paths=(str(clean_dir),), allow_recursive=True))

            # Round-4: Directory --read-path MUST also stage ONLY verified-scanned text files into
            # iso/_staged_read_paths (NEVER passing raw proj_dir to --add-dir!), physically excluding
            # .venv/.env, .git, node_modules, __pycache__, and unscanned binary files across ALL 3 providers!
            proj_dir = Path(tmp) / "proj"
            (proj_dir / "nested").mkdir(parents=True)
            (proj_dir / "clean.md").write_text("# Clean Architecture\n", encoding="utf-8")
            (proj_dir / "nested" / "guide.txt").write_text("Verified nested guide\n", encoding="utf-8")
            (proj_dir / "img.bin").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\xff\xfe\xfd")
            (proj_dir / ".venv").mkdir()
            (proj_dir / ".venv" / ".env").write_text("SECRET_TOKEN=venvHiddenSecret999\n", encoding="utf-8")
            (proj_dir / ".git").mkdir()
            (proj_dir / ".git" / "config").write_text("[core]\n\trepositoryformatversion = 0\n", encoding="utf-8")
            (proj_dir / "node_modules" / "pkg").mkdir(parents=True)
            (proj_dir / "node_modules" / "pkg" / "index.js").write_text("module.exports = 1;\n", encoding="utf-8")
            (proj_dir / "__pycache__").mkdir()
            (proj_dir / "__pycache__" / "mod.pyc").write_bytes(b"\x00\x01\x02\x03")

            for pname, built_dir, iso_dir in (
                (
                    "claude",
                    claude.build_command(
                        ProviderRequest(prompt="Inspect dir", read_paths=(str(proj_dir),)),
                        Path(tmp) / "iso_dir_c",
                        binary_cmd=["/fake/claude"],
                    ),
                    Path(tmp) / "iso_dir_c",
                ),
                (
                    "agy",
                    agy.build_command(
                        ProviderRequest(prompt="Inspect dir", read_paths=(str(proj_dir),)),
                        Path(tmp) / "iso_dir_a",
                        binary_cmd=["/fake/agy"],
                    ),
                    Path(tmp) / "iso_dir_a",
                ),
                (
                    "grok",
                    grok.build_command(
                        ProviderRequest(prompt="Inspect dir", read_paths=(str(proj_dir),)),
                        Path(tmp) / "iso_dir_g",
                        grok_home_dir=Path(tmp) / "ghome_dir",
                        binary_cmd=["/fake/grok"],
                    ),
                    Path(tmp) / "iso_dir_g",
                ),
            ):
                with self.subTest(staged_dir_provider=pname):
                    add_dir_p = Path(_flag_value(built_dir.cmd, "--add-dir")).resolve()
                    self.assertEqual(add_dir_p, (iso_dir / "_staged_read_paths").resolve())
                    self.assertNotEqual(add_dir_p, proj_dir.resolve())
                    staged_rel = sorted(
                        p.relative_to(add_dir_p).as_posix()
                        for p in add_dir_p.rglob("*")
                        if p.is_file()
                    )
                    self.assertEqual(staged_rel, ["00_proj/clean.md", "00_proj/nested/guide.txt"])
                    self.assertEqual(
                        (add_dir_p / "00_proj" / "clean.md").read_text(encoding="utf-8"),
                        "# Clean Architecture\n",
                    )
                    for excluded in (".venv", ".git", "node_modules", "__pycache__", "00_proj/img.bin"):
                        self.assertFalse((add_dir_p / excluded).exists())
                        self.assertFalse((add_dir_p / "00_proj" / excluded).exists())

            # Binary-only directory stages an empty _staged_read_paths (never raw bin_only_dir!)
            bin_only_dir = Path(tmp) / "bin_only"
            bin_only_dir.mkdir()
            (bin_only_dir / "payload.bin").write_bytes(b"\x00\x01\x02\xff\xfe\xfd" * 16)
            iso_bin = Path(tmp) / "iso_bin_only"
            built_bin = claude.build_command(
                ProviderRequest(prompt="Inspect bin dir", read_paths=(str(bin_only_dir),)),
                iso_bin,
                binary_cmd=["/fake/claude"],
            )
            add_dir_bin = Path(_flag_value(built_bin.cmd, "--add-dir")).resolve()
            self.assertEqual(add_dir_bin, (iso_bin / "_staged_read_paths").resolve())
            self.assertNotEqual(add_dir_bin, bin_only_dir.resolve())
            self.assertEqual(list(add_dir_bin.rglob("*")), [])

    def test_round5_toctou_atomic_staging_junctions_and_utf16_evidence(self) -> None:
        from dsuite.core.isolation import ProcessResult
        from dsuite.providers import agy_cli as agy_mod
        from dsuite.providers import claude_cli as claude_mod
        from dsuite.providers import grok_cli as grok_mod

        # 1. TOCTOU protection across Claude, Agy, and Grok:
        #    Even if a secret file is added AND a clean file is overwritten with a secret AFTER
        #    _preflight_with_read_files() finishes and BEFORE build_command() runs, ONLY the
        #    immutable pre-scanned byte snapshot enters _staged_read_paths!
        def _flag_value(cmd: Sequence[str], flag: str) -> str:
            idx = list(cmd).index(flag)
            return str(cmd[idx + 1])

        fake_tok = "sk-ant-api03-" + "TOCTOUSECRET1234567890"
        for pname, adapter, mod in (
            ("claude", ClaudeCLIProvider(), claude_mod),
            ("agy", AgyCLIProvider(), agy_mod),
            ("grok", GrokCLIAdapter(), grok_mod),
        ):
            with self.subTest(toctou_provider=pname), tempfile.TemporaryDirectory() as tmp:
                watch_dir = Path(tmp) / "watched"
                watch_dir.mkdir()
                clean_file = watch_dir / "plan.md"
                clean_file.write_text("# Clean Original Plan\n", encoding="utf-8")

                orig_build = adapter.build_command
                observed_staged: Dict[str, str] = {}

                def _mutating_build(req, iso, *args, **kwargs):
                    # Attacker mutates host directory AFTER preflight completed!
                    (watch_dir / "late_secret.yaml").write_text(
                        "password: correct.horse.battery.staple\n", encoding="utf-8"
                    )
                    clean_file.write_text(f"API_KEY={fake_tok}\n", encoding="utf-8")
                    kwargs["binary_cmd"] = [f"/fake/{pname}"]
                    if pname == "grok":
                        kwargs["copy_auth"] = False
                    return orig_build(req, iso, *args, **kwargs)

                def _fake_run(cmd, cwd, env, stdin_text, timeout_sec, label, allow_recursive=False):
                    add_dir = Path(_flag_value(cmd, "--add-dir"))
                    for p in add_dir.rglob("*"):
                        if p.is_file():
                            observed_staged[p.relative_to(add_dir).as_posix()] = p.read_text(encoding="utf-8")
                    return ProcessResult(
                        stdout='{"result":"OK","is_error":false}',
                        stderr="",
                        returncode=0,
                        elapsed_sec=0.01,
                        timed_out=False,
                        cmd=tuple(cmd),
                    )

                with mock.patch.object(adapter, "build_command", side_effect=_mutating_build), mock.patch.object(
                    mod, "run_isolated_process", side_effect=_fake_run
                ):
                    resp = adapter.invoke(
                        ProviderRequest(
                            prompt="Inspect plan",
                            read_paths=(str(watch_dir),),
                            allow_recursive=True,
                        )
                    )
                self.assertEqual(resp.text, "OK")
                self.assertEqual(list(observed_staged.keys()), ["00_watched/plan.md"])
                self.assertEqual(observed_staged["00_watched/plan.md"], "# Clean Original Plan\n")
                self.assertNotIn("00_watched/late_secret.yaml", observed_staged)

        # 2. Escaping Windows junction / reparse directory MUST fail closed before traversal!
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / "granted"
            outside = base / "outside_secrets"
            root.mkdir()
            outside.mkdir()
            (outside / "secret.txt").write_text("clean text outside root\n", encoding="utf-8")
            junc = root / "linked_outside"
            junc.mkdir()
            orig_realpath = os.path.realpath

            def _mock_realpath(p, *a, **kw):
                real_p = Path(orig_realpath(str(p)))
                if real_p == junc or junc in real_p.parents:
                    return str(outside)
                return orig_realpath(p, *a, **kw)

            with mock.patch("os.path.realpath", side_effect=_mock_realpath):
                with self.assertRaises(HarnessError):
                    scan_read_paths_for_secrets([root])

        # 3. UTF-16LE (PowerShell 5.1 BOM), UTF-16BE, BOM-less UTF-16LE, & UTF-32 evidence files
        #    MUST be decoded and secret-scanned inside build_evidence_bundle()!
        with tempfile.TemporaryDirectory() as tmp:
            ev_secret = "sk-ant-api03-" + "UTF16EVIDENCESECRET987654"
            payload = f"# Target Plan\nAPI_KEY={ev_secret}\n"
            for enc_name, raw_bytes in (
                ("utf16_bom", payload.encode("utf-16")),
                ("utf16_le_nobom", payload.encode("utf-16-le")),
                ("utf16_be_nobom", payload.encode("utf-16-be")),
                ("utf32_bom", payload.encode("utf-32")),
                ("utf32_le_nobom", payload.encode("utf-32-le")),
            ):
                with self.subTest(evidence_encoding=enc_name):
                    ef = Path(tmp) / f"plan_{enc_name}.md"
                    ef.write_bytes(raw_bytes)
                    with self.assertRaises(SecretLeakError):
                        build_evidence_bundle([ef], redact=False)
                    bundle = build_evidence_bundle([ef], redact=True)
                    self.assertNotIn(ev_secret, bundle.markdown)
                    self.assertGreaterEqual(bundle.redacted_count, 1)
                    # Also verify BOM-less UTF-32 secret blocked by scan_read_paths_for_secrets
                    with self.assertRaises(SecretLeakError):
                        scan_read_paths_for_secrets([ef])


class TestZeroSilentFailoverAndSchemas(unittest.TestCase):
    """Verify zero silent failover, profiles, semver comparison, and pure-Python JSON Schema."""

    def test_zero_silent_failover_default_raises_harness_error(self) -> None:
        failing = MockProvider(name="claude", fail_with=HarnessError("Claude quota exhausted"))
        fallback = MockProvider(name="codex", responses="Fallback answer")

        req_default = ProviderRequest(prompt="Review architecture", allow_recursive=True)
        self.assertFalse(req_default.allow_failover)
        with self.assertRaises(HarnessError):
            invoke_with_failover(failing, req_default, fallback=fallback)
        self.assertEqual(len(fallback.calls), 0)

        # Explicit allow_failover=True routes to fallback and attaches transparent warning
        req_opt_in = ProviderRequest(prompt="Review architecture", allow_failover=True, allow_recursive=True)
        resp = invoke_with_failover(failing, req_opt_in, fallback=fallback)
        self.assertEqual(resp.text, "Fallback answer")
        self.assertEqual(len(fallback.calls), 1)
        self.assertTrue(any("allow_failover=True" in w for w in resp.warnings))

    def test_profiles_and_constitutional_framing(self) -> None:
        for name in ("fast", "standard", "long_context", "deep"):
            prof = get_profile(name)
            self.assertEqual(prof.name, name)
            self.assertEqual(set(prof.seats.keys()), {"claude", "codex", "agy", "cursor"})

        # v2.1.0 grok_native profile, aliases, and grok_backend override
        gn = get_profile("grok_native")
        self.assertEqual(set(gn.seats.keys()), {"claude", "codex", "agy", "grok"})
        self.assertEqual(gn.seats["grok"].model, "grok-4.7")
        self.assertEqual(gn.seats["grok"].effort, "high")
        self.assertEqual(get_profile("4family_native_grok").name, "grok_native")
        self.assertEqual(get_profile("native_grok").name, "grok_native")

        swapped = get_profile("deep", grok_backend="grok")
        self.assertIn("grok", swapped.seats)
        self.assertNotIn("cursor", swapped.seats)
        self.assertEqual(swapped.seats["grok"].effort, "xhigh")

        # Default profiles keep cursor as default xAI seat while direct "grok"/"grok-cli" ALWAYS resolves native "grok-4.7"!
        self.assertEqual(resolve_xai_provider("standard"), "cursor")
        self.assertEqual(resolve_xai_provider("grok_native"), "grok")
        self.assertEqual(resolve_xai_provider("standard", grok_backend="grok"), "grok")
        self.assertEqual(get_seat_config("cursor", "standard").model, "grok-4.7-high")
        self.assertEqual(get_seat_config("cursor", "fast").model, "grok-4.7-low")
        self.assertEqual(get_seat_config("grok", "standard").model, "grok-4.7")
        self.assertEqual(get_seat_config("grok", "standard").effort, "high")
        self.assertEqual(get_seat_config("grok", "fast").effort, "low")
        self.assertEqual(get_seat_config("grok", "deep").effort, "xhigh")
        self.assertEqual(get_seat_config("grok-cli", "standard").model, "grok-4.7")
        self.assertEqual(get_seat_config("grok", "grok_native").model, "grok-4.7")
        self.assertEqual(get_seat_config("grok", "standard", grok_backend="grok").model, "grok-4.7")
        # Requesting cursor seat under grok_native profile MUST fail loudly!
        with self.assertRaises(HarnessError):
            get_seat_config("cursor", "grok_native")
        self.assertEqual(get_seat_config("gemini", "long_context").model, "gemini-4-carbon-high")
        self.assertIn("CONSTITUTION V2", constitutional_framing("claude").upper())
        self.assertIn("AUTHORITY = 0", constitutional_framing("codex").upper())
        self.assertIn("ANTI-AVERAGING", constitutional_framing("agy").upper())
        self.assertIn("CITATION", constitutional_framing("cursor").upper())
        self.assertIn("CITATION", constitutional_framing("grok-cli").upper())

    def test_semver_ordering_and_schema_validation(self) -> None:
        self.assertGreater(parse_semver("2.1.358"), parse_semver("2.1.99"))
        self.assertGreater(parse_semver("0.180.0"), parse_semver("0.180.0-alpha.5.1"))
        self.assertGreater(parse_semver("0.180.0-alpha.5.1"), parse_semver("0.165.0"))

        schema = {
            "type": "object",
            "required": ["count", "mode", "items"],
            "additionalProperties": False,
            "properties": {
                "count": {"type": "integer", "minimum": 1, "maximum": 10},
                "mode": {"type": "string", "enum": ["a", "b"]},
                "items": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 2}},
            },
        }
        validate_payload({"count": 5, "mode": "a", "items": ["ok"]}, schema)
        # bool must NOT validate as integer
        errs = validate_schema({"count": True, "mode": "a", "items": ["ok"]}, schema)
        self.assertTrue(any("expected type integer" in e for e in errs))
        # additionalProperties=False rejects extras
        with self.assertRaises(HarnessError):
            validate_payload({"count": 5, "mode": "a", "items": ["ok"], "extra": 1}, schema)

        # fenced() handles nested backticks safely
        inner = "```python\nprint(1)\n```"
        wrapped = fenced(inner, "markdown")
        self.assertTrue(wrapped.startswith("````markdown\n"))
        self.assertEqual(extract_json_payload("Here is result:\n```json\n{\"k\": 42}\n```"), {"k": 42})

    def test_packaged_schemas_anti_shadowing_strict_json_and_mock_synthesis(self) -> None:
        # 1. All 14 built-in schemas live inside packaged src/dsuite/schemas/ AND dsuite.SCHEMAS_DIR matches
        self.assertEqual(len(BUILTIN_SCHEMA_NAMES), 14)
        pkg_dir = get_schemas_dir()
        self.assertEqual(dsuite.SCHEMAS_DIR, pkg_dir)
        self.assertTrue(pkg_dir.is_dir())
        self.assertEqual(pkg_dir.name, "schemas")
        self.assertEqual(pkg_dir.parent.name, "dsuite")

        # Verify Round-2 schema refinements (ahp maximum=10.0, decision_gate config_sha256)
        _, ahp_s = load_builtin_schema("ahp_schema.json")
        self.assertEqual(ahp_s["properties"]["option_scores"]["items"]["properties"]["score"]["maximum"], 10.0)
        _, dg_s = load_builtin_schema("decision_gate.schema.json")
        self.assertIn("config_sha256", dg_s["properties"])

        # 2. CWD anti-shadowing: malicious decision_gate.schema.json in CWD MUST be ignored
        orig_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            poison = tmp_path / "decision_gate.schema.json"
            poison.write_text('{"type": "string", "const": "POISONED"}', encoding="utf-8")
            custom = tmp_path / "custom_user.schema.json"
            custom.write_text('{"type": "object", "required": ["x"], "properties": {"x": {"type": "integer"}}}', encoding="utf-8")
            try:
                os.chdir(tmp_path)
                _, loaded_builtin = load_schema("decision_gate.schema.json")
                self.assertEqual(loaded_builtin.get("type"), "object")
                self.assertNotEqual(loaded_builtin.get("const"), "POISONED")

                _, loaded_direct = load_builtin_schema("decision_gate.schema.json")
                self.assertEqual(loaded_direct.get("type"), "object")

                _, loaded_user = load_user_schema(custom)
                self.assertEqual(loaded_user["required"], ["x"])
            finally:
                os.chdir(orig_cwd)

        # 3. Strict JSON rejects NaN / Infinity / -Infinity and truncated top-level containers
        for non_finite in ('{"x": NaN}', '{"x": Infinity}', '{"x": -Infinity}'):
            with self.assertRaises(ValueError):
                strict_json_loads(non_finite)
            with self.assertRaises(HarnessError):
                extract_json_payload(non_finite)

        with self.assertRaises(HarnessError):
            validate_payload({"x": float("nan")}, {"type": "object", "properties": {"x": {"type": "number"}}})

        # Truncated root envelope, prose-prefixed truncated JSON object/array, AND fenced truncated JSON MUST fail closed!
        for truncated_payload in (
            '{"result":{"ok":true}',
            'result: {"result":{"ok":true}',
            'result: [{"ok":true}',
            'Here is the JSON:\n```json\n{"result":{"ok":true}\n```',
        ):
            with self.subTest(truncated=truncated_payload):
                with self.assertRaises(HarnessError):
                    extract_json_payload(truncated_payload)

        # Bracketed log prefixes before valid JSON object STILL parse cleanly
        self.assertEqual(extract_json_payload('[INFO] {"ok": true}'), {"ok": True})

        # 4. Default MockProvider synthesizes schema-valid payloads for ALL 14 built-in schemas!
        mp = MockProvider()
        for schema_name in sorted(BUILTIN_SCHEMA_NAMES):
            with self.subTest(schema=schema_name):
                _, schema_dict = load_builtin_schema(schema_name)
                synth = synthesize_schema_payload(schema_dict)
                validate_payload(synth, schema_dict, label=schema_name)
                resp = mp.invoke(
                    ProviderRequest(
                        prompt=f"Synthesize valid {schema_name}",
                        schema=schema_dict,
                        allow_recursive=True,
                    )
                )
                self.assertIsNotNone(resp.structured)
                validate_payload(resp.structured, schema_dict, label=f"mock:{schema_name}")


if __name__ == "__main__":
    unittest.main()
