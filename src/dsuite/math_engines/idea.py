"""IDEA Protocol (Hemming, Burgman & Hanea, 2018) deterministic math engine.

Implements 4-point credible-interval linear standardization (default 80% CI) with
monotonic clamp projection, mathematical aggregation (mean, median, trimmed mean, IQR),
unit-consistency enforcement, and Round 1 -> Round 2 shift/convergence deltas.
"""

from __future__ import annotations

import math
import statistics
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple


def _to_finite_float(name: str, val: Any) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {val!r}")
    f = float(val)
    if not math.isfinite(f):
        raise ValueError(f"{name} must be finite, got {val!r}")
    return f


def idea_standardize_interval(
    low: float,
    best: float,
    high: float,
    confidence_pct: float,
    target_ci_pct: float = 80.0,
    min_clamp: Optional[float] = None,
    max_clamp: Optional[float] = None,
) -> Tuple[float, float, float]:
    """Linearly rescale a 4-point estimate [low, best, high] to ``target_ci_pct`` (default 80%).

    Formula (Hemming et al., 2018):
        std_low  = best - (best - low)  * (target_ci_pct / confidence_pct)
        std_high = best + (high - best) * (target_ci_pct / confidence_pct)

    When ``min_clamp`` and/or ``max_clamp`` are provided, all three standardized values
    ``(std_low, best, std_high)`` are monotonically projected into ``[min_clamp, max_clamp]``
    so ``std_low <= best <= std_high`` and non-negative interval width ALWAYS hold.
    """
    lo = _to_finite_float("low", low)
    be = _to_finite_float("best", best)
    hi = _to_finite_float("high", high)
    conf = _to_finite_float("confidence_pct", confidence_pct)
    target = _to_finite_float("target_ci_pct", target_ci_pct)

    if not (lo <= be <= hi):
        raise ValueError(f"Expected low <= best <= high, got low={lo}, best={be}, high={hi}")
    if not (1.0 <= conf <= 99.9):
        raise ValueError(f"confidence_pct must be in [1.0, 99.9], got {conf}")
    if not (1.0 <= target <= 99.9):
        raise ValueError(f"target_ci_pct must be in [1.0, 99.9], got {target}")

    lo_c = _to_finite_float("min_clamp", min_clamp) if min_clamp is not None else None
    hi_c = _to_finite_float("max_clamp", max_clamp) if max_clamp is not None else None
    if lo_c is not None and hi_c is not None and lo_c > hi_c:
        raise ValueError(f"min_clamp ({lo_c}) cannot exceed max_clamp ({hi_c})")

    scale = target / conf
    std_low = be - (be - lo) * scale
    std_high = be + (hi - be) * scale

    if lo_c is not None:
        std_low = max(lo_c, std_low)
        be = max(lo_c, be)
        std_high = max(lo_c, std_high)
    if hi_c is not None:
        std_low = min(hi_c, std_low)
        be = min(hi_c, be)
        std_high = min(hi_c, std_high)
    return std_low, be, std_high


# Canonical case-insensitive normalization for full-word English/currency unit names
# (and '%'/'pct'). Short SI symbols (MW vs mW, kB vs kb, Ms vs ms) are strictly
# case-sensitive so magnitudes/units are NEVER conflated!
_PROSE_UNIT_ALIASES: Dict[str, str] = {
    "hour": "hour", "hours": "hour", "hr": "hour", "hrs": "hour",
    "day": "day", "days": "day",
    "week": "week", "weeks": "week",
    "month": "month", "months": "month",
    "year": "year", "years": "year",
    "minute": "minute", "minutes": "minute", "min": "minute", "mins": "minute",
    "second": "second", "seconds": "second", "sec": "second", "secs": "second",
    "usd": "USD", "dollar": "USD", "dollars": "USD", "$": "USD",
    "eur": "EUR", "euro": "EUR", "euros": "EUR", "€": "EUR",
    "krw": "KRW", "won": "KRW", "원": "KRW",
    "percent": "%", "percentage": "%", "pct": "%", "%": "%",
    "user": "user", "users": "user",
    "point": "point", "points": "point",
    "item": "item", "items": "item",
    "story": "story", "stories": "story",
    "ticket": "ticket", "tickets": "ticket",
    "bug": "bug", "bugs": "bug",
}


def normalize_idea_unit(unit: Any) -> str:
    """Canonical IDEA unit normalizer shared across math engine and runners.

    Normalizes full-word English/currency aliases (e.g. ``USD``/``usd``/``dollar``/``dollars``
    -> ``"USD"``, ``hours``/``hour`` -> ``"hour"``) while preserving exact case for
    SI symbols (``MW`` != ``mW``, ``kB`` != ``kb``, ``Ms`` != ``ms``).
    """
    if not isinstance(unit, str):
        return ""
    stripped = unit.strip()
    if not stripped:
        return ""
    lower = stripped.lower()
    if lower in _PROSE_UNIT_ALIASES:
        return _PROSE_UNIT_ALIASES[lower]
    return stripped


# Backward-compatible internal alias
_normalize_unit = normalize_idea_unit


def _extract_confidence(estimate: Mapping[str, Any]) -> float:
    if "confidence" in estimate:
        return _to_finite_float("confidence", estimate["confidence"])
    if "confidence_pct" in estimate:
        return _to_finite_float("confidence_pct", estimate["confidence_pct"])
    raise KeyError("Estimate dict must contain 'confidence' or 'confidence_pct'")


def idea_aggregate(
    estimates: Sequence[Mapping[str, Any]],
    target_ci_pct: float = 80.0,
    min_clamp: Optional[float] = None,
    max_clamp: Optional[float] = None,
    expected_unit: Optional[str] = None,
) -> Dict[str, Any]:
    """Mathematically aggregate standardized 4-point estimates.

    Returns ``agg_low_mean``, ``agg_best_mean``, ``agg_best_median``,
    ``agg_best_trimmed_mean``, ``agg_high_mean``, ``best_iqr``, ``target_ci_pct``,
    ``count``, and per-estimate ``standardized_estimates``.

    Unit validation preserves case for SI symbols (e.g. ``MW`` != ``mW``, ``kB`` != ``kb``,
    ``Ms`` != ``ms``) and rejects empty/whitespace or mismatched units whenever
    ``expected_unit`` is specified or estimates declare conflicting units.
    """
    if not estimates:
        raise ValueError("estimates must be non-empty")

    norm_expected_unit: Optional[str] = None
    if expected_unit is not None:
        norm_expected_unit = _normalize_unit(expected_unit)
        if not norm_expected_unit:
            raise ValueError(f"expected_unit must be a non-empty string, got {expected_unit!r}")
    seen_units: set[str] = set()
    saw_empty_explicit_unit = False

    lows: List[float] = []
    bests: List[float] = []
    highs: List[float] = []
    standardized: List[Dict[str, Any]] = []

    for idx, est in enumerate(estimates):
        has_unit_key = "unit" in est and est["unit"] is not None
        if has_unit_key:
            norm_u = _normalize_unit(est["unit"])
            if not norm_u:
                if norm_expected_unit is not None:
                    raise ValueError(
                        f"Estimate {idx} has empty/whitespace unit {est['unit']!r}; "
                        f"expected {expected_unit!r}"
                    )
                saw_empty_explicit_unit = True
            else:
                if norm_expected_unit is not None and norm_u != norm_expected_unit:
                    raise ValueError(
                        f"Estimate {idx} unit {est['unit']!r} does not match expected unit {expected_unit!r}"
                    )
                seen_units.add(norm_u)
        elif norm_expected_unit is not None:
            raise ValueError(f"Estimate {idx} missing required unit {expected_unit!r}")

        conf = _extract_confidence(est)
        sl, sb, sh = idea_standardize_interval(
            est["low"],
            est["best"],
            est["high"],
            conf,
            target_ci_pct=target_ci_pct,
            min_clamp=min_clamp,
            max_clamp=max_clamp,
        )
        lows.append(sl)
        bests.append(sb)
        highs.append(sh)
        standardized.append(
            {
                "expert_id": est.get("expert_id", f"expert_{idx + 1}"),
                "raw_confidence": conf,
                "std_low": round(sl, 4),
                "std_best": round(sb, 4),
                "std_high": round(sh, 4),
            }
        )

    if len(seen_units) > 1 or (saw_empty_explicit_unit and seen_units):
        raise ValueError(f"Conflicting or empty units across IDEA estimates: {sorted(seen_units)}")

    bests_sorted = sorted(bests)
    n = len(bests_sorted)
    if n >= 4:
        trimmed_mean = statistics.mean(bests_sorted[1:-1])
        quants = statistics.quantiles(bests_sorted, n=4)
        iqr = quants[2] - quants[0]
    elif n >= 2:
        trimmed_mean = statistics.mean(bests_sorted)
        iqr = bests_sorted[-1] - bests_sorted[0]
    else:
        trimmed_mean = bests_sorted[0]
        iqr = 0.0

    return {
        "target_ci_pct": float(target_ci_pct),
        "count": n,
        "agg_low_mean": round(statistics.mean(lows), 4),
        "agg_best_mean": round(statistics.mean(bests), 4),
        "agg_best_median": round(statistics.median(bests), 4),
        "agg_best_trimmed_mean": round(trimmed_mean, 4),
        "agg_high_mean": round(statistics.mean(highs), 4),
        "best_iqr": round(iqr, 4),
        "standardized_estimates": standardized,
    }


def round_shift_delta(
    round1_estimates: Sequence[Mapping[str, Any]],
    round2_estimates: Sequence[Mapping[str, Any]],
    target_ci_pct: float = 80.0,
    min_clamp: Optional[float] = None,
    max_clamp: Optional[float] = None,
    expected_unit: Optional[str] = None,
) -> Dict[str, Any]:
    """Compare Round 1 (Investigate) vs Round 2 (Estimate) IDEA aggregates and shifts."""
    r1 = idea_aggregate(
        round1_estimates,
        target_ci_pct=target_ci_pct,
        min_clamp=min_clamp,
        max_clamp=max_clamp,
        expected_unit=expected_unit,
    )
    r2 = idea_aggregate(
        round2_estimates,
        target_ci_pct=target_ci_pct,
        min_clamp=min_clamp,
        max_clamp=max_clamp,
        expected_unit=expected_unit,
    )

    width_r1 = r1["agg_high_mean"] - r1["agg_low_mean"]
    width_r2 = r2["agg_high_mean"] - r2["agg_low_mean"]

    # Track individual expert shifts when expert_id matches across rounds
    r1_by_id = {
        str(e["expert_id"]): _to_finite_float("best", e["best"])
        for e in round1_estimates
        if "expert_id" in e
    }
    per_expert_shifts: Dict[str, float] = {}
    for e in round2_estimates:
        eid = e.get("expert_id")
        if eid is not None and str(eid) in r1_by_id:
            per_expert_shifts[str(eid)] = round(
                _to_finite_float("best", e["best"]) - r1_by_id[str(eid)], 4
            )

    return {
        "round1": r1,
        "round2": r2,
        "median_delta": round(r2["agg_best_median"] - r1["agg_best_median"], 4),
        "mean_delta": round(r2["agg_best_mean"] - r1["agg_best_mean"], 4),
        "trimmed_mean_delta": round(r2["agg_best_trimmed_mean"] - r1["agg_best_trimmed_mean"], 4),
        "iqr_delta": round(r2["best_iqr"] - r1["best_iqr"], 4),
        "interval_width_r1": round(width_r1, 4),
        "interval_width_r2": round(width_r2, 4),
        "interval_width_delta": round(width_r2 - width_r1, 4),
        "converged_tighter": r2["best_iqr"] <= r1["best_iqr"],
        "per_expert_shifts": per_expert_shifts,
    }
