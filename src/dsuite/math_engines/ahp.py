"""Analytic Hierarchy Process (AHP — Saaty, 1980) deterministic engine.

Provides:
- Saaty Random Index (RI) table for n = 1..10 (strictly enforced; n > 10 rejected)
- Swap-evaluation position-bias neutralization (`ahp_debias_pair`)
- Pairwise-comparison reciprocal matrix builder (`ahp_build_matrix_from_pairs`)
- Multi-expert geometric-mean matrix aggregation (`ahp_aggregate_matrices`)
- Full float64 precision principal eigenvector + geometric-mean solver with
  strict convergence verification, lambda_max, CI, CR, and worst triad (`ahp_solve`)
- Full-precision alternative scoring/ranking (`ahp_score_alternatives`)
- One-at-a-time +/-delta criterion weight sensitivity analysis (`ahp_sensitivity_check`)
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

SAATY_RI: Dict[int, float] = {
    1: 0.00,
    2: 0.00,
    3: 0.58,
    4: 0.90,
    5: 1.12,
    6: 1.24,
    7: 1.32,
    8: 1.41,
    9: 1.45,
    10: 1.49,
}

MAX_SAATY_N: int = max(SAATY_RI.keys())


def ahp_debias_pair(forward_a_over_b: float, reversed_b_over_a: float) -> float:
    """Neutralize LLM position bias by geometric-averaging forward and swapped ratings.

    If a model rates (A over B) as ``forward_a_over_b`` and (B over A) as
    ``reversed_b_over_a``, the reciprocal-consistent debiased ratio A/B is
    ``sqrt(forward_a_over_b * (1 / reversed_b_over_a))``.
    """
    fwd = float(forward_a_over_b)
    rev = float(reversed_b_over_a)
    if not (math.isfinite(fwd) and math.isfinite(rev)) or fwd <= 0.0 or rev <= 0.0:
        raise ValueError(
            f"Pairwise ratings must be finite and > 0, got forward={forward_a_over_b}, reversed={reversed_b_over_a}"
        )
    return math.sqrt(fwd * (1.0 / rev))


def ahp_build_matrix_from_pairs(
    labels: Sequence[str],
    pairs: Sequence[Mapping[str, Any]],
) -> List[List[float]]:
    """Build an exact reciprocal n x n pairwise matrix from comparison records.

    Each item in ``pairs`` must identify two criteria via ``(criterion_a, criterion_b)``
    or ``(a, b)``, and either:
    - ``forward`` + ``reversed`` (debiased via ``ahp_debias_pair``), OR
    - ``ratio`` (a/b). If both (a, b) and (b, a) appear across records, they are
      automatically debiased via ``ahp_debias_pair``.
    """
    n = len(labels)
    if n < 1:
        raise ValueError("labels must contain at least one criterion")
    if n > MAX_SAATY_N:
        raise ValueError(f"AHP supports at most {MAX_SAATY_N} criteria per level (Saaty RI 1..10), got {n}")
    if len(set(labels)) != n:
        raise ValueError("labels must be unique")

    idx_map = {label: i for i, label in enumerate(labels)}
    forward_vals: Dict[Tuple[int, int], List[float]] = {}
    reverse_vals: Dict[Tuple[int, int], List[float]] = {}

    for rec in pairs:
        a = rec.get("criterion_a", rec.get("a"))
        b = rec.get("criterion_b", rec.get("b"))
        if a not in idx_map or b not in idx_map:
            raise ValueError(f"Unknown criterion in pair ({a!r}, {b!r}); expected subset of {list(labels)}")
        i, j = idx_map[a], idx_map[b]
        if i == j:
            continue

        if "forward" in rec and "reversed" in rec:
            ratio = ahp_debias_pair(float(rec["forward"]), float(rec["reversed"]))
            if i < j:
                forward_vals.setdefault((i, j), []).append(ratio)
            else:
                forward_vals.setdefault((j, i), []).append(1.0 / ratio)
        elif "ratio" in rec:
            val = float(rec["ratio"])
            if not math.isfinite(val) or val <= 0.0:
                raise ValueError(f"Pairwise ratio must be finite and > 0, got {val}")
            if i < j:
                forward_vals.setdefault((i, j), []).append(val)
            else:
                reverse_vals.setdefault((j, i), []).append(val)
        else:
            raise ValueError(f"Comparison record missing 'ratio' or ('forward', 'reversed'): {rec}")

    matrix = [[1.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            fwds = forward_vals.get((i, j), [])
            revs = reverse_vals.get((i, j), [])
            if not fwds and not revs:
                raise ValueError(f"Missing pairwise comparison for ({labels[i]!r}, {labels[j]!r})")
            if fwds and revs:
                fwd_g = math.prod(fwds) ** (1.0 / len(fwds))
                rev_g = math.prod(revs) ** (1.0 / len(revs))
                val = ahp_debias_pair(fwd_g, rev_g)
            elif fwds:
                val = math.prod(fwds) ** (1.0 / len(fwds))
            else:
                rev_g = math.prod(revs) ** (1.0 / len(revs))
                val = 1.0 / rev_g
            matrix[i][j] = val
            matrix[j][i] = 1.0 / val
    return matrix


def ahp_aggregate_matrices(
    matrices: Sequence[Sequence[Sequence[float]]],
) -> List[List[float]]:
    """Aggregate multiple reciprocal pairwise matrices via entry-wise geometric mean."""
    if not matrices:
        raise ValueError("Need at least one matrix to aggregate")
    n = len(matrices[0])
    if n < 1:
        raise ValueError("Matrices must be non-empty")
    if n > MAX_SAATY_N:
        raise ValueError(f"AHP supports matrices of dimension 1..{MAX_SAATY_N}, got {n}")

    k = len(matrices)
    for m_idx, m in enumerate(matrices):
        if len(m) != n or any(len(row) != n for row in m):
            raise ValueError(f"Matrix {m_idx} does not match expected {n}x{n} shape")

    out = [[1.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            prod = 1.0
            for m in matrices:
                val = float(m[i][j])
                if not math.isfinite(val) or val <= 0.0:
                    raise ValueError(f"Non-positive or non-finite entry at ({i},{j}): {val}")
                prod *= val
            out[i][j] = prod ** (1.0 / k)

    for i in range(n):
        out[i][i] = 1.0
        for j in range(i + 1, n):
            out[j][i] = 1.0 / out[i][j]
    return out


def ahp_solve(
    matrix: Sequence[Sequence[float]],
    labels: Sequence[str],
    max_iter: int = 200,
    tol: float = 1e-10,
) -> Dict[str, Any]:
    """Compute full-precision principal eigenvector weights, geometric-mean weights, lambda_max, CI, CR, and worst triad.

    Hardening invariants:
    - Enforces ``1 <= n <= 10`` (exact Saaty RI range; refuses silent fallback for n > 10).
    - Enforces ``max_iter >= 1`` (integer) and finite ``tol > 0``.
    - Verifies eigen-residual convergence and raises ``ValueError`` if power iteration fails
      to converge within ``max_iter`` steps.
    - Retains full float64 precision in ``weights_eigen`` and ``weights_geom`` (avoiding
      premature rounding that can flip close alternative rankings); rounded 6-decimal
      display weights are also available in ``weights_eigen_display``.
    """
    if isinstance(max_iter, bool) or not isinstance(max_iter, int) or max_iter < 1:
        raise ValueError(f"max_iter must be an integer >= 1, got {max_iter!r}")
    if isinstance(tol, bool) or not isinstance(tol, (int, float)) or not math.isfinite(float(tol)) or float(tol) <= 0.0:
        raise ValueError(f"tol must be a finite number > 0, got {tol!r}")
    tol_f = float(tol)

    n = len(matrix)
    if n < 1:
        raise ValueError("Matrix must be non-empty")
    if n > MAX_SAATY_N:
        raise ValueError(
            f"AHP Saaty RI table supports dimension 1..{MAX_SAATY_N}, got n={n}"
        )
    if n != len(labels):
        raise ValueError(f"Matrix dimension ({n}) must match labels length ({len(labels)})")
    if len(set(labels)) != n:
        raise ValueError("labels must be unique")
    if any(len(row) != n for row in matrix):
        raise ValueError("Matrix must be square")

    mat = [[float(matrix[i][j]) for j in range(n)] for i in range(n)]

    # Validate positivity, unit diagonal, and reciprocity
    for i in range(n):
        if not math.isfinite(mat[i][i]) or abs(mat[i][i] - 1.0) > 1e-6:
            raise ValueError(f"Diagonal entry ({i},{i}) must be 1.0, got {mat[i][i]}")
        for j in range(n):
            if not math.isfinite(mat[i][j]) or mat[i][j] <= 0.0:
                raise ValueError(f"Entry ({i},{j}) must be finite and > 0, got {mat[i][j]}")
        for j in range(i + 1, n):
            if abs(mat[i][j] * mat[j][i] - 1.0) > 1e-3:
                raise ValueError(
                    f"Reciprocity violated at ({i},{j}): {mat[i][j]} * {mat[j][i]} != 1"
                )

    # Geometric mean weights (Logarithmic Least Squares)
    g_raw = [math.prod(mat[i]) ** (1.0 / n) for i in range(n)]
    g_sum = sum(g_raw)
    w_geom = [x / g_sum for x in g_raw]

    # Power iteration for right principal eigenvector with explicit convergence check
    w = list(w_geom)
    converged = False
    step_diff = float("inf")
    for _ in range(max_iter):
        aw = [sum(mat[i][j] * w[j] for j in range(n)) for i in range(n)]
        s = sum(aw)
        if not math.isfinite(s) or s <= 0.0:
            raise ValueError("Power iteration diverged (non-positive normalization sum)")
        w_next = [x / s for x in aw]
        step_diff = max(abs(a - b) for a, b in zip(w, w_next))
        w = w_next
        if step_diff < tol_f:
            converged = True
            break

    aw = [sum(mat[i][j] * w[j] for j in range(n)) for i in range(n)]
    lambda_max = sum(aw[i] / w[i] for i in range(n)) / n
    eigen_residual = max(abs(aw[i] - lambda_max * w[i]) for i in range(n))
    residual_bound = max(tol_f * 100.0, 1e-7)

    if not converged and eigen_residual > residual_bound:
        raise ValueError(
            f"AHP power iteration did not converge in {max_iter} iterations "
            f"(step_diff={step_diff:.3e}, eigen_residual={eigen_residual:.3e}, tol={tol_f:.3e})"
        )

    ci = 0.0 if n <= 1 else max(0.0, (lambda_max - n) / (n - 1))
    ri = SAATY_RI[n]
    cr = 0.0 if ri == 0.0 else ci / ri

    # Identify worst inconsistent triad (i, j, k): argmax |ln(a_ij * a_jk / a_ik)|
    worst_triad: Optional[Dict[str, Any]] = None
    worst_err = -1.0
    for i in range(n):
        for j in range(i + 1, n):
            for k in range(j + 1, n):
                ratio = (mat[i][j] * mat[j][k]) / mat[i][k]
                err = abs(math.log(ratio))
                if err > worst_err:
                    worst_err = err
                    worst_triad = {
                        "triad": (labels[i], labels[j], labels[k]),
                        "indices": (i, j, k),
                        "a_ij": round(mat[i][j], 4),
                        "a_jk": round(mat[j][k], 4),
                        "a_ik": round(mat[i][k], 4),
                        "implied_ik": round(mat[i][j] * mat[j][k], 4),
                        "log_error": round(err, 4),
                    }

    return {
        "weights_eigen": {labels[i]: w[i] for i in range(n)},
        "weights_geom": {labels[i]: w_geom[i] for i in range(n)},
        "weights_eigen_display": {labels[i]: round(w[i], 6) for i in range(n)},
        "lambda_max": round(lambda_max, 6),
        "ci": round(ci, 6),
        "ri": ri,
        "cr": round(cr, 6),
        "consistent": cr <= 0.10,
        "eigen_residual": eigen_residual,
        "worst_triad": worst_triad,
    }


def _normalize_option_scores(
    weights: Mapping[str, float],
    option_scores: Mapping[str, Mapping[str, float]],
) -> Dict[str, Dict[str, float]]:
    """Normalize option_scores into {option: {criterion: score}} form."""
    if not option_scores:
        raise ValueError("option_scores must be non-empty")
    criteria = set(weights.keys())
    outer_keys = set(option_scores.keys())
    inner_keys = {k for sub in option_scores.values() for k in sub.keys()}

    # Auto-transpose if caller passed {criterion: {option: score}} instead of {option: {criterion: score}}
    if outer_keys == criteria and not (inner_keys & criteria):
        transposed: Dict[str, Dict[str, float]] = {}
        for crit, opts in option_scores.items():
            for opt, score in opts.items():
                val = float(score)
                if not math.isfinite(val):
                    raise ValueError(f"Non-finite option score for ({opt!r}, {crit!r}): {score!r}")
                transposed.setdefault(opt, {})[crit] = val
        for opt, crit_map in transposed.items():
            missing = criteria - set(crit_map.keys())
            if missing:
                raise ValueError(f"Option {opt!r} missing scores for criteria: {sorted(missing)}")
        return transposed

    out: Dict[str, Dict[str, float]] = {}
    for opt, crit_map in option_scores.items():
        missing = criteria - set(crit_map.keys())
        if missing:
            raise ValueError(f"Option {opt!r} missing scores for criteria: {sorted(missing)}")
        out[opt] = {}
        for c in weights:
            val = float(crit_map[c])
            if not math.isfinite(val):
                raise ValueError(f"Non-finite option score for ({opt!r}, {c!r}): {crit_map[c]!r}")
            out[opt][c] = val
    return out


def _score_options(
    weights: Mapping[str, float],
    norm_option_scores: Mapping[str, Mapping[str, float]],
) -> Tuple[Dict[str, float], List[str]]:
    scores = {
        opt: sum(weights[c] * norm_option_scores[opt][c] for c in weights)
        for opt in norm_option_scores
    }
    # Rank on exact unrounded float64 scores; rounding is strictly for display fields.
    ranking = sorted(scores.keys(), key=lambda o: (-scores[o], o))
    return scores, ranking


def ahp_score_alternatives(
    weights: Mapping[str, float],
    option_scores: Mapping[str, Mapping[str, float]],
) -> Dict[str, Any]:
    """Compute exact float64 weighted composite scores and ranking for candidate options."""
    if not weights:
        raise ValueError("weights must be non-empty")
    raw_w = {c: float(v) for c, v in weights.items()}
    if any(not math.isfinite(v) or v < 0.0 for v in raw_w.values()):
        raise ValueError("All weights must be finite and >= 0")
    total_w = sum(raw_w.values())
    if total_w <= 0.0:
        raise ValueError("Sum of weights must be > 0")
    norm_w = {c: v / total_w for c, v in raw_w.items()}
    norm_opts = _normalize_option_scores(norm_w, option_scores)
    scores, ranking = _score_options(norm_w, norm_opts)
    return {
        "winner": ranking[0],
        "ranking": ranking,
        "scores": {o: scores[o] for o in ranking},
        "scores_display": {o: round(scores[o], 6) for o in ranking},
    }


def ahp_sensitivity_check(
    weights: Mapping[str, float],
    option_scores: Mapping[str, Mapping[str, float]],
    delta: float = 0.10,
    mode: str = "additive",
) -> Dict[str, Any]:
    """Check whether the top-ranked option flips under +/-delta criterion weight shifts.

    Args:
        weights: Mapping ``{criterion: weight}`` (auto-normalized to sum to 1.0).
        option_scores: Mapping ``{option: {criterion: score}}`` (also accepts transposed
            ``{criterion: {option: score}}`` when keys are unambiguous).
        delta: Magnitude of weight perturbation (default ``0.10`` = +/-10%p weight shift).
        mode: ``"additive"`` (standard OAT weight shift ``w_c +/- delta``, remaining weights
            rescaled proportionally to ``1 - w'_c``) or ``"relative"``
            (``w_c * (1 +/- delta)`` then renormalized).

    Returns:
        Dictionary with ``baseline_winner``, ``baseline_scores``, ``baseline_ranking``,
        ``rank_reversal`` (bool), ``stable`` (bool), ``flips`` (list), and ``scenarios`` (list).
    """
    if not weights:
        raise ValueError("weights must be non-empty")
    if not math.isfinite(float(delta)) or delta <= 0.0 or delta >= 1.0:
        raise ValueError(f"delta must be finite and in (0, 1), got {delta}")
    if mode not in ("additive", "relative"):
        raise ValueError(f"mode must be 'additive' or 'relative', got {mode!r}")

    raw_w = {c: float(v) for c, v in weights.items()}
    if any(not math.isfinite(v) or v < 0.0 for v in raw_w.values()):
        raise ValueError("All weights must be finite and >= 0")
    total_w = sum(raw_w.values())
    if total_w <= 0.0:
        raise ValueError("Sum of weights must be > 0")
    base_w = {c: v / total_w for c, v in raw_w.items()}

    norm_opts = _normalize_option_scores(base_w, option_scores)
    if len(norm_opts) < 2:
        raise ValueError("Need at least 2 options for sensitivity analysis")

    base_scores, base_ranking = _score_options(base_w, norm_opts)
    baseline_winner = base_ranking[0]

    criteria = list(base_w.keys())
    scenarios: List[Dict[str, Any]] = []
    flips: List[Dict[str, Any]] = []

    for c in criteria:
        others = [k for k in criteria if k != c]
        for sign, direction in ((1.0, f"+{delta:.2f}"), (-1.0, f"-{delta:.2f}")):
            if mode == "additive":
                new_wc = min(1.0, max(0.0, base_w[c] + sign * delta))
                rem_target = 1.0 - new_wc
                rem_orig = sum(base_w[k] for k in others)
                shifted_w: Dict[str, float] = {c: new_wc}
                if not others:
                    shifted_w[c] = 1.0
                elif rem_orig > 0.0:
                    scale = rem_target / rem_orig
                    for k in others:
                        shifted_w[k] = base_w[k] * scale
                else:
                    even = rem_target / len(others)
                    for k in others:
                        shifted_w[k] = even
            else:
                shifted_w = dict(base_w)
                shifted_w[c] = max(0.0, base_w[c] * (1.0 + sign * delta))
                s = sum(shifted_w.values())
                if s <= 0.0:
                    shifted_w = dict(base_w)
                else:
                    shifted_w = {k: v / s for k, v in shifted_w.items()}

            sc_scores, sc_ranking = _score_options(shifted_w, norm_opts)
            winner = sc_ranking[0]
            flipped = winner != baseline_winner
            entry = {
                "criterion": c,
                "direction": direction,
                "original_weight": round(base_w[c], 6),
                "shifted_weight": round(shifted_w[c], 6),
                "winner": winner,
                "flipped": flipped,
                "scores": {o: round(sc_scores[o], 6) for o in sc_ranking},
            }
            scenarios.append(entry)
            if flipped:
                flips.append(entry)

    rank_reversal = len(flips) > 0
    return {
        "delta": delta,
        "mode": mode,
        "baseline_winner": baseline_winner,
        "baseline_ranking": base_ranking,
        "baseline_scores": {o: round(base_scores[o], 6) for o in base_ranking},
        "baseline_scores_exact": {o: base_scores[o] for o in base_ranking},
        "rank_reversal": rank_reversal,
        "stable": not rank_reversal,
        "flips": flips,
        "scenarios": scenarios,
    }
