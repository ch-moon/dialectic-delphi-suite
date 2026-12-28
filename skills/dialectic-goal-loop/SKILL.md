---
name: dialectic-goal-loop
description: >-
  Run structured adversarial refinement, CLI-enforced Decision Gates, and risk hardening via
  dsuite: the Dialectic Goal Loop (딸깍 플로우 — Devil's Advocacy Red Team + Beneficiary Persona +
  deterministic Triage Gate), True Dialectical Inquiry (opposing Strategy A vs Strategy B across
  3 distinct families), and Pre-mortem -> FMEA Action Priority pipelines. Activate when the user
  explicitly requests "딸깍 플로우", Red Team / Persona convergence loops, opposing-strategy
  Dialectical Inquiry, or Pre-mortem/FMEA hardening.
---

# Dialectic Goal Loop & Adversarial Inquiry (`dsuite` Discovery Stub)

This thin discovery stub loads the version-matched operational guide directly from the installed `dsuite` CLI so flags, `--gate` workflows, and convergence rules never drift from code.

## Triggers & Anti-Triggers

- **Triggers:** Explicit requests for **"딸깍 플로우"** / **Dialectic Goal Loop** (`da-loop` / `critique-gate`), **True Dialectical Inquiry (`di`)** pitting two opposing strategies from distinct model families against each other, **Pre-mortem -> FMEA** Action Priority (`H`/`M`/`L`) hardening, or **`delphi-to-dialectic`** handoff (optionally paused with `--gate`).
- **Anti-Triggers (Do NOT Use):**
  - **Do NOT use** for trivial edits, single-file bug fixes, quick copy tweaks, or 5-minute reversible changes.
  - **Do NOT auto-trigger** on casual phrases (*"what could go wrong?"*, *"critique this quick note"*, *"make this better"*) without explicit user request or 2-of-3 Rule justification.
  - **Do NOT invoke** inside hooks, cron jobs, or unattended background loops.

## Load the Version-Matched Guide Before Running `dsuite`

Use the installed `dsuite` console script (`pip install --no-deps -e .`), or `PYTHONPATH=src python -X utf8 -m dsuite` from the repository root:

```bash
dsuite skills get dialectic-goal-loop
```

Run `skills get` / `guide` **without `--json`** so the guide prints as clean readable text. Load deep references on demand:

```bash
dsuite route "<problem description>"
dsuite guide <topic>    # demo | da-loop | di | premortem-fmea | pipelines | gates | providers | orca
```

## Hard Security & Architecture Invariants (Always Enforced)

1. **Read-Only Subagent Protocol (Verdict 5):** Enforced by hosts that attach read-only subagent toolsets; acts as a prompt-level guard on hosts that inherit parent tools. `dialectic` authors `00_anchor_lock.json`, `draft_v1.md`, and `draft_v<N+1>.md` syntheses and must **never fabricate** Red Team critiques, Persona scores, or Triage verdicts; the **main session** executes `dsuite critique-gate`, `dsuite finalize`, and `dsuite gate`.
2. **CLI-Enforced Decision Gates (`--gate`):** Gates are enforced across CLI resumes (cannot be skipped by omitting flags; validate Stage 1 SHA-256, Stage 2 config hash, and `decision_history`). Never auto-approve a pending human gate (`stage1_to_stage2`) without explicit human authorization; surface `gate_summary.md` and wait for `dsuite gate approve` or `reject`.
3. **Fail-Closed & Zero Silent Failover:** Clean-room isolation (`DSUITE_GUEST=1`, env scrubbing, fail-closed `sanitizer.py`, `no_zdr` guard) is mandatory. Any error raises `HarnessError` or `SecretLeakError` — report verbatim and stop (`allow_failover=False`).
