"""Deterministic math engines, triage arbiter, catalog, and 2-of-3 router tests."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from dsuite.core.schemas import load_schema, validate_payload
from dsuite.math_engines.ahp import (
    MAX_SAATY_N,
    SAATY_RI,
    ahp_aggregate_matrices,
    ahp_build_matrix_from_pairs,
    ahp_debias_pair,
    ahp_score_alternatives,
    ahp_sensitivity_check,
    ahp_solve,
)
from dsuite.math_engines.delphi_stats import (
    delphi_blind_shuffle,
    delphi_numeric_convergence,
    scrub_speaker_mentions,
)
from dsuite.math_engines.fmea import (
    AIAG_VDA_2019_AP_TABLE,
    AP_ORDER,
    fmea_action_priority,
    fmea_aggregate_ratings,
    fmea_names_compatible,
    fmea_rpn,
)
from dsuite.math_engines.idea import (
    idea_aggregate,
    idea_standardize_interval,
    normalize_idea_unit,
    round_shift_delta,
)
from dsuite.math_engines.ngt import (
    ngt_aggregate_rankings,
    ngt_dedup_ideas,
    ngt_shuffle_candidates,
)
from dsuite.math_engines.soda import soda_analyze_map, soda_normalize_label, soda_to_mermaid
from dsuite.math_engines.triage import (
    check_immutable_anchors,
    compute_combined_score,
    detect_oscillation,
    evaluate_triage_gate,
    score_verdict,
)
from dsuite.methods.router import get_method, list_methods, load_catalog, route_problem


class TestAHPEngine(unittest.TestCase):
    """Saaty AHP eigenvector, CR, worst triad, swap debiasing, aggregation, and sensitivity."""

    def test_consistent_vs_inconsistent_and_worst_triad(self) -> None:
        self.assertEqual(set(SAATY_RI.keys()), set(range(1, 11)))
        labels = ["기술혁신성", "사회적파급력", "실현가능성", "경제성"]
        consistent_m = [
            [1.0, 1.2, 1.8, 2.3],
            [1 / 1.2, 1.0, 1.5, 2.0],
            [1 / 1.8, 1 / 1.5, 1.0, 1.3],
            [1 / 2.3, 1 / 2.0, 1 / 1.3, 1.0],
        ]
        res_ok = ahp_solve(consistent_m, labels)
        self.assertTrue(res_ok["consistent"])
        self.assertLessEqual(res_ok["cr"], 0.10)
        self.assertAlmostEqual(sum(res_ok["weights_eigen"].values()), 1.0, places=4)
        self.assertAlmostEqual(sum(res_ok["weights_geom"].values()), 1.0, places=4)

        # Intransitive 3x3 cyclic triad: A > B (5), B > C (5), C > A (5) -> CR >> 0.10
        bad_m = [
            [1.0, 5.0, 1 / 5.0],
            [1 / 5.0, 1.0, 5.0],
            [5.0, 1 / 5.0, 1.0],
        ]
        res_bad = ahp_solve(bad_m, ["A", "B", "C"])
        self.assertFalse(res_bad["consistent"])
        self.assertGreater(res_bad["cr"], 1.0)
        self.assertEqual(res_bad["worst_triad"]["triad"], ("A", "B", "C"))
        self.assertAlmostEqual(res_bad["worst_triad"]["implied_ik"], 25.0, places=3)

        # 4x4 non-first worst triad: (A, B, C) is exact (2*2=4), while (B, C, D) is wildly intransitive (2*5=10 vs 1/5)
        bad_4x4 = [
            [1.0, 2.0, 4.0, 4.0],
            [0.5, 1.0, 2.0, 0.2],
            [0.25, 0.5, 1.0, 5.0],
            [0.25, 5.0, 0.2, 1.0],
        ]
        res_4x4 = ahp_solve(bad_4x4, ["A", "B", "C", "D"])
        self.assertFalse(res_4x4["consistent"])
        self.assertEqual(res_4x4["worst_triad"]["triad"], ("B", "C", "D"))
        self.assertEqual(res_4x4["worst_triad"]["indices"], (1, 2, 3))

    def test_swap_debiasing_and_geometric_mean_aggregation(self) -> None:
        # 2x position bias: forward=4, reversed=1 => debiased true ratio = sqrt(4 / 1) = 2.0
        self.assertAlmostEqual(ahp_debias_pair(4.0, 1.0), 2.0, places=9)
        self.assertAlmostEqual(ahp_debias_pair(3.0, 1 / 3.0), 3.0, places=9)
        with self.assertRaises(ValueError):
            ahp_debias_pair(0.0, 1.0)

        m_built = ahp_build_matrix_from_pairs(
            ["Cost", "Safety", "Speed"],
            [
                {"a": "Cost", "b": "Safety", "forward": 4.0, "reversed": 1.0},  # -> 2.0
                {"a": "Safety", "b": "Speed", "forward": 2.0, "reversed": 0.5},  # -> 2.0
                {"a": "Cost", "b": "Speed", "forward": 4.0, "reversed": 0.25},  # -> 4.0
            ],
        )
        res = ahp_solve(m_built, ["Cost", "Safety", "Speed"])
        self.assertTrue(res["consistent"])
        self.assertAlmostEqual(res["cr"], 0.0, places=6)

        m1 = [[1.0, 4.0], [0.25, 1.0]]
        m2 = [[1.0, 1.0], [1.0, 1.0]]
        agg = ahp_aggregate_matrices([m1, m2])
        self.assertAlmostEqual(agg[0][1], 2.0, places=9)
        self.assertAlmostEqual(agg[1][0], 0.5, places=9)

    def test_sensitivity_flip_check(self) -> None:
        # Close contest: OptA wins narrowly at baseline (0.52*0.9 + 0.48*0.3 = 0.612 vs OptB 0.588)
        # Shifting Cost by -0.10 flips winner to OptB!
        weights_close = {"Cost": 0.52, "Safety": 0.48}
        option_scores = {
            "OptA": {"Cost": 0.90, "Safety": 0.30},
            "OptB": {"Cost": 0.30, "Safety": 0.90},
        }
        sens_flip = ahp_sensitivity_check(weights_close, option_scores, delta=0.10)
        self.assertEqual(sens_flip["baseline_winner"], "OptA")
        self.assertTrue(sens_flip["rank_reversal"])
        self.assertFalse(sens_flip["stable"])
        self.assertGreaterEqual(len(sens_flip["flips"]), 1)

        # Dominant option: OptA dominates on both criteria -> stable under +/-10%
        dominant_scores = {
            "OptA": {"Cost": 0.90, "Safety": 0.85},
            "OptB": {"Cost": 0.40, "Safety": 0.50},
        }
        sens_stable = ahp_sensitivity_check(weights_close, dominant_scores, delta=0.10)
        self.assertEqual(sens_stable["baseline_winner"], "OptA")
        self.assertFalse(sens_stable["rank_reversal"])
        self.assertTrue(sens_stable["stable"])
        self.assertEqual(sens_stable["flips"], [])

    def test_ahp_float64_precision_n_limit_and_convergence_guards(self) -> None:
        # Full float64 precision prevents premature rounding rank-flip on 2:1 weights!
        # Exact weights: A=2/3, B=1/3 -> X gets 2.000001/3 > Y gets 2/3
        solved = ahp_solve([[1.0, 2.0], [0.5, 1.0]], ["A", "B"])
        self.assertAlmostEqual(solved["weights_eigen"]["A"], 2.0 / 3.0, places=12)
        self.assertAlmostEqual(solved["weights_eigen"]["B"], 1.0 / 3.0, places=12)
        self.assertIn("weights_eigen_display", solved)

        scores = ahp_score_alternatives(
            solved["weights_eigen"],
            {"X": {"A": 0.0, "B": 2.000001}, "Y": {"A": 1.0, "B": 0.0}},
        )
        self.assertEqual(scores["winner"], "X")
        self.assertEqual(scores["ranking"], ["X", "Y"])
        self.assertGreater(scores["scores"]["X"], scores["scores"]["Y"])

        # Sub-1e-12 precision: unrounded float64 ranking must not collapse at 12 decimals!
        sub_1e12 = ahp_score_alternatives(
            {"A": 0.5, "B": 0.5},
            {"Z_higher": {"A": 1.0, "B": 1.0 + 1e-13}, "A_lower": {"A": 1.0, "B": 1.0}},
        )
        self.assertEqual(sub_1e12["winner"], "Z_higher")

        sens = ahp_sensitivity_check(
            solved["weights_eigen"],
            {"X": {"A": 0.0, "B": 2.000001}, "Y": {"A": 1.0, "B": 0.0}},
            delta=0.05,
        )
        self.assertEqual(sens["baseline_winner"], "X")
        self.assertGreater(sens["baseline_scores_exact"]["X"], sens["baseline_scores_exact"]["Y"])

        # Reject n > 10 (MAX_SAATY_N = 10)
        self.assertEqual(MAX_SAATY_N, 10)
        m11 = [[1.0] * 11 for _ in range(11)]
        with self.assertRaises(ValueError):
            ahp_solve(m11, [f"C{i}" for i in range(11)])
        with self.assertRaises(ValueError):
            ahp_aggregate_matrices([m11])
        with self.assertRaises(ValueError):
            ahp_build_matrix_from_pairs([f"C{i}" for i in range(11)], [])

        # Reject invalid max_iter / tol and fail loudly on non-convergence
        with self.assertRaises(ValueError):
            ahp_solve([[1.0, 2.0], [0.5, 1.0]], ["A", "B"], max_iter=0)
        with self.assertRaises(ValueError):
            ahp_solve([[1.0, 2.0], [0.5, 1.0]], ["A", "B"], max_iter=True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            ahp_solve([[1.0, 2.0], [0.5, 1.0]], ["A", "B"], tol=0.0)
        inconsistent_4x4 = [
            [1.0, 9.0, 1 / 5.0, 7.0],
            [1 / 9.0, 1.0, 9.0, 1 / 3.0],
            [5.0, 1 / 9.0, 1.0, 8.0],
            [1 / 7.0, 3.0, 1 / 8.0, 1.0],
        ]
        with self.assertRaises(ValueError):
            ahp_solve(inconsistent_4x4, ["A", "B", "C", "D"], max_iter=1, tol=1e-12)


class TestIDEAEngine(unittest.TestCase):
    """Hemming et al. (2018) 4-point CI standardization and statistical aggregation."""

    def test_interval_standardization_and_clamping(self) -> None:
        # 50% CI [15, 25, 35] scaled to 80% CI -> scale=1.6 -> [9.0, 25.0, 41.0]
        lo, best, hi = idea_standardize_interval(15, 25, 35, confidence_pct=50.0, target_ci_pct=80.0)
        self.assertAlmostEqual(lo, 9.0, places=6)
        self.assertAlmostEqual(best, 25.0, places=6)
        self.assertAlmostEqual(hi, 41.0, places=6)

        # Clamp lower bound at 0.0 (5 - 4*1.6 = -1.4 -> 0.0) and upper bound at 12.0 (5 + 5*1.6 = 13.0 -> 12.0)
        lo_c, _, hi_c = idea_standardize_interval(
            1, 5, 10, confidence_pct=50.0, target_ci_pct=80.0, min_clamp=0.0, max_clamp=12.0
        )
        self.assertEqual(lo_c, 0.0)
        self.assertEqual(hi_c, 12.0)

        # Monotonic clamp projection: all 3 values stay ordered (std_low <= best <= std_high)
        self.assertEqual(
            idea_standardize_interval(10, 20, 30, confidence_pct=80.0, max_clamp=5.0),
            (5.0, 5.0, 5.0),
        )
        self.assertEqual(
            idea_standardize_interval(1, 2, 3, confidence_pct=80.0, min_clamp=10.0),
            (10.0, 10.0, 10.0),
        )
        for bad_clamp in (
            {"min_clamp": float("nan")},
            {"max_clamp": float("inf")},
            {"min_clamp": 10.0, "max_clamp": 5.0},
        ):
            with self.assertRaises(ValueError):
                idea_standardize_interval(1, 5, 10, confidence_pct=80.0, **bad_clamp)

        with self.assertRaises(ValueError):
            idea_standardize_interval(30, 20, 40, confidence_pct=80.0)

    def test_aggregate_trimmed_mean_median_iqr_and_round_shift(self) -> None:
        r1 = [
            {"expert_id": "E1", "low": 10, "best": 20, "high": 30, "confidence": 80},
            {"expert_id": "E2", "low": 15, "best": 25, "high": 35, "confidence": 50},
            {"expert_id": "E3", "low": 18, "best": 22, "high": 28, "confidence": 90},
            {"expert_id": "E4", "low": 12, "best": 100, "high": 120, "confidence": 80},  # outlier!
        ]
        agg = idea_aggregate(r1, target_ci_pct=80.0, min_clamp=0.0)
        # Sorted bests = [20, 22, 25, 100]: trimmed mean = mean([22, 25]) = 23.5, median = 23.5
        self.assertAlmostEqual(agg["agg_best_trimmed_mean"], 23.5, places=4)
        self.assertAlmostEqual(agg["agg_best_median"], 23.5, places=4)
        self.assertGreater(agg["agg_best_mean"], agg["agg_best_trimmed_mean"])
        self.assertGreater(agg["best_iqr"], 0.0)
        self.assertLess(agg["agg_low_mean"], agg["agg_best_median"])
        self.assertLess(agg["agg_best_median"], agg["agg_high_mean"])

        r2 = [
            {"expert_id": "E1", "low": 18, "best": 22, "high": 28, "confidence": 80},
            {"expert_id": "E2", "low": 19, "best": 24, "high": 30, "confidence": 80},
            {"expert_id": "E3", "low": 19, "best": 23, "high": 27, "confidence": 80},
            {"expert_id": "E4", "low": 20, "best": 25, "high": 32, "confidence": 80},
        ]
        shift = round_shift_delta(r1, r2, min_clamp=0.0)
        self.assertTrue(shift["converged_tighter"])
        self.assertLess(shift["iqr_delta"], 0.0)
        self.assertEqual(shift["per_expert_shifts"]["E4"], -75.0)

        # Unit consistency guard: conflicting units & SI case sensitivity (MW != mW, kB != kb, Ms != ms)
        mixed_units = [
            {"expert_id": "E1", "low": 10, "best": 20, "high": 30, "confidence": 80, "unit": "hours"},
            {"expert_id": "E2", "low": 10, "best": 20, "high": 30, "confidence": 80, "unit": "minutes"},
        ]
        with self.assertRaises(ValueError):
            idea_aggregate(mixed_units)
        with self.assertRaises(ValueError):
            idea_aggregate([mixed_units[0]], expected_unit="days")

        # Full-word English plural & canonical currency normalization works ("hours" == "hour", "USD" == "dollars")
        self.assertEqual(normalize_idea_unit("dollars"), "USD")
        self.assertEqual(normalize_idea_unit("usd"), "USD")
        self.assertEqual(normalize_idea_unit("MW"), "MW")
        self.assertEqual(normalize_idea_unit("mW"), "mW")
        plural_ok = idea_aggregate(
            [
                {"expert_id": "E1", "low": 1, "best": 2, "high": 3, "confidence": 80, "unit": "hours"},
                {"expert_id": "E2", "low": 1, "best": 2, "high": 3, "confidence": 80, "unit": "hour"},
            ],
            expected_unit="hours",
        )
        self.assertEqual(plural_ok["count"], 2)
        usd_ok = idea_aggregate(
            [
                {"expert_id": "E1", "low": 10, "best": 20, "high": 30, "confidence": 80, "unit": "USD"},
                {"expert_id": "E2", "low": 10, "best": 20, "high": 30, "confidence": 80, "unit": "dollars"},
            ],
            expected_unit="USD",
        )
        self.assertEqual(usd_ok["count"], 2)

        # SI case sensitivity MUST reject MW vs mW, kB vs kb, Ms vs ms
        for u1, u2 in (("MW", "mW"), ("kB", "kb"), ("Ms", "ms")):
            with self.subTest(si_pair=(u1, u2)):
                with self.assertRaises(ValueError):
                    idea_aggregate(
                        [
                            {"expert_id": "E1", "low": 1, "best": 2, "high": 3, "confidence": 80, "unit": u1},
                            {"expert_id": "E2", "low": 1, "best": 2, "high": 3, "confidence": 80, "unit": u2},
                        ]
                    )

        # Empty/whitespace unit MUST be rejected when expected_unit is specified
        with self.assertRaises(ValueError):
            idea_aggregate(
                [{"expert_id": "E1", "low": 1, "best": 2, "high": 3, "confidence": 80, "unit": "   "}],
                expected_unit="days",
            )


class TestNGTEngine(unittest.TestCase):
    """NGT per-voter shuffling, deduplication, Borda, Condorcet, and Kendall's W."""

    def test_shuffled_ballots_dedup_borda_condorcet_kendall(self) -> None:
        cands = ["옵션A", "옵션B", "옵션C", "옵션D"]
        s1 = ngt_shuffle_candidates(cands, voter_id="claude", seed=123)
        s2 = ngt_shuffle_candidates(cands, voter_id="codex", seed=123)
        self.assertEqual(set(s1), set(cands))
        self.assertEqual(set(s2), set(cands))
        self.assertEqual(s1, ngt_shuffle_candidates(cands, voter_id="claude", seed=123))

        dedup = ngt_dedup_ideas(
            [
                "Add automated preflight secret scanning gate",
                "Add automated preflight secret scanning gate!",
                "Phase 1 rollout",
                "Phase 2 rollout",
                "온도 < 0 경고 임계치",
                "온도 > 0 경고 임계치",
                "온도 ≤ 0 경보",
                "온도 ≥ 0 경보",
                "출력 1 MW 제한",
                "출력 1 mW 제한",
                "출력을 1 MW로 제한",
                "출력을 1 mW로 제한",
            ]
        )
        self.assertEqual(dedup["unique_count"], 11)
        self.assertIn("Phase 1 rollout", dedup["unique_ideas"])
        self.assertIn("Phase 2 rollout", dedup["unique_ideas"])
        # ASCII & Unicode comparison operators and SI unit case (incl. Hangul-glued MW로 vs mW로) MUST NOT collapse!
        self.assertIn("온도 < 0 경고 임계치", dedup["unique_ideas"])
        self.assertIn("온도 > 0 경고 임계치", dedup["unique_ideas"])
        self.assertIn("온도 ≤ 0 경보", dedup["unique_ideas"])
        self.assertIn("온도 ≥ 0 경보", dedup["unique_ideas"])
        self.assertIn("출력 1 MW 제한", dedup["unique_ideas"])
        self.assertIn("출력 1 mW 제한", dedup["unique_ideas"])
        self.assertIn("출력을 1 MW로 제한", dedup["unique_ideas"])
        self.assertIn("출력을 1 mW로 제한", dedup["unique_ideas"])

        # B-4: Distinct ideas differing in ANY content word (Enable/Disable, login/payment, and/or, etc.)
        # MUST NOT collapse, while article/punctuation/case-only duplicates continue to merge!
        for distinct_a, distinct_b in (
            ("Enable read caching in the gateway service", "Disable read caching in the gateway service"),
            ("Add rate limiting to the login endpoint", "Add rate limiting to the payment endpoint"),
            ("Deploy to primary database", "Deploy to replica database"),
            ("Require MFA and SSO for admin login", "Require MFA or SSO for admin login"),
            ("Turn on caching in gateway", "Turn off caching in gateway"),
        ):
            d_sep = ngt_dedup_ideas([distinct_a, distinct_b])
            self.assertEqual(d_sep["unique_count"], 2, f"NGT false-merged {distinct_a!r} + {distinct_b!r}")
        d_art = ngt_dedup_ideas(["Add a rate limit to the login endpoint", "Add rate limit to login endpoint!"])
        self.assertEqual(d_art["unique_count"], 1)
        self.assertEqual(len(d_art["merged_duplicates"]), 1)

        res = ngt_aggregate_rankings(
            cands,
            [
                ["옵션B", "옵션A", "옵션C", "옵션D"],
                ["옵션B", "옵션C", "옵션A", "옵션D"],
                ["옵션B", "옵션A", "옵션D", "옵션C"],
                ["옵션A", "옵션B", "옵션C", "옵션D"],
            ],
        )
        self.assertEqual(res["ranking"][0], "옵션B")
        self.assertEqual(res["condorcet_winner"], "옵션B")
        self.assertEqual(res["borda_scores"]["옵션B"], 11)
        self.assertGreater(res["kendall_w"], 0.5)
        self.assertLessEqual(res["kendall_w"], 1.0)

        # Perfect agreement -> Kendall's W == 1.0
        perfect = ngt_aggregate_rankings(["X", "Y", "Z"], [["X", "Y", "Z"]] * 4)
        self.assertAlmostEqual(perfect["kendall_w"], 1.0, places=4)

        # Condorcet paradox (cycle A>B>C, B>C>A, C>A>B) -> no Condorcet winner, W == 0
        cycle = ngt_aggregate_rankings(
            ["A", "B", "C"],
            [["A", "B", "C"], ["B", "C", "A"], ["C", "A", "B"]],
        )
        self.assertIsNone(cycle["condorcet_winner"])
        self.assertAlmostEqual(cycle["kendall_w"], 0.0, places=4)

        # Exact tie-corrected Kendall's W for identical partial ballots and all-tied ballots
        partial_agree = ngt_aggregate_rankings(["A", "B", "C"], [["A"], ["A"]])
        self.assertAlmostEqual(partial_agree["kendall_w"], 1.0, places=4)

        all_tied = ngt_aggregate_rankings(["A", "B", "C"], [[], []])
        self.assertIsNone(all_tied["kendall_w"])


class TestFMEAEngine(unittest.TestCase):
    """Official AIAG-VDA 2019 1st Edition Action Priority matrix vs RPN trap and exhaustive 10x10x10 checks."""

    def test_rpn_trap_counterexample_and_official_cells(self) -> None:
        # Official AIAG-VDA 2019 RPN trap:
        # S9/O2/D7 -> RPN=126 (LOWER RPN!) yet MUST be AP='H'
        self.assertEqual(fmea_rpn(9, 2, 7), 126)
        self.assertEqual(fmea_action_priority(9, 2, 7), "H")
        # S3/O6/D8 -> RPN=144 (HIGHER RPN!) yet MUST be AP='L'
        self.assertEqual(fmea_rpn(3, 6, 8), 144)
        self.assertEqual(fmea_action_priority(3, 6, 8), "L")
        # Classic S3/O6/D6 (RPN=108) -> AP='L'
        self.assertEqual(fmea_rpn(3, 6, 6), 108)
        self.assertEqual(fmea_action_priority(3, 6, 6), "L")

        # Exact published AIAG-VDA 2019 1st Edition boundary cells
        official_spot_checks = {
            (9, 2, 5): "M",
            (9, 2, 3): "L",
            (9, 4, 1): "M",
            (9, 4, 2): "H",
            (9, 6, 1): "H",
            (9, 1, 10): "L",
            (7, 6, 1): "M",
            (7, 4, 6): "M",
            (7, 4, 7): "H",
            (7, 2, 5): "M",
            (7, 2, 4): "L",
            (4, 8, 5): "H",
            (4, 8, 4): "M",
            (4, 6, 2): "M",
            (4, 6, 1): "L",
            (4, 4, 7): "M",
            (4, 4, 6): "L",
            (2, 8, 5): "M",
            (2, 8, 4): "L",
            (1, 10, 10): "L",
        }
        for (s, o, d), expected_ap in official_spot_checks.items():
            with self.subTest(sod=(s, o, d)):
                self.assertEqual(fmea_action_priority(s, o, d), expected_ap)

    def test_exhaustive_10x10x10_official_distribution_and_monotonicity(self) -> None:
        self.assertEqual(len(AIAG_VDA_2019_AP_TABLE), 5)
        # Independent transcription of the published AIAG & VDA FMEA Handbook (1st Ed., June 2019)
        # Rows per S-band: (O 8-10, O 6-7, O 4-5, O 2-3, O 1); 4-char strings are D cols (7-10, 5-6, 2-4, 1)
        expected_handbook = {
            "9-10": ("HHHH", "HHHH", "HHHM", "HMLL", "LLLL"),
            "7-8":  ("HHHH", "HHHM", "HMMM", "MMLL", "LLLL"),
            "4-6":  ("HHMM", "MMML", "MLLL", "LLLL", "LLLL"),
            "2-3":  ("MMLL", "LLLL", "LLLL", "LLLL", "LLLL"),
            "1":    ("LLLL", "LLLL", "LLLL", "LLLL", "LLLL"),
        }

        def _expected_ap(s: int, o: int, d: int) -> str:
            sb = "9-10" if s >= 9 else ("7-8" if s >= 7 else ("4-6" if s >= 4 else ("2-3" if s >= 2 else "1")))
            oi = 0 if o >= 8 else (1 if o >= 6 else (2 if o >= 4 else (3 if o >= 2 else 4)))
            di = 0 if d >= 7 else (1 if d >= 5 else (2 if d >= 2 else 3))
            return expected_handbook[sb][oi][di]

        valid_levels = {"H", "M", "L"}
        grid: dict[tuple[int, int, int], str] = {}
        counts = {"H": 0, "M": 0, "L": 0}

        for s in range(1, 11):
            for o in range(1, 11):
                for d in range(1, 11):
                    ap = fmea_action_priority(s, o, d)
                    self.assertIn(ap, valid_levels)
                    self.assertEqual(ap, _expected_ap(s, o, d), f"Cell mismatch at (S={s}, O={o}, D={d})")
                    grid[(s, o, d)] = ap
                    counts[ap] += 1
                    # Official handbook invariants:
                    # S>=9 with O>=4 is NEVER 'L'; S==1 or O==1 is ALWAYS 'L'
                    if s >= 9 and o >= 4:
                        self.assertNotEqual(ap, "L", f"S={s}, O={o}, D={d} wrongly classified L")
                    if s == 1 or o == 1:
                        self.assertEqual(ap, "L", f"S={s}, O={o}, D={d} must be L")

        # Exact published AIAG-VDA 2019 1st Edition cell counts across all 1,000 tuples
        self.assertEqual(counts, {"H": 318, "M": 214, "L": 468})

        # Full monotonicity across S, O, and D (AP_ORDER: H=0 <= M=1 <= L=2)
        for s in range(1, 11):
            for o in range(1, 11):
                for d in range(1, 11):
                    cur = AP_ORDER[grid[(s, o, d)]]
                    if s < 10:
                        self.assertLessEqual(AP_ORDER[grid[(s + 1, o, d)]], cur)
                    if o < 10:
                        self.assertLessEqual(AP_ORDER[grid[(s, o + 1, d)]], cur)
                    if d < 10:
                        self.assertLessEqual(AP_ORDER[grid[(s, o, d + 1)]], cur)

        # Strict integer validation: reject out-of-range, bool, float, and string
        for bad in ((0, 5, 5), (11, 5, 5), (5, 0, 5), (5, 5, 11), (True, 5, 5), (5.5, 5, 5), ("5", 5, 5)):
            with self.assertRaises(ValueError):
                fmea_action_priority(*bad)  # type: ignore[arg-type]

    def test_aggregate_ratings_conservative_severity_strict_types_and_expected_ids(self) -> None:
        rows = [
            {"id": "FM-LOW", "failure_mode": "Cosmetic glitch", "S": [3, 3, 3], "O": [6, 6, 6], "D": [6, 6, 6]},
            {"id": "FM-CAT", "failure_mode": "Secret leak", "S": [4, 9, 5], "O": [2, 2, 3], "D": [7, 7, 8]},
        ]
        agg = fmea_aggregate_ratings(rows, severity_policy="max", expected_ids=["FM-LOW", "FM-CAT"])
        self.assertEqual(agg[0]["id"], "FM-CAT")
        self.assertEqual(agg[0]["S"], 9)  # conservative max preserves S=9!
        self.assertEqual(agg[0]["action_priority"], "H")
        self.assertEqual(agg[1]["id"], "FM-LOW")
        self.assertEqual(agg[1]["action_priority"], "L")

        # Strict non-coercive validation rejects bool/float inside rating lists
        for bad_row in (
            {"id": "FM-1", "failure_mode": "X", "S": [True, 5], "O": [3], "D": [3]},
            {"id": "FM-1", "failure_mode": "X", "S": [5.5], "O": [3], "D": [3]},
        ):
            with self.assertRaises(ValueError):
                fmea_aggregate_ratings([bad_row])

        # Conflicting failure_mode names sharing an ID MUST raise ValueError when strict_names=True
        self.assertFalse(fmea_names_compatible("Data loss", "Display typo"))
        self.assertFalse(fmea_names_compatible("DB failure", "UI failure"))
        self.assertFalse(fmea_names_compatible("온도 > 10", "온도 > 100"))
        self.assertFalse(fmea_names_compatible("온도 ≤ 0", "온도 ≥ 0"))
        self.assertFalse(fmea_names_compatible("TLS enabled", "TLS not enabled"))
        self.assertFalse(fmea_names_compatible("암호화 적용", "암호화 미적용"))
        self.assertFalse(fmea_names_compatible("데이터 유실", "데이터 유실 없음"))
        self.assertFalse(fmea_names_compatible("출력 1 MW", "출력 1 mW"))
        self.assertFalse(fmea_names_compatible("출력을 1 MW로 제한", "출력을 1 mW로 제한"))
        self.assertFalse(fmea_names_compatible("출력 > 0.05 MW", "출력 > 0.5 MW"))
        self.assertFalse(fmea_names_compatible("온도 > -10 °C", "온도 > 10 °C"))
        self.assertFalse(fmea_names_compatible("Buffer 10 kB", "Buffer 10 kb"))
        self.assertTrue(fmea_names_compatible("Latency > 200 ms", "Latency over 200 ms"))
        self.assertFalse(fmea_names_compatible("Latency > 200 ms", "Latency under 200 ms"))
        self.assertTrue(fmea_names_compatible("Data loss", "Data loss during disk crash"))
        # Round-5/6 FMEA numeric (incl. sentence-ending periods & scientific notation), preposition & SI guards:
        self.assertFalse(fmea_names_compatible("출력 > .5 MW", "출력 > 5 MW"))
        self.assertFalse(fmea_names_compatible("출력 > 1e3 W", "출력 > 1e6 W"))
        self.assertFalse(fmea_names_compatible("Risk score > 10.", "Risk score > 100."))
        self.assertFalse(fmea_names_compatible("Risk score > .5.", "Risk score > 5."))
        self.assertFalse(fmea_names_compatible("오류율 > 1e3.", "오류율 > 1e6."))
        self.assertFalse(fmea_names_compatible("오류율 > 1.5e-3.", "오류율 > 1.5e-6."))
        self.assertFalse(fmea_names_compatible("출력 > 1e3 W.", "출력 > 1e6 W."))
        self.assertFalse(fmea_names_compatible("TLS 1.2.3", "TLS 1.2.4"))
        self.assertTrue(fmea_names_compatible("Risk score > 10.", "Risk score > 10"))
        self.assertTrue(fmea_names_compatible("출력 > .5 MW", "출력 > 0.5 MW"))
        self.assertTrue(fmea_names_compatible("출력 > .5 MW.", "출력 > 0.5 MW"))
        self.assertTrue(fmea_names_compatible("출력 > 1e3 W", "출력 > 1000 W"))
        self.assertFalse(fmea_names_compatible("출력 > 0.5 MW", "출력 초과"))
        self.assertFalse(fmea_names_compatible("Failure probability > 0.5%.", "Failure probability > 0.5."))
        self.assertFalse(fmea_names_compatible("Failure probability > 0.5%", "Failure probability > 0.5‰"))
        self.assertFalse(fmea_names_compatible("Failure probability > 0.5‰", "Failure probability > 0.5‱"))
        self.assertTrue(fmea_names_compatible("Failure probability > 0.5%", "Failure probability > 0.5％"))
        self.assertFalse(fmea_names_compatible("Failure probability > 0.5%p.", "Failure probability > 0.5%."))
        self.assertFalse(fmea_names_compatible("Failure probability > 0.5%p.", "Failure probability > 0.5."))
        self.assertFalse(fmea_names_compatible("Failure rate > 0.5%/yr", "Failure rate > 0.5%/day"))
        self.assertFalse(fmea_names_compatible("Rate > 0.5% / yr", "Rate > 0.5% / day"))
        self.assertTrue(fmea_names_compatible("Rate > 0.5%/yr", "Rate > 0.5% / yr"))
        self.assertFalse(fmea_names_compatible("Failure rate > 0.5%/yr", "Failure rate > 0.5%"))
        self.assertFalse(fmea_names_compatible("Rate (%) > 0.5", "Rate > 0.5"))
        self.assertFalse(fmea_names_compatible("Cost > -$100", "Cost > $100"))
        self.assertFalse(fmea_names_compatible("Cost > $100/day", "Cost > $100/yr"))
        self.assertFalse(fmea_names_compatible("Cost > $100 / day", "Cost > $100 / yr"))
        self.assertFalse(fmea_names_compatible("Cost > $100 per day", "Cost > $100 per yr"))
        self.assertTrue(fmea_names_compatible("Cost > $100/day", "Cost > $100 / day"))
        self.assertFalse(fmea_names_compatible("Cost ($) > 100", "Cost (€) > 100"))
        self.assertFalse(fmea_names_compatible("Cost ($/day) > 100", "Cost ($/yr) > 100"))
        self.assertFalse(fmea_names_compatible("Latency (ms) > 100", "Latency (s) > 100"))
        self.assertFalse(fmea_names_compatible("Cost (USD) > 100", "Cost (EUR) > 100"))
        self.assertFalse(fmea_names_compatible("Events > 100 / day", "Events > 100 / yr"))
        self.assertFalse(fmea_names_compatible("Timeout > 10 sec", "Timeout > 10 hrs"))
        self.assertFalse(fmea_names_compatible("Cost > $100", "Cost > €100"))
        self.assertFalse(fmea_names_compatible("Cost > $100", "Cost > 100"))
        self.assertFalse(fmea_names_compatible("Cost > 100€", "Cost > 100"))
        self.assertTrue(fmea_names_compatible("Error(s) detected", "Error(s) detected in worker"))
        self.assertFalse(fmea_names_compatible("저항을 1 MΩ로 제한", "저항을 1 mΩ로 제한"))
        self.assertFalse(fmea_names_compatible("에너지를 1 MWh로 제한", "에너지를 1 mWh로 제한"))
        self.assertTrue(fmea_names_compatible("Refresh token race under peak load", "Refresh token race"))
        self.assertTrue(fmea_names_compatible("Failover over primary region", "Failover"))
        # Lexical negation equivalence ("had no" <-> "lacked") without relaxing polarity inversion checks
        self.assertTrue(
            fmea_names_compatible(
                "Full-title watchability had no repeatable measurement",
                "Full-title watchability lacked repeatable measurement",
            )
        )
        self.assertFalse(
            fmea_names_compatible(
                "Full-title watchability had repeatable measurement",
                "Full-title watchability lacked repeatable measurement",
            )
        )
        self.assertFalse(fmea_names_compatible("Audit logging present", "Audit logging missing"))
        # Strict aggregation MUST reject H->L downgrade across .5/5, 1e3/1e6, and sentence-period thresholds!
        for canon_label, bad_label in (
            ("출력 > .5 MW", "출력 > 5 MW"),
            ("출력 > 1e3 W", "출력 > 1e6 W"),
            ("Risk score > 10.", "Risk score > 100."),
            ("Risk score > .5.", "Risk score > 5."),
            ("오류율 > 1e3.", "오류율 > 1e6."),
            ("Failure probability > 0.5%.", "Failure probability > 0.5."),
            ("Failure probability > 0.5%", "Failure probability > 0.5‰"),
            ("Rate > 0.5% / yr", "Rate > 0.5% / day"),
            ("Cost > $100/day", "Cost > $100/yr"),
            ("Cost ($) > 100", "Cost (€) > 100"),
        ):
            with self.assertRaises(ValueError):
                fmea_aggregate_ratings(
                    [
                        {"evaluator_id": "A", "id": "FM-01", "failure_mode": canon_label, "S": 9, "O": 4, "D": 2},
                        {"evaluator_id": "B", "id": "FM-01", "failure_mode": bad_label, "S": 9, "O": 1, "D": 1},
                    ],
                    expected_ids=["FM-01"],
                    canonical_names={"FM-01": canon_label},
                    strict_names=True,
                )

        # B-5: Cross-ID row swaps MUST be rejected even for word-unit / semantic pairs!
        for c1, c2 in (
            ("복구에 3일 소요", "복구에 3시간 소요"),
            ("복구 시간 30분 초과", "복구 시간 30초 초과"),
            ("손실 1 billion 발생", "손실 1 million 발생"),
            ("Failover to primary node fails", "Failover to replica node fails"),
        ):
            with self.assertRaises(ValueError):
                fmea_aggregate_ratings(
                    [
                        {"evaluator_id": "e1", "id": "FM-01", "failure_mode": c2, "S": 2, "O": 1, "D": 1},
                        {"evaluator_id": "e1", "id": "FM-02", "failure_mode": c1, "S": 9, "O": 4, "D": 7},
                    ],
                    expected_ids=["FM-01", "FM-02"],
                    canonical_names={"FM-01": c1, "FM-02": c2},
                    strict_names=True,
                )
        with self.assertRaises(ValueError):
            fmea_aggregate_ratings(
                [
                    {"id": "FM-01", "failure_mode": "Database corruption", "S": 9, "O": 3, "D": 7},
                    {"id": "FM-01", "failure_mode": "Minor CSS alignment", "S": 2, "O": 3, "D": 2},
                ],
                strict_names=True,
            )
        # canonical_names check rejects incompatible submitted name even when expected_ids matches!
        with self.assertRaises(ValueError):
            fmea_aggregate_ratings(
                [{"evaluator_id": "e1", "id": "FM-01", "failure_mode": "Display typo", "S": 2, "O": 3, "D": 2}],
                expected_ids=["FM-01"],
                canonical_names={"FM-01": "Data loss"},
                strict_names=True,
            )

        # expected_ids rejects unexpected IDs, missing IDs, and incomplete per-evaluator submissions
        with self.assertRaises(ValueError):
            fmea_aggregate_ratings(rows, expected_ids=["FM-LOW", "FM-CAT", "FM-MISSING"])
        with self.assertRaises(ValueError):
            fmea_aggregate_ratings(
                [
                    {"evaluator_id": "e1", "id": "FM-01", "failure_mode": "A", "S": 5, "O": 5, "D": 5},
                    {"evaluator_id": "e1", "id": "FM-02", "failure_mode": "B", "S": 5, "O": 5, "D": 5},
                    {"evaluator_id": "e2", "id": "FM-01", "failure_mode": "A", "S": 6, "O": 5, "D": 5},
                ],
                expected_ids=["FM-01", "FM-02"],
            )


class TestSODAEngine(unittest.TestCase):
    """SODA causal graph tails, heads, hubs, cycles, potent options, and Mermaid output."""

    def test_acyclic_graph_tails_heads_hubs_potent_and_mermaid(self) -> None:
        nodes = {
            "A": "부적절한 성과평가체계",
            "B": "단기성과 중심 업무",
            "C": "장기 기술개발 부족",
            "D": "핵심 인력 이탈",
            "E": "시장조사 부족",
            "F": "고객 수요 반영 부족",
            "G": "제품 경쟁력 저하",
            "H": "신규 사업 성과 저조",
            "I": "고객 이탈 증가",
        }
        edges = [
            ("A", "B", "+"),
            ("B", "C", "+"),
            ("D", "C", "+"),
            ("E", "F", "+"),
            ("C", "G", "+"),
            ("F", "G", "+"),
            ("G", "H", "+"),
            ("F", "I", "+"),
        ]
        res = soda_analyze_map(nodes, edges)
        self.assertEqual(set(res["tails"]), {"A", "D", "E"})
        self.assertEqual(set(res["heads"]), {"H", "I"})
        self.assertFalse(res["has_feedback_loop"])
        self.assertEqual(res["feedback_loops"], [])
        # E reaches BOTH H and I (2 heads), while A and D reach only H (1 head)
        self.assertEqual(res["potent_options"][0]["node_id"], "E")
        self.assertEqual(res["potent_options"][0]["reachable_heads_count"], 2)
        # Centrality hubs include C (deg=3), G (deg=3), F (deg=3)
        hub_names = {name for name, _ in res["top_hubs"][:3]}
        self.assertEqual(hub_names, {"장기 기술개발 부족", "고객 수요 반영 부족", "제품 경쟁력 저하"})

        mermaid = soda_to_mermaid(nodes, edges, direction="TD")
        self.assertTrue(mermaid.startswith("flowchart TD"))
        self.assertIn('A["부적절한 성과평가체계"]', mermaid)
        self.assertIn('A -->|"+"| B', mermaid)

    def test_feedback_loop_cycle_detection_scc_self_loops_and_mermaid_quotes(self) -> None:
        nodes = {"T": "Tech Debt", "S": "Slow Delivery", "H": "Hasty Hacks", "O": "Outages"}
        edges = [("T", "S"), ("S", "H"), ("H", "T"), ("T", "O")]
        res = soda_analyze_map(nodes, edges)
        self.assertTrue(res["has_feedback_loop"])
        self.assertFalse(res["cycles_truncated"])
        self.assertGreaterEqual(len(res["feedback_loops"]), 1)
        loop_nodes = set(res["feedback_loops"][0]["node_ids"])
        self.assertEqual(loop_nodes, {"T", "S", "H"})

        # Self-loop detection
        self_res = soda_analyze_map({"A": "Runaway Retries", "B": "Outage"}, [("A", "A"), ("A", "B")])
        self.assertTrue(self_res["has_feedback_loop"])
        self.assertEqual(self_res["feedback_loops"][0]["node_ids"], ["A", "A"])

        # Deep 1,500-node acyclic chain MUST NOT hit Python RecursionError (iterative Tarjan SCC!)
        chain_nodes = {f"N{i}": f"Step {i}" for i in range(1500)}
        chain_edges = [(f"N{i}", f"N{i + 1}") for i in range(1499)]
        chain_res = soda_analyze_map(chain_nodes, chain_edges)
        self.assertFalse(chain_res["has_feedback_loop"])
        self.assertEqual(chain_res["tails"], ["N0"])
        self.assertEqual(chain_res["heads"], ["N1499"])

        # Bounded cycle enumeration on dense K6 clique respects max_cycles and flags cycles_truncated
        k6_nodes = {f"K{i}": f"Node {i}" for i in range(6)}
        k6_edges = [(f"K{i}", f"K{j}") for i in range(6) for j in range(6) if i != j]
        k6_res = soda_analyze_map(k6_nodes, k6_edges, max_cycles=5, max_steps=1000)
        self.assertTrue(k6_res["has_feedback_loop"])
        self.assertTrue(k6_res["cycles_truncated"])
        self.assertEqual(len(k6_res["feedback_loops"]), 5)

        # Mermaid quote escaping preserves distinction between double quotes (#quot;) and single quotes (')
        mmd = soda_to_mermaid({"Q1": 'Say "hi"', "Q2": "Say 'hi'"}, [("Q1", "Q2", "+")])
        self.assertIn('Q1["Say #quot;hi#quot;"]', mmd)
        self.assertIn('Q2["Say \'hi\'"]', mmd)

        # soda_normalize_label preserves ASCII/Unicode operators, decimals, AND SI unit case (incl. Hangul-glued!)
        self.assertNotEqual(soda_normalize_label("온도 < 0"), soda_normalize_label("온도 > 0"))
        self.assertNotEqual(soda_normalize_label("온도 ≤ 0"), soda_normalize_label("온도 ≥ 0"))
        self.assertNotEqual(soda_normalize_label("출력 1 MW"), soda_normalize_label("출력 1 mW"))
        self.assertNotEqual(soda_normalize_label("출력을 1 MW로 제한"), soda_normalize_label("출력을 1 mW로 제한"))
        self.assertNotEqual(soda_normalize_label("출력 > 0.05 MW"), soda_normalize_label("출력 > 0.5 MW"))
        self.assertNotEqual(soda_normalize_label("latency <= 100ms"), soda_normalize_label("latency >= 100ms"))


class TestDelphiStatsEngine(unittest.TestCase):
    """Blind shuffle completeness, speaker mention scrubbing, and numeric convergence."""

    def test_blind_shuffle_completeness(self) -> None:
        panelists = ["claude_arch", "codex_red", "grok_contra", "gemini_ux"]
        bmap = delphi_blind_shuffle(panelists, seed=42)
        self.assertEqual(set(bmap.keys()), {"Expert A", "Expert B", "Expert C", "Expert D"})
        self.assertEqual(set(bmap.values()), set(panelists))
        # Also verify cryptographic default (seed=None)
        bmap_rand = delphi_blind_shuffle(panelists, seed=None)
        self.assertEqual(set(bmap_rand.values()), set(panelists))

    def test_scrub_speaker_mentions_english_korean_extra_terms_and_agenda_nouns(self) -> None:
        sample = (
            "As Claude (claude-opus-5-6) from Anthropic, I disagree with Codex (gpt-6.3-astra) "
            "from OpenAI, Gemini 4 Neon High from Google DeepMind / Antigravity, agy, cursor-agent, "
            "As Cursor I note As Google's model agrees; As Composer I argue p_claude, p_cursor, and p_codex_1 "
            "differ from Grok 4.7 from xAI.\n"
            "한국어 혼합: Claude는 신중하고 Codex가 빠르며 Gemini를 거쳐 Antigravity에서 "
            "Grok의 반론과 OpenAI의 견해, Anthropic가 만든 모델과 xAI의 접근을 비교했다.\n"
            "Custom alias: SecretPanelAlias42."
        )
        scrubbed = scrub_speaker_mentions(sample, extra_terms=["SecretPanelAlias42"])
        for leaked in (
            "claude",
            "codex",
            "gemini",
            "antigravity",
            "grok",
            "openai",
            "anthropic",
            "xai",
            "deepmind",
            "gpt-6.3",
            "p_claude",
            "p_cursor",
            "p_codex_1",
            "cursor-agent",
            "agy",
            "composer",
            "secretpanelalias42",
        ):
            self.assertNotIn(leaked, scrubbed.lower(), f"Brand/model leaked in scrubbed output: {scrubbed}")
        self.assertNotIn("as cursor", scrubbed.lower())
        self.assertNotIn("as google", scrubbed.lower())

        # Legitimate agenda product & engineering nouns MUST be preserved (even with Korean particles)!
        agenda_text = (
            "Compare Google Cloud vs AWS, Google login, Google Workspace, OpenAI API, Anthropic SDK, "
            "cursor-based pagination, and PostgreSQL cursor performance; "
            "한국어 안건: 구글 클라우드와 구글 워크스페이스, 구글 로그인, DB cursor는, SQL cursor가, pagination cursor는 안전."
        )
        preserved = scrub_speaker_mentions(agenda_text)
        for keep in (
            "Google Cloud",
            "AWS",
            "Google login",
            "Google Workspace",
            "OpenAI API",
            "Anthropic SDK",
            "cursor-based pagination",
            "PostgreSQL cursor",
            "구글 클라우드",
            "구글 워크스페이스",
            "구글 로그인",
            "DB cursor는",
            "SQL cursor가",
            "pagination cursor는",
        ):
            self.assertIn(keep, preserved, f"Legitimate agenda/engineering term mangled: {preserved}")

    def test_numeric_convergence(self) -> None:
        conv = delphi_numeric_convergence([10, 20, 40, 80], [22, 25, 28, 30])
        self.assertTrue(conv["iqr_narrowed"])
        self.assertTrue(conv["converged_tighter"])
        self.assertGreater(conv["iqr_reduction_pct"], 50.0)


class TestTriageEngine(unittest.TestCase):
    """Verify all v1 triage bug fixes and schema conformance."""

    @staticmethod
    def _base_anchor(require_adopt: bool = True) -> dict:
        return {
            "goal_summary": "Ship clean-room suite",
            "beneficiary_persona": {
                "role_and_context": "Solo builder",
                "core_pain_points": ["Token bloat"],
                "constraints_and_scarcity": ["Zero paid APIs"],
                "instant_rejection_triggers": ["Bureaucratic forms"],
            },
            "immutable_non_negotiables": ["Zero external deps", "Read-only sandbox"],
            "anchor_invariants": [
                {"name": "stdlib_only", "must_contain": ["stdlib"], "must_not_contain": ["pip install openai"]}
            ],
            "convergence_criteria": {
                "min_viability_score": 82,
                "min_persona_acceptance_score": 82,
                "max_critical_issues": 0,
                "must_have_deliverables": ["CLI", "Tests"],
                "require_immediate_adoption": require_adopt,
            },
        }

    def test_immutable_anchors_intact_real_failure_cases(self) -> None:
        anchor = self._base_anchor()
        clean_rt = {"viability_score": 90, "attack_vectors": [], "immutable_anchors_intact": True}
        clean_pr = {
            "acceptance_score": 90,
            "would_adopt_immediately": True,
            "rejection_points": [],
            "over_engineered_bloat_to_cut": [],
        }

        # Case 1: Draft breaks anchor_invariants (contains forbidden term & misses required term)
        intact, viols = check_immutable_anchors(anchor, clean_rt, clean_pr, draft_text="Run pip install openai")
        self.assertFalse(intact)
        self.assertGreaterEqual(len(viols), 2)

        verdict = evaluate_triage_gate(anchor, clean_rt, clean_pr, iteration=1, draft_text="Run pip install openai")
        self.assertFalse(verdict["immutable_anchors_intact"])
        self.assertFalse(verdict["converged"])
        self.assertTrue(any(p["priority"] == "P0_DEALBREAKER" for p in verdict["approved_patches"]))
        # Neutral English directive tags (zero mixed-language leakage!)
        self.assertTrue(
            any(p["exact_directive"].startswith("[IMMUTABLE ANCHOR VIOLATION]") for p in verdict["approved_patches"])
        )

        # Case 2: RedTeam explicitly flags immutable_anchors_intact=False
        rt_broken = dict(clean_rt, immutable_anchors_intact=False, missing_deliverables=["Tests"])
        verdict2 = evaluate_triage_gate(anchor, rt_broken, clean_pr, iteration=1, draft_text="Pure stdlib CLI")
        self.assertFalse(verdict2["immutable_anchors_intact"])
        self.assertFalse(verdict2["converged"])

    def test_balanced_persona_redteam_slots_no_starvation(self) -> None:
        anchor = self._base_anchor()
        pr = {
            "acceptance_score": 70,
            "would_adopt_immediately": False,
            "rejection_points": [
                {
                    "id": f"PR-0{i}",
                    "severity": "MAJOR",
                    "friction_type": "COGNITIVE_OVERLOAD",
                    "trigger_section": f"SecP{i}",
                    "persona_complaint": "Too complex",
                    "simplification_demand": f"Simplify {i}",
                }
                for i in range(1, 5)  # 4 Persona MAJORs!
            ],
            "over_engineered_bloat_to_cut": [],
        }
        rt = {
            "viability_score": 72,
            "attack_vectors": [
                {
                    "id": f"RT-0{i}",
                    "severity": "MAJOR",
                    "category": "EXECUTION_BOTTLENECK",
                    "target_quote_or_section": f"SecR{i}",
                    "failure_scenario": "Slow",
                    "concrete_remediation": f"Fix {i}",
                }
                for i in range(1, 4)  # 3 RedTeam MAJORs!
            ],
        }
        verdict = evaluate_triage_gate(anchor, rt, pr, iteration=1)
        p1_patches = [p for p in verdict["approved_patches"] if p["priority"] == "P1_HIGH_VALUE"]
        pr_kept = [p for p in p1_patches if "Persona MAJOR" in p["source_id"]]
        rt_kept = [p for p in p1_patches if "RedTeam MAJOR" in p["source_id"]]
        # Persona capped at 3; RedTeam MUST get all 3 (never starved!)
        self.assertEqual(len(pr_kept), 3)
        self.assertEqual(len(rt_kept), 3)
        # Validate against triage_schema.json
        _, schema = load_schema("triage_schema.json")
        validate_payload(verdict, schema, label="TriageVerdict")

    def test_hidden_cost_and_unflagged_security_never_auto_dropped_on_bloat(self) -> None:
        anchor = self._base_anchor()
        pr = {
            "acceptance_score": 75,
            "would_adopt_immediately": True,
            "rejection_points": [],
            "over_engineered_bloat_to_cut": ["Heavy signoff form", "Extra approval committee"],
        }
        rt = {
            "viability_score": 75,
            "attack_vectors": [
                {
                    "id": "RT-COST",
                    "severity": "MAJOR",
                    "category": "HIDDEN_COST_OR_COMPLEXITY",
                    "target_quote_or_section": "Budget",
                    "failure_scenario": "Unbounded cloud spend",
                    "concrete_remediation": "Cap budget",
                },
                {
                    "id": "RT-SEC-UNFLAGGED",
                    "severity": "MAJOR",
                    "category": "SECURITY_OR_RELIABILITY",
                    "target_quote_or_section": "Auth",
                    "failure_scenario": "Token refresh bypass",
                    "concrete_remediation": "Validate refresh audience",
                },
                {
                    "id": "RT-BUREAU-FLAGGED",
                    "severity": "MAJOR",
                    "category": "SECURITY_OR_RELIABILITY",
                    "target_quote_or_section": "Process",
                    "failure_scenario": "No 5-step manual signoff",
                    "concrete_remediation": "Add manual approval log",
                    "is_defensive_bloat": True,
                },
                {
                    "id": "RT-HARD-SEC",
                    "severity": "MAJOR",
                    "category": "SECURITY_OR_RELIABILITY",
                    "target_quote_or_section": "Sandbox",
                    "failure_scenario": "Escapes read-only sandbox",
                    "concrete_remediation": "Keep deny rules",
                    "is_defensive_bloat": True,
                    "is_hard_security_boundary": True,
                },
            ],
        }
        verdict = evaluate_triage_gate(anchor, rt, pr, iteration=1)
        approved_ids = [p["source_id"] for p in verdict["approved_patches"]]
        dropped_ids = [d["source_id"] for d in verdict["dropped_critiques"]]
        # HIDDEN_COST_OR_COMPLEXITY, unflagged SECURITY_OR_RELIABILITY, and hard security boundary ALL survive!
        self.assertTrue(any("RT-COST" in sid for sid in approved_ids))
        self.assertTrue(any("RT-SEC-UNFLAGGED" in sid for sid in approved_ids))
        self.assertTrue(any("RT-HARD-SEC" in sid for sid in approved_ids))
        self.assertTrue(any("[HUMAN_REVIEW_REQUIRED]" in w and "RT-SEC-UNFLAGGED" in w for w in verdict["advisory_warnings"]))
        # ONLY explicitly flagged is_defensive_bloat=True (non-hard-security) is dropped!
        self.assertIn("RT-BUREAU-FLAGGED", dropped_ids)
        self.assertNotIn("RT-SEC-UNFLAGGED", dropped_ids)

        # Security-exempt MAJORs ranked 4th+ MUST NEVER be dropped by the top-3 RedTeam MAJOR cap!
        rt_many = {
            "viability_score": 70,
            "attack_vectors": [
                {
                    "id": f"RT-REG-{i}",
                    "severity": "MAJOR",
                    "category": "EXECUTION_BOTTLENECK",
                    "target_quote_or_section": f"Sec{i}",
                    "failure_scenario": "Slow",
                    "concrete_remediation": f"Fix {i}",
                }
                for i in range(1, 5)  # 4 regular MAJORs (4th deferred by cap=3)
            ]
            + [
                {
                    "id": "RT-SEC-4TH",
                    "severity": "MAJOR",
                    "category": "SECURITY_OR_RELIABILITY",
                    "target_quote_or_section": "Secrets",
                    "failure_scenario": "Unmasked credential",
                    "concrete_remediation": "Redact secrets",
                },
                {
                    "id": "RT-HARD-5TH",
                    "severity": "MAJOR",
                    "category": "EXECUTION_BOTTLENECK",
                    "target_quote_or_section": "Boundary",
                    "failure_scenario": "Privilege escalation",
                    "concrete_remediation": "Lock boundary",
                    "is_hard_security_boundary": True,
                },
            ],
        }
        v_cap = evaluate_triage_gate(anchor, rt_many, pr, iteration=1, max_redteam_majors=3)
        cap_approved = [p["source_id"] for p in v_cap["approved_patches"]]
        cap_dropped = [d["source_id"] for d in v_cap["dropped_critiques"]]
        self.assertTrue(any("RT-SEC-4TH" in s for s in cap_approved))
        self.assertTrue(any("RT-HARD-5TH" in s for s in cap_approved))
        self.assertTrue(any("RT-REG-4" in s for s in cap_dropped))
        self.assertFalse(any("RT-SEC-4TH" in s or "RT-HARD-5TH" in s for s in cap_dropped))

    def test_detect_oscillation_ping_pong_consecutive_and_seesaw(self) -> None:
        v1 = {
            "iteration": 1,
            "scores": {"redteam_viability": 75, "persona_acceptance": 85},
            "approved_patches": [
                {"source_id": "PR-01 (Persona MAJOR)", "target_section": "Onboarding Flow"}
            ],
        }
        v2 = {
            "iteration": 2,
            "scores": {"redteam_viability": 85, "persona_acceptance": 72},
            "approved_patches": [
                {"source_id": "RT-01 (RedTeam MAJOR)", "target_section": "Onboarding Flow"}
            ],
        }
        osc = detect_oscillation([v1], v2)
        self.assertTrue(osc["oscillation_detected"])
        self.assertEqual(len(osc["ping_pong_targets"]), 1)
        self.assertEqual(osc["ping_pong_targets"][0]["reason"], "opposing_sides_ping_pong")

        # Non-consecutive iteration jump (1 -> 3) MUST NOT falsely flag oscillation
        v3_gap = dict(v2, iteration=3)
        osc_gap = detect_oscillation([v1], v3_gap)
        self.assertFalse(osc_gap["oscillation_detected"])

        # Simultaneous agreement (both sides flagging same section in both rounds) is NOT ping-pong
        both_r1 = {
            "iteration": 1,
            "scores": {"redteam_viability": 75, "persona_acceptance": 75},
            "approved_patches": [
                {"source_id": "PR-01 (Persona MAJOR)", "target_section": "Onboarding Flow"},
                {"source_id": "RT-01 (RedTeam MAJOR)", "target_section": "Onboarding Flow"},
            ],
        }
        both_r2 = {
            "iteration": 2,
            "scores": {"redteam_viability": 78, "persona_acceptance": 78},
            "approved_patches": [
                {"source_id": "PR-02 (Persona MAJOR)", "target_section": "Onboarding Flow"},
                {"source_id": "RT-02 (RedTeam MAJOR)", "target_section": "Onboarding Flow"},
            ],
        }
        osc_both = detect_oscillation([both_r1], both_r2)
        self.assertFalse(osc_both["oscillation_detected"])

        # Score seesaw check across 3 strictly consecutive rounds
        v3 = {
            "iteration": 3,
            "scores": {"redteam_viability": 74, "persona_acceptance": 86},
            "approved_patches": [],
        }
        osc_seesaw = detect_oscillation([v1, v2], v3)
        self.assertTrue(osc_seesaw["score_seesaw"])
        self.assertTrue(osc_seesaw["oscillation_detected"])

    def test_would_adopt_immediately_gating_and_combined_score(self) -> None:
        rt = {"viability_score": 92, "attack_vectors": [], "immutable_anchors_intact": True}
        pr_no = {
            "acceptance_score": 88,
            "would_adopt_immediately": False,
            "rejection_points": [],
            "over_engineered_bloat_to_cut": [],
        }
        # Default require_immediate_adoption=True -> MUST NOT converge!
        v_blocked = evaluate_triage_gate(self._base_anchor(require_adopt=True), rt, pr_no, iteration=2)
        self.assertFalse(v_blocked["converged"])
        self.assertIn("would_adopt_immediately", v_blocked["convergence_reason"])

        # Opt-out require_immediate_adoption=False -> converges with explicit advisory warning
        v_advisory = evaluate_triage_gate(self._base_anchor(require_adopt=False), rt, pr_no, iteration=2)
        self.assertTrue(v_advisory["converged"])
        self.assertTrue(any("would_adopt_immediately" in w for w in v_advisory["advisory_warnings"]))

        # Combined score penalizes reluctance / criticals / broken anchors
        s_clean = compute_combined_score(90, 90, 0, 0, True, True)
        s_reluctant = compute_combined_score(90, 90, 0, 0, False, True)
        self.assertGreater(s_clean, s_reluctant)
        self.assertEqual(score_verdict(v_advisory), v_advisory["combined_score"])


class TestRouterAndCatalog(unittest.TestCase):
    """15-method catalog completeness and 2-of-3 rule warnings on trivial tasks."""

    def test_catalog_has_all_15_methods_across_5_functions(self) -> None:
        catalog = load_catalog()
        self.assertEqual(catalog["version"], "2.1.0")
        self.assertEqual(
            catalog["status_counts"],
            {"cli_runner": 10, "cli_calculator": 1, "spec_only": 4, "total": 15},
        )
        methods = list_methods()
        self.assertEqual(len(methods), 15)
        expected_ids = {
            "delphi", "ngt", "ahp", "da_loop", "di", "soda", "logic_model",
            "cta", "idea", "rcf", "scenario_planning", "premortem", "fmea", "bsc", "aar",
        }
        self.assertEqual({m["id"] for m in methods}, expected_ids)
        self.assertEqual(len(list_methods(implementation_status="cli_runner")), 10)
        self.assertEqual([m["id"] for m in list_methods(implementation_status="cli_calculator")], ["rcf"])
        self.assertEqual(
            {m["id"] for m in list_methods(implementation_status="spec_only")},
            {"logic_model", "cta", "scenario_planning", "bsc"},
        )
        self.assertEqual(
            set(catalog["functions"].keys()),
            {"extract", "structure", "deliberate", "challenge", "learn"},
        )
        self.assertEqual(get_method("fmea")["math_engine"], "fmea")

    def test_two_of_three_rule_warns_on_trivial_tasks_and_routes_high_stakes(self) -> None:
        triv_en = route_problem("Fix a quick typo and formatting in README")
        self.assertTrue(triv_en["trivial_task_detected"])
        self.assertTrue(triv_en["skip_suite"])
        self.assertIsNotNone(triv_en["overkill_warning"])
        self.assertEqual(triv_en["recommended_methods"], [])

        triv_ko = route_problem("변수명 변경하고 오타 간단한 수정")
        self.assertTrue(triv_ko["trivial_task_detected"])
        self.assertTrue(triv_ko["skip_suite"])
        self.assertIsNotNone(triv_ko["overkill_warning"])

        high_stakes = route_problem(
            "Cross-project irreversible database migration with OAuth security boundary: "
            "run pre-mortem failure analysis and FMEA severity scoring"
        )
        self.assertFalse(high_stakes["skip_suite"])
        self.assertTrue(high_stakes["two_of_three"]["heavy_panel_warranted"])
        self.assertIsNone(high_stakes["overkill_warning"])
        self.assertEqual(high_stakes["recommended_pipeline"], "premortem-to-fmea")

        # Strategic Korean market-entry query triggers 2-of-3 and recommends runnable DI / Delphi
        strat_ko = route_problem("내년에 일본 시장에 진출해야 할까?")
        self.assertFalse(strat_ko["skip_suite"])
        self.assertTrue(strat_ko["two_of_three"]["heavy_panel_warranted"])
        self.assertTrue(any(m["id"] == "di" for m in strat_ko["recommended_methods"]))
        self.assertIn("dsuite run di", strat_ko["runnable_next_steps"])

        # File extension rename ("확장자") & local docs launch MUST NOT falsely trigger 2-of-3 heavy panel!
        ext_ko = route_problem("파일 확장자를 .txt에서 .md로 바꿔줘")
        self.assertTrue(ext_ko["trivial_task_detected"])
        self.assertFalse(ext_ko["two_of_three"]["heavy_panel_warranted"])
        self.assertTrue(ext_ko["skip_suite"])

        local_docs = route_problem("launch the platform docs site locally")
        self.assertTrue(local_docs["trivial_task_detected"])
        self.assertFalse(local_docs["two_of_three"]["heavy_panel_warranted"])
        self.assertTrue(local_docs["skip_suite"])

        # Security/credential leak on dev server MUST NEVER be skipped as trivial!
        sec_dev = route_problem("Our dev server secrets leaked; rotate credentials across all services?")
        self.assertFalse(sec_dev["trivial_task_detected"])
        self.assertTrue(sec_dev["two_of_three"]["security_boundary"])
        self.assertTrue(sec_dev["two_of_three"]["heavy_panel_warranted"])
        self.assertFalse(sec_dev["skip_suite"])
        self.assertGreaterEqual(len(sec_dev["recommended_methods"]), 1)

        # Round-5 router overrides: hacked / 해킹 & locally + pricing/migration MUST NEVER be skipped!
        for non_trivial_q in (
            "Our dev server got hacked; how should we contain and recover?",
            "개발 서버 해킹 사고 대응 절차 수립",
            "Should we change our pricing model for locally hosted enterprise tiers?",
            "Should we migrate our PostgreSQL database locally before cloud rollout?",
        ):
            with self.subTest(non_trivial_query=non_trivial_q):
                r_nt = route_problem(non_trivial_q)
                self.assertFalse(r_nt["trivial_task_detected"])
                self.assertFalse(r_nt["skip_suite"])
                self.assertGreaterEqual(len(r_nt["recommended_methods"]), 1)

        # Round-5 general SI unit case preservation across NGT & SODA (MΩ/mΩ, MWh/mWh, .5/5, 1e3/1e6)
        from dsuite.math_engines.soda import soda_normalize_label
        for pair in (
            ("저항을 1 MΩ로 제한", "저항을 1 mΩ로 제한"),
            ("에너지를 1 MWh로 제한", "에너지를 1 mWh로 제한"),
            ("대역폭을 10 MB/s로 제한", "대역폭을 10 Mb/s로 제한"),
            ("출력 > .5 MW 제한", "출력 > 5 MW 제한"),
            ("출력 > 1e3 W 제한", "출력 > 1e6 W 제한"),
        ):
            with self.subTest(unit_pair=pair):
                ded = ngt_dedup_ideas([pair[0], pair[1], "가동 정지"])
                self.assertEqual(len(ded["unique_ideas"]), 3)
                self.assertNotEqual(soda_normalize_label(pair[0]), soda_normalize_label(pair[1]))
        # U+2126 OHM SIGN canonicalizes cleanly to U+03A9 GREEK CAPITAL LETTER OMEGA
        self.assertEqual(soda_normalize_label("1 M\u2126로"), soda_normalize_label("1 M\u03a9로"))

        # Pricing decision query ("가격을 20% 올려야 할까?") cleanly recommends runnable methods (di/idea/ahp)
        price_ko = route_problem("가격을 20% 올려야 할까?")
        self.assertFalse(price_ko["skip_suite"])
        self.assertGreaterEqual(len(price_ko["recommended_methods"]), 1)
        self.assertGreaterEqual(len(price_ko["runnable_next_steps"]), 1)
        self.assertTrue(any(m["id"] in ("di", "idea", "ahp") for m in price_ko["recommended_methods"]))

        # Spec-only query (BSC) honestly exposes spec_only AND includes a runnable CLI companion
        bsc_res = route_problem("Design a Balanced Scorecard (BSC) KPI dashboard for our org")
        self.assertTrue(
            any(m["id"] == "bsc" and m["implementation_status"] == "spec_only" for m in bsc_res["recommended_methods"])
        )
        self.assertGreaterEqual(len(bsc_res["runnable_next_steps"]), 1)
        self.assertTrue(any("dsuite run" in cmd for cmd in bsc_res["runnable_next_steps"]))


if __name__ == "__main__":
    unittest.main()
