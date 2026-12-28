# Contributing to Dialectic & Delphi Suite (`dsuite`)

Thank you for contributing to `dialectic-delphi-suite`! This project is built around strict architectural invariants that keep it fast, auditable, portable, and free of bloat.

## Core Engineering Invariants

1. **Zero External Python Dependencies:** All runtime code under `src/dsuite/` and `scripts/validate.py` MUST use **Python 3.10+ standard library only**. Never add third-party packages to `pyproject.toml` `dependencies`.
2. **Deterministic Math, Never LLM Mental Arithmetic:** Quantitative aggregations (Saaty AHP, Hemming IDEA, NGT Borda/Condorcet/Kendall's W, official AIAG-VDA 2019 FMEA Action Priority, SODA causal map analysis, Triage convergence) belong in pure Python under `src/dsuite/math_engines/`.
3. **Clean-Room Security & Zero Silent Failover:**
   - Never bypass `core/isolation.py` (`scrub_env`, `DSUITE_GUEST=1`, tree-kill timeouts, atomic writes) or `core/sanitizer.py` (fail-closed secret scanning).
   - Never introduce silent model/API failover (`allow_failover` defaults to `False`).
   - Never add flags like `--yolo`, `--always-approve`, or `--dangerously-bypass-approvals-and-sandbox` to read-only deliberation seats.
4. **Antigravity Token Hygiene & Zero PII:**
   - Keep `plugin.json` strictly within Antigravity's allowed top-level fields.
   - Keep **exactly 2 thin `SKILL.md` discovery stubs** (`claude-code-delegate`, `dialectic-goal-loop`), **2 Verdict-5 agents** (`delphi.md`, `dialectic.md`), **0 hooks**, **0 always-on rules**, and **0 MCP servers**.
   - Never commit absolute local user home paths, personal usernames, local machine hardware specs, tokens, or run artifacts (`runs/`, `*.jsonl`).
   - Do not create files named `claude.md` / `CLAUDE.md` inside `seats/` (use `seats/anthropic-claude.md` so case-insensitive filesystems never auto-inject reference docs as prompt rules).

## Local Development & Verification Checklist

Before opening a pull request, run all three checks locally:

```bash
# 1. Manifest, schema, catalog, PII/path hygiene, thin-stub, and py_compile check
python -X utf8 scripts/validate.py

# 2. Offline unit, security, and mock E2E test suite (zero network calls)
PYTHONPATH=src python -X utf8 -m unittest discover -s tests -v

# 3. Clean wheel install smoke test (no PYTHONPATH)
pip install --no-deps .
dsuite demo
```

On Windows PowerShell:

```powershell
python -X utf8 scripts/validate.py
$env:PYTHONPATH = "src"
python -X utf8 -m unittest discover -s tests -v
```

## Updating Provider Seat Cards or Schemas

- **Schemas:** Canonical built-in JSON schemas live inside the package at `src/dsuite/schemas/*.json` so they ship inside wheels and cannot be shadowed by files in the current working directory.
- **Seat Cards (`seats/*.md`):** Document only flags and behaviors verified against the CLI binary or upstream source; update `VALIDATION.md` transparently whenever live behavior changes.
- **Dynamic Guides (`src/dsuite/core/guides.py`):** Whenever CLI flags change, update `guides.py` in the same PR so `dsuite skills get` and `dsuite guide` stay version-matched.
