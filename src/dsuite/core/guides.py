#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Version-Matched Progressive Guides & Skill Reference Engine (`dsuite.core.guides`, v2.1.0).

Inspired by stablyai/orca's thin-stub architecture:
- Keeps `SKILL.md` files ultra-thin (frontmatter, Triggers, Anti-Triggers, security invariants)
  so prompt token overhead stays minimal and docs never drift from live CLI flags.
- Serves concise, version-stamped operational guides on demand via:
    `dsuite guide [topic]`
    `dsuite skills get <skill_name> [--reference <topic>]`
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from dsuite import __version__


GUIDE_TOPICS: Tuple[str, ...] = (
    "quickstart",
    "demo",
    "delphi",
    "da-loop",
    "di",
    "ahp",
    "idea",
    "ngt",
    "premortem-fmea",
    "soda",
    "aar",
    "pipelines",
    "gates",
    "providers",
    "orca",
)

SKILL_NAMES: Tuple[str, ...] = (
    "claude-code-delegate",
    "dialectic-goal-loop",
)

_TOPIC_SUMMARIES: Dict[str, str] = {
    "quickstart": "Setup, 5-second demo, environment check (doctor), 2-of-3 routing, and first commands",
    "demo": "Zero-subscription 5-second offline showcase (Delphi + Pre-mortem->FMEA + HTML report)",
    "delphi": "Multi-family blind Delphi (variants, Evidence Parity, --resume, cross-exam)",
    "da-loop": "Dialectic Goal Loop (auto mode, critique-gate, anti-oscillation, finalize)",
    "di": "True Dialectical Inquiry (opposing Strategy A vs B -> cross-exam -> synthesis)",
    "ahp": "Saaty AHP (swap debiasing, CR<=0.10 worst-triad auto-revision, +/-10% sensitivity)",
    "idea": "Hemming IDEA 4-point quantitative forecasting (80% CI standardization)",
    "ngt": "Nominal Group Technique (silent ideation -> dedup -> shuffled ballots -> Borda/W)",
    "premortem-fmea": "Klein Pre-mortem obituaries + AIAG-VDA 2019 FMEA Action Priority (H/M/L)",
    "soda": "SODA causal cognitive map (Tails/Heads/Hubs/Loops/Potent levers + Mermaid)",
    "aar": "After Action Review 4-question debrief -> aar_ledger.jsonl -> RCF baseline",
    "pipelines": "Multi-stage pipelines (delphi-to-dialectic, premortem-to-fmea) with --gate/--resume",
    "gates": "Explicit human-in-the-loop Decision Gates (list, show, approve, reject)",
    "providers": "4+1 isolated local CLI providers (claude, codex, agy, cursor, optional grok, ollama)",
    "orca": "Integrating dsuite with stablyai/orca multi-agent workflows & thin skill stubs",
}


def _stamp(title: str, body: str) -> str:
    return f"# {title} (dsuite v{__version__})\n\n{body.strip()}\n"


def _guide_content(topic: str) -> str:
    t = topic.strip().lower()
    if t == "quickstart":
        return _stamp(
            "dsuite Quickstart",
            """
## 1. 5-Second Offline Demo (Zero Subscriptions Required)
```powershell
python -X utf8 -m dsuite demo
```

## 2. Verify Local Subscription CLIs (Zero API Keys)
```powershell
python -X utf8 -m dsuite doctor
python -X utf8 -m dsuite doctor --live --strict
```
Single-CLI delegation (`delegate --provider claude`) works with just one installed CLI.

## 3. Check the 2-of-3 High-Stakes Rule Before Convening Panels
```powershell
python -X utf8 -m dsuite route "<decision or problem statement>"
python -X utf8 -m dsuite catalog
```
Do NOT convene multi-model panels for trivial, 5-minute, easily reversible edits.

## 4. Core Daily Commands
- Single-seat audit: `python -X utf8 -m dsuite delegate --provider claude --profile standard --prompt "<task>"`
- Blind Delphi:      `python -X utf8 -m dsuite run delphi --spec examples/panel_spec.json --profile standard`
- Dialectic Loop:    `python -X utf8 -m dsuite critique-gate --run-dir <dir> --iter 1` -> `finalize`
- Gated Risk Pipe:   `python -X utf8 -m dsuite pipeline premortem-to-fmea --target examples/sample_plan.md --gate`
- On-demand guides:  `python -X utf8 -m dsuite guide <topic>` | `dsuite skills get <skill>`

## Security Invariants (Always Enforced)
- Zero silent failover (`allow_failover=False` by default; raises `HarnessError`).
- Fail-closed outbound secret scan (`SecretLeakError`; pass `--redact` only when masked send is intended).
- Known `no_zdr` models blocked unless `--allow-no-zdr` is explicitly passed; unlisted models marked `unknown` (warned, not assumed ZDR).
""",
        )

    if t == "demo":
        return _stamp(
            "Zero-Subscription 5-Second Offline Demo",
            """
## Purpose
Experience the real deterministic math engines, blind speaker scrubbing, AIAG-VDA 2019 FMEA
Action Priority (`H`/`M`/`L`), and offline single-file HTML report generation in under 5 seconds
without any paid API keys or CLI subscriptions.

## Command
```powershell
python -X utf8 -m dsuite demo
python -X utf8 -m dsuite demo --out-dir ./my_demo_run
```

## What It Runs
1. **Multi-Family Blind Delphi** (mock 3-panel + neutral 3rd-family chair) demonstrating Evidence Parity,
   cryptographic blind shuffle, speaker self-reference scrubbing, and minority opinion preservation.
2. **Pre-mortem -> AIAG-VDA 2019 FMEA Pipeline** demonstrating the RPN trap counterexample
   (catastrophic low-occurrence failure rated `AP=H` ahead of a higher-RPN nuisance rated `AP=L`).
3. Writes `delphi/report.html`, `premortem_fmea/report.html`, and `demo_summary.json` offline.
""",
        )

    if t == "delphi":
        return _stamp(
            "Multi-Family Blind Delphi Guide",
            """
## Purpose
Synthesize independent judgments across orthogonal model families without sycophancy collapse
or self-preference bias.

## Command & Flags
```powershell
python -X utf8 -m dsuite run delphi --spec examples/panel_spec.json --variant modified --profile standard --chair agy --cross-exam --run-dir <out_dir>
```
Variants: `classical | policy | modified | dialectic`.
Profiles: `fast | standard | long_context | deep | grok_native`.

## Checkpointing & Resume
Every Round 1 expert writes a run-bound hash-suffixed checkpoint (`round1_<slug>_<sha8>.done.json`) atomically.
If one CLI fails, resume without re-running completed experts:
```powershell
python -X utf8 -m dsuite run delphi --resume "<run_dir>"
```
Completed experts are skipped (after verifying `run_id`, `evidence_sha256`, and `config_hash`); only failed/missing seats re-run.

## Key Guarantees
- **Evidence Parity:** `evidence_bundle.md` (SHA-256 pinned) is sent identically to every panelist.
- **Blind Shuffle + Speaker Scrubbing:** Cryptographic shuffle + `scrub_speaker_mentions()` strips
  4-lab brand names and active panelist IDs before cross-exam and chair synthesis.
- **Chair Exclusion:** `exclude_chairman_from_members=True` excludes both primary `--chair` and optional
  `--dual-chair` families from Round 1 (`--include-chair-in-panel` to override).
- **Outputs:** `consensus_verdict.json`, `round2_consensus_report.md`, `blind_map.json`, `report.html`.
""",
        )

    if t == "da-loop":
        return _stamp(
            "Dialectic Goal Loop (DA + Beneficiary Persona) Guide",
            """
## Purpose
Iteratively harden a single plan/spec/design via Codex Red Team (technical/execution failure)
and Claude Beneficiary Persona (abandonment/bloat rejection) arbitrated by a deterministic
Python Triage Gate, with a third-family Architect (`agy` default).

## Mode A: Antigravity Hybrid Loop (Recommended)
1. Author `00_anchor_lock.json` and `draft_v1.md` in `<run_dir>`.
2. Run parallel critique + deterministic triage:
```powershell
python -X utf8 -m dsuite critique-gate --run-dir "<run_dir>" --iter 1 --profile standard
```
3. Inspect `v1_triage_verdict.json`, `decision_ledger.json`, and `run_state.json`.
   If not converged, synthesize `draft_v2.md` executing ONLY `approved_patches` while cutting `over_engineered_bloat_to_cut`.
4. Finalize at High-Water Mark (verifying SHA-256 snapshot of the exact evaluated draft):
```powershell
python -X utf8 -m dsuite finalize --run-dir "<run_dir>"
```

## Mode B: Standalone Autonomous Loop
```powershell
python -X utf8 -m dsuite run da-loop --goal "<goal>" --persona "<persona>" --max-loops 3 --architect-engine agy
```

## v2.1 Deterministic Triage Guarantees
- Real `immutable_anchors_intact` verification + `would_adopt_immediately` gating.
- Pass thresholds (`min_viability_score`, `min_persona_acceptance_score`) are hidden from critic prompts to prevent score-gaming.
- Balanced patch slots: P0 dealbreakers first, then max 3 Persona MAJOR + max 3 RedTeam MAJOR.
- Preserves unflagged security/reliability and `HIDDEN_COST_OR_COMPLEXITY` findings (only drops items explicitly flagged `is_defensive_bloat=True`).
- Tracks ping-pong oscillation across consecutive rounds in `decision_ledger.json` & `run_state.json`.
- Emits `FINAL_GOAL_ARTIFACT.md`, `ORCHESTRATION_REPORT.md`, and offline `report.html`.
""",
        )

    if t == "di":
        return _stamp(
            "True Dialectical Inquiry (DI) Guide",
            """
## Purpose
Unlike Devil's Advocacy (1 plan + critic), True Dialectical Inquiry enforces strict 3-family
separation (`family_a != family_b != chair`): two distinct families build full-strength competing
strategies from opposite premises on the EXACT SAME Evidence Bundle, followed by scrubbed cross-exam
and neutral third-family synthesis.

## Command & Flags
```powershell
python -X utf8 -m dsuite run di --topic "Auth Architecture" --premise-a "Zero-trust strict isolation first" --premise-b "Minimal friction & developer speed first" --evidence arch_notes.md --family-a claude --family-b codex --chair agy --profile standard --run-dir <out_dir>
```
Or pass `--spec di_spec.json`.

## Outputs
- `evidence_bundle.md`, `strategy_a.json`, `strategy_b.json`
- `cross_exam_a_on_b.json`, `cross_exam_b_on_a.json`
- `di_synthesis.json` (`when_a_wins`, `when_b_wins`, `synthesized_strategy_c`, `wysiati`, `bias_circuit_breaker`)
- `di_report.md` and `report.html`
""",
        )

    if t == "ahp":
        return _stamp(
            "Saaty AHP (Analytic Hierarchy Process) Guide",
            """
## Purpose
Multi-criteria weighting and option ranking where LLMs supply pairwise judgments and pure Python
computes exact principal eigenvector weights, Saaty Consistency Ratio (`CR <= 0.10`), worst
inconsistent triad detection, and +/-10% sensitivity rank-reversal analysis.

## Command & Flags
```powershell
python -X utf8 -m dsuite run ahp --goal "Select primary datastore" --criteria "Reliability,Latency,Cost,Maintainability" --options "Postgres,SQLite,DuckDB" --providers claude,codex,cursor --max-revisions 2 --profile standard --run-dir <out_dir>
```
Or pass `--spec examples/ahp_spec.json`.

## Anti-Bias & Math Mechanics
- Runs BOTH forward `(A,B)` and reversed `(B,A)` passes per seat -> `ahp_debias_pair()` neutralizes LLM position bias.
- Aggregates across seats via entry-wise geometric mean (`ahp_aggregate_matrices`).
- When `CR > 0.10`, prompts an unanchored targeted revision on `worst_triad` up to `--max-revisions`.
- Alternative scoring is locked to `0..10` (higher is better) with full option x criterion coverage validation.
- Outputs: `ahp_result.json`, `ahp_report.md`, `report.html`.
""",
        )

    if t == "idea":
        return _stamp(
            "Hemming IDEA 4-Point Quantitative Forecasting Guide",
            """
## Purpose
Calibrated numeric/probability/schedule estimation countering overconfidence and anchoring via
Investigate -> anonymized Discuss -> Estimate -> pure-Python mathematical Aggregation.

## Command & Flags
```powershell
python -X utf8 -m dsuite run idea --question "Actual engineering days for v2 migration" --unit "days" --target-ci 80 --min-clamp 0 --providers claude,codex,cursor,agy --profile standard --run-dir <out_dir>
```
Or pass `--spec idea_spec.json`.

## Mechanics
- Round 1 (Investigate): parallel independent `[low, best, high, confidence%]` with counter-anchoring rationales.
- Discuss: blind-shuffled, speaker-scrubbed summary shared without forcing consensus.
- Round 2 (Estimate): independent re-estimation requiring `stance_shift_reason` on shifts; `unit`, `round_number`, and `expert_id` are strictly validated.
- Python computes linear 80% CI standardization (`idea_standardize_interval`), median, trimmed mean, IQR, and R1->R2 shift deltas.
""",
        )

    if t == "ngt":
        return _stamp(
            "Nominal Group Technique (NGT) Guide",
            """
## Purpose
Rapid divergence + fair prioritization with strict physical separation between silent ideation
and independent ranked voting.

## Command & Flags
```powershell
python -X utf8 -m dsuite run ngt --topic "Highest-leverage Q1 reliability improvements" --providers claude,codex,cursor,agy --seed 42 --profile standard --run-dir <out_dir>
```
Or pass `--spec ngt_spec.json`.

## Mechanics
1. Silent parallel ideation across unique normalized providers (zero cross-talk).
2. Deterministic lexical deduplication (`ngt_dedup_ideas`, never merges distinct numbered items).
3. Per-voter shuffled candidate ordering (`ngt_shuffle_candidates`) using canonical candidate IDs (`C1`, `C2`, ...); unknown or duplicate votes fail closed.
4. Pure-Python Borda count, Condorcet winner, and tie-corrected Kendall's W concordance coefficient.
""",
        )

    if t == "premortem-fmea":
        return _stamp(
            "Pre-mortem & AIAG-VDA 2019 FMEA Guide",
            """
## Purpose
Discover blind-spot failures via prospective hindsight (Klein Pre-mortem) and rank them via
the official AIAG-VDA 2019 (1st Edition) FMEA Action Priority (`H`/`M`/`L`) table, defeating
the classic RPN trap where catastrophic low-occurrence risks get masked behind high-RPN nuisances.

## Standalone Commands
```powershell
# Stage 1 only: Pre-mortem obituaries + WYSIATI + 6-bias breaker + history/ diff
python -X utf8 -m dsuite run premortem --target examples/sample_plan.md --horizon "1 year later" --history-dir ./history

# Stage 2 only: FMEA independent S/O/D -> official AIAG-VDA 2019 AP (H/M/L)
python -X utf8 -m dsuite run fmea --target examples/sample_plan.md --premortem-run <pm_run_dir> --severity-policy max
```

## Two-Stage Pipeline (Recommended, with optional Decision Gate)
```powershell
python -X utf8 -m dsuite pipeline premortem-to-fmea --target examples/sample_plan.md --out-dir <dir> --gate
```
Stage 1 failure causes receive canonical IDs (`FM-01`, `FM-02`, ...) with severity hints stripped to prevent anchoring;
every FMEA evaluator must return exact canonical IDs. Severity uses conservative aggregation (`max` default, or `upper_quartile`); O and D use median.
""",
        )

    if t == "soda":
        return _stamp(
            "SODA Causal Cognitive Map Guide",
            """
## Purpose
Structure messy, ambiguous problems by extracting multi-lens causal edges and running pure-Python
graph analysis (Tarjan SCCs + bounded iterative cycle search) to pinpoint root-cause levers (Tails),
terminal outcomes (Heads), bottleneck Hubs, reinforcing Feedback Loops, and Potent Options.

## Command & Flags
```powershell
python -X utf8 -m dsuite run soda --problem "Why releases keep slipping despite higher effort" --evidence sprint_notes.md --providers claude,codex,cursor,agy --run-dir <out_dir>
```
Or pass `--spec soda_spec.json`.

## Outputs
- `soda_result.json` (Tails, Heads, Centrality Hubs, Feedback Loops, Potent Options)
- `soda_map.mmd` (quoted Mermaid `flowchart TD` source with `#quot;` escaping)
- `soda_report.md` and offline `report.html`
""",
        )

    if t == "aar":
        return _stamp(
            "After Action Review (AAR) & RCF Ledger Guide",
            """
## Purpose
Close the organizational learning loop with 4 non-punitive questions and accumulate planned-vs-actual
overrun ratios into `aar_ledger.jsonl` (under `DSUITE_STATE_DIR/ledger/` or `~/.dsuite/ledger/`)
for Reference Class Forecasting (RCF) P50/P80 uplift.

## Commands
```powershell
# Record an AAR debrief from a completed run directory
python -X utf8 -m dsuite aar record --run-dir <completed_run> --planned 10 --actual 15 --domain infra
# Equivalent runner alias:
python -X utf8 -m dsuite run aar --run-dir <completed_run> --planned 10 --actual 15

# Query historical RCF outside-view uplift for a new 20-hour planned task
python -X utf8 -m dsuite aar rcf --domain infra --planned 20
python -X utf8 -m dsuite aar summary
```

## Guards & Statistical Rigor
- Planned and actual metrics are strictly paired by matching dimension (`duration`, `cost`, or `generic`).
- Requires at least 3 historical samples (`min_samples=3`) before reporting `has_historical_baseline: true`.
- Any `proposed_rules` emitted by AAR are written ONLY to `<out_dir>/proposed_rules.md` for human review.
""",
        )

    if t == "pipelines":
        return _stamp(
            "Multi-Stage Pipelines Guide",
            """
## Built-In Pipelines
1. **`delphi-to-dialectic`**:
   Validates Delphi `consensus_verdict.json` against `delphi_verdict_schema.json` and translates it
   into a schema-validated `00_anchor_lock.json` + `delphi_context.md` + `handoff_manifest.json`.
```powershell
python -X utf8 -m dsuite pipeline delphi-to-dialectic --delphi-run <delphi_dir> --out-dir <da_dir> --gate
```

2. **`premortem-to-fmea`** (alias: `premortem-fmea`):
   Chains Klein Pre-mortem obituaries (with `history/` longitudinal diff) into AIAG-VDA 2019 FMEA Action Priority.
```powershell
python -X utf8 -m dsuite pipeline premortem-to-fmea --target examples/sample_plan.md --out-dir <out_dir> --gate
```

## Explicit Decision Gate Flow (`--gate` + `--resume`)
1. Run pipeline with `--gate`: Stage 1 finishes, pins `stage1_artifact_sha256`, creates `pending` gate
   `stage1_to_stage2` + `gate_summary.md`, and returns `status: "awaiting_gate"` without executing Stage 2.
2. Inspect and decide (passing an optional `--note` forwarded into Stage 2 context):
```powershell
python -X utf8 -m dsuite gate show <out_dir> stage1_to_stage2
python -X utf8 -m dsuite gate approve <out_dir> stage1_to_stage2 --note "Focus on auth & backup risks"
```
3. Resume into Stage 2 (reuses pinned Stage 1 artifacts and evidence bundle; cannot bypass an unapproved gate):
```powershell
python -X utf8 -m dsuite pipeline premortem-to-fmea --out-dir <out_dir> --resume
python -X utf8 -m dsuite pipeline delphi-to-dialectic --out-dir <out_dir> --resume
```
""",
        )

    if t == "gates":
        return _stamp(
            "Explicit Pipeline Decision Gates Guide",
            """
## Purpose
Insert CLI-enforced approval checkpoints (verifying Stage 1 SHA-256, config hash, and decision history) between multi-stage pipeline steps.
Gates are validated against packaged `decision_gate.schema.json`, stored in `<run_dir>/gates/<gate_id>.json`,
bound to `run_id` and `stage1_artifact_sha256`, mirrored into `<run_dir>/run_state.json` (with full `decision_history`),
and summarized in `<run_dir>/gate_summary.md`.

## CLI Subcommands
```powershell
# List all gates in a run directory
python -X utf8 -m dsuite gate list "<run_dir>" [--json]

# Inspect gate summary, deterministic metrics, and Stage 1 artifacts
python -X utf8 -m dsuite gate show "<run_dir>" stage1_to_stage2 [--json]

# Approve a gate (unlocks Stage 2 on --resume; --note is injected into Stage 2 prompt context)
python -X utf8 -m dsuite gate approve "<run_dir>" stage1_to_stage2 --note "Validated metrics" --by "operator"

# Reject a gate (records status="rejected" with exit 0; subsequent `pipeline --resume` stops with status="gate_rejected", exit 3)
python -X utf8 -m dsuite gate reject "<run_dir>" stage1_to_stage2 --note "Revise Stage 1 first"
```

## Anti-Bypass & Lifecycle States
- Once a gate exists or `run_state.json` marks `gate_required=true`, omitting `--gate` can NEVER bypass approval.
- `pending`  -> Pipeline pauses with `status: "awaiting_gate"` (exit 0).
- `approved` -> Pipeline `--resume` verifies Stage 1 SHA-256, Stage 2 config hash, and `decision_history`, then executes Stage 2 (`status: "completed"`).
- `rejected` -> `gate reject` exits `0` after recording the rejection; subsequent `pipeline --resume` refuses Stage 2 (`status: "gate_rejected"`, exit 3). Start a revised run in a new `--out-dir`.
""",
        )

    if t == "providers":
        return _stamp(
            "Clean-Room Local CLI Providers Guide",
            """
## 4+1 Orthogonal Provider Matrix (Bring Your Own Subscription — Zero API Keys)
Every subprocess strips `ANTIGRAVITY_*`, cloud/CI tokens (`AWS_*`, `GITHUB_TOKEN`, `GH_TOKEN`,
`GITLAB_TOKEN`, `SLACK_*`, `HF_TOKEN`), and all vendor pay-as-you-go API keys (`OPENAI_*`,
`CODEX_API_KEY`, `ANTHROPIC_*`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `XAI_API_KEY`, `GROK_API_KEY`,
`GROK_BUILD_API_KEY`, `GROK_CODE_XAI_API_KEY`, `GROK_AUTH`, `GROK_DEPLOYMENT_KEY`,
`GROK_AUTH_PROVIDER_COMMAND`, `GROK_CLI_CHAT_PROXY_BASE_URL`, `GROK_MANAGED_CONFIG_URL`,
`CURSOR_API_KEY`, etc.) and enforces `DSUITE_GUEST=1`.

| Provider | Family | Tier | Isolation Highlights |
| :--- | :--- | :--- | :--- |
| `claude` | Anthropic | frontier | `--setting-sources ""`, `disableAllHooks`, `--permission-mode dontAsk`, `--strict-mcp-config`, `--no-session-persistence`, `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1`, records `modelUsage` |
| `codex` | OpenAI | frontier | `--ephemeral`, `--ignore-user-config`, `--ignore-rules`, `--no-read-memories`, `--no-subagents`, `--web-search disabled`, 6x `--disable`, `-s read-only` |
| `agy` | Google | frontier | `--mode accept-edits`, `--disable-slash-commands`, `--sandbox`, deny rules on `write_file(*)`, `command(*)`, `mcp(*)`, auto brief file >8KB |
| `cursor` | xAI (default) | frontier | `--mode ask`, `--trust`, `--sandbox disabled(Win)/enabled(Unix)`, isolated `CURSOR_CONFIG_DIR=<temp>`, blocks `no_zdr` models unless `--allow-no-zdr` |
| `grok` *(optional)* | xAI (native) | frontier | Native Rust `grok.exe` (`x.ai/cli` / `xai-org/grok-build`): `GROK_HOME=<temp>` (copies only `auth.json`; sterile `config.toml` sets `[cli] auto_update = false`), `GROK_DISABLE_API_KEY_AUTH=1`, `GROK_DISABLE_AUTOUPDATER=1`, `--permission-mode dontAsk`, `--no-subagents --no-memory --disable-web-search --no-plan`, `--tools ""`, `--disallowed-tools run_terminal_cmd,search_replace,write,web_search,web_fetch,Agent` (`write`, not `write_file`), repeatable `--deny`, `--sandbox read-only` (POSIX), + 13 `GROK_{CURSOR,CLAUDE,CODEX}_*_ENABLED=0` anti-leak vars. Hard-blocks `--yolo`/`--always-approve`/`--trust`/`--trust-folder`. |
| `ollama` *(optional)* | Local | local | Offline local model (`qwen2.5:7b` default, `tier="local"`); never mixed silently into frontier panels |

## Native xAI Grok CLI (`grok`) Notes
- When `grok.exe` is not installed locally, `dsuite doctor` reports `grok` as `optional_provider: true, status: "not_installed"` with `fallback_xai_seat: "cursor"` so `doctor --live --strict` stays green across the 4 core frontier CLIs.
- Install on Windows: `winget install --id xAI.GrokBuild -e` (auto-discovered via WinGet Links/Packages without shell restart) or `irm https://x.ai/cli/install.ps1 | iex`, then authenticate via subscription OAuth (`grok login` or `grok login --device-auth`). Cursor IDE's unrelated `grok-build.cmd` shim is explicitly ignored.
- Headless note: `grok` does not read piped stdin; prompts >8KB or starting with `-` automatically use `--prompt-file <iso/prompt.txt>`.

## Execution Profiles (`--profile`)
- `fast`:         low-latency smoke / quick audit (`sonnet-5-6`, `gpt-6.3-astra low`, `gemini-4-neon-low`, `grok-4.7-low`)
- `standard`:     default balanced 4-family deliberation (`opus-5-6 high`, `gpt-6.3-astra high`, `gemini-4-neon-high`, `grok-4.7-high` via `cursor`)
- `long_context`: large evidence bundles (`gpt-6.2-sol 500K`, `gemini-4-carbon-high 1M`)
- `deep`:         maximum reasoning depth (`xhigh` tiers for irreversible / security-boundary decisions)
- `grok_native`:  opt-in 4-family profile routing the default xAI seat to native `grok` CLI (`grok-4.7` high) instead of `cursor` (aliases: `4family_native_grok`, `native_grok`)

## Diagnostics
```powershell
python -X utf8 -m dsuite doctor
python -X utf8 -m dsuite doctor --live --strict
python -X utf8 -m dsuite doctor --providers grok --live
```
See `seats/` (`anthropic-claude.md`, `codex.md`, `agy.md`, `cursor-grok.md`, `grok-cli.md`) for live-verified platform details per CLI.
""",
        )

    if t == "orca":
        return _stamp(
            "Orca (stablyai/orca) Integration Guide",
            """
## Purpose
`dsuite` adopts Orca's thin-stub skill discovery pattern (`dsuite skills get` / `dsuite guide`)
and integrates cleanly as a deterministic CLI decision-science tool inside Orca workspaces
alongside Antigravity, Claude Code, and Codex (documentation-verified compatibility).

## How Orca Agents Invoke dsuite
1. Load thin skill instructions on demand (zero prompt bloat, zero flag drift):
```powershell
python -X utf8 -m dsuite skills get claude-code-delegate
python -X utf8 -m dsuite skills get dialectic-goal-loop
python -X utf8 -m dsuite skills get dialectic-goal-loop --reference gates
```
2. Route high-stakes architecture or risk decisions before branching parallel agent work:
```powershell
python -X utf8 -m dsuite route "<proposed multi-agent task>"
```
3. Use explicit Decision Gates (`--gate`) so human operators approve Stage 1 findings before
   downstream FMEA scoring or Dialectic Goal Loop execution:
```powershell
python -X utf8 -m dsuite pipeline premortem-to-fmea --target examples/sample_plan.md --out-dir <dir> --gate
python -X utf8 -m dsuite gate show <dir> stage1_to_stage2
python -X utf8 -m dsuite gate approve <dir> stage1_to_stage2 --note "Approved in Orca"
python -X utf8 -m dsuite pipeline premortem-to-fmea --out-dir <dir> --resume
```
See `docs/orca-integration.md` for full multi-host setup notes.
""",
        )

    raise KeyError(topic)


def list_guide_topics() -> List[Dict[str, str]]:
    """Returns ordered metadata for all supported guide topics."""
    return [{"topic": t, "summary": _TOPIC_SUMMARIES[t]} for t in GUIDE_TOPICS]


def format_guide_index() -> str:
    """Formats the plain-text index of all available `dsuite guide` topics."""
    lines = [
        f"dsuite v{__version__} — Version-Matched Guides",
        "",
        "Usage: python -X utf8 -m dsuite guide <topic>",
        "       python -X utf8 -m dsuite skills get <skill_name> [--reference <topic>]",
        "",
        "Available Guide Topics:",
    ]
    for t in GUIDE_TOPICS:
        lines.append(f"  - {t:<16} {_TOPIC_SUMMARIES[t]}")
    lines.extend([
        "",
        "Available Skill Guides:",
        "  - claude-code-delegate   Single-seat Claude audit, blind Delphi, 15-method routing & quant runners",
        "  - dialectic-goal-loop    DA Goal Loop (critique-gate/finalize), True DI, Pre-mortem->FMEA & gates",
    ])
    return "\n".join(lines) + "\n"


def get_guide(topic: Optional[str] = None) -> str:
    """Returns version-matched plain-text guide for `topic` (or index if None/'list')."""
    if topic is None or topic.strip().lower() in ("", "list", "index", "topics"):
        return format_guide_index()
    key = topic.strip().lower()
    if key not in GUIDE_TOPICS:
        available = ", ".join(GUIDE_TOPICS)
        raise KeyError(f"Unknown guide topic {topic!r}. Available topics: {available}")
    return _guide_content(key)


def get_skill_guide(skill_name: str, reference: Optional[str] = None) -> str:
    """Returns version-matched operational workflow for an official suite skill (or its reference topic)."""
    key = (skill_name or "").strip().lower()
    if key not in SKILL_NAMES:
        available = ", ".join(SKILL_NAMES)
        raise KeyError(f"Unknown skill {skill_name!r}. Available skills: {available}")

    if reference:
        ref_key = reference.strip().lower()
        if ref_key not in GUIDE_TOPICS:
            available = ", ".join(GUIDE_TOPICS)
            raise KeyError(
                f"Unknown reference topic {reference!r} for skill '{key}'. Available topics: {available}"
            )
        header = f"[Skill: {key} | Reference: {ref_key} | dsuite v{__version__}]\n\n"
        return header + _guide_content(ref_key)

    if key == "claude-code-delegate":
        return _stamp(
            "Skill Operational Guide: claude-code-delegate",
            """
## Core Workflow (Version-Matched CLI Flags)
1. **Route first (2-of-3 Rule):**
   `python -X utf8 -m dsuite route "<problem description>"`
   `python -X utf8 -m dsuite catalog [--function extract|structure|deliberate|challenge|learn]`
2. **Verify 4+1 local CLIs (or try 5s offline `demo`):**
   `python -X utf8 -m dsuite doctor [--live --strict]`
   `python -X utf8 -m dsuite demo`
3. **Single-seat clean-room delegation (Claude Opus 5.6 default):**
   `python -X utf8 -m dsuite delegate --provider claude --profile standard --prompt "<task>" [--read-path <dir>] [--schema <file>] [--out <path>]`
4. **Multi-family blind Delphi panel (Evidence Parity + blind shuffle + speaker scrubbing):**
   `python -X utf8 -m dsuite run delphi --spec examples/panel_spec.json --variant modified --profile standard [--cross-exam] [--chair agy]`
   Resume interrupted run:
   `python -X utf8 -m dsuite run delphi --resume "<run_dir>"`
5. **Deterministic Quantitative & Structuring Runners:**
   - AHP:  `python -X utf8 -m dsuite run ahp --spec examples/ahp_spec.json` (or `--goal ... --criteria a,b,c`)
   - IDEA: `python -X utf8 -m dsuite run idea --question "<q>" --unit "<unit>"`
   - NGT:  `python -X utf8 -m dsuite run ngt --topic "<topic>"`
   - SODA: `python -X utf8 -m dsuite run soda --problem "<messy problem>"`
   - AAR:  `python -X utf8 -m dsuite aar record --run-dir "<dir>" --planned <h> --actual <h>`

## Verdict 5 & Security Boundaries
- `delphi` subagent stays read-only (never fabricates panel outputs); main session executes `dsuite`.
- Zero silent failover (`allow_failover=False`), fail-closed secret scan (`--redact` explicit), `no_zdr` blocked unless `--allow-no-zdr`.

## Deep Reference Topics
Run `python -X utf8 -m dsuite skills get claude-code-delegate --reference <topic>` with any of:
`quickstart`, `demo`, `delphi`, `ahp`, `idea`, `ngt`, `soda`, `aar`, `providers`, `orca`.
""",
        )

    return _stamp(
        "Skill Operational Guide: dialectic-goal-loop",
        """
## Core Workflow (Version-Matched CLI Flags)
1. **Antigravity Hybrid Dialectic Goal Loop (Recommended):**
   - `dialectic` subagent (read-only Verdict 5) drafts `00_anchor_lock.json` and `draft_v<N>.md`.
   - Main session runs isolated Codex Red Team + Claude Beneficiary Persona + deterministic Triage Gate:
     `python -X utf8 -m dsuite critique-gate --run-dir "<run_dir>" --iter <N> [--profile standard]`
   - Promote High-Water Mark & emit `FINAL_GOAL_ARTIFACT.md` + `ORCHESTRATION_REPORT.md` + `report.html`:
     `python -X utf8 -m dsuite finalize --run-dir "<run_dir>"`
2. **Standalone Autonomous DA Loop (3-family default: Architect=agy, RedTeam=codex, Persona=claude):**
   `python -X utf8 -m dsuite run da-loop --goal "<goal>" [--persona "<p>"] --max-loops 3 --architect-engine agy`
3. **True Dialectical Inquiry (Strict 3-Family Opposing Strategy A vs Strategy B -> Chair):**
   `python -X utf8 -m dsuite run di --premise-a "<A>" --premise-b "<B>" --evidence "<file>" --family-a claude --family-b codex --chair agy`
4. **Pre-mortem -> FMEA Pipeline (with optional explicit Decision Gate):**
   `python -X utf8 -m dsuite pipeline premortem-to-fmea --target "<draft.md>" --out-dir "<dir>" [--gate]`
5. **Delphi -> Dialectic Handoff (with optional explicit Decision Gate):**
   `python -X utf8 -m dsuite pipeline delphi-to-dialectic --delphi-run "<delphi_dir>" --out-dir "<da_dir>" [--gate]`
6. **Decision Gate Inspection & Approval (when `--gate` used):**
   - `python -X utf8 -m dsuite gate list "<dir>"`
   - `python -X utf8 -m dsuite gate show "<dir>" stage1_to_stage2`
   - `python -X utf8 -m dsuite gate approve "<dir>" stage1_to_stage2 --note "<reason>"`
   - Resume Stage 2: `python -X utf8 -m dsuite pipeline <name> --out-dir "<dir>" --resume`

## Guardrails
- Zero silent failover (`HarnessError`), fail-closed secret scan (`SecretLeakError`), anti-oscillation ledger (`decision_ledger.json`).

## Deep Reference Topics
Run `python -X utf8 -m dsuite skills get dialectic-goal-loop --reference <topic>` with any of:
`demo`, `da-loop`, `di`, `premortem-fmea`, `pipelines`, `gates`, `providers`, `orca`.
""",
    )


__all__ = [
    "GUIDE_TOPICS",
    "SKILL_NAMES",
    "list_guide_topics",
    "format_guide_index",
    "get_guide",
    "get_skill_guide",
]
