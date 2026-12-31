#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Executable Quantitative, Risk, Structuring & Learning Method Runners (v2.1.0 hardened).

Hardened guarantees:
- Profile-aware xAI seat resolution (`--profile grok_native` routes to `grok`, never silently `cursor`)
- Fail-loudly profile seat lookup (no silent fallback on misconfigured seats)
- AHP: 0..10 ("higher is better") alternative score validation + full option x criterion coverage +
  unanchored CR>0.10 triad revision prompt
- IDEA: strict validation of `unit`, `round_number`, and `expert_id` before aggregation
- NGT: rejects duplicate normalized providers; canonical candidate IDs (`C1`, `C2`, ...);
  rejects unknown or duplicate votes cleanly instead of silently dropping them
- Pre-mortem: sanitizes inline text BEFORE generating hash-safe slug/title
- FMEA: strips severity hints to prevent anchoring; assigns canonical Python IDs (`FM-01`, ...);
  validates every evaluator returns exact canonical IDs; passes `gate_note` when provided
- SODA: preserves legitimate self-loops (`u == v`) and fails loudly on edges referencing unknown nodes
- AAR: CLI/caller `provider=None` preserves spec's `provider` (e.g. `ollama`) instead of overriding to `agy`
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import inspect
import json
import math
import random
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from dsuite.core.checkpoint import (
    RunCheckpoint,
    atomic_write_json,
    atomic_write_text,
    diff_snapshots,
    hash_canonical_json,
    make_run_dir,
)
from dsuite.core.evidence import build_evidence_bundle
from dsuite.core.isolation import HarnessError
from dsuite.core.ledger import (
    append_aar_record,
    compute_rcf_reference_class,
    read_aar_records,
)
from dsuite.core.profiles import (
    constitutional_framing,
    get_profile,
    get_seat_config,
    resolve_xai_provider,
)
from dsuite.core.report_html import write_report_html
from dsuite.core.sanitizer import sanitize_text
from dsuite.core.schemas import fenced, load_builtin_schema, validate_payload
from dsuite.math_engines.ahp import (
    ahp_aggregate_matrices,
    ahp_build_matrix_from_pairs,
    ahp_sensitivity_check,
    ahp_solve,
)
from dsuite.math_engines.delphi_stats import delphi_blind_shuffle, scrub_speaker_mentions
from dsuite.math_engines.fmea import (
    fmea_aggregate_ratings,
    fmea_matches_other_canonical,
    fmea_names_compatible,
)
from dsuite.math_engines.idea import idea_aggregate, normalize_idea_unit, round_shift_delta
from dsuite.math_engines.ngt import (
    ngt_aggregate_rankings,
    ngt_dedup_ideas,
    ngt_shuffle_candidates,
)
from dsuite.math_engines.soda import soda_analyze_map, soda_normalize_label, soda_to_mermaid
from dsuite.providers.base import ProviderAdapter, ProviderRequest
from dsuite.providers.registry import canonical_provider_name, get_provider, resolve_provider_name


def _profile_xai_provider(profile: str) -> str:
    return resolve_xai_provider(profile)


def _default_quant_providers(profile: str) -> List[str]:
    return ["claude", "codex", _profile_xai_provider(profile)]


def _default_quad_providers(profile: str) -> List[str]:
    return ["claude", "codex", _profile_xai_provider(profile), "agy"]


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
            f"strict_mock_only=True forbids fallback to live provider '{name}' (resolved '{canon}', not in providers_override)."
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


def _assert_unique_normalized_providers(
    providers: Sequence[str],
    *,
    method_name: str,
    profile: Optional[str] = None,
) -> List[str]:
    seen: Dict[str, str] = {}
    out: List[str] = []
    for raw in providers:
        canon = resolve_provider_name(str(raw), profile=profile)
        if canon in seen:
            raise HarnessError(
                f"{method_name} received duplicate normalized provider '{canon}' "
                f"(from {seen[canon]!r} and {raw!r}). Each seat must be unique."
            )
        seen[canon] = str(raw)
        out.append(canon)
    return out


def _prevalidate_seats(
    seat_list: Sequence[str],
    profile: str,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
    *,
    strict_mock_only: bool = False,
) -> None:
    """Validates every seat against `profile` BEFORE invoking ANY provider."""
    for prov in seat_list:
        ad = _resolve_adapter(prov, providers_override, profile=profile, strict_mock_only=strict_mock_only)
        _seat_defaults(ad, prov, profile)


def _invoke_structured(
    provider_name: str,
    *,
    prompt: str,
    system_prompt: str,
    schema: Dict[str, Any],
    profile: str,
    redact_secrets: bool,
    allow_no_zdr: bool,
    extra_metadata: Dict[str, Any],
    providers_override: Optional[Mapping[str, ProviderAdapter]],
    label: str,
    strict_mock_only: bool = False,
) -> Dict[str, Any]:
    adapter = _resolve_adapter(provider_name, providers_override, profile=profile, strict_mock_only=strict_mock_only)
    model, effort, verbosity = _seat_defaults(adapter, provider_name, profile)
    prof_obj = get_profile(profile)
    resp = adapter.invoke(
        ProviderRequest(
            prompt=prompt,
            system_prompt=system_prompt,
            model=model,
            effort=effort,
            verbosity=verbosity,
            schema=schema,
            timeout_sec=prof_obj.timeout_sec,
            allow_no_zdr=allow_no_zdr,
            allow_failover=False,
            redact_secrets=redact_secrets,
            extra_metadata=extra_metadata,
        )
    )
    payload = resp.structured if isinstance(resp.structured, dict) else json.loads(resp.text)
    validate_payload(payload, schema, label=label)
    return payload


def _build_optional_evidence(
    title: str,
    evidence_sources: Sequence[Any],
    inline_text: Optional[str],
    fallback_note: str,
    redact_secrets: bool,
    save_path: Path,
) -> Tuple[str, str]:
    notes: List[Tuple[str, str]] = []
    if inline_text:
        notes.append(("Context", inline_text))
    if not evidence_sources and not notes:
        notes.append(("Subject", fallback_note))
    bundle = build_evidence_bundle(
        sources=evidence_sources,
        inline_notes=notes,
        redact=redact_secrets,
        title=title,
    )
    bundle.save(save_path)
    return bundle.markdown, bundle.sha256


def _safe_inline_slug(prefix: str, text: str) -> str:
    """Produces a non-leaking hash-derived slug for inline user text."""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]
    return f"{prefix}_{digest}"


# ============================================================================
# 1. AHP RUNNER (Swap Debias + Unanchored CR <= 0.10 Revision + 0..10 Scoring)
# ============================================================================

def _merge_ahp_revision_pairs(
    existing_pairs: List[Dict[str, Any]],
    revised_comparisons: Sequence[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    revised_keys: set[Tuple[str, str]] = set()
    new_entries: List[Dict[str, Any]] = []
    for comp in revised_comparisons:
        a = str(comp["criterion_a"])
        b = str(comp["criterion_b"])
        key = tuple(sorted((a, b)))
        revised_keys.add(key)  # type: ignore[arg-type]
        new_entries.append({
            "criterion_a": a,
            "criterion_b": b,
            "ratio": float(comp["ratio"]),
        })

    kept = [
        p for p in existing_pairs
        if tuple(sorted((str(p["criterion_a"]), str(p["criterion_b"])))) not in revised_keys
    ]
    return kept + new_entries


def run_ahp(
    *,
    goal: str,
    criteria: Sequence[str],
    options: Optional[Sequence[str]] = None,
    evidence_sources: Sequence[Any] = (),
    evidence_text: Optional[str] = None,
    providers: Optional[Sequence[str]] = None,
    max_revisions: int = 2,
    sensitivity_delta: float = 0.10,
    profile: str = "standard",
    run_dir: Optional[Path | str] = None,
    redact_secrets: bool = False,
    allow_no_zdr: bool = False,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
) -> Dict[str, Any]:
    """
    Runs multi-family Analytic Hierarchy Process (Saaty, 1980):
    - Position-swap debiasing (forward + reversed passes per expert)
    - Geometric-mean matrix aggregation across experts
    - Principal eigenvector + CR calculation in pure Python
    - Unanchored targeted revision loop whenever CR > 0.10 focusing on `worst_triad`
    - Strict 0..10 (higher is better) option scoring with full option x criterion coverage check
    """
    t0 = time.monotonic()
    clean_goal, _ = sanitize_text(str(goal).strip(), redact=redact_secrets, source="ahp goal")
    crit_list: List[str] = []
    for idx, c in enumerate(criteria):
        raw_c = str(c).strip()
        if raw_c:
            clean_c, _ = sanitize_text(raw_c, redact=redact_secrets, source=f"ahp criterion[{idx}]")
            crit_list.append(clean_c)
    if len(crit_list) < 2 or len(crit_list) > 10:
        raise HarnessError(f"AHP requires 2..10 criteria, got {len(crit_list)}")

    opt_list: List[str] = []
    for idx, o in enumerate(options or []):
        raw_o = str(o).strip()
        if raw_o:
            clean_o, _ = sanitize_text(raw_o, redact=redact_secrets, source=f"ahp option[{idx}]")
            opt_list.append(clean_o)

    seat_list = _assert_unique_normalized_providers(
        list(providers) if providers else _default_quant_providers(profile),
        method_name="AHP",
        profile=profile,
    )
    _prevalidate_seats(seat_list, profile, providers_override)
    rdir = make_run_dir("ahp", run_dir=run_dir, slug=clean_goal[:24])
    ckpt = RunCheckpoint(rdir)
    ev_md, ev_sha = _build_optional_evidence(
        f"AHP Evidence: {clean_goal}",
        evidence_sources,
        evidence_text,
        clean_goal,
        redact_secrets,
        rdir / "evidence_bundle.md",
    )
    ahp_schema = load_builtin_schema("ahp_schema.json")[1]

    forward_pairs = [(crit_list[i], crit_list[j]) for i in range(len(crit_list)) for j in range(i + 1, len(crit_list))]
    reversed_pairs = [(b, a) for a, b in forward_pairs]

    ckpt.init_meta(
        method="ahp",
        config={"goal": clean_goal, "criteria": crit_list, "options": opt_list, "providers": seat_list, "max_revisions": max_revisions, "profile": profile},
        extra={"evidence_sha256": ev_sha},
    )

    def _eval_expert_pass(prov: str, direction: str, pair_list: Sequence[Tuple[str, str]], include_opts: bool) -> Dict[str, Any]:
        adapter = _resolve_adapter(prov, providers_override)
        fam = adapter.capabilities.family if adapter.capabilities.family != "mock" else prov
        sys_prompt = constitutional_framing(fam, role="AHP Pairwise Comparison Evaluator")
        pairs_str = "\n".join(f"- ({a}) vs ({b}): ratio = importance({a}) / importance({b})" for a, b in pair_list)
        opt_instr = (
            f"\nAlso score EVERY option in {json.dumps(opt_list, ensure_ascii=False)} against EVERY criterion "
            f"in {json.dumps(crit_list, ensure_ascii=False)} inside `option_scores` using a strict **0 to 10** "
            f"numeric scale where **0 = worst performance and 10 = best performance (higher is strictly better)**."
            if include_opts and opt_list
            else ""
        )
        prompt = f"""[AHP PAIRWISE EVALUATION — {direction.upper()} PASS]
Goal: {clean_goal}
Criteria: {json.dumps(crit_list, ensure_ascii=False)}

### EVIDENCE
{fenced(ev_md, "markdown")}

### PAIRS TO EVALUATE (Saaty 1/9 .. 9 scale; >1 favors criterion_a, <1 favors criterion_b)
{pairs_str}
{opt_instr}

Set `direction` = "{direction}", `evaluator_id` = "{prov}", and return ONLY strict JSON matching AHPPairwiseEvaluation.
"""
        return _invoke_structured(
            prov,
            prompt=prompt,
            system_prompt=sys_prompt,
            schema=ahp_schema,
            profile=profile,
            redact_secrets=redact_secrets,
            allow_no_zdr=allow_no_zdr,
            extra_metadata={
                "role": f"ahp_{direction}:{prov}",
                "direction": direction,
                "provider": prov,
                "expert_id": prov,
                "criteria": list(crit_list),
                "options": list(opt_list) if include_opts else [],
                "pairs": [list(pair) for pair in pair_list],
            },
            providers_override=providers_override,
            label=f"AHP {direction} ({prov})",
        )

    expert_pairs: Dict[str, List[Dict[str, Any]]] = {p: [] for p in seat_list}
    raw_option_scores: Dict[str, Dict[str, List[float]]] = {}
    raw_passes: Dict[str, Dict[str, Any]] = {}

    tasks: List[Tuple[str, str, Sequence[Tuple[str, str]], bool]] = []
    for p in seat_list:
        tasks.append((p, "forward", forward_pairs, bool(opt_list)))
        tasks.append((p, "reversed", reversed_pairs, False))

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(tasks))) as pool:
        futs = {pool.submit(_eval_expert_pass, p, d, pl, io): (p, d, pl) for p, d, pl, io in tasks}
        for fut in concurrent.futures.as_completed(futs):
            p, d, requested_pairs = futs[fut]
            res = fut.result()
            raw_passes[f"{p}_{d}"] = res
            returned_directed: List[Tuple[str, str]] = []
            seen_directed: set[Tuple[str, str]] = set()
            for comp in res.get("comparisons", []):
                ca = str(comp["criterion_a"])
                cb = str(comp["criterion_b"])
                pair_t = (ca, cb)
                if pair_t in seen_directed:
                    raise HarnessError(
                        f"AHP {d}-pass for '{p}' returned duplicate comparison pair {pair_t}."
                    )
                seen_directed.add(pair_t)
                returned_directed.append(pair_t)
                expert_pairs[p].append({
                    "criterion_a": ca,
                    "criterion_b": cb,
                    "ratio": float(comp["ratio"]),
                })
            # Strictly verify BOTH forward (a, b) AND reversed (b, a) passes returned exact requested pairs!
            req_set = set(requested_pairs)
            missing_pairs = [pair for pair in requested_pairs if pair not in seen_directed]
            unexpected_pairs = [pair for pair in returned_directed if pair not in req_set]
            if missing_pairs or unexpected_pairs:
                raise HarnessError(
                    f"AHP {d}-pass pair validation failed for '{p}': "
                    f"missing={missing_pairs[:4]}, unexpected={unexpected_pairs[:4]}."
                )
            if d == "forward" and opt_list:
                seen_oc: set[Tuple[str, str]] = set()
                for os_item in res.get("option_scores", []) or []:
                    opt = str(os_item["option"])
                    crit = str(os_item["criterion"])
                    score_val = float(os_item["score"])
                    if not math.isfinite(score_val) or not (0.0 <= score_val <= 10.0):
                        raise HarnessError(
                            f"AHP option score from '{p}' for ({opt}, {crit}) out of locked 0..10 range: {score_val}"
                        )
                    if opt in opt_list and crit in crit_list:
                        if (opt, crit) in seen_oc:
                            raise HarnessError(f"AHP evaluator '{p}' returned duplicate option_score for ({opt}, {crit}).")
                        seen_oc.add((opt, crit))
                        raw_option_scores.setdefault(opt, {}).setdefault(crit, []).append(score_val)
                expected_oc = {(o, c) for o in opt_list for c in crit_list}
                missing_oc = sorted(expected_oc - seen_oc)
                if missing_oc:
                    raise HarnessError(
                        f"AHP evaluator '{p}' missed option x criterion scores (0..10): {missing_oc[:6]}"
                    )

    def _solve_current() -> Tuple[List[List[float]], Dict[str, Any]]:
        mats = [ahp_build_matrix_from_pairs(crit_list, expert_pairs[p]) for p in seat_list]
        agg_mat = ahp_aggregate_matrices(mats)
        return agg_mat, ahp_solve(agg_mat, crit_list)

    agg_matrix, solved = _solve_current()
    revision_history: List[Dict[str, Any]] = [
        {"round": 0, "cr": solved["cr"], "consistent": solved["consistent"], "worst_triad": solved["worst_triad"]}
    ]

    revision_rounds = 0
    while (not solved["consistent"]) and revision_rounds < max(0, int(max_revisions)):
        revision_rounds += 1
        wt = solved.get("worst_triad") or {}
        triad_labels = list(wt.get("triad", crit_list[:3]))
        triad_pairs = [
            (triad_labels[0], triad_labels[1]),
            (triad_labels[1], triad_labels[2]),
            (triad_labels[0], triad_labels[2]),
        ]

        def _revise_one(prov: str) -> Tuple[str, Dict[str, Any]]:
            adapter = _resolve_adapter(prov, providers_override)
            fam = adapter.capabilities.family if adapter.capabilities.family != "mock" else prov
            sys_prompt = constitutional_framing(fam, role="AHP Consistency Revision Evaluator")
            # Do NOT leak an anchoring target ratio formula (e.g. a_ij * a_jk = ...);
            # identify the inconsistent triad and ask for an independent transitive reassessment.
            prompt = f"""[AHP TARGETED CONSISTENCY REVISION — ROUND {revision_rounds}]
Goal: {clean_goal}
The aggregated pairwise comparison matrix has Consistency Ratio CR = {solved['cr']:.4f} (> 0.10 threshold).

### MOST INCONSISTENT TRIAD IDENTIFIED
Criteria Triad: {json.dumps(triad_labels, ensure_ascii=False)}

Your prior pairwise judgments across these three criteria are mutually intransitive.
Independently re-evaluate the relative importance of these 3 pairs from first principles
so your ordinal preference and relative magnitudes across {triad_pairs} are logically transitive:
- ({triad_labels[0]}) vs ({triad_labels[1]})
- ({triad_labels[1]}) vs ({triad_labels[2]})
- ({triad_labels[0]}) vs ({triad_labels[2]})

Set `direction` = "revision", `revision_target_triad` = {json.dumps(triad_labels, ensure_ascii=False)},
`evaluator_id` = "{prov}", `criteria` = {json.dumps(crit_list, ensure_ascii=False)},
and return ONLY strict JSON matching AHPPairwiseEvaluation.
"""
            res = _invoke_structured(
                prov,
                prompt=prompt,
                system_prompt=sys_prompt,
                schema=ahp_schema,
                profile=profile,
                redact_secrets=redact_secrets,
                allow_no_zdr=allow_no_zdr,
                extra_metadata={
                    "role": f"ahp_revision:{prov}",
                    "direction": "revision",
                    "revision_round": revision_rounds,
                    "worst_triad": triad_labels,
                    "criteria": list(crit_list),
                    "expert_id": prov,
                    "pairs": [list(pair) for pair in triad_pairs],
                },
                providers_override=providers_override,
                label=f"AHP revision r{revision_rounds} ({prov})",
            )
            return prov, res

        with concurrent.futures.ThreadPoolExecutor(max_workers=len(seat_list)) as pool:
            futs = [pool.submit(_revise_one, p) for p in seat_list]
            for fut in concurrent.futures.as_completed(futs):
                prov, rev_res = fut.result()
                expert_pairs[prov] = _merge_ahp_revision_pairs(expert_pairs[prov], rev_res.get("comparisons", []))

        agg_matrix, solved = _solve_current()
        revision_history.append({
            "round": revision_rounds,
            "cr": solved["cr"],
            "consistent": solved["consistent"],
            "worst_triad": solved["worst_triad"],
        })

    option_ranking: List[Dict[str, Any]] = []
    sensitivity: Optional[Dict[str, Any]] = None
    if raw_option_scores:
        averaged_opts: Dict[str, Dict[str, float]] = {}
        for opt, cmap in raw_option_scores.items():
            if all(c in cmap and cmap[c] for c in crit_list):
                averaged_opts[opt] = {c: sum(cmap[c]) / len(cmap[c]) for c in crit_list}
        if len(averaged_opts) >= 2:
            weights_for_sens = solved.get("weights_eigen_exact") or solved["weights_eigen"]
            sensitivity = ahp_sensitivity_check(
                weights_for_sens, averaged_opts, delta=sensitivity_delta
            )
            option_ranking = [
                {"option": opt, "score": sensitivity["baseline_scores"][opt]}
                for opt in sensitivity["baseline_ranking"]
            ]

    result = {
        "run_dir": str(rdir),
        "goal": clean_goal,
        "criteria": crit_list,
        "options": opt_list,
        "providers": seat_list,
        "revision_rounds": revision_rounds,
        "revision_history": revision_history,
        "aggregated_matrix": [[round(x, 6) for x in row] for row in agg_matrix],
        "criteria_result": solved,
        "option_ranking": option_ranking,
        "sensitivity": sensitivity,
        "elapsed_sec": round(time.monotonic() - t0, 3),
    }

    p_json = atomic_write_json(rdir / "ahp_result.json", result)
    md_lines = [
        f"# AHP Decision Analysis: {clean_goal}",
        "",
        f"- **CR:** `{solved['cr']:.4f}` (`{'CONSISTENT' if solved['consistent'] else 'INCONSISTENT'}`)",
        f"- **Revision Rounds Executed:** `{revision_rounds}`",
        "",
        "## Criterion Weights (Principal Eigenvector)",
        "",
        "| Criterion | Weight |",
        "| :--- | :---: |",
    ]
    for c, w in sorted(solved["weights_eigen"].items(), key=lambda kv: -kv[1]):
        md_lines.append(f"| {c} | {w * 100:.2f}% |")
    if option_ranking:
        md_lines.extend(["", "## Option Ranking (0..10 scale, higher is better)", ""])
        for idx, o in enumerate(option_ranking, 1):
            md_lines.append(f"{idx}. **{o['option']}** — `{o['score']:.4f}`")
    p_md = atomic_write_text(rdir / "ahp_report.md", "\n".join(md_lines) + "\n")
    p_html = write_report_html(
        rdir / "report.html",
        method="ahp",
        title=f"AHP Analysis: {clean_goal}",
        data=result,
        subtitle=f"CR = {solved['cr']:.4f} | Revisions = {revision_rounds}",
    )

    result["artifacts"] = {"result_json": str(p_json), "report_md": str(p_md), "report_html": str(p_html)}
    ckpt.update_meta({"status": "completed", "cr": solved["cr"], "consistent": solved["consistent"], "artifacts": result["artifacts"]})
    return result


# ============================================================================
# 2. IDEA PROTOCOL RUNNER (Strict unit/round_number/expert_id verification)
# ============================================================================

def _validate_idea_submission(
    res: Mapping[str, Any],
    *,
    expected_expert: str,
    expected_round: int,
    expected_unit: str,
) -> None:
    got_round = int(res.get("round_number", -1))
    if got_round != expected_round:
        raise HarnessError(
            f"IDEA submission from '{expected_expert}' returned round_number={got_round}, expected {expected_round}."
        )
    got_unit = normalize_idea_unit(res.get("unit"))
    exp_unit = normalize_idea_unit(expected_unit)
    if not got_unit or got_unit != exp_unit:
        raise HarnessError(
            f"IDEA submission from '{expected_expert}' returned unit={res.get('unit')!r}, expected {expected_unit!r}."
        )
    got_expert = str(res.get("expert_id", "")).strip()
    if canonical_provider_name(got_expert) != canonical_provider_name(expected_expert) and got_expert != expected_expert:
        raise HarnessError(
            f"IDEA submission expert_id mismatch: got {got_expert!r}, expected {expected_expert!r}."
        )


def run_idea(
    *,
    question: str,
    unit: str = "units",
    target_ci_pct: float = 80.0,
    min_clamp: Optional[float] = None,
    max_clamp: Optional[float] = None,
    evidence_sources: Sequence[Any] = (),
    evidence_text: Optional[str] = None,
    providers: Optional[Sequence[str]] = None,
    seed: Optional[int] = None,
    profile: str = "standard",
    run_dir: Optional[Path | str] = None,
    redact_secrets: bool = False,
    allow_no_zdr: bool = False,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
) -> Dict[str, Any]:
    """Runs Hemming (2018) IDEA Protocol: Investigate -> anonymized Discuss -> Estimate -> Aggregate."""
    t0 = time.monotonic()
    clean_q, _ = sanitize_text(str(question).strip(), redact=redact_secrets, source="idea question")
    raw_unit = str(unit).strip() or "units"
    clean_unit, _ = sanitize_text(raw_unit, redact=redact_secrets, source="idea unit")
    seat_list = _assert_unique_normalized_providers(
        list(providers) if providers else _default_quad_providers(profile),
        method_name="IDEA",
        profile=profile,
    )
    _prevalidate_seats(seat_list, profile, providers_override)
    rdir = make_run_dir("idea", run_dir=run_dir, slug=clean_q[:24])
    ckpt = RunCheckpoint(rdir)
    ev_md, ev_sha = _build_optional_evidence(
        f"IDEA Evidence: {clean_q}",
        evidence_sources,
        evidence_text,
        clean_q,
        redact_secrets,
        rdir / "evidence_bundle.md",
    )
    idea_schema = load_builtin_schema("idea_schema.json")[1]
    ckpt.init_meta(
        method="idea",
        config={"question": clean_q, "unit": clean_unit, "target_ci_pct": target_ci_pct, "providers": seat_list, "profile": profile},
        extra={"evidence_sha256": ev_sha},
    )

    def _investigate(prov: str) -> Dict[str, Any]:
        adapter = _resolve_adapter(prov, providers_override)
        fam = adapter.capabilities.family if adapter.capabilities.family != "mock" else prov
        sys_prompt = constitutional_framing(fam, role="IDEA Quantitative Forecaster (Round 1 Investigate)")
        prompt = f"""[IDEA PROTOCOL — ROUND 1: INVESTIGATE]
Question: {clean_q}
Unit: {clean_unit}

### EVIDENCE
{fenced(ev_md, "markdown")}

Provide an independent 4-point estimate (low <= best <= high, confidence in 1..99.9%).
First justify `low` (counter-anchoring), then `high` (counter-overconfidence), then `best`.
Set `expert_id` = "{prov}", `round_number` = 1, `unit` = "{clean_unit}".
Return ONLY strict JSON matching IDEAFourPointEstimate.
"""
        res = _invoke_structured(
            prov,
            prompt=prompt,
            system_prompt=sys_prompt,
            schema=idea_schema,
            profile=profile,
            redact_secrets=redact_secrets,
            allow_no_zdr=allow_no_zdr,
            extra_metadata={
                "role": f"idea_r1:{prov}",
                "round": 1,
                "round_number": 1,
                "unit": clean_unit,
                "expert_id": prov,
                "provider": prov,
            },
            providers_override=providers_override,
            label=f"IDEA Round 1 ({prov})",
        )
        _validate_idea_submission(res, expected_expert=prov, expected_round=1, expected_unit=clean_unit)
        return res

    r1_by_prov: Dict[str, Dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(seat_list)) as pool:
        futs = {pool.submit(_investigate, p): p for p in seat_list}
        for fut in concurrent.futures.as_completed(futs):
            p = futs[fut]
            r1_by_prov[p] = fut.result()

    r1_list = [r1_by_prov[p] for p in seat_list]
    r1_agg = idea_aggregate(
        r1_list, target_ci_pct=target_ci_pct, min_clamp=min_clamp, max_clamp=max_clamp, expected_unit=clean_unit
    )

    blind_map = delphi_blind_shuffle(seat_list, seed=seed, label_prefix="Forecaster")
    ckpt.save_blind_map(blind_map)
    discuss_lines: List[str] = [
        f"Round 1 Group Summary ({target_ci_pct:.0f}% Standardized CI):",
        f"- Aggregated Best Median: {r1_agg['agg_best_median']} {clean_unit} (IQR: {r1_agg['best_iqr']})",
        f"- Aggregated {target_ci_pct:.0f}% CI: [{r1_agg['agg_low_mean']}, {r1_agg['agg_high_mean']}] {clean_unit}",
        "",
        "Anonymized Peer Rationales (Extreme Bounds & Key Assumptions):",
    ]
    for blabel, prov in sorted(blind_map.items()):
        e = r1_by_prov[prov]
        r_lo = scrub_speaker_mentions(str(e.get("rationale_low", "")))
        r_hi = scrub_speaker_mentions(str(e.get("rationale_high", "")))
        r_be = scrub_speaker_mentions(str(e.get("rationale_best", "")))
        discuss_lines.append(
            f"- **{blabel}**: [{e['low']}, {e['best']}, {e['high']}] ({e['confidence']}% conf) | "
            f"Low: {r_lo} | High: {r_hi} | Best: {r_be}"
        )
    discuss_md = "\n".join(discuss_lines)

    def _reestimate(prov: str) -> Dict[str, Any]:
        adapter = _resolve_adapter(prov, providers_override)
        fam = adapter.capabilities.family if adapter.capabilities.family != "mock" else prov
        sys_prompt = constitutional_framing(fam, role="IDEA Quantitative Forecaster (Round 2 Estimate)")
        own = r1_by_prov[prov]
        prompt = f"""[IDEA PROTOCOL — ROUND 2: INDEPENDENT RE-ESTIMATE]
Question: {clean_q}
Unit: {clean_unit}

### YOUR ROUND 1 ESTIMATE
{fenced(json.dumps(own, ensure_ascii=False, indent=2), "json")}

### ANONYMIZED ROUND 1 DISCUSS FEEDBACK (NO CONSENSUS REQUIRED)
{fenced(discuss_md, "markdown")}

Update your 4-point estimate ONLY if peer arguments or overlooked tail risks genuinely warrant a shift.
If you shift any bound or best estimate, document the exact reason in `stance_shift_reason`.
Set `expert_id` = "{prov}", `round_number` = 2, `unit` = "{clean_unit}".
Return ONLY strict JSON matching IDEAFourPointEstimate.
"""
        res = _invoke_structured(
            prov,
            prompt=prompt,
            system_prompt=sys_prompt,
            schema=idea_schema,
            profile=profile,
            redact_secrets=redact_secrets,
            allow_no_zdr=allow_no_zdr,
            extra_metadata={
                "role": f"idea_r2:{prov}",
                "round": 2,
                "round_number": 2,
                "unit": clean_unit,
                "expert_id": prov,
                "provider": prov,
            },
            providers_override=providers_override,
            label=f"IDEA Round 2 ({prov})",
        )
        _validate_idea_submission(res, expected_expert=prov, expected_round=2, expected_unit=clean_unit)
        return res

    r2_by_prov: Dict[str, Dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(seat_list)) as pool:
        futs = {pool.submit(_reestimate, p): p for p in seat_list}
        for fut in concurrent.futures.as_completed(futs):
            p = futs[fut]
            r2_by_prov[p] = fut.result()

    r2_list = [r2_by_prov[p] for p in seat_list]
    shift = round_shift_delta(
        r1_list, r2_list, target_ci_pct=target_ci_pct, min_clamp=min_clamp, max_clamp=max_clamp, expected_unit=clean_unit
    )
    r2_agg = shift["round2"]

    result = {
        "run_dir": str(rdir),
        "question": clean_q,
        "unit": clean_unit,
        "providers": seat_list,
        "blind_map": blind_map,
        "round1_estimates": r1_list,
        "round2_estimates": r2_list,
        "round1_aggregate": r1_agg,
        "round2_aggregate": r2_agg,
        "round_shift": shift,
        "elapsed_sec": round(time.monotonic() - t0, 3),
    }

    p_json = atomic_write_json(rdir / "idea_result.json", result)
    p_md = atomic_write_text(
        rdir / "idea_report.md",
        f"# IDEA Protocol Forecast: {clean_q}\n\n"
        f"- **Final Median ({clean_unit}):** `{r2_agg['agg_best_median']}`\n"
        f"- **Final Trimmed Mean ({clean_unit}):** `{r2_agg['agg_best_trimmed_mean']}`\n"
        f"- **Final {target_ci_pct:.0f}% Standardized CI:** `[{r2_agg['agg_low_mean']}, {r2_agg['agg_high_mean']}]`\n"
        f"- **Final IQR:** `{r2_agg['best_iqr']}` (delta vs R1: `{shift['iqr_delta']}`)\n",
    )
    p_html = write_report_html(
        rdir / "report.html",
        method="idea",
        title=f"IDEA Forecast: {clean_q}",
        data=result,
        subtitle=f"{target_ci_pct:.0f}% CI: [{r2_agg['agg_low_mean']}, {r2_agg['agg_high_mean']}] {clean_unit}",
    )
    result["artifacts"] = {"result_json": str(p_json), "report_md": str(p_md), "report_html": str(p_html)}
    ckpt.update_meta({"status": "completed", "artifacts": result["artifacts"]})
    return result


# ============================================================================
# 3. NGT RUNNER (Unique Providers + Canonical IDs C1..Ck + Strict Ballot Check)
# ============================================================================

def _parse_strict_ballot(
    voter_id: str,
    raw_ballot: Sequence[str],
    id_to_idea: Mapping[str, str],
    unique_ideas: Sequence[str],
) -> List[str]:
    """Resolves canonical IDs (`C1`, `C2`, ...) or exact labels; FAILS LOUDLY on unknown or duplicate votes."""
    if not raw_ballot:
        raise HarnessError(f"NGT voter '{voter_id}' submitted an empty ranked_ballot.")
    exact_label = {c: c for c in unique_ideas}
    lower_label = {c.strip().lower(): c for c in unique_ideas}
    upper_id = {cid.upper(): idea for cid, idea in id_to_idea.items()}

    resolved: List[str] = []
    seen: set[str] = set()
    for raw in raw_ballot:
        token = str(raw).strip()
        matched = upper_id.get(token.upper()) or exact_label.get(token) or lower_label.get(token.lower())
        if matched is None:
            raise HarnessError(
                f"NGT voter '{voter_id}' voted for unknown candidate {raw!r}. "
                f"Valid IDs: {list(id_to_idea.keys())}"
            )
        if matched in seen:
            raise HarnessError(
                f"NGT voter '{voter_id}' submitted duplicate candidate {raw!r} (maps to {matched!r})."
            )
        seen.add(matched)
        resolved.append(matched)
    return resolved


def run_ngt(
    *,
    topic: str,
    evidence_sources: Sequence[Any] = (),
    evidence_text: Optional[str] = None,
    providers: Optional[Sequence[str]] = None,
    seed: Optional[int] = None,
    profile: str = "standard",
    run_dir: Optional[Path | str] = None,
    redact_secrets: bool = False,
    allow_no_zdr: bool = False,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
) -> Dict[str, Any]:
    """Runs Nominal Group Technique: silent ideation -> dedup -> canonical-ID shuffled ballots -> Borda/Condorcet/W."""
    t0 = time.monotonic()
    clean_topic, _ = sanitize_text(str(topic).strip(), redact=redact_secrets, source="ngt topic")
    seat_list = _assert_unique_normalized_providers(
        list(providers) if providers else _default_quad_providers(profile),
        method_name="NGT",
        profile=profile,
    )
    _prevalidate_seats(seat_list, profile, providers_override)
    rdir = make_run_dir("ngt", run_dir=run_dir, slug=clean_topic[:24])
    ckpt = RunCheckpoint(rdir)
    ev_md, ev_sha = _build_optional_evidence(
        f"NGT Evidence: {clean_topic}",
        evidence_sources,
        evidence_text,
        clean_topic,
        redact_secrets,
        rdir / "evidence_bundle.md",
    )
    ngt_schema = load_builtin_schema("ngt_schema.json")[1]
    ckpt.init_meta(
        method="ngt",
        config={"topic": clean_topic, "providers": seat_list, "seed": seed, "profile": profile},
        extra={"evidence_sha256": ev_sha},
    )

    def _ideate(prov: str) -> Dict[str, Any]:
        adapter = _resolve_adapter(prov, providers_override)
        fam = adapter.capabilities.family if adapter.capabilities.family != "mock" else prov
        sys_prompt = constitutional_framing(fam, role="NGT Silent Ideation Participant")
        prompt = f"""[NGT PHASE 1 — SILENT INDEPENDENT IDEATION]
Topic: {clean_topic}

### EVIDENCE
{fenced(ev_md, "markdown")}

Independently propose 3-5 concrete, distinct candidate ideas/options in `ideas` (do NOT rank yet).
Set `participant_id` = "{prov}", `phase` = "ideation".
Return ONLY strict JSON matching NGTSubmission.
"""
        return _invoke_structured(
            prov,
            prompt=prompt,
            system_prompt=sys_prompt,
            schema=ngt_schema,
            profile=profile,
            redact_secrets=redact_secrets,
            allow_no_zdr=allow_no_zdr,
            extra_metadata={
                "role": f"ngt_ideation:{prov}",
                "phase": "ideation",
                "participant_id": prov,
                "provider": prov,
            },
            providers_override=providers_override,
            label=f"NGT Ideation ({prov})",
        )

    ideation_res: Dict[str, Dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(seat_list)) as pool:
        futs = {pool.submit(_ideate, p): p for p in seat_list}
        for fut in concurrent.futures.as_completed(futs):
            p = futs[fut]
            ideation_res[p] = fut.result()

    raw_ideas: List[Any] = []
    for p in seat_list:
        for idea in ideation_res[p].get("ideas", []) or []:
            raw_ideas.append(idea)
    dedup = ngt_dedup_ideas(raw_ideas)
    unique_ideas: List[str] = dedup["unique_ideas"]
    if len(unique_ideas) < 2:
        raise HarnessError(f"NGT requires at least 2 unique candidate ideas after dedup, got {unique_ideas}")

    # Assign canonical candidate IDs (C1, C2, ...) and shuffle candidate IDs per voter
    candidate_ids = [f"C{i + 1}" for i in range(len(unique_ideas))]
    id_to_idea: Dict[str, str] = dict(zip(candidate_ids, unique_ideas))
    shuffled_id_orders: Dict[str, List[str]] = {
        p: ngt_shuffle_candidates(candidate_ids, voter_id=p, seed=seed) for p in seat_list
    }
    shuffled_orders: Dict[str, List[str]] = {
        p: [id_to_idea[cid] for cid in cids] for p, cids in shuffled_id_orders.items()
    }

    def _vote(prov: str) -> Dict[str, Any]:
        adapter = _resolve_adapter(prov, providers_override)
        fam = adapter.capabilities.family if adapter.capabilities.family != "mock" else prov
        sys_prompt = constitutional_framing(fam, role="NGT Independent Ballot Voter")
        cands_md = "\n".join(f"- **{cid}**: {id_to_idea[cid]}" for cid in shuffled_id_orders[prov])
        prompt = f"""[NGT PHASE 3 — INDEPENDENT RANKED BALLOT]
Topic: {clean_topic}

### DEDUPLICATED CANDIDATES (INDIVIDUALLY SHUFFLED ORDER)
{cands_md}

Rank the candidates from best (rank 1) to worst in `ranked_ballot` using the EXACT canonical IDs (`C1`, `C2`, ...) above.
Do NOT invent new candidates or repeat any ID.
Set `participant_id` = "{prov}", `phase` = "ballot".
Return ONLY strict JSON matching NGTSubmission.
"""
        return _invoke_structured(
            prov,
            prompt=prompt,
            system_prompt=sys_prompt,
            schema=ngt_schema,
            profile=profile,
            redact_secrets=redact_secrets,
            allow_no_zdr=allow_no_zdr,
            extra_metadata={
                "role": f"ngt_ballot:{prov}",
                "phase": "ballot",
                "participant_id": prov,
                "provider": prov,
                "candidates": list(shuffled_id_orders[prov]),
                "candidate_map": dict(id_to_idea),
            },
            providers_override=providers_override,
            label=f"NGT Ballot ({prov})",
        )

    ballot_res: Dict[str, Dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(seat_list)) as pool:
        futs = {pool.submit(_vote, p): p for p in seat_list}
        for fut in concurrent.futures.as_completed(futs):
            p = futs[fut]
            ballot_res[p] = fut.result()

    ballots = [
        _parse_strict_ballot(p, ballot_res[p].get("ranked_ballot", []), id_to_idea, unique_ideas)
        for p in seat_list
    ]

    agg = ngt_aggregate_rankings(unique_ideas, ballots)

    result = {
        "run_dir": str(rdir),
        "topic": clean_topic,
        "providers": seat_list,
        "candidate_map": id_to_idea,
        "dedup": dedup,
        "shuffled_orders": shuffled_orders,
        "shuffled_id_orders": shuffled_id_orders,
        "ballots": {p: b for p, b in zip(seat_list, ballots)},
        "aggregation": agg,
        "elapsed_sec": round(time.monotonic() - t0, 3),
    }

    p_json = atomic_write_json(rdir / "ngt_result.json", result)
    md_lines = [
        f"# NGT Prioritization Result: {clean_topic}",
        "",
        f"- **Condorcet Winner:** `{agg['condorcet_winner']}`",
        f"- **Kendall's W Concordance:** `{agg['kendall_w']}`",
        "",
        "## Final Ranking (Borda Count)",
        "",
    ]
    for rank, cand in enumerate(agg["ranking"], 1):
        md_lines.append(f"{rank}. **{cand}** (Borda: `{agg['borda_scores'][cand]}`)")
    if dedup.get("merged_duplicates"):
        md_lines.extend(["", "## Merged Duplicates", ""])
        for dup in dedup["merged_duplicates"]:
            md_lines.append(
                f"- `{dup['dropped']}` -> **{dup['kept']}** (similarity: `{dup['similarity']}`)"
            )
    p_md = atomic_write_text(rdir / "ngt_report.md", "\n".join(md_lines) + "\n")
    p_html = write_report_html(
        rdir / "report.html",
        method="ngt",
        title=f"NGT Ranking: {clean_topic}",
        data=result,
        subtitle=f"Condorcet: {agg['condorcet_winner'] or 'None'} | Kendall's W = {agg['kendall_w']}",
    )
    result["artifacts"] = {"result_json": str(p_json), "report_md": str(p_md), "report_html": str(p_html)}
    ckpt.update_meta({"status": "completed", "artifacts": result["artifacts"]})
    return result


# ============================================================================
# 4. PRE-MORTEM RUNNER (Sanitize inline text BEFORE hash-safe slug/title)
# ============================================================================

_PREMORTEM_LENSES: Tuple[Tuple[str, str], ...] = (
    ("ux_operator_burnout", "Operator burnout, cognitive overload, adoption abandonment, and hidden maintenance fatigue"),
    ("architecture_execution", "Technical breakdown, integration fragility, cost explosion, and edge-case failure"),
    ("contrarian_uncomfortable_truth", "Unspoken taboo assumptions, sacred cows, incentive mismatches, and wishful thinking"),
    ("ecosystem_longterm_drift", "Ecosystem drift, dependency obsolescence, security boundary erosion, and organizational shift"),
)


def run_premortem(
    *,
    target_path: Optional[Path | str] = None,
    plan_text: Optional[str] = None,
    horizon: str = "1 year later",
    providers: Optional[Sequence[str]] = None,
    history_dir: Optional[Path | str] = None,
    profile: str = "standard",
    run_dir: Optional[Path | str] = None,
    redact_secrets: bool = False,
    allow_no_zdr: bool = False,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
    strict_mock_only: bool = False,
) -> Dict[str, Any]:
    """Runs Klein Pre-mortem parallel failure obituaries + WYSIATI + 6-bias breaker + history/ diff."""
    t0 = time.monotonic()
    sources = [Path(target_path)] if target_path else []
    if not sources and not plan_text:
        raise HarnessError("Pre-mortem requires either `target_path` or `plan_text`.")

    # Sanitize inline plan text and horizon BEFORE deriving slug/title or creating files!
    clean_horizon, _ = sanitize_text(str(horizon).strip(), redact=redact_secrets, source="premortem horizon")
    clean_plan_text: Optional[str] = None
    if plan_text is not None:
        clean_plan_text, _ = sanitize_text(str(plan_text), redact=redact_secrets, source="premortem inline plan")

    target_type = "file" if target_path else "inline"
    if target_path:
        display_name = Path(target_path).name
        slug = Path(target_path).stem
    else:
        slug = _safe_inline_slug("inline_plan", clean_plan_text or "plan")
        display_name = slug

    seat_list = _assert_unique_normalized_providers(
        list(providers) if providers else _default_quad_providers(profile),
        method_name="Pre-mortem",
        profile=profile,
    )
    _prevalidate_seats(seat_list, profile, providers_override, strict_mock_only=strict_mock_only)
    rdir = make_run_dir("premortem", run_dir=run_dir, slug=slug)
    ckpt = RunCheckpoint(rdir)
    ev_md, ev_sha = _build_optional_evidence(
        f"Pre-mortem Target: {display_name}",
        sources,
        clean_plan_text,
        display_name,
        redact_secrets,
        rdir / "evidence_bundle.md",
    )
    pm_schema = load_builtin_schema("premortem_schema.json")[1]
    ckpt.init_meta(
        method="premortem",
        config={
            "target_type": target_type,
            "target": str(target_path) if target_path else display_name,
            "horizon": clean_horizon,
            "providers": seat_list,
            "profile": profile,
        },
        extra={"evidence_sha256": ev_sha},
    )

    assignments = [
        (prov, _PREMORTEM_LENSES[idx % len(_PREMORTEM_LENSES)][0], _PREMORTEM_LENSES[idx % len(_PREMORTEM_LENSES)][1])
        for idx, prov in enumerate(seat_list)
    ]

    def _write_obituary(prov: str, lens_name: str, lens_desc: str) -> Tuple[str, Dict[str, Any]]:
        adapter = _resolve_adapter(prov, providers_override, profile=profile, strict_mock_only=strict_mock_only)
        fam = adapter.capabilities.family if adapter.capabilities.family != "mock" else prov
        sys_prompt = constitutional_framing(fam, role=f"Pre-mortem Failure Historian ({lens_name})")
        prompt = f"""[PRE-MORTEM PROSPECTIVE HINDSIGHT — {clean_horizon.upper()}]
Assume it is now **{clean_horizon}** and this plan/system has **FAILED CATASTROPHICALLY**.
Lens: `{lens_name}` — {lens_desc}

### TARGET PLAN / EVIDENCE
{fenced(ev_md, "markdown")}

### INSTRUCTIONS
1. Write a vivid `obituary_headline` and concrete `failure_causes` with `mechanism`, `early_warning_signal`, `preventive_action`, `severity_estimate` (1..10), and `confidence_level` (`grounded_in_evidence` | `needs_verification` | `assumption`).
2. Complete `evidence_checked`, `limitations`, `wysiati` (what perspectives/facts are missing from the room), and ALL 6 checks of `bias_circuit_breaker`.
3. Set `lens_name` = "{lens_name}", `time_horizon` = "{clean_horizon}".
4. Return ONLY strict JSON matching PremortemObituary.
"""
        res = _invoke_structured(
            prov,
            prompt=prompt,
            system_prompt=sys_prompt,
            schema=pm_schema,
            profile=profile,
            redact_secrets=redact_secrets,
            allow_no_zdr=allow_no_zdr,
            extra_metadata={"role": f"premortem:{lens_name}", "lens": lens_name, "provider": prov},
            providers_override=providers_override,
            label=f"Pre-mortem ({prov}/{lens_name})",
            strict_mock_only=strict_mock_only,
        )
        return f"{prov}:{lens_name}", res

    obituaries: Dict[str, Dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(assignments)) as pool:
        futs = {pool.submit(_write_obituary, p, ln, ld): (p, ln) for p, ln, ld in assignments}
        for fut in concurrent.futures.as_completed(futs):
            key, res = fut.result()
            obituaries[key] = res

    failure_modes: List[Dict[str, Any]] = []
    wysiati_list: List[str] = []
    bias_summary: List[Dict[str, str]] = []
    seq = 1
    for key in sorted(obituaries.keys()):
        ob = obituaries[key]
        if ob.get("wysiati"):
            wysiati_list.append(f"[{ob.get('lens_name', key)}] {ob['wysiati']}")
        for bk, bv in (ob.get("bias_circuit_breaker") or {}).items():
            bias_summary.append({"lens": ob.get("lens_name", key), "bias": bk, "check_result": str(bv)})
        for fc in ob.get("failure_causes", []):
            failure_modes.append({
                "id": f"FM-{seq:02d}",
                "source_id": fc.get("id") or f"PM-{seq:02d}",
                "lens": ob.get("lens_name", key),
                "failure_mode": fc.get("cause", ""),
                "cause": fc.get("cause", ""),
                "mechanism": fc.get("mechanism", ""),
                "early_warning_signal": fc.get("early_warning_signal", ""),
                "preventive_action": fc.get("preventive_action", ""),
                "severity_estimate": int(fc.get("severity_estimate", 5)),
                "confidence_level": fc.get("confidence_level", "needs_verification"),
            })
            seq += 1

    failure_modes.sort(key=lambda x: (-int(x.get("severity_estimate", 0)), str(x.get("id", ""))))
    # Re-number canonical FM-01..FM-NN cleanly after sorting
    for idx, fm in enumerate(failure_modes, 1):
        fm["id"] = f"FM-{idx:02d}"

    hroot = Path(history_dir).expanduser().resolve() if history_dir else ckpt.history_dir
    prev_snapshot = ckpt.load_latest_snapshot(history_root=hroot, offset=0)
    curr_snapshot = {
        "target_type": target_type,
        "target": display_name,
        "horizon": clean_horizon,
        "failure_modes": failure_modes,
        "wysiati": wysiati_list,
        "metrics": {
            "total_findings": len(failure_modes),
            "high_severity_count": sum(1 for f in failure_modes if int(f.get("severity_estimate", 0)) >= 8),
        },
    }
    snap_path = ckpt.save_snapshot(curr_snapshot, label="premortem", history_root=hroot)
    snap_diff = diff_snapshots(prev_snapshot, curr_snapshot, key_field="cause")

    result = {
        "run_dir": str(rdir),
        "target_type": target_type,
        "target": str(target_path) if target_path else display_name,
        "display_name": display_name,
        "evidence_sha256": ev_sha,
        "horizon": clean_horizon,
        "providers": seat_list,
        "obituaries": obituaries,
        "failure_modes": failure_modes,
        "wysiati": wysiati_list,
        "bias_checks": bias_summary,
        "snapshot_path": str(snap_path),
        "snapshot_diff": snap_diff,
        "elapsed_sec": round(time.monotonic() - t0, 3),
    }

    p_json = atomic_write_json(rdir / "premortem_result.json", result)
    md_lines = [
        f"# Pre-mortem Failure Analysis ({clean_horizon})",
        "",
        f"- **Target:** `{display_name}` (`{target_type}`)",
        f"- **Total Failure Causes Discovered:** `{len(failure_modes)}`",
        f"- **Longitudinal Snapshot:** `{snap_path.name}` ({'; '.join(snap_diff['summary'])})",
        "",
        "## Failure Obituaries & Preventive Controls",
        "",
    ]
    for fm in failure_modes:
        md_lines.append(
            f"- **[{fm['id']}]** (S≈{fm['severity_estimate']}, `{fm['confidence_level']}`): "
            f"{fm['cause']} — *Mechanism:* {fm['mechanism']} | *Early Warning:* {fm['early_warning_signal']} | "
            f"*Prevention:* {fm['preventive_action']}"
        )
    p_md = atomic_write_text(rdir / "premortem_report.md", "\n".join(md_lines) + "\n")
    p_html = write_report_html(
        rdir / "report.html",
        method="premortem",
        title=f"Pre-mortem: {display_name}",
        data=result,
        subtitle=f"Horizon: {clean_horizon} | Findings: {len(failure_modes)}",
    )
    result["artifacts"] = {
        "result_json": str(p_json),
        "report_md": str(p_md),
        "report_html": str(p_html),
        "evidence_bundle": str(rdir / "evidence_bundle.md"),
        "snapshot": str(snap_path),
    }
    ckpt.update_meta({"status": "completed", "artifacts": result["artifacts"]})
    return result


# ============================================================================
# 5. FMEA RUNNER (Unanchored Seeds + Canonical FM-01.. IDs + Strict ID Check)
# ============================================================================

def _canonicalize_fmea_seeds(
    seeds: Sequence[Mapping[str, Any]],
    *,
    seed: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Deduplicates failure modes by `(normalized_failure_mode, normalized_mechanism)` so distinct
    mechanisms for the same failure title are BOTH preserved, strips severity anchoring hints,
    and deterministically shuffles order BEFORE assigning canonical `FM-01..` IDs.
    """
    deduped: List[Dict[str, str]] = []
    seen_keys: set[Tuple[str, str]] = set()
    for raw in seeds:
        fm_name = str(raw.get("failure_mode") or raw.get("cause") or "").strip()
        if not fm_name:
            continue
        mech = str(raw.get("mechanism") or "").strip()
        # Use soda_normalize_label to preserve SI unit case (MW != mW), decimals, and comparison operators!
        dedup_key = (soda_normalize_label(fm_name) or fm_name.lower(), soda_normalize_label(mech) if mech else "")
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        # Deliberately omit `severity_estimate` / `S` / `rpn` to prevent evaluator anchoring!
        deduped.append({
            "failure_mode": fm_name,
            "cause": str(raw.get("cause") or fm_name),
            "mechanism": mech,
            "early_warning_signal": str(raw.get("early_warning_signal") or ""),
            "preventive_action": str(raw.get("preventive_action") or ""),
        })

    if len(deduped) > 1:
        # Sort by content hash first so input order (e.g. descending severity) never leaks into RNG!
        ordered = sorted(
            deduped,
            key=lambda d: hashlib.sha256(
                f"{soda_normalize_label(d['failure_mode'])}\x00{soda_normalize_label(d['mechanism'])}".encode("utf-8")
            ).hexdigest(),
        )
        rng_seed: Any = (
            seed
            if seed is not None
            else hash_canonical_json(
                [[soda_normalize_label(d["failure_mode"]), soda_normalize_label(d["mechanism"])] for d in ordered]
            )
        )
        rng = random.Random(rng_seed)
        rng.shuffle(ordered)
    else:
        ordered = deduped

    canonical: List[Dict[str, Any]] = []
    for seq, item in enumerate(ordered, 1):
        canonical.append({
            "id": f"FM-{seq:02d}",
            **item,
        })
    return canonical


def _validate_fmea_evaluator_ids(
    prov: str,
    rows: Sequence[Mapping[str, Any]],
    expected_ids: Optional[Sequence[str]],
    canonical_by_id: Optional[Mapping[str, str]] = None,
) -> None:
    seen: set[str] = set()
    for r in rows:
        fid = str(r.get("id", "")).strip()
        if not fid:
            raise HarnessError(f"FMEA evaluator '{prov}' returned an empty failure mode ID.")
        if fid in seen:
            raise HarnessError(f"FMEA evaluator '{prov}' returned duplicate failure mode ID {fid!r}.")
        seen.add(fid)
        if canonical_by_id and fid in canonical_by_id:
            submitted_name = str(r.get("failure_mode") or "").strip()
            swapped_id = fmea_matches_other_canonical(fid, submitted_name, canonical_by_id)
            if swapped_id is not None:
                raise HarnessError(
                    f"FMEA evaluator '{prov}' swapped failure_mode description for {fid}: "
                    f"submitted {submitted_name!r} matches canonical ID {swapped_id!r} "
                    f"({canonical_by_id[swapped_id]!r}) instead of {fid!r} ({canonical_by_id[fid]!r})."
                )
            if not fmea_names_compatible(canonical_by_id[fid], submitted_name):
                raise HarnessError(
                    f"FMEA evaluator '{prov}' returned incompatible failure_mode description for {fid}: "
                    f"got {submitted_name!r}, expected compatible with canonical {canonical_by_id[fid]!r}."
                )
    if expected_ids:
        exp_set = set(expected_ids)
        missing = sorted(exp_set - seen)
        unexpected = sorted(seen - exp_set)
        if missing or unexpected:
            raise HarnessError(
                f"FMEA evaluator '{prov}' violated canonical failure-mode IDs "
                f"(missing={missing}, unexpected={unexpected}, expected={list(expected_ids)})."
            )


def run_fmea(
    *,
    target_path: Optional[Path | str] = None,
    plan_text: Optional[str] = None,
    seed_failure_modes: Optional[Sequence[Mapping[str, Any]]] = None,
    premortem_run_dir: Optional[Path | str] = None,
    severity_policy: str = "max",
    providers: Optional[Sequence[str]] = None,
    profile: str = "standard",
    run_dir: Optional[Path | str] = None,
    redact_secrets: bool = False,
    allow_no_zdr: bool = False,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
    strict_mock_only: bool = False,
    gate_note: Optional[str] = None,
    seed: Optional[int] = None,
) -> Dict[str, Any]:
    """Runs multi-family independent S/O/D scoring -> official AIAG-VDA 2019 Action Priority."""
    t0 = time.monotonic()
    raw_seeds = list(seed_failure_modes or [])
    if premortem_run_dir:
        pm_file = Path(premortem_run_dir).expanduser().resolve() / "premortem_result.json"
        if not pm_file.is_file():
            raise HarnessError(f"premortem_result.json not found in {premortem_run_dir}")
        pm_data = json.loads(pm_file.read_text(encoding="utf-8"))
        raw_seeds.extend(pm_data.get("failure_modes", []))

    sources = [Path(target_path)] if target_path else []
    if not sources and not plan_text and not raw_seeds:
        raise HarnessError("FMEA requires `target_path`, `plan_text`, `seed_failure_modes`, or `premortem_run_dir`.")

    clean_plan: Optional[str] = None
    if plan_text is not None:
        clean_plan, _ = sanitize_text(str(plan_text), redact=redact_secrets, source="fmea inline plan")
    clean_gate_note: Optional[str] = None
    if gate_note:
        clean_gate_note, _ = sanitize_text(str(gate_note), redact=redact_secrets, source="fmea gate note")

    display_name = Path(target_path).name if target_path else _safe_inline_slug("fmea_plan", clean_plan or "fmea_system")
    slug = Path(target_path).stem if target_path else display_name

    seat_list = _assert_unique_normalized_providers(
        list(providers) if providers else _default_quant_providers(profile),
        method_name="FMEA",
        profile=profile,
    )
    _prevalidate_seats(seat_list, profile, providers_override, strict_mock_only=strict_mock_only)
    rdir = make_run_dir("fmea", run_dir=run_dir, slug=slug)
    ckpt = RunCheckpoint(rdir)
    ev_md, ev_sha = _build_optional_evidence(
        f"FMEA Target: {display_name}",
        sources,
        clean_plan,
        display_name,
        redact_secrets,
        rdir / "evidence_bundle.md",
    )
    fmea_schema = load_builtin_schema("fmea_schema.json")[1]

    # Standalone FMEA without --premortem-run or seed_failure_modes: run Stage 0 failure-mode
    # identification pass first to establish canonical FM-01.. IDs BEFORE parallel S/O/D scoring!
    stage0_discovery: Optional[Dict[str, Any]] = None
    if not raw_seeds:
        disc_prov = seat_list[0]
        disc_adapter = _resolve_adapter(disc_prov, providers_override, profile=profile, strict_mock_only=strict_mock_only)
        disc_fam = disc_adapter.capabilities.family if disc_adapter.capabilities.family != "mock" else disc_prov
        pm_schema = load_builtin_schema("premortem_schema.json")[1]
        disc_prompt = f"""[FMEA STAGE 0 — CANONICAL FAILURE MODE IDENTIFICATION]
System/Plan: {display_name}

### EVIDENCE
{fenced(ev_md, "markdown")}

Identify 3-6 distinct, concrete technical/operational failure modes for downstream independent FMEA S/O/D scoring.
List each failure mode as a `failure_causes` entry with concrete `cause`, `mechanism`, `early_warning_signal`, and `preventive_action`.
Set `lens_name` = "fmea_stage0_discovery", `time_horizon` = "operational lifecycle".
Return ONLY strict JSON matching PremortemObituary.
"""
        stage0_discovery = _invoke_structured(
            disc_prov,
            prompt=disc_prompt,
            system_prompt=constitutional_framing(disc_fam, role="FMEA Stage 0 Failure-Mode Identifier"),
            schema=pm_schema,
            profile=profile,
            redact_secrets=redact_secrets,
            allow_no_zdr=allow_no_zdr,
            extra_metadata={"role": "fmea_stage0_discovery", "stage": "stage0", "provider": disc_prov},
            providers_override=providers_override,
            label=f"FMEA Stage 0 Discovery ({disc_prov})",
            strict_mock_only=strict_mock_only,
        )
        raw_seeds = [
            {
                "failure_mode": fc.get("cause", ""),
                "cause": fc.get("cause", ""),
                "mechanism": fc.get("mechanism", ""),
                "early_warning_signal": fc.get("early_warning_signal", ""),
                "preventive_action": fc.get("preventive_action", ""),
            }
            for fc in stage0_discovery.get("failure_causes", [])
            if str(fc.get("cause", "")).strip()
        ]
        if not raw_seeds:
            raise HarnessError("FMEA Stage 0 discovery produced zero failure modes.")

    canonical_seeds = _canonicalize_fmea_seeds(raw_seeds, seed=seed)
    expected_ids = [s["id"] for s in canonical_seeds]
    canonical_by_id = {s["id"]: s["failure_mode"] for s in canonical_seeds}

    ckpt.init_meta(
        method="fmea",
        config={
            "target": str(target_path) if target_path else display_name,
            "severity_policy": severity_policy,
            "providers": seat_list,
            "profile": profile,
            "expected_ids": expected_ids,
        },
        extra={"evidence_sha256": ev_sha, "gate_note": clean_gate_note},
    )

    seed_block = (
        f"\n### CANONICAL FAILURE MODES TO SCORE INDEPENDENTLY (SHUFFLED ORDER, NO PRIOR SEVERITY HINTS; PRESERVE EXACT IDs)\n"
        f"{fenced(json.dumps(canonical_seeds, ensure_ascii=False, indent=2), 'json')}\n"
        if canonical_seeds
        else ""
    )
    gate_note_block = (
        f"\n### OPERATOR GATE REVIEW GUIDANCE\n{clean_gate_note}\n"
        if clean_gate_note
        else ""
    )

    def _score_one(prov: str) -> Tuple[str, Dict[str, Any]]:
        adapter = _resolve_adapter(prov, providers_override, profile=profile, strict_mock_only=strict_mock_only)
        fam = adapter.capabilities.family if adapter.capabilities.family != "mock" else prov
        sys_prompt = constitutional_framing(fam, role="Independent Reliability & FMEA S/O/D Scorer")
        id_rule = (
            f"- You MUST evaluate EVERY canonical ID in {json.dumps(expected_ids)} exactly once "
            f"(preserve exact IDs and copy each canonical `failure_mode` string VERBATIM character-for-character from the JSON above — do NOT paraphrase, summarize, or abbreviate; no omissions, duplicates, or swaps).\n"
            if expected_ids
            else ""
        )
        prompt = f"""[AIAG-VDA 2019 FMEA — INDEPENDENT S/O/D EVALUATION]
System/Plan: {display_name}

### EVIDENCE
{fenced(ev_md, "markdown")}
{seed_block}{gate_note_block}
### SCORING INSTRUCTIONS (1..10 INTEGERS ONLY)
- **S (Severity):** 1 = none, 9-10 = catastrophic / safety / security / data loss.
- **O (Occurrence):** 1 = virtually eliminated, 10 = inevitable.
- **D (Detection):** 1 = guaranteed pre-impact detection, 10 = undetectable.
{id_rule}- Do NOT compute RPN or Action Priority yourself; Python computes exact official AIAG-VDA 2019 Action Priority (`H`/`M`/`L`).
- Set `evaluator_id` = "{prov}", `system_or_plan` = "{display_name}".
- Return ONLY strict JSON matching FMEAEvaluation.
"""
        res = _invoke_structured(
            prov,
            prompt=prompt,
            system_prompt=sys_prompt,
            schema=fmea_schema,
            profile=profile,
            redact_secrets=redact_secrets,
            allow_no_zdr=allow_no_zdr,
            extra_metadata={
                "role": f"fmea:{prov}",
                "provider": prov,
                "evaluator_id": prov,
                "expected_ids": list(expected_ids),
                "canonical_seeds": list(canonical_seeds),
                "gate_note": clean_gate_note,
            },
            providers_override=providers_override,
            label=f"FMEA ({prov})",
            strict_mock_only=strict_mock_only,
        )
        _validate_fmea_evaluator_ids(prov, res.get("failure_modes", []), expected_ids, canonical_by_id=canonical_by_id)
        return prov, res

    expert_evals: Dict[str, Dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(seat_list)) as pool:
        futs = {pool.submit(_score_one, p): p for p in seat_list}
        for fut in concurrent.futures.as_completed(futs):
            p, res = fut.result()
            expert_evals[p] = res

    # Do NOT blindly overwrite row['failure_mode']! Preserve submitted descriptions validated by
    # fmea_names_compatible() and pass canonical_names into fmea_aggregate_ratings(..., strict_names=True).
    all_rows: List[Dict[str, Any]] = []
    for p in seat_list:
        for fm in expert_evals[p].get("failure_modes", []):
            row = dict(fm)
            row["evaluator_id"] = p
            all_rows.append(row)

    aggregated = fmea_aggregate_ratings(
        all_rows,
        severity_policy=severity_policy,
        expected_ids=expected_ids,
        canonical_names=canonical_by_id,
        strict_names=True,
    )

    ap_counts = {
        "H": sum(1 for r in aggregated if r["action_priority"] == "H"),
        "M": sum(1 for r in aggregated if r["action_priority"] == "M"),
        "L": sum(1 for r in aggregated if r["action_priority"] == "L"),
    }

    result = {
        "run_dir": str(rdir),
        "system_or_plan": display_name,
        "severity_policy": severity_policy,
        "providers": seat_list,
        "expected_ids": expected_ids,
        "gate_note": clean_gate_note,
        "ap_counts": ap_counts,
        "rows": aggregated,
        "expert_evaluations": expert_evals,
        "elapsed_sec": round(time.monotonic() - t0, 3),
    }

    p_json = atomic_write_json(rdir / "fmea_result.json", result)
    md_lines = [
        f"# AIAG-VDA 2019 FMEA Action Priority Report: {display_name}",
        "",
        f"- **Summary:** `H={ap_counts['H']}` | `M={ap_counts['M']}` | `L={ap_counts['L']}` (Severity Policy: `{severity_policy}`)",
        "",
        "| ID | Failure Mode | S | O | D | RPN | AP | Recommended Actions |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |",
    ]
    for r in aggregated:
        acts = "; ".join(r.get("recommended_actions", []))
        md_lines.append(
            f"| {r['id']} | {r['failure_mode']} | {r['S']} | {r['O']} | {r['D']} | "
            f"{r['rpn']} | **{r['action_priority']}** | {acts} |"
        )
    p_md = atomic_write_text(rdir / "fmea_report.md", "\n".join(md_lines) + "\n")
    p_html = write_report_html(
        rdir / "report.html",
        method="fmea",
        title=f"FMEA Action Priority: {display_name}",
        data=result,
        subtitle=f"High: {ap_counts['H']} | Medium: {ap_counts['M']} | Low: {ap_counts['L']}",
    )
    result["artifacts"] = {"result_json": str(p_json), "report_md": str(p_md), "report_html": str(p_html)}
    ckpt.update_meta({"status": "completed", "ap_counts": ap_counts, "artifacts": result["artifacts"]})
    return result


# ============================================================================
# 6. SODA RUNNER (Preserves Self-Loops + Fails Loudly on Unregistered Nodes)
# ============================================================================

_SODA_LENSES: Tuple[str, ...] = ("engineering", "operations", "user_ux", "security")


def _norm_label(text: str) -> str:
    return soda_normalize_label(text)


def _merge_soda_maps(lens_maps: Mapping[str, Mapping[str, Any]]) -> Tuple[Dict[str, str], List[Dict[str, str]]]:
    """Merges parallel lens causal maps, preserving self-loops and failing loudly on unknown edge nodes."""
    label_to_id: Dict[str, str] = {}
    merged_nodes: Dict[str, str] = {}
    merged_edges: List[Dict[str, str]] = []
    seen_edges: set[Tuple[str, str, str]] = set()
    next_idx = 1

    for lens_key in sorted(lens_maps.keys()):
        lmap = lens_maps[lens_key]
        local_to_global: Dict[str, str] = {}
        for node in lmap.get("nodes", []):
            raw_id = str(node["id"]).strip()
            label = str(node["label"]).strip()
            norm = _norm_label(label) or raw_id.lower()
            if norm not in label_to_id:
                gid = f"N{next_idx}"
                next_idx += 1
                label_to_id[norm] = gid
                merged_nodes[gid] = label
            local_to_global[raw_id] = label_to_id[norm]

        for edge in lmap.get("edges", []):
            raw_src = str(edge["source"]).strip()
            raw_tgt = str(edge["target"]).strip()
            if raw_src not in local_to_global or raw_tgt not in local_to_global:
                raise HarnessError(
                    f"SODA lens '{lens_key}' edge ({raw_src!r} -> {raw_tgt!r}) references unregistered node ID. "
                    f"Registered nodes: {sorted(local_to_global.keys())}"
                )
            u = local_to_global[raw_src]
            v = local_to_global[raw_tgt]
            pol = str(edge.get("polarity", "+"))
            if pol not in ("+", "-"):
                pol = "+"
            # Preserve legitimate self-loops (u == v)!
            sig = (u, v, pol)
            if sig not in seen_edges:
                seen_edges.add(sig)
                merged_edges.append({"source": u, "target": v, "polarity": pol})

    return merged_nodes, merged_edges


def run_soda(
    *,
    problem: str,
    evidence_sources: Sequence[Any] = (),
    evidence_text: Optional[str] = None,
    providers: Optional[Sequence[str]] = None,
    profile: str = "standard",
    run_dir: Optional[Path | str] = None,
    redact_secrets: bool = False,
    allow_no_zdr: bool = False,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
) -> Dict[str, Any]:
    """Runs SODA parallel lens causal mapping -> merge -> deterministic graph analysis & Mermaid."""
    t0 = time.monotonic()
    clean_prob, _ = sanitize_text(str(problem).strip(), redact=redact_secrets, source="soda problem")
    seat_list = _assert_unique_normalized_providers(
        list(providers) if providers else _default_quad_providers(profile),
        method_name="SODA",
        profile=profile,
    )
    _prevalidate_seats(seat_list, profile, providers_override)
    rdir = make_run_dir("soda", run_dir=run_dir, slug=clean_prob[:24])
    ckpt = RunCheckpoint(rdir)
    ev_md, ev_sha = _build_optional_evidence(
        f"SODA Evidence: {clean_prob}",
        evidence_sources,
        evidence_text,
        clean_prob,
        redact_secrets,
        rdir / "evidence_bundle.md",
    )
    soda_schema = load_builtin_schema("soda_schema.json")[1]
    ckpt.init_meta(
        method="soda",
        config={"problem": clean_prob, "providers": seat_list, "profile": profile},
        extra={"evidence_sha256": ev_sha},
    )

    assignments = [(prov, _SODA_LENSES[idx % len(_SODA_LENSES)]) for idx, prov in enumerate(seat_list)]

    def _extract_lens(prov: str, lens: str) -> Tuple[str, Dict[str, Any]]:
        adapter = _resolve_adapter(prov, providers_override)
        fam = adapter.capabilities.family if adapter.capabilities.family != "mock" else prov
        sys_prompt = constitutional_framing(fam, role=f"SODA Causal Mapper ({lens} stakeholder lens)")
        prompt = f"""[SODA CAUSAL COGNITIVE MAP — {lens.upper()} LENS]
Messy Problem Statement: {clean_prob}

### EVIDENCE
{fenced(ev_md, "markdown")}

Extract directed causal relationships (`nodes` + `edges` with polarity `+` or `-`) from the `{lens}` perspective.
Every edge `source` and `target` MUST reference an ID declared in `nodes`.
Tag each edge with `confidence_level` and note gaps in `wysiati`.
Set `lens_name` = "{lens}", `problem_statement` = {json.dumps(clean_prob, ensure_ascii=False)}.
Return ONLY strict JSON matching SODACausalMap.
"""
        res = _invoke_structured(
            prov,
            prompt=prompt,
            system_prompt=sys_prompt,
            schema=soda_schema,
            profile=profile,
            redact_secrets=redact_secrets,
            allow_no_zdr=allow_no_zdr,
            extra_metadata={"role": f"soda:{lens}", "lens": lens, "lens_name": lens, "provider": prov},
            providers_override=providers_override,
            label=f"SODA ({prov}/{lens})",
        )
        return f"{prov}:{lens}", res

    lens_maps: Dict[str, Dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(assignments)) as pool:
        futs = {pool.submit(_extract_lens, p, ln): (p, ln) for p, ln in assignments}
        for fut in concurrent.futures.as_completed(futs):
            key, res = fut.result()
            lens_maps[key] = res

    merged_nodes, merged_edges = _merge_soda_maps(lens_maps)
    analysis = soda_analyze_map(merged_nodes, merged_edges)
    mermaid_src = soda_to_mermaid(merged_nodes, merged_edges, direction="TD")

    result = {
        "run_dir": str(rdir),
        "problem": clean_prob,
        "providers": seat_list,
        "nodes": merged_nodes,
        "edges": merged_edges,
        "analysis": analysis,
        "mermaid": mermaid_src,
        "lens_maps": lens_maps,
        "elapsed_sec": round(time.monotonic() - t0, 3),
    }

    p_json = atomic_write_json(rdir / "soda_result.json", result)
    p_mmd = atomic_write_text(rdir / "soda_map.mmd", mermaid_src + "\n")
    p_md = atomic_write_text(
        rdir / "soda_report.md",
        f"# SODA Causal Map Analysis: {clean_prob}\n\n"
        f"- **Tails (Root Causes / Levers):** {', '.join(analysis['tails_root_causes'])}\n"
        f"- **Heads (Outcomes / Goals):** {', '.join(analysis['heads_outcomes'])}\n"
        f"- **Feedback Loops Detected:** `{analysis['has_feedback_loop']}`\n\n"
        f"```mermaid\n{mermaid_src}\n```\n",
    )
    p_html = write_report_html(
        rdir / "report.html",
        method="soda",
        title=f"SODA Causal Map: {clean_prob}",
        data=result,
        subtitle=f"Nodes: {len(merged_nodes)} | Edges: {len(merged_edges)} | Loops: {analysis['has_feedback_loop']}",
    )
    result["artifacts"] = {
        "result_json": str(p_json),
        "mermaid_file": str(p_mmd),
        "report_md": str(p_md),
        "report_html": str(p_html),
    }
    ckpt.update_meta({"status": "completed", "artifacts": result["artifacts"]})
    return result


# ============================================================================
# 7. AAR RUNNER (4-Question Debrief -> aar_ledger.jsonl -> RCF Feedback Loop)
# ============================================================================

_AAR_JSON_ALLOWLIST_TOP: Tuple[str, ...] = (
    "method",
    "pipeline",
    "profile",
    "variant",
    "status",
    "summary",
    "consensus_summary",
    "metrics",
    "fmea_ap_counts",
    "ap_counts",
    "cr",
    "consistent",
    "kendall_w",
    "decisions",
    "open_risks",
    "limitations",
    "wysiati",
    "converged",
    "best_iteration",
    "elapsed_sec",
    "premortem_findings_count",
)


def _strip_pii_from_iteration(it: Mapping[str, Any]) -> Dict[str, Any]:
    """Allowlists non-PII metric fields from an iteration entry (drops paths, usernames, operators)."""
    out: Dict[str, Any] = {}
    for k in ("iteration", "converged", "immutable_anchors_intact", "combined_score", "scores", "dropped_count", "conflict_count", "elapsed_sec"):
        if k in it:
            out[k] = it[k]
    return out


def _strip_pii_from_config(cfg: Mapping[str, Any]) -> Dict[str, Any]:
    """Allowlists non-PII configuration fields (drops local paths, operators, and credentials)."""
    out: Dict[str, Any] = {}
    for k in ("topic", "goal", "variant", "profile", "horizon", "severity_policy", "max_loops", "chair", "architect_engine", "unit", "criteria", "options"):
        if k in cfg and cfg[k] is not None:
            out[k] = cfg[k]
    return out


_AAR_PII_KEY_EXACT = frozenset({
    "run_dir",
    "out_dir",
    "path",
    "file",
    "filepath",
    "file_path",
    "operator",
    "decided_by",
    "user",
    "username",
    "osuser",
    "os_user",
    "email",
    "e_mail",
    "author_email",
    "committer_email",
    "account",
    "login",
    "owner",
    "home",
    "home_dir",
    "artifacts",
    "source_run_dir",
    "source_delphi_run",
    "source_verdict",
    "target_path",
    "draft_path",
    "snapshot_file",
    "snapshot_path",
    "evidence_bundle_path",
})

_AAR_PII_KEY_SUFFIXES: Tuple[str, ...] = (
    "_path",
    "_file",
    "_dir",
    "_by",
    "_user",
    "_username",
    "_operator",
    "_home",
    "_email",
    "_owner",
    "_account",
    "_login",
)

_AAR_PII_KEY_SUBSTRINGS: Tuple[str, ...] = (
    "email",
    "e_mail",
    "osuser",
    "os_user",
    "username",
    "user_name",
    "decided_by",
    "decidedby",
    "filepath",
    "homedir",
    "home_dir",
)

# Matches Windows, WSL/SMB UNC, escaped Python-repr (`C:\\Users\\...`), and POSIX absolute
# user-home paths INCLUDING ALL Unicode letters/digits (`홍.길동`), spaces, stopwords inside
# directory segments (`Kim In Soo\a.txt`), internal periods (`Dr. Smith`, `Smith, Jr.`),
# internal apostrophes (`O'Connor`, `James'\`), internal commas (`Smith, Jane`), semicolons,
# and balanced parentheses/brackets, while preserving trailing sentence punctuation and
# stopping cleanly before leaf prose stopwords or a second path root.
_PATH_STOPWORDS = (
    r"and|or|to|from|in|on|at|with|for|the|is|are|was|were|has|have|had|by|as|of|but|not|"
    r"that|this|then|when|where|while|which|who|failed|passed|completed|ran|exited|returned|"
    r"see|check|review|open|read|write|load|save|run|verify|inspect|file|path|next|after|before"
)
_WIN_SEP = r"(?:\\{1,2}|/)"
_UNC_HOST = r"[^\s\\/\r\n\"'`,;)\]}}>:]+"
_HOME_ROOT_WIN = (
    rf"(?:[A-Za-z]:{_WIN_SEP}Users{_WIN_SEP}"
    rf"|\\{{2,4}}wsl(?:\.localhost|\$){_WIN_SEP}{_UNC_HOST}{_WIN_SEP}(?:home|Users){_WIN_SEP}"
    rf"|\\{{2,4}}{_UNC_HOST}{_WIN_SEP}(?:[A-Za-z]\${_WIN_SEP})?(?:Users|home){_WIN_SEP})"
)
_NEXT_HOME_ROOT = rf"(?:{_HOME_ROOT_WIN}|/(?:Users|home)/)"
_BALANCED_PAREN = r"\((?:[^()\r\n\\/\"']|'(?=[\w]))+\)"
_BALANCED_BRACK = r"\[(?:[^\[\]\r\n\\/\"']|'(?=[\w]))+\]"
_SEG_WORD_WIN = (
    rf"(?:{_BALANCED_PAREN}|{_BALANCED_BRACK}"
    rf"|'(?=[\w\\/])"
    rf"|;(?=[\w])"
    rf"|[^\s\\/\r\n\"'`,;)\]}}>:])+"
)
_SEG_WORD_POSIX = (
    rf"(?:{_BALANCED_PAREN}|{_BALANCED_BRACK}"
    rf"|'(?=[\w/])"
    rf"|;(?=[\w])"
    rf"|[^\s/\\\r\n\"'`,;)\]}}>:])+"
)
# Directory segments (followed by a path separator) may contain words like `In`, `And`, `The`
# inside multi-word folder names, while leaf segments still stop before prose stopwords.
_DIR_JOIN = rf"(?:,[ ]*(?!{_NEXT_HOME_ROOT})|[ ]+(?!{_NEXT_HOME_ROOT}))"
_LEAF_JOIN = (
    rf"(?:,[ ]*(?!(?:{_PATH_STOPWORDS})\b)(?!{_NEXT_HOME_ROOT})"
    rf"|[ ]+(?!(?:{_PATH_STOPWORDS})\b)(?!{_NEXT_HOME_ROOT}))"
)
_DIR_SEG_WIN = rf"{_SEG_WORD_WIN}(?:{_DIR_JOIN}{_SEG_WORD_WIN}){{0,10}}"
_DIR_SEG_POSIX = rf"{_SEG_WORD_POSIX}(?:{_DIR_JOIN}{_SEG_WORD_POSIX}){{0,10}}"
_LEAF_WIN = rf"{_SEG_WORD_WIN}(?:{_LEAF_JOIN}{_SEG_WORD_WIN}){{0,10}}"
_LEAF_POSIX = rf"{_SEG_WORD_POSIX}(?:{_LEAF_JOIN}{_SEG_WORD_POSIX}){{0,10}}"

_HOME_PATH_RE = re.compile(
    rf"(?:{_HOME_ROOT_WIN}(?:{_DIR_SEG_WIN}{_WIN_SEP})*{_LEAF_WIN}"
    rf"|/Users/(?:{_DIR_SEG_POSIX}/)*{_LEAF_POSIX}"
    rf"|/home/(?:{_DIR_SEG_POSIX}/)*{_LEAF_POSIX})",
    re.IGNORECASE,
)


def _replace_home_path(match: re.Match[str]) -> str:
    raw = match.group(0)
    stripped = raw.rstrip(".,;:")
    trailing = raw[len(stripped):]
    return "[REDACTED_PATH]" + trailing

# Distinguish internal domain dots from sentence-ending punctuation (e.g. "user@example.invalid.")
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+\-])"
    r"[A-Za-z0-9._%+\-]+"
    r"@"
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.)+"
    r"(?:xn--[A-Za-z0-9\-]{2,59}|[A-Za-z]{2,63})"
    r"(?![A-Za-z0-9])(?!\.[A-Za-z0-9])"
)


def _is_pii_key(key: str) -> bool:
    lk = key.strip().lower()
    if lk in _AAR_PII_KEY_EXACT:
        return True
    if any(lk.endswith(suf) for suf in _AAR_PII_KEY_SUFFIXES):
        return True
    if any(sub in lk for sub in _AAR_PII_KEY_SUBSTRINGS):
        return True
    return False


def _scrub_pii_in_str(text: str) -> str:
    scrubbed = _HOME_PATH_RE.sub(_replace_home_path, text)
    scrubbed = _EMAIL_RE.sub("[REDACTED_EMAIL]", scrubbed)
    return scrubbed


def _scrub_home_paths_in_str(text: str) -> str:
    return _scrub_pii_in_str(text)


def _strip_pii_recursive(obj: Any) -> Any:
    """Recursively strips PII/path keys AND scrubs home paths + emails in BOTH keys and values at ANY depth.

    Prevents silent value loss when two distinct paths/emails sanitize to the same key by
    appending deterministic collision suffixes (`#2`, `#3`, ...).
    """
    if isinstance(obj, Mapping):
        cleaned: Dict[str, Any] = {}
        for k, v in obj.items():
            ks = str(k)
            if _is_pii_key(ks):
                continue
            safe_k = _scrub_pii_in_str(ks)
            if safe_k in cleaned:
                suffix = 2
                while f"{safe_k}#{suffix}" in cleaned:
                    suffix += 1
                safe_k = f"{safe_k}#{suffix}"
            cleaned[safe_k] = _strip_pii_recursive(v)
        return cleaned
    if isinstance(obj, list):
        return [_strip_pii_recursive(item) for item in obj]
    if isinstance(obj, str):
        return _scrub_pii_in_str(obj)
    return obj


def _extract_safe_json_summary(data: Mapping[str, Any]) -> Dict[str, Any]:
    """Extracts ONLY allowlisted non-PII analytical fields and recursively scrubs nested PII/paths."""
    safe: Dict[str, Any] = {}
    for k in _AAR_JSON_ALLOWLIST_TOP:
        if k in data and data[k] is not None:
            safe[k] = data[k]
    if isinstance(data.get("config"), Mapping):
        cfg_safe = _strip_pii_from_config(data["config"])
        if cfg_safe:
            safe["config"] = cfg_safe
    if isinstance(data.get("iterations"), list):
        safe["iterations"] = [
            _strip_pii_from_iteration(it)
            for it in data["iterations"]
            if isinstance(it, Mapping)
        ]
    if isinstance(data.get("high_water_mark"), Mapping):
        hwm = data["high_water_mark"]
        safe["high_water_mark"] = {
            k: hwm[k]
            for k in ("best_iteration", "best_combined_score", "converged", "scores")
            if k in hwm
        }
    return _strip_pii_recursive(safe)


def _collect_run_artifacts_context(target_run_dir: Path) -> str:
    """
    Parses prior run JSON artifacts and extracts ONLY allowlisted non-PII analytical fields
    (`method`, `profile`, `variant`, `status`, `summary`, `metrics`, `iterations`, etc.),
    strictly dropping `run_dir`, `decided_by`, `operator`, file paths, and usernames.
    """
    snippets: List[str] = []
    json_files = (
        "run_meta.json",
        "run_state.json",
        "consensus_verdict.json",
        "pipeline_summary.json",
        "ahp_result.json",
        "fmea_result.json",
        "premortem_result.json",
        "idea_result.json",
        "ngt_result.json",
        "soda_result.json",
    )
    for fname in json_files:
        fpath = target_run_dir / fname
        if not fpath.is_file():
            continue
        try:
            raw = json.loads(fpath.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(raw, Mapping):
            continue
        safe = _extract_safe_json_summary(raw)
        if safe:
            encoded = json.dumps(safe, ensure_ascii=False, indent=2)[:4000]
            snippets.append(f"### {fname} (PII-stripped summary)\n{fenced(encoded, 'json')}")
    return "\n\n".join(snippets) or "Prior run summary unavailable (no allowlisted JSON metrics found)."


def run_aar(
    *,
    target_run_dir: Optional[Path | str] = None,
    topic: Optional[str] = None,
    actual_notes: Optional[str] = None,
    planned_duration_hours: Optional[float] = None,
    actual_duration_hours: Optional[float] = None,
    planned_cost: Optional[float] = None,
    actual_cost: Optional[float] = None,
    domain: Optional[str] = None,
    task_type: Optional[str] = None,
    provider: Optional[str] = None,
    manual_record: Optional[Mapping[str, Any]] = None,
    ledger_path: Optional[Path | str] = None,
    out_dir: Optional[Path | str] = None,
    profile: str = "standard",
    redact_secrets: bool = False,
    allow_no_zdr: bool = False,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
) -> Dict[str, Any]:
    """
    Runs After Action Review (4-question debrief), appends to `aar_ledger.jsonl`,
    updates RCF outside-view reference class stats, and writes `proposed_rules.md` draft ONLY.
    """
    t0 = time.monotonic()
    eff_provider = resolve_provider_name((provider or "agy").strip(), profile=profile)
    src_run_path = Path(target_run_dir).expanduser().resolve() if target_run_dir else None
    raw_topic = (topic or (src_run_path.name if src_run_path else "after_action_review")).strip()
    eff_topic, _ = sanitize_text(raw_topic, redact=redact_secrets, source="aar topic")
    clean_domain: Optional[str] = None
    if domain:
        clean_domain, _ = sanitize_text(str(domain).strip(), redact=redact_secrets, source="aar domain")
    clean_task_type: Optional[str] = None
    if task_type:
        clean_task_type, _ = sanitize_text(str(task_type).strip(), redact=redact_secrets, source="aar task_type")

    rdir = make_run_dir("aar", run_dir=out_dir, slug=eff_topic[:24])
    aar_schema = load_builtin_schema("aar_schema.json")[1]

    if manual_record is not None:
        record = dict(manual_record)
        validate_payload(record, aar_schema, label="AAR Manual Record")
    else:
        _prevalidate_seats([eff_provider], profile, providers_override)
        context_parts: List[str] = []
        if src_run_path and src_run_path.is_dir():
            context_parts.append(_collect_run_artifacts_context(src_run_path))
        if actual_notes:
            clean_notes, _ = sanitize_text(str(actual_notes), redact=redact_secrets, source="aar actual_notes")
            context_parts.append(f"### Actual Execution Notes\n{clean_notes}")
        if not context_parts:
            context_parts.append(f"Topic: {eff_topic}")
        context_md = "\n\n".join(context_parts)

        adapter = _resolve_adapter(eff_provider, providers_override, profile=profile)
        fam = adapter.capabilities.family if adapter.capabilities.family != "mock" else eff_provider
        sys_prompt = constitutional_framing(fam, role="Non-Punitive After Action Review (AAR) Facilitator")
        prompt = f"""[AFTER ACTION REVIEW — 4-QUESTION DEBRIEF]
Topic: {eff_topic}
Planned Duration Hours: {planned_duration_hours}
Actual Duration Hours: {actual_duration_hours}

### EXECUTION CONTEXT & ARTIFACTS (NON-PII SUMMARY)
{fenced(context_md, "markdown")}

### INSTRUCTIONS
Answer all 4 AAR questions candidly (non-punitive, behavior-focused):
1. `q1_intended_goal`: What was supposed to happen?
2. `q2_actual_outcome`: What actually happened?
3. `q3_variance_reasons`: Why was there a difference?
4. `q4_sustain` & `q4_improve`: Concrete practices to sustain or change next time.
List any draft rule suggestions in `proposed_rules` (these are saved as drafts for human review only).
Return ONLY strict JSON matching AfterActionReview.
"""
        record = _invoke_structured(
            eff_provider,
            prompt=prompt,
            system_prompt=sys_prompt,
            schema=aar_schema,
            profile=profile,
            redact_secrets=redact_secrets,
            allow_no_zdr=allow_no_zdr,
            extra_metadata={"role": "aar_facilitator", "provider": eff_provider},
            providers_override=providers_override,
            label="AAR Debrief",
        )

    ledger_entry = dict(record)
    if planned_duration_hours is not None:
        ledger_entry["planned_duration_hours"] = float(planned_duration_hours)
    if actual_duration_hours is not None:
        ledger_entry["actual_duration_hours"] = float(actual_duration_hours)
    if planned_cost is not None:
        ledger_entry["planned_cost"] = float(planned_cost)
    if actual_cost is not None:
        ledger_entry["actual_cost"] = float(actual_cost)
    if clean_domain:
        ledger_entry["domain"] = clean_domain
    if clean_task_type:
        ledger_entry["task_type"] = clean_task_type
    if src_run_path:
        ledger_entry["source_run_name"] = src_run_path.name

    saved_ledger_path, persisted_entry = append_aar_record(ledger_entry, ledger_path=ledger_path)
    all_records = read_aar_records(ledger_path=saved_ledger_path, domain=clean_domain, task_type=clean_task_type)
    rcf_stats = compute_rcf_reference_class(all_records)

    p_json = atomic_write_json(rdir / "aar_record.json", persisted_entry)
    proposed_rules_path: Optional[Path] = None
    proposed = record.get("proposed_rules") or []
    if proposed:
        rules_md = (
            "# Proposed Rules Draft (Human Review Required)\n\n"
            "> Non-Contaminating Learning Guard: Never auto-apply without explicit human approval.\n\n"
            + "\n".join(f"- [ ] {r}" for r in proposed)
            + "\n"
        )
        proposed_rules_path = atomic_write_text(rdir / "proposed_rules.md", rules_md)

    p_md = atomic_write_text(
        rdir / "aar_report.md",
        f"# After Action Review: {record.get('topic', eff_topic)}\n\n"
        f"- **Ledger:** `{saved_ledger_path}`\n"
        f"- **Q1 Intended:** {record.get('q1_intended_goal', '')}\n"
        f"- **Q2 Actual:** {record.get('q2_actual_outcome', '')}\n"
        f"- **Q4 Sustain:** {', '.join(record.get('q4_sustain', []))}\n"
        f"- **Q4 Improve:** {', '.join(record.get('q4_improve', []))}\n",
    )
    p_html = write_report_html(
        rdir / "report.html",
        method="aar",
        title=f"AAR: {record.get('topic', eff_topic)}",
        data={"record": persisted_entry, "rcf_reference_class": rcf_stats},
        subtitle=f"Ledger: {saved_ledger_path.name} ({rcf_stats.get('sample_size', 0)} records)",
    )

    return {
        "run_dir": str(rdir),
        "provider": eff_provider,
        "ledger_path": str(saved_ledger_path),
        "record": persisted_entry,
        "rcf_reference_class": rcf_stats,
        "elapsed_sec": round(time.monotonic() - t0, 3),
        "artifacts": {
            "aar_record": str(p_json),
            "aar_report": str(p_md),
            "report_html": str(p_html),
            "proposed_rules": str(proposed_rules_path) if proposed_rules_path else None,
            "ledger_path": str(saved_ledger_path),
        },
    }
