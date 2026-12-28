"""Deterministic Dialectic Triage Arbiter, Anti-Oscillation & High-Water Mark engine.

Hardened invariants:
1. Real ``immutable_anchors_intact`` verification (explicit violations, missing deliverables,
   and structured anchor invariants — never hardcoded True).
2. ``would_adopt_immediately`` gating (blocks convergence by default, or records an explicit
   advisory warning when ``require_immediate_adoption`` is False).
3. Fair patch slot allocation: ALL P0 dealbreakers from both sides first, then interleaved
   per-side capped P1 MAJOR slots (default max 3 Persona MAJOR + max 3 RedTeam MAJOR) so
   Persona can never starve RedTeam.
4. Safe bloat drop rule: ONLY drops Red Team MAJOR items explicitly tagged
   ``is_defensive_bloat=True`` (NEVER auto-drops unflagged ``SECURITY_OR_RELIABILITY`` or
   ``HIDDEN_COST_OR_COMPLEXITY`` findings!). Preserves ambiguous security/reliability MAJORs
   with an explicit ``[HUMAN_REVIEW_REQUIRED]`` advisory note when Persona flags bloat.
5. Accurate ``detect_oscillation()`` requiring consecutive iteration indices
   (``prev_iter + 1 == curr_iter``) and true opposing directional flips (not simultaneous
   agreement by both sides on the same section).
6. Neutral English directive tags (zero mixed-language leakage in English reports) and
   ``compute_combined_score()`` for deterministic High-Water Mark tracking.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

_NORM_RE = re.compile(r"[^\w\s]+", flags=re.UNICODE)
_WS_RE = re.compile(r"\s+")


def _norm_target(target: str) -> str:
    cleaned = _NORM_RE.sub(" ", (target or "").strip().lower())
    return _WS_RE.sub(" ", cleaned).strip()


def _infer_patch_side(source_id: str) -> str:
    upper = (source_id or "").upper()
    if "PERSONA" in upper or upper.startswith("PR-") or upper.startswith("PR_"):
        return "PERSONA"
    if "REDTEAM" in upper or "RED TEAM" in upper or upper.startswith("RT-") or upper.startswith("RT_"):
        return "REDTEAM"
    if "ANCHOR" in upper:
        return "ANCHOR"
    return "UNKNOWN"


def check_immutable_anchors(
    anchor: Mapping[str, Any],
    redteam_res: Mapping[str, Any],
    persona_res: Mapping[str, Any],
    draft_text: Optional[str] = None,
) -> Tuple[bool, List[str]]:
    """Verify whether immutable anchors remain intact.

    Checks:
    1. Explicit ``immutable_anchors_intact == False`` or ``anchor_violations`` lists from
       either Red Team or Persona evaluators.
    2. Individual attack vectors / rejection points tagged ``ANCHOR_VIOLATION`` or
       ``violates_anchor=True``.
    3. Explicit ``missing_deliverables`` reported by Red Team.
    4. Structured ``anchor_invariants`` (``must_contain`` / ``must_not_contain``) when
       ``draft_text`` is supplied.
    """
    violations: List[str] = []

    if redteam_res.get("immutable_anchors_intact") is False:
        violations.append("Red Team explicitly flagged immutable_anchors_intact=False.")
    if persona_res.get("immutable_anchors_intact") is False:
        violations.append("Persona explicitly flagged immutable_anchors_intact=False.")

    for side_label, res in (("Red Team", redteam_res), ("Persona", persona_res)):
        raw_v = res.get("anchor_violations")
        if isinstance(raw_v, list):
            for entry in raw_v:
                text = str(entry).strip()
                if text:
                    violations.append(f"{side_label} anchor violation: {text}")

    for item in redteam_res.get("attack_vectors", []):
        if item.get("violates_anchor") is True or item.get("category") == "ANCHOR_VIOLATION":
            rid = item.get("id", "RT-XX")
            target = item.get("target_quote_or_section", "General")
            violations.append(
                f"Red Team {rid} reported anchor violation at '{target}': {item.get('failure_scenario', '')}"
            )

    for item in persona_res.get("rejection_points", []):
        if item.get("violates_anchor") is True or item.get("friction_type") == "ANCHOR_VIOLATION":
            pid = item.get("id", "PR-XX")
            target = item.get("trigger_section", "General")
            violations.append(
                f"Persona {pid} reported anchor violation at '{target}': {item.get('persona_complaint', '')}"
            )

    missing_deliv = redteam_res.get("missing_deliverables")
    if isinstance(missing_deliv, list):
        for d in missing_deliv:
            text = str(d).strip()
            if text:
                violations.append(f"Missing required deliverable: {text}")

    if draft_text is not None:
        if not draft_text.strip():
            violations.append("Draft text is empty; immutable anchors cannot be satisfied.")
        else:
            draft_lower = draft_text.lower()
            invariants = anchor.get("anchor_invariants", [])
            if isinstance(invariants, list):
                for inv in invariants:
                    if not isinstance(inv, Mapping):
                        continue
                    inv_name = str(inv.get("name", "unnamed_invariant"))
                    for term in inv.get("must_contain", []) or []:
                        if str(term).lower() not in draft_lower:
                            violations.append(
                                f"Anchor invariant '{inv_name}' failed: missing required term {term!r}."
                            )
                    for term in inv.get("must_not_contain", []) or []:
                        if str(term).lower() in draft_lower:
                            violations.append(
                                f"Anchor invariant '{inv_name}' failed: forbidden term {term!r} present."
                            )

    return (len(violations) == 0), violations


def compute_combined_score(
    redteam_viability: float,
    persona_acceptance: float,
    critical_redteam_count: int = 0,
    critical_persona_count: int = 0,
    would_adopt_immediately: bool = True,
    immutable_anchors_intact: bool = True,
    redteam_weight: float = 0.5,
) -> float:
    """Compute a deterministic composite score (0..100) for High-Water Mark tracking.

    Penalizes critical issues (-15 each), anchor violations (-30), and Persona
    reluctance to adopt immediately (-5) so an unsafe or unadoptable draft never
    beats a clean converged candidate.
    """
    if not (0.0 <= redteam_weight <= 1.0):
        raise ValueError(f"redteam_weight must be in [0, 1], got {redteam_weight}")

    v = float(redteam_viability)
    p = float(persona_acceptance)
    base = redteam_weight * v + (1.0 - redteam_weight) * p
    penalty = 15.0 * max(0, int(critical_redteam_count)) + 15.0 * max(0, int(critical_persona_count))
    if not immutable_anchors_intact:
        penalty += 30.0
    if not would_adopt_immediately:
        penalty += 5.0
    return round(min(100.0, max(0.0, base - penalty)), 2)


def score_verdict(verdict: Mapping[str, Any], redteam_weight: float = 0.5) -> float:
    """Convenience wrapper computing the High-Water Mark combined score from a triage verdict."""
    scores = verdict.get("scores", {})
    return compute_combined_score(
        redteam_viability=float(scores.get("redteam_viability", 0)),
        persona_acceptance=float(scores.get("persona_acceptance", 0)),
        critical_redteam_count=int(scores.get("critical_redteam_count", 0)),
        critical_persona_count=int(scores.get("critical_persona_count", 0)),
        would_adopt_immediately=bool(scores.get("would_adopt_immediately", True)),
        immutable_anchors_intact=bool(verdict.get("immutable_anchors_intact", True)),
        redteam_weight=redteam_weight,
    )


def _is_single_side_flip(sides_a: set[str], sides_b: set[str]) -> bool:
    """Return True only when a target flipped cleanly between Persona-only and RedTeam-only."""
    clean_a = sides_a & {"PERSONA", "REDTEAM"}
    clean_b = sides_b & {"PERSONA", "REDTEAM"}
    return (clean_a == {"PERSONA"} and clean_b == {"REDTEAM"}) or (
        clean_a == {"REDTEAM"} and clean_b == {"PERSONA"}
    )


def detect_oscillation(
    history_verdicts: Sequence[Mapping[str, Any]],
    current_verdict: Mapping[str, Any],
) -> Dict[str, Any]:
    """Detect ping-pong patch targets and score seesaws across strictly consecutive rounds.

    Flags oscillation ONLY when round indices are strictly consecutive
    (``prev_iter + 1 == curr_iter``) AND:
    1. Consecutive rounds flip a normalized ``target_section`` strictly between
       Persona-only and RedTeam-only (not simultaneous agreement from both sides).
    2. The same normalized ``target_section`` is patched across 3 consecutive rounds
       (repeated thrashing).
    3. Red Team viability and Persona acceptance move in opposite directions across
       2 consecutive transitions (score seesaw).
    """
    if not history_verdicts:
        return {
            "oscillation_detected": False,
            "ping_pong_targets": [],
            "score_seesaw": False,
            "recommendation": "No oscillation detected.",
        }

    all_verdicts: List[Mapping[str, Any]] = list(history_verdicts) + [current_verdict]
    ping_pong_targets: List[Dict[str, Any]] = []
    seen_targets: set[str] = set()

    # Map each round's approved patches -> (iteration_num, {norm_target: (display_target, set_of_sides)})
    round_targets: List[Tuple[int, Dict[str, Tuple[str, set[str]]]]] = []
    for idx, v in enumerate(all_verdicts):
        it_num = int(v.get("iteration", idx + 1))
        tmap: Dict[str, Tuple[str, set[str]]] = {}
        for patch in v.get("approved_patches", []):
            raw_t = str(patch.get("target_section", "")).strip()
            nt = _norm_target(raw_t)
            if not nt or nt == "general":
                continue
            side = _infer_patch_side(str(patch.get("source_id", "")))
            if nt not in tmap:
                tmap[nt] = (raw_t, {side})
            else:
                tmap[nt][1].add(side)
        round_targets.append((it_num, tmap))

    prev_iter, prev_map = round_targets[-2]
    curr_iter, curr_map = round_targets[-1]

    # Require strictly consecutive iterations; do not falsely compare across missing/corrupted gaps
    if prev_iter + 1 != curr_iter:
        return {
            "oscillation_detected": False,
            "ping_pong_targets": [],
            "score_seesaw": False,
            "recommendation": (
                f"Insufficient consecutive history to judge oscillation "
                f"(non-consecutive iterations {prev_iter} -> {curr_iter})."
            ),
        }

    # Check 1: Opposing single-side directional flip on same target across consecutive rounds
    for nt, (display_t, curr_sides) in curr_map.items():
        if nt in prev_map:
            _, prev_sides = prev_map[nt]
            if _is_single_side_flip(prev_sides, curr_sides):
                seen_targets.add(nt)
                ping_pong_targets.append(
                    {
                        "target_section": display_t,
                        "rounds": [prev_iter, curr_iter],
                        "sides": [sorted(prev_sides), sorted(curr_sides)],
                        "reason": "opposing_sides_ping_pong",
                    }
                )

    # Checks 2 & 3 require 3 strictly consecutive iterations: prev2_iter + 1 == prev_iter and prev_iter + 1 == curr_iter
    has_three_consecutive = len(round_targets) >= 3 and (round_targets[-3][0] + 1 == prev_iter)

    if has_three_consecutive:
        prev2_iter, prev2_map = round_targets[-3]
        for nt, (display_t, curr_sides) in curr_map.items():
            if nt in seen_targets:
                continue
            if nt in prev_map and nt in prev2_map:
                seen_targets.add(nt)
                ping_pong_targets.append(
                    {
                        "target_section": display_t,
                        "rounds": [prev2_iter, prev_iter, curr_iter],
                        "sides": [
                            sorted(prev2_map[nt][1]),
                            sorted(prev_map[nt][1]),
                            sorted(curr_sides),
                        ],
                        "reason": "repeated_target_thrashing",
                    }
                )
            elif nt in prev2_map:
                _, prev2_sides = prev2_map[nt]
                if _is_single_side_flip(prev2_sides, curr_sides):
                    seen_targets.add(nt)
                    ping_pong_targets.append(
                        {
                            "target_section": display_t,
                            "rounds": [prev2_iter, curr_iter],
                            "sides": [sorted(prev2_sides), sorted(curr_sides)],
                            "reason": "alternating_round_ping_pong",
                        }
                    )

    # Check 3: Score seesaw across 2 consecutive transitions
    score_seesaw = False
    if has_three_consecutive:
        s0 = all_verdicts[-3].get("scores", {})
        s1 = all_verdicts[-2].get("scores", {})
        s2 = all_verdicts[-1].get("scores", {})
        dv1 = float(s1.get("redteam_viability", 0)) - float(s0.get("redteam_viability", 0))
        dp1 = float(s1.get("persona_acceptance", 0)) - float(s0.get("persona_acceptance", 0))
        dv2 = float(s2.get("redteam_viability", 0)) - float(s1.get("redteam_viability", 0))
        dp2 = float(s2.get("persona_acceptance", 0)) - float(s1.get("persona_acceptance", 0))
        if (dv1 * dp1 < 0) and (dv2 * dp2 < 0) and (dv1 * dv2 < 0) and (dp1 * dp2 < 0):
            score_seesaw = True

    detected = bool(ping_pong_targets) or score_seesaw
    if detected:
        names = ", ".join(p["target_section"] for p in ping_pong_targets)
        if names and score_seesaw:
            rec = (
                f"Oscillation detected (target ping-pong on [{names}] + viability/persona score seesaw). "
                "Freeze oscillating sections or finalize at the High-Water Mark draft."
            )
        elif names:
            rec = (
                f"Ping-pong oscillation detected on [{names}]. "
                "Escalate to human arbiter or freeze section and evaluate High-Water Mark."
            )
        else:
            rec = (
                "Viability/Persona score seesaw detected across consecutive rounds. "
                "Stop blind patching and inspect High-Water Mark."
            )
    else:
        rec = "No oscillation detected."

    return {
        "oscillation_detected": detected,
        "ping_pong_targets": ping_pong_targets,
        "score_seesaw": score_seesaw,
        "recommendation": rec,
    }


def _is_droppable_defensive_bloat(item: Mapping[str, Any], bloat_warning_count: int) -> bool:
    """Determine whether a Red Team MAJOR item may be auto-dropped as defensive bloat.

    Strict safety rule:
    - NEVER drop items tagged ``is_hard_security_boundary=True``.
    - NEVER auto-drop ``SECURITY_OR_RELIABILITY`` or ``HIDDEN_COST_OR_COMPLEXITY``
      findings when ``is_defensive_bloat`` is False or omitted!
    - ONLY drop when Persona reported >= 2 defensive bloat warnings AND the item is
      explicitly tagged ``is_defensive_bloat is True``.
    """
    if bloat_warning_count < 2:
        return False
    if item.get("is_hard_security_boundary") is True:
        return False
    return item.get("is_defensive_bloat") is True


def evaluate_triage_gate(
    anchor: Mapping[str, Any],
    redteam_res: Mapping[str, Any],
    persona_res: Mapping[str, Any],
    iteration: int = 1,
    history_verdicts: Optional[Sequence[Mapping[str, Any]]] = None,
    draft_text: Optional[str] = None,
    max_persona_majors: int = 3,
    max_redteam_majors: int = 3,
) -> Dict[str, Any]:
    """Run deterministic convergence evaluation, fair patch triage, and oscillation check."""
    criteria = anchor.get("convergence_criteria", {})
    min_v_score = int(criteria.get("min_viability_score", 82))
    min_p_score = int(criteria.get("min_persona_acceptance_score", 82))
    max_crit = int(criteria.get("max_critical_issues", 0))
    require_adopt = bool(criteria.get("require_immediate_adoption", True))

    v_score = int(redteam_res.get("viability_score", 0))
    p_score = int(persona_res.get("acceptance_score", 0))
    would_adopt = bool(persona_res.get("would_adopt_immediately", True))

    rt_vectors = list(redteam_res.get("attack_vectors", []))
    pr_points = list(persona_res.get("rejection_points", []))

    crit_rt = [x for x in rt_vectors if x.get("severity") == "CRITICAL"]
    crit_pr = [x for x in pr_points if x.get("severity") == "CRITICAL"]

    anchors_intact, anchor_violations = check_immutable_anchors(
        anchor, redteam_res, persona_res, draft_text=draft_text
    )

    advisory_warnings: List[str] = []
    if not would_adopt and not require_adopt:
        advisory_warnings.append(
            "Advisory: Persona would_adopt_immediately is False (non-blocking per anchor criteria)."
        )

    adopt_gate_ok = would_adopt or (not require_adopt)
    converged = (
        anchors_intact
        and len(crit_rt) <= max_crit
        and len(crit_pr) <= max_crit
        and v_score >= min_v_score
        and p_score >= min_p_score
        and adopt_gate_ok
    )

    if converged:
        reason = (
            f"CONVERGED at Iteration {iteration}: immutable anchors intact, "
            f"{len(crit_rt)} Red Team CRITICAL and {len(crit_pr)} Persona CRITICAL (<= {max_crit}), "
            f"Red Team Viability ({v_score} >= {min_v_score}), "
            f"Persona Acceptance ({p_score} >= {min_p_score}), "
            f"would_adopt_immediately={would_adopt}."
        )
    else:
        reasons: List[str] = []
        if not anchors_intact:
            reasons.append(f"Immutable anchors violated ({len(anchor_violations)} issue(s))")
        if len(crit_rt) > max_crit:
            reasons.append(f"Red Team found {len(crit_rt)} CRITICAL issue(s)")
        if len(crit_pr) > max_crit:
            reasons.append(f"Persona found {len(crit_pr)} CRITICAL rejection trigger(s)")
        if v_score < min_v_score:
            reasons.append(f"Viability score {v_score} < target {min_v_score}")
        if p_score < min_p_score:
            reasons.append(f"Persona acceptance {p_score} < target {min_p_score}")
        if not adopt_gate_ok:
            reasons.append("Persona would_adopt_immediately is False")
        reason = "NEEDS SYNTHESIS: " + "; ".join(reasons)

    approved_patches: List[Dict[str, str]] = []
    dropped_critiques: List[Dict[str, str]] = []
    conflict_resolutions: List[Dict[str, str]] = []

    bloat_warnings = persona_res.get("over_engineered_bloat_to_cut", []) or []
    bloat_count = len(bloat_warnings)

    # ------------------------------------------------------------------
    # PASS 1: P0 DEALBREAKERS (Anchor restorations + BOTH sides' CRITICALs)
    # ------------------------------------------------------------------
    for idx, viol in enumerate(anchor_violations):
        approved_patches.append(
            {
                "source_id": f"ANCHOR-{idx + 1:02d} (Immutable Anchor Violation)",
                "priority": "P0_DEALBREAKER",
                "target_section": "Immutable Anchors",
                "exact_directive": f"[IMMUTABLE ANCHOR VIOLATION] Restore invariant: {viol}",
            }
        )

    persona_majors_eligible: List[Dict[str, str]] = []
    for item in pr_points:
        sev = item.get("severity", "MINOR")
        pid = str(item.get("id", "PR-XX"))
        target = str(item.get("trigger_section", "General"))
        if sev == "CRITICAL":
            approved_patches.append(
                {
                    "source_id": f"{pid} (Persona CRITICAL)",
                    "priority": "P0_DEALBREAKER",
                    "target_section": target,
                    "exact_directive": (
                        f"[BENEFICIARY DEALBREAKER] Complaint: {item.get('persona_complaint', '')} "
                        f"-> Fix: {item.get('simplification_demand', '')}"
                    ),
                }
            )
        elif sev == "MAJOR":
            persona_majors_eligible.append(
                {
                    "source_id": f"{pid} (Persona MAJOR)",
                    "priority": "P1_HIGH_VALUE",
                    "target_section": target,
                    "exact_directive": f"[BENEFICIARY USABILITY] {item.get('simplification_demand', '')}",
                }
            )
        else:
            dropped_critiques.append(
                {
                    "source_id": pid,
                    "drop_reason": f"Dropped {sev} persona nitpick to prevent scope creep and preserve focus.",
                }
            )

    redteam_security_exempt: List[Dict[str, str]] = []
    redteam_majors_eligible: List[Dict[str, str]] = []
    for item in rt_vectors:
        sev = item.get("severity", "MINOR")
        rid = str(item.get("id", "RT-XX"))
        cat = str(item.get("category", ""))
        target = str(item.get("target_quote_or_section", "General"))
        remediation = str(item.get("concrete_remediation", ""))

        if sev == "CRITICAL":
            approved_patches.append(
                {
                    "source_id": f"{rid} (RedTeam CRITICAL - {cat})",
                    "priority": "P0_DEALBREAKER",
                    "target_section": target,
                    "exact_directive": (
                        f"[CRITICAL FAILURE MITIGATION] Failure: {item.get('failure_scenario', '')} "
                        f"-> Minimal-complexity fix (do not increase user friction): {remediation}"
                    ),
                }
            )
        elif sev == "MAJOR":
            if _is_droppable_defensive_bloat(item, bloat_count):
                dropped_critiques.append(
                    {
                        "source_id": rid,
                        "drop_reason": (
                            "Triaged out: Persona reported defensive over-engineering bloat and "
                            "Red Team item was explicitly tagged is_defensive_bloat=True."
                        ),
                    }
                )
                conflict_resolutions.append(
                    {
                        "conflict_summary": f"Red Team ({rid}) flagged as defensive bloat vs Persona bloat warnings.",
                        "winning_side": "PERSONA_USABILITY",
                        "resolution_rule_applied": (
                            "Rule #2: Explicitly tagged non-critical defensive bloat yields to Beneficiary Usability "
                            "(unflagged security/reliability and cost/budget findings remain protected)."
                        ),
                    }
                )
            else:
                is_sec_exempt = (
                    item.get("is_hard_security_boundary") is True
                    or (cat == "SECURITY_OR_RELIABILITY" and item.get("is_defensive_bloat") is not True)
                )
                if (
                    bloat_count >= 2
                    and cat == "SECURITY_OR_RELIABILITY"
                    and item.get("is_hard_security_boundary") is not True
                ):
                    advisory_warnings.append(
                        f"[HUMAN_REVIEW_REQUIRED] Preserved unflagged SECURITY_OR_RELIABILITY finding {rid} "
                        f"at '{target}' despite {bloat_count} Persona bloat warnings (never auto-dropped)."
                    )
                patch_entry = {
                    "source_id": f"{rid} (RedTeam MAJOR - {cat})",
                    "priority": "P1_HIGH_VALUE",
                    "target_section": target,
                    "exact_directive": (
                        f"[VIABILITY REMEDIATION] {remediation} "
                        "(without adding unnecessary user-facing friction steps)"
                    ),
                }
                if is_sec_exempt:
                    redteam_security_exempt.append(patch_entry)
                else:
                    redteam_majors_eligible.append(patch_entry)
        else:
            dropped_critiques.append(
                {
                    "source_id": rid,
                    "drop_reason": "MINOR Red Team critique dropped by Harness Triage Gate to avoid over-engineering.",
                }
            )

    # ------------------------------------------------------------------
    # PASS 2: BALANCED / INTERLEAVED P1 MAJOR SLOTS (No side starves the other!)
    # Security-exempt MAJORs (is_hard_security_boundary=True or preserved unflagged
    # SECURITY_OR_RELIABILITY) are NEVER dropped by the top-N RedTeam cap.
    # ------------------------------------------------------------------
    kept_pr = persona_majors_eligible[: max(0, max_persona_majors)]
    overflow_pr = persona_majors_eligible[max(0, max_persona_majors) :]
    kept_rt_regular = redteam_majors_eligible[: max(0, max_redteam_majors)]
    overflow_rt = redteam_majors_eligible[max(0, max_redteam_majors) :]
    kept_rt = redteam_security_exempt + kept_rt_regular

    max_len = max(len(kept_pr), len(kept_rt))
    for i in range(max_len):
        if i < len(kept_pr):
            approved_patches.append(kept_pr[i])
        if i < len(kept_rt):
            approved_patches.append(kept_rt[i])

    for extra in overflow_pr:
        dropped_critiques.append(
            {
                "source_id": extra["source_id"],
                "drop_reason": (
                    f"Per-side Persona MAJOR cap ({max_persona_majors}) reached; "
                    "deferred to preserve balanced Red Team patch slots."
                ),
            }
        )
    for extra in overflow_rt:
        dropped_critiques.append(
            {
                "source_id": extra["source_id"],
                "drop_reason": (
                    f"Per-side Red Team MAJOR cap ({max_redteam_majors}) reached; "
                    "deferred to prevent thrashing."
                ),
            }
        )

    combined = compute_combined_score(
        redteam_viability=v_score,
        persona_acceptance=p_score,
        critical_redteam_count=len(crit_rt),
        critical_persona_count=len(crit_pr),
        would_adopt_immediately=would_adopt,
        immutable_anchors_intact=anchors_intact,
    )

    verdict: Dict[str, Any] = {
        "iteration": int(iteration),
        "converged": converged,
        "convergence_reason": reason,
        "scores": {
            "redteam_viability": v_score,
            "persona_acceptance": p_score,
            "critical_redteam_count": len(crit_rt),
            "critical_persona_count": len(crit_pr),
            "would_adopt_immediately": would_adopt,
            "combined_score": combined,
        },
        "combined_score": combined,
        "conflict_resolutions": conflict_resolutions,
        "approved_patches": approved_patches,
        "dropped_critiques": dropped_critiques,
        "immutable_anchors_intact": anchors_intact,
        "anchor_violations": anchor_violations,
        "advisory_warnings": advisory_warnings,
    }

    osc = detect_oscillation(history_verdicts or [], verdict)
    verdict["oscillation_detected"] = osc["oscillation_detected"]
    verdict["oscillation_details"] = osc
    if osc["oscillation_detected"]:
        verdict["advisory_warnings"].append(osc["recommendation"])

    return verdict


# Backward-friendly alias
run_triage_gate = evaluate_triage_gate
