#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
True Dialectical Inquiry Runner (Mason & Mitroff; Schwenk, 1990 — v2.1.0 hardened).

Enforces strict 3-family separation (`strategy_a_family != strategy_b_family != chair_family`):
1. Family A independently designs a full-strength Strategy A grounded in Premise A.
2. Family B independently designs a full-strength Strategy B grounded in opposing Premise B.
3. Both strategies are speaker-scrubbed (`scrub_speaker_mentions`) and cross-examined in parallel.
4. A neutral third-family Chair synthesizes `when_a_wins`, `when_b_wins`, `synthesized_strategy_c`,
   `wysiati`, and the 6-bias circuit breaker.
"""

from __future__ import annotations

import concurrent.futures
import inspect
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from dsuite.core.checkpoint import (
    RunCheckpoint,
    atomic_write_json,
    atomic_write_text,
    make_run_dir,
)
from dsuite.core.evidence import build_evidence_bundle
from dsuite.core.isolation import HarnessError
from dsuite.core.profiles import (
    constitutional_framing,
    get_profile,
    get_seat_config,
    wrap_peer_inputs_for_family,
)
from dsuite.core.report_html import write_report_html
from dsuite.core.sanitizer import sanitize_text
from dsuite.core.schemas import fenced, load_builtin_schema, validate_payload
from dsuite.math_engines.delphi_stats import scrub_speaker_mentions
from dsuite.providers.base import ProviderAdapter, ProviderRequest
from dsuite.providers.registry import canonical_provider_name, get_provider, resolve_provider_name


def _resolve_adapter(
    name: str,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
    *,
    profile: Optional[str] = None,
    strict_mock_only: bool = False,
) -> ProviderAdapter:
    canon = resolve_provider_name(name, profile=profile)
    if providers_override:
        if name in providers_override:
            return providers_override[name]
        if canon in providers_override:
            return providers_override[canon]
    if strict_mock_only:
        raise HarnessError(
            f"strict_mock_only=True forbids fallback to live provider '{name}' (resolved '{canon}')."
        )
    return get_provider(canon)


def _seat_defaults(adapter: ProviderAdapter, provider_name: str, profile: str) -> Tuple[str, Optional[str], Optional[str]]:
    resolved = resolve_provider_name(provider_name, profile=profile)
    if resolved == "mock" or adapter.capabilities.tier == "local":
        return adapter.default_model, None, None
    seat = get_seat_config(resolved, profile=profile)
    if adapter.capabilities.tier == "mock":
        return adapter.default_model, seat.effort, seat.verbosity
    return seat.model, seat.effort, seat.verbosity


def _scrub_with_extra(text: str, extra_terms: Sequence[str]) -> str:
    sig = inspect.signature(scrub_speaker_mentions)
    if "extra_terms" in sig.parameters:
        return scrub_speaker_mentions(text, extra_terms=extra_terms)
    return scrub_speaker_mentions(text)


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


def _assert_three_distinct_families(
    seats: Sequence[Tuple[str, str, ProviderAdapter]],
) -> None:
    """Enforces strict 3-family separation across Strategy A, Strategy B, and Chair."""
    for i in range(len(seats)):
        role_i, prov_i, ad_i = seats[i]
        canon_i = canonical_provider_name(prov_i)
        fam_i = _effective_family(canon_i, ad_i)
        for j in range(i + 1, len(seats)):
            role_j, prov_j, ad_j = seats[j]
            canon_j = canonical_provider_name(prov_j)
            fam_j = _effective_family(canon_j, ad_j)

            if canon_i == canon_j and canon_i != "mock":
                raise HarnessError(
                    f"True Dialectical Inquiry requires 3 DISTINCT model families across "
                    f"Strategy A, Strategy B, and Chair ({role_i} and {role_j} both use '{prov_i}')."
                )
            if fam_i and fam_i not in ("mock", "unknown", "local") and fam_i == fam_j:
                raise HarnessError(
                    f"True Dialectical Inquiry requires 3 DISTINCT model families: "
                    f"{role_i} ('{prov_i}') and {role_j} ('{prov_j}') share family '{fam_i}'."
                )


def _build_strategy_prompts(
    role: str,
    topic: str,
    premise: str,
    evidence_md: str,
    adapter: ProviderAdapter,
) -> Tuple[str, str]:
    fam = adapter.capabilities.family if adapter.capabilities.family != "mock" else adapter.name
    sys_prompt = constitutional_framing(
        fam,
        role=f"Lead Strategist building full-strength {role.upper()} from an assigned core premise",
    )
    user_prompt = f"""[DIALECTICAL INQUIRY — {role.upper()} FULL-STRENGTH DESIGN]
Topic: {topic}

### YOUR ASSIGNED CORE PREMISE
{premise}

### SHARED NEUTRAL EVIDENCE BUNDLE (IDENTICAL FOR BOTH STRATEGIES)
{fenced(evidence_md, "markdown")}

### DESIGN RULES (ANTI-STRAWMAN CONTRACT)
1. Build the STRONGEST, most concrete, fully actionable strategy justified by your assigned core premise and the Evidence Bundle.
2. State every critical assumption in `key_assumptions` with its `confidence_level` and a concrete `falsification_signal`.
3. Be candid about `expected_tradeoffs`, `limitations`, `wysiati`, and all 6 `bias_circuit_breaker` checks.
4. Set `"role": "{role}"` and do NOT mention AI vendor/model names.
5. Return ONLY a strict JSON object matching the DialecticalInquiryArtifact schema.
"""
    return sys_prompt, user_prompt


def _build_cross_exam_prompts(
    topic: str,
    own_role: str,
    rival_role: str,
    own_plan_scrubbed: str,
    rival_plan_scrubbed: str,
    evidence_md: str,
    adapter: ProviderAdapter,
) -> Tuple[str, str]:
    fam = adapter.capabilities.family if adapter.capabilities.family != "mock" else adapter.name
    sys_prompt = constitutional_framing(
        fam,
        role=f"Dialectical Cross-Examiner defending {own_role.upper()} while stress-testing {rival_role.upper()}",
    )
    wrapped_rival = wrap_peer_inputs_for_family(
        fam,
        f"#### Rival Strategy ({rival_role.upper()}, speaker-scrubbed)\n{fenced(rival_plan_scrubbed, 'json')}",
    )
    user_prompt = f"""[DIALECTICAL INQUIRY — CROSS-EXAMINATION]
Topic: {topic}
Your Strategy: {own_role} | Rival Strategy Under Examination: {rival_role}

### EVIDENCE BUNDLE
{fenced(evidence_md, "markdown")}

### YOUR STRATEGY ({own_role.upper()})
{fenced(own_plan_scrubbed, "json")}

### RIVAL STRATEGY TO CROSS-EXAMINE
{wrapped_rival}

### INSTRUCTIONS
1. Populate `cross_exam_challenges` targeting `{rival_role}`'s weakest core assumptions with specific counter-evidence or falsification tests.
2. Do NOT capitulate without new evidence; explicitly note where the rival strategy exposes a genuine risk in your own strategy under `limitations`.
3. Set `"role": "cross_exam"`.
4. Return ONLY a strict JSON object matching the DialecticalInquiryArtifact schema.
"""
    return sys_prompt, user_prompt


def _build_synthesis_prompts(
    topic: str,
    premise_a: str,
    premise_b: str,
    evidence_md: str,
    strat_a_scrubbed: str,
    strat_b_scrubbed: str,
    ce_a_scrubbed: str,
    ce_b_scrubbed: str,
    chair_adapter: ProviderAdapter,
) -> Tuple[str, str]:
    fam = chair_adapter.capabilities.family if chair_adapter.capabilities.family != "mock" else chair_adapter.name
    sys_prompt = constitutional_framing(
        fam,
        role="Neutral Third-Family Dialectical Inquiry Synthesizer",
    )
    user_prompt = f"""[DIALECTICAL INQUIRY — THIRD-FAMILY SYNTHESIS]
Topic: {topic}
Premise A: {premise_a}
Premise B: {premise_b}

### EVIDENCE BUNDLE
{fenced(evidence_md, "markdown")}

### STRATEGY A (SCRUBBED)
{fenced(strat_a_scrubbed, "json")}

### STRATEGY B (SCRUBBED)
{fenced(strat_b_scrubbed, "json")}

### CROSS-EXAMINATION: A CHALLENGING B
{fenced(ce_a_scrubbed, "json")}

### CROSS-EXAMINATION: B CHALLENGING A
{fenced(ce_b_scrubbed, "json")}

### SYNTHESIS CONTRACT
1. Set `"role": "synthesis"`.
2. Populate `when_a_wins` with explicit boundary conditions where Premise A / Strategy A wins.
3. Populate `when_b_wins` with explicit boundary conditions where Premise B / Strategy B wins.
4. Populate `synthesized_strategy_c` with a higher-order synthesis (NOT a watered-down compromise!) that retains the validated strengths of both A and B.
5. Complete `key_assumptions`, `action_plan`, `expected_tradeoffs`, `evidence_checked`, `limitations`, `wysiati`, and all 6 `bias_circuit_breaker` entries.
6. Return ONLY a strict JSON object matching the DialecticalInquiryArtifact schema.
"""
    return sys_prompt, user_prompt


def _render_di_markdown(
    topic: str,
    premise_a: str,
    premise_b: str,
    family_a: str,
    family_b: str,
    chair: str,
    strat_a: Mapping[str, Any],
    strat_b: Mapping[str, Any],
    synthesis: Mapping[str, Any],
) -> str:
    when_a = "\n".join(f"- {x}" for x in synthesis.get("when_a_wins", [])) or "- (Not specified)"
    when_b = "\n".join(f"- {x}" for x in synthesis.get("when_b_wins", [])) or "- (Not specified)"
    plan_c = "\n".join(f"1. {x}" for x in synthesis.get("action_plan", []))
    return f"""# Dialectical Inquiry Report: {topic}

- **Strategy A Builder:** `{family_a}` — Premise A: *{premise_a}*
- **Strategy B Builder:** `{family_b}` — Premise B: *{premise_b}*
- **Third-Family Synthesizer:** `{chair}`

---

## 1. Strategy A: {strat_a.get('strategy_title', '')}

{strat_a.get('executive_thesis', '')}

## 2. Strategy B: {strat_b.get('strategy_title', '')}

{strat_b.get('executive_thesis', '')}

---

## 3. Dialectical Synthesis: {synthesis.get('strategy_title', '')}

### When Strategy A Wins
{when_a}

### When Strategy B Wins
{when_b}

### Synthesized Strategy C
{synthesis.get('synthesized_strategy_c', synthesis.get('executive_thesis', ''))}

### Action Plan
{plan_c}

### WYSIATI (Unseen Third Options / External Realities)
{synthesis.get('wysiati', '')}
"""


def run_di(
    *,
    premise_a: str,
    premise_b: str,
    topic: Optional[str] = None,
    evidence_sources: Sequence[Any] = (),
    evidence_text: Optional[str] = None,
    family_a: str = "claude",
    family_b: str = "codex",
    chair: str = "agy",
    profile: str = "standard",
    run_dir: Optional[Path | str] = None,
    redact_secrets: bool = False,
    allow_no_zdr: bool = False,
    max_evidence_chars: int = 80_000,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
    strict_mock_only: bool = False,
) -> Dict[str, Any]:
    """Execute True Dialectical Inquiry (strict 3-family separation: A vs B -> Cross-Exam -> Chair)."""
    t0 = time.monotonic()
    if not premise_a.strip() or not premise_b.strip():
        raise HarnessError("Dialectical Inquiry requires both non-empty `premise_a` and `premise_b`.")

    clean_pa, _ = sanitize_text(premise_a.strip(), redact=redact_secrets, source="di premise_a")
    clean_pb, _ = sanitize_text(premise_b.strip(), redact=redact_secrets, source="di premise_b")
    raw_topic = (topic or f"{clean_pa} vs {clean_pb}").strip()
    eff_topic, _ = sanitize_text(raw_topic, redact=redact_secrets, source="di topic")

    resolved_a = resolve_provider_name(family_a, profile=profile)
    resolved_b = resolve_provider_name(family_b, profile=profile)
    resolved_chair = resolve_provider_name(chair, profile=profile)
    adapter_a = _resolve_adapter(resolved_a, providers_override, profile=profile, strict_mock_only=strict_mock_only)
    adapter_b = _resolve_adapter(resolved_b, providers_override, profile=profile, strict_mock_only=strict_mock_only)
    chair_adapter = _resolve_adapter(resolved_chair, providers_override, profile=profile, strict_mock_only=strict_mock_only)
    _assert_three_distinct_families([
        ("Strategy A", resolved_a, adapter_a),
        ("Strategy B", resolved_b, adapter_b),
        ("Chair", resolved_chair, chair_adapter),
    ])
    # Pre-validate all 3 seats against profile before creating artifacts or invoking providers
    ma, ea, va = _seat_defaults(adapter_a, resolved_a, profile)
    mb, eb, vb = _seat_defaults(adapter_b, resolved_b, profile)
    mc, ec, vc = _seat_defaults(chair_adapter, resolved_chair, profile)

    rdir = make_run_dir("di", run_dir=run_dir, slug=eff_topic[:24])
    ckpt = RunCheckpoint(rdir)
    prof_obj = get_profile(profile)

    inline_notes: List[Tuple[str, str]] = []
    if evidence_text:
        inline_notes.append(("Context & Evidence", evidence_text))
    if not evidence_sources and not inline_notes:
        inline_notes.append(("Decision Context", f"Topic: {eff_topic}\nPremise A: {clean_pa}\nPremise B: {clean_pb}"))

    bundle = build_evidence_bundle(
        sources=evidence_sources,
        inline_notes=inline_notes,
        max_chars=max_evidence_chars,
        redact=redact_secrets,
        title=f"Dialectical Inquiry Evidence: {eff_topic}",
    )
    ev_path = bundle.save(rdir / "evidence_bundle.md")

    meta_record = ckpt.init_meta(
        method="di",
        config={
            "topic": eff_topic,
            "premise_a": clean_pa,
            "premise_b": clean_pb,
            "family_a": canonical_provider_name(family_a),
            "family_b": canonical_provider_name(family_b),
            "chair": canonical_provider_name(chair),
            "profile": profile,
        },
        extra={"evidence": bundle.to_metadata()},
    )
    run_id = str(meta_record["run_id"])
    _GENERIC_TERMS = {"cursor", "google", "mock"}
    extra_terms = list(dict.fromkeys(
        t for t in (family_a, family_b, chair, resolved_a, resolved_b, resolved_chair)
        if t and t.lower() not in _GENERIC_TERMS
    ))

    di_schema = load_builtin_schema("di_schema.json")[1]

    # Stage 1: Independent Strategy A & Strategy B in parallel
    sys_a, usr_a = _build_strategy_prompts("strategy_a", eff_topic, clean_pa, bundle.markdown, adapter_a)
    sys_b, usr_b = _build_strategy_prompts("strategy_b", eff_topic, clean_pb, bundle.markdown, adapter_b)

    req_a = ProviderRequest(
        prompt=usr_a,
        system_prompt=sys_a,
        model=ma,
        effort=ea,
        verbosity=va,
        schema=di_schema,
        timeout_sec=prof_obj.timeout_sec,
        allow_no_zdr=allow_no_zdr,
        allow_failover=False,
        redact_secrets=redact_secrets,
        extra_metadata={"role": "di_strategy_a", "stage": "strategy_a"},
    )
    req_b = ProviderRequest(
        prompt=usr_b,
        system_prompt=sys_b,
        model=mb,
        effort=eb,
        verbosity=vb,
        schema=di_schema,
        timeout_sec=prof_obj.timeout_sec,
        allow_no_zdr=allow_no_zdr,
        allow_failover=False,
        redact_secrets=redact_secrets,
        extra_metadata={"role": "di_strategy_b", "stage": "strategy_b"},
    )

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(adapter_a.invoke, req_a)
        fb = pool.submit(adapter_b.invoke, req_b)
        resp_a = fa.result()
        resp_b = fb.result()

    strat_a = resp_a.structured if isinstance(resp_a.structured, dict) else json.loads(resp_a.text)
    strat_b = resp_b.structured if isinstance(resp_b.structured, dict) else json.loads(resp_b.text)
    validate_payload(strat_a, di_schema, label="DI Strategy A")
    validate_payload(strat_b, di_schema, label="DI Strategy B")

    p_sa = atomic_write_json(rdir / "strategy_a.json", strat_a)
    p_sb = atomic_write_json(rdir / "strategy_b.json", strat_b)
    ckpt.mark_done("strategy_a", {"provider": family_a, "file": str(p_sa)}, stage="di", run_id=run_id, input_hash=bundle.sha256)
    ckpt.mark_done("strategy_b", {"provider": family_b, "file": str(p_sb)}, stage="di", run_id=run_id, input_hash=bundle.sha256)

    sa_scrubbed = _scrub_with_extra(json.dumps(strat_a, ensure_ascii=False, indent=2), extra_terms)
    sb_scrubbed = _scrub_with_extra(json.dumps(strat_b, ensure_ascii=False, indent=2), extra_terms)

    # Stage 2: Parallel Cross-Examination
    ce_sys_a, ce_usr_a = _build_cross_exam_prompts(
        eff_topic, "strategy_a", "strategy_b", sa_scrubbed, sb_scrubbed, bundle.markdown, adapter_a
    )
    ce_sys_b, ce_usr_b = _build_cross_exam_prompts(
        eff_topic, "strategy_b", "strategy_a", sb_scrubbed, sa_scrubbed, bundle.markdown, adapter_b
    )

    ce_req_a = ProviderRequest(
        prompt=ce_usr_a,
        system_prompt=ce_sys_a,
        model=ma,
        effort=ea,
        verbosity=va,
        schema=di_schema,
        timeout_sec=prof_obj.timeout_sec,
        allow_no_zdr=allow_no_zdr,
        allow_failover=False,
        redact_secrets=redact_secrets,
        extra_metadata={"role": "di_cross_exam_a", "stage": "cross_exam"},
    )
    ce_req_b = ProviderRequest(
        prompt=ce_usr_b,
        system_prompt=ce_sys_b,
        model=mb,
        effort=eb,
        verbosity=vb,
        schema=di_schema,
        timeout_sec=prof_obj.timeout_sec,
        allow_no_zdr=allow_no_zdr,
        allow_failover=False,
        redact_secrets=redact_secrets,
        extra_metadata={"role": "di_cross_exam_b", "stage": "cross_exam"},
    )

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        fca = pool.submit(adapter_a.invoke, ce_req_a)
        fcb = pool.submit(adapter_b.invoke, ce_req_b)
        ce_resp_a = fca.result()
        ce_resp_b = fcb.result()

    ce_a = ce_resp_a.structured if isinstance(ce_resp_a.structured, dict) else json.loads(ce_resp_a.text)
    ce_b = ce_resp_b.structured if isinstance(ce_resp_b.structured, dict) else json.loads(ce_resp_b.text)
    validate_payload(ce_a, di_schema, label="DI Cross-Exam A")
    validate_payload(ce_b, di_schema, label="DI Cross-Exam B")

    p_cea = atomic_write_json(rdir / "cross_exam_a_on_b.json", ce_a)
    p_ceb = atomic_write_json(rdir / "cross_exam_b_on_a.json", ce_b)

    ce_a_scrubbed = _scrub_with_extra(json.dumps(ce_a, ensure_ascii=False, indent=2), extra_terms)
    ce_b_scrubbed = _scrub_with_extra(json.dumps(ce_b, ensure_ascii=False, indent=2), extra_terms)

    # Stage 3: Third-Family Synthesis
    syn_sys, syn_usr = _build_synthesis_prompts(
        eff_topic,
        clean_pa,
        clean_pb,
        bundle.markdown,
        sa_scrubbed,
        sb_scrubbed,
        ce_a_scrubbed,
        ce_b_scrubbed,
        chair_adapter,
    )
    syn_resp = chair_adapter.invoke(
        ProviderRequest(
            prompt=syn_usr,
            system_prompt=syn_sys,
            model=mc,
            effort=ec,
            verbosity=vc,
            schema=di_schema,
            timeout_sec=prof_obj.timeout_sec,
            allow_no_zdr=allow_no_zdr,
            allow_failover=False,
            redact_secrets=redact_secrets,
            extra_metadata={"role": "di_synthesis", "stage": "synthesis"},
        )
    )
    synthesis = syn_resp.structured if isinstance(syn_resp.structured, dict) else json.loads(syn_resp.text)
    validate_payload(synthesis, di_schema, label="DI Synthesis")

    p_syn = atomic_write_json(rdir / "di_synthesis.json", synthesis)
    report_md = _render_di_markdown(
        eff_topic, clean_pa, clean_pb, family_a, family_b, chair, strat_a, strat_b, synthesis
    )
    p_md = atomic_write_text(rdir / "di_report.md", report_md)
    p_html = write_report_html(
        rdir / "report.html",
        method="di",
        title=f"Dialectical Inquiry: {eff_topic}",
        data={
            "strategy_a": {"provider": family_a, "premise": clean_pa, "plan": strat_a},
            "strategy_b": {"provider": family_b, "premise": clean_pb, "plan": strat_b},
            "cross_exam_a_on_b": ce_a,
            "cross_exam_b_on_a": ce_b,
            "synthesis": synthesis,
        },
        subtitle=f"{family_a} (Premise A) vs {family_b} (Premise B) -> Chair: {chair}",
    )

    elapsed = round(time.monotonic() - t0, 3)
    ckpt.update_meta({
        "status": "completed",
        "elapsed_sec": elapsed,
        "artifacts": {
            "evidence_bundle": str(ev_path),
            "strategy_a": str(p_sa),
            "strategy_b": str(p_sb),
            "cross_exam_a_on_b": str(p_cea),
            "cross_exam_b_on_a": str(p_ceb),
            "synthesis": str(p_syn),
            "report_md": str(p_md),
            "report_html": str(p_html),
        },
    })

    return {
        "run_id": run_id,
        "run_dir": str(rdir),
        "topic": eff_topic,
        "evidence_sha256": bundle.sha256,
        "family_a": canonical_provider_name(family_a),
        "family_b": canonical_provider_name(family_b),
        "chair": canonical_provider_name(chair),
        "strategy_a": strat_a,
        "strategy_b": strat_b,
        "cross_exam_a_on_b": ce_a,
        "cross_exam_b_on_a": ce_b,
        "synthesis": synthesis,
        "elapsed_sec": elapsed,
        "artifacts": {
            "evidence_bundle": str(ev_path),
            "strategy_a": str(p_sa),
            "strategy_b": str(p_sb),
            "cross_exam_a_on_b": str(p_cea),
            "cross_exam_b_on_a": str(p_ceb),
            "synthesis": str(p_syn),
            "report_md": str(p_md),
            "report_html": str(p_html),
        },
    }
