# Dialectic & Delphi Suite (`dsuite` v2.1.0)

**Bring Your Own Subscriptions (BYOS) · Deterministic Multi-Model Decision Science Suite**

[English](README.md) | [한국어](README.ko.md) | [Orca Integration](docs/orca-integration.md) | [Validation Record](VALIDATION.md) | [Security](SECURITY.md) | [Contributing](CONTRIBUTING.md)

`Python >= 3.10` · **0 External Dependencies** · **4+1 Isolated Local AI CLIs** · **4 Host Ecosystems** · **15 Frameworks (10 CLI Runners + 1 RCF Calculator + 4 Specs)** · **MIT License**

- **BYOS Zero-API Multi-Family Deliberation:** Orchestrate your existing local flat-rate CLI subscriptions (`claude`, `codex`, `agy`, `cursor-agent`, and native `grok`) in clean-room sandboxes with zero pay-as-you-go API keys and zero third-party Python packages.
- **Deterministic Math + Neutral Third-Family Synthesis:** Pure-Python stdlib engines compute all quantitative aggregations, consistency checks, rankings, official AIAG-VDA 2019 FMEA Action Priorities, causal maps, and convergence gates—while a neutral third-family Chair LLM synthesizes blind-shuffled Delphi prose.
- **5-Second Zero-Subscription Demo + CLI-Enforced Decision Gates:** Try `dsuite demo` immediately with zero CLI accounts, pause multi-stage pipelines with `--gate` / `dsuite gate approve|reject`, and run across Antigravity, Claude Code, Codex, and Orca.

### How This Differs From Typical LLM Councils
- **Real cross-lab diversity, $0 extra API cost:** Unlike single-model persona skills (single-family self-preference bias) or OpenRouter API web councils, `dsuite` runs separate local CLI subscriptions (`Claude` × `Codex` × `Gemini` × `Grok`) in isolated empty temp directories.
- **Decision science beyond free-form chat:** Instead of one chat-and-vote loop, `dsuite` implements 10 runnable management methodologies + an RCF baseline calculator (plus 4 cataloged specs) backed by pure-Python math engines—never trusting LLM mental arithmetic.
- **Code-enforced clean-room & human gates:** Fail-closed secret scanning (prompts, full source files, `--read-path`, schemas), prefix/suffix env scrubbing, and SHA-256-bound `--gate` checkpoints replace prompt-only safety disclaimers.

---

## 60-Second Quickstart (Try Offline First — Zero Subscriptions Needed)

### 1. Clone, Install (0 pip deps), and Run the 5-Second Offline Showcase

**macOS / Linux (`bash`):**
```bash
git clone https://github.com/ch-moon/dialectic-delphi-suite.git
cd dialectic-delphi-suite
pip install --no-deps -e .
dsuite demo
```

**Windows (`PowerShell`):**
```powershell
git clone https://github.com/ch-moon/dialectic-delphi-suite.git
cd dialectic-delphi-suite
pip install --no-deps -e .
dsuite demo
```

> **Isolated Install Tip (`venv` / `pipx`):** On PEP 668 managed Python environments (Debian/Ubuntu/Homebrew), install inside a virtual environment (`python3 -m venv .venv && source .venv/bin/activate && pip install --no-deps -e .`) or with `pipx install --editable .`. Prefer zero install? Run `PYTHONPATH=src python -X utf8 -m dsuite demo` (bash) or `$env:PYTHONPATH = "src"; python -X utf8 -m dsuite demo` (PowerShell).

`dsuite demo` completes in under a second in strict mock-only mode with zero CLI logins, running a realistic **3 simulated seats** + neutral-Chair Blind Delphi and a Pre-mortem -> Official AIAG-VDA 2019 FMEA pipeline (demonstrating the classic RPN trap: `S=9, O=2, D=7` [RPN 126] -> **`H`** vs. `S=3, O=6, D=8` [RPN 144] -> **`L`**) and writing offline `report.html` files under `~/.dsuite` (or `--out-dir`).

### 2. Progressive Onboarding: Start with 1 CLI, Scale to 4+1

You do **not** need all five AI subscriptions on Day 1:

| What You Have Logged In | What Works Immediately | Example Command |
| :--- | :--- | :--- |
| **0 CLIs** | Offline `demo`, `route`, `catalog`, `guide`, `aar summary/rcf`, full mock CI | `dsuite demo` |
| **1 CLI** (`claude`, `agy`, `grok`, or `codex`) | Clean-room single-seat audit delegation (`claude`/`agy`/`grok` support `--read-path`, resolved & secret-scanned; `codex` uses neutral `evidence_bundle.md` / `--prompt-file`) | `dsuite delegate --provider claude --prompt "Audit examples/sample_plan.md" --read-path examples` |
| **2 CLIs** (e.g., Claude + Codex) | Quantitative & risk panels (`AHP`, `IDEA`, `NGT`, `Pre-mortem -> FMEA`, `SODA`) and parallel DA critics (`critique-gate`) | `dsuite run ahp --spec examples/ahp_spec.json --providers claude,codex` |
| **3+ CLIs** (3 distinct families) | **True Dialectical Inquiry (`di`)** (strict 3-family separation: Strategy A + Strategy B + neutral Chair) & full 3-family `da-loop` | `dsuite run di --evidence examples/sample_plan.md --premise-a "Integrity first" --premise-b "Simplicity first"` |
| **4 Core CLIs (+ Optional Native `grok`)** | Full 4-family orthogonal Delphi + neutral 3rd-family Chair + `--profile grok_native` | `dsuite doctor --live --strict` |

> **BYOS Quota & No-API-Key Policy:** Plain `dsuite doctor` inspects whichever local CLIs are installed without failing on missing seats; `--strict` validates all 4 core frontier seats (`claude`, `codex`, `agy`, `cursor`, plus installed & authenticated `grok`). Subprocesses strip all sensitive vendor/cloud env prefixes & suffixes and enforce `GROK_DISABLE_API_KEY_AUTH=1` so flat-rate subscriptions are used strictly—with zero silent failover (`allow_failover=False`).

---

## 15 Decision-Science Frameworks (Honest Implementation Breakdown)

`dialectic-delphi-suite` catalogs 15 classical management frameworks grouped by 5 organizational functions in [`src/dsuite/methods/catalog.json`](src/dsuite/methods/catalog.json), keeping host system prompts lean (**2 thin skill stubs, 2 Verdict-5 agents, 0 hooks, 0 always-on rules, 0 MCP servers**) via `dsuite route`, `dsuite catalog`, and `dsuite guide <topic>` (15 topics).

**Implementation Status:** **10 CLI-Runnable Methods** (`cli_runner`) + **1 CLI Baseline Calculator** (`cli_calculator`) + **4 Cataloged Roadmap Specs** (`spec_only`, surfaced by `dsuite route` alongside runnable CLI companions).

| Function | Framework | Status | Deterministic Python vs. LLM Role |
| :--- | :--- | :---: | :--- |
| **1. Knowledge Extraction** | **CTA** (CDM / ACTA / Think-Aloud) | `spec_only` | Roadmap spec in `catalog.json`; `route` pairs with `delphi` / `aar` today. |
| **2. Structuring & Strategy** | **SODA** (Causal Cognitive Mapping) | **`cli_runner`** | LLMs extract stakeholder causal edges -> **Python** preserves comparison/math operators (`<`, `>`, `=`, `%`) and self-loops, runs iterative Tarjan SCCs, bounded cycle detection, Tails/Heads/Hubs/Potent levers, and Mermaid output (`#quot;` escaped). |
| | **Logic Model**, **Scenario Planning**, **BSC** | `spec_only` | Roadmap specs in `catalog.json`; `route` pairs with runnable CLI companions (`di`, `ahp`, `premortem`, `soda`). |
| **3. Judgment & Forecasting** | **Delphi** (Classical / Policy / Modified / Dialectic) | **`cli_runner`** | **Python** pre-validates panel seats, pins SHA-256 `evidence_bundle.md`, runs cryptographic blind shuffle & non-destructive bilingual speaker scrubbing (preserving generic engineering terms like `cursor-based pagination` and `Google Cloud`), enforces checkpoints & chair exclusion (primary + dual chair); **neutral 3rd-family Chair LLM** synthesizes Round 2 prose & structured verdict. |
| | **NGT** (Nominal Group Technique) | **`cli_runner`** | LLMs ideate & vote by canonical `C1..` IDs on per-voter shuffled ballots -> **Python** deduplicates (preserving operators) and computes **Borda**, **Condorcet**, and **exact tie-corrected Kendall's W**. |
| | **AHP** (Analytic Hierarchy Process) | **`cli_runner`** | LLMs submit forward + verified reversed pairwise comparisons -> **Python** debiases position bias, computes unrounded float64 **Saaty eigenvector** (`n <= 10`), `CR <= 0.10`, `worst_triad` revision triggers, and ±10% sensitivity flips. |
| | **IDEA Protocol** (Hemming, 2018) | **`cli_runner`** | LLMs give 4-point estimates (`low`/`best`/`high`/`confidence`) -> **Python** enforces SI case-preserving units (`MW` != `mW`) and round consistency, monotonically projects clamps, standardizes to **80% CI**, and aggregates median / trimmed mean / IQR. |
| | **RCF** (Reference Class Forecasting) | **`cli_calculator`** | `dsuite aar rcf --planned <N>` computes P50/P80 outside-view uplift from `aar_ledger.jsonl` strictly per single metric dimension (`duration` / `cost` / `generic`), requiring `min_samples >= 3` before reporting an active historical baseline. |
| **4. Challenge & Risk** | **Devil's Advocacy (`da-loop`)** | **`cli_runner`** | 3-family loop (default Architect=`agy`, Red Team=`codex`, Beneficiary Persona=`claude`) -> **Python** enforces `CRITICAL <= 2` quotas, real `immutable_anchors_intact`, balanced P1 slots (exempting hard/unflagged security items from the top-3 Red Team cap), consecutive-round oscillation detection, and SHA-256 High-Water Mark finalization. |
| | **Dialectical Inquiry (`di`)** | **`cli_runner`** | Strict 3-family separation (`family_a != family_b != chair`): two distinct families independently author competing Strategy A & B on identical evidence -> scrubbed cross-exam -> 3rd-family Chair synthesis. |
| | **Pre-mortem** (Klein) | **`cli_runner`** | Parallel clean-room failure obituaries + `wysiati` + 6-bias check + **Python** longitudinal `history/` snapshot diffs. |
| | **FMEA** (Official AIAG-VDA 2019) | **`cli_runner`** | Shuffled unanchored S/O/D ratings on canonical `FM-01..` IDs (with Stage 0 identification when run standalone & semantic name compatibility checks) -> **Python** computes conservative Severity aggregation and **official AIAG-VDA 2019 Action Priority (`H`/`M`/`L`)**. |
| **5. Organizational Learning** | **AAR** (After Action Review) | **`cli_runner`** | Allowlisted PII-stripped 4-question debrief persisted to `~/.dsuite/ledger/aar_ledger.jsonl` (feeding `aar rcf`) + draft-only `proposed_rules.md` (human approval gate). |

---

## Official AIAG-VDA 2019 (1st Edition) FMEA Action Priority Table

`src/dsuite/math_engines/fmea.py` implements the complete **100-band (1,000 exact `(S, O, D)` tuples: `H=318`, `M=214`, `L=468`)** official AIAG-VDA 2019 Action Priority table—replacing naive RPN multiplication (`S × O × D`) that notoriously under-ranks catastrophic rare failures:

| Severity (`S`) | Occurrence (`O`) | `D 7–10` | `D 5–6` | `D 2–4` | `D 1` |
| :---: | :---: | :---: | :---: | :---: | :---: |
| **9–10** | **8–10** / **6–7** | **H** | **H** | **H** | **H** |
| **9–10** | **4–5** | **H** | **H** | **H** | **M** |
| **9–10** | **2–3** | **H** | **M** | **L** | **L** |
| **7–8** | **8–10** | **H** | **H** | **H** | **H** |
| **7–8** | **6–7** | **H** | **H** | **H** | **M** |
| **7–8** | **4–5** | **H** | **M** | **M** | **M** |
| **7–8** | **2–3** | **M** | **M** | **L** | **L** |
| **4–6** | **8–10** | **H** | **H** | **M** | **M** |
| **4–6** | **6–7** | **M** | **M** | **M** | **L** |
| **4–6** | **4–5** | **M** | **L** | **L** | **L** |
| **2–3** | **8–10** | **M** | **M** | **L** | **L** |
| *All remaining combinations (`O=1`, `S=1`, `S 4–6 & O 2–3`, `S 2–3 & O 2–7`)* | — | **L** | **L** | **L** | **L** |

**RPN Trap Example:** A catastrophic backup corruption (`S=9, O=2, D=7`, `RPN=126`) is ranked **`H` (High)**, whereas a noisy UI flicker (`S=3, O=6, D=8`, `RPN=144`) with a *higher* RPN is ranked **`L` (Low)**.

---

## Architecture (4-Layer Zero-Dependency Design)

```mermaid
flowchart TD
    HOST["4 Hosts: Antigravity / Claude Code / Codex / Orca + Standalone CLI"] --> GUIDES["Progressive Discovery: 2 Thin SKILL Stubs + dsuite guide / skills get / route / catalog / demo"]
    GUIDES --> RUNNERS["Layer 4: 10 CLI Runners + CLI-Enforced Gated Pipelines (--gate / dsuite gate / --resume)"]
    RUNNERS --> MATH["Layer 3: Pure-Python Math Engines (Saaty AHP, Hemming IDEA, Tie-Corrected NGT, Official AIAG-VDA 2019 FMEA, SODA Tarjan SCC, Triage)"]
    RUNNERS --> CORE["Layer 2: Clean-Room Core (Isolation, Fail-Closed Sanitizer, Packaged Schemas, Evidence Parity, Hash Checkpoints, Gates, Ledger, HTML Report)"]
    CORE --> P1["Pool 1: Claude Code 2.1.358 (Opus 5.6 / Sonnet 5.6)"]
    CORE --> P2["Pool 2: Codex CLI 0.180.0 (GPT-6.3 Astra / 6.2 Sol 500K)"]
    CORE --> P3["Pool 3: Antigravity CLI 1.6.4 (Gemini 4 Neon / Carbon Chair)"]
    CORE --> P4["Pool 4A: Cursor CLI 2026.12.10 (xAI Grok 4.7 Default)"]
    CORE --> P5["Pool 4B: Native xAI Grok CLI 1.0.116 (grok-4.7-build)"]
```

---

## 4-Host Setup & 4+1 Provider Seat Cards

### Host Setup & Compatibility Matrix

| Host | Packaging / Discovery | How to Install / Enable | Notes |
| :--- | :--- | :--- | :--- |
| **Antigravity** | [`plugin.json`](plugin.json) (strict allowed top-level schema) | Clone or place this repository in `~/.gemini/config/plugins/dialectic-delphi-suite/` and enable in **Customizations -> Plugins**; install `dsuite` via `pip install --no-deps -e .`. | 2 thin skills, 2 Verdict-5 agents, 0 hooks, 0 rules, 0 MCP. |
| **Claude Code** | [`.claude-plugin/plugin.json`](.claude-plugin/plugin.json) | Register the repository as a Claude Code plugin (or symlink `skills/*` into `~/.claude/skills/`) + `pip install --no-deps -e .`. | Seat doc named `seats/anthropic-claude.md` so case-insensitive OSes never auto-load `CLAUDE.md`. |
| **Codex** | [`.codex-plugin/plugin.json`](.codex-plugin/plugin.json) | Install via Codex plugin config (or symlink `skills/*` into `~/.codex/skills/`) + `pip install --no-deps -e .`. | Clean-room calls enforce `-s read-only`, `--no-read-memories`, and all 6 `--disable` flags. |
| **Orca (`stablyai/orca`)** | [`docs/orca-integration.md`](docs/orca-integration.md) (**documentation-verified compatibility**) | Install `dsuite` (`pip install --no-deps -e .`) and enable skills in the underlying CLI host(s) Orca launches; optionally add `dsuite doctor` to `orca.yaml`. | Compatible via native agent skills, thin stubs, `dsuite guide orca`, and `--gate` Decision Gates. *(Verified against Orca Format 2 docs: `contributes.skills` is currently a reserved planned field; no fake `orca-plugin.json` is shipped.)* |

### 4+1 Live-Verified Provider Seat Cards (`seats/*.md`)

| Pool / Seat | Seat Card | Default Status | Key Clean-Room Isolation Guarantees |
| :--- | :--- | :--- | :--- |
| **Pool 1 — Anthropic** | [`seats/anthropic-claude.md`](seats/anthropic-claude.md) | Core (Live-Verified) | `claude 2.1.358`, `claude-opus-5-6`, `--setting-sources ""`, `disableAllHooks`, `--permission-mode dontAsk`, server-observed `modelUsage`, Constitution v2 human-principal framing. |
| **Pool 2 — OpenAI** | [`seats/codex.md`](seats/codex.md) | Core (Live-Verified) | `codex 0.180.0`, `gpt-6.3-astra` / `gpt-6.2-sol` (500K), `--no-read-memories`, `--no-subagents`, `--web-search disabled`, all 6 `--disable` flags, `-s read-only`. |
| **Pool 3 — Google** | [`seats/agy.md`](seats/agy.md) | Core Chair (Live-Verified) | `agy 1.6.4`, `gemini-4-neon` / `gemini-4-carbon`, `--mode accept-edits --disable-slash-commands --sandbox` + 6 deny rules, `--json-schema`, automatic brief file for >8 KB prompts. |
| **Pool 4A — xAI (Cursor)** | [`seats/cursor-grok.md`](seats/cursor-grok.md) | Core Default xAI (Live-Verified) | `cursor-agent 2026.12.10`, `grok-4.7-high` / `xhigh`, `--mode ask --trust`, OS-aware `--sandbox`, mandatory **`CURSOR_CONFIG_DIR=<temp>`** (`cursor_user_config_untouched: true`), known `no_zdr` guard. |
| **Pool 4B — xAI (Native CLI)** | [`seats/grok-cli.md`](seats/grok-cli.md) | Live-Verified Opt-In (`--profile grok_native`) | `grok 1.0.116` (`xAI.GrokBuild`, observed `grok-4.7-build`, WinGet auto-discovery), ephemeral **`GROK_HOME=<temp>`** (`grok_user_config_untouched: true`), **`GROK_DISABLE_API_KEY_AUTH=1`**, 13 cross-vendor leak disables, `--permission-mode dontAsk` + `--tools ""` + exact `--disallowed-tools` (`write`) + 5x `--deny` + native `--json-schema` (`structuredOutput`), rejects Cursor `grok-build.cmd` shims. |

*(Optional offline Pool 5: `ollama` default `qwen2.5:7b`, tagged `tier="local"`, `zdr_status="known_zdr"`, never mixed silently into frontier panels.)*

---

## Runnable Examples (`examples/`) & Decision Gate Workflows

Ready-to-run sample inputs live in [`examples/sample_plan.md`](examples/sample_plan.md), [`examples/panel_spec.json`](examples/panel_spec.json), [`examples/panel_spec_grok_native.json`](examples/panel_spec_grok_native.json), and [`examples/ahp_spec.json`](examples/ahp_spec.json).

### Discovery, Routing & Deliberation

```bash
# Version-matched guides (15 plain-text topics) & 15-framework catalog
dsuite guide list
dsuite skills get claude-code-delegate
dsuite route "Should we migrate session auth to short-lived JWT across two regions?"
dsuite catalog

# 4-family blind Delphi (Cursor Grok default, or native Grok CLI via dedicated spec; `"provider": "xai"` also auto-routes by profile)
dsuite run delphi --spec examples/panel_spec.json --profile standard
dsuite run delphi --spec examples/panel_spec_grok_native.json --profile grok_native

# Quantitative & Adversarial runners
dsuite run ahp --spec examples/ahp_spec.json
dsuite run di --evidence examples/sample_plan.md --premise-a "Revocation & integrity first" --premise-b "Latency & simplicity first"
dsuite run idea --question "Multi-region JWT migration total engineering hours" --unit "hours"
dsuite run ngt --topic "Top safeguards before Week 2 canary rollout"
dsuite run soda --problem "Why auth cutovers trigger rollback loops"
dsuite aar record --run-dir "<completed_run_dir>" --planned 8 --actual 11
dsuite aar rcf --planned 10
```

### CLI-Enforced Human Decision Gates (`--gate`)

Decision Gates are **enforced across CLI resumes** (cannot be skipped by omitting flags; persists `gate_required=True` prior to Stage 1 and validates Stage 1 artifact SHA-256, Stage 2 config hash, and `decision_history`; the `--by` operator name is a local audit label, not cryptographic user authentication).

```bash
# Step 1: Run Pre-mortem Stage 1 and pause cleanly at status="awaiting_gate" (Stage 2 skipped)
dsuite pipeline premortem-to-fmea --target examples/sample_plan.md --out-dir ./my_risk_run --gate

# Inspect the generated gate summary & deterministic metrics
dsuite gate list ./my_risk_run
dsuite gate show ./my_risk_run stage1_to_stage2
```

**Path A — Approve and Resume Stage 2** (your `--note` is forwarded directly into Stage 2 FMEA context):
```bash
dsuite gate approve ./my_risk_run stage1_to_stage2 --note "Prioritize mobile refresh race conditions and <60s revocation"
dsuite pipeline premortem-to-fmea --out-dir ./my_risk_run --resume
```

**Path B — Reject and Halt** (`dsuite gate reject` records the rejection and exits `0`; any subsequent `dsuite pipeline ... --resume` exits `3` without running Stage 2—start a revised run in a new `--out-dir` after rejection):
```bash
dsuite gate reject ./my_risk_run stage1_to_stage2 --note "Missing mobile retry telemetry; revise proposal first"
```

---

## Security, Privacy (ZDR) & Clean-Room Invariants

1. **Pre-Flight Fail-Closed Secret Scanner (`core/sanitizer.py`):** Scans prompts, **full source files before line slicing** (UTF-8, UTF-16 LE/BE, and UTF-32 LE/BE in `evidence.py`), `--read-path` targets (UTF-8, UTF-16 LE/BE, and UTF-32 LE/BE), and JSON schemas for OpenAI (`sk-`), Anthropic (`sk-ant-`), Google (`AIza...`), xAI (`xai-...`), Stripe (`sk_live_`/`rk_live_`/`whsec_`), AWS (`AKIA`), GitHub (`ghp_`/`gho_`), GitLab (`glpat-`), Slack (`xox[baprs]-`), Hugging Face (`hf_`), `Authorization: Bearer`, JWT (`eyJ...`), mixed closed & unclosed PEM private keys, and inline/YAML/JSON/camelCase secret assignments (including single-word, dotted, `#`-containing, & multi-word unquoted YAML values, embedded quotes, and Hangul-adjacent tokens, while avoiding false positives on benign code lookups like `os.environ.get(...)`, `request.headers.get(...)`, or typed declarations like `api_key: Optional[str] = None`). Fails closed by default (`SecretLeakError`; opt in with `--redact` for prompts/bundles). For **BOTH single-file AND directory `--read-path`**, verified clean text files are snapshotted ONCE during pre-flight and written directly into `iso_dir/_staged_read_paths/` without re-walking host dirs (eliminating TOCTOU races and physically excluding `.git`, `node_modules`, `.venv`, `__pycache__`, and unscanned binary files so raw/parent directories are **never** exposed to `--add-dir`), failing closed on `.env`, secrets, escaping symlinks or Windows NTFS junctions, unreadable files, >200 files, or >256 KiB per file. Evidence headers emit only relative paths or basenames—never absolute host paths.
2. **Packaged Anti-Shadowing Schemas & Strict JSON (`src/dsuite/schemas/`):** All 14 built-in schemas ship inside the Python wheel (`importlib.resources`) so CWD files can never shadow built-in schemas; `NaN`/`Infinity` and truncated JSON are strictly rejected.
3. **Prefix/Suffix Environment Scrubbing & Strict Exit Checks:** Strips ALL env vars matching sensitive prefixes (`ANTIGRAVITY_*`, `OPENAI_*`, `ANTHROPIC_*`, `AWS_*`, `SLACK_*`, `GROK_*`, `XAI_*`, `GITHUB_*`, `GITLAB_*`, `OPENROUTER_*`, `AZURE_OPENAI_*`, `HF_*`, `HUGGING_FACE_*`) and suffixes (`*_API_KEY`, `*_SECRET_KEY`, `*_ACCESS_KEY`, `*_AUTH_TOKEN`) before merging adapter config vars, while enforcing `DSUITE_GUEST=1`. Providers without `supports_read_paths` (`codex`, `cursor`, `ollama`) fail loudly if `--read-path` is requested; all 5 CLI adapters raise `HarnessError` on any non-zero exit code.
4. **Honest Tri-State ZDR Classification (`core/profiles.py`):** Models carry explicit `zdr_status`: `known_zdr` (local Ollama `qwen2.5:7b`), `no_zdr` (`claude-fable-5-2-*`, hard-blocked without `--allow-no-zdr`), or `unknown` (cloud frontier/unlisted models—never optimistically mislabeled as guaranteed ZDR).
5. **Read-Only Subagent Protocol & Personal Config Protection:** Read-only subagent protocol (`agents/delphi.md`, `agents/dialectic.md`) is enforced by hosts that attach read-only subagent toolsets and acts as a prompt-level guard on hosts that inherit tools; `CURSOR_CONFIG_DIR` and `GROK_HOME` reject `~/.cursor`/`~/.grok` (and child paths) before directory creation. See [`SECURITY.md`](SECURITY.md).

---

## Verification & CI

```bash
python -X utf8 scripts/validate.py
PYTHONPATH=src python -X utf8 -m unittest discover -s tests -v
```

GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) is configured to run `scripts/validate.py`, the full offline `unittest` suite, and an out-of-repo clean wheel install (`pip install --no-deps .` -> verifying all 14 packaged schemas, `python -m dsuite --version`, `dsuite catalog`, `dsuite route`, and `dsuite demo` with `PYTHONPATH` unset) across `windows-latest`, `ubuntu-latest`, and `macos-15-intel` on Python `3.10` and `3.12`. See [`VALIDATION.md`](VALIDATION.md) for local **5/5 live Windows 11 frontier CLI probe results**, adversarial write-denial proofs, and documented boundary limits.

## License

[MIT](LICENSE)
