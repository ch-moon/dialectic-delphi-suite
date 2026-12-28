#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Upgraded Dialectic Goal Loop Runner (`da_loop.py`, v2.1.0 hardened).

Hardened guarantees:
1. Default 3-family orthogonality: `architect_engine = "agy"` (Google) separated from
   Red Team (`codex` / OpenAI) and Beneficiary Persona (`claude` / Anthropic).
2. Hides numeric pass thresholds (`min_viability_score`, `min_persona_acceptance_score`)
   from critic prompts to eliminate evaluator score-gaming.
3. Snapshots + SHA-256 verifies every evaluated `draft_vN.md` (`v{N}_evaluated_draft.md`)
   so `finalize_da_loop()` always promotes the exact evaluated content (never unreviewed edits).
4. Fails loudly on corrupted `run_state.json` (never silently resets state).
5. Uses `dsuite.__version__` dynamically and safe `fenced()` wrapping everywhere.
"""

from __future__ import annotations

import concurrent.futures
import datetime
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from dsuite import __version__
from dsuite.core.checkpoint import (
    RunCheckpoint,
    atomic_write_json,
    atomic_write_text,
    make_run_dir,
)
from dsuite.core.evidence import hash_text
from dsuite.core.gates import load_run_state_strict
from dsuite.core.isolation import HarnessError
from dsuite.core.ledger import DecisionLedger
from dsuite.core.profiles import (
    claude_constitution_v2_framing,
    codex_hierarchy_framing,
    constitutional_framing,
    get_profile,
    get_seat_config,
)
from dsuite.core.report_html import write_report_html
from dsuite.core.sanitizer import sanitize_text
from dsuite.core.schemas import fenced, load_builtin_schema, validate_payload
from dsuite.math_engines.triage import evaluate_triage_gate, score_verdict
from dsuite.providers.base import ProviderAdapter, ProviderRequest
from dsuite.providers.registry import canonical_provider_name, get_provider


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_KNOWN_PROVIDER_FAMILY: Dict[str, str] = {
    "claude": "anthropic",
    "codex": "openai",
    "gemini": "google",
    "agy": "google",
    "cursor": "xai",
    "grok": "xai",
}


def _effective_family(canon_provider: str, adapter: ProviderAdapter) -> str:
    fam = (adapter.capabilities.family or "").lower()
    if fam and fam not in ("mock", "unknown"):
        return fam
    return _KNOWN_PROVIDER_FAMILY.get(canon_provider, fam)


def _resolve_adapter(
    name: str,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
    *,
    strict_mock_only: bool = False,
) -> ProviderAdapter:
    canon = canonical_provider_name(name)
    if providers_override:
        if name in providers_override:
            return providers_override[name]
        if canon in providers_override:
            return providers_override[canon]
    if strict_mock_only:
        raise HarnessError(
            f"strict_mock_only=True forbids fallback to live provider '{name}' (not found in providers_override)."
        )
    return get_provider(canon)


def _assert_da_loop_three_families(
    architect_engine: str,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
) -> None:
    """Enforces 3-family separation across Architect, Red Team (codex), and Persona (claude)."""
    canon_arch = canonical_provider_name(architect_engine)
    if canon_arch == "mock":
        return
    arch_ad = _resolve_adapter(architect_engine, providers_override)
    rt_ad = _resolve_adapter("codex", providers_override)
    pr_ad = _resolve_adapter("claude", providers_override)
    arch_fam = _effective_family(canon_arch, arch_ad)
    rt_fam = _effective_family("codex", rt_ad)
    pr_fam = _effective_family("claude", pr_ad)
    if canon_arch in ("codex", "claude") or (arch_fam and arch_fam not in ("mock", "unknown", "local") and arch_fam in (rt_fam, pr_fam)):
        raise HarnessError(
            f"Dialectic Goal Loop requires 3 DISTINCT model families across Architect ('{architect_engine}' -> {arch_fam}), "
            f"Red Team ('codex' -> {rt_fam}), and Beneficiary Persona ('claude' -> {pr_fam}). "
            "Use a third-family architect (default: 'agy', or 'gemini' / 'cursor' / 'grok')."
        )


def _seat_defaults(
    adapter: ProviderAdapter,
    provider_name: str,
    profile: str,
    *,
    explicit_model: Optional[str] = None,
) -> Tuple[str, Optional[str], Optional[str]]:
    if adapter.capabilities.tier in ("mock", "local") or explicit_model:
        return explicit_model or adapter.default_model, None, None
    seat = get_seat_config(provider_name, profile=profile)
    return seat.model, seat.effort, seat.verbosity


def _redact_pass_thresholds(anchor: Mapping[str, Any]) -> Dict[str, Any]:
    """Returns a critic-safe view of `anchor` with numeric pass thresholds hidden."""
    clean = dict(anchor)
    criteria = clean.get("convergence_criteria")
    if isinstance(criteria, Mapping):
        clean["convergence_criteria"] = {
            k: v
            for k, v in criteria.items()
            if k not in ("min_viability_score", "min_persona_acceptance_score")
        }
    return clean


# ============================================================================
# Deterministic Quota Clamping & Prompt Builders (Backward-Compat Exported)
# ============================================================================

def enforce_critical_quotas(
    redteam_data: Dict[str, Any],
    persona_data: Dict[str, Any],
    max_critical_per_agent: int = 2,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Hard-caps CRITICAL issues per critic to prevent endless nitpicking loops."""
    crit_count = 0
    for item in redteam_data.get("attack_vectors", []):
        if item.get("severity") == "CRITICAL":
            crit_count += 1
            if crit_count > max_critical_per_agent:
                item["severity"] = "MAJOR"
                item["concrete_remediation"] = (
                    "[Harness Quota Downgraded CR->MJ] " + str(item.get("concrete_remediation", ""))
                )

    p_crit_count = 0
    for item in persona_data.get("rejection_points", []):
        if item.get("severity") == "CRITICAL":
            p_crit_count += 1
            if p_crit_count > max_critical_per_agent:
                item["severity"] = "MAJOR"
                item["simplification_demand"] = (
                    "[Harness Quota Downgraded CR->MJ] " + str(item.get("simplification_demand", ""))
                )

    return redteam_data, persona_data


def build_redteam_prompt(anchor: Mapping[str, Any], draft_content: str, iteration: int) -> str:
    """Constructs the zero-context adversarial Red Team prompt with hidden numeric pass thresholds."""
    draft_block = fenced(draft_content, "markdown")
    blind_anchor = _redact_pass_thresholds(anchor)
    framing = codex_hierarchy_framing(role=f"adversarial Technical & Operational Red Team (Iteration {iteration})")
    return f"""{framing}

You have ZERO attachment to the author of the draft below. Your sole mission is to find structural,
logical, technical, cost, or execution flaws that will cause this solution to FAIL in reality.

### 1. TARGET GOAL & IMMUTABLE CONSTRAINTS (ANCHOR)
{fenced(json.dumps(blind_anchor, ensure_ascii=False, indent=2), "json")}

### 2. ARTIFACT UNDER ATTACK (DRAFT v{iteration})
{draft_block}

### 3. STRICT HARNESS RULES FOR YOUR ATTACK
1. **No Performative Nitpicking**: Attack real execution bottlenecks, hidden operational costs, unstated fragile assumptions, and edge cases.
2. **Strict Severity Quota**: Mark at most **2** issues as `CRITICAL`. Reserve `CRITICAL` strictly for dealbreakers that guarantee failure or violate `immutable_non_negotiables` / `must_have_deliverables`. Output **0** `CRITICAL` if there are no true dealbreakers.
3. **Anti-Bloat Remediation**: Propose lean, high-leverage fixes that do not turn the solution into bureaucracy.
4. **Preserve Unbroken Strengths**: Explicitly list sharp mechanisms in `unbroken_strengths` that survived attack.
5. **Anchor Audit**: Verify whether every `immutable_non_negotiables` and `must_have_deliverables` item remains intact.

Respond strictly in the enforced JSON Schema format.
"""


def build_persona_prompt(anchor: Mapping[str, Any], draft_content: str, iteration: int) -> Tuple[str, str]:
    """Constructs system & user prompts for Beneficiary Persona Rejection Simulation (thresholds hidden)."""
    persona = anchor.get("beneficiary_persona", {})
    blind_criteria = _redact_pass_thresholds(anchor).get("convergence_criteria", {})
    role_desc = str(persona.get("role_and_context", "A busy, skeptical decision-maker"))
    sys_prompt = (
        claude_constitution_v2_framing(role=f"Beneficiary Persona Simulator embodying: {role_desc}")
        + "\n\nEmbody the beneficiary persona candidly. Identify real friction, cognitive overload, "
        "and defensive over-engineering that would cause immediate abandonment."
    )
    draft_block = fenced(draft_content, "markdown")
    user_prompt = f"""Embody the following Beneficiary Persona 100% and evaluate Draft v{iteration} through a **Rejection & Abandonment Simulation**.

### 1. YOUR PERSONA PROFILE & CONSTRAINTS
{fenced(json.dumps(persona, ensure_ascii=False, indent=2), "json")}

### 2. GOAL & MUST-HAVE DELIVERABLES
{fenced(json.dumps(blind_criteria, ensure_ascii=False, indent=2), "json")}

### 3. THE PROPOSED SOLUTION HANDED TO YOU (DRAFT v{iteration})
{draft_block}

### 4. STRICT SIMULATION INSTRUCTIONS
1. **Rejection Test**: Pinpoint the exact section or requirement where you would sigh, close the document, or refuse to execute it.
2. **Hunt Down Defensive Over-Engineering**: List supplier-centric bloat to prune in `over_engineered_bloat_to_cut`.
3. **Strict CRITICAL Quota**: Mark at most **2** issues `CRITICAL` only for true abandonment triggers. If genuinely usable today, output **0** `CRITICAL` issues and set `would_adopt_immediately: true`.

Respond strictly matching the JSON schema.
"""
    return sys_prompt, user_prompt


# ============================================================================
# Core Steps: Anchor, Thesis, Parallel Critique, Triage Gate, Synthesis
# ============================================================================

def generate_anchor_lock(
    goal: str,
    persona_hint: Optional[str],
    run_dir: Path,
    engine: str = "agy",
    *,
    profile: str = "standard",
    redact_secrets: bool = False,
    allow_no_zdr: bool = False,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
) -> Dict[str, Any]:
    """Generates and validates 00_anchor_lock.json."""
    clean_goal, _ = sanitize_text(str(goal).strip(), redact=redact_secrets, source="da_loop goal")
    clean_persona: Optional[str] = None
    if persona_hint:
        clean_persona, _ = sanitize_text(str(persona_hint).strip(), redact=redact_secrets, source="da_loop persona")

    run_dir = Path(run_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    anchor_path = run_dir / "00_anchor_lock.json"

    adapter = _resolve_adapter(engine, providers_override)
    model, effort, verbosity = _seat_defaults(adapter, engine, profile)
    prof_obj = get_profile(profile)
    schema = load_builtin_schema("anchor_schema.json")[1]

    sys_prompt = constitutional_framing(
        adapter.capabilities.family if adapter.capabilities.family != "mock" else engine,
        role="Master Systems Architect & Product Strategist",
    )
    user_prompt = f"""Define the Anchor & Persona Lock for the following Goal:

### GOAL
{clean_goal}

### ADDITIONAL PERSONA CONTEXT (IF ANY)
{clean_persona or "Infer the most realistic, high-stakes final beneficiary persona who will directly consume or execute the output."}

### INSTRUCTIONS
1. Make `beneficiary_persona` realistic and constrained (time, budget, patience, jargon tolerance).
2. Define 3-4 sharp `immutable_non_negotiables` that must never be watered down.
3. Set `convergence_criteria`:
   - `min_viability_score`: 82
   - `min_persona_acceptance_score`: 82
   - `max_critical_issues`: 0
   - `must_have_deliverables`: 3-5 concrete required components.
"""
    resp = adapter.invoke(
        ProviderRequest(
            prompt=user_prompt,
            system_prompt=sys_prompt,
            model=model,
            effort=effort,
            verbosity=verbosity,
            schema=schema,
            timeout_sec=prof_obj.timeout_sec,
            allow_no_zdr=allow_no_zdr,
            allow_failover=False,
            redact_secrets=redact_secrets,
            extra_metadata={"role": "da_anchor", "stage": "anchor"},
        )
    )
    anchor = resp.structured if isinstance(resp.structured, dict) else json.loads(resp.text)
    validate_payload(anchor, schema, label="Anchor Lock")

    criteria = anchor.setdefault("convergence_criteria", {})
    criteria["max_critical_issues"] = 0
    criteria["min_viability_score"] = max(75, min(90, int(criteria.get("min_viability_score", 82))))
    criteria["min_persona_acceptance_score"] = max(
        75, min(90, int(criteria.get("min_persona_acceptance_score", 82)))
    )
    atomic_write_json(anchor_path, anchor)
    return anchor


def generate_initial_thesis(
    anchor: Mapping[str, Any],
    run_dir: Path,
    engine: str = "agy",
    *,
    profile: str = "standard",
    redact_secrets: bool = False,
    allow_no_zdr: bool = False,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
) -> str:
    """Generates Draft v1 (Thesis) grounded on the locked Anchor."""
    run_dir = Path(run_dir).resolve()
    draft_path = run_dir / "draft_v1.md"

    adapter = _resolve_adapter(engine, providers_override)
    model, effort, verbosity = _seat_defaults(adapter, engine, profile)
    prof_obj = get_profile(profile)

    sys_prompt = constitutional_framing(
        adapter.capabilities.family if adapter.capabilities.family != "mock" else engine,
        role="Principal Architect & Problem Solver",
    )
    user_prompt = f"""Create the full initial deliverable (Draft v1 - Thesis) based on this locked Anchor specification:

{fenced(json.dumps(anchor, ensure_ascii=False, indent=2), "json")}

### REQUIREMENTS
1. Directly address every item in `must_have_deliverables`.
2. Respect `constraints_and_scarcity` and avoid triggering `instant_rejection_triggers`.
3. Uphold all `immutable_non_negotiables` with sharp, concrete mechanisms and action steps.
4. Output ONLY the clean standalone Markdown artifact content.
"""
    resp = adapter.invoke(
        ProviderRequest(
            prompt=user_prompt,
            system_prompt=sys_prompt,
            model=model,
            effort=effort,
            verbosity=verbosity,
            timeout_sec=prof_obj.timeout_sec,
            allow_no_zdr=allow_no_zdr,
            allow_failover=False,
            redact_secrets=redact_secrets,
            extra_metadata={"role": "da_thesis", "stage": "thesis"},
        )
    )
    atomic_write_text(draft_path, resp.text)
    return resp.text


def run_parallel_adversarial_critique(
    anchor: Mapping[str, Any],
    draft_content: str,
    run_dir: Path,
    iteration: int,
    codex_model: Optional[str] = None,
    claude_model: Optional[str] = None,
    *,
    profile: str = "standard",
    redact_secrets: bool = False,
    allow_no_zdr: bool = False,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], float]:
    """Runs Codex (Red Team) and Claude (Beneficiary Persona) concurrently and clamps CRITICAL quotas."""
    t0 = time.monotonic()
    run_dir = Path(run_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    redteam_out_path = run_dir / f"v{iteration}_redteam_codex.json"
    persona_out_path = run_dir / f"v{iteration}_persona_claude.json"

    codex_adapter = _resolve_adapter("codex", providers_override)
    claude_adapter = _resolve_adapter("claude", providers_override)
    prof_obj = get_profile(profile)

    c_def_model, c_def_effort, c_def_verb = _seat_defaults(codex_adapter, "codex", profile, explicit_model=codex_model)
    a_def_model, a_def_effort, a_def_verb = _seat_defaults(claude_adapter, "claude", profile, explicit_model=claude_model)

    rt_schema = load_builtin_schema("redteam_schema.json")[1]
    pr_schema = load_builtin_schema("persona_schema.json")[1]

    rt_prompt = build_redteam_prompt(anchor, draft_content, iteration)
    p_sys_prompt, p_user_prompt = build_persona_prompt(anchor, draft_content, iteration)

    rt_req = ProviderRequest(
        prompt=rt_prompt,
        system_prompt="",
        model=codex_model or c_def_model,
        effort=c_def_effort,
        verbosity=c_def_verb,
        schema=rt_schema,
        timeout_sec=prof_obj.timeout_sec,
        allow_no_zdr=allow_no_zdr,
        allow_failover=False,
        redact_secrets=redact_secrets,
        extra_metadata={"role": "da_redteam", "iteration": iteration},
    )
    pr_req = ProviderRequest(
        prompt=p_user_prompt,
        system_prompt=p_sys_prompt,
        model=claude_model or a_def_model,
        effort=a_def_effort,
        verbosity=a_def_verb,
        schema=pr_schema,
        timeout_sec=prof_obj.timeout_sec,
        allow_no_zdr=allow_no_zdr,
        allow_failover=False,
        redact_secrets=redact_secrets,
        extra_metadata={"role": "da_persona", "iteration": iteration},
    )

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f_rt = pool.submit(codex_adapter.invoke, rt_req)
        f_pr = pool.submit(claude_adapter.invoke, pr_req)
        rt_resp = f_rt.result()
        pr_resp = f_pr.result()

    redteam_res = rt_resp.structured if isinstance(rt_resp.structured, dict) else json.loads(rt_resp.text)
    persona_res = pr_resp.structured if isinstance(pr_resp.structured, dict) else json.loads(pr_resp.text)

    validate_payload(redteam_res, rt_schema, label="Red Team")
    validate_payload(persona_res, pr_schema, label="Persona")

    redteam_res, persona_res = enforce_critical_quotas(redteam_res, persona_res, max_critical_per_agent=2)

    atomic_write_json(redteam_out_path, redteam_res)
    atomic_write_json(persona_out_path, persona_res)
    elapsed = round(time.monotonic() - t0, 3)
    return redteam_res, persona_res, elapsed


def _load_prior_verdicts(run_dir: Path, current_iteration: int) -> List[Dict[str, Any]]:
    prior: List[Dict[str, Any]] = []
    for it in range(1, current_iteration):
        vp = run_dir / f"v{it}_triage_verdict.json"
        if vp.is_file():
            try:
                data = json.loads(vp.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise HarnessError(f"Corrupted prior verdict file {vp}: {exc}") from exc
            if isinstance(data, dict):
                prior.append(data)
    return prior


def _load_run_state(run_dir: Path) -> Dict[str, Any]:
    """Loads run_state.json strictly (fails loudly if corrupted)."""
    loaded = load_run_state_strict(run_dir)
    if loaded is not None:
        loaded.setdefault("iterations", [])
        loaded.setdefault("oscillation_warnings", [])
        return loaded
    return {
        "schema_version": __version__,
        "created_at": _utc_now_iso(),
        "updated_at": _utc_now_iso(),
        "run_dir": str(run_dir),
        "status": "in_progress",
        "high_water_mark": None,
        "oscillation_warnings": [],
        "iterations": [],
    }


def _update_run_state(
    run_dir: Path,
    iteration: int,
    verdict: Mapping[str, Any],
    elapsed_sec: float,
    ledger_state: Mapping[str, Any],
    *,
    draft_sha256: str,
    evaluated_snapshot_path: Path,
) -> Dict[str, Any]:
    state = _load_run_state(run_dir)
    iters = [it for it in state.get("iterations", []) if int(it.get("iteration", 0)) != iteration]
    combined = float(verdict.get("combined_score", score_verdict(verdict)))

    iters.append({
        "iteration": iteration,
        "recorded_at": _utc_now_iso(),
        "elapsed_sec": elapsed_sec,
        "converged": bool(verdict.get("converged", False)),
        "immutable_anchors_intact": bool(verdict.get("immutable_anchors_intact", True)),
        "scores": dict(verdict.get("scores", {})),
        "combined_score": combined,
        "approved_patch_count": len(verdict.get("approved_patches", [])),
        "dropped_critique_count": len(verdict.get("dropped_critiques", [])),
        "oscillation_detected": bool(verdict.get("oscillation_detected", False)),
        "draft_file": str(run_dir / f"draft_v{iteration}.md"),
        "evaluated_draft_snapshot": str(evaluated_snapshot_path),
        "draft_sha256": draft_sha256,
        "triage_file": str(run_dir / f"v{iteration}_triage_verdict.json"),
    })
    iters.sort(key=lambda x: int(x.get("iteration", 0)))
    state["iterations"] = iters

    best_entry = max(
        iters,
        key=lambda x: (
            1 if x.get("converged") else 0,
            1 if x.get("immutable_anchors_intact", True) else 0,
            float(x.get("combined_score", -1e9)),
            int(x.get("iteration", 0)),
        ),
    )
    state["high_water_mark"] = {
        "best_iteration": int(best_entry["iteration"]),
        "best_combined_score": best_entry["combined_score"],
        "converged": best_entry["converged"],
        "draft_file": best_entry["draft_file"],
        "evaluated_draft_snapshot": best_entry["evaluated_draft_snapshot"],
        "draft_sha256": best_entry["draft_sha256"],
        "scores": best_entry["scores"],
    }

    warnings: List[Any] = list(ledger_state.get("oscillation_warnings", []))
    osc_details = verdict.get("oscillation_details")
    if isinstance(osc_details, dict) and osc_details.get("oscillation_detected"):
        rec = osc_details.get("recommendation")
        if rec and not any((isinstance(w, dict) and w.get("warning") == rec) or w == rec for w in warnings):
            warnings.append({
                "iteration": iteration,
                "warning": rec,
                "ping_pong_targets": osc_details.get("ping_pong_targets", []),
                "score_seesaw": osc_details.get("score_seesaw", False),
            })
    state["oscillation_warnings"] = warnings
    state["latest_iteration"] = iteration
    state["converged"] = bool(verdict.get("converged", False))
    state["status"] = "converged" if state["converged"] else "in_progress"
    state["updated_at"] = _utc_now_iso()

    atomic_write_json(run_dir / "run_state.json", state)
    return state


def run_triage_and_convergence_gate(
    anchor: Mapping[str, Any],
    redteam_res: Mapping[str, Any],
    persona_res: Mapping[str, Any],
    iteration: int,
    run_dir: Path,
    *,
    draft_text: Optional[str] = None,
    history_verdicts: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Dict[str, Any]:
    """Deterministic Triage & Convergence Gate backed by math_engines.triage."""
    run_dir = Path(run_dir).resolve()
    prior = list(history_verdicts) if history_verdicts is not None else _load_prior_verdicts(run_dir, iteration)
    if draft_text is None:
        dp = run_dir / f"draft_v{iteration}.md"
        if dp.is_file():
            draft_text = dp.read_text(encoding="utf-8")

    verdict = evaluate_triage_gate(
        anchor=anchor,
        redteam_res=redteam_res,
        persona_res=persona_res,
        iteration=iteration,
        history_verdicts=prior,
        draft_text=draft_text,
    )
    triage_schema = load_builtin_schema("triage_schema.json")[1]
    validate_payload(verdict, triage_schema, label="Triage Verdict")
    atomic_write_json(run_dir / f"v{iteration}_triage_verdict.json", verdict)
    return verdict


def generate_synthesis(
    anchor: Mapping[str, Any],
    previous_draft: str,
    redteam_res: Mapping[str, Any],
    persona_res: Mapping[str, Any],
    triage_verdict: Mapping[str, Any],
    next_iteration: int,
    run_dir: Path,
    engine: str = "agy",
    *,
    profile: str = "standard",
    redact_secrets: bool = False,
    allow_no_zdr: bool = False,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
) -> str:
    """Produces Draft v(N+1) (Synthesis) using safe `fenced()` wrapping and pinned Immutable Anchors."""
    run_dir = Path(run_dir).resolve()
    out_path = run_dir / f"draft_v{next_iteration}.md"

    adapter = _resolve_adapter(engine, providers_override)
    model, effort, verbosity = _seat_defaults(adapter, engine, profile)
    prof_obj = get_profile(profile)

    unbroken_strengths = redteam_res.get("unbroken_strengths", [])
    resonating_elements = persona_res.get("resonating_elements", [])
    bloat_to_cut = persona_res.get("over_engineered_bloat_to_cut", [])
    approved_patches = triage_verdict.get("approved_patches", [])
    osc_note = ""
    if triage_verdict.get("oscillation_detected"):
        osc_note = (
            "\n### OSCILLATION GUARD WARNING\n"
            f"{triage_verdict.get('oscillation_details', {}).get('recommendation', 'Stabilize oscillating sections.')}\n"
        )

    sys_prompt = constitutional_framing(
        adapter.capabilities.family if adapter.capabilities.family != "mock" else engine,
        role="Master Dialectic Synthesizer (anti-averaging, anchor-preserving)",
    )
    user_prompt = f"""Evolve Draft v{next_iteration - 1} into **Draft v{next_iteration}** following strict Harness Engineering constraints:

### 1. IMMUTABLE NON-NEGOTIABLES (MUST NEVER BE WATERED DOWN)
{fenced(json.dumps(anchor.get("immutable_non_negotiables", []), ensure_ascii=False, indent=2), "json")}

### 2. STRENGTHS & RESONATING ELEMENTS TO PRESERVE INTACT
- **Red Team Verified Strengths:** {json.dumps(unbroken_strengths, ensure_ascii=False)}
- **Persona Loved Elements:** {json.dumps(resonating_elements, ensure_ascii=False)}

### 3. BLOAT TO PRUNE (PERSONA FLAGGED OVER-ENGINEERING)
{fenced(json.dumps(bloat_to_cut, ensure_ascii=False, indent=2), "json")}

### 4. TRIAGE-APPROVED PATCHES TO EXECUTE (DO NOT INVENT EXTRA BUREAUCRACY)
{fenced(json.dumps(approved_patches, ensure_ascii=False, indent=2), "json")}
{osc_note}
### 5. PREVIOUS DRAFT (v{next_iteration - 1})
{fenced(previous_draft, "markdown")}

### SYNTHESIS EXECUTION RULES
1. Resolve every `P0_DEALBREAKER` and `P1_HIGH_VALUE` patch concretely.
2. Cut or simplify sections in `BLOAT TO PRUNE` to reduce Beneficiary Persona cognitive load.
3. Output the complete, standalone Markdown document for Draft v{next_iteration} (no placeholders).
"""
    resp = adapter.invoke(
        ProviderRequest(
            prompt=user_prompt,
            system_prompt=sys_prompt,
            model=model,
            effort=effort,
            verbosity=verbosity,
            timeout_sec=prof_obj.timeout_sec,
            allow_no_zdr=allow_no_zdr,
            allow_failover=False,
            redact_secrets=redact_secrets,
            extra_metadata={"role": "da_synthesis", "next_iteration": next_iteration},
        )
    )
    atomic_write_text(out_path, resp.text)
    return resp.text


# ============================================================================
# Finalization & Report Compiler
# ============================================================================

def write_final_report(
    run_dir: Path,
    anchor: Mapping[str, Any],
    history: Sequence[Mapping[str, Any]],
    best_iter: int,
    best_draft: str,
    total_elapsed: float,
    *,
    oscillation_warnings: Optional[Sequence[Any]] = None,
    high_water_mark: Optional[Mapping[str, Any]] = None,
) -> Tuple[Path, Path, Path]:
    """Saves FINAL_GOAL_ARTIFACT.md, ORCHESTRATION_REPORT.md, and offline report.html."""
    run_dir = Path(run_dir).resolve()
    final_artifact_path = run_dir / "FINAL_GOAL_ARTIFACT.md"
    report_path = run_dir / "ORCHESTRATION_REPORT.md"
    html_path = run_dir / "report.html"

    atomic_write_text(final_artifact_path, best_draft)

    rows = []
    for h in history:
        it = h["iteration"]
        triage = h.get("triage", h)
        sc = triage.get("scores", {})
        conv = "YES" if triage.get("converged") else "NO"
        anch = "OK" if triage.get("immutable_anchors_intact", True) else "VIOLATED"
        rows.append(
            f"| v{it} | {sc.get('redteam_viability', 0)}/100 | {sc.get('persona_acceptance', 0)}/100 | "
            f"{sc.get('critical_redteam_count', 0)} | {sc.get('critical_persona_count', 0)} | "
            f"{anch} | {len(triage.get('approved_patches', []))} | {len(triage.get('dropped_critiques', []))} | {conv} |"
        )
    table_md = "\n".join(rows)

    osc_block = ""
    if oscillation_warnings:
        bullets = "\n".join(
            f"- {w.get('warning', str(w)) if isinstance(w, dict) else str(w)}"
            for w in oscillation_warnings
        )
        osc_block = f"\n## Oscillation Warnings\n\n{bullets}\n"

    persona = anchor.get("beneficiary_persona", {})
    anchors_md = "\n".join(f"  - {x}" for x in anchor.get("immutable_non_negotiables", []))
    report_md = f"""# Dialectic Goal Orchestration Report (v{__version__})

- **Run Directory:** `{run_dir}`
- **Total Elapsed:** `{total_elapsed:.1f}s`
- **Adopted High-Water Mark Version:** `v{best_iter}` (`FINAL_GOAL_ARTIFACT.md`)

---

## 1. Anchor & Beneficiary Persona Lock

- **Goal Summary:** {anchor.get('goal_summary', '')}
- **Beneficiary Persona:** {persona.get('role_and_context', '')}
- **Constraints & Scarcity:** {", ".join(persona.get('constraints_and_scarcity', []))}
- **Instant Rejection Triggers:** {", ".join(persona.get('instant_rejection_triggers', []))}
- **Immutable Non-Negotiables:**
{anchors_md}

---

## 2. Adversarial Convergence Trajectory (Codex Red Team x Claude Persona)

| Version | RedTeam Viability | Persona Acceptance | RT CRIT | PR CRIT | Anchors | Approved Patches | Dropped | Converged |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
{table_md}
{osc_block}
---

## 3. Artifacts

- `00_anchor_lock.json`: Beneficiary Persona & Immutable Non-Negotiables
- `draft_v1.md` .. `draft_v{max(1, len(history))}.md`: Thesis & Synthesis snapshots
- `v*_evaluated_draft.md`: SHA-256-verified exact draft snapshots evaluated at each gate
- `v*_redteam_codex.json` / `v*_persona_claude.json`: Isolated evaluator outputs
- `v*_triage_verdict.json`: Deterministic Triage Gate verdicts
- `decision_ledger.json` & `run_state.json`: Anti-oscillation & High-Water Mark state
- `FINAL_GOAL_ARTIFACT.md`: Final promoted artifact (`v{best_iter}`)
- `report.html`: Self-contained offline visual HTML report
"""
    atomic_write_text(report_path, report_md)

    write_report_html(
        html_path,
        method="da-loop",
        title=f"Dialectic Goal Loop: {anchor.get('goal_summary', run_dir.name)}",
        data={
            "history": list(history),
            "best_iter": best_iter,
            "high_water_mark": dict(high_water_mark or {}),
            "oscillation_warnings": list(oscillation_warnings or []),
        },
        subtitle=f"High-Water Mark: v{best_iter} | Elapsed: {total_elapsed:.1f}s",
    )
    return final_artifact_path, report_path, html_path


def run_critique_gate(
    run_dir: Path | str,
    iteration: int,
    *,
    codex_model: Optional[str] = None,
    claude_model: Optional[str] = None,
    profile: str = "standard",
    redact_secrets: bool = False,
    allow_no_zdr: bool = False,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
) -> Dict[str, Any]:
    """
    Runs a single Parallel Adversarial Critique + Deterministic Triage Gate pass on `draft_v{iteration}.md`,
    snapshotting and SHA-256-pinning the exact evaluated draft and updating `decision_ledger.json` & `run_state.json`.
    """
    rdir = Path(run_dir).expanduser().resolve()
    anchor_path = rdir / "00_anchor_lock.json"
    draft_path = rdir / f"draft_v{iteration}.md"

    if not anchor_path.is_file():
        raise HarnessError(f"Anchor file missing: {anchor_path}")
    if not draft_path.is_file():
        raise HarnessError(f"Draft file missing: {draft_path}")

    anchor = json.loads(anchor_path.read_text(encoding="utf-8"))
    raw_draft_content = draft_path.read_text(encoding="utf-8")
    # Sanitize BEFORE snapshotting so snapshot & verified SHA-256 match exact text evaluated by critics!
    draft_content, _ = sanitize_text(
        raw_draft_content,
        redact=redact_secrets,
        source=f"da_loop draft_v{iteration}",
    )
    draft_sha = hash_text(draft_content)

    # Snapshot exact evaluated draft so finalize promotes the exact content critics saw
    snapshot_path = atomic_write_text(rdir / f"v{iteration}_evaluated_draft.md", draft_content)

    rt_res, pr_res, elapsed = run_parallel_adversarial_critique(
        anchor=anchor,
        draft_content=draft_content,
        run_dir=rdir,
        iteration=iteration,
        codex_model=codex_model,
        claude_model=claude_model,
        profile=profile,
        redact_secrets=redact_secrets,
        allow_no_zdr=allow_no_zdr,
        providers_override=providers_override,
    )

    triage = run_triage_and_convergence_gate(
        anchor=anchor,
        redteam_res=rt_res,
        persona_res=pr_res,
        iteration=iteration,
        run_dir=rdir,
        draft_text=draft_content,
    )

    ledger = DecisionLedger(rdir)
    ledger_state = ledger.record_iteration(
        iteration=iteration,
        verdict=triage,
        combined_score=triage.get("combined_score"),
        draft_path=draft_path,
        verified_draft_sha256=draft_sha,
        snapshot_file=snapshot_path,
    )
    run_state = _update_run_state(
        rdir,
        iteration,
        triage,
        elapsed,
        ledger_state,
        draft_sha256=draft_sha,
        evaluated_snapshot_path=snapshot_path,
    )

    return {
        "run_dir": str(rdir),
        "iteration": iteration,
        "draft_sha256": draft_sha,
        "elapsed_sec": elapsed,
        "triage": triage,
        "high_water_mark": run_state.get("high_water_mark"),
        "oscillation_warnings": run_state.get("oscillation_warnings", []),
        "run_state_path": str(rdir / "run_state.json"),
        "decision_ledger_path": str(ledger.path),
    }


def _resolve_verified_best_draft(
    rdir: Path,
    best_iter: int,
    hwm: Mapping[str, Any],
    *,
    run_state: Optional[Mapping[str, Any]] = None,
    ledger_state: Optional[Mapping[str, Any]] = None,
) -> Tuple[str, str]:
    """
    Promotes the exact SHA-256-verified evaluated draft content for `best_iter`.
    Refuses to finalize if no evaluated SHA-256 exists (never falls back to unverified mutable drafts).
    """
    expected_sha = hwm.get("draft_sha256") or hwm.get("verified_draft_sha256")
    snap_raw = hwm.get("evaluated_draft_snapshot") or hwm.get("snapshot_file")

    for state_src in (run_state, ledger_state):
        if not isinstance(state_src, Mapping):
            continue
        for it in state_src.get("iterations", []) or []:
            if isinstance(it, Mapping) and int(it.get("iteration", -1)) == best_iter:
                if not expected_sha:
                    expected_sha = it.get("draft_sha256") or it.get("verified_draft_sha256")
                if not snap_raw:
                    snap_raw = it.get("evaluated_draft_snapshot") or it.get("snapshot_file")

    if not isinstance(expected_sha, str) or not expected_sha.strip():
        raise HarnessError(
            f"Cannot finalize: no verified_draft_sha256 recorded for best_iteration v{best_iter} in "
            f"run_state.json or decision_ledger.json. Run critique-gate before finalizing."
        )

    expected_sha = expected_sha.strip()
    snap_path = (
        Path(snap_raw).expanduser().resolve()
        if isinstance(snap_raw, str) and snap_raw.strip()
        else (rdir / f"v{best_iter}_evaluated_draft.md").resolve()
    )
    if snap_path.parent != rdir.resolve():
        raise HarnessError(f"Integrity failure during finalize: snapshot path escaped run_dir: {snap_path}")

    draft_path = rdir / f"draft_v{best_iter}.md"

    if draft_path.is_file():
        candidate = draft_path.read_text(encoding="utf-8")
        if hash_text(candidate) == expected_sha:
            return candidate, expected_sha
    if snap_path.is_file():
        snap_text = snap_path.read_text(encoding="utf-8")
        if hash_text(snap_text) == expected_sha:
            return snap_text, expected_sha
        raise HarnessError(
            f"Integrity failure during finalize: evaluated snapshot {snap_path} SHA-256 does not "
            f"match recorded hash {expected_sha}."
        )
    raise HarnessError(
        f"Integrity failure during finalize: draft_v{best_iter}.md does not match verified SHA-256 "
        f"({expected_sha}) and no verified snapshot exists at {snap_path}."
    )


def finalize_da_loop(run_dir: Path | str) -> Dict[str, Any]:
    """
    Finalizes a completed (or hybrid critique-gate) Dialectic Goal Loop run directory:
    verifies and promotes the exact evaluated High-Water Mark draft and emits
    FINAL_GOAL_ARTIFACT.md, ORCHESTRATION_REPORT.md, and offline report.html.
    """
    rdir = Path(run_dir).expanduser().resolve()
    anchor_path = rdir / "00_anchor_lock.json"
    if not anchor_path.is_file():
        raise HarnessError(f"Cannot finalize: 00_anchor_lock.json missing in {rdir}")

    anchor = json.loads(anchor_path.read_text(encoding="utf-8"))
    verdict_files = sorted(rdir.glob("v*_triage_verdict.json"))
    if not verdict_files:
        raise HarnessError(f"Cannot finalize: no v*_triage_verdict.json found in {rdir}")

    history: List[Dict[str, Any]] = []
    for vf in verdict_files:
        vdata = json.loads(vf.read_text(encoding="utf-8"))
        it_num = int(vdata.get("iteration", 1))
        history.append({"iteration": it_num, "triage": vdata})
    history.sort(key=lambda h: int(h["iteration"]))

    run_state = _load_run_state(rdir)
    ledger_state = DecisionLedger(rdir).load()

    hwm = run_state.get("high_water_mark") or ledger_state.get("high_water_mark")
    if isinstance(hwm, dict) and hwm.get("best_iteration"):
        best_iter = int(hwm["best_iteration"])
    else:
        best_entry = max(
            history,
            key=lambda h: (
                1 if h["triage"].get("converged") else 0,
                1 if h["triage"].get("immutable_anchors_intact", True) else 0,
                float(h["triage"].get("combined_score", score_verdict(h["triage"]))),
                int(h["iteration"]),
            ),
        )
        best_iter = int(best_entry["iteration"])
        hwm = {
            "best_iteration": best_iter,
            "best_combined_score": float(best_entry["triage"].get("combined_score", score_verdict(best_entry["triage"]))),
            "converged": bool(best_entry["triage"].get("converged", False)),
        }

    best_draft, verified_sha = _resolve_verified_best_draft(
        rdir, best_iter, hwm, run_state=run_state, ledger_state=ledger_state
    )

    total_elapsed = sum(float(it.get("elapsed_sec", 0.0)) for it in run_state.get("iterations", []))
    osc_warnings = run_state.get("oscillation_warnings") or ledger_state.get("oscillation_warnings") or []

    final_path, report_path, html_path = write_final_report(
        run_dir=rdir,
        anchor=anchor,
        history=history,
        best_iter=best_iter,
        best_draft=best_draft,
        total_elapsed=total_elapsed,
        oscillation_warnings=osc_warnings,
        high_water_mark=hwm,
    )

    run_state["status"] = "finalized"
    run_state["finalized_at"] = _utc_now_iso()
    run_state["high_water_mark"] = dict(hwm, verified_sha256=verified_sha)
    run_state["final_artifact"] = str(final_path)
    run_state["report_md"] = str(report_path)
    run_state["report_html"] = str(html_path)
    atomic_write_json(rdir / "run_state.json", run_state)

    return {
        "run_dir": str(rdir),
        "best_iteration": best_iter,
        "verified_draft_sha256": verified_sha,
        "high_water_mark": run_state["high_water_mark"],
        "oscillation_warnings": osc_warnings,
        "artifacts": {
            "final_artifact": str(final_path),
            "orchestration_report": str(report_path),
            "report_html": str(html_path),
            "run_state": str(rdir / "run_state.json"),
        },
    }


def run_da_loop(
    *,
    goal: str,
    persona: Optional[str] = None,
    max_loops: int = 3,
    architect_engine: str = "agy",
    codex_model: Optional[str] = None,
    claude_model: Optional[str] = None,
    profile: str = "standard",
    run_dir: Optional[Path | str] = None,
    redact_secrets: bool = False,
    allow_no_zdr: bool = False,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
) -> Dict[str, Any]:
    """Full autonomous (`auto` mode) Dialectic Goal Loop with 3-family separation & High-Water Mark."""
    t_start = time.monotonic()

    # Sanitize user inputs BEFORE creating run_dir or writing run_meta.json!
    clean_goal, _ = sanitize_text(str(goal).strip(), redact=redact_secrets, source="da_loop goal")
    clean_persona: Optional[str] = None
    if persona is not None and str(persona).strip():
        clean_persona, _ = sanitize_text(str(persona).strip(), redact=redact_secrets, source="da_loop persona")

    # Enforce strict 3-family separation on explicit --architect-engine before any provider calls
    _assert_da_loop_three_families(architect_engine, providers_override)

    # Refuse reusing an existing DA loop run_dir for a new goal
    if run_dir is not None:
        cand = Path(run_dir).expanduser().resolve()
        if cand.is_dir():
            existing_markers = [
                cand / "00_anchor_lock.json",
                cand / "run_meta.json",
                cand / "run_state.json",
                cand / "decision_ledger.json",
                cand / "FINAL_GOAL_ARTIFACT.md",
                cand / "draft_v1.md",
            ]
            if (
                any(m.exists() for m in existing_markers)
                or any(cand.glob("draft_v*.md"))
                or any(cand.glob("v*_triage_verdict.json"))
            ):
                raise HarnessError(
                    f"Target DA loop run_dir already contains artifacts from a prior run: {cand}. "
                    "Specify a fresh --run-dir (or use critique-gate / finalize on the existing directory)."
                )

    rdir = make_run_dir("da_loop", run_dir=run_dir, slug=clean_goal[:24])
    ckpt = RunCheckpoint(rdir)
    ckpt.init_meta(
        method="da_loop",
        config={
            "goal": clean_goal,
            "persona": clean_persona,
            "max_loops": max_loops,
            "architect_engine": architect_engine,
            "profile": profile,
        },
    )

    anchor = generate_anchor_lock(
        goal=clean_goal,
        persona_hint=clean_persona,
        run_dir=rdir,
        engine=architect_engine,
        profile=profile,
        redact_secrets=redact_secrets,
        allow_no_zdr=allow_no_zdr,
        providers_override=providers_override,
    )
    current_draft = generate_initial_thesis(
        anchor=anchor,
        run_dir=rdir,
        engine=architect_engine,
        profile=profile,
        redact_secrets=redact_secrets,
        allow_no_zdr=allow_no_zdr,
        providers_override=providers_override,
    )

    loops = max(1, int(max_loops))
    last_gate: Dict[str, Any] = {}
    for iteration in range(1, loops + 1):
        gate = run_critique_gate(
            run_dir=rdir,
            iteration=iteration,
            codex_model=codex_model,
            claude_model=claude_model,
            profile=profile,
            redact_secrets=redact_secrets,
            allow_no_zdr=allow_no_zdr,
            providers_override=providers_override,
        )
        last_gate = gate
        triage = gate["triage"]
        if triage["converged"]:
            break
        if iteration < loops:
            rt_res = json.loads((rdir / f"v{iteration}_redteam_codex.json").read_text(encoding="utf-8"))
            pr_res = json.loads((rdir / f"v{iteration}_persona_claude.json").read_text(encoding="utf-8"))
            current_draft = generate_synthesis(
                anchor=anchor,
                previous_draft=current_draft,
                redteam_res=rt_res,
                persona_res=pr_res,
                triage_verdict=triage,
                next_iteration=iteration + 1,
                run_dir=rdir,
                engine=architect_engine,
                profile=profile,
                redact_secrets=redact_secrets,
                allow_no_zdr=allow_no_zdr,
                providers_override=providers_override,
            )

    fin = finalize_da_loop(rdir)
    total_elapsed = round(time.monotonic() - t_start, 3)
    ckpt.update_meta({
        "status": "completed",
        "elapsed_sec": total_elapsed,
        "best_iteration": fin["best_iteration"],
        "converged": bool(last_gate.get("triage", {}).get("converged", False)),
        "artifacts": fin["artifacts"],
    })
    fin["elapsed_sec"] = total_elapsed
    fin["converged"] = bool(last_gate.get("triage", {}).get("converged", False))
    return fin
