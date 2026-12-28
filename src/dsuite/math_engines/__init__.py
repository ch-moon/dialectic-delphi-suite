"""Deterministic mathematical engines for the 15-methodology Decision Science Suite.

Pure Python 3.10+ stdlib only (zero third-party dependencies).
"""

from __future__ import annotations

from .ahp import (
    SAATY_RI,
    ahp_aggregate_matrices,
    ahp_build_matrix_from_pairs,
    ahp_debias_pair,
    ahp_sensitivity_check,
    ahp_solve,
)
from .delphi_stats import (
    delphi_blind_shuffle,
    delphi_numeric_convergence,
    scrub_speaker_mentions,
)
from .fmea import (
    fmea_action_priority,
    fmea_aggregate_ratings,
    fmea_rpn,
)
from .idea import (
    idea_aggregate,
    idea_standardize_interval,
    round_shift_delta,
)
from .ngt import (
    ngt_aggregate_rankings,
    ngt_dedup_ideas,
    ngt_shuffle_candidates,
)
from .soda import (
    soda_analyze_map,
    soda_to_mermaid,
)
from .triage import (
    check_immutable_anchors,
    compute_combined_score,
    detect_oscillation,
    evaluate_triage_gate,
    score_verdict,
)

__all__ = [
    # AHP
    "SAATY_RI",
    "ahp_debias_pair",
    "ahp_build_matrix_from_pairs",
    "ahp_aggregate_matrices",
    "ahp_solve",
    "ahp_sensitivity_check",
    # IDEA
    "idea_standardize_interval",
    "idea_aggregate",
    "round_shift_delta",
    # NGT
    "ngt_shuffle_candidates",
    "ngt_dedup_ideas",
    "ngt_aggregate_rankings",
    # FMEA
    "fmea_rpn",
    "fmea_action_priority",
    "fmea_aggregate_ratings",
    # SODA
    "soda_analyze_map",
    "soda_to_mermaid",
    # Delphi stats
    "delphi_blind_shuffle",
    "scrub_speaker_mentions",
    "delphi_numeric_convergence",
    # Triage
    "check_immutable_anchors",
    "compute_combined_score",
    "score_verdict",
    "detect_oscillation",
    "evaluate_triage_gate",
]
