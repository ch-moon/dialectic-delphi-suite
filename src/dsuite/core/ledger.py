#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Decision Ledger (Anti-Oscillation & High-Water Mark) and AAR Ledger (RCF Feedback Loop).

Hardened in v2.1.0:
1. `DecisionLedger` (`decision_ledger.json` per run):
   - Tracks approved patches, dropped critiques, scores, and High-Water Mark across iterations
   - Fails loudly on corrupted JSON instead of silently resetting history
2. `aar_ledger.jsonl` (`~/.dsuite/ledger/aar_ledger.jsonl`, configurable via `DSUITE_STATE_DIR`):
   - Strictly pairs planned & actual values by matching metric dimension (`duration`, `cost`, `generic`)
   - Rejects cross-dimension mismatches (e.g., planned hours vs actual cost)
   - Explicitly supports `actual == 0` (`overrun_ratio = 0.0`)
   - Requires `min_samples >= 3` before marking `has_historical_baseline = True`
"""

from __future__ import annotations

import datetime
import hashlib
import json
import math
import re
import statistics
import uuid
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from dsuite.core.checkpoint import atomic_write_json, get_state_root
from dsuite.core.isolation import HarnessError

MIN_RCF_SAMPLES = 3


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm_target(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip().lower())
    return re.sub(r"[^a-z0-9가-힣 _-]", "", cleaned)[:80]


def _is_finite_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def get_ledger_dir() -> Path:
    """Returns the persistent ledger directory under DSUITE_STATE_DIR (~/.dsuite/ledger)."""
    ledger_dir = get_state_root() / "ledger"
    ledger_dir.mkdir(parents=True, exist_ok=True)
    return ledger_dir


def get_aar_ledger_path(ledger_path: Optional[Path | str] = None) -> Path:
    """Returns the resolved path to aar_ledger.jsonl."""
    if ledger_path is not None:
        p = Path(ledger_path).expanduser().resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    return get_ledger_dir() / "aar_ledger.jsonl"


# ============================================================================
# 1. Per-Run Decision Ledger (Anti-Oscillation + High-Water Mark)
# ============================================================================

class DecisionLedger:
    """Tracks patches, scores, oscillation warnings, and High-Water Mark in decision_ledger.json."""

    def __init__(self, run_dir: Path | str, filename: str = "decision_ledger.json") -> None:
        self.run_dir = Path(run_dir).expanduser().resolve()
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.run_dir / filename

    def load(self) -> Dict[str, Any]:
        if self.path.is_file():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise HarnessError(f"Corrupted decision_ledger.json at {self.path}: {exc}") from exc
            if not isinstance(data, dict):
                raise HarnessError(f"decision_ledger.json must contain a JSON object: {self.path}")
            data.setdefault("iterations", [])
            data.setdefault("high_water_mark", None)
            data.setdefault("oscillation_warnings", [])
            return data
        return {
            "schema_version": "2.1.0",
            "created_at": _utc_now_iso(),
            "updated_at": _utc_now_iso(),
            "run_dir": str(self.run_dir),
            "high_water_mark": None,
            "oscillation_warnings": [],
            "iterations": [],
        }

    def save(self, state: Dict[str, Any]) -> Path:
        state["updated_at"] = _utc_now_iso()
        return atomic_write_json(self.path, state)

    def detect_ping_pong(
        self,
        current_iteration: int,
        approved_patches: Sequence[Dict[str, Any]],
        prior_iterations: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """Detects target sections repeatedly modified across consecutive iterations."""
        history = list(prior_iterations) if prior_iterations is not None else self.load().get("iterations", [])
        prior_by_target: Dict[str, List[Dict[str, Any]]] = {}
        for entry in history:
            it_num = entry.get("iteration")
            if not isinstance(it_num, int) or it_num == current_iteration:
                continue
            for patch in entry.get("approved_patches", []):
                norm = _norm_target(str(patch.get("target_section", "")))
                if not norm or norm == "general":
                    continue
                prior_by_target.setdefault(norm, []).append({
                    "iteration": it_num,
                    "source_id": patch.get("source_id", ""),
                    "directive": patch.get("exact_directive", ""),
                })

        warnings: List[Dict[str, Any]] = []
        seen_targets: set[str] = set()
        for patch in approved_patches:
            raw_target = str(patch.get("target_section", ""))
            norm = _norm_target(raw_target)
            if not norm or norm == "general" or norm in seen_targets:
                continue
            seen_targets.add(norm)
            hits = prior_by_target.get(norm, [])
            if hits:
                prior_iters = sorted({int(h["iteration"]) for h in hits})
                warnings.append({
                    "target_section": raw_target,
                    "normalized_target": norm,
                    "current_iteration": current_iteration,
                    "prior_iterations": prior_iters,
                    "prior_sources": [h["source_id"] for h in hits],
                    "current_source": patch.get("source_id", ""),
                    "warning": (
                        f"Oscillation risk: '{raw_target}' was already patched in iteration(s) "
                        f"{prior_iters} and is targeted again in v{current_iteration}. "
                        "Stabilize design instead of ping-ponging."
                    ),
                })
        return warnings

    def record_iteration(
        self,
        iteration: int,
        verdict: Dict[str, Any],
        combined_score: Optional[float] = None,
        draft_path: Optional[Path | str] = None,
        extra_oscillation_warnings: Optional[Sequence[Dict[str, Any]]] = None,
        *,
        verified_draft_sha256: Optional[str] = None,
        snapshot_file: Optional[Path | str] = None,
    ) -> Dict[str, Any]:
        """Records an iteration verdict, updates High-Water Mark, and flags oscillations."""
        state = self.load()
        iterations: List[Dict[str, Any]] = [
            it for it in state.get("iterations", []) if it.get("iteration") != iteration
        ]

        approved_patches = list(verdict.get("approved_patches", []))
        local_warnings = self.detect_ping_pong(iteration, approved_patches, prior_iterations=iterations)
        all_warnings = list(local_warnings)
        if extra_oscillation_warnings:
            seen_keys = {w.get("normalized_target") or w.get("target_section") for w in all_warnings}
            for w in extra_oscillation_warnings:
                key = w.get("normalized_target") or w.get("target_section") or str(w)
                if key not in seen_keys:
                    seen_keys.add(key)
                    all_warnings.append(dict(w))

        scores = verdict.get("scores", {})
        if combined_score is None:
            v_score = float(scores.get("redteam_viability", 0))
            p_score = float(scores.get("persona_acceptance", 0))
            crit = int(scores.get("critical_redteam_count", 0)) + int(scores.get("critical_persona_count", 0))
            combined_score = v_score + p_score - crit * 25.0

        patch_fingerprints = [
            {
                "source_id": p.get("source_id", ""),
                "priority": p.get("priority", ""),
                "target_section": p.get("target_section", ""),
                "normalized_target": _norm_target(str(p.get("target_section", ""))),
                "directive_sha": hashlib.sha256(
                    str(p.get("exact_directive", "")).encode("utf-8")
                ).hexdigest()[:12],
                "exact_directive": p.get("exact_directive", ""),
            }
            for p in approved_patches
        ]

        entry: Dict[str, Any] = {
            "iteration": iteration,
            "recorded_at": _utc_now_iso(),
            "converged": bool(verdict.get("converged", False)),
            "immutable_anchors_intact": bool(verdict.get("immutable_anchors_intact", True)),
            "scores": dict(scores),
            "combined_score": round(float(combined_score), 4),
            "draft_path": str(draft_path) if draft_path else str(self.run_dir / f"draft_v{iteration}.md"),
            "snapshot_file": str(snapshot_file) if snapshot_file else None,
            "verified_draft_sha256": verified_draft_sha256,
            "approved_patches": patch_fingerprints,
            "dropped_count": len(verdict.get("dropped_critiques", [])),
            "conflict_count": len(verdict.get("conflict_resolutions", [])),
            "oscillation_warnings": all_warnings,
        }

        iterations.append(entry)
        iterations.sort(key=lambda x: int(x.get("iteration", 0)))
        state["iterations"] = iterations

        best_entry = max(
            iterations,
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
            "draft_path": best_entry["draft_path"],
            "snapshot_file": best_entry.get("snapshot_file"),
            "verified_draft_sha256": best_entry.get("verified_draft_sha256"),
            "scores": best_entry["scores"],
        }

        state["oscillation_warnings"] = [
            w for it in iterations for w in it.get("oscillation_warnings", [])
        ]

        self.save(state)
        return state


# ============================================================================
# 2. Persistent AAR Ledger (aar_ledger.jsonl) -> RCF Historical Actuals
# ============================================================================

_METRIC_DIMENSIONS: Tuple[Tuple[str, str, str], ...] = (
    ("duration", "planned_duration_hours", "actual_duration_hours"),
    ("cost", "planned_cost", "actual_cost"),
    ("generic", "planned_estimate", "actual_outcome"),
)


def _extract_all_matched_metric_pairs(
    entry: Mapping[str, Any],
    preferred_dimension: Optional[str] = None,
) -> List[Tuple[str, float, float]]:
    """
    Extracts ALL same-dimension (dimension, planned, actual) pairs present in an AAR entry
    (e.g., BOTH `duration` and `cost` independently when both are recorded on the same row!).
    Raises HarnessError on cross-dimension mismatch (e.g. planned_duration_hours paired
    with actual_cost only) or non-finite/negative numbers.
    """
    present_planned: Dict[str, float] = {}
    present_actual: Dict[str, float] = {}

    for dim, p_key, a_key in _METRIC_DIMENSIONS:
        p_raw = entry.get(p_key)
        a_raw = entry.get(a_key)
        if p_raw is not None:
            if not _is_finite_number(p_raw) or float(p_raw) < 0.0:
                raise HarnessError(f"AAR field '{p_key}' must be a finite non-negative number, got {p_raw!r}")
            present_planned[dim] = float(p_raw)
        if a_raw is not None:
            if not _is_finite_number(a_raw) or float(a_raw) < 0.0:
                raise HarnessError(f"AAR field '{a_key}' must be a finite non-negative number, got {a_raw!r}")
            present_actual[dim] = float(a_raw)

    matched_dims = [dim for dim, _, _ in _METRIC_DIMENSIONS if dim in present_planned and dim in present_actual]

    if not matched_dims and present_planned and present_actual:
        raise HarnessError(
            f"Mismatched AAR metric dimensions: planned provided for {sorted(present_planned.keys())}, "
            f"actual provided for {sorted(present_actual.keys())}. Planned and actual must share the same dimension."
        )

    if preferred_dimension is not None:
        if preferred_dimension in matched_dims:
            return [(preferred_dimension, present_planned[preferred_dimension], present_actual[preferred_dimension])]
        return []

    return [(dim, present_planned[dim], present_actual[dim]) for dim in matched_dims]


def _extract_matched_metric_pair(
    entry: Mapping[str, Any],
    preferred_dimension: Optional[str] = None,
) -> Tuple[Optional[str], Optional[float], Optional[float]]:
    """Backward-compatible single-pair helper returning the first matched dimension pair."""
    pairs = _extract_all_matched_metric_pairs(entry, preferred_dimension=preferred_dimension)
    if pairs:
        return pairs[0]
    return None, None, None


def append_aar_record(
    record: Dict[str, Any],
    ledger_path: Optional[Path | str] = None,
) -> Tuple[Path, Dict[str, Any]]:
    """
    Appends an After Action Review (AAR) record as one JSON line to aar_ledger.jsonl.
    Computes `overrun_ratio` strictly from same-dimension planned/actual pairs across ALL
    present dimensions (handling `actual == 0` as `overrun_ratio = 0.0`).
    """
    path = get_aar_ledger_path(ledger_path)
    entry = dict(record)
    entry.setdefault("aar_id", f"aar_{uuid.uuid4().hex[:10]}")
    entry.setdefault("recorded_at", _utc_now_iso())

    matched_pairs = _extract_all_matched_metric_pairs(entry)
    valid_pairs = [(d, p, a) for d, p, a in matched_pairs if p > 0.0]
    if valid_pairs:
        dim0, p0, a0 = valid_pairs[0]
        entry["metric_dimension"] = dim0
        entry["overrun_ratio"] = round(a0 / p0, 4)
        entry["variance"] = round(a0 - p0, 4)
        entry["metric_dimensions"] = {
            d: {
                "planned": p,
                "actual": a,
                "overrun_ratio": round(a / p, 4),
                "variance": round(a - p, 4),
            }
            for d, p, a in valid_pairs
        }

    line = json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(line)
        fh.flush()
    return path, entry


def read_aar_records(
    ledger_path: Optional[Path | str] = None,
    domain: Optional[str] = None,
    task_type: Optional[str] = None,
    metric_dimension: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Reads and optionally filters AAR records from aar_ledger.jsonl."""
    path = get_aar_ledger_path(ledger_path)
    if not path.is_file():
        return []
    records: List[Dict[str, Any]] = []
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        if domain and str(obj.get("domain", "")).lower() != domain.lower():
            continue
        if task_type and str(obj.get("task_type", "")).lower() != task_type.lower():
            continue
        if metric_dimension:
            req_d = metric_dimension.lower()
            has_dim = str(obj.get("metric_dimension", "")).lower() == req_d
            md_map = obj.get("metric_dimensions")
            if isinstance(md_map, Mapping) and req_d in {str(k).lower() for k in md_map.keys()}:
                has_dim = True
            if not has_dim:
                try:
                    if _extract_all_matched_metric_pairs(obj, preferred_dimension=req_d):
                        has_dim = True
                except HarnessError:
                    pass
            if not has_dim:
                continue
        records.append(obj)
    return records


def _percentile(sorted_vals: Sequence[float], pct: float) -> float:
    """Linear-interpolated percentile on a non-empty sorted list (pct in 0..100)."""
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_vals[lo])
    frac = pos - lo
    return float(sorted_vals[lo]) + frac * (float(sorted_vals[hi]) - float(sorted_vals[lo]))


def compute_rcf_reference_class(
    records: Sequence[Dict[str, Any]],
    planned_estimate: Optional[float] = None,
    *,
    min_samples: int = MIN_RCF_SAMPLES,
    metric_dimension: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Synthesizes Reference Class Forecasting (RCF) outside-view uplift factors
    from historical AAR actuals stored in `aar_ledger.jsonl`.

    Strictly groups and computes statistics per SINGLE metric dimension
    (`duration`, `cost`, `generic`) — never combining ratios across different
    dimensions to reach `min_samples` or interpolate P50/P80.
    Requires `usable_ratio_count >= min_samples` (default 3) in the selected
    dimension before setting `has_historical_baseline = True` or presenting
    `rcf_adjusted_p50` / `rcf_adjusted_p80`.
    """
    if min_samples < 1:
        raise ValueError(f"min_samples must be >= 1, got {min_samples}")
    if planned_estimate is not None and (not _is_finite_number(planned_estimate) or float(planned_estimate) < 0.0):
        raise ValueError(f"planned_estimate must be finite and >= 0, got {planned_estimate!r}")

    req_dim = metric_dimension.strip().lower() if isinstance(metric_dimension, str) and metric_dimension.strip() else None

    by_dim_ratios: Dict[str, List[float]] = {}
    by_dim_actuals: Dict[str, List[float]] = {}

    for rec in records:
        extracted_any = False
        try:
            pairs = _extract_all_matched_metric_pairs(rec, preferred_dimension=req_dim)
        except HarnessError:
            continue

        for dim, p_val, a_val in pairs:
            if p_val > 0.0:
                ratio = a_val / p_val
                if ratio >= 0.0:
                    by_dim_ratios.setdefault(dim, []).append(float(ratio))
                    if a_val >= 0.0:
                        by_dim_actuals.setdefault(dim, []).append(float(a_val))
                    extracted_any = True

        if not extracted_any:
            md_map = rec.get("metric_dimensions")
            if isinstance(md_map, Mapping):
                for d_raw, d_info in md_map.items():
                    d_key = str(d_raw).strip().lower()
                    if req_dim and d_key != req_dim:
                        continue
                    if isinstance(d_info, Mapping) and _is_finite_number(d_info.get("overrun_ratio")):
                        r_val = float(d_info["overrun_ratio"])
                        if r_val >= 0.0:
                            by_dim_ratios.setdefault(d_key, []).append(r_val)
                            if _is_finite_number(d_info.get("actual")) and float(d_info["actual"]) >= 0.0:
                                by_dim_actuals.setdefault(d_key, []).append(float(d_info["actual"]))
                            extracted_any = True

        if not extracted_any and _is_finite_number(rec.get("overrun_ratio")):
            r_raw = float(rec["overrun_ratio"])
            if r_raw >= 0.0:
                rec_dim_raw = rec.get("metric_dimension")
                fallback_dim = (
                    str(rec_dim_raw).strip().lower()
                    if isinstance(rec_dim_raw, str) and rec_dim_raw.strip()
                    else "generic"
                )
                if req_dim is None or fallback_dim == req_dim:
                    by_dim_ratios.setdefault(fallback_dim, []).append(r_raw)

    per_dimension: Dict[str, Dict[str, Any]] = {}
    for d_name, d_vals in sorted(by_dim_ratios.items()):
        d_sorted = sorted(d_vals)
        d_has_base = len(d_sorted) >= min_samples
        d_p50 = round(_percentile(d_sorted, 50.0), 4)
        d_p80 = round(_percentile(d_sorted, 80.0), 4)
        d_summary: Dict[str, Any] = {
            "usable_ratio_count": len(d_sorted),
            "min_samples_required": min_samples,
            "has_historical_baseline": d_has_base,
            "overrun_ratio_min": round(d_sorted[0], 4),
            "overrun_ratio_p50": d_p50,
            "overrun_ratio_mean": round(statistics.mean(d_sorted), 4),
            "overrun_ratio_p80": d_p80,
            "overrun_ratio_max": round(d_sorted[-1], 4),
        }
        if d_has_base and planned_estimate is not None and float(planned_estimate) > 0.0:
            d_summary["rcf_adjusted_p50"] = round(float(planned_estimate) * d_p50, 4)
            d_summary["rcf_adjusted_p80"] = round(float(planned_estimate) * d_p80, 4)
        per_dimension[d_name] = d_summary

    if req_dim is not None:
        chosen_dim: Optional[str] = req_dim
        ratios = list(by_dim_ratios.get(req_dim, []))
        actuals = list(by_dim_actuals.get(req_dim, []))
    elif by_dim_ratios:
        # Strictly select ONE single dimension (never pool duration + cost together!)
        chosen_dim = max(
            by_dim_ratios.keys(),
            key=lambda d: (len(by_dim_ratios[d]), 1 if d == "duration" else 0, 1 if d == "cost" else 0, d),
        )
        ratios = list(by_dim_ratios[chosen_dim])
        actuals = list(by_dim_actuals.get(chosen_dim, []))
    else:
        chosen_dim = None
        ratios = []
        actuals = []

    if not ratios:
        dim_hint = f" for dimension '{req_dim}'" if req_dim else ""
        return {
            "sample_size": len(records),
            "metric_dimension": chosen_dim,
            "metric_dimensions": sorted(by_dim_ratios.keys()),
            "per_dimension": per_dimension,
            "usable_ratio_count": 0,
            "min_samples_required": min_samples,
            "has_historical_baseline": False,
            "insufficient_sample_warning": (
                f"No numeric same-dimension planned/actual AAR pairs in ledger{dim_hint} yet "
                f"(minimum {min_samples} required before applying outside-view uplift)."
            ),
            "note": f"No numeric planned/actual AAR pairs in ledger{dim_hint} yet; collect AARs before applying outside-view uplift.",
        }

    ratios_sorted = sorted(ratios)
    p50 = round(_percentile(ratios_sorted, 50.0), 4)
    p80 = round(_percentile(ratios_sorted, 80.0), 4)
    mean_r = round(statistics.mean(ratios_sorted), 4)
    has_baseline = len(ratios_sorted) >= min_samples

    result: Dict[str, Any] = {
        "sample_size": len(records),
        "metric_dimension": chosen_dim,
        "metric_dimensions": sorted(by_dim_ratios.keys()),
        "per_dimension": per_dimension,
        "usable_ratio_count": len(ratios_sorted),
        "min_samples_required": min_samples,
        "has_historical_baseline": has_baseline,
        "overrun_ratio_min": round(ratios_sorted[0], 4),
        "overrun_ratio_p50": p50,
        "overrun_ratio_mean": mean_r,
        "overrun_ratio_p80": p80,
        "overrun_ratio_max": round(ratios_sorted[-1], 4),
    }
    if req_dim is None and len(by_dim_ratios) > 1:
        result["dimension_separation_note"] = (
            f"Multiple metric dimensions found ({sorted(by_dim_ratios.keys())}); "
            f"computed primary RCF strictly on single dimension '{chosen_dim}' without pooling across dimensions."
        )
    if not has_baseline:
        result["insufficient_sample_warning"] = (
            f"Only {len(ratios_sorted)} usable AAR sample(s) recorded in dimension '{chosen_dim}' "
            f"(minimum {min_samples} required for an active RCF baseline; adjusted P50/P80 withheld)."
        )
    if actuals:
        actuals_sorted = sorted(actuals)
        result["actual_p50"] = round(_percentile(actuals_sorted, 50.0), 4)
        result["actual_p80"] = round(_percentile(actuals_sorted, 50.0 if len(actuals_sorted) == 1 else 80.0), 4)
    if has_baseline and planned_estimate is not None and float(planned_estimate) > 0.0:
        result["planned_estimate"] = float(planned_estimate)
        result["rcf_adjusted_p50"] = round(float(planned_estimate) * p50, 4)
        result["rcf_adjusted_p80"] = round(float(planned_estimate) * p80, 4)
    return result
