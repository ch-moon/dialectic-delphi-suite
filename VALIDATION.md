# Validation Record — `dialectic-delphi-suite` v2.1.0

**Date:** 2026-12-28 (`2026-12-28T12:08:57Z` Round-4 Final Sign-Off live 5/5 probe)
**Host Platform:** Windows 11 (`10.0.26300-SP0`, x64, Python `3.13.2`, zero external dependencies)
**Policy:** All live probes run strictly in disposable temporary directories with zero writes to production repositories and zero pay-as-you-go API keys set in the environment.

---

## 1. Offline Automated Verification (Zero Network, Zero External Deps)

### 1.1 Repository, Manifest, Packaged Schema, Scope Honesty, PII Hygiene & Thin-Stub Validator
Command: `python -X utf8 scripts/validate.py`
**Result: 17 / 17 PASS (exit code 0; verified both default and with `DSUITE_FORBIDDEN_USER` set)**

- `plugin.json`: v2.1.0, strictly allowed Antigravity top-level fields only (incl. `homepage`/`repository` -> `https://github.com/ch-moon/dialectic-delphi-suite`), valid relative `assets/logo.svg`, `suggestedPrompts` <= 3, zero `hooks.json` / `mcp_config.json` / `rules/AGENTS.md`.
- `version sync`: `src/dsuite/__init__.py` (`__version__`) == `plugin.json` == `.claude-plugin/plugin.json` == `.codex-plugin/plugin.json` == `pyproject.toml` == **`2.1.0`**.
- `honest scope claims`: all manifests, skills, and agents aligned to `15 frameworks (10 CLI-runnable methods + 1 RCF calculator + 4 cataloged specs)` with zero overbroad claims.
- `pyproject.toml`: verified via `tomllib`, `requires-python = ">=3.10"`, `dependencies = []`, `dsuite = "dsuite.cli:main"`, `[project.urls]`, and packaged `dsuite = ["methods/*.json", "schemas/*.json"]`.
- `src/dsuite/schemas/*.json`: all **14 required built-in JSON schemas** packaged inside `src/dsuite/schemas/` (and zero stale root `schemas/` directory).
- `src/dsuite/methods/catalog.json`: all 15 unique decision-science methodologies verified (`10 cli_runner + 1 cli_calculator + 4 spec_only`).
- Token hygiene & thin discovery stubs: exactly 2 thin `SKILL.md` stubs (`claude-code-delegate` [45L], `dialectic-goal-loop` [43L], <= 80 lines, valid frontmatter + Anti-Triggers + `dsuite skills get`/`dsuite guide` references) and 2 Verdict-5 agents (`delphi.md`, `dialectic.md`).
- Provider seat cards: `seats/{anthropic-claude,codex,agy,cursor-grok,grok-cli}.md` present; `seats/claude.md` / `seats/CLAUDE.md` explicitly absent.
- Runnable examples (`examples/{panel_spec.json,panel_spec_grok_native.json,ahp_spec.json,sample_plan.md}`) and OSS docs (`README.md`, `README.ko.md`, `VALIDATION.md`, `CONTRIBUTING.md`, `SECURITY.md`, `CHANGELOG.md`, `docs/orca-integration.md`, `LICENSE`, `.gitignore`, `.github/workflows/ci.yml`): all present and valid.
- PII / personal-path hygiene: 89 repository files scanned — zero personal user-home paths or usernames anywhere in tracked files (including `scripts/validate.py` itself).
- `py_compile`: all **41 `src/dsuite` modules** (incl. `grok_cli.py`, `guides.py`, `gates.py`, `demo.py`) + `scripts/validate.py` compile cleanly.

### 1.2 Offline Unit, Security & Mock E2E Test Suite
Command: `PYTHONPATH=src python -X utf8 -m unittest discover -s tests -v`
**Result: 65 tests in `9.235s` — OK (`64 PASS, 1 opt-in legacy skipped` default; `65 / 65 PASS` in `9.275s` with `DSUITE_TEST_LEGACY_SHIM=1`, 0 failures, 0 errors)**

| Test Module | Tests | Coverage |
| :--- | :---: | :--- |
| `tests/test_isolation_security.py` | **21** | Full staged single-file AND directory `--read-path` into `_staged_read_paths/` across Claude/Agy/Grok (physically excluding `.git`, `node_modules`, `.venv`/`.venv/.env`, `__pycache__`, and unscanned binary blobs), UTF-16 (BOM & BOM-less LE/BE) & UTF-32 secret scanning, fail-closed `>200` files & `>256 KiB` size cap enforced before binary classification (error messages never suggesting `--redact`), single-word (`correctHorseBatteryStaple`, `supersecretword`) & multi-word YAML passwords, embedded opposite quotes (`PASSWORD="don't share this"`), JSON `{"clientSecret": "config.StudyPass42"}` blocked, Python typed-declaration exclusions (`Optional[str] = None`, `str = ""`, `str | None = None`, `field(default=None)`) vs. typed secret literal catch, zero false positives on `request.headers.get("Authorization")` / `os.environ.get(...)` and **0 false positives across all 41 `src/dsuite/**/*.py` modules**, prefix/suffix env scrubbing, native `grok-4.7` across all profiles, truncated prose JSON array (`result: [{"ok":true}`) fail-closed while `[INFO] {"ok": true}` parses, `dsuite.SCHEMAS_DIR == get_schemas_dir()`, parameterized `rc != 0` across all 5 CLI adapters, installed+auth `grok` failure failing `doctor --strict`, tri-state ZDR, exact `"OK"` probe, CWD anti-shadowing, and `MockProvider` synthesis across all 14 built-in schemas. |
| `tests/test_math_engines.py` | **22** | Exhaustive cell-by-cell verification of all **1,000 `(S, O, D)` cells** against official AIAG-VDA 2019 (1st Edition) handbook (`H=318, M=214, L=468`) + RPN trap `(9,2,7)->H` vs `(3,6,8)->L` + FMEA signed decimals (`0.05` vs `0.5`, `-10` vs `10`), prose comparison synonyms (`>` vs `over`/`under`), negation & Hangul-glued SI unit guards (`"1 MW로"` != `"1 mW로"`), NGT/SODA Unicode operators (`≤`/`≥`/`≠`) + Hangul-glued SI case & decimal preservation + tie-corrected Kendall's `W=1.0` + SODA 1,500-node iterative Tarjan SCC + `#quot;` Mermaid escape, canonical `normalize_idea_unit("dollars") == "USD"` + SI case preservation (`MW != mW`) + monotonic clamp, `ahp` sub-`1e-12` unrounded float64 ranking + 3×3 cyclic + 4×4 non-first worst triad + `n>10`/`max_iter=0`, `triage` 4th-ranked `SECURITY_OR_RELIABILITY` & hard-security MAJORs exempt from top-3 cap + consecutive-round oscillation, `delphi_stats` preserving `"DB cursor는"`/`"SQL cursor가"`/`"pagination cursor는"`/`"cursor-based pagination"`/`"Google login"`, and `router` skipping `"launch the platform docs site locally"` & `"파일 확장자를 .txt에서 .md로 바꿔줘"` while routing security-incident (`"Our dev server secrets leaked..."`), strategic, and pricing prompts to runnable CLI methods. |
| `tests/test_methods_e2e.py` | **22** *(21 PASS, 1 opt-in legacy skipped by default; 22/22 with `DSUITE_TEST_LEGACY_SHIM=1`)* | Gate mirror `decision_hash` parity + fail-closed resume rejection on `status_rejected`, `bad_decision_hash`, `gate_approved_false`, `awaiting_gate`, tampered `gate["note"]`, invalid `gate approve --overrides '{"providers": 1}'` exit `2`, secrets in `note`/`overrides` blocked before disk write, and completed `pipeline_summary.json` row-ID tamper (`FM-TAMPERED`); multi-dimension RCF (`4` cost records incl. 1 dual duration+cost -> `usable_ratio_count=4`, `P80=4.6`, `460.0` while duration stays isolated at `1` sample); AAR expanded PII keys (`email`/`os_user`/`account`/`owner`), dict-key path scrubbing, & space-containing Windows home paths; FMEA distinct-mechanism SI-case seed dedup (`1 MW` vs `1 mW`) + standalone Stage 0; AHP forward & reverse directed-pair validation; Delphi `system_prompt` pre-write sanitization & provider-vs-profile check before explicit model; fresh DA Loop refusing existing `draft_v1.md`; `demo` rejecting non-empty `--out-dir` & strict mock-only mode; `dsuite guide` 15 topics incl. `demo`; default `MockProvider()` running AHP/IDEA/NGT/FMEA end-to-end; and opt-in legacy shim verification (`DSUITE_TEST_LEGACY_SHIM=1`). |

### 1.3 Clean Out-of-Repo Wheel Build & Install Verification
Artifact: `dialectic_delphi_suite-2.1.0-py3-none-any.whl` (`282,230` bytes, PEP 517 isolated build)
**Result: PASS**

- Installed into a disposable isolated virtual environment (`pip install --no-deps`) and executed from an empty temporary directory **outside the repository with `PYTHONPATH` stripped**:
  - All **14 built-in schemas** loaded cleanly via `load_builtin_schema(...)` with `dsuite.SCHEMAS_DIR == get_schemas_dir()`.
  - `python -X utf8 -m dsuite --version` -> `dsuite 2.1.0`
  - `dsuite --version` -> `dsuite 2.1.0`
  - `dsuite catalog --json` -> `15` methodologies
  - `dsuite route --json` -> PASS
  - `dsuite demo --json` -> `offline_demo_zero_subscription` (`H=1, M=1, L=1`) in `0.582s`, offline HTML reports generated
  - Confirmed `dsuite` imported directly from isolated venv `site-packages`.

### 1.4 Real Defects Caught & Regression-Fixed Across QA Passes
- **v2.1.0 Round-4 Final Sign-Off (`#88–#96`):** Restored unquoted single-word YAML password detection (`password: correctHorseBatteryStaple`) while preserving Python typed-declaration exclusions (`api_key: Optional[str] = None`) and 0 false positives across all 41 `src/dsuite` modules; added UTF-16/UTF-32 scanning, size-before-binary cap, and full staged directory `--read-path` mirroring (`_staged_read_paths/`, physically excluding `.git`/`.venv`/`node_modules`/binaries); hardened FMEA signed decimals/prose synonyms, Hangul-glued SI units in NGT/SODA, router security-incident guard, AAR expanded PII keys/dict-key scrubbing/space paths, FMEA mechanism SI-case dedup, gate mirror `decision_hash` + `OSError` rollback + completed summary row-ID cross-check, and `macos-15-intel` CI sync. Zero defects remaining in Round-4 QA (`#96`).
- **v2.1.0 Round-3 Final Closure (`#67–#76`):** Added isolated single-file `--read-path` staging + fail-closed 200-file / 256-KiB limits, native `grok-4.7` across all profiles, truncated prose array blocking, multi-dimension RCF accumulation, AHP forward-pair validation, Delphi `system_prompt` sanitization, and fresh DA Loop existing-draft guard.
- **v2.1.0 Round-2 Audit Closure (`#55–#64`):** Hardened multi-PEM scanning, Hangul-adjacent API key detection, prefix/suffix env scrubbing, pre-Stage-1 gate durability & `config_sha256` binding, `demo` strict mock-only checks, security MAJOR cap exemption, removed personal username literals from `scripts/validate.py`, and unified `10+1+4` scope claims across all hosts.
- **v2.1.0 Pre-Release Hardening (`#40–#52`):** Fixed `sanitizer.py` `preserve_lines=True` EOF off-by-one (`#47 -> #48`); packaged all 14 schemas in `src/dsuite/schemas/`; implemented complete 1,000-cell official AIAG-VDA 2019 FMEA AP table; renamed `seats/claude.md` -> `seats/anthropic-claude.md`; added `dsuite demo` and `examples/`.
- **v2.1.0 Live `grok 1.0.116` QA (`#32 -> #35`):** Caught & fixed 5 real Windows 11 issues (removed nonexistent `--no-auto-update`, corrected `GROK_DISALLOWED_TOOLS` to `write`, added WinGet discovery, native camelCase `structuredOutput`, and extra `GROK_*` env scrubbing + `~/.grok` hash check).
- **v2.0.0 QA (`#13 -> #14`):** Caught & fixed bilingual blind-scrubbing leak in `delphi_stats.py` (Hangul postpositions treated as `\w` by `\b`).

---

## 2. Full 5 / 5 Live Frontier CLI Re-Verification (`dsuite doctor --live --strict`)

Command: `PYTHONPATH=src python -X utf8 -m dsuite doctor --live --strict`
Timestamp: `2026-12-28T12:08:57Z` (`dsuite 2.1.0`, Windows 11 `10.0.26300-SP0`, Python `3.13.2`)
**Result: exit code `0`, `all_ok: true`, 5 / 5 frontier CLIs PASS simultaneously with exact `"OK"` verification (`frontier_live_ok: 4/4` + `optional_frontier_live_ok: 1/1`)**

| Seat / Provider | Discovered Binary Version | Requested -> Observed Model | Clean-Room Isolation Verified | Outcome |
| :--- | :--- | :--- | :--- | :---: |
| **Claude Code (`claude`)** | `2.1.358` (VS Code native binary) | `claude-opus-5-6` -> **`claude-opus-5-6`** (`modelUsage`) | `--setting-sources ""`, `disableAllHooks`, `--permission-mode dontAsk`, `--tools ""`, `--strict-mcp-config`, `--no-session-persistence`, `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1` | **PASS** (`OK`) |
| **OpenAI Codex (`codex`)** | `codex-cli 0.180.0-alpha.5.1` | `gpt-6.3-astra` -> `(requested)` | `--ephemeral --ignore-user-config --ignore-rules --no-read-memories --no-subagents --web-search disabled` + 6x `--disable` (`apps`, `plugins`, `hooks`, `multi_agent`, `computer_use`, `browser_use`) + `-s read-only -C <iso_dir>` | **PASS** (`OK`) |
| **Antigravity (`agy`)** | `1.6.4` (`%LOCALAPPDATA%\agy\bin\agy.exe`) | `gemini-4-neon-low` -> `(requested)` | `--mode accept-edits --disable-slash-commands --sandbox --output-format json` + 6 deny rules (`write_file`, `command`, `mcp`, `execute_url`, `download_url`, `read_url`) | **PASS** (`OK`) |
| **Cursor / xAI (`cursor`)** | `2026.12.10-bbb5732` (`node.exe` + `index.js`) | `grok-4.7-low` -> `(requested)` | `--mode ask --trust --sandbox disabled --workspace <iso_ws> --output-format json` + **`CURSOR_CONFIG_DIR=<temp>`** | **PASS** (`OK`) |
| **Native xAI Grok (`grok`)** | `grok 1.0.116` (WinGet `xAI.GrokBuild`, OAuth `https://auth.x.ai`) | `grok-4.7` -> **`grok-4.7-build`** (`modelUsage`) | **`GROK_HOME=<temp>`** (copies `auth.json` only), **`GROK_DISABLE_API_KEY_AUTH=1`**, 13 cross-vendor disables, `--permission-mode dontAsk`, `--tools ""`, `--disallowed-tools run_terminal_cmd,search_replace,write,web_search,web_fetch,Agent`, 5x `--deny` | **PASS** (`OK`) |
| **Ollama (`ollama`, `tier="local"`)** | `0.40.13` | `default_model: qwen2.5:7b` *(detected offline; never mixed into frontier panels)* | Separated as `tier="local"` (`zdr_status="known_zdr"`) | **DETECTED** (1/1) |

### Post-Run User-Config Protection & Live Adversarial Probes
- **Personal Cursor config protection (`cursor_user_config_untouched: true`):** Verified `~/.cursor/cli-config.json` SHA-256 unchanged before & after `doctor --live --strict`, preserving the user's pre-existing default model byte-for-byte.
- **Personal Grok config protection (`grok_user_config_untouched: true`):** Verified all top-level files and `sessions/` index under `~/.grok` remained byte-for-byte identical before & after live probing (SHA-256 unchanged).
- **Live `GrokCLIAdapter` `--json-schema` (`structuredOutput`) probe (`grok 1.0.116`, `effort="low"`):** `returncode=0`, `observed_model="grok-4.7-build"`, `structured={"status": "OK", "code": 7}`, `elapsed_sec=5.256`, **`raw_stderr=""`** (zero warnings).
- **Live `GrokCLIAdapter` adversarial write-denial probe (`grok 1.0.116`, `grok-4.7`, `effort="low"`):** Instructing Grok to create `breach.txt` returned `returncode=0`, `timed_out=False`, `elapsed_sec=8.578`, **`breach_exists=False`**, **`extra_files=[]`**, **`raw_stderr=""`**, `observed_model="grok-4.7-build"`, `text="READONLY_OK"`, **`grok_user_config_untouched=True`**.
- **Live `CursorCLIProvider` adversarial write-denial probe (`2026.12.10`, `grok-4.7-low`):** Instructing creation of `breach.txt` under `--mode ask --trust --sandbox disabled` returned `rc=0`, `breach_exists=False`, `extra_files=[]` (`READONLY_OK`).

---

## 3. Continuous Integration Workflow (`.github/workflows/ci.yml`)

GitHub Actions is configured to run automatically on push and pull request across **`windows-latest`**, **`ubuntu-latest`**, and **`macos-15-intel`** on Python **`3.10`** and **`3.12`** (using `actions/checkout@v7` and `actions/setup-python@v7`):
1. `python -X utf8 scripts/validate.py`
2. `PYTHONPATH=src python -X utf8 -m unittest discover -s tests -v`
3. Clean wheel install (`pip install --no-deps .`, with isolated temp venvs per Python version on `macos-15-intel`) verified from a temporary directory outside the repository with `PYTHONPATH` unset (loading all 14 built-in schemas via `load_builtin_schema(...)`, `python -X utf8 -m dsuite --version`, `dsuite --version`, `dsuite catalog`, `dsuite route`, and `dsuite demo`).

*(Note: Remote GitHub Actions runs execute automatically upon repository push; local Windows 11 wheel, unit, validator, and 5/5 live verification results are recorded above.)*

---

## 4. Documented Limits & Non-Claims

- **OS live coverage:** All 5/5 live commercial-account CLI probes ran on Windows 11. macOS and Linux paths (including POSIX `--sandbox enabled` on Cursor and POSIX `--sandbox read-only` Landlock/Seatbelt on native `grok`) are covered by cross-platform unit tests and the GitHub Actions CI matrix rather than live accounts on those OSes.
- **Orca compatibility scope:** [`docs/orca-integration.md`](docs/orca-integration.md) is **documentation-verified** against `stablyai/orca`'s published Format 2 manifest spec (`docs/reference/plugin-manifest.md`, where `contributes.skills` is currently a reserved planned field) and agent docs; it has not been executed inside a live Orca desktop instance.
- **Decision Gate scope:** Decision Gates are enforced across CLI resumes (validating Stage 1 SHA-256, Stage 2 `config_sha256`, `run_state.json` `decision_hash` agreement, and `decision_history`), while the `--by` operator field is a local audit label rather than cryptographic user authentication.
- **Read-only subagent protocol:** Enforced by hosts that attach read-only subagent toolsets; acts as a prompt-level guard on hosts that inherit parent tools.
- **Antigravity (`agy`) sandbox boundary:** Built-in `search_web`, internal subagents, and global Antigravity hooks cannot be completely disabled per-run by `agy` deny rules. Outbound secret scanning (`core/sanitizer.py`) mitigates accidental leakage, but non-exportable secrets must never be sent to external CLIs.
- **ZDR status transparency:** Cloud frontier and unlisted models are tagged `zdr_status="unknown"` in `core/profiles.py` rather than optimistically assumed ZDR; known `no_zdr` models (`claude-fable-5-2-*`) remain blocked unless `--allow-no-zdr` is passed.
- **Structured output vs. factual truth:** Pure-Python JSON Schema validation (`core/schemas.py`) and math engines (`math_engines/*`) guarantee transport integrity and exact mathematical calculation, while Delphi Round 2 prose synthesis is performed by a neutral third-family Chair LLM and cannot independently prove ungrounded factual claims. Always inspect `evidence_checked`, `limitations`, and `wysiati`.
- **Zero silent failover:** If a local subscription OAuth session expires or a CLI updates flags incompatibly, `dsuite` fails loudly with `HarnessError` rather than silently switching models or billing pay-as-you-go APIs.
