# Orca (`stablyai/orca`) 4th-Host Integration Guide

`dialectic-delphi-suite` (`dsuite` v2.1.0) offers **documentation-verified compatibility** with **[Orca (`stablyai/orca`)](https://github.com/stablyai/orca)** as a **4th host environment** alongside Antigravity, Claude Code, and Codex—without shipping fake manifests, Node workers, hooks, or MCP server bloat.

> **Transparency Note:** Compatibility below is verified directly against `stablyai/orca`'s published Format 2 plugin manifest spec (`docs/reference/plugin-manifest.md`), agent docs (`docs/site/content/docs/agents/*`), and `skills/orca-plugin-authoring/SKILL.md` / `skills/orchestration/SKILL.md` (not run inside a live Orca Electron desktop instance).

---

## 1. Authentic Integration Model (Verified Against `stablyai/orca` Specs)

- **Why there is NO `orca-plugin.json` in this repository:**
  - Orca's Format 2 `orca-plugin.json` validator is strict (unknown keys are rejected at every level) and targets IDE extensions—themes, syntaxes, sandboxed HTML/TSX sidebar panels, custom editors, MCP servers, and Node worker hooks.
  - **`contributes.skills` is currently a reserved planned field in Orca's manifest schema** (*"Reserved for agent skills; must be empty until their format is defined"*).
  - Because `dialectic-delphi-suite` intentionally ships **zero MCP servers, zero Node workers, and zero background hooks**, shipping an empty or speculative `orca-plugin.json` would either fail Orca's strict validator or provide a no-op stub.
- **How `dsuite` works cleanly inside Orca today:**
  1. **Native Agent Skill Discovery:** Orca preserves the skill and plugin directories of the CLI agents it launches (`.claude-plugin/plugin.json` for Claude Code, `.codex-plugin/plugin.json` for Codex, `plugin.json` for Antigravity). Any agent session launched inside an Orca worktree discovers `dialectic-delphi-suite`'s thin `SKILL.md` stubs through its own host config.
  2. **Orca-Style Thin Stubs + Dynamic Guides (`dsuite skills get` / `dsuite guide`):** Modeled directly on Orca's own `skills/orca-plugin-authoring/SKILL.md` and `skills/orchestration/SKILL.md` pattern, both `SKILL.md` files stay compact discovery stubs and pull version-matched operational guides straight from the installed `dsuite` CLI—eliminating doc-to-CLI flag drift.
  3. **Complementary Decision Gates (`--gate` / `dsuite gate`):** Multi-stage pipelines (`premortem-to-fmea`, `delphi-to-dialectic`) support CLI-enforced human-in-the-loop `--gate` pauses (`pending` -> `approved` / `rejected`, validating Stage 1 SHA-256, Stage 2 config hash, and `decision_history`), matching Orca's orchestration supervision philosophy.
  4. **BYOS (Bring Your Own Subscriptions):** Both Orca and `dsuite` run on your existing local flat-rate CLI logins (`claude`, `codex`, `agy`, `cursor-agent`, native `grok`) with zero extra pay-as-you-go API keys.

---

## 2. Quick Setup Inside Orca Worktrees

### Step 1 — Install `dsuite` Once on Your Machine (Zero External Deps)

```bash
git clone https://github.com/ch-moon/dialectic-delphi-suite.git
cd dialectic-delphi-suite
pip install --no-deps -e .

# Verify CLI discovery, 5-second offline demo, & version-matched guides
dsuite --version
dsuite demo
dsuite doctor
dsuite guide orca
```

### Step 2 — Expose Skills to Agents Launched by Orca

Install or link this repository into the agent host(s) you launch inside Orca:

- **Claude Code inside Orca:** Enable via `.claude-plugin/plugin.json` (or copy/symlink `skills/*` into `~/.claude/skills/`).
- **Codex inside Orca:** Enable via `.codex-plugin/plugin.json` (or copy/symlink `skills/*` into `~/.codex/skills/`).
- **Antigravity inside Orca:** Install under `~/.gemini/config/plugins/dialectic-delphi-suite/` (`plugin.json`).

Every launched agent can immediately run:

```bash
dsuite skills get claude-code-delegate
dsuite skills get dialectic-goal-loop
dsuite route "<decision problem>"
```

### Step 3 — Optional `orca.yaml` Team Workspace Recipe

If your team uses a repo-checked `orca.yaml` for worktree setup or default tabs, you can add a non-intrusive preflight check (optional—`dsuite` never installs workspace hooks automatically):

```yaml
# Optional excerpt for YOUR project repository's orca.yaml
# Verifies dsuite availability when opening a new worktree without mutating repo files.
setup:
  - dsuite doctor --providers claude,codex,agy,cursor
```

*(By default `dsuite` writes runtime artifacts outside git-tracked source trees under `~/.dsuite` or `DSUITE_STATE_DIR`.)*

---

## 3. Security Boundary Contrast: Orca Interactive Agents vs. `dsuite` Clean-Room Panelists

Understanding how Orca and `dsuite` differ in permission posture makes them a safer pair:

| Layer | Orca Interactive Coding Session | `dsuite` Deliberation Panelist Subprocess |
| :--- | :--- | :--- |
| **Purpose** | Active code editing, builds, tests, git PRs inside a worktree | Read-only blind critique, Delphi deliberation, AHP/IDEA/NGT/FMEA scoring |
| **Permission Flags** | Default Yolo mode passes `--dangerously-skip-permissions`, `--dangerously-bypass-approvals-and-sandbox`, `--yolo` (configurable to Manual in Orca Settings) | **Strictly opposite read-only clean-room:** `--permission-mode dontAsk --tools ""`, Codex `-s read-only` + 6x `--disable` + `--no-read-memories`, Agy 6 deny rules, Cursor `--mode ask` + isolated `CURSOR_CONFIG_DIR`, native Grok `--permission-mode dontAsk` + `--tools ""` + 5x `--deny` + `GROK_HOME` |
| **Environment & Secrets** | Inherits repo `.env` / workspace tools | Strips `ANTIGRAVITY_*` & vendor/cloud API keys, sets `DSUITE_GUEST=1`, fail-closed `sanitizer.py` secret scanner |
| **Decision Gate** | Orca worker supervision & diff review | CLI-enforced `dsuite pipeline ... --gate` + `dsuite gate list/show/approve/reject` |

### Recommended Combined Workflow
1. **Before coding a high-stakes / irreversible change (2-of-3 Rule):** Run `dsuite route` -> `dsuite run delphi` or `dsuite pipeline premortem-to-fmea --gate` from your Orca agent chat or terminal.
2. **Review the human gate:** Inspect `gate_summary.md` and run `dsuite gate approve <run_dir> <gate_id> --note "..."` (or `reject`) before advancing Stage 2.
3. **Hand the converged artifact (`FINAL_GOAL_ARTIFACT.md` / `round2_consensus_report.md`) to Orca's coding agents** to implement across worktrees, then record an After Action Review (`dsuite aar record`) once shipped.

---

## 4. Future Native `orca-plugin.json` Readiness

When `stablyai/orca` defines and ships its official `contributes.skills` schema in a future `engines.orca` release, `dialectic-delphi-suite` can add a minimal `execution: "data"` `orca-plugin.json` pointing straight to `./skills/` with zero architectural refactoring.
