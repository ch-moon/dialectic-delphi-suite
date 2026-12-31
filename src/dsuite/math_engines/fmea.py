"""FMEA (Official AIAG-VDA 2019 1st Edition Action Priority & legacy RPN) deterministic engine.

Implements the exact published AIAG & VDA FMEA Handbook (1st Edition, June 2019)
Action Priority (AP) lookup table for DFMEA and PFMEA across all 1,000 (S, O, D)
combinations, eliminating the legacy RPN trap where high-severity failures are
masked by low-severity, higher-product annoyances.
"""

from __future__ import annotations

import difflib
import math
import re
import statistics
from typing import Any, Dict, List, Mapping, Optional, Sequence

from dsuite.math_engines._units import (
    NUM_CORE_PATTERN,
    extract_canonical_numbers,
    extract_case_sensitive_units,
    normalize_math_text,
    translate_math_unicode,
)

AP_ORDER: Dict[str, int] = {"H": 0, "M": 1, "L": 2}

# Official AIAG & VDA FMEA Handbook (1st Edition, June 2019)
# "Action Priority (AP) for DFMEA and PFMEA" — identical for DFMEA and PFMEA.
# Band axes:
#   Severity (S):   "9-10", "7-8", "4-6", "2-3", "1"
#   Occurrence (O): "8-10", "6-7", "4-5", "2-3", "1"
#   Detection (D):  "7-10", "5-6", "2-4", "1"
AIAG_VDA_2019_AP_TABLE: Dict[str, Dict[str, Dict[str, str]]] = {
    "9-10": {
        "8-10": {"7-10": "H", "5-6": "H", "2-4": "H", "1": "H"},
        "6-7":  {"7-10": "H", "5-6": "H", "2-4": "H", "1": "H"},
        "4-5":  {"7-10": "H", "5-6": "H", "2-4": "H", "1": "M"},
        "2-3":  {"7-10": "H", "5-6": "M", "2-4": "L", "1": "L"},
        "1":    {"7-10": "L", "5-6": "L", "2-4": "L", "1": "L"},
    },
    "7-8": {
        "8-10": {"7-10": "H", "5-6": "H", "2-4": "H", "1": "H"},
        "6-7":  {"7-10": "H", "5-6": "H", "2-4": "H", "1": "M"},
        "4-5":  {"7-10": "H", "5-6": "M", "2-4": "M", "1": "M"},
        "2-3":  {"7-10": "M", "5-6": "M", "2-4": "L", "1": "L"},
        "1":    {"7-10": "L", "5-6": "L", "2-4": "L", "1": "L"},
    },
    "4-6": {
        "8-10": {"7-10": "H", "5-6": "H", "2-4": "M", "1": "M"},
        "6-7":  {"7-10": "M", "5-6": "M", "2-4": "M", "1": "L"},
        "4-5":  {"7-10": "M", "5-6": "L", "2-4": "L", "1": "L"},
        "2-3":  {"7-10": "L", "5-6": "L", "2-4": "L", "1": "L"},
        "1":    {"7-10": "L", "5-6": "L", "2-4": "L", "1": "L"},
    },
    "2-3": {
        "8-10": {"7-10": "M", "5-6": "M", "2-4": "L", "1": "L"},
        "6-7":  {"7-10": "L", "5-6": "L", "2-4": "L", "1": "L"},
        "4-5":  {"7-10": "L", "5-6": "L", "2-4": "L", "1": "L"},
        "2-3":  {"7-10": "L", "5-6": "L", "2-4": "L", "1": "L"},
        "1":    {"7-10": "L", "5-6": "L", "2-4": "L", "1": "L"},
    },
    "1": {
        "8-10": {"7-10": "L", "5-6": "L", "2-4": "L", "1": "L"},
        "6-7":  {"7-10": "L", "5-6": "L", "2-4": "L", "1": "L"},
        "4-5":  {"7-10": "L", "5-6": "L", "2-4": "L", "1": "L"},
        "2-3":  {"7-10": "L", "5-6": "L", "2-4": "L", "1": "L"},
        "1":    {"7-10": "L", "5-6": "L", "2-4": "L", "1": "L"},
    },
}

_CMP_OP_RE = re.compile(r"(<=|>=|!=|==|[<>=])")
# Only canonicalize prose comparison words ("over", "under", "above", "below", "at least", etc.)
# when immediately followed by a numeric literal so ordinary English prepositions like
# "Refresh token race under peak load" are NEVER turned into `<`.
_FOLLOWED_BY_NUM = rf"(?=\s*[+\-−]?{NUM_CORE_PATTERN})"
_PROSE_CMP_SUBS: Sequence[tuple[re.Pattern[str], str]] = (
    (re.compile(rf"(?<![A-Za-z0-9])(?:greater\s+than\s+or\s+equal\s+to|at\s+least|no\s+less\s+than){_FOLLOWED_BY_NUM}", re.IGNORECASE), " >= "),
    (re.compile(rf"(?<![A-Za-z0-9])(?:less\s+than\s+or\s+equal\s+to|at\s+most|no\s+more\s+than){_FOLLOWED_BY_NUM}", re.IGNORECASE), " <= "),
    (re.compile(rf"(?<![A-Za-z0-9])(?:greater\s+than|more\s+than|exceeds|exceeding|above|over){_FOLLOWED_BY_NUM}", re.IGNORECASE), " > "),
    (re.compile(rf"(?<![A-Za-z0-9])(?:less\s+than|fewer\s+than|below|under){_FOLLOWED_BY_NUM}", re.IGNORECASE), " < "),
)
_NEGATION_EN_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:not|no|never|without|cannot|can't|won't|don't|doesn't|isn't|aren't|lack|lacks|lacked|lacking|missing|absent|none)(?![A-Za-z0-9])",
    flags=re.IGNORECASE,
)
_NEGATION_KO_RE = re.compile(r"(?<![가-힣])안(?![가-힣])|안\s*(?:됨|함|되)|(?<![가-힣])미(?=[가-힣])|없")
_FMEA_STOP_TOKENS: frozenset[str] = frozenset({
    "a", "an", "the", "of", "in", "on", "to", "for", "or", "and", "by", "with", "at", "is", "are", "be",
    "failure", "error", "issue", "bug", "risk", "problem", "fault", "mode", "defect",
})


def _validate_sod(name: str, val: Any) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{name} must be an integer in 1..10, got {val!r} ({type(val).__name__})")
    if not (1 <= val <= 10):
        raise ValueError(f"{name} must be in 1..10, got {val}")
    return val


def _severity_band(s: int) -> str:
    if s >= 9:
        return "9-10"
    if s >= 7:
        return "7-8"
    if s >= 4:
        return "4-6"
    if s >= 2:
        return "2-3"
    return "1"


def _occurrence_band(o: int) -> str:
    if o >= 8:
        return "8-10"
    if o >= 6:
        return "6-7"
    if o >= 4:
        return "4-5"
    if o >= 2:
        return "2-3"
    return "1"


def _detection_band(d: int) -> str:
    if d >= 7:
        return "7-10"
    if d >= 5:
        return "5-6"
    if d >= 2:
        return "2-4"
    return "1"


def fmea_rpn(s: int, o: int, d: int) -> int:
    """Compute legacy Risk Priority Number (S * O * D) as a secondary tiebreaker only."""
    sv = _validate_sod("S", s)
    ov = _validate_sod("O", o)
    dv = _validate_sod("D", d)
    return sv * ov * dv


def fmea_action_priority(s: int, o: int, d: int) -> str:
    """Return the exact official AIAG-VDA (2019, 1st Ed.) FMEA Action Priority ('H', 'M', or 'L').

    Looks up the validated (S, O, D) tuple directly in ``AIAG_VDA_2019_AP_TABLE``.
    """
    sv = _validate_sod("S", s)
    ov = _validate_sod("O", o)
    dv = _validate_sod("D", d)
    return AIAG_VDA_2019_AP_TABLE[_severity_band(sv)][_occurrence_band(ov)][_detection_band(dv)]


def _extract_rating_list(row: Mapping[str, Any], keys: Sequence[str], name: str) -> List[int]:
    """Extract and strictly validate integer S/O/D rating(s) WITHOUT coercive int() casting."""
    for key in keys:
        if key in row and row[key] is not None:
            raw = row[key]
            if isinstance(raw, (list, tuple)):
                if not raw:
                    raise ValueError(f"Empty rating list for {name}")
                return [_validate_sod(name, x) for x in raw]
            return [_validate_sod(name, raw)]
    raise KeyError(f"Missing {name} rating in FMEA row: {dict(row)}")


def _round_half_up_clamped(val: float) -> int:
    return min(10, max(1, int(math.floor(val + 0.5))))


def _aggregate_severity(values: Sequence[int], policy: str) -> int:
    ordered = sorted(values)
    if policy == "max":
        return ordered[-1]
    if policy == "upper_quartile":
        idx = int(math.ceil(0.75 * (len(ordered) - 1)))
        return ordered[idx]
    raise ValueError(f"severity_policy must be 'max' or 'upper_quartile', got {policy!r}")


def _canonicalize_prose_comparisons(text: str) -> str:
    out = translate_math_unicode(text).strip()
    for pat, repl in _PROSE_CMP_SUBS:
        out = pat.sub(repl, out)
    return out


def _normalize_failure_mode_name(name: str) -> str:
    translated = _canonicalize_prose_comparisons(name)
    return normalize_math_text(translated)


def _extract_si_units(text: str) -> List[str]:
    return extract_case_sensitive_units(text)


def _has_negation(text: str) -> bool:
    return bool(_NEGATION_EN_RE.search(text) or _NEGATION_KO_RE.search(text))


def fmea_names_compatible(canonical_name: str, submitted_name: str) -> bool:
    """Return True if ``submitted_name`` plausibly describes the same failure mode as ``canonical_name``.

    Guards against silent semantic merges across:
    - Signed decimal, leading-dot (``.5`` vs ``5``), and scientific numeric mismatches
      (``1e3`` vs ``1e6``, ``0.05`` vs ``0.5``, ``-10`` vs ``10``), including one-sided
      numeric omissions
    - Comparison operator or negation polarity inversions (canonicalizing prose comparison
      synonyms like ``over``/``under``/``at least`` ONLY when followed by a number)
    - Case-sensitive SI/physical unit mismatches (``MW`` vs ``mW``, ``MΩ`` vs ``mΩ``,
      ``MWh`` vs ``mWh``, ``kB`` vs ``kb``, including Hangul-glued units)
    - Unrelated descriptions (e.g. ``"Data loss"`` vs ``"Display typo"``)
    """
    raw_a_str = _canonicalize_prose_comparisons(canonical_name)
    raw_b_str = _canonicalize_prose_comparisons(submitted_name)
    norm_a = _normalize_failure_mode_name(raw_a_str)
    norm_b = _normalize_failure_mode_name(raw_b_str)
    if not norm_a and not norm_b:
        return True
    if not norm_a or not norm_b:
        return False

    # 1. Signed decimal / leading-dot / scientific numeric guard from RAW text
    #    (".5" != "5", "1e3" != "1e6", "0.05" != "0.5", "-10" != "10").
    #    When only ONE side has numbers, reject if that side carries a quantitative
    #    threshold/measurement (comparison operator, unit, decimal, negative, or scientific)
    #    while still allowing benign ordinal label drops like "Unreviewed Stage 2 escalation"
    #    -> "Unreviewed escalation".
    nums_a = extract_canonical_numbers(raw_a_str)
    nums_b = extract_canonical_numbers(raw_b_str)
    cmp_a = _CMP_OP_RE.findall(norm_a)
    cmp_b = _CMP_OP_RE.findall(norm_b)
    si_a = _extract_si_units(raw_a_str)
    si_b = _extract_si_units(raw_b_str)
    if nums_a and nums_b:
        if nums_a != nums_b:
            return False
    elif nums_a or nums_b:
        has_quant_context = bool(
            cmp_a or cmp_b or si_a or si_b or "%" in raw_a_str or "%" in raw_b_str
            or any(isinstance(n, str) or n < 0 or (n != int(n)) for n in (nums_a or nums_b))
        )
        if has_quant_context:
            return False

    # 2. Comparison operator guard (including numeric-context prose synonyms: over 200 -> > 200)
    if (cmp_a or cmp_b) and cmp_a != cmp_b:
        return False

    # 3. Negation polarity guard ("not", "no", "never", "without", "안", "미", "없")
    if _has_negation(raw_a_str) != _has_negation(raw_b_str):
        return False

    # 4. Case-sensitive SI/physical unit guard ("MW" != "mW", "MΩ" != "mΩ", "MWh" != "mWh", incl. Hangul-glued)
    if (si_a or si_b) and si_a != si_b:
        return False

    if norm_a == norm_b:
        return True

    # Direct normalized word-bounded substring containment for sufficiently specific phrases
    shorter, longer = (norm_a, norm_b) if len(norm_a) <= len(norm_b) else (norm_b, norm_a)
    if len(shorter) >= 4 and re.search(rf"(?<!\w){re.escape(shorter)}(?!\w)", longer):
        return True

    raw_a = {t for t in norm_a.split(" ") if t}
    raw_b = {t for t in norm_b.split(" ") if t}
    toks_a = {t for t in raw_a if t not in _FMEA_STOP_TOKENS and len(t) >= 2} or raw_a
    toks_b = {t for t in raw_b if t not in _FMEA_STOP_TOKENS and len(t) >= 2} or raw_b

    overlap = toks_a & toks_b
    if not overlap:
        return False
    overlap_ratio = len(overlap) / min(len(toks_a), len(toks_b))
    return overlap_ratio >= 0.5


def fmea_matches_other_canonical(
    fm_id: str,
    submitted_name: str,
    canonical_names: Optional[Mapping[str, str]],
) -> Optional[str]:
    """Return another canonical ID if ``submitted_name`` matches or swaps onto a different ID's standard name.

    Prevents silent H->L misclassifications when an evaluator swaps rows across two similarly
    phrased failure modes (e.g. ``복구에 3일 소요`` vs ``복구에 3시간 소요``, ``30분`` vs ``30초``,
    ``billion`` vs ``million``, ``primary`` vs ``replica``).
    """
    if not canonical_names or fm_id not in canonical_names or not submitted_name:
        return None
    own_canon = str(canonical_names[fm_id]).strip()
    own_norm = _normalize_failure_mode_name(own_canon)
    sub_norm = _normalize_failure_mode_name(submitted_name)
    if not sub_norm or sub_norm == own_norm:
        return None

    own_toks = {t for t in own_norm.split(" ") if t}
    sub_toks = {t for t in sub_norm.split(" ") if t}
    own_sim = difflib.SequenceMatcher(None, sub_norm, own_norm).ratio()

    for other_id, other_raw in canonical_names.items():
        if other_id == fm_id:
            continue
        other_canon = str(other_raw).strip()
        other_norm = _normalize_failure_mode_name(other_canon)
        if not other_norm or other_norm == own_norm:
            continue
        if sub_norm == other_norm:
            return other_id
        if fmea_names_compatible(other_canon, submitted_name):
            other_toks = {t for t in other_norm.split(" ") if t}
            other_only = other_toks - own_toks
            own_only = own_toks - other_toks
            if other_only and (sub_toks & other_only) and not (sub_toks & own_only):
                return other_id
            other_sim = difflib.SequenceMatcher(None, sub_norm, other_norm).ratio()
            if other_sim > own_sim + 1e-9:
                return other_id
    return None


def _extract_evaluator_id(row: Mapping[str, Any]) -> Optional[str]:
    for key in ("evaluator_id", "expert_id", "expert", "provider"):
        val = row.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def fmea_aggregate_ratings(
    expert_rows: Sequence[Mapping[str, Any]],
    severity_policy: str = "max",
    expected_ids: Optional[Sequence[str]] = None,
    strict_names: bool = True,
    canonical_names: Optional[Mapping[str, str]] = None,
) -> List[Dict[str, Any]]:
    """Aggregate independent multi-expert FMEA ratings and sort by AP (H>M>L), S, RPN.

    Uses conservative Severity aggregation (``max`` by default, or ``upper_quartile``)
    and median Occurrence / Detection so catastrophic risks are never averaged away.

    Hardening invariants:
    - Rejects non-integer S/O/D inputs (``bool``, ``float``, strings) via strict validation.
    - When ``strict_names=True`` (default), verifies failure mode descriptions via
      ``fmea_names_compatible()`` against ``canonical_names`` (when supplied) and across
      rows sharing the same ID, raising ``ValueError`` on incompatible descriptions.
    - When ``expected_ids`` is supplied, validates exact canonical ID coverage (no
      unexpected IDs, no missing IDs, and per-evaluator complete unique coverage when
      evaluator IDs are present on rows).
    """
    if severity_policy not in ("max", "upper_quartile"):
        raise ValueError(f"severity_policy must be 'max' or 'upper_quartile', got {severity_policy!r}")

    expected_set: Optional[set[str]] = None
    if expected_ids is not None:
        cleaned_expected = [str(eid).strip() for eid in expected_ids]
        if any(not eid for eid in cleaned_expected):
            raise ValueError("expected_ids must contain non-empty strings")
        if len(set(cleaned_expected)) != len(cleaned_expected):
            raise ValueError("expected_ids must not contain duplicates")
        expected_set = set(cleaned_expected)

    if not expert_rows:
        if expected_set:
            raise ValueError(f"Missing expected failure mode IDs: {sorted(expected_set)}")
        return []

    grouped: Dict[str, Dict[str, Any]] = {}
    order_keys: List[str] = []
    evaluator_seen_ids: Dict[str, set[str]] = {}

    for idx, row in enumerate(expert_rows):
        fm_id = str(row.get("id") or row.get("failure_mode_id") or "").strip()
        raw_fm_name = str(row.get("failure_mode") or "").strip()
        canon_name = str(canonical_names[fm_id]).strip() if (canonical_names and fm_id in canonical_names) else ""
        fm_name = canon_name or raw_fm_name or fm_id or f"FM-{idx + 1:02d}"

        if expected_set is not None:
            if not fm_id:
                raise ValueError(f"Row {idx} missing required canonical failure mode ID")
            if fm_id not in expected_set:
                raise ValueError(
                    f"Unexpected failure mode ID {fm_id!r}; expected subset of {sorted(expected_set)}"
                )

        if strict_names and canon_name and raw_fm_name:
            swapped_id = fmea_matches_other_canonical(fm_id, raw_fm_name, canonical_names)
            if swapped_id is not None:
                raise ValueError(
                    f"Failure mode ID {fm_id!r} description {raw_fm_name!r} matches different "
                    f"canonical ID {swapped_id!r} ({canonical_names[swapped_id]!r}) instead of "
                    f"{fm_id!r} ({canon_name!r}); refusing swapped row."
                )
            if not fmea_names_compatible(canon_name, raw_fm_name):
                raise ValueError(
                    f"Failure mode ID {fm_id!r} description mismatch: "
                    f"canonical {canon_name!r} vs submitted {raw_fm_name!r}"
                )

        group_key = fm_id if fm_id else fm_name.lower()

        eval_id = _extract_evaluator_id(row)
        if eval_id is not None:
            seen = evaluator_seen_ids.setdefault(eval_id, set())
            if group_key in seen:
                raise ValueError(
                    f"Evaluator {eval_id!r} submitted duplicate rating for failure mode {group_key!r}"
                )
            seen.add(group_key)

        s_vals = _extract_rating_list(row, ("S", "s", "severity", "S_ratings"), "S")
        o_vals = _extract_rating_list(row, ("O", "o", "occurrence", "O_ratings"), "O")
        d_vals = _extract_rating_list(row, ("D", "d", "detection", "D_ratings"), "D")

        norm_name = _normalize_failure_mode_name(raw_fm_name) if raw_fm_name else ""

        if group_key not in grouped:
            order_keys.append(group_key)
            grouped[group_key] = {
                "id": fm_id or f"FM-{len(order_keys):02d}",
                "failure_mode": fm_name,
                "norm_failure_mode": _normalize_failure_mode_name(canon_name) if canon_name else norm_name,
                "effect": str(row.get("effect", "")),
                "cause": str(row.get("cause", "")),
                "recommended_actions": [],
                "s_vals": [],
                "o_vals": [],
                "d_vals": [],
            }
        else:
            bucket = grouped[group_key]
            if strict_names and norm_name:
                if bucket["norm_failure_mode"] and not fmea_names_compatible(bucket["failure_mode"], raw_fm_name):
                    raise ValueError(
                        f"Failure mode ID {bucket['id']!r} has conflicting failure_mode names: "
                        f"{bucket['failure_mode']!r} vs {raw_fm_name!r}"
                    )
                if not bucket["norm_failure_mode"]:
                    bucket["failure_mode"] = raw_fm_name
                    bucket["norm_failure_mode"] = norm_name

        bucket = grouped[group_key]
        bucket["s_vals"].extend(s_vals)
        bucket["o_vals"].extend(o_vals)
        bucket["d_vals"].extend(d_vals)
        if not bucket["effect"] and row.get("effect"):
            bucket["effect"] = str(row["effect"])
        if not bucket["cause"] and row.get("cause"):
            bucket["cause"] = str(row["cause"])
        act = row.get("recommended_action")
        if isinstance(act, str) and act.strip() and act.strip() not in bucket["recommended_actions"]:
            bucket["recommended_actions"].append(act.strip())

    if expected_set is not None:
        missing_global = sorted(expected_set - set(grouped.keys()))
        if missing_global:
            raise ValueError(f"Missing expected failure mode IDs: {missing_global}")
        for eval_id, seen in evaluator_seen_ids.items():
            missing_eval = sorted(expected_set - seen)
            if missing_eval:
                raise ValueError(
                    f"Evaluator {eval_id!r} omitted expected failure mode IDs: {missing_eval}"
                )

    results: List[Dict[str, Any]] = []
    for key in order_keys:
        b = grouped[key]
        agg_s = _aggregate_severity(b["s_vals"], severity_policy)
        agg_o = _round_half_up_clamped(statistics.median(b["o_vals"]))
        agg_d = _round_half_up_clamped(statistics.median(b["d_vals"]))
        rpn = fmea_rpn(agg_s, agg_o, agg_d)
        ap = fmea_action_priority(agg_s, agg_o, agg_d)
        results.append(
            {
                "id": b["id"],
                "failure_mode": b["failure_mode"],
                "effect": b["effect"],
                "cause": b["cause"],
                "S": agg_s,
                "O": agg_o,
                "D": agg_d,
                "rpn": rpn,
                "action_priority": ap,
                "severity_policy": severity_policy,
                "rating_count": len(b["s_vals"]),
                "s_spread": max(b["s_vals"]) - min(b["s_vals"]),
                "recommended_actions": b["recommended_actions"],
            }
        )

    results.sort(
        key=lambda r: (
            AP_ORDER[r["action_priority"]],
            -r["S"],
            -r["rpn"],
            -r["O"],
            -r["D"],
            r["id"],
        )
    )
    return results
