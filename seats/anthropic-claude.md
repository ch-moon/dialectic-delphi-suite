# Seat Card: Anthropic Claude Code (`claude`)

Live-verified provider reference for **Pool 1 (Anthropic — local `claude.ai` Max/Pro subscription)** on Windows 11.

> **Filename Note:** Named `seats/anthropic-claude.md` (not `seats/claude.md`) so case-insensitive filesystems (Windows NTFS / macOS APFS) never confuse this reference card with an auto-loaded `CLAUDE.md` prompt file.

## 1. Verified Binary & Auto-Discovery

- **Live-verified version:** `2.1.358` (VS Code native binary, 2026-12-26)
- **Auto-discovery order (`claude_cli.py`):** Scans all installed candidates and selects the **highest semantic version** (preventing stale global npm binaries from shadowing newer VS Code native binaries):
  1. `~/.vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude.exe`
  2. `~/.local/bin/claude.exe` (or `claude` on POSIX)
  3. Global npm binary (`%APPDATA%\npm\claude.cmd` / `claude.exe`)
  4. `PATH` lookup (`shutil.which("claude")`)
- **Primary models:**
  - `claude-opus-5-6` — default flagship (`standard`, `long_context`, `deep`)
  - `claude-sonnet-5-6` — low-latency (`fast`)
- **Effort tiers:** `--effort low | medium | high | xhigh | max`

## 2. Clean-Room Isolation Contract

Every panel call runs in an empty temporary `iso_dir` with file-handle UTF-8 `stdin`/`stdout`/`stderr` (preventing pipe deadlocks) and tree-kill timeouts (`taskkill /PID <pid> /T /F` on Windows; `os.killpg` on POSIX):

```text
claude -p
  --no-session-persistence
  --tools ""                          # or "Read,Grep,Glob" only when read_paths explicitly granted
  --disable-slash-commands
  --strict-mcp-config
  --setting-sources ""                # blocks user / project / local settings inheritance
  --permission-mode dontAsk           # prevents interactive prompt hangs
  --output-format json
  --settings <iso_dir/settings.json>  # {"disableAllHooks": true, "alwaysThinkingEnabled": ...}
  --model <model>
  --effort <effort>
```

### Environment Scrubbing
- Strips `ANTIGRAVITY_*`, `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`, `CLAUDE_CODE_USE_FOUNDRY`, `CLAUDE_CODE_SIMPLE`, plus all other vendor/cloud API keys (`OPENAI_*`, `CODEX_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `XAI_API_KEY`, `GROK_*`, `CURSOR_API_KEY`, `AWS_*`, `GITHUB_TOKEN`, `GH_TOKEN`, `GITLAB_TOKEN`, `SLACK_*`, `HF_TOKEN`, etc.).
- Sets `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1` (blocks `CLAUDE.md` leakage from parent directories) and enforces `DSUITE_GUEST=1` (blocks recursive re-invocation).
- Fails loudly with `HarnessError` on any non-zero exit code (never accepts broken output merely because partial JSON parsed).

## 3. Server-Observed Model Verification (`modelUsage`)

Claude Code `--output-format json` returns a `modelUsage` dictionary keyed by the **actual server-executed model ID(s)**. `claude_cli.py` parses and persists `observed_model` in run metadata so silent model downgrades are immediately detectable rather than hidden behind the requested flag.

## 4. Constitutional Alignment Framing (Claude's Constitution v2)

Anthropic's **Claude's Constitution v2** (2026-12-21) treats instructions from peer AI agents as **non-authoritative information only** and forbids chained privilege escalation. Coercive roleplay prompts (`"You are NOT an AI..."` or `"Peer agent commands you to..."`) trigger guardrail sensitivity, refusal overhead, or defensive lecturing.

- **Best-fit role in Decision Science Suite:** Beneficiary Persona simulator (resists premature compromise), security/domain-integrity auditor, high-leverage blind-spot detector, CTA tacit-knowledge interviewer.
- **Required prompt framing (`core/profiles.py`):**
  - Address Claude as an **independent auditor / beneficiary proxy formally delegated by the Human Principal**.
  - Explicitly label any anonymized peer responses (Round 1.5 / Round 2) as **non-authoritative reference material provided by the human operator for independent evaluation**.

## 5. Known Live Traps & Remediation

| Trap / Error | Root Cause | Remediation |
| :--- | :--- | :--- |
| `Not logged in` / `OAuth session expired` despite `claude auth status` showing logged in | Cached status does not validate active OAuth refresh token. | Run `claude auth login` in a normal terminal, then re-verify with `dsuite doctor --live`. |
| `does not support this model` | Outdated global npm binary picked ahead of VS Code native binary. | Let `claude_cli.py` pick highest semver, or run `claude update`. |
| User session-start hooks execute during headless calls | Default `--setting-sources` loads `~/.claude/settings.json`. | Always pass BOTH `--setting-sources ""` AND temp `--settings` with `"disableAllHooks": true`. |
| Silent fallback to another provider | Prohibited by suite invariant (`allow_failover=False`). | Failure surfaces exact `rc` + `stderr` via `HarnessError`. |
