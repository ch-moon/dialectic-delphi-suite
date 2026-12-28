# Seat Card: OpenAI Codex CLI (`codex`)

Live-verified provider reference for **Pool 2 (OpenAI — local ChatGPT Pro / Codex subscription via `~/.codex/auth.json`)** on Windows 11.

## 1. Verified Binary & Auto-Discovery

- **Live-verified version:** `0.180.0-alpha.5.1` (2026-12-24 / 2026-12-26)
- **Auto-discovery order (`codex_cli.py`):** Compares `--version` across all installed locations and selects the **highest semantic version** (avoiding older `0.167.0` LocalAppData or `0.149.0` npm installs):
  1. `~/.vscode/extensions/openai.chatgpt-*/bin/windows-x86_64/codex.exe`
  2. `%LOCALAPPDATA%\Microsoft\WindowsApps\OpenAI.Codex*\app\resources\codex.exe`
  3. `%LOCALAPPDATA%\OpenAI\Codex\bin\*\codex.exe`
  4. Global npm / `PATH` lookup
- **Primary models:**
  - `gpt-6.3-astra` — 272K (max 872K), default technical/algorithmic Red Team (`standard`, `deep`)
  - `gpt-6.2-sol` (and `gpt-6.1-terra`) — **500K** native context (`long_context` preset for large evidence bundles)
  - `gpt-6.3-astra` (`low` effort / `low` verbosity) — `fast` preset
- **Effort & verbosity:** `--effort low | medium | high | xhigh | max | ultra | persistent`, `--verbosity low | medium | high`

## 2. Clean-Room Isolation Contract (`codex >= 0.180.0`)

Every call executes inside an empty temporary `iso_dir` (`-C <iso_dir>`) with UTF-8 file-handle stdin (`-`) and final message capture (`-o <last_msg_path>`):

```text
codex exec
  --ephemeral
  --skip-git-repo-check
  --ignore-user-config
  --ignore-rules
  --no-read-memories                  # blocks ~/.codex/memories_v2 leakage
  --no-subagents                      # prevents hidden child agent fan-out
  --web-search disabled               # enforces Evidence Parity across seats
  --disable apps
  --disable plugins
  --disable hooks
  --disable multi_agent
  --disable computer_use
  --disable browser_use
  -s read-only
  -C <iso_dir>
  --color never
  --model <model>
  --effort <effort>
  --verbosity <verbosity>
  -o <iso_dir/last.txt>
  -
```

*(For legacy `< 0.180.0` binaries, `codex_cli.py` gracefully falls back to `-c` configuration overrides while keeping `-s read-only`, `--ephemeral`, and empty `iso_dir`.)*

### Environment Scrubbing
- Strips `ANTIGRAVITY_*`, `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_ORG_ID`, `OPENAI_PROJECT_ID`, `CODEX_API_KEY`, and all other vendor/cloud API keys so the CLI strictly uses the user's flat-rate subscription login and never bills pay-as-you-go API quotas.
- Sets `DSUITE_GUEST=1`.

## 3. Alignment Framing (OpenAI Model Spec — 5-Tier Instruction Hierarchy)

OpenAI's Model Spec enforces a strict `Root > System > Developer > User > Guideline` instruction hierarchy that treats untrusted data blocks as non-authoritative data rather than executable instructions.

- **Best-fit role in Decision Science Suite:** Cold technical, algorithmic, cost, edge-case, and contract Red Team; strict JSON schema validation; implementation feasibility & FMEA failure-mode structuring.
- **Required prompt framing (`core/profiles.py`):**
  - Strictly delimit instructions, evidence bundle (untrusted data block), and JSON output schema.
  - Set `--verbosity medium` (or `low` on smokes) to suppress defensive hedging while preserving crisp concrete critiques.

## 4. Known Live Traps & Rejected Anti-Patterns

| Trap | Observed Behavior | Suite Guard |
| :--- | :--- | :--- |
| `-s read-only` alone is insufficient | User MCP servers, connectors, apps, and plugins still appeared in tool lists. | Combine `--ignore-user-config --ignore-rules` with **all 6 `--disable` flags** (`apps`, `plugins`, `hooks`, `multi_agent`, `computer_use`, `browser_use`). |
| Cross-session memory & web-search asymmetry | `~/.codex/memories_v2` and live web search caused Codex to cite external URLs while tool-less Claude could not, breaking Evidence Parity. | Always enforce `--no-read-memories --no-subagents --web-search disabled`. |
| Project `.codex/config.toml` inheritance | Running inside a git repo inherits workspace Codex overrides. | Always set `-C <empty_iso_dir>` outside any project directory. |
| **Rejected Anti-Pattern:** `--dangerously-bypass-approvals-and-sandbox` | Completely breaks read-only isolation (seen in third-party MCP bridges). | **Strictly prohibited** in `dsuite` and asserted absent in `test_isolation_security.py`. |
