# Seat Card: Official Native xAI Grok CLI (`grok` / `xai-org/grok-build`)

Live-verified provider reference on Windows 11 (`grok 1.0.116 (d45bc0d81417)`) for **Pool 4B (Optional Native xAI — `x.ai/cli` / `xAI.GrokBuild`, crate `xai-grok-pager`)**. Pairs with [`seats/cursor-grok.md`](cursor-grok.md), which remains the automatic fallback xAI seat when native `grok.exe` is not installed locally.

## 1. Verified Binary, Windows Install & Auto-Discovery

- **Live-verified version:** `grok 1.0.116 (d45bc0d81417)` (Windows 11 WinGet `xAI.GrokBuild`)
- **Installation options (user-initiated — `dsuite` never runs remote installers):**
  - Windows Winget *(verified)*: `winget install --id xAI.GrokBuild -e`
  - Windows PowerShell: `irm https://x.ai/cli/install.ps1 | iex` -> `%USERPROFILE%\.grok\bin\grok.exe`
  - Windows npm: `@xai-official/grok-win32-x64` (`bin/grok.exe`)
  - macOS / Linux: `curl -fsSL https://x.ai/cli/install.sh | bash`
  - Explicit override env: `GROK_BINARY=<path>`
- **Auto-discovery order (`grok_cli.py`):**
  1. `GROK_BINARY` explicit override
  2. `%LOCALAPPDATA%\Microsoft\WinGet\Links\grok.exe` & `%LOCALAPPDATA%\Microsoft\WinGet\Packages\xAI.GrokBuild*\grok.exe` (immediate discovery even in terminals opened before `winget install`)
  3. `%USERPROFILE%\.grok\bin\grok.exe` (or `~/.grok/bin/grok`)
  4. npm / `PATH` lookup
  - **Cursor IDE shim rejection trap:** Cursor IDE ships an unrelated `...\Programs\cursor\resources\app\bin\grok-build.cmd` Electron wrapper (`Cursor.exe out\cli.js`). `resolve_grok_binary()` explicitly rejects Cursor shims so `dsuite` never launches Cursor Electron by mistake.
- **Models & Server-Observed ID:**
  - Requested: `--model grok-4.7` (also `grok-4.6`), `--effort low | medium | high | xhigh`.
  - Server-observed (`modelUsage`): live `grok 1.0.116` reports **`observed_model: "grok-4.7-build"`**, captured automatically by `GrokCLIAdapter.invoke()`.
- **Optional Doctor Behavior:** Registered in `registry.py` as provider `"grok"` (aliases: `grok-cli`, `grok_cli`, `grok-build`, `grok_build`, `xai-cli`) under `OPTIONAL_FRONTIER_PROVIDERS`. When installed & authenticated, `dsuite doctor --live --strict` probes all **5/5 frontier CLIs** (`claude`, `codex`, `agy`, `cursor`, `grok`) and verifies `grok_user_config_untouched: true` (before/after SHA-256 hash check of `~/.grok` top-level files + `sessions/` index). When not installed, `doctor` stays green using `cursor` as fallback xAI seat.

## 2. Authentication & Zero Silent `XAI_API_KEY` Failover

- **Subscription OAuth only:** Authenticate via `grok login` (or `grok login --device-auth`), which stores X Premium / `grok.com` OAuth2 tokens in `%USERPROFILE%\.grok\auth.json` (`~/.grok/auth.json`).
- **Hard API-key & proxy block (zero pay-as-you-go billing accidents):**
  - `isolation.py` `scrub_env()` strips `XAI_API_KEY`, `GROK_API_KEY`, `GROK_BUILD_API_KEY`, `GROK_CODE_XAI_API_KEY`, `GROK_AUTH`, `GROK_DEPLOYMENT_KEY`, `GROK_AUTH_PROVIDER_COMMAND`, `GROK_CLI_CHAT_PROXY_BASE_URL`, `GROK_MANAGED_CONFIG_URL`, `ANTIGRAVITY_*`, and all other vendor API keys.
  - `grok_cli.py` additionally sets BOTH env **`GROK_DISABLE_API_KEY_AUTH=1`** AND sterile `config.toml` **`[auth] disable_api_key_auth = true`**, so the Rust binary hard-refuses API-key auth and only runs on subscription OAuth.

## 3. Clean-Room Isolation Contract (`GrokCLIAdapter`)

Every call runs in an empty temporary workspace (`--cwd <iso_ws>`) with an isolated **`GROK_HOME=<temp_dir>`** (validated NOT to be `~/.grok` or any child path before creation) containing a sterile `config.toml` (`disable_plugins = true`, `[cli] auto_update = false`, `[auth] disable_api_key_auth = true`, memory/subagents/workflows/telemetry disabled). `build_command()` defaults to `copy_auth=False`; only `invoke()` copies `~/.grok/auth.json` into its managed temp dir (failing loudly on copy error)—so the user's personal `~/.grok` config, sessions, history, memory, and plugins are never read or mutated:

```text
grok
  -p <prompt>                         # or --prompt-file <iso_ws/prompt.txt> when >8000 chars or starts with '-'
  --cwd <iso_ws>
  --output-format json                # emits {text, structuredOutput, stopReason, sessionId, requestId, modelUsage, usage, num_turns}
  --model grok-4.7
  --effort <low|medium|high|xhigh>
  --permission-mode dontAsk
  --no-subagents
  --no-memory
  --disable-web-search
  --no-plan
  --tools ""                          # or "read_file,list_dir,grep" + "--add-dir <dir>" (resolved & secret-scanned) only when read_paths explicitly granted
  --disallowed-tools run_terminal_cmd,search_replace,write,web_search,web_fetch,Agent
  --deny Bash --deny Edit --deny Write --deny WebFetch --deny MCPTool
  [--sandbox read-only]               # POSIX only (Linux Landlock 5.13+ / macOS Seatbelt)
  [--json-schema <json_object_string>]
  [--rules <rules_file>]
```

### Hard-Blocked Flags & Cross-Vendor Leak Defense
- **Forbidden flags (`FORBIDDEN_GROK_FLAGS`):** `--yolo`, `--always-approve`, `--trust`, `--trust-folder`, and `bypassPermissions` are strictly rejected.
- **Cross-vendor scan trap (`compat.rs`):** By default, `grok` scans `~/.claude/*`, `~/.cursor/*`, and Codex directories for third-party skills, rules, agents, MCP servers, and hooks! `grok_cli.py` sets all **13 `GROK_{CURSOR,CLAUDE,CODEX}_*_ENABLED=0`** env vars (`GROK_VENDOR_COMPAT_DISABLE_ENV`) plus `GROK_MEMORY=0`, `GROK_SUBAGENTS=0`, `GROK_WORKFLOWS=0`, `GROK_WEB_FETCH=0`, `GROK_STORAGE_MODE=local`, `GROK_TELEMETRY_ENABLED=0`, `GROK_TELEMETRY_TRACE_UPLOAD=0`, `GROK_DISABLE_AUTOUPDATER=1`, and `DSUITE_GUEST=1`.

## 4. Known Live-Verified Platform Traps (`grok 1.0.116`)

| Trap | Live-Verified Behavior | `GrokCLIAdapter` Guard |
| :--- | :--- | :--- |
| **`--no-auto-update` flag does NOT exist** | `grok 1.0.116 --help` has no `--no-auto-update` CLI flag; passing it crashes live execution. | Never passed on CLI; auto-update is disabled via `GROK_DISABLE_AUTOUPDATER=1` AND sterile `config.toml` `[cli] auto_update = false`. |
| **Exact `--disallowed-tools` IDs (`write`, NOT `write_file`)** | Live `grok 1.0.116` stderr warns `"write_file", "create_file", "delete_file" name no tool, so they remove nothing`; the real file-write tool ID is `write`. | Uses exact `GROK_DISALLOWED_TOOLS = ("run_terminal_cmd", "search_replace", "write", "web_search", "web_fetch", "Agent")` — verified zero stderr warnings (`raw_stderr == ""`). |
| **Native camelCase `structuredOutput` envelope** | `--output-format json --json-schema <obj>` returns parsed schema output in `"structuredOutput"` alongside `"text"` and `"modelUsage": {"grok-4.7-build": ...}`. | `invoke()` prefers valid dict `raw_env.get("structuredOutput")` (falling back to `extract_json_payload`) and always extracts `observed_model` from `modelUsage`. |
| **No piped stdin & `.json` prompt-file trap** | `grok` does not read piped stdin; passing a `.json` file to `--prompt-file` parses it as ACP content blocks instead of plain text. | Uses `-p <prompt>`, switching automatically to `--prompt-file <iso_ws/prompt.txt>` (`.txt` extension) when > 8,000 chars or starts with `-`. |
| **OS sandbox parity** | `--sandbox read-only` uses Linux Landlock (5.13+) and macOS Seatbelt; not yet implemented on Windows. | Passes `--sandbox read-only` on POSIX (`os.name != "nt"`) and enforces `--permission-mode dontAsk` + `--tools ""` + `--disallowed-tools` + 5x `--deny` on Windows. Live adversarial write-denial probe (`grok 1.0.116`, `effort="low"`): `returncode=0`, `breach_exists=False`, `extra_files=[]`, `raw_stderr=""`, `observed_model="grok-4.7-build"`, `text="READONLY_OK"` (`8.578s`, `grok_user_config_untouched=True`). |
| **Cross-vendor config/hook bleed** | `compat.rs` imports `~/.claude` and `~/.cursor` rules/MCP/hooks unless disabled. | Sets all 13 `GROK_VENDOR_COMPAT_DISABLE_ENV` vars to `0` + sterile `GROK_HOME/config.toml` (`disable_plugins=true`). |
| **Cursor IDE `grok-build.cmd` collision** | Cursor installs an unrelated Electron wrapper named `grok-build.cmd`. | `resolve_grok_binary()` rejects Cursor shims and auto-discovers WinGet `xAI.GrokBuild` `grok.exe`. |

## 5. Native `grok` vs. `cursor` (`seats/cursor-grok.md`)

| Dimension | `grok` (Native xAI CLI — this card) | `cursor` ([`seats/cursor-grok.md`](cursor-grok.md)) |
| :--- | :--- | :--- |
| **Subscription Pool** | Direct X Premium / `grok.com` OAuth (`grok login`) | Cursor / X Premium CLI login (`cursor-agent`) |
| **Live-Verified Model** | `grok 1.0.116` -> `grok-4.7` (observed `grok-4.7-build`) | `cursor-agent 2026.12.10` -> `grok-4.7-high` / `xhigh` / `low` |
| **Default Profile Status** | Opt-in via `--profile grok_native` or `grok_backend="grok"` | Default xAI seat in `fast` / `standard` / `long_context` / `deep` |
| **Native Structured Schema** | Live-verified `--json-schema` (`structuredOutput`) + `modelUsage` | JSON envelope + pure-Python `core/schemas.py` |
| **Isolation Mechanism** | Ephemeral `GROK_HOME` + `GROK_DISABLE_API_KEY_AUTH=1` + 13 compat disables + POSIX Landlock/Seatbelt (`grok_user_config_untouched: true`) | Ephemeral `CURSOR_CONFIG_DIR` + `--mode ask --trust` + POSIX `--sandbox enabled` (`cursor_user_config_untouched: true`) |
| **Alignment Role** | Same xAI FAIF contrarian axis: line-cited evidence + `[HYPOTHESIS]` tags; never sole Lead Chair. | Same xAI FAIF contrarian axis (+ optional auxiliary diverse model families). |
