---
name: claude-code-delegate
description: >-
  Delegate read-only audits to Claude Code (Opus 5.6 / Sonnet 5.6), run 4-family blind Delphi
  panels (Claude + Codex + Cursor/Grok or native xAI Grok CLI + Antigravity/Gemini Chair), and
  route across 15 decision-science frameworks (10 CLI-runnable methods + 1 RCF calculator +
  4 cataloged specs) via the dsuite CLI. Activate when the user explicitly requests Claude Code
  delegation, a Delphi/expert panel, or structured multi-model decision analysis (AHP, IDEA,
  NGT, SODA, RCF, AAR, or cataloged roadmap specs).
---

# Claude Code Delegate & 15-Framework Router (`dsuite` Discovery Stub)

This thin discovery stub loads the version-matched operational guide directly from the installed `dsuite` CLI so flags and profiles never drift from code.

## Triggers & Anti-Triggers

- **Triggers:** Explicit requests for Claude Code / Opus 5.6 audit or delegation (`"클로드에게 맡기자"`, `"Claude Code로 리뷰"`), multi-family Delphi panels (`델파이`, `전문의 패널`), or high-stakes decisions meeting the **2-of-3 Rule** (at least 2 of: irreversible change, cross-project impact, security/permission boundary) or requiring AHP / IDEA / NGT / SODA / RCF / AAR (or cataloged specs CTA / Logic Model / Scenario Planning / BSC).
- **Anti-Triggers (Do NOT Use):**
  - **Do NOT use** for trivial edits, single-file typo/lint fixes, quick factual lookups, or 5-minute reversible refactors.
  - **Do NOT auto-trigger** on casual phrases (*"should I..."*, *"what do you think?"*, *"is this okay?"*) without explicit user request or 2-of-3 Rule justification.
  - **Do NOT invoke** inside Antigravity hooks, recurring cron schedules, or unattended background loops.

## Load the Version-Matched Guide Before Running `dsuite`

Use the installed `dsuite` console script (`pip install --no-deps -e .`), or `PYTHONPATH=src python -X utf8 -m dsuite` from the repository root:

```bash
dsuite skills get claude-code-delegate
```

Run `skills get` / `guide` **without `--json`** so the guide prints as clean readable text rather than a single escaped line. For zero-subscription offline verification, routing, or deep topic flags (`fast` / `standard` / `long_context` / `deep` / `grok_native`):

```bash
dsuite demo
dsuite route "<problem description>"
dsuite catalog
dsuite guide <topic>    # list | quickstart | demo | delphi | ahp | idea | ngt | soda | aar | providers | orca
```

## Hard Security & Architecture Invariants (Always Enforced)

1. **Read-Only Subagent Protocol (Verdict 5):** Enforced by hosts that attach read-only subagent toolsets; acts as a prompt-level guard on hosts that inherit parent tools. The `delphi` subagent stays strictly read-only and must **never fabricate** panel outputs; the **main session** executes `dsuite`.
2. **Clean-Room Harness Only:** Never invoke raw `claude`, `codex`, `agy`, `cursor-agent`, or `grok` manually in place of `dsuite`. All seats scrub sensitive vendor/cloud env prefixes & suffixes (BYOS flat-rate subscriptions only), enforce `DSUITE_GUEST=1`, pre-scan `--read-path` targets for `.env`/secrets, and protect personal configs (`CURSOR_CONFIG_DIR` / `GROK_HOME`). See `seats/*.md`.
3. **Fail-Closed & Zero Silent Failover:** Outbound bundles and schemas fail closed on detected secrets (`SecretLeakError`; pass `--redact` only when explicit masking is intended). Known `no_zdr` models are blocked without `--allow-no-zdr`. Any provider failure raises `HarnessError` — report verbatim and stop (`allow_failover=False`).
