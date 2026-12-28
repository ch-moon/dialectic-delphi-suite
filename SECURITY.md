# Security Policy

## Threat Model & Clean-Room Design

`dialectic-delphi-suite` (`dsuite`) invokes local AI CLI executables (`claude`, `codex`, `agy`, `cursor-agent`, optional `grok`, optional local `ollama`) as read-only deliberation panelists. Security controls are enforced in code—not merely prompt warnings:

1. **Pre-Flight Secret Sanitizer (`core/sanitizer.py`):** Scans outbound prompts, **full source files before line slicing** (`evidence.py` decodes UTF-8, UTF-16 LE/BE, and UTF-32 LE/BE with or without BOM), `--read-path` targets (UTF-8, UTF-16 LE/BE, and UTF-32 LE/BE), and JSON schemas for API keys (OpenAI, Anthropic, Google `AIza`, xAI `xai-`, Stripe, AWS, GitHub, GitLab `glpat-`, Slack `xox*`, Hugging Face, including Hangul-adjacent tokens), `Authorization: Bearer` tokens, JWTs, mixed closed & unclosed PEM private keys (scanned per `BEGIN` block to matching `END` or EOF), and inline/YAML/JSON/camelCase secret assignments (including single-word, dotted, `#`-containing, and multi-word unquoted YAML values, embedded quotes, and structured JSON values while avoiding false positives on benign code lookups like `os.environ.get(...)`, `request.headers.get(...)`, or typed declarations like `api_key: Optional[str] = None`). **Fails closed by default** (`SecretLeakError`); explicit `--redact` is required for masked transmission of prompts/bundles.
2. **Environment Scrubbing & BYOS Enforcement (`core/isolation.py`):** Strips ALL environment variables matching sensitive vendor/cloud prefixes (`ANTIGRAVITY_*`, `OPENAI_*`, `ANTHROPIC_*`, `AWS_*`, `SLACK_*`, `GROK_*`, `XAI_*`, `GITHUB_*`, `GITLAB_*`, `OPENROUTER_*`, `AZURE_OPENAI_*`, `HF_*`, `HUGGING_FACE_*`) and sensitive suffixes (`*_API_KEY`, `*_SECRET_KEY`, `*_ACCESS_KEY`, `*_AUTH_TOKEN`) before merging adapter-owned config variables (`CURSOR_CONFIG_DIR`, `GROK_HOME`, `GROK_DISABLE_API_KEY_AUTH=1`), while rejecting forbidden API keys in `extra_set` and enforcing `DSUITE_GUEST=1` recursion blocking.
3. **Personal Config, `--read-path` & Workspace Isolation:**
   - Every subprocess runs in an ephemeral temp working directory with file-handle stdio and OS process-tree timeout kills (`taskkill /T /F` on Windows; `os.killpg` on POSIX), failing loudly with `HarnessError` on any non-zero exit code.
   - Providers without `supports_read_paths` (`codex`, `cursor`, `ollama`) fail loudly with `HarnessError` if `--read-path` is passed (never silently ignoring access requests). For supported providers (`claude`, `agy`, `grok`), **BOTH single-file AND directory `--read-path`** targets are read and scanned ONCE during pre-flight into immutable verified byte snapshots and written directly into `iso_dir/_staged_read_paths/` without re-walking host directories (eliminating TOCTOU races and physically excluding `.git`, `node_modules`, `.venv`, `venv`, `__pycache__`, `.mypy_cache`, `.pytest_cache`, and unscanned binary files so raw parent or skipped directories are **never** exposed to `--add-dir`), while failing closed on `.env` files, detected secrets, escaping symlinks or Windows NTFS junctions/reparse points, unreadable files, >200 files, or >256 KiB per file (checked before binary classification).
   - Cursor runs with an isolated `CURSOR_CONFIG_DIR` (refusing `~/.cursor` or children before `mkdir()`).
   - Native Grok CLI runs with an isolated `GROK_HOME` (refusing `~/.grok` or children before `mkdir()`, copying `auth.json` only inside `invoke()`), `GROK_DISABLE_API_KEY_AUTH=1`, and 13 cross-vendor scan disables.
   - Built-in JSON schemas load exclusively from packaged `dsuite/schemas` (immune to CWD shadowing).
4. **ZDR (Zero Data Retention) Transparency:** Models are classified explicitly as `known_zdr` (local Ollama `qwen2.5:7b`), `no_zdr` (`claude-fable-5-2-*`), or `unknown` (cloud frontier/unlisted models) in `core/profiles.py`. Known `no_zdr` models are blocked unless `--allow-no-zdr` is explicitly passed.
5. **Read-Only Subagent Protocol & CLI-Enforced Decision Gates:**
   - **Read-only subagent protocol:** Enforced by hosts that attach read-only subagent toolsets; acts as a prompt-level guard on hosts that inherit parent tools (`agents/delphi.md`, `agents/dialectic.md`).
   - **Pipeline Decision Gates (`--gate`):** Enforced across CLI resumes—cannot be skipped by omitting flags; persists `gate_required=True` prior to Stage 1, validates Stage 1 artifact SHA-256, Stage 2 config hash, and `decision_history`. Note that the `--by` operator label is a local audit label, not cryptographic user authentication.

## Known Host & Provider Boundaries

- **Antigravity (`agy`) CLI:** Per-run deny rules block `write_file(*)`, `command(*)`, `mcp(*)`, and URL actions, but cannot disable built-in `search_web`, internal helper subagents, or global Antigravity hooks per run. Never transmit non-exportable secrets to external cloud CLIs.
- **Windows OS Sandbox Availability:** Native kernel sandboxes for `cursor-agent` (`--sandbox enabled`) and `grok` (`--sandbox read-only`, Landlock/Seatbelt) are POSIX-only; on Windows 11, read-only enforcement relies on tool-exclusion flags (`--mode ask` for Cursor; `--permission-mode dontAsk` + `--tools ""` + `--disallowed-tools` + 5x `--deny` for Grok), verified adversarially in `VALIDATION.md`.

## Reporting a Vulnerability

Please report security issues privately through **GitHub Security Advisories** at:
<https://github.com/ch-moon/dialectic-delphi-suite/security/advisories/new>

Include a minimal reproduction (OS, Python version, `dsuite --version`, affected provider or module, and impact). Please do not open public issues for undisclosed security vulnerabilities.
