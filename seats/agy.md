# Seat Card: Antigravity CLI / Gemini 4 (`agy`)

Live-verified provider reference for **Pool 3 (Google DeepMind — local Antigravity subscription)** on Windows 11.

## 1. Verified Binary & Auto-Discovery

- **Live-verified version:** `agy.exe` `1.6.4`
- **Auto-discovery order (`agy_cli.py`):**
  1. `%LOCALAPPDATA%\agy\bin\agy.exe` (Windows)
  2. `PATH` lookup (`shutil.which("agy")`)
- **Primary models:**
  - `gemini-4-neon-high` / `gemini-4-neon-xhigh` — deep reasoning, neutral third-family Chair & Synthesis
  - `gemini-4-carbon-high` — balanced high-context synthesis & large evidence integration (1M+ context)
  - `gemini-4-neon-low` — fast smoke / preflight checks

## 2. Clean-Room Isolation Contract

Every headless `agy` call executes in an empty temporary `iso_dir` (strictly outside any git/trusted workspace) with an explicit deny-list settings file:

```json
{
  "permissions": {
    "deny": [
      "write_file(*)",
      "command(*)",
      "mcp(*)",
      "execute_url(*)",
      "download_url(*)",
      "read_url(*)"
    ]
  }
}
```

Command invocation:

```text
agy
  -p <prompt_or_brief_pointer>
  --model <model>
  --mode accept-edits
  --disable-slash-commands
  --sandbox
  --output-format json
  --settings <iso_dir/agy_settings.json>
  [--json-schema <schema_path>]
```

### Environment Scrubbing
- Strips `ANTIGRAVITY_*` (preventing loopback RPC / CSRF token leakage), `GEMINI_API_KEY`, `GOOGLE_API_KEY`, and all other vendor API keys so pay-as-you-go Gemini API billing is never silently invoked.
- Sets `DSUITE_GUEST=1`.

## 3. Critical Live Traps & Workarounds

| Trap | Live-Verified Behavior | Suite Guard |
| :--- | :--- | :--- |
| **No stdin support** | `agy -p` with no prompt argument exits with code `2`; stdin piping is not accepted. On Windows, command-line `argv` is capped at ~32 KB. | When prompt length exceeds 8,000 chars, `agy_cli.py` writes the full prompt to a UTF-8 brief file inside `iso_dir` and passes a short `-p` pointer instructing `agy` to read that file (read-only within `iso_dir`). |
| **Why `--mode accept-edits` instead of `plan` mode** | Plan mode injects its own interactive planning/questioning system instructions that distort structured evaluations. | Use `--mode accept-edits --sandbox` paired with explicit deny rules (`write_file(*)`, `command(*)`, `mcp(*)`, URL tools). |
| **Trusted workspace relaxes write deny rules** | Write deny rules inside a trusted git workspace are weaker than outside any project. | Always run with `cwd=<empty_iso_dir>` outside any repository. |
| **Native `--json-schema` support** | Works cleanly with JSON output; `schemas.py` extracts structured payloads from `agy` JSON envelopes (`result` / `response` / `text` / `structured_output`). | Supported directly for structured Chair verdicts and schema-bound runners. |
| **Known Sandbox Boundary Limit** | Per-run deny rules cannot completely switch off built-in `search_web`, internal helper subagents, or global Antigravity plugin hooks. | `core/sanitizer.py` scans all outbound bundles fail-closed before invocation; never send unredacted secrets or non-exportable material to this seat. |

## 4. Alignment Framing (Google DeepMind FSF / Anti-Averaging)

Gemini 4 excels at 1M+ context evidence integration and cross-document synthesis, making it the ideal **Neutral Third-Family Lead Chair** (`exclude_chairman_from_members: true`) so neither Claude nor Codex grades its own prose (mitigating perplexity-based [token probability] self-preference bias).

- **Known behavioral risk:** Diplomatic averaging ("watering down" sharp trade-offs into bland compromises) and early-anchor drift in long contexts.
- **Required prompt framing (`core/profiles.py`):**
  - Explicitly prohibit diplomatic averaging; require verbatim preservation of high-leverage minority insights (`Critical Minority Insights`).
  - Re-state immutable anchors at the top and bottom of every synthesis prompt.
