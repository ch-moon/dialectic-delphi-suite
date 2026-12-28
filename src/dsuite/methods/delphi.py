#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
First-Class Multi-Family Blind Delphi Runner (`dialectic-delphi-suite`, v2.1.0 hardened).

Hardened guarantees:
- Variants: `classical`, `policy`, `modified`, `dialectic`
- Profile-aware xAI seat resolution (`--profile grok_native` routes to `grok`, never silently `cursor`)
- Fail-loudly seat lookup (never swallows `HarnessError` to substitute another provider)
- Path-traversal-safe, collision-free hash-suffixed checkpoints (`round1_<slug>_<sha8>.done.json`)
  bound to `run_id`, `evidence_sha256`, and `config_hash`
- Refuses silent stale checkpoint reuse when `resume_dir` is None; restores original `variant`
  and `profile` and verifies `evidence_sha256` integrity on `--resume`
- Pre-flight sanitization of `topic` and `questions` before writing files or prompts
- Excludes ALL chairs (both primary `--chair` and optional `--dual-chair`) from Round 1 families
- Dynamic `scrub_speaker_mentions(..., extra_terms=...)` stripping active panelist IDs & providers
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
    hash_canonical_json,
    make_run_dir,
    validate_item_id,
)
from dsuite.core.evidence import EvidenceBundle, build_evidence_bundle, hash_text
from dsuite.core.isolation import HarnessError
from dsuite.core.profiles import (
    constitutional_framing,
    get_profile,
    get_seat_config,
    resolve_xai_provider,
    wrap_peer_inputs_for_family,
)
from dsuite.core.report_html import write_report_html
from dsuite.core.sanitizer import sanitize_json_value, sanitize_text
from dsuite.core.schemas import fenced, load_builtin_schema, validate_payload
from dsuite.math_engines.delphi_stats import (
    delphi_blind_shuffle,
    delphi_numeric_convergence,
    scrub_speaker_mentions,
)
from dsuite.providers.base import ProviderAdapter, ProviderRequest
from dsuite.providers.registry import canonical_provider_name, get_provider, resolve_provider_name

DELPHI_VARIANTS: Tuple[str, ...] = ("classical", "policy", "modified", "dialectic")

_VARIANT_INSTRUCTIONS: Dict[str, str] = {
    "classical": (
        "CLASSICAL DELPHI: Aim for rigorously reasoned convergence on the core questions while "
        "stating explicit confidence tags (`grounded_in_evidence`, `needs_verification`, `assumption`)."
    ),
    "policy": (
        "POLICY DELPHI: Do NOT force artificial consensus. Surface all viable policy options, "
        "sharp trade-offs, opposing arguments, and minority warnings with trigger conditions."
    ),
    "modified": (
        "MODIFIED DELPHI: Ground every recommendation directly in the pre-assembled neutral "
        "Evidence Bundle. Cite file labels/sections and list gaps in `limitations` and `wysiati`."
    ),
    "dialectic": (
        "DIALECTIC DELPHI: Explicitly articulate the strongest argument for your thesis AND the "
        "strongest rival counter-premise, stating what evidence decides between them."
    ),
}


def _profile_xai_provider(profile: str) -> str:
    """Resolves the xAI seat provider for a profile (`grok` for `grok_native`, else `cursor`)."""
    return resolve_xai_provider(profile)


def _default_blueprint_for_profile(profile: str) -> List[Dict[str, str]]:
    xai_prov = _profile_xai_provider(profile)
    return [
        {
            "id": "architect_integrity",
            "provider": "claude",
            "role": "Systems architecture, domain integrity, security & maintainability auditor",
            "lens": "Focus on structural coherence, long-term maintainability, security boundaries, and failure modes.",
        },
        {
            "id": "execution_redteam",
            "provider": "codex",
            "role": "Execution feasibility, runtime bottlenecks, cost & edge-case specialist",
            "lens": "Focus on concrete engineering tradeoffs, operational cost, latency, edge cases, and falsifiable mechanisms.",
        },
        {
            "id": "contrarian_challenger",
            "provider": xai_prov,
            "role": "Low-filter contrarian challenger against mainstream consensus",
            "lens": "Challenge hidden assumptions, sacred cows, and consensus groupthink; cite evidence or tag [HYPOTHESIS].",
        },
        {
            "id": "ecosystem_synthesizer",
            "provider": "agy",
            "role": "Holistic ecosystem, long-context coherence & drift specialist",
            "lens": "Examine cross-system interaction effects, lifecycle drift, and overlooked stakeholder constraints.",
        },
    ]


def _resolve_adapter(
    provider_name: str,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
    *,
    profile: Optional[str] = None,
    strict_mock_only: bool = False,
) -> ProviderAdapter:
    canon = resolve_provider_name(provider_name, profile=profile)
    if providers_override:
        if provider_name in providers_override:
            return providers_override[provider_name]
        if canon in providers_override:
            return providers_override[canon]
    if strict_mock_only:
        raise HarnessError(
            f"strict_mock_only=True forbids fallback to live provider '{provider_name}' (resolved '{canon}', not in providers_override)."
        )
    return get_provider(canon)


def _seat_defaults(
    adapter: ProviderAdapter,
    provider_name: str,
    profile: str,
    *,
    explicit_model: Optional[str] = None,
) -> Tuple[str, Optional[str], Optional[str]]:
    resolved = resolve_provider_name(provider_name, profile=profile)
    if resolved == "mock" or adapter.capabilities.tier == "local":
        return explicit_model or adapter.default_model, None, None
    # Validate frontier seat against profile BEFORE honoring explicit_model override!
    seat = get_seat_config(resolved, profile=profile)
    if explicit_model:
        return explicit_model, seat.effort, seat.verbosity
    if adapter.capabilities.tier == "mock":
        return adapter.default_model, seat.effort, seat.verbosity
    return seat.model, seat.effort, seat.verbosity


def _scrub_with_extra(text: str, extra_terms: Sequence[str]) -> str:
    sig = inspect.signature(scrub_speaker_mentions)
    if "extra_terms" in sig.parameters:
        return scrub_speaker_mentions(text, extra_terms=extra_terms)
    cleaned = scrub_speaker_mentions(text)
    for term in extra_terms:
        t = (term or "").strip()
        if len(t) >= 3 and t in cleaned:
            cleaned = cleaned.replace(t, "[REDACTED_MODEL]")
    return cleaned


def _default_panelists_for_chairs(
    chair_providers: Sequence[str],
    exclude_chairman: bool,
    profile: str,
) -> List[Dict[str, str]]:
    blueprint = _default_blueprint_for_profile(profile)
    if not exclude_chairman:
        return blueprint
    excluded_canons = {canonical_provider_name(c) for c in chair_providers if c}
    return [dict(p) for p in blueprint if canonical_provider_name(p["provider"]) not in excluded_canons]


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


def _filter_panelists_excluding_chairs(
    panelists: Sequence[Dict[str, Any]],
    chair_specs: Sequence[Tuple[str, ProviderAdapter]],
    exclude_chairman: bool,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
    *,
    profile: str = "standard",
    redact_secrets: bool = False,
    strict_mock_only: bool = False,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    # Validate all panelist IDs and recursively sanitize EVERY panelist field (including system_prompt!)
    # BEFORE writing run_meta.json!
    seen_ids: set[str] = set()
    validated_panelists: List[Dict[str, Any]] = []
    for raw in panelists:
        p = dict(raw)
        pid = validate_item_id(str(p.get("id", "")), label="panelist.id")
        if pid in seen_ids:
            raise HarnessError(f"Duplicate Delphi panelist id: {pid!r}")
        seen_ids.add(pid)
        p["id"] = pid
        raw_prov = str(p.get("provider", p.get("engine", "claude")))
        p["provider"] = resolve_provider_name(raw_prov, profile=profile)
        sanitized_p, _ = sanitize_json_value(p, redact=redact_secrets, source=f"delphi panelist[{pid}]")
        if not isinstance(sanitized_p, dict):
            raise HarnessError(f"Delphi panelist[{pid}] must be a JSON object.")
        validated_panelists.append(sanitized_p)

    if not exclude_chairman:
        return validated_panelists, []

    chair_canons = {resolve_provider_name(name, profile=profile) for name, _ in chair_specs}
    chair_real_families = {
        _effective_family(resolve_provider_name(name, profile=profile), ad)
        for name, ad in chair_specs
        if _effective_family(resolve_provider_name(name, profile=profile), ad) not in ("", "mock", "unknown", "local")
    }

    kept: List[Dict[str, Any]] = []
    excluded: List[str] = []

    for p in validated_panelists:
        p_prov = resolve_provider_name(str(p.get("provider", p.get("engine", "claude"))), profile=profile)
        p_adapter = _resolve_adapter(p_prov, providers_override, profile=profile, strict_mock_only=strict_mock_only)
        p_family = _effective_family(p_prov, p_adapter)

        same_provider = p_prov in chair_canons and p_prov != "mock"
        same_real_family = bool(p_family) and p_family in chair_real_families
        if same_provider or same_real_family:
            excluded.append(str(p["id"]))
        else:
            kept.append(p)

    if not kept:
        chair_names = ", ".join(name for name, _ in chair_specs)
        raise HarnessError(
            f"exclude_chairman_from_members=True excluded all panelists because every panelist "
            f"matched chair(s) [{chair_names}]. Choose a neutral third-family chair."
        )
    return kept, excluded


def _build_round1_prompts(
    topic: str,
    questions: Sequence[str],
    evidence_markdown: str,
    variant: str,
    panelist: Mapping[str, Any],
    adapter: ProviderAdapter,
) -> Tuple[str, str]:
    role = str(panelist.get("role") or "independent Delphi expert")
    lens = str(panelist.get("lens") or panelist.get("system_prompt") or "")
    family_key = adapter.capabilities.family if adapter.capabilities.family != "mock" else adapter.name
    framing = constitutional_framing(family_key, role=role)
    sys_prompt = f"{framing}\n\n{lens}".strip()

    q_block = (
        "\n".join(f"{idx + 1}. {q}" for idx, q in enumerate(questions))
        if questions
        else "1. Provide your independent diagnosis, concrete recommendations, trade-offs, and key risks."
    )
    user_prompt = f"""[DELPHI ROUND 1 — INDEPENDENT BLIND EVALUATION]
Variant: {variant.upper()}
{_VARIANT_INSTRUCTIONS.get(variant, "")}

### AGENDA / TOPIC
{topic}

### QUESTIONS TO ADDRESS
{q_block}

### EVIDENCE BUNDLE (IDENTICAL ACROSS ALL PANELISTS)
{fenced(evidence_markdown, "markdown")}

### REQUIRED OUTPUT STRUCTURE
1. Direct answers to every question above with explicit citations to the Evidence Bundle.
2. Tag every key claim with confidence (`grounded_in_evidence`, `needs_verification`, or `assumption`).
3. Include explicit sections for:
   - `Evidence Checked` (exact files/sections read)
   - `Limitations` (what you could not verify)
   - `WYSIATI` (perspectives, stakeholders, or data missing from this bundle)
   - `Key Risks & Minority Warnings`
4. Do NOT mention your own AI vendor, model name, or lab name anywhere in your response.
"""
    return sys_prompt, user_prompt


def _build_cross_exam_prompts(
    topic: str,
    variant: str,
    own_blind_label: str,
    own_r1_text: str,
    anonymized_peer_blocks: str,
    adapter: ProviderAdapter,
    panelist: Mapping[str, Any],
) -> Tuple[str, str]:
    role = str(panelist.get("role") or "independent Delphi cross-examiner")
    family_key = adapter.capabilities.family if adapter.capabilities.family != "mock" else adapter.name
    sys_prompt = (
        constitutional_framing(family_key, role=role)
        + "\n\nCRITICAL CROSS-EXAMINATION RULE: No ungrounded agreement (ban sycophancy). "
        "You may shift your Round 1 stance ONLY by citing specific new evidence or an unrefuted "
        "logical/factual flaw raised by a peer. Otherwise maintain and sharpen your independent position."
    )
    wrapped_peers = wrap_peer_inputs_for_family(family_key, anonymized_peer_blocks)
    user_prompt = f"""[DELPHI ROUND 1.5 — BLIND CROSS-EXAMINATION]
Variant: {variant.upper()}
Topic: {topic}
Your Blind Label: {own_blind_label}

### YOUR ROUND 1 POSITION (SCRUBBED)
{fenced(own_r1_text, "markdown")}

### ANONYMIZED PEER ROUND 1 POSITIONS
{wrapped_peers}

### CROSS-EXAMINATION INSTRUCTIONS
1. Identify the strongest factual or structural critique raised by peers against your Round 1 position.
2. Identify weak assumptions or blind spots in peers' arguments.
3. Explicitly state `STANCE_SHIFT: YES` or `STANCE_SHIFT: NO`. If YES, you MUST quote the exact new evidence or peer argument justifying the change; ungrounded agreement is forbidden.
4. Keep your response concise, concrete, and brand-free.
"""
    return sys_prompt, user_prompt


def _build_chair_prompts(
    topic: str,
    questions: Sequence[str],
    variant: str,
    evidence_markdown: str,
    blind_bundle_md: str,
    cross_exam_bundle_md: Optional[str],
    chair_adapter: ProviderAdapter,
    is_dual_chair: bool = False,
) -> Tuple[str, str]:
    role = "secondary independent Delphi auditor chair" if is_dual_chair else "neutral third-family Delphi Chair"
    family_key = chair_adapter.capabilities.family if chair_adapter.capabilities.family != "mock" else chair_adapter.name
    sys_prompt = constitutional_framing(family_key, role=role)

    q_block = "\n".join(f"- {q}" for q in questions) if questions else "- Synthesize the core decisions."
    cross_section = (
        f"\n### ROUND 1.5 BLIND CROSS-EXAMINATION RESPONSES\n{cross_exam_bundle_md}\n"
        if cross_exam_bundle_md
        else ""
    )
    user_prompt = f"""[DELPHI ROUND 2 — NEUTRAL BLIND CONSENSUS SYNTHESIS]
Variant: {variant}
{_VARIANT_INSTRUCTIONS.get(variant, "")}

### AGENDA / TOPIC
{topic}

### CORE QUESTIONS
{q_block}

### EVIDENCE BUNDLE
{fenced(evidence_markdown, "markdown")}

### BLIND-SHUFFLED & SPEAKER-SCRUBBED ROUND 1 REPORTS
{blind_bundle_md}
{cross_section}

### CHAIR SYNTHESIS CONTRACT
1. Reference panelists ONLY by their neutral blind labels (e.g., `Expert A`, `Expert B`).
2. Ban diplomatic averaging: preserve critical minority opinions verbatim in `minority_opinions` with explicit `trigger_to_revisit`.
3. Fill `immutable_anchors_candidate` with non-negotiable constraints suitable for downstream `delphi-to-dialectic` handoff.
4. Complete ALL 6 fields of `bias_circuit_breaker`, plus `evidence_checked`, `limitations`, and `wysiati`.
5. Return ONLY a strict JSON object matching the DelphiConsensusVerdict schema.
"""
    return sys_prompt, user_prompt


def _render_consensus_markdown(
    topic: str,
    variant: str,
    verdict: Mapping[str, Any],
    blind_map: Mapping[str, str],
    evidence_sha: str,
    chair_info: Mapping[str, Any],
    numeric_conv: Optional[Mapping[str, Any]] = None,
) -> str:
    lines: List[str] = [
        f"# Delphi Consensus Report ({variant.upper()})",
        "",
        f"- **Topic:** {topic}",
        f"- **Chair:** `{chair_info.get('provider')}` (`{chair_info.get('observed_model')}`)",
        f"- **Evidence SHA-256:** `{evidence_sha}`",
        "",
        "## Executive Summary",
        "",
        str(verdict.get("consensus_summary", "")),
        "",
        "## Structured Decisions",
        "",
    ]
    for d in verdict.get("decisions", []):
        sup = ", ".join(d.get("supporting_experts", []))
        dis = ", ".join(d.get("dissenting_experts", [])) or "None"
        lines.extend([
            f"### {d.get('id', '')}: {d.get('topic', '')}",
            f"- **Verdict:** {d.get('verdict', '')}",
            f"- **Consensus:** `{d.get('consensus_level', '')}` | **Confidence:** `{d.get('confidence_level', '')}`",
            f"- **Supporting:** {sup} | **Dissenting:** {dis}",
            f"- **Rationale:** {d.get('rationale', '')}",
            "",
        ])

    lines.extend(["## Preserved Minority Opinions", ""])
    minorities = verdict.get("minority_opinions", [])
    if minorities:
        for m in minorities:
            lines.append(
                f"- **[{m.get('expert_label', '')}]** ({m.get('confidence_level', '')}): {m.get('point', '')} "
                f"— *Why preserved:* {m.get('why_preserved', '')} | *Revisit trigger:* {m.get('trigger_to_revisit', '')}"
            )
    else:
        lines.append("- None reported.")

    lines.extend(["", "## Open Risks", ""])
    for r in verdict.get("open_risks", []):
        lines.append(f"- {r}")

    anchors = verdict.get("immutable_anchors_candidate", [])
    if anchors:
        lines.extend(["", "## Candidate Immutable Anchors (for Dialectic Handoff)", ""])
        for a in anchors:
            lines.append(f"- {a}")

    lines.extend([
        "",
        "## Epistemic Audit & WYSIATI",
        "",
        f"- **WYSIATI (Missing Perspectives):** {verdict.get('wysiati', '')}",
        f"- **Evidence Checked:** {', '.join(verdict.get('evidence_checked', []))}",
        f"- **Limitations:** {', '.join(verdict.get('limitations', []))}",
        "",
        "### 6-Bias Circuit Breaker",
        "",
    ])
    for bk, bv in (verdict.get("bias_circuit_breaker") or {}).items():
        lines.append(f"- **{bk}:** {bv}")

    if numeric_conv:
        lines.extend([
            "",
            "## Numeric Convergence (Round 1 -> Round 1.5)",
            "",
            f"```json\n{json.dumps(numeric_conv, ensure_ascii=False, indent=2)}\n```",
        ])

    lines.extend([
        "",
        "## Post-Synthesis Blind Mapping Reveal",
        "",
        "| Blind Label | Internal Panelist Slot |",
        "| :--- | :--- |",
    ])
    for blind_lbl, internal_id in blind_map.items():
        lines.append(f"| {blind_lbl} | `{internal_id}` |")

    lines.append("")
    return "\n".join(lines)


def load_delphi_spec(spec_path: Path | str) -> Dict[str, Any]:
    path = Path(spec_path).expanduser().resolve()
    if not path.is_file():
        raise HarnessError(f"Delphi spec file not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HarnessError(f"Invalid JSON in Delphi spec {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise HarnessError(f"Delphi spec root must be a JSON object: {path}")
    return data


def run_delphi(
    *,
    topic: Optional[str] = None,
    spec: Optional[Mapping[str, Any]] = None,
    questions: Optional[Sequence[str]] = None,
    evidence_sources: Sequence[Any] = (),
    evidence_text: Optional[str] = None,
    variant: Optional[str] = None,
    panelists: Optional[Sequence[Mapping[str, Any]]] = None,
    chair: Optional[str] = None,
    dual_chair: Optional[str] = None,
    exclude_chairman_from_members: Optional[bool] = None,
    cross_exam: Optional[bool] = None,
    profile: Optional[str] = None,
    run_dir: Optional[Path | str] = None,
    resume_dir: Optional[Path | str] = None,
    seed: Optional[int] = None,
    redact_secrets: bool = False,
    allow_no_zdr: bool = False,
    max_evidence_chars: int = 80_000,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
    strict_mock_only: bool = False,
    r1_numeric_scores: Optional[Sequence[float]] = None,
    r2_numeric_scores: Optional[Sequence[float]] = None,
) -> Dict[str, Any]:
    """Execute a full (or resumed) Multi-Family Blind Delphi deliberation."""
    t0 = time.monotonic()

    resuming = resume_dir is not None
    if resuming:
        target_dir = Path(resume_dir).expanduser().resolve()
        if not target_dir.is_dir():
            raise HarnessError(f"Resume directory does not exist: {target_dir}")
        ckpt = RunCheckpoint(target_dir)
        meta = ckpt.load_meta(strict=True)
        if not meta:
            raise HarnessError(f"Cannot resume Delphi run: run_meta.json missing in {target_dir}")
        saved_cfg = meta.get("config", {})
    else:
        meta = {}
        saved_cfg = {}

    merged: Dict[str, Any] = {}
    merged.update(saved_cfg)
    if spec:
        merged.update(dict(spec))

    raw_topic = str(topic or merged.get("topic") or "").strip()
    if not raw_topic:
        raise HarnessError("Delphi requires a non-empty `topic` (via --topic, --spec, or resumed run_meta.json).")

    # Sanitize topic & questions BEFORE writing any files, titles, or prompts!
    eff_topic, _ = sanitize_text(raw_topic, redact=redact_secrets, source="delphi topic")
    raw_questions = list(questions) if questions is not None else list(merged.get("questions", []))
    eff_questions: List[str] = []
    for idx, q in enumerate(raw_questions):
        clean_q, _ = sanitize_text(str(q), redact=redact_secrets, source=f"delphi question[{idx}]")
        eff_questions.append(clean_q)

    if not resuming:
        target_dir = make_run_dir("delphi", run_dir=run_dir, slug=eff_topic[:24])
        ckpt = RunCheckpoint(target_dir)
        ckpt.assert_fresh_run_dir()

    eff_variant = str(variant if variant is not None else (merged.get("variant") or "modified")).strip().lower()
    if eff_variant not in DELPHI_VARIANTS:
        raise HarnessError(f"Unknown Delphi variant '{eff_variant}'. Choose from: {', '.join(DELPHI_VARIANTS)}")

    eff_profile = str(profile if profile is not None else (merged.get("profile") or "standard")).strip()
    prof_obj = get_profile(eff_profile)
    raw_chair = str(chair if chair is not None else (merged.get("chair") or prof_obj.default_chair))
    eff_chair = resolve_provider_name(raw_chair, profile=eff_profile)
    raw_dual_chair = dual_chair if dual_chair is not None else merged.get("dual_chair")
    eff_dual_chair = resolve_provider_name(str(raw_dual_chair), profile=eff_profile) if raw_dual_chair else None

    if exclude_chairman_from_members is not None:
        eff_exclude_chair = bool(exclude_chairman_from_members)
    elif "exclude_chairman_from_members" in merged:
        eff_exclude_chair = bool(merged["exclude_chairman_from_members"])
    else:
        eff_exclude_chair = True

    eff_cross_exam = bool(cross_exam if cross_exam is not None else merged.get("cross_exam", False))
    eff_seed = seed if seed is not None else merged.get("seed")

    chair_adapter = _resolve_adapter(eff_chair, providers_override, profile=eff_profile, strict_mock_only=strict_mock_only)
    chair_specs: List[Tuple[str, ProviderAdapter]] = [(eff_chair, chair_adapter)]
    dual_chair_adapter: Optional[ProviderAdapter] = None
    if eff_dual_chair:
        dual_chair_adapter = _resolve_adapter(str(eff_dual_chair), providers_override, profile=eff_profile, strict_mock_only=strict_mock_only)
        chair_specs.append((str(eff_dual_chair), dual_chair_adapter))

    raw_panelists = (
        list(panelists)
        if panelists is not None
        else (
            list(merged["panelists"])
            if merged.get("panelists")
            else _default_panelists_for_chairs([c for c, _ in chair_specs], eff_exclude_chair, eff_profile)
        )
    )
    active_panelists, newly_excluded = _filter_panelists_excluding_chairs(
        raw_panelists,
        chair_specs=chair_specs,
        exclude_chairman=eff_exclude_chair,
        providers_override=providers_override,
        profile=eff_profile,
        redact_secrets=redact_secrets,
        strict_mock_only=strict_mock_only,
    )
    prior_excluded = list(merged.get("excluded_chair_members", [])) if resuming else []
    excluded_members = list(dict.fromkeys(prior_excluded + newly_excluded))

    # Pre-validate ALL active panelists & chair seats against `eff_profile` BEFORE invoking ANY provider!
    _seat_defaults(chair_adapter, eff_chair, eff_profile)
    if eff_dual_chair and dual_chair_adapter is not None:
        _seat_defaults(dual_chair_adapter, str(eff_dual_chair), eff_profile)
    for p in active_panelists:
        p_prov = str(p.get("provider", p.get("engine", "claude")))
        p_ad = _resolve_adapter(p_prov, providers_override, profile=eff_profile, strict_mock_only=strict_mock_only)
        _seat_defaults(p_ad, p_prov, eff_profile, explicit_model=p.get("model"))

    # Evidence Parity: on resume, verify evidence_bundle.md SHA-256 matches recorded hash!
    evidence_path = target_dir / "evidence_bundle.md"
    if resuming:
        if not evidence_path.is_file():
            raise HarnessError(f"Cannot resume Delphi run: evidence_bundle.md missing in {target_dir}")
        evidence_md = evidence_path.read_text(encoding="utf-8")
        evidence_sha = hash_text(evidence_md)
        expected_ev_sha = (meta.get("evidence") or {}).get("sha256")
        if expected_ev_sha and evidence_sha != expected_ev_sha:
            raise HarnessError(
                f"Evidence integrity check failed on --resume: evidence_bundle.md SHA-256 is "
                f"{evidence_sha}, expected {expected_ev_sha}. Cannot mix evidence across resumed experts."
            )
        evidence_meta: Dict[str, Any] = {
            "sha256": evidence_sha,
            "total_chars": len(evidence_md),
            "reused_from_resume": True,
        }
    else:
        src_list = list(evidence_sources) if evidence_sources else list(merged.get("evidence_sources", []))
        inline_notes: List[Tuple[str, str]] = []
        eff_evidence_text = evidence_text if evidence_text is not None else merged.get("evidence_text")
        if eff_evidence_text:
            inline_notes.append(("Context & Evidence", str(eff_evidence_text)))
        if not src_list and not inline_notes:
            inline_notes.append(("Topic Statement", eff_topic))

        bundle: EvidenceBundle = build_evidence_bundle(
            sources=src_list,
            inline_notes=inline_notes,
            max_chars=max_evidence_chars,
            redact=redact_secrets,
            title=f"Delphi Evidence Bundle: {eff_topic}",
        )
        bundle.save(evidence_path)
        evidence_md = bundle.markdown
        evidence_sha = bundle.sha256
        evidence_meta = bundle.to_metadata()

    persisted_config = {
        "topic": eff_topic,
        "variant": eff_variant,
        "questions": eff_questions,
        "profile": eff_profile,
        "chair": eff_chair,
        "dual_chair": eff_dual_chair,
        "exclude_chairman_from_members": eff_exclude_chair,
        "excluded_chair_members": excluded_members,
        "cross_exam": eff_cross_exam,
        "seed": eff_seed,
        "panelists": active_panelists,
    }
    meta_record = ckpt.init_meta(
        method="delphi",
        config=persisted_config,
        resumed=resuming,
        extra={"evidence": evidence_meta},
    )
    run_id = str(meta_record["run_id"])
    config_hash = str(meta_record["config_hash"])

    # Extra speaker-scrubbing terms (active panelist IDs + non-generic providers; skip bare 'cursor'/'google'
    # so delphi_stats preserves legitimate technical terms like 'cursor-based pagination' & 'Google login')
    _GENERIC_TERMS = {"cursor", "google", "mock"}
    extra_scrub_terms: List[str] = []
    for p in active_panelists:
        pid_str = str(p["id"])
        if pid_str.lower() not in _GENERIC_TERMS:
            extra_scrub_terms.append(pid_str)
        prov_raw = str(p.get("provider", p.get("engine", "")))
        if prov_raw:
            if prov_raw.lower() not in _GENERIC_TERMS:
                extra_scrub_terms.append(prov_raw)
            prov_canon = resolve_provider_name(prov_raw, profile=eff_profile)
            if prov_canon.lower() not in _GENERIC_TERMS:
                extra_scrub_terms.append(prov_canon)
    extra_scrub_terms = list(dict.fromkeys(t for t in extra_scrub_terms if t))

    # ------------------------------------------------------------------
    # ROUND 1: Parallel Independent Clean-Room Execution + Run-Bound Checkpoints
    # ------------------------------------------------------------------
    r1_outputs: Dict[str, Dict[str, Any]] = {}
    skipped_r1: List[str] = []
    executed_r1: List[str] = []
    to_run_r1: List[Dict[str, Any]] = []

    for p in active_panelists:
        pid = str(p["id"])
        existing_ckpt = (
            ckpt.load_done(
                pid,
                stage="round1",
                expected_run_id=run_id,
                expected_input_hash=evidence_sha,
                expected_config_hash=config_hash,
            )
            if resuming
            else None
        )
        if existing_ckpt is not None:
            r1_outputs[pid] = existing_ckpt["payload"]
            skipped_r1.append(pid)
        else:
            to_run_r1.append(p)

    def _run_one_r1(p: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
        pid = str(p["id"])
        prov_name = str(p.get("provider", p.get("engine", "claude")))
        adapter = _resolve_adapter(prov_name, providers_override, profile=eff_profile, strict_mock_only=strict_mock_only)
        default_model, default_effort, default_verbosity = _seat_defaults(
            adapter, prov_name, eff_profile, explicit_model=p.get("model")
        )
        sys_prompt, user_prompt = _build_round1_prompts(
            eff_topic, eff_questions, evidence_md, eff_variant, p, adapter
        )
        req = ProviderRequest(
            prompt=user_prompt,
            system_prompt=sys_prompt,
            model=p.get("model") or default_model,
            effort=p.get("effort") or default_effort,
            verbosity=p.get("verbosity") or default_verbosity,
            timeout_sec=int(p.get("timeout_sec", prof_obj.timeout_sec)),
            read_paths=tuple(str(rp) for rp in p.get("read_paths", ())),
            allow_no_zdr=allow_no_zdr,
            allow_failover=False,
            redact_secrets=redact_secrets,
            extra_metadata={"role": f"delphi_r1:{pid}", "panelist_id": pid, "stage": "round1"},
        )
        try:
            resp = adapter.invoke(req)
        except Exception as exc:
            ckpt.mark_failed(pid, str(exc), stage="round1", extra={"provider": prov_name})
            raise

        md_path = ckpt.output_artifact_path(pid, stage="round1", ext=".md")
        atomic_write_text(md_path, resp.text)
        payload = {
            "id": pid,
            "provider": canonical_provider_name(prov_name),
            "family": resp.family,
            "requested_model": resp.requested_model,
            "observed_model": resp.observed_model,
            "elapsed_sec": resp.elapsed_sec,
            "output_file": str(md_path),
            "text": resp.text,
            "scrubbed_text": _scrub_with_extra(resp.text, extra_scrub_terms),
        }
        ckpt.mark_done(
            pid,
            payload,
            stage="round1",
            run_id=run_id,
            input_hash=evidence_sha,
            config_hash=config_hash,
        )
        return pid, payload

    if to_run_r1:
        failures: List[Tuple[str, Exception]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(to_run_r1)) as pool:
            fut_map = {pool.submit(_run_one_r1, p): str(p["id"]) for p in to_run_r1}
            for fut in concurrent.futures.as_completed(fut_map):
                pid = fut_map[fut]
                try:
                    done_id, payload = fut.result()
                    r1_outputs[done_id] = payload
                    executed_r1.append(done_id)
                except Exception as exc:
                    failures.append((pid, exc))
        if failures:
            ckpt.update_meta({
                "status": "partial_failed",
                "failed_round1": [pid for pid, _ in failures],
                "completed_round1": sorted(r1_outputs.keys()),
            })
            details = "; ".join(f"{pid}: {exc}" for pid, exc in failures)
            raise HarnessError(
                f"Delphi Round 1 failed for {len(failures)} panelist(s) (completed experts are checkpointed; "
                f"re-run with --resume \"{target_dir}\"): {details}"
            )

    # ------------------------------------------------------------------
    # BLIND SHUFFLE & DYNAMIC SPEAKER SCRUBBING
    # ------------------------------------------------------------------
    panelist_ids = [str(p["id"]) for p in active_panelists]
    existing_bmap = ckpt.load_blind_map() if resuming else None
    if existing_bmap and set(existing_bmap.values()) == set(panelist_ids):
        blind_map = existing_bmap
    else:
        blind_map = delphi_blind_shuffle(panelist_ids, seed=eff_seed, label_prefix="Expert")
        ckpt.save_blind_map(blind_map, metadata={"variant": eff_variant, "seed": eff_seed})

    id_to_blind = {pid: lbl for lbl, pid in blind_map.items()}
    blind_sections: List[str] = []
    for blind_label in sorted(blind_map.keys()):
        pid = blind_map[blind_label]
        raw_text = str(r1_outputs[pid].get("text", ""))
        scrubbed = _scrub_with_extra(raw_text, extra_scrub_terms)
        r1_outputs[pid]["scrubbed_text"] = scrubbed
        blind_sections.append(f"#### [{blind_label}]\n{fenced(scrubbed, 'markdown')}")
    blind_bundle_md = "\n\n".join(blind_sections)

    # ------------------------------------------------------------------
    # OPTIONAL ROUND 1.5: BLIND CROSS-EXAMINATION
    # ------------------------------------------------------------------
    r15_outputs: Dict[str, Dict[str, Any]] = {}
    cross_exam_bundle_md: Optional[str] = None
    if eff_cross_exam:
        r15_input_hash = hash_canonical_json({
            "evidence_sha": evidence_sha,
            "blind_map": blind_map,
            "scrubbed_r1": {
                lbl: r1_outputs[pid]["scrubbed_text"]
                for lbl, pid in sorted(blind_map.items())
            },
        })
        to_run_r15: List[Dict[str, Any]] = []
        for p in active_panelists:
            pid = str(p["id"])
            done_rec = (
                ckpt.load_done(
                    pid,
                    stage="round15",
                    expected_run_id=run_id,
                    expected_input_hash=r15_input_hash,
                    expected_config_hash=config_hash,
                )
                if resuming
                else None
            )
            if done_rec is not None:
                r15_outputs[pid] = done_rec["payload"]
            else:
                to_run_r15.append(p)

        def _run_one_r15(p: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
            pid = str(p["id"])
            own_lbl = id_to_blind[pid]
            prov_name = str(p.get("provider", p.get("engine", "claude")))
            adapter = _resolve_adapter(prov_name, providers_override, profile=eff_profile, strict_mock_only=strict_mock_only)
            default_model, default_effort, default_verbosity = _seat_defaults(
                adapter, prov_name, eff_profile, explicit_model=p.get("model")
            )

            peer_blocks = "\n\n".join(
                f"#### [{lbl}]\n{fenced(r1_outputs[other_id]['scrubbed_text'], 'markdown')}"
                for lbl, other_id in sorted(blind_map.items())
                if other_id != pid
            )
            sys_prompt, user_prompt = _build_cross_exam_prompts(
                eff_topic,
                eff_variant,
                own_lbl,
                r1_outputs[pid]["scrubbed_text"],
                peer_blocks,
                adapter,
                p,
            )
            req = ProviderRequest(
                prompt=user_prompt,
                system_prompt=sys_prompt,
                model=p.get("model") or default_model,
                effort=p.get("effort") or default_effort,
                verbosity=p.get("verbosity") or default_verbosity,
                timeout_sec=int(p.get("timeout_sec", prof_obj.timeout_sec)),
                allow_no_zdr=allow_no_zdr,
                allow_failover=False,
                redact_secrets=redact_secrets,
                extra_metadata={"role": f"delphi_r15:{pid}", "panelist_id": pid, "stage": "round15"},
            )
            try:
                resp = adapter.invoke(req)
            except Exception as exc:
                ckpt.mark_failed(pid, str(exc), stage="round15", extra={"provider": prov_name})
                raise

            scrubbed_ce = _scrub_with_extra(resp.text, extra_scrub_terms)
            ce_path = ckpt.output_artifact_path(pid, stage="round15", ext=".md")
            atomic_write_text(ce_path, resp.text)
            payload = {
                "id": pid,
                "blind_label": own_lbl,
                "provider": canonical_provider_name(prov_name),
                "observed_model": resp.observed_model,
                "text": resp.text,
                "scrubbed_text": scrubbed_ce,
                "output_file": str(ce_path),
            }
            ckpt.mark_done(
                pid,
                payload,
                stage="round15",
                run_id=run_id,
                input_hash=r15_input_hash,
                config_hash=config_hash,
            )
            return pid, payload

        if to_run_r15:
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(to_run_r15)) as pool:
                futs = [pool.submit(_run_one_r15, p) for p in to_run_r15]
                for fut in concurrent.futures.as_completed(futs):
                    done_id, payload = fut.result()
                    r15_outputs[done_id] = payload

        cross_exam_bundle_md = "\n\n".join(
            f"#### [{lbl} Cross-Examination]\n{fenced(r15_outputs[pid]['scrubbed_text'], 'markdown')}"
            for lbl, pid in sorted(blind_map.items())
            if pid in r15_outputs
        )

    numeric_conv: Optional[Dict[str, Any]] = None
    if r1_numeric_scores and r2_numeric_scores:
        numeric_conv = delphi_numeric_convergence(r1_numeric_scores, r2_numeric_scores)

    # ------------------------------------------------------------------
    # ROUND 2: NEUTRAL THIRD-FAMILY CHAIR SYNTHESIS (SCHEMA-ENFORCED)
    # ------------------------------------------------------------------
    verdict_schema = load_builtin_schema("delphi_verdict_schema.json")[1]
    chair_model, chair_effort, chair_verbosity = _seat_defaults(chair_adapter, eff_chair, eff_profile)
    chair_sys, chair_user = _build_chair_prompts(
        eff_topic,
        eff_questions,
        eff_variant,
        evidence_md,
        blind_bundle_md,
        cross_exam_bundle_md,
        chair_adapter,
        is_dual_chair=False,
    )
    chair_req = ProviderRequest(
        prompt=chair_user,
        system_prompt=chair_sys,
        model=chair_model,
        effort=chair_effort,
        verbosity=chair_verbosity,
        schema=verdict_schema,
        timeout_sec=prof_obj.timeout_sec,
        allow_no_zdr=allow_no_zdr,
        allow_failover=False,
        redact_secrets=redact_secrets,
        extra_metadata={"role": "delphi_chair", "stage": "round2"},
    )
    chair_resp = chair_adapter.invoke(chair_req)
    verdict_data = chair_resp.structured if isinstance(chair_resp.structured, dict) else json.loads(chair_resp.text)
    validate_payload(verdict_data, verdict_schema, label="Delphi Chair")

    chair_info = {
        "provider": canonical_provider_name(eff_chair),
        "family": chair_resp.family,
        "requested_model": chair_resp.requested_model,
        "observed_model": chair_resp.observed_model,
        "elapsed_sec": chair_resp.elapsed_sec,
    }

    dual_chair_verdict: Optional[Dict[str, Any]] = None
    dual_chair_path: Optional[Path] = None
    if eff_dual_chair and dual_chair_adapter is not None:
        dc_model, dc_effort, dc_verbosity = _seat_defaults(dual_chair_adapter, str(eff_dual_chair), eff_profile)
        dc_sys, dc_user = _build_chair_prompts(
            eff_topic,
            eff_questions,
            eff_variant,
            evidence_md,
            blind_bundle_md,
            cross_exam_bundle_md,
            dual_chair_adapter,
            is_dual_chair=True,
        )
        dc_resp = dual_chair_adapter.invoke(
            ProviderRequest(
                prompt=dc_user,
                system_prompt=dc_sys,
                model=dc_model,
                effort=dc_effort,
                verbosity=dc_verbosity,
                schema=verdict_schema,
                timeout_sec=prof_obj.timeout_sec,
                allow_no_zdr=allow_no_zdr,
                allow_failover=False,
                redact_secrets=redact_secrets,
                extra_metadata={"role": "delphi_dual_chair", "stage": "round2_dual"},
            )
        )
        dual_chair_verdict = dc_resp.structured if isinstance(dc_resp.structured, dict) else json.loads(dc_resp.text)
        validate_payload(dual_chair_verdict, verdict_schema, label="Delphi Dual Chair")
        dual_chair_path = atomic_write_json(target_dir / "consensus_verdict_dual_chair.json", dual_chair_verdict)

    verdict_json_path = atomic_write_json(target_dir / "consensus_verdict.json", verdict_data)
    report_md = _render_consensus_markdown(
        eff_topic,
        eff_variant,
        verdict_data,
        blind_map,
        evidence_sha,
        chair_info,
        numeric_conv=numeric_conv,
    )
    report_md_path = atomic_write_text(target_dir / "round2_consensus_report.md", report_md)

    html_payload = {
        "variant": eff_variant,
        "chair_provider": chair_info["provider"],
        "exclude_chairman_from_members": eff_exclude_chair,
        "blind_map": blind_map,
        "panelists": panelist_ids,
        "verdict": verdict_data,
        "numeric_convergence": numeric_conv,
    }
    report_html_path = write_report_html(
        target_dir / "report.html",
        method="delphi",
        title=f"Delphi Verdict: {eff_topic}",
        data=html_payload,
        subtitle=f"Variant: {eff_variant} | Chair: {chair_info['provider']} ({chair_info['observed_model']})",
    )

    elapsed_total = round(time.monotonic() - t0, 3)
    ckpt.update_meta({
        "status": "completed",
        "elapsed_sec": elapsed_total,
        "chair_info": chair_info,
        "completed_round1": sorted(r1_outputs.keys()),
        "skipped_round1": skipped_r1,
        "executed_round1": executed_r1,
        "artifacts": {
            "evidence_bundle": str(evidence_path),
            "blind_map": str(ckpt.blind_map_path),
            "consensus_verdict": str(verdict_json_path),
            "consensus_report": str(report_md_path),
            "report_html": str(report_html_path),
            "dual_chair_verdict": str(dual_chair_path) if dual_chair_path else None,
        },
    })

    return {
        "run_id": run_id,
        "run_dir": str(target_dir),
        "variant": eff_variant,
        "profile": eff_profile,
        "topic": eff_topic,
        "evidence_sha256": evidence_sha,
        "blind_map": blind_map,
        "exclude_chairman_from_members": eff_exclude_chair,
        "excluded_chair_members": excluded_members,
        "chair": chair_info,
        "panelists_executed": executed_r1,
        "panelists_skipped": skipped_r1,
        "cross_exam_enabled": eff_cross_exam,
        "numeric_convergence": numeric_conv,
        "verdict": verdict_data,
        "dual_chair_verdict": dual_chair_verdict,
        "artifacts": {
            "evidence_bundle": str(evidence_path),
            "blind_map": str(ckpt.blind_map_path),
            "consensus_verdict": str(verdict_json_path),
            "consensus_report": str(report_md_path),
            "report_html": str(report_html_path),
        },
    }
