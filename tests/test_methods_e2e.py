"""End-to-end mock-provider tests for all method runners, pipelines, CLI, and legacy harness shim."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Dict
from unittest import mock

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = _PLUGIN_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from dsuite import __version__, cli
from dsuite.core.checkpoint import RunCheckpoint, get_state_root, validate_item_id
from dsuite.core.gates import create_gate, get_gate, list_gates
from dsuite.core.guides import GUIDE_TOPICS, SKILL_NAMES
from dsuite.core.isolation import HarnessError
from dsuite.core.ledger import (
    DecisionLedger,
    append_aar_record,
    compute_rcf_reference_class,
    read_aar_records,
)
from dsuite.core.schemas import load_schema, validate_payload
from dsuite.methods.da_loop import (
    build_persona_prompt,
    build_redteam_prompt,
    finalize_da_loop,
    generate_synthesis,
    run_critique_gate,
    run_da_loop,
)
from dsuite.methods.delphi import run_delphi
from dsuite.methods.di import run_di
from dsuite.methods.pipelines import delphi_to_dialectic, premortem_to_fmea
from dsuite.methods.quant_runners import (
    run_aar,
    run_ahp,
    run_fmea,
    run_idea,
    run_ngt,
    run_premortem,
    run_soda,
)
from dsuite.providers.base import ProviderRequest
from dsuite.providers.mock import MockProvider
from dsuite.providers.registry import clear_custom_providers, register_provider

_BIAS_BREAKER = {
    "self_interest_bias": "Checked: no vendor lock-in incentive.",
    "affect_heuristic": "Checked: weighted concrete failure evidence over elegance.",
    "groupthink_sunflower": "Checked: preserved minority technical objection.",
    "saliency_availability": "Checked: avoided over-indexing on recent outage anecdotes.",
    "confirmation_anchoring": "Checked: tested counter-evidence explicitly.",
    "overconfidence_planning_fallacy": "Checked: bounded timelines with 80% CI.",
}


def _make_delphi_verdict(variant: str = "modified") -> Dict[str, Any]:
    return {
        "variant": variant,
        "consensus_summary": "Adopt isolated pure-stdlib v2 architecture with strict ZDR and secret gates.",
        "decisions": [
            {
                "id": "DEC-01",
                "topic": "Clean-Room Isolation",
                "verdict": "Enforce CURSOR_CONFIG_DIR and 6x Codex --disable flags.",
                "consensus_level": "unanimous",
                "confidence_level": "grounded_in_evidence",
                "rationale": "All blinded experts verified config and memory leak risks.",
                "supporting_experts": ["Expert A", "Expert B", "Expert C"],
                "dissenting_experts": [],
            }
        ],
        "minority_opinions": [
            {
                "expert_label": "Expert C",
                "point": "Windows 32KB argv limit can break long prompts if brief files fail.",
                "why_preserved": "Concrete operational edge case on Windows 11.",
                "trigger_to_revisit": "Whenever prompts exceed 8000 characters.",
                "confidence_level": "grounded_in_evidence",
            }
        ],
        "open_risks": ["Upstream CLI flag changes in future Codex/Cursor updates."],
        "immutable_anchors_candidate": [
            "Zero external pip dependencies (stdlib only)",
            "Zero silent failover across providers",
        ],
        "recommended_next_method": "da_loop",
        "evidence_checked": ["evidence_bundle.md", "Expert A", "Expert B", "Expert C"],
        "limitations": ["Mock E2E run without live network latency metrics."],
        "wysiati": "Linux/macOS desktop binary paths were not live-probed on Windows.",
        "bias_circuit_breaker": dict(_BIAS_BREAKER),
    }


class TestDelphiAndHandoffE2E(unittest.TestCase):
    """End-to-end tests for Delphi (blind shuffle, scrub, --resume, exclude chair, HTML) & handoff."""

    def test_delphi_blind_scrub_exclude_chair_resume_and_handoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ev_file = root / "spec.md"
            ev_file.write_text("# Architecture Spec\nUse pure stdlib.\n", encoding="utf-8")
            delphi_dir = root / "delphi_run"

            # Deliberately leak vendor names in Round 1 replies to prove chair NEVER sees them!
            claude_mock = MockProvider(
                name="claude",
                family="anthropic",
                responses="As Claude (claude-opus-5-6) from Anthropic, Claude는 pure stdlib을 지지한다.",
            )
            codex_mock = MockProvider(
                name="codex",
                family="openai",
                responses="Codex (gpt-6.3-astra) from OpenAI notes Codex가 32KB argv 한계를 경고한다.",
            )
            # Fail on first call to exercise checkpoint + --resume!
            cursor_attempts = {"n": 0}

            def _cursor_handler(req: ProviderRequest) -> str:
                cursor_attempts["n"] += 1
                if cursor_attempts["n"] == 1:
                    raise HarnessError("Simulated transient Cursor timeout")
                return "Grok 4.7 from xAI says Grok의 반론: test Windows sandbox disabled."

            cursor_mock = MockProvider(name="cursor", family="xai", handler=_cursor_handler)

            chair_seen_prompts: list[str] = []

            def _chair_handler(req: ProviderRequest) -> Dict[str, Any]:
                chair_seen_prompts.append(req.prompt)
                return _make_delphi_verdict("modified")

            agy_mock = MockProvider(name="agy", family="google", handler=_chair_handler)

            providers = {
                "claude": claude_mock,
                "codex": codex_mock,
                "cursor": cursor_mock,
                "agy": agy_mock,
            }

            # Include 4 panelists INCLUDING agy (the chair) -> exclude_chairman_from_members MUST drop agy!
            panelists = [
                {"id": "p_claude", "provider": "claude", "role": "Arch"},
                {"id": "p_codex", "provider": "codex", "role": "RedTeam"},
                {"id": "p_cursor", "provider": "cursor", "role": "Contrarian"},
                {"id": "p_agy_chair", "provider": "agy", "role": "ShouldBeExcluded"},
            ]

            # Pass 1: cursor fails, claude & codex checkpoint cleanly
            with self.assertRaises(HarnessError):
                run_delphi(
                    topic="Verify v2 isolation",
                    questions=["Is pure stdlib viable?"],
                    evidence_sources=[ev_file],
                    panelists=panelists,
                    chair="agy",
                    exclude_chairman_from_members=True,
                    run_dir=delphi_dir,
                    seed=7,
                    providers_override=providers,
                )

            self.assertEqual(len(claude_mock.calls), 1)
            self.assertEqual(len(codex_mock.calls), 1)
            self.assertEqual(len(cursor_mock.calls), 1)
            self.assertEqual(len(agy_mock.calls), 0)  # chair neither ran R1 nor R2 yet
            ckpt = RunCheckpoint(delphi_dir)
            self.assertTrue(ckpt.checkpoint_path("p_claude", stage="round1").is_file())
            self.assertTrue(ckpt.checkpoint_path("p_codex", stage="round1").is_file())
            self.assertFalse(ckpt.checkpoint_path("p_cursor", stage="round1").is_file())

            # Starting a fresh (non-resumed) run in a dir with existing checkpoints MUST fail closed!
            with self.assertRaises(HarnessError):
                run_delphi(
                    topic="Overwrite attempt",
                    panelists=panelists,
                    chair="agy",
                    run_dir=delphi_dir,
                    providers_override=providers,
                )

            # Pass 2: --resume MUST skip completed claude & codex and only run cursor + Chair!
            res = run_delphi(
                resume_dir=delphi_dir,
                providers_override=providers,
            )

            self.assertEqual(len(claude_mock.calls), 1, "Completed expert claude must be skipped on --resume")
            self.assertEqual(len(codex_mock.calls), 1, "Completed expert codex must be skipped on --resume")
            self.assertEqual(len(cursor_mock.calls), 2, "Failed expert cursor must re-run on --resume")
            self.assertEqual(len(agy_mock.calls), 1, "Chair must synthesize exactly once")

            self.assertEqual(set(res["panelists_skipped"]), {"p_claude", "p_codex"})
            self.assertEqual(res["panelists_executed"], ["p_cursor"])
            self.assertIn("p_agy_chair", res["excluded_chair_members"])
            self.assertNotIn("p_agy_chair", res["blind_map"].values())
            self.assertEqual(set(res["blind_map"].values()), {"p_claude", "p_codex", "p_cursor"})

            # Verify Chair prompt was completely scrubbed of vendor/model names!
            chair_prompt = chair_seen_prompts[0]
            for leaked in ("claude", "anthropic", "codex", "openai", "grok", "xai", "gpt-6.3"):
                self.assertNotIn(leaked, chair_prompt.lower(), f"Brand leaked to Chair: {leaked}")
            self.assertIn("[REDACTED_MODEL]", chair_prompt)

            # Verify output artifacts including offline HTML report
            self.assertTrue((delphi_dir / "round2_consensus_report.md").is_file())
            self.assertTrue((delphi_dir / "consensus_verdict.json").is_file())
            html_path = delphi_dir / "report.html"
            self.assertTrue(html_path.is_file())
            html_text = html_path.read_text(encoding="utf-8")
            self.assertIn("<!DOCTYPE html>", html_text)
            self.assertNotIn("https://cdn.", html_text)

            # Pipeline handoff: delphi-to-dialectic -> schema-valid 00_anchor_lock.json
            handoff_dir = root / "dialectic_handoff"
            handoff = delphi_to_dialectic(delphi_dir, handoff_dir)
            anchor_path = Path(handoff["artifacts"]["anchor_lock"])
            self.assertTrue(anchor_path.is_file())
            self.assertTrue(Path(handoff["artifacts"]["context_brief"]).is_file())
            self.assertTrue(Path(handoff["artifacts"]["handoff_manifest"]).is_file())
            _, anchor_schema = load_schema("anchor_schema.json")
            validate_payload(json.loads(anchor_path.read_text(encoding="utf-8")), anchor_schema)


class TestDALoopCritiqueGateOscillationAndFinalizeE2E(unittest.TestCase):
    """End-to-end tests for da_loop critique-gate, run_state, oscillation warning, synthesis, finalize."""

    def test_critique_gate_run_state_oscillation_fenced_synthesis_and_finalize(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rdir = Path(tmp) / "da_run"
            rdir.mkdir(parents=True)

            anchor = {
                "goal_summary": "Ship clean CLI onboarding",
                "beneficiary_persona": {
                    "role_and_context": "Busy engineer",
                    "core_pain_points": ["Slow setup"],
                    "constraints_and_scarcity": ["5-min budget"],
                    "instant_rejection_triggers": ["Wall of forms"],
                },
                "immutable_non_negotiables": ["Zero external deps", "Read-only defaults"],
                "convergence_criteria": {
                    "min_viability_score": 82,
                    "min_persona_acceptance_score": 82,
                    "max_critical_issues": 0,
                    "must_have_deliverables": ["Quickstart"],
                },
            }
            (rdir / "00_anchor_lock.json").write_text(json.dumps(anchor), encoding="utf-8")
            # Include nested triple backticks in draft_v1 to verify fenced() synthesis safety!
            (rdir / "draft_v1.md").write_text(
                "# Draft v1\n```bash\npython -m dsuite doctor\n```\nOnboarding Flow details.\n",
                encoding="utf-8",
            )

            # Iter 1: Persona MAJOR patches "Onboarding Flow"; RedTeam clean (78 viability)
            # Iter 2: RedTeam MAJOR patches "Onboarding Flow" -> triggers ping-pong oscillation!
            # Iter 3: Converged (90 / 91, 0 critical, would_adopt_immediately=True)
            codex_mock = MockProvider(
                name="codex",
                family="openai",
                responses=[
                    {
                        "evaluator_model": "gpt-6.3-astra",
                        "viability_score": 78,
                        "executive_verdict": "Needs guardrails",
                        "attack_vectors": [],
                        "unbroken_strengths": ["Zero external deps"],
                        "immutable_anchors_intact": True,
                    },
                    {
                        "evaluator_model": "gpt-6.3-astra",
                        "viability_score": 80,
                        "executive_verdict": "Onboarding Flow became too loose",
                        "attack_vectors": [
                            {
                                "id": "RT-01",
                                "severity": "MAJOR",
                                "category": "EXECUTION_BOTTLENECK",
                                "target_quote_or_section": "Onboarding Flow",
                                "failure_scenario": "Missing validation check",
                                "concrete_remediation": "Re-add check in Onboarding Flow",
                            }
                        ],
                        "unbroken_strengths": ["Zero external deps"],
                        "immutable_anchors_intact": True,
                    },
                    {
                        "evaluator_model": "gpt-6.3-astra",
                        "viability_score": 90,
                        "executive_verdict": "Solid and converged",
                        "attack_vectors": [],
                        "unbroken_strengths": ["Zero external deps", "Lean onboarding"],
                        "immutable_anchors_intact": True,
                    },
                ],
            )
            claude_mock = MockProvider(
                name="claude",
                family="anthropic",
                responses=[
                    {
                        "persona_voice_reaction": "Onboarding Flow is too heavy.",
                        "acceptance_score": 74,
                        "would_adopt_immediately": False,
                        "rejection_points": [
                            {
                                "id": "PR-01",
                                "severity": "MAJOR",
                                "friction_type": "COGNITIVE_OVERLOAD",
                                "trigger_section": "Onboarding Flow",
                                "persona_complaint": "Too many steps",
                                "simplification_demand": "Cut Onboarding Flow to 2 commands",
                            }
                        ],
                        "over_engineered_bloat_to_cut": [],
                        "resonating_elements": ["Read-only defaults"],
                        "immutable_anchors_intact": True,
                    },
                    {
                        "persona_voice_reaction": "Much cleaner.",
                        "acceptance_score": 85,
                        "would_adopt_immediately": True,
                        "rejection_points": [],
                        "over_engineered_bloat_to_cut": [],
                        "resonating_elements": ["Read-only defaults"],
                        "immutable_anchors_intact": True,
                    },
                    {
                        "persona_voice_reaction": "Would adopt right away!",
                        "acceptance_score": 91,
                        "would_adopt_immediately": True,
                        "rejection_points": [],
                        "over_engineered_bloat_to_cut": [],
                        "resonating_elements": ["Read-only defaults", "2-command flow"],
                        "immutable_anchors_intact": True,
                    },
                ],
            )
            providers = {"codex": codex_mock, "claude": claude_mock}

            g1 = run_critique_gate(rdir, iteration=1, providers_override=providers)
            self.assertFalse(g1["triage"]["converged"])
            self.assertTrue((rdir / "run_state.json").is_file())
            self.assertTrue((rdir / "decision_ledger.json").is_file())

            # Test generate_synthesis defaults to engine="agy" and uses safe 4-backtick fenced() around nested ``` draft!
            synth_mock = MockProvider(name="agy", family="google", responses="# Draft v2\nStreamlined Onboarding Flow.\n")
            v2_text = generate_synthesis(
                anchor=anchor,
                previous_draft=(rdir / "draft_v1.md").read_text(encoding="utf-8"),
                redteam_res=json.loads((rdir / "v1_redteam_codex.json").read_text(encoding="utf-8")),
                persona_res=json.loads((rdir / "v1_persona_claude.json").read_text(encoding="utf-8")),
                triage_verdict=g1["triage"],
                next_iteration=2,
                run_dir=rdir,
                providers_override={"agy": synth_mock},
            )
            self.assertIn("````markdown\n", synth_mock.calls[0].prompt)
            self.assertTrue((rdir / "draft_v2.md").is_file())
            self.assertIn("Draft v2", v2_text)

            # Critic prompts MUST hide numeric pass thresholds (anti-score-gaming)
            rt_prompt = build_redteam_prompt(anchor, "# Draft", 1)
            _, pr_prompt = build_persona_prompt(anchor, "# Draft", 1)
            for hidden_key in ("min_viability_score", "min_persona_acceptance_score"):
                self.assertNotIn(hidden_key, rt_prompt)
                self.assertNotIn(hidden_key, pr_prompt)

            # Iter 2 triggers ping-pong oscillation warning on "Onboarding Flow"!
            g2 = run_critique_gate(rdir, iteration=2, providers_override=providers)
            self.assertTrue(g2["triage"]["oscillation_detected"])
            self.assertGreaterEqual(len(g2["oscillation_warnings"]), 1)

            # Iter 3 converges -> High-Water Mark becomes v3
            (rdir / "draft_v3.md").write_text("# Draft v3 — Final Converged Artifact\n", encoding="utf-8")
            g3 = run_critique_gate(rdir, iteration=3, providers_override=providers)
            self.assertTrue(g3["triage"]["converged"])
            run_state = json.loads((rdir / "run_state.json").read_text(encoding="utf-8"))
            self.assertEqual(run_state["high_water_mark"]["best_iteration"], 3)
            self.assertGreaterEqual(len(run_state["oscillation_warnings"]), 1)

            # Post-evaluation edit to draft_v3.md MUST NOT sneak into FINAL_GOAL_ARTIFACT.md!
            (rdir / "draft_v3.md").write_text("# UNREVIEWED TAMPERED DRAFT\n", encoding="utf-8")

            # Finalize promotes the SHA-256-verified v3_evaluated_draft.md snapshot!
            fin = finalize_da_loop(rdir)
            self.assertEqual(fin["best_iteration"], 3)
            final_art = Path(fin["artifacts"]["final_artifact"])
            final_text = final_art.read_text(encoding="utf-8")
            self.assertIn("Draft v3 — Final Converged Artifact", final_text)
            self.assertNotIn("UNREVIEWED TAMPERED", final_text)
            self.assertTrue(Path(fin["artifacts"]["orchestration_report"]).is_file())
            self.assertTrue(Path(fin["artifacts"]["report_html"]).is_file())


class TestQuantAndAdversarialMethodsE2E(unittest.TestCase):
    """End-to-end mock tests for DI, AHP, IDEA, NGT, Pre-mortem->FMEA + history diff, SODA, AAR."""

    def test_di_opposing_strategies_and_same_family_guard(self) -> None:
        def _di_payload(role: str, premise: str, title: str) -> Dict[str, Any]:
            base: Dict[str, Any] = {
                "role": role,
                "core_premise": premise,
                "strategy_title": title,
                "executive_thesis": f"Thesis for {title}",
                "key_assumptions": [
                    {
                        "assumption": f"Core assumption of {role}",
                        "confidence_level": "grounded_in_evidence",
                        "falsification_signal": "Latency exceeds 200ms",
                    }
                ],
                "action_plan": [f"Step 1 for {title}"],
                "expected_tradeoffs": ["Higher initial build effort"],
                "evidence_checked": ["evidence_bundle.md"],
                "limitations": ["No prod telemetry"],
                "wysiati": "Regulatory shifts outside evidence bundle.",
                "bias_circuit_breaker": dict(_BIAS_BREAKER),
            }
            if role == "cross_exam":
                base["cross_exam_challenges"] = [
                    {
                        "target_strategy": "strategy_b",
                        "challenged_assumption": "Speed ignores rollback cost",
                        "counter_evidence": "Evidence bundle lines 1-3",
                        "confidence_level": "grounded_in_evidence",
                    }
                ]
            if role == "synthesis":
                base["when_a_wins"] = ["High security / irreversible schema boundary"]
                base["when_b_wins"] = ["Reversible prototype with tight deadline"]
                base["synthesized_strategy_c"] = "Modular core with strict boundary + fast edge plugins."
            return base

        claude = MockProvider(
            name="claude",
            family="anthropic",
            responses=[
                _di_payload("strategy_a", "Integrity first", "Strategy A: Fortress"),
                _di_payload("cross_exam", "Integrity first", "CrossExam A->B"),
            ],
        )
        codex = MockProvider(
            name="codex",
            family="openai",
            responses=[
                _di_payload("strategy_b", "Speed first", "Strategy B: Lean Velocity"),
                _di_payload("cross_exam", "Speed first", "CrossExam B->A"),
            ],
        )
        agy = MockProvider(
            name="agy",
            family="google",
            responses=_di_payload("synthesis", "Combined", "Strategy C: Bounded Velocity"),
        )
        providers = {"claude": claude, "codex": codex, "agy": agy}

        with tempfile.TemporaryDirectory() as tmp:
            # Same-family Strategy A & B OR Chair matching A/B MUST fail closed (strict 3-family separation)
            with self.assertRaises(HarnessError):
                run_di(
                    premise_a="Integrity",
                    premise_b="Speed",
                    family_a="claude",
                    family_b="claude",
                    run_dir=Path(tmp) / "bad_di",
                    providers_override=providers,
                )
            with self.assertRaises(HarnessError):
                run_di(
                    premise_a="Integrity",
                    premise_b="Speed",
                    family_a="claude",
                    family_b="codex",
                    chair="claude",
                    run_dir=Path(tmp) / "bad_di_chair",
                    providers_override=providers,
                )

            res = run_di(
                topic="Platform architecture",
                premise_a="Integrity first",
                premise_b="Speed first",
                family_a="claude",
                family_b="codex",
                chair="agy",
                run_dir=Path(tmp) / "good_di",
                providers_override=providers,
            )
            self.assertEqual(res["synthesis"]["role"], "synthesis")
            self.assertGreaterEqual(len(res["synthesis"]["when_a_wins"]), 1)
            self.assertGreaterEqual(len(res["synthesis"]["when_b_wins"]), 1)
            self.assertTrue(Path(res["artifacts"]["report_html"]).is_file())

    def test_ahp_inconsistent_cr_triggers_targeted_revision_loop(self) -> None:
        criteria = ["Safety", "Speed", "Cost"]
        options = ["OptX", "OptY"]

        def _ahp_handler(req: ProviderRequest) -> Dict[str, Any]:
            direction = req.extra_metadata.get("direction", "forward")
            prov = req.extra_metadata.get("provider", "p")
            if direction == "forward":
                # Deliberately intransitive triad: Safety>Speed(5), Speed>Cost(5), Safety<Cost(1/5) -> CR >> 0.10!
                comps = [
                    {"criterion_a": "Safety", "criterion_b": "Speed", "ratio": 5.0, "rationale": "r1", "confidence_level": "assumption"},
                    {"criterion_a": "Speed", "criterion_b": "Cost", "ratio": 5.0, "rationale": "r2", "confidence_level": "assumption"},
                    {"criterion_a": "Safety", "criterion_b": "Cost", "ratio": 0.2, "rationale": "r3", "confidence_level": "assumption"},
                ]
                opt_scores = [
                    {"option": "OptX", "criterion": "Safety", "score": 9.0, "confidence_level": "grounded_in_evidence"},
                    {"option": "OptX", "criterion": "Speed", "score": 6.0, "confidence_level": "grounded_in_evidence"},
                    {"option": "OptX", "criterion": "Cost", "score": 5.0, "confidence_level": "grounded_in_evidence"},
                    {"option": "OptY", "criterion": "Safety", "score": 4.0, "confidence_level": "grounded_in_evidence"},
                    {"option": "OptY", "criterion": "Speed", "score": 9.0, "confidence_level": "grounded_in_evidence"},
                    {"option": "OptY", "criterion": "Cost", "score": 8.0, "confidence_level": "grounded_in_evidence"},
                ]
            elif direction == "reversed":
                comps = [
                    {"criterion_a": "Speed", "criterion_b": "Safety", "ratio": 0.2, "rationale": "r1", "confidence_level": "assumption"},
                    {"criterion_a": "Cost", "criterion_b": "Speed", "ratio": 0.2, "rationale": "r2", "confidence_level": "assumption"},
                    {"criterion_a": "Cost", "criterion_b": "Safety", "ratio": 5.0, "rationale": "r3", "confidence_level": "assumption"},
                ]
                opt_scores = []
            else:
                # Targeted revision reconciles triad consistently: 2 * 2 = 4 -> CR == 0.0!
                comps = [
                    {"criterion_a": "Safety", "criterion_b": "Speed", "ratio": 2.0, "rationale": "fixed", "confidence_level": "grounded_in_evidence"},
                    {"criterion_a": "Speed", "criterion_b": "Cost", "ratio": 2.0, "rationale": "fixed", "confidence_level": "grounded_in_evidence"},
                    {"criterion_a": "Safety", "criterion_b": "Cost", "ratio": 4.0, "rationale": "fixed", "confidence_level": "grounded_in_evidence"},
                ]
                opt_scores = []
            payload: Dict[str, Any] = {
                "evaluator_id": str(prov),
                "goal": "Pick runtime",
                "direction": str(direction),
                "criteria": criteria,
                "comparisons": comps,
                "evidence_checked": ["evidence_bundle.md"],
                "limitations": ["Mock test"],
                "wysiati": "Long-term team hiring pool.",
            }
            if opt_scores:
                payload["option_scores"] = opt_scores
            if direction == "revision":
                payload["revision_target_triad"] = criteria
            return payload

        providers = {
            p: MockProvider(name=p, family=f, handler=_ahp_handler)
            for p, f in (("claude", "anthropic"), ("codex", "openai"), ("cursor", "xai"))
        }

        with tempfile.TemporaryDirectory() as tmp:
            res = run_ahp(
                goal="Pick runtime",
                criteria=criteria,
                options=options,
                providers=["claude", "codex", "cursor"],
                max_revisions=2,
                run_dir=Path(tmp) / "ahp_run",
                providers_override=providers,
            )
            self.assertFalse(res["revision_history"][0]["consistent"])
            self.assertGreater(res["revision_history"][0]["cr"], 0.10)
            self.assertEqual(res["revision_rounds"], 1)
            self.assertTrue(res["criteria_result"]["consistent"])
            self.assertLessEqual(res["criteria_result"]["cr"], 0.10)
            self.assertIsNotNone(res["sensitivity"])
            self.assertTrue(Path(res["artifacts"]["report_html"]).is_file())

    def test_idea_and_ngt_e2e(self) -> None:
        # IDEA
        def _idea_handler(req: ProviderRequest) -> Dict[str, Any]:
            rnd = int(req.extra_metadata.get("round", 1))
            prov = str(req.extra_metadata.get("provider", "p"))
            r1_map = {"claude": (10, 20, 30, 80), "codex": (12, 24, 40, 80), "cursor": (15, 35, 50, 50), "agy": (14, 22, 28, 90)}
            r2_map = {"claude": (16, 21, 28, 80), "codex": (17, 23, 30, 80), "cursor": (18, 25, 32, 80), "agy": (17, 22, 27, 80)}
            lo, be, hi, conf = (r1_map if rnd == 1 else r2_map)[prov]
            out: Dict[str, Any] = {
                "expert_id": prov,
                "round_number": rnd,
                "question": "Migration duration",
                "unit": "days",
                "low": lo,
                "best": be,
                "high": hi,
                "confidence": conf,
                "rationale_low": "Smooth cutover",
                "rationale_high": "Hidden legacy scripts",
                "rationale_best": "Baseline estimate",
                "confidence_level": "grounded_in_evidence",
                "evidence_checked": ["evidence_bundle.md"],
                "limitations": ["No load test"],
                "wysiati": "Holiday freeze window",
            }
            if rnd == 2:
                out["stance_shift_reason"] = "Adjusted after seeing anonymized peer tail risks."
            return out

        idea_provs = {p: MockProvider(name=p, handler=_idea_handler) for p in ("claude", "codex", "cursor", "agy")}
        with tempfile.TemporaryDirectory() as tmp:
            idea_res = run_idea(
                question="Migration duration",
                unit="days",
                min_clamp=0.0,
                seed=42,
                run_dir=Path(tmp) / "idea_run",
                providers_override=idea_provs,
            )
            self.assertTrue(idea_res["round_shift"]["converged_tighter"])
            self.assertLess(idea_res["round2_aggregate"]["best_iqr"], idea_res["round1_aggregate"]["best_iqr"])
            idea_html = Path(idea_res["artifacts"]["report_html"]).read_text(encoding="utf-8")
            self.assertIn("claude", idea_html)
            self.assertIn("Baseline estimate", idea_html)
            self.assertIn(f"v{__version__}", idea_html)
            self.assertIn('<html lang="en">', idea_html)

        # NGT (votes using canonical C1..C3 IDs!)
        def _ngt_handler(req: ProviderRequest) -> Dict[str, Any]:
            phase = req.extra_metadata.get("phase")
            prov = str(req.extra_metadata.get("provider", "p"))
            if phase == "ideation":
                ideas_by_prov = {
                    "claude": [{"title": "Zero-dep stdlib core", "description": "d1", "confidence_level": "grounded_in_evidence"}],
                    "codex": [{"title": "Zero-dep stdlib core!", "description": "dup", "confidence_level": "grounded_in_evidence"},
                              {"title": "AIAG-VDA FMEA matrix", "description": "d2", "confidence_level": "grounded_in_evidence"}],
                    "cursor": [{"title": "CURSOR_CONFIG_DIR sandbox", "description": "d3", "confidence_level": "grounded_in_evidence"}],
                }
                return {
                    "participant_id": prov,
                    "phase": "ideation",
                    "ideas": ideas_by_prov[prov],
                    "evidence_checked": ["evidence_bundle.md"],
                    "limitations": ["Mock"],
                    "wysiati": "Enterprise SSO",
                }
            cmap = req.extra_metadata.get("candidate_map", {})
            idea_to_id = {v: k for k, v in cmap.items()}
            return {
                "participant_id": prov,
                "phase": "ballot",
                "ranked_ballot": [
                    idea_to_id["CURSOR_CONFIG_DIR sandbox"],
                    idea_to_id["Zero-dep stdlib core"],
                    idea_to_id["AIAG-VDA FMEA matrix"],
                ],
                "ranking_rationale": "Security isolation first.",
                "evidence_checked": ["evidence_bundle.md"],
                "limitations": ["Mock"],
                "wysiati": "Enterprise SSO",
            }

        ngt_provs = {p: MockProvider(name=p, handler=_ngt_handler) for p in ("claude", "codex", "cursor")}
        with tempfile.TemporaryDirectory() as tmp:
            ngt_res = run_ngt(
                topic="Top v2 priorities",
                providers=["claude", "codex", "cursor"],
                seed=99,
                run_dir=Path(tmp) / "ngt_run",
                providers_override=ngt_provs,
            )
            self.assertEqual(ngt_res["dedup"]["unique_count"], 3)
            self.assertEqual(set(ngt_res["candidate_map"].keys()), {"C1", "C2", "C3"})
            self.assertEqual(ngt_res["aggregation"]["condorcet_winner"], "CURSOR_CONFIG_DIR sandbox")
            self.assertAlmostEqual(ngt_res["aggregation"]["kendall_w"], 1.0, places=4)
            self.assertTrue(Path(ngt_res["artifacts"]["report_html"]).is_file())

            # Duplicate normalized providers MUST fail loudly
            with self.assertRaises(HarnessError):
                run_ngt(
                    topic="Dup providers",
                    providers=["claude", "anthropic"],
                    run_dir=Path(tmp) / "ngt_dup",
                    providers_override=ngt_provs,
                )

    def test_premortem_to_fmea_pipeline_with_history_diff(self) -> None:
        run_counter = {"n": 0}

        fmea_prompts_seen: list[str] = []

        def _pm_fmea_handler(req: ProviderRequest) -> Dict[str, Any]:
            role = str(req.extra_metadata.get("role", ""))
            prov = str(req.extra_metadata.get("provider", "p"))
            if role.startswith("premortem:"):
                lens = str(req.extra_metadata.get("lens", "lens"))
                cause_txt = (
                    "Cursor mutates ~/.cursor default model"
                    if run_counter["n"] == 1
                    else "Secret key leaked via unredacted evidence"
                )
                return {
                    "lens_name": lens,
                    "time_horizon": "1 year later",
                    "obituary_headline": f"{lens} failure",
                    "failure_causes": [
                        {
                            "id": f"PM-{prov}-1",
                            "cause": cause_txt,
                            "mechanism": "Missing isolation env",
                            "early_warning_signal": "Model changes unexpectedly",
                            "preventive_action": "Isolate CURSOR_CONFIG_DIR",
                            "severity_estimate": 9,
                            "confidence_level": "grounded_in_evidence",
                        },
                        {
                            "id": f"PM-{prov}-2",
                            "cause": "Minor log typo",
                            "mechanism": "String mismatch",
                            "early_warning_signal": "Lint warning",
                            "preventive_action": "Lint log strings",
                            "severity_estimate": 3,
                            "confidence_level": "grounded_in_evidence",
                        },
                    ],
                    "evidence_checked": ["draft_plan.md"],
                    "limitations": ["Mock run"],
                    "wysiati": "OS permission drift.",
                    "bias_circuit_breaker": dict(_BIAS_BREAKER),
                }
            # FMEA scoring: Stage 2 prompt MUST NOT contain anchoring severity_estimate hints!
            fmea_prompts_seen.append(req.prompt)
            canonical_seeds = req.extra_metadata.get("canonical_seeds") or []
            rows_out = []
            for seed in canonical_seeds:
                fid = str(seed["id"])
                fm_name = str(seed["failure_mode"])
                if "minor log typo" in fm_name.lower():
                    # Higher RPN=144 (S=3, O=6, D=8) yet AP='L'!
                    rows_out.append({
                        "id": fid,
                        "failure_mode": fm_name,
                        "effect": "Cosmetic annoyance",
                        "cause": "String mismatch",
                        "current_controls": "Unit tests",
                        "S": 3,
                        "O": 6,
                        "D": 8,
                        "confidence_level": "grounded_in_evidence",
                        "recommended_action": "Lint log strings",
                    })
                else:
                    # Official AIAG-VDA 2019 RPN trap: S=9, O=2, D=7 (RPN=126) -> AP='H'
                    rows_out.append({
                        "id": fid,
                        "failure_mode": fm_name,
                        "effect": "Credential or config compromise",
                        "cause": "Isolation/sanitizer gap",
                        "current_controls": "Pre-flight scan",
                        "S": 9,
                        "O": 2,
                        "D": 7,
                        "confidence_level": "grounded_in_evidence",
                        "recommended_action": "Fail closed by default",
                    })
            return {
                "evaluator_id": prov,
                "system_or_plan": "draft_plan",
                "failure_modes": rows_out,
                "evidence_checked": ["draft_plan.md"],
                "limitations": ["Mock"],
                "wysiati": "Third-party CLI outage.",
            }

        provs = {p: MockProvider(name=p, handler=_pm_fmea_handler) for p in ("claude", "codex", "cursor")}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_file = root / "draft_plan.md"
            plan_file.write_text("# Launch Plan\nDeploy dsuite v2.0.\n", encoding="utf-8")
            shared_hist = root / "shared_history"

            # First pipeline run -> baseline snapshot
            run_counter["n"] = 1
            p1 = premortem_to_fmea(
                target_path=plan_file,
                out_dir=root / "pipe1",
                providers=["claude", "codex", "cursor"],
                history_dir=shared_hist,
                providers_override=provs,
            )
            self.assertEqual(p1["fmea_ap_counts"]["H"], 1)
            self.assertEqual(p1["fmea_ap_counts"]["L"], 1)
            self.assertEqual(p1["stage2_fmea"]["rows"][0]["action_priority"], "H")  # AP=H (RPN=126) beats AP=L (RPN=144)!
            self.assertEqual(p1["stage2_fmea"]["rows"][0]["rpn"], 126)
            self.assertEqual(p1["stage2_fmea"]["rows"][1]["action_priority"], "L")
            self.assertEqual(p1["stage2_fmea"]["rows"][1]["rpn"], 144)
            self.assertTrue(all("severity_estimate" not in pr for pr in fmea_prompts_seen))
            self.assertTrue(p1["snapshot_diff"]["is_first_snapshot"])
            self.assertTrue(Path(p1["artifacts"]["report_html"]).is_file())
            # pipeline_summary.json on disk MUST already include "artifacts" (P1-04)
            saved_sum = json.loads(Path(p1["artifacts"]["pipeline_summary"]).read_text(encoding="utf-8"))
            self.assertIn("artifacts", saved_sum)

            # Second pipeline run sharing history_dir -> longitudinal diff detects added & removed causes!
            run_counter["n"] = 2
            p2 = premortem_to_fmea(
                target_path=plan_file,
                out_dir=root / "pipe2",
                providers=["claude", "codex", "cursor"],
                history_dir=shared_hist,
                providers_override=provs,
            )
            self.assertFalse(p2["snapshot_diff"]["is_first_snapshot"])
            self.assertGreaterEqual(len(p2["snapshot_diff"]["added"]), 1)
            self.assertGreaterEqual(len(p2["snapshot_diff"]["removed"]), 1)

    def test_soda_and_aar_ledger_e2e(self) -> None:
        # SODA
        def _soda_handler(req: ProviderRequest) -> Dict[str, Any]:
            lens = str(req.extra_metadata.get("lens", "engineering"))
            return {
                "lens_name": lens,
                "problem_statement": "Release instability",
                "nodes": [
                    {"id": "A", "label": "Missing Tests", "node_type": "cause"},
                    {"id": "B", "label": "Regressions", "node_type": "intermediate"},
                    {"id": "C", "label": "Hasty Hotfixes", "node_type": "intermediate"},
                    {"id": "D", "label": "User Churn", "node_type": "goal"},
                ],
                "edges": [
                    {"source": "A", "target": "B", "polarity": "+", "rationale": "r1", "confidence_level": "grounded_in_evidence"},
                    {"source": "B", "target": "C", "polarity": "+", "rationale": "r2", "confidence_level": "grounded_in_evidence"},
                    {"source": "C", "target": "B", "polarity": "+", "rationale": "loop", "confidence_level": "needs_verification"},
                    {"source": "B", "target": "D", "polarity": "+", "rationale": "r3", "confidence_level": "grounded_in_evidence"},
                ],
                "evidence_checked": ["evidence_bundle.md"],
                "limitations": ["Mock"],
                "wysiati": "Support ticket volume",
            }

        soda_provs = {p: MockProvider(name=p, handler=_soda_handler) for p in ("claude", "codex")}
        with tempfile.TemporaryDirectory() as tmp:
            soda_res = run_soda(
                problem="Release instability",
                providers=["claude", "codex"],
                run_dir=Path(tmp) / "soda_run",
                providers_override=soda_provs,
            )
            self.assertTrue(soda_res["analysis"]["has_feedback_loop"])
            self.assertIn("Missing Tests", soda_res["analysis"]["tails_root_causes"])
            self.assertIn("User Churn", soda_res["analysis"]["heads_outcomes"])
            self.assertTrue(soda_res["mermaid"].startswith("flowchart TD"))
            self.assertTrue(Path(soda_res["artifacts"]["mermaid_file"]).is_file())
            self.assertTrue(Path(soda_res["artifacts"]["report_html"]).is_file())

        # AAR ledger write (isolated to temp ledger_path)
        aar_mock = MockProvider(
            name="agy",
            family="google",
            responses={
                "run_id": "run_e2e_01",
                "topic": "v2 migration",
                "q1_intended_goal": "Complete in 4 hours",
                "q2_actual_outcome": "Completed in 5 hours with zero regressions",
                "q3_variance_reasons": [
                    {"reason": "Korean regex edge case required extra fix", "category": "technical_surprise", "confidence_level": "grounded_in_evidence"}
                ],
                "q4_sustain": ["Independent verifier QA pass"],
                "q4_improve": ["Include bilingual regex fixtures upfront"],
                "proposed_rules": ["Always test Korean postpositions in speaker scrub regexes"],
                "evidence_checked": ["run_meta.json"],
                "limitations": ["Single run sample"],
                "wysiati": "Long-term CLI upgrade friction",
            },
        )
        with tempfile.TemporaryDirectory() as tmp:
            ledger_file = Path(tmp) / "ledger" / "aar_ledger.jsonl"
            aar_res = run_aar(
                topic="v2 migration",
                planned_duration_hours=4.0,
                actual_duration_hours=5.0,
                domain="platform",
                task_type="migration",
                provider="agy",
                ledger_path=ledger_file,
                out_dir=Path(tmp) / "aar_out",
                providers_override={"agy": aar_mock},
            )
            self.assertTrue(ledger_file.is_file())
            records = read_aar_records(ledger_path=ledger_file)
            self.assertEqual(len(records), 1)
            self.assertAlmostEqual(records[0]["overrun_ratio"], 1.25, places=3)
            self.assertAlmostEqual(aar_res["rcf_reference_class"]["overrun_ratio_p50"], 1.25, places=3)
            self.assertIsNotNone(aar_res["artifacts"]["proposed_rules"])
            self.assertTrue(Path(aar_res["artifacts"]["proposed_rules"]).is_file())
            self.assertTrue(Path(aar_res["artifacts"]["report_html"]).is_file())


class TestCLIOfflineAndLegacyHarnessShim(unittest.TestCase):
    """Verify CLI route/catalog/doctor offline AND backward-compat import of legacy harness.py."""

    def test_cli_route_catalog_doctor_offline(self) -> None:
        # 1. route (trivial task warns overkill)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["route", "Fix", "a", "quick", "typo", "in", "README", "--json"])
        self.assertEqual(rc, 0)
        route_data = json.loads(buf.getvalue())
        self.assertTrue(route_data["trivial_task_detected"])
        self.assertIsNotNone(route_data["overkill_warning"])

        # 2. catalog (--json returns all 15 methodologies)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["catalog", "--json"])
        self.assertEqual(rc, 0)
        cat_data = json.loads(buf.getvalue())
        self.assertEqual(cat_data["count"], 15)

        # 3. doctor (offline via mock provider — fast & zero external calls)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["doctor", "--providers", "mock"])
        self.assertEqual(rc, 0)
        doc_data = json.loads(buf.getvalue())
        self.assertFalse(doc_data["live"])
        self.assertTrue(doc_data["providers"]["mock"]["available"])

        # 4. Also smoke-check `python -X utf8 -m dsuite catalog --json` in a real subprocess
        env = os.environ.copy()
        env["PYTHONPATH"] = str(_SRC_DIR)
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "dsuite", "catalog", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["count"], 15)

    def test_backward_compat_import_of_legacy_scratch_harness(self) -> None:
        # Opt-in only: never execute arbitrary host files outside the repo by default!
        if os.environ.get("DSUITE_TEST_LEGACY_SHIM") != "1":
            self.skipTest("Opt-in host legacy shim test (set DSUITE_TEST_LEGACY_SHIM=1 to execute).")
        legacy_path = (
            Path.home()
            / ".gemini"
            / "antigravity"
            / "scratch"
            / "dialectic-orchestrator"
            / "harness.py"
        )
        if not legacy_path.is_file():
            self.skipTest(f"Optional legacy scratch harness not present on this host: {legacy_path}")

        spec = importlib.util.spec_from_file_location("legacy_dialectic_harness", legacy_path)
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        required_exports = (
            "run_text_generation",
            "run_claude_structured",
            "run_codex_structured",
            "run_parallel_adversarial_critique",
            "fenced",
            "HarnessError",
            "enforce_critical_quotas",
            "SCHEMAS_DIR",
            "BASE_DIR",
        )
        for name in required_exports:
            self.assertTrue(hasattr(mod, name), f"Legacy harness.py missing required export: {name}")

        self.assertTrue(Path(mod.SCHEMAS_DIR).is_dir())
        self.assertTrue(mod.fenced("```x```", "md").startswith("````md\n"))

        # Verify legacy run_text_generation forwards cleanly through dsuite registry
        try:
            register_provider("claude", MockProvider(name="claude", family="anthropic", responses="Legacy shim OK"))
            with tempfile.TemporaryDirectory() as tmp:
                out_file = Path(tmp) / "gen.md"
                text = mod.run_text_generation("claude", "Hello", "System", out_file)
                self.assertEqual(text, "Legacy shim OK")
                self.assertEqual(out_file.read_text(encoding="utf-8"), "Legacy shim OK")
        finally:
            clear_custom_providers()


class TestV21GuidesAndDecisionGatesE2E(unittest.TestCase):
    """v2.1.0 tests for version-matched guides, skills get, and explicit pipeline Decision Gates."""

    def test_cli_guide_and_skills_get_all_topics_version_stamp_and_errors(self) -> None:
        self.assertEqual(__version__, "2.1.0")
        self.assertEqual(len(GUIDE_TOPICS), 15)
        self.assertIn("demo", GUIDE_TOPICS)
        self.assertEqual(set(SKILL_NAMES), {"claude-code-delegate", "dialectic-goal-loop"})

        # Default `dsuite guide` and `dsuite guide list` print plain-text index with version stamp
        for argv in (["guide"], ["guide", "list"]):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(argv)
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn(f"v{__version__}", out)
            for topic in GUIDE_TOPICS:
                self.assertIn(topic, out)

        # Every one of the 14 topics returns exit 0, plain text (not JSON), stamped v2.1.0
        for topic in GUIDE_TOPICS:
            with self.subTest(guide_topic=topic):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = cli.main(["guide", topic])
                self.assertEqual(rc, 0)
                text = buf.getvalue()
                self.assertIn(f"v{__version__}", text)
                self.assertFalse(text.lstrip().startswith("{"), f"Guide '{topic}' should be plain text by default")

        # --json wraps cleanly
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["guide", "providers", "--json"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["version"], __version__)
        self.assertEqual(parsed["topic"], "providers")
        self.assertIn("grok_native", parsed["content"])

        # Unknown guide topic -> non-zero exit + available topic list on stderr
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            rc = cli.main(["guide", "nonexistent_topic_xyz"])
        self.assertNotEqual(rc, 0)
        self.assertIn("quickstart", err_buf.getvalue())

        # `dsuite skills get` for both skills + --reference <topic>
        for sname in SKILL_NAMES:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["skills", "get", sname])
            self.assertEqual(rc, 0)
            text = buf.getvalue()
            self.assertIn(f"v{__version__}", text)
            self.assertIn(sname, text)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["skills", "get", "dialectic-goal-loop", "--reference", "gates"])
        self.assertEqual(rc, 0)
        self.assertIn("Reference: gates", buf.getvalue())
        self.assertIn(f"v{__version__}", buf.getvalue())

        # Unknown skill and unknown reference topic -> non-zero exit
        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            rc_skill = cli.main(["skills", "get", "no_such_skill"])
        self.assertNotEqual(rc_skill, 0)
        self.assertIn("claude-code-delegate", err_buf.getvalue())

        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            rc_ref = cli.main(["skills", "get", "claude-code-delegate", "--reference", "bad_ref"])
        self.assertNotEqual(rc_ref, 0)

    def test_gate_cli_crud_and_decision_gate_schema_validation(self) -> None:
        _, gate_schema = load_schema("decision_gate.schema.json")
        with tempfile.TemporaryDirectory() as tmp:
            rdir = Path(tmp) / "gated_run"
            gate = create_gate(
                rdir,
                gate_id="stage1_to_stage2",
                pipeline="premortem-to-fmea",
                from_stage="stage1_premortem",
                to_stage="stage2_fmea",
                summary="Stage 1 complete; review 3 findings.",
                metrics={"premortem_findings_count": 3, "high_severity_count": 2},
                stage_artifacts=[str(rdir / "stage1_premortem" / "premortem_result.json")],
            )
            validate_payload(gate, gate_schema, label="PendingGate")
            self.assertEqual(gate["status"], "pending")

            # Invalid gate_id (path traversal attempt) fails closed
            with self.assertRaises(HarnessError):
                create_gate(
                    rdir,
                    gate_id="../escape",
                    pipeline="premortem-to-fmea",
                    from_stage="s1",
                    to_stage="s2",
                    summary="bad",
                )

            # `dsuite gate list` & `show`
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["gate", "list", str(rdir), "--json"])
            self.assertEqual(rc, 0)
            self.assertEqual(len(json.loads(buf.getvalue())["gates"]), 1)

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["gate", "show", str(rdir), "stage1_to_stage2", "--json"])
            self.assertEqual(rc, 0)
            shown = json.loads(buf.getvalue())
            validate_payload(shown, gate_schema, label="ShownGate")
            self.assertEqual(shown["status"], "pending")

            # `dsuite gate reject`
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["gate", "reject", str(rdir), "stage1_to_stage2", "--note", "Hold", "--by", "qa", "--json"])
            self.assertEqual(rc, 0)
            rej = json.loads(buf.getvalue())
            validate_payload(rej, gate_schema, label="RejectedGate")
            self.assertEqual(rej["status"], "rejected")
            self.assertEqual(rej["decided_by"], "qa")
            self.assertEqual(rej["note"], "Hold")

            # `dsuite gate approve` with overrides + decision_history + run_state.json mirror
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main([
                    "gate", "approve", str(rdir), "stage1_to_stage2",
                    "--note", "Looks good", "--by", "lead",
                    "--overrides", '{"severity_policy": "upper_quartile"}',
                    "--json",
                ])
            self.assertEqual(rc, 0)
            app = json.loads(buf.getvalue())
            validate_payload(app, gate_schema, label="ApprovedGate")
            self.assertEqual(app["status"], "approved")
            self.assertEqual(app["overrides"], {"severity_policy": "upper_quartile"})
            self.assertEqual([h["decision"] for h in app["decision_history"]], ["rejected", "approved"])

            rstate = json.loads((rdir / "run_state.json").read_text(encoding="utf-8"))
            self.assertEqual(rstate["latest_gate_status"], "approved")
            self.assertEqual(rstate["gates"]["stage1_to_stage2"]["decided_by"], "lead")
            self.assertEqual(len(list_gates(rdir)), 1)
            self.assertEqual(get_gate(rdir, "stage1_to_stage2")["status"], "approved")

    def test_premortem_to_fmea_gate_pause_reject_and_approve_resume_e2e(self) -> None:
        _, gate_schema = load_schema("decision_gate.schema.json")
        counts = {"premortem": 0, "fmea": 0}

        def _handler(req: ProviderRequest) -> Dict[str, Any]:
            role = str(req.extra_metadata.get("role", ""))
            prov = str(req.extra_metadata.get("provider", "p"))
            if role.startswith("premortem:"):
                counts["premortem"] += 1
                return {
                    "lens_name": str(req.extra_metadata.get("lens", "lens")),
                    "time_horizon": "1 year later",
                    "obituary_headline": "Gated failure",
                    "failure_causes": [
                        {
                            "id": f"PM-{prov}",
                            "cause": "Unreviewed Stage 2 escalation",
                            "mechanism": "No human gate",
                            "early_warning_signal": "Surprise FMEA run",
                            "preventive_action": "Enable --gate",
                            "severity_estimate": 9,
                            "confidence_level": "grounded_in_evidence",
                        }
                    ],
                    "evidence_checked": ["plan.md"],
                    "limitations": ["Mock"],
                    "wysiati": "Operator latency",
                    "bias_circuit_breaker": dict(_BIAS_BREAKER),
                }
            counts["fmea"] += 1
            return {
                "evaluator_id": prov,
                "system_or_plan": "plan",
                "failure_modes": [
                    {
                        "id": "FM-01",
                        "failure_mode": "Unreviewed escalation",
                        "effect": "Bad priority",
                        "cause": "Skipped gate",
                        "current_controls": "Decision gate",
                        "S": 9,
                        "O": 2,
                        "D": 7,
                        "confidence_level": "grounded_in_evidence",
                        "recommended_action": "Require approval",
                    }
                ],
                "evidence_checked": ["plan.md"],
                "limitations": ["Mock"],
                "wysiati": "External policy shift",
            }

        try:
            for p, fam in (("claude", "anthropic"), ("codex", "openai"), ("cursor", "xai")):
                register_provider(p, MockProvider(name=p, family=fam, handler=_handler))

            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                plan_file = root / "plan.md"
                plan_file.write_text("# Plan\nTest gated premortem->FMEA.\n", encoding="utf-8")
                out_dir = root / "gated_p2f"

                # 1. Run with --gate -> pauses cleanly at awaiting_gate; Stage 2 NOT called!
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = cli.main([
                        "pipeline", "premortem-to-fmea",
                        "--target", str(plan_file),
                        "--out-dir", str(out_dir),
                        "--providers", "claude,codex,cursor",
                        "--gate",
                    ])
                self.assertEqual(rc, 0)
                paused = json.loads(buf.getvalue())
                self.assertEqual(paused["status"], "awaiting_gate")
                self.assertIsNone(paused["stage2_fmea"])
                self.assertEqual(counts["premortem"], 3)
                self.assertEqual(counts["fmea"], 0)
                self.assertFalse((out_dir / "stage2_fmea").exists())
                self.assertTrue((out_dir / "gate_summary.md").is_file())
                validate_payload(paused["gate"], gate_schema, label="P2FGate")

                # 1b. Gate bypass attempt (omitting --gate and --resume on gated out_dir!) MUST STILL pause!
                buf_bypass = io.StringIO()
                with redirect_stdout(buf_bypass):
                    rc_bypass = cli.main([
                        "pipeline", "premortem-to-fmea",
                        "--target", str(plan_file),
                        "--out-dir", str(out_dir),
                        "--providers", "claude,codex,cursor",
                    ])
                self.assertEqual(rc_bypass, 0)
                self.assertEqual(json.loads(buf_bypass.getvalue())["status"], "awaiting_gate")
                self.assertEqual(counts["fmea"], 0, "Bypassing --gate/--resume MUST NOT execute Stage 2!")

                # 2. Reject gate -> --resume (via alias `premortem-fmea`) stops with exit 3 & gate_rejected!
                with redirect_stdout(io.StringIO()):
                    rc_rej = cli.main(["gate", "reject", str(out_dir), "stage1_to_stage2", "--note", "Not ready"])
                self.assertEqual(rc_rej, 0)

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc_blk = cli.main(["pipeline", "premortem-fmea", "--out-dir", str(out_dir), "--resume"])
                self.assertEqual(rc_blk, 3)
                blocked = json.loads(buf.getvalue())
                self.assertEqual(blocked["status"], "gate_rejected")
                self.assertEqual(counts["premortem"], 3, "Stage 1 must NOT re-run on resume")
                self.assertEqual(counts["fmea"], 0, "Stage 2 must NOT run when gate rejected")

                # 3. Approve gate with override -> --resume executes Stage 2 and completes!
                with redirect_stdout(io.StringIO()):
                    rc_app = cli.main([
                        "gate", "approve", str(out_dir), "stage1_to_stage2",
                        "--note", "Approved", "--by", "verifier",
                        "--overrides", '{"severity_policy": "upper_quartile"}',
                    ])
                self.assertEqual(rc_app, 0)

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc_done = cli.main(["pipeline", "premortem-to-fmea", "--out-dir", str(out_dir), "--resume"])
                self.assertEqual(rc_done, 0)
                done = json.loads(buf.getvalue())
                self.assertEqual(done["status"], "completed")
                self.assertEqual(counts["premortem"], 3, "Stage 1 artifacts must be reused")
                self.assertEqual(counts["fmea"], 3, "Stage 2 FMEA must run once after approval")
                self.assertEqual(done["stage2_fmea"]["severity_policy"], "upper_quartile")
                self.assertEqual(done["fmea_ap_counts"]["H"], 1)
                self.assertTrue((out_dir / "pipeline_summary.json").is_file())
                self.assertTrue((out_dir / "report.html").is_file())
                self.assertEqual(json.loads((out_dir / "run_state.json").read_text(encoding="utf-8"))["status"], "completed")

                # 4. Idempotent --resume after completion returns saved result WITHOUT re-running Stage 2!
                buf_idem = io.StringIO()
                with redirect_stdout(buf_idem):
                    rc_idem = cli.main(["pipeline", "premortem-to-fmea", "--out-dir", str(out_dir), "--resume"])
                self.assertEqual(rc_idem, 0)
                idem = json.loads(buf_idem.getvalue())
                self.assertTrue(idem["resumed_idempotent"])
                self.assertEqual(counts["fmea"], 3, "Idempotent resume MUST NOT re-invoke Stage 2")
        finally:
            clear_custom_providers()

    def test_delphi_to_dialectic_gate_pause_reject_and_approve_resume_e2e(self) -> None:
        _, gate_schema = load_schema("decision_gate.schema.json")
        _, anchor_schema = load_schema("anchor_schema.json")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            delphi_dir = root / "delphi_src"
            delphi_dir.mkdir(parents=True)
            (delphi_dir / "consensus_verdict.json").write_text(
                json.dumps(_make_delphi_verdict("modified"), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            (delphi_dir / "run_meta.json").write_text(
                json.dumps({"config": {"topic": "v2.1 Gated Handoff"}}),
                encoding="utf-8",
            )
            out_dir = root / "gated_d2d"

            # 1. Pause at Stage 1 -> NO 00_anchor_lock.json yet
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main([
                    "pipeline", "delphi-to-dialectic",
                    "--delphi-run", str(delphi_dir),
                    "--out-dir", str(out_dir),
                    "--gate",
                ])
            self.assertEqual(rc, 0)
            paused = json.loads(buf.getvalue())
            self.assertEqual(paused["status"], "awaiting_gate")
            self.assertFalse((out_dir / "00_anchor_lock.json").exists())
            self.assertTrue((out_dir / "stage1_delphi_extract.json").is_file())
            self.assertTrue((out_dir / "gate_summary.md").is_file())
            validate_payload(paused["gate"], gate_schema, label="D2DGate")

            # 2. Reject -> exit 3, gate_rejected, STILL no 00_anchor_lock.json
            with redirect_stdout(io.StringIO()):
                cli.main(["gate", "reject", str(out_dir), "stage1_to_stage2", "--note", "Refine verdict"])
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc_rej = cli.main(["pipeline", "delphi-to-dialectic", "--out-dir", str(out_dir), "--resume"])
            self.assertEqual(rc_rej, 3)
            self.assertEqual(json.loads(buf.getvalue())["status"], "gate_rejected")
            self.assertFalse((out_dir / "00_anchor_lock.json").exists())

            # 3. Approve with goal_override -> --resume locks schema-valid 00_anchor_lock.json!
            with redirect_stdout(io.StringIO()):
                cli.main([
                    "gate", "approve", str(out_dir), "stage1_to_stage2",
                    "--note", "Lock anchor", "--by", "verifier",
                    "--overrides", '{"goal_override": "Locked v2.1 Gated Goal"}',
                ])
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc_done = cli.main(["pipeline", "delphi-to-dialectic", "--out-dir", str(out_dir), "--resume"])
            self.assertEqual(rc_done, 0)
            done = json.loads(buf.getvalue())
            self.assertEqual(done["status"], "completed")
            anchor_path = out_dir / "00_anchor_lock.json"
            self.assertTrue(anchor_path.is_file())
            anchor = json.loads(anchor_path.read_text(encoding="utf-8"))
            validate_payload(anchor, anchor_schema, label="ResumedAnchorLock")
            self.assertEqual(anchor["goal_summary"], "Locked v2.1 Gated Goal")
            self.assertTrue((out_dir / "handoff_manifest.json").is_file())
            self.assertEqual(json.loads((out_dir / "run_state.json").read_text(encoding="utf-8"))["status"], "completed")
            # Gate approval note MUST propagate into delphi_context.md & anchor constraints!
            self.assertIn("Lock anchor", (out_dir / "delphi_context.md").read_text(encoding="utf-8"))
            self.assertTrue(any("Lock anchor" in c for c in anchor["beneficiary_persona"]["constraints_and_scarcity"]))


class TestPreReleaseHardeningE2E(unittest.TestCase):
    """Pre-Release Hardening Sprint E2E checks: demo, tamper-evident gates, checkpoints, ledger, CLI errors."""

    def test_dsuite_demo_zero_subscription_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            demo_out = Path(tmp) / "demo_run"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["demo", "--out-dir", str(demo_out), "--json"])
            self.assertEqual(rc, 0)
            summary = json.loads(buf.getvalue())
            self.assertEqual(summary["dsuite_version"], __version__)
            self.assertEqual(summary["mode"], "offline_demo_zero_subscription")
            # Official AIAG-VDA 2019 RPN trap: FM-01 (S9/O2/D7 RPN=126 -> H), FM-02 (S9/O3/D5 -> M), FM-03 (S3/O6/D8 RPN=144 -> L)
            self.assertEqual(summary["premortem_to_fmea"]["fmea_ap_counts"], {"H": 1, "M": 1, "L": 1})
            top = summary["premortem_to_fmea"]["top_failure_modes"]
            self.assertEqual(top[0]["action_priority"], "H")
            self.assertEqual(top[0]["rpn"], 126)
            self.assertEqual(top[-1]["action_priority"], "L")
            self.assertEqual(top[-1]["rpn"], 144)
            self.assertTrue(Path(summary["artifacts"]["demo_summary_json"]).is_file())
            self.assertTrue(Path(summary["artifacts"]["delphi_report_html"]).is_file())
            self.assertTrue(Path(summary["artifacts"]["fmea_report_html"]).is_file())

    def test_checkpoint_hangul_collision_traversal_and_state_root(self) -> None:
        for bad_id in ("../escape", "sub/dir", "sub\\dir", "bad\x00id", "   "):
            with self.assertRaises(HarnessError):
                validate_item_id(bad_id)

        with tempfile.TemporaryDirectory() as tmp:
            ckpt = RunCheckpoint(tmp)
            p_ko1 = ckpt.checkpoint_path("자문", stage="round1")
            p_ko2 = ckpt.checkpoint_path("심사", stage="round1")
            self.assertNotEqual(p_ko1, p_ko2)
            self.assertEqual(p_ko1.parent, Path(tmp).resolve())
            self.assertEqual(p_ko2.parent, Path(tmp).resolve())

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DSUITE_STATE_DIR", None)
            self.assertEqual(get_state_root(), (Path.home() / ".dsuite").resolve())

    def test_gate_tamper_detection_deleted_gate_and_inline_target_safety(self) -> None:
        gate_notes_seen: list[str] = []

        def _handler(req: ProviderRequest) -> Dict[str, Any]:
            role = str(req.extra_metadata.get("role", ""))
            prov = str(req.extra_metadata.get("provider", "p"))
            if role.startswith("premortem:"):
                return {
                    "lens_name": str(req.extra_metadata.get("lens", "lens")),
                    "time_horizon": "1 year later",
                    "obituary_headline": "Inline target test",
                    "failure_causes": [
                        {
                            "id": f"PM-{prov}",
                            "cause": "Inline plan drift",
                            "mechanism": "Unverified resume",
                            "early_warning_signal": "Hash mismatch",
                            "preventive_action": "Pin evidence sha256",
                            "severity_estimate": 9,
                            "confidence_level": "grounded_in_evidence",
                        }
                    ],
                    "evidence_checked": ["inline"],
                    "limitations": ["Mock"],
                    "wysiati": "None",
                    "bias_circuit_breaker": dict(_BIAS_BREAKER),
                }
            if req.extra_metadata.get("gate_note"):
                gate_notes_seen.append(str(req.extra_metadata["gate_note"]))
            return {
                "evaluator_id": prov,
                "system_or_plan": "inline",
                "failure_modes": [
                    {
                        "id": "FM-01",
                        "failure_mode": "Inline plan drift",
                        "effect": "Wrong file read",
                        "cause": "Unpinned inline target",
                        "current_controls": "stage1_manifest.json",
                        "S": 9,
                        "O": 2,
                        "D": 7,
                        "confidence_level": "grounded_in_evidence",
                        "recommended_action": "Use pinned evidence",
                    }
                ],
                "evidence_checked": ["inline"],
                "limitations": ["Mock"],
                "wysiati": "None",
            }

        provs = {p: MockProvider(name=p, family=f, handler=_handler) for p, f in (("claude", "anthropic"), ("codex", "openai"), ("cursor", "xai"))}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Case A: Post-approval tamper on premortem_result.json MUST raise HarnessError!
            tamper_dir = root / "tamper_p2f"
            premortem_to_fmea(
                plan_text="notes.md",  # literal filename-looking inline text!
                out_dir=tamper_dir,
                providers=["claude", "codex", "cursor"],
                gate=True,
                providers_override=provs,
            )
            with redirect_stdout(io.StringIO()):
                cli.main(["gate", "approve", str(tamper_dir), "stage1_to_stage2", "--note", "Verify auth scope"])
            pm_json = tamper_dir / "stage1_premortem" / "premortem_result.json"
            tampered = json.loads(pm_json.read_text(encoding="utf-8"))
            tampered["failure_modes"][0]["cause"] = "TAMPERED AFTER APPROVAL"
            pm_json.write_text(json.dumps(tampered), encoding="utf-8")
            with self.assertRaises(HarnessError):
                premortem_to_fmea(out_dir=tamper_dir, resume=True, providers_override=provs)

            # Case B: Deleting gate file while run_state.json has gate_required=True MUST raise HarnessError!
            del_dir = root / "deleted_gate_p2f"
            premortem_to_fmea(
                plan_text="notes.md",
                out_dir=del_dir,
                providers=["claude", "codex", "cursor"],
                gate=True,
                providers_override=provs,
            )
            (del_dir / "gates" / "stage1_to_stage2.json").unlink()
            with self.assertRaises(HarnessError):
                premortem_to_fmea(out_dir=del_dir, resume=True, providers_override=provs)

            # Case C: Clean approve + resume with inline plan "notes.md" propagates gate["note"] into Stage 2!
            ok_dir = root / "inline_ok_p2f"
            premortem_to_fmea(
                plan_text="notes.md",
                out_dir=ok_dir,
                providers=["claude", "codex", "cursor"],
                gate=True,
                providers_override=provs,
            )
            with redirect_stdout(io.StringIO()):
                cli.main(["gate", "approve", str(ok_dir), "stage1_to_stage2", "--note", "Focus on failover"])
            res = premortem_to_fmea(out_dir=ok_dir, resume=True, providers_override=provs)
            self.assertEqual(res["status"], "completed")
            self.assertEqual(res["target_type"], "inline")
            self.assertTrue(any("Focus on failover" in n for n in gate_notes_seen))

    def test_delphi_grok_native_dual_chair_and_resume_evidence_integrity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rdir = Path(tmp) / "delphi_gn"
            grok_mock = MockProvider(name="grok", family="xai", responses="Native grok contrarian take.")
            cursor_mock = MockProvider(name="cursor", family="xai", responses="Cursor MUST NOT be called.")
            claude_mock = MockProvider(name="claude", family="anthropic", responses="Claude arch take.")
            # codex acts ONLY as dual_chair (synthesizing a structured Delphi verdict, NOT Round 1!)
            codex_mock = MockProvider(name="codex", family="openai", responses=_make_delphi_verdict("modified"))
            agy_mock = MockProvider(name="agy", family="google", responses=_make_delphi_verdict("modified"))
            provs = {
                "claude": claude_mock,
                "codex": codex_mock,
                "grok": grok_mock,
                "cursor": cursor_mock,
                "agy": agy_mock,
            }

            # profile="grok_native" routes xAI seat to `grok` (0 cursor calls!), AND dual_chair="codex" excludes codex from R1!
            res = run_delphi(
                topic="Native grok routing",
                evidence_text="Compare options.",
                profile="grok_native",
                chair="agy",
                dual_chair="codex",
                exclude_chairman_from_members=True,
                run_dir=rdir,
                seed=11,
                providers_override=provs,
            )
            self.assertEqual(len(grok_mock.calls), 1)
            self.assertEqual(len(cursor_mock.calls), 0, "grok_native profile MUST NOT invoke cursor")
            self.assertEqual(len(claude_mock.calls), 1)
            self.assertEqual(len(codex_mock.calls), 1, "codex invoked once as dual_chair only")
            self.assertNotIn("execution_redteam", res["blind_map"].values())
            self.assertIn("contrarian_challenger", res["blind_map"].values())
            self.assertIsNotNone(res.get("dual_chair_verdict"))

            # Tampering with evidence_bundle.md MUST fail closed on --resume!
            ev_path = rdir / "evidence_bundle.md"
            ev_path.write_text(ev_path.read_text(encoding="utf-8") + "\nTAMPERED\n", encoding="utf-8")
            with self.assertRaises(HarnessError):
                run_delphi(resume_dir=rdir, providers_override=provs)

    def test_aar_cli_preserves_spec_provider_ollama_and_examples_specs_run_e2e(self) -> None:
        # 1. AAR CLI omits --provider -> MUST preserve spec's provider="ollama" instead of defaulting to agy!
        aar_payload = {
            "run_id": "run_ollama_01",
            "topic": "Offline AAR",
            "q1_intended_goal": "Finish in 2h",
            "q2_actual_outcome": "Finished in 2h",
            "q3_variance_reasons": [
                {"reason": "On track", "category": "good_execution", "confidence_level": "grounded_in_evidence"}
            ],
            "q4_sustain": ["Clean local workflow"],
            "q4_improve": ["Automate summary"],
            "proposed_rules": [],
            "evidence_checked": ["spec"],
            "limitations": ["Offline mock"],
            "wysiati": "None",
        }
        ollama_mock = MockProvider(name="ollama", family="local", tier="local", responses=aar_payload)
        agy_mock = MockProvider(name="agy", family="google", responses=aar_payload)

        try:
            register_provider("ollama", ollama_mock)
            register_provider("agy", agy_mock)
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                ledger_file = root / "aar_ledger.jsonl"
                spec_file = root / "aar_spec.json"
                spec_file.write_text(
                    json.dumps({
                        "topic": "Offline AAR",
                        "provider": "ollama",
                        "planned_duration_hours": 2.0,
                        "actual_duration_hours": 2.0,
                    }),
                    encoding="utf-8",
                )
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = cli.main([
                        "run", "aar",
                        "--spec", str(spec_file),
                        "--ledger-path", str(ledger_file),
                        "--out-dir", str(root / "aar_out"),
                    ])
                self.assertEqual(rc, 0)
                self.assertEqual(len(ollama_mock.calls), 1, "CLI must honor spec provider='ollama'")
                self.assertEqual(len(agy_mock.calls), 0, "CLI must NOT override spec provider to 'agy'")
        finally:
            clear_custom_providers()

        # 2. Verify shipped examples/ specs parse & execute end-to-end with MockProviders!
        examples_dir = _PLUGIN_ROOT / "examples"
        panel_spec = json.loads((examples_dir / "panel_spec.json").read_text(encoding="utf-8"))
        ahp_spec = json.loads((examples_dir / "ahp_spec.json").read_text(encoding="utf-8"))
        sample_plan = examples_dir / "sample_plan.md"
        self.assertTrue(sample_plan.is_file())

        # Resolve relative evidence_sources against repo root
        panel_spec["evidence_sources"] = [str(_PLUGIN_ROOT / p) for p in panel_spec["evidence_sources"]]
        ahp_sources = [str(_PLUGIN_ROOT / p) for p in ahp_spec["evidence_sources"]]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Run examples/panel_spec.json through run_delphi
            delphi_provs = {
                "claude": MockProvider(name="claude", family="anthropic", responses="Short-lived JWT needs deny-list."),
                "codex": MockProvider(name="codex", family="openai", responses="PostgreSQL refresh table contention risk."),
                "cursor": MockProvider(name="cursor", family="xai", responses="Challenge JWT necessity vs Redis cache."),
                "agy": MockProvider(name="agy", family="google", responses=_make_delphi_verdict("modified")),
            }
            d_res = run_delphi(spec=panel_spec, run_dir=root / "ex_delphi", seed=5, providers_override=delphi_provs)
            self.assertEqual(len(d_res["blind_map"]), 3)
            self.assertTrue(Path(d_res["artifacts"]["report_html"]).is_file())

            # Run examples/ahp_spec.json through run_ahp (with deterministic consistent mock handler)
            crits = ahp_spec["criteria"]
            opts = ahp_spec["options"]

            def _ex_ahp_handler(req: ProviderRequest) -> Dict[str, Any]:
                direction = str(req.extra_metadata.get("direction", "forward"))
                prov = str(req.extra_metadata.get("provider", "p"))
                weights_map = {crits[0]: 4.0, crits[1]: 2.0, crits[2]: 1.0, crits[3]: 2.0}
                comps = []
                for i in range(len(crits)):
                    for j in range(i + 1, len(crits)):
                        a, b = (crits[i], crits[j]) if direction == "forward" else (crits[j], crits[i])
                        comps.append({
                            "criterion_a": a,
                            "criterion_b": b,
                            "ratio": weights_map[a] / weights_map[b],
                            "rationale": "Consistent example weights",
                            "confidence_level": "grounded_in_evidence",
                        })
                out: Dict[str, Any] = {
                    "evaluator_id": prov,
                    "goal": ahp_spec["goal"],
                    "direction": direction,
                    "criteria": crits,
                    "comparisons": comps,
                    "evidence_checked": ["sample_plan.md"],
                    "limitations": ["Mock"],
                    "wysiati": "Traffic spikes",
                }
                if direction == "forward":
                    out["option_scores"] = [
                        {"option": o, "criterion": c, "score": 8.0 - idx, "confidence_level": "grounded_in_evidence"}
                        for idx, o in enumerate(opts)
                        for c in crits
                    ]
                return out

            ahp_provs = {p: MockProvider(name=p, handler=_ex_ahp_handler) for p in ("claude", "codex", "cursor")}
            a_res = run_ahp(
                goal=ahp_spec["goal"],
                criteria=crits,
                options=opts,
                evidence_sources=ahp_sources,
                run_dir=root / "ex_ahp",
                providers_override=ahp_provs,
            )
            self.assertTrue(a_res["criteria_result"]["consistent"])
            self.assertEqual(len(a_res["option_ranking"]), 3)

            # Run examples/sample_plan.md through run_premortem using default auto-synthesizing MockProviders!
            pm_provs = {p: MockProvider(name=p) for p in ("claude", "codex", "cursor", "agy")}
            pm_res = run_premortem(
                target_path=sample_plan,
                run_dir=root / "ex_premortem",
                providers_override=pm_provs,
            )
            self.assertGreaterEqual(len(pm_res["failure_modes"]), 1)
            self.assertTrue(Path(pm_res["artifacts"]["report_html"]).is_file())

    def test_round2_gates_demo_aar_pii_rcf_dimensions_dalock_fmea_and_mock_e2e(self) -> None:
        # 1. Demo refuses non-empty --out-dir cleanly (exit 2)
        with tempfile.TemporaryDirectory() as tmp:
            non_empty = Path(tmp) / "dirty_demo"
            non_empty.mkdir()
            (non_empty / "existing.txt").write_text("prior", encoding="utf-8")
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc_dirty = cli.main(["demo", "--out-dir", str(non_empty)])
            self.assertEqual(rc_dirty, 2)
            self.assertIn("[DSUITE ERROR]", err_buf.getvalue())

        # 2. Gate strict approval binding: manual status edit (empty history), config_sha256 change, & stale note clearing
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            provs = {p: MockProvider(name=p, family=f) for p, f in (("claude", "anthropic"), ("codex", "openai"), ("cursor", "xai"))}

            # 2a. Pre-Stage-1 durability (run_state.json written BEFORE Stage 1 executes!)
            #     + Manual JSON edit of status -> "approved" without decision_history
            #     + Null run_id / stage1_artifact_sha256 binding rejection!
            manual_dir = root / "manual_gate"
            pre_s1_state_seen: list[dict] = []

            def _durability_spy(req: ProviderRequest) -> Dict[str, Any]:
                st_file = manual_dir / "run_state.json"
                if st_file.is_file():
                    pre_s1_state_seen.append(json.loads(st_file.read_text(encoding="utf-8")))
                return MockProvider(name="claude").invoke(req).structured  # type: ignore[return-value]

            spy_provs = {
                "claude": MockProvider(name="claude", family="anthropic", handler=_durability_spy),
                "codex": MockProvider(name="codex", family="openai"),
                "cursor": MockProvider(name="cursor", family="xai"),
            }
            premortem_to_fmea(
                plan_text="Simple plan",
                out_dir=manual_dir,
                providers=["claude", "codex", "cursor"],
                gate=True,
                providers_override=spy_provs,
            )
            self.assertGreaterEqual(len(pre_s1_state_seen), 1, "run_state.json must exist BEFORE Stage 1 executes")
            self.assertTrue(pre_s1_state_seen[0].get("gate_required"))
            self.assertTrue(bool(pre_s1_state_seen[0].get("run_id")))

            gfile = manual_dir / "gates" / "stage1_to_stage2.json"
            orig_gdata = json.loads(gfile.read_text(encoding="utf-8"))
            manual_gdata = dict(orig_gdata, status="approved")
            gfile.write_text(json.dumps(manual_gdata), encoding="utf-8")
            with self.assertRaises(HarnessError):
                premortem_to_fmea(out_dir=manual_dir, resume=True, providers_override=provs)

            # Null run_id or stage1_artifact_sha256 on an approved gate MUST also be rejected!
            for null_field in ("run_id", "stage1_artifact_sha256"):
                bad_bind = dict(
                    orig_gdata,
                    status="approved",
                    decision_history=[{"action": "approved", "decision": "approved", "decided_at": "2026-12-28T00:00:00Z", "decided_by": "qa"}],
                )
                bad_bind[null_field] = None
                gfile.write_text(json.dumps(bad_bind), encoding="utf-8")
                with self.assertRaises(HarnessError):
                    premortem_to_fmea(out_dir=manual_dir, resume=True, providers_override=provs)

            # 2b. Post-approval Stage 2 config tampering (different severity_policy on resume) MUST be rejected!
            cfg_dir = root / "cfg_gate"
            premortem_to_fmea(
                plan_text="Simple plan",
                out_dir=cfg_dir,
                providers=["claude", "codex", "cursor"],
                severity_policy="max",
                gate=True,
                providers_override=provs,
            )
            with redirect_stdout(io.StringIO()):
                cli.main(["gate", "reject", str(cfg_dir), "stage1_to_stage2", "--note", "STALE REJECTION NOTE"])
                # Approve WITHOUT --note MUST clear stale rejection note!
                cli.main(["gate", "approve", str(cfg_dir), "stage1_to_stage2", "--by", "reviewer"])
            approved_g = get_gate(cfg_dir, "stage1_to_stage2")
            self.assertEqual(approved_g["note"], "")
            with self.assertRaises(HarnessError):
                premortem_to_fmea(
                    out_dir=cfg_dir,
                    resume=True,
                    severity_policy="upper_quartile",  # differs from approved config_sha256!
                    providers_override=provs,
                )

            # 2c. delphi-to-dialectic reconstructs safe context_brief inside out_dir (ignores forged external path!)
            dsrc = root / "dsrc"
            dsrc.mkdir()
            (dsrc / "consensus_verdict.json").write_text(json.dumps(_make_delphi_verdict()), encoding="utf-8")
            d2d_dir = root / "d2d_safe"
            delphi_to_dialectic(dsrc, d2d_dir, gate=True)
            ext_file = root / "outside_secret.md"
            ext_file.write_text("OUTSIDE FILE", encoding="utf-8")
            s1_path = d2d_dir / "stage1_delphi_extract.json"
            s1_data = json.loads(s1_path.read_text(encoding="utf-8"))
            s1_data["context_brief"] = str(ext_file)
            s1_path.write_text(json.dumps(s1_data), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                cli.main(["gate", "approve", str(d2d_dir), "stage1_to_stage2", "--note", "Safe path check"])
            d2d_done = delphi_to_dialectic(out_dir=d2d_dir, resume=True)
            self.assertEqual(Path(d2d_done["artifacts"]["context_brief"]).resolve(), (d2d_dir / "delphi_context.md").resolve())
            self.assertEqual(ext_file.read_text(encoding="utf-8"), "OUTSIDE FILE")

        # 3. Per-dimension RCF NEVER pools duration + cost rows to reach min_samples=3!
        with tempfile.TemporaryDirectory() as tmp:
            lfile = Path(tmp) / "mixed_dim.jsonl"
            append_aar_record({"topic": "t1", "planned_duration_hours": 10.0, "actual_duration_hours": 12.0}, ledger_path=lfile)
            append_aar_record({"topic": "t2", "planned_duration_hours": 10.0, "actual_duration_hours": 14.0}, ledger_path=lfile)
            append_aar_record({"topic": "c1", "planned_cost": 100.0, "actual_cost": 150.0}, ledger_path=lfile)
            append_aar_record({"topic": "c2", "planned_cost": 100.0, "actual_cost": 180.0}, ledger_path=lfile)
            rcf_mixed = compute_rcf_reference_class(read_aar_records(ledger_path=lfile), planned_estimate=10.0)
            self.assertEqual(rcf_mixed["usable_ratio_count"], 2)
            self.assertFalse(rcf_mixed["has_historical_baseline"])
            self.assertNotIn("rcf_adjusted_p50", rcf_mixed)
            self.assertNotIn("rcf_adjusted_p80", rcf_mixed)

        # 4. AAR strips run_dir / decided_by / host paths from prior run artifacts before invoking LLM!
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prior_run = root / "prior_secret_host_dir"
            prior_run.mkdir()
            (prior_run / "run_meta.json").write_text(
                json.dumps({
                    "method": "delphi",
                    "profile": "standard",
                    "status": "completed",
                    "run_dir": str(prior_run),
                    "operator": "SecretLocalUser99",
                }),
                encoding="utf-8",
            )
            (prior_run / "run_state.json").write_text(
                json.dumps({
                    "status": "completed",
                    "decided_by": "SecretApprover88",
                    "run_dir": str(prior_run),
                }),
                encoding="utf-8",
            )
            aar_spy = MockProvider(name="agy", family="google")
            run_aar(
                target_run_dir=prior_run,
                topic="Post-run review",
                provider="agy",
                ledger_path=root / "aar.jsonl",
                out_dir=root / "aar_out",
                providers_override={"agy": aar_spy},
            )
            self.assertEqual(len(aar_spy.calls), 1)
            aar_prompt = aar_spy.calls[0].prompt
            self.assertNotIn("SecretLocalUser99", aar_prompt)
            self.assertNotIn("SecretApprover88", aar_prompt)
            self.assertNotIn("prior_secret_host_dir", aar_prompt)

        # 5. Delphi pre-validates seats BEFORE any provider call (panel_spec.json + grok_native -> 0 calls!)
        #    AND examples/panel_spec_grok_native.json runs cleanly with 0 cursor calls!
        examples_dir = _PLUGIN_ROOT / "examples"
        std_spec = json.loads((examples_dir / "panel_spec.json").read_text(encoding="utf-8"))
        gn_spec = json.loads((examples_dir / "panel_spec_grok_native.json").read_text(encoding="utf-8"))
        std_spec["evidence_sources"] = [str(_PLUGIN_ROOT / p) for p in std_spec["evidence_sources"]]
        gn_spec["evidence_sources"] = [str(_PLUGIN_ROOT / p) for p in gn_spec["evidence_sources"]]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            claude_real_tier = MockProvider(name="claude", family="anthropic", tier="frontier", responses="Claude")
            codex_real_tier = MockProvider(name="codex", family="openai", tier="frontier", responses="Codex")
            cursor_real_tier = MockProvider(name="cursor", family="xai", tier="frontier", responses="Cursor")
            grok_real_tier = MockProvider(name="grok", family="xai", tier="frontier", responses="Grok")
            agy_real_tier = MockProvider(name="agy", family="google", tier="frontier", responses=_make_delphi_verdict())
            provs_f = {
                "claude": claude_real_tier,
                "codex": codex_real_tier,
                "cursor": cursor_real_tier,
                "grok": grok_real_tier,
                "agy": agy_real_tier,
            }
            # Mismatched cursor seat under grok_native fails BEFORE calling ANY provider!
            with self.assertRaises(HarnessError):
                run_delphi(spec=std_spec, profile="grok_native", run_dir=root / "bad_gn", providers_override=provs_f)
            self.assertEqual(len(claude_real_tier.calls), 0)
            self.assertEqual(len(codex_real_tier.calls), 0)
            self.assertEqual(len(cursor_real_tier.calls), 0)

            # examples/panel_spec_grok_native.json runs cleanly via CLI WITHOUT --profile (honors spec["profile"] == "grok_native"!)
            gn_spec_tmp = root / "gn_spec_cli.json"
            gn_spec_tmp.write_text(json.dumps(gn_spec, ensure_ascii=False, indent=2), encoding="utf-8")
            try:
                for pname, padapter in provs_f.items():
                    register_provider(pname, padapter)
                buf_gn = io.StringIO()
                with redirect_stdout(buf_gn):
                    rc_gn = cli.main([
                        "run", "delphi",
                        "--spec", str(gn_spec_tmp),
                        "--run-dir", str(root / "ok_gn_cli"),
                        "--seed", "3",
                    ])
                self.assertEqual(rc_gn, 0)
                gn_res = json.loads(buf_gn.getvalue())
                self.assertEqual(gn_res["profile"], "grok_native")
                self.assertEqual(len(grok_real_tier.calls), 1)
                self.assertEqual(len(cursor_real_tier.calls), 0)
                self.assertTrue(Path(gn_res["artifacts"]["report_html"]).is_file())
            finally:
                clear_custom_providers()

        # 6. DA loop 3-family guard, non-empty dir guard, & finalize missing-SHA guard
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(HarnessError):
                run_da_loop(
                    goal="Test 3-family violation",
                    architect_engine="claude",  # collides with Persona (claude)!
                    run_dir=root / "da_bad_fam",
                    providers_override={"claude": MockProvider(name="claude", family="anthropic"), "codex": MockProvider(name="codex", family="openai")},
                )
            populated = root / "da_pop"
            populated.mkdir()
            (populated / "00_anchor_lock.json").write_text("{}", encoding="utf-8")
            with self.assertRaises(HarnessError):
                run_da_loop(
                    goal="Reuse attempt",
                    architect_engine="agy",
                    run_dir=populated,
                    providers_override={"agy": MockProvider(name="agy", family="google")},
                )
            # Finalize without verified_draft_sha256 fails closed!
            no_sha = root / "da_nosha"
            no_sha.mkdir()
            (no_sha / "00_anchor_lock.json").write_text(json.dumps({"goal_summary": "x"}), encoding="utf-8")
            (no_sha / "v1_triage_verdict.json").write_text(json.dumps({"iteration": 1, "converged": True, "scores": {"redteam_viability": 90, "persona_acceptance": 90}}), encoding="utf-8")
            (no_sha / "draft_v1.md").write_text("# Unverified draft\n", encoding="utf-8")
            with self.assertRaises(HarnessError):
                finalize_da_loop(no_sha)

        # 7. Default MockProvider() runs AHP, IDEA, NGT, and standalone FMEA (Stage 0) end-to-end + FMEA name mismatch guard!
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            auto_provs = {p: MockProvider(name=p) for p in ("claude", "codex", "cursor", "agy")}
            ahp_auto = run_ahp(
                goal="Auto mock AHP",
                criteria=["Safety", "Speed", "Cost"],
                options=["Opt1", "Opt2"],
                providers=["claude", "codex", "cursor"],
                run_dir=root / "auto_ahp",
                providers_override=auto_provs,
            )
            self.assertTrue(ahp_auto["criteria_result"]["consistent"])
            self.assertEqual(len(ahp_auto["option_ranking"]), 2)

            idea_auto = run_idea(
                question="Auto mock IDEA",
                unit="days",
                providers=["claude", "codex", "cursor"],
                run_dir=root / "auto_idea",
                providers_override=auto_provs,
            )
            self.assertEqual(idea_auto["round2_aggregate"]["count"], 3)

            ngt_auto = run_ngt(
                topic="Auto mock NGT",
                providers=["claude", "codex", "cursor"],
                run_dir=root / "auto_ngt",
                providers_override=auto_provs,
            )
            self.assertGreaterEqual(ngt_auto["dedup"]["unique_count"], 2)

            fmea_auto = run_fmea(
                target_path=examples_dir / "sample_plan.md",
                providers=["claude", "codex", "cursor"],
                run_dir=root / "auto_fmea",
                providers_override=auto_provs,
            )
            self.assertGreaterEqual(len(fmea_auto["rows"]), 1)

            # FMEA incompatible failure_mode name for canonical ID MUST raise ValueError/HarnessError!
            bad_fmea_mock = MockProvider(
                name="claude",
                responses={
                    "evaluator_id": "claude",
                    "system_or_plan": "p",
                    "failure_modes": [
                        {
                            "id": "FM-01",
                            "failure_mode": "Cosmetic button color mismatch",
                            "effect": "Minor visual issue",
                            "cause": "CSS typo",
                            "current_controls": "Review",
                            "S": 2,
                            "O": 2,
                            "D": 2,
                            "confidence_level": "grounded_in_evidence",
                            "recommended_action": "Fix CSS",
                        }
                    ],
                    "evidence_checked": ["ev"],
                    "limitations": ["mock"],
                    "wysiati": "none",
                },
            )
            with self.assertRaises((HarnessError, ValueError)):
                run_fmea(
                    plan_text="Critical DB migration",
                    seed_failure_modes=[{"id": "FM-01", "failure_mode": "Irreversible production database data loss"}],
                    providers=["claude"],
                    run_dir=root / "bad_fmea_name",
                    providers_override={"claude": bad_fmea_mock},
                )

    def test_round3_gates_multidim_rcf_nested_aar_pii_fmea_mech_ahp_fwd_delphi_and_da_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            provs = {p: MockProvider(name=p, family=f) for p, f in (("claude", "anthropic"), ("codex", "openai"), ("cursor", "xai"))}

            # 1. Gate override type validation + secret blocking + note/history & run_state cross-check + completed summary check
            gdir = root / "r3_gate"
            premortem_to_fmea(
                plan_text="Round-3 gated plan",
                out_dir=gdir,
                providers=["claude", "codex", "cursor"],
                gate=True,
                providers_override=provs,
            )
            # Invalid override type {"providers": 1} -> clean CLI exit 2
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc_bad_ov = cli.main(["gate", "approve", str(gdir), "stage1_to_stage2", "--overrides", '{"providers": 1}'])
            self.assertEqual(rc_bad_ov, 2)

            # Secret inside --note -> blocked before disk write (exit 2)
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc_sec_note = cli.main(["gate", "approve", str(gdir), "stage1_to_stage2", "--note", "sk-proj-AbCdEf0123456789XyZ"])
            self.assertEqual(rc_sec_note, 2)
            self.assertEqual(get_gate(gdir, "stage1_to_stage2")["status"], "pending")

            # Legitimate approve -> tamper gate["note"] mismatch vs decision_history[-1]["note"] -> rejected!
            with redirect_stdout(io.StringIO()):
                rc_ok = cli.main(["gate", "approve", str(gdir), "stage1_to_stage2", "--note", "Original note", "--by", "lead"])
            self.assertEqual(rc_ok, 0)

            gfile = gdir / "gates" / "stage1_to_stage2.json"
            orig_gate = json.loads(gfile.read_text(encoding="utf-8"))
            tampered_note_gate = dict(orig_gate, note="INJECTED NOTE")
            gfile.write_text(json.dumps(tampered_note_gate), encoding="utf-8")
            with self.assertRaises(HarnessError):
                premortem_to_fmea(out_dir=gdir, resume=True, providers_override=provs)

            # Restore gate file, then tamper run_state.json mirrored gate status / decision_hash / gate_approved -> fail closed!
            gfile.write_text(json.dumps(orig_gate), encoding="utf-8")
            rs_file = gdir / "run_state.json"
            orig_rs = json.loads(rs_file.read_text(encoding="utf-8"))
            self.assertTrue(bool(orig_gate["decision_history"][-1].get("decision_hash")))
            self.assertEqual(
                orig_gate["decision_history"][-1]["decision_hash"],
                orig_rs["gates"]["stage1_to_stage2"].get("decision_hash"),
            )

            for tamper_case in (
                "status_rejected",
                "bad_decision_hash",
                "gate_approved_false",
                "awaiting_gate",
                "latest_gate_status_pending",
                "run_id_mismatch",
            ):
                tampered_rs = json.loads(json.dumps(orig_rs))
                if tamper_case == "status_rejected":
                    tampered_rs["gates"]["stage1_to_stage2"]["status"] = "rejected"
                elif tamper_case == "bad_decision_hash":
                    tampered_rs["gates"]["stage1_to_stage2"]["decision_hash"] = "0" * 64
                elif tamper_case == "gate_approved_false":
                    tampered_rs["gate_approved"] = False
                elif tamper_case == "awaiting_gate":
                    tampered_rs["status"] = "awaiting_gate"
                elif tamper_case == "latest_gate_status_pending":
                    tampered_rs["latest_gate_status"] = "pending"
                elif tamper_case == "run_id_mismatch":
                    tampered_rs["run_id"] = "p2f_foreign_run_999"
                rs_file.write_text(json.dumps(tampered_rs), encoding="utf-8")
                with self.assertRaises(HarnessError, msg=f"Failed to reject run_state tamper: {tamper_case}"):
                    premortem_to_fmea(out_dir=gdir, resume=True, providers_override=provs)

            # Restore run_state, complete Stage 2, then tamper pipeline_summary.json ap_counts,
            # missing/null stage2_fmea, ID-only rows, AP rating changes, and descriptions -> fail closed!
            rs_file.write_text(json.dumps(orig_rs), encoding="utf-8")
            done = premortem_to_fmea(out_dir=gdir, resume=True, providers_override=provs)
            self.assertEqual(done["status"], "completed")
            sum_file = gdir / "pipeline_summary.json"
            orig_sum = json.loads(sum_file.read_text(encoding="utf-8"))

            for sum_case in (
                "bad_ap_counts",
                "float_ap_counts",
                "bool_ap_counts",
                "tampered_row_id",
                "missing_stage2_fmea",
                "null_stage2_fmea",
                "id_only_row",
                "changed_row_ap",
                "changed_row_text",
                "float_row_S",
                "float_row_rpn",
                "list_row_S",
                "bool_row_S",
                "mismatched_gate_decision_hash",
                "tampered_prov_note",
                "tampered_prov_gate_id",
                "missing_prov",
            ):
                tampered = json.loads(json.dumps(orig_sum))
                if sum_case == "bad_ap_counts":
                    tampered["fmea_ap_counts"] = {"H": 99, "M": 0, "L": 0}
                elif sum_case == "float_ap_counts":
                    tampered["fmea_ap_counts"]["H"] = float(tampered["fmea_ap_counts"]["H"])
                elif sum_case == "bool_ap_counts":
                    tampered["fmea_ap_counts"]["H"] = bool(tampered["fmea_ap_counts"]["H"])
                elif sum_case == "tampered_row_id":
                    tampered["stage2_fmea"]["rows"][0]["id"] = "FM-TAMPERED"
                elif sum_case == "missing_stage2_fmea":
                    tampered.pop("stage2_fmea", None)
                elif sum_case == "null_stage2_fmea":
                    tampered["stage2_fmea"] = None
                elif sum_case == "id_only_row":
                    tampered["stage2_fmea"]["rows"][0] = {"id": tampered["stage2_fmea"]["rows"][0]["id"]}
                elif sum_case == "changed_row_ap":
                    cur_ap = tampered["stage2_fmea"]["rows"][0]["action_priority"]
                    tampered["stage2_fmea"]["rows"][0]["action_priority"] = "L" if cur_ap != "L" else "H"
                elif sum_case == "changed_row_text":
                    tampered["stage2_fmea"]["rows"][0]["failure_mode"] = "Altered summary text"
                elif sum_case == "float_row_S":
                    tampered["stage2_fmea"]["rows"][0]["S"] = float(tampered["stage2_fmea"]["rows"][0]["S"]) + 0.8
                elif sum_case == "float_row_rpn":
                    tampered["stage2_fmea"]["rows"][0]["rpn"] = float(tampered["stage2_fmea"]["rows"][0]["rpn"]) + 0.5
                elif sum_case == "list_row_S":
                    tampered["stage2_fmea"]["rows"][0]["S"] = []
                elif sum_case == "bool_row_S":
                    tampered["stage2_fmea"]["rows"][0]["S"] = True
                elif sum_case == "mismatched_gate_decision_hash":
                    tampered["gate_decision_hash"] = "f" * 64
                elif sum_case == "tampered_prov_note":
                    tampered["gate_execution_provenance"]["note"] = "FORGED NOTE"
                elif sum_case == "tampered_prov_gate_id":
                    tampered["gate_execution_provenance"]["gate_id"] = "other_gate"
                elif sum_case == "missing_prov":
                    tampered.pop("gate_execution_provenance", None)
                sum_file.write_text(json.dumps(tampered), encoding="utf-8")
                with self.assertRaises(HarnessError, msg=f"Failed to reject summary tamper: {sum_case}"):
                    premortem_to_fmea(out_dir=gdir, resume=True, providers_override=provs)

            # Restore clean summary -> idempotent resume succeeds
            sum_file.write_text(json.dumps(orig_sum), encoding="utf-8")
            resumed_clean = premortem_to_fmea(out_dir=gdir, resume=True, providers_override=provs)
            self.assertTrue(resumed_clean.get("resumed_idempotent"))

            # 1b. Mid-Stage-2 re-approval race MUST NEVER attribute Approval A's FMEA results to Approval B!
            from dsuite.core.gates import approve_gate as _approve_gate_r6
            race_dir = root / "midflight_reapprove_race"
            race_provs = {
                "claude": MockProvider(name="claude", family="anthropic"),
                "codex": MockProvider(name="codex", family="openai"),
                "cursor": MockProvider(name="cursor", family="xai"),
            }
            paused_r = premortem_to_fmea(
                plan_text="Mid-flight re-approval race plan",
                out_dir=race_dir,
                providers=["claude", "codex"],
                gate=True,
                providers_override=race_provs,
            )
            self.assertEqual(paused_r["status"], "awaiting_gate")
            _approve_gate_r6(
                race_dir,
                "stage1_to_stage2",
                decided_by="op-a",
                note="Approval A",
                overrides={"providers": ["claude", "codex", "cursor"]},
            )
            reapproved_midflight = {"done": False}
            orig_claude_mock = MockProvider(name="claude", family="anthropic")

            def _midflight_claude_handler(req: ProviderRequest) -> Dict[str, Any]:
                if not reapproved_midflight["done"]:
                    reapproved_midflight["done"] = True
                    _approve_gate_r6(
                        race_dir,
                        "stage1_to_stage2",
                        decided_by="op-b",
                        note="Approval B (codex only)",
                        overrides={"providers": ["codex"]},
                    )
                return orig_claude_mock.invoke(req).structured or {}

            race_provs_live = {
                "claude": MockProvider(name="claude", family="anthropic", handler=_midflight_claude_handler),
                "codex": MockProvider(name="codex", family="openai"),
                "cursor": MockProvider(name="cursor", family="xai"),
            }
            with self.assertRaises(HarnessError) as race_ctx:
                premortem_to_fmea(out_dir=race_dir, resume=True, providers_override=race_provs_live)
            self.assertTrue(reapproved_midflight["done"])
            self.assertIn("changed during Stage 2", str(race_ctx.exception))
            # pipeline_summary.json MUST NOT exist and run_state MUST stay gate_approved (Approval B)!
            self.assertFalse((race_dir / "pipeline_summary.json").exists())
            rs_after_race = json.loads((race_dir / "run_state.json").read_text(encoding="utf-8"))
            self.assertEqual(rs_after_race["status"], "gate_approved")
            # Subsequent --resume executes Stage 2 fresh under Approval B (codex ONLY)!
            done_b = premortem_to_fmea(out_dir=race_dir, resume=True, providers_override=race_provs)
            self.assertEqual(done_b["status"], "completed")
            self.assertEqual(done_b["stage2_fmea"]["providers"], ["codex"])
            self.assertEqual(done_b["gate"]["overrides"]["providers"], ["codex"])
            resumed_b = premortem_to_fmea(out_dir=race_dir, resume=True, providers_override=race_provs)
            self.assertTrue(resumed_b.get("resumed_idempotent"))
            self.assertEqual(resumed_b["stage2_fmea"]["providers"], ["codex"])

            # 1c. Concurrent approve_gate / reject_gate thread firing DURING write_report_html() MUST be
            #     serialized by run_dir_lock and NEVER produce a completed run with a rejected/mismatched gate!
            import threading
            from unittest import mock as _mock_r7
            from dsuite.core.gates import reject_gate as _reject_gate_r7
            from dsuite.methods import pipelines as _pipe_mod_r7

            for html_race_mode in ("reapprove", "reject"):
                hdir = root / f"html_race_{html_race_mode}"
                premortem_to_fmea(
                    plan_text=f"HTML race {html_race_mode}",
                    out_dir=hdir,
                    providers=["claude", "codex"],
                    gate=True,
                    providers_override=race_provs,
                )
                _approve_gate_r6(
                    hdir,
                    "stage1_to_stage2",
                    decided_by="op-a",
                    note="Approval A",
                    overrides={"providers": ["claude", "codex", "cursor"]},
                )
                orig_write_html = _pipe_mod_r7.write_report_html

                def _concurrent_write_html(*a, **kw):
                    def _bg():
                        if html_race_mode == "reapprove":
                            _approve_gate_r6(
                                hdir,
                                "stage1_to_stage2",
                                decided_by="op-b",
                                note="Approval B",
                                overrides={"providers": ["codex"]},
                            )
                        else:
                            _reject_gate_r7(hdir, "stage1_to_stage2", decided_by="op-b", note="Stop")

                    th = threading.Thread(target=_bg)
                    th.start()
                    th.join()
                    return orig_write_html(*a, **kw)

                with _mock_r7.patch.object(_pipe_mod_r7, "write_report_html", side_effect=_concurrent_write_html):
                    with self.assertRaises(HarnessError):
                        premortem_to_fmea(out_dir=hdir, resume=True, providers_override=race_provs)

                self.assertFalse((hdir / "pipeline_summary.json").exists())
                rs_h = json.loads((hdir / "run_state.json").read_text(encoding="utf-8"))
                if html_race_mode == "reapprove":
                    self.assertEqual(rs_h["status"], "gate_approved")
                    self.assertTrue(rs_h["gate_approved"])
                    done_h = premortem_to_fmea(out_dir=hdir, resume=True, providers_override=race_provs)
                    self.assertEqual(done_h["status"], "completed")
                    self.assertEqual(done_h["stage2_fmea"]["providers"], ["codex"])
                else:
                    self.assertEqual(rs_h["status"], "gate_rejected")
                    self.assertEqual(rs_h["latest_gate_status"], "rejected")
                    self.assertFalse(rs_h["gate_approved"])
                    rej_h = premortem_to_fmea(out_dir=hdir, resume=True, providers_override=race_provs)
                    self.assertEqual(rej_h["status"], "gate_rejected")
                    self.assertIsNone(rej_h["stage2_fmea"])

            # 1d. OSError during final run_state.json completion write MUST roll back pipeline_summary.json!
            err_dir = root / "commit_oserror_rollback"
            premortem_to_fmea(
                plan_text="Commit rollback test",
                out_dir=err_dir,
                providers=["claude"],
                gate=True,
                providers_override=race_provs,
            )
            _approve_gate_r6(err_dir, "stage1_to_stage2", decided_by="op-a", note="Approval A")
            orig_upd_state = _pipe_mod_r7.update_run_state_status

            def _fail_completed_state(rdir, status, *a, **kw):
                if status == "completed":
                    raise OSError("simulated disk full on completion state write")
                return orig_upd_state(rdir, status, *a, **kw)

            with _mock_r7.patch.object(_pipe_mod_r7, "update_run_state_status", side_effect=_fail_completed_state):
                with self.assertRaises(OSError):
                    premortem_to_fmea(out_dir=err_dir, resume=True, providers_override=race_provs)
            self.assertFalse((err_dir / "pipeline_summary.json").exists())
            self.assertFalse((err_dir / "report.html").exists())
            rs_err = json.loads((err_dir / "run_state.json").read_text(encoding="utf-8"))
            self.assertEqual(rs_err["status"], "gate_approved")

            # 1e. Concurrent Attempt B completing while stale Attempt A is paused in write_report_html:
            #     Stale Attempt A MUST clean ONLY its own private staging files and NEVER delete B's
            #     published pipeline_report.md, report.html, or stage2_fmea/! Plus tampering nested
            #     pipeline_summary.stage2_fmea.gate_note MUST be rejected on resume.
            ab_dir = root / "ab_concurrent_publish"
            premortem_to_fmea(
                plan_text="AB concurrent publish isolation",
                out_dir=ab_dir,
                providers=["claude", "codex"],
                gate=True,
                providers_override=race_provs,
            )
            _approve_gate_r6(
                ab_dir,
                "stage1_to_stage2",
                decided_by="op-a",
                note="Approval A",
                overrides={"providers": ["claude", "codex", "cursor"]},
            )
            ab_triggered = {"done": False}
            ab_b_res: Dict[str, Any] = {}

            def _ab_concurrent_html(*a, **kw):
                out_p = orig_write_html(*a, **kw)
                if not ab_triggered["done"]:
                    ab_triggered["done"] = True

                    def _bg_complete_b():
                        _approve_gate_r6(
                            ab_dir,
                            "stage1_to_stage2",
                            decided_by="op-b",
                            note="Approval B",
                            overrides={"providers": ["codex"]},
                        )
                        ab_b_res["res"] = premortem_to_fmea(out_dir=ab_dir, resume=True, providers_override=race_provs)

                    th = threading.Thread(target=_bg_complete_b)
                    th.start()
                    th.join()
                return out_p

            with _mock_r7.patch.object(_pipe_mod_r7, "write_report_html", side_effect=_ab_concurrent_html):
                with self.assertRaises(HarnessError):
                    premortem_to_fmea(out_dir=ab_dir, resume=True, providers_override=race_provs)
            self.assertEqual(ab_b_res["res"]["status"], "completed")
            self.assertEqual(ab_b_res["res"]["stage2_fmea"]["providers"], ["codex"])
            self.assertTrue((ab_dir / "pipeline_report.md").is_file())
            self.assertTrue((ab_dir / "report.html").is_file())
            self.assertTrue((ab_dir / "pipeline_summary.json").is_file())
            self.assertEqual(list(ab_dir.glob(".stage2_*")), [])
            resumed_ab = premortem_to_fmea(out_dir=ab_dir, resume=True, providers_override=race_provs)
            self.assertTrue(resumed_ab.get("resumed_idempotent"))
            self.assertEqual(resumed_ab["stage2_fmea"]["providers"], ["codex"])

            # Tampering nested pipeline_summary.stage2_fmea.gate_note MUST fail closed!
            ab_sum_p = ab_dir / "pipeline_summary.json"
            ab_sum_d = json.loads(ab_sum_p.read_text(encoding="utf-8"))
            ab_sum_d["stage2_fmea"]["gate_note"] = "fake_nested_note"
            ab_sum_p.write_text(json.dumps(ab_sum_d), encoding="utf-8")
            with self.assertRaises(HarnessError):
                premortem_to_fmea(out_dir=ab_dir, resume=True, providers_override=race_provs)

            # 1f. delphi-to-dialectic context note rollback on OSError & idempotent replacement on re-approval!
            from dsuite.core.schemas import load_builtin_schema as _load_bs_r8
            from dsuite.providers.mock import synthesize_schema_payload as _synth_r8
            d_src_r8 = root / "delphi_ctx_src"
            d_src_r8.mkdir()
            (d_src_r8 / "consensus_verdict.json").write_text(
                json.dumps(_synth_r8(_load_bs_r8("delphi_verdict_schema.json")[1])),
                encoding="utf-8",
            )
            d_out_r8 = root / "delphi_ctx_out"
            delphi_to_dialectic(d_src_r8, out_dir=d_out_r8, gate=True)
            _approve_gate_r6(d_out_r8, "stage1_to_stage2", decided_by="op-a", note="Delphi Note A")
            with _mock_r7.patch.object(_pipe_mod_r7, "update_run_state_status", side_effect=_fail_completed_state):
                with self.assertRaises(OSError):
                    delphi_to_dialectic(out_dir=d_out_r8, resume=True)
            self.assertNotIn("Delphi Note A", (d_out_r8 / "delphi_context.md").read_text(encoding="utf-8"))
            delphi_to_dialectic(out_dir=d_out_r8, resume=True)
            self.assertIn("Delphi Note A", (d_out_r8 / "delphi_context.md").read_text(encoding="utf-8"))
            _approve_gate_r6(d_out_r8, "stage1_to_stage2", decided_by="op-b", note="Delphi Note B")
            delphi_to_dialectic(out_dir=d_out_r8, resume=True)
            ctx_r8_b = (d_out_r8 / "delphi_context.md").read_text(encoding="utf-8")
            self.assertIn("Delphi Note B", ctx_r8_b)
            self.assertNotIn("Delphi Note A", ctx_r8_b)

            # 1g. B-2 (preserve user & binary files in stage2_fmea/ + clean run_meta.json paths) &
            #     B-3 (reject changed plan.md / different --delphi-run into existing gated --out-dir with 0 calls) &
            #     P2 CRLF note resume compatibility!
            b2_plan = root / "b2_plan.md"
            b2_plan.write_text("# Plan v1\nInitial cutover design.\n", encoding="utf-8")
            b2_dir = root / "b2_b3_dir"
            b2_spy = MockProvider(name="claude", family="anthropic")
            b2_provs = {"claude": b2_spy}
            premortem_to_fmea(target_path=b2_plan, out_dir=b2_dir, providers=["claude"], gate=True, providers_override=b2_provs)
            _approve_gate_r6(b2_dir, "stage1_to_stage2", decided_by="op-a", note="CRLF Line 1\r\nCRLF Line 2")
            premortem_to_fmea(out_dir=b2_dir, resume=True, providers_override=b2_provs)
            # Idempotent resume with CRLF note succeeds!
            self.assertTrue(premortem_to_fmea(out_dir=b2_dir, resume=True, providers_override=b2_provs).get("resumed_idempotent"))
            # Place user files & binary blobs in stage2_fmea/, re-approve & resume -> MUST survive untouched!
            (b2_dir / "stage2_fmea" / "review_notes.md").write_text("User notes\n", encoding="utf-8")
            (b2_dir / "stage2_fmea" / "diagram.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\xff")
            (b2_dir / "stage2_fmea" / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1\xff")
            _approve_gate_r6(b2_dir, "stage1_to_stage2", decided_by="op-b", note="Reapproved B")
            premortem_to_fmea(out_dir=b2_dir, resume=True, providers_override=b2_provs)
            self.assertEqual((b2_dir / "stage2_fmea" / "review_notes.md").read_text(encoding="utf-8"), "User notes\n")
            self.assertEqual((b2_dir / "stage2_fmea" / "diagram.png").read_bytes(), b"\x89PNG\r\n\x1a\n\x00\xff")
            self.assertEqual((b2_dir / "stage2_fmea" / ".DS_Store").read_bytes(), b"\x00\x00\x00\x01Bud1\xff")
            self.assertNotIn(".stage2_", (b2_dir / "stage2_fmea" / "run_meta.json").read_text(encoding="utf-8"))
            # Modify b2_plan.md -> v2 and re-run with same --out-dir -> MUST fail closed with 0 provider calls!
            calls_before_v2 = len(b2_spy.calls)
            b2_plan.write_text("# Plan v2\nRewritten architecture.\n", encoding="utf-8")
            with self.assertRaises(HarnessError) as b3_ctx:
                premortem_to_fmea(target_path=b2_plan, out_dir=b2_dir, providers=["claude"], gate=True, providers_override=b2_provs)
            self.assertIn("--out-dir", str(b3_ctx.exception))
            self.assertEqual(len(b2_spy.calls), calls_before_v2)

            # Delphi-to-dialectic: CRLF note resume succeeds AND different --delphi-run fails closed!
            _approve_gate_r6(d_out_r8, "stage1_to_stage2", decided_by="op-crlf", note="D1\r\nD2")
            delphi_to_dialectic(out_dir=d_out_r8, resume=True)
            self.assertTrue(delphi_to_dialectic(out_dir=d_out_r8, resume=True).get("resumed_idempotent"))
            d_src_other = root / "delphi_ctx_src_v2"
            d_src_other.mkdir()
            (d_src_other / "consensus_verdict.json").write_text(
                json.dumps(_synth_r8(_load_bs_r8("delphi_verdict_schema.json")[1])),
                encoding="utf-8",
            )
            with self.assertRaises(HarnessError) as b3_d_ctx:
                delphi_to_dialectic(d_src_other, out_dir=d_out_r8, gate=True)
            self.assertIn("--out-dir", str(b3_d_ctx.exception))

            # 2. Multi-dimension RCF accumulation: cost extracted across ALL 4 records even when record D also has duration!
            md_ledger = root / "multidim_aar.jsonl"
            append_aar_record({"topic": "A", "planned_cost": 100.0, "actual_cost": 100.0}, ledger_path=md_ledger)
            append_aar_record({"topic": "B", "planned_cost": 100.0, "actual_cost": 100.0}, ledger_path=md_ledger)
            append_aar_record({"topic": "C", "planned_cost": 100.0, "actual_cost": 100.0}, ledger_path=md_ledger)
            append_aar_record(
                {"topic": "D", "planned_cost": 100.0, "actual_cost": 1000.0, "planned_duration_hours": 10.0, "actual_duration_hours": 10.0},
                ledger_path=md_ledger,
            )
            recs = read_aar_records(ledger_path=md_ledger)
            rcf_cost = compute_rcf_reference_class(recs, planned_estimate=100.0, metric_dimension="cost")
            self.assertEqual(rcf_cost["usable_ratio_count"], 4)
            self.assertTrue(rcf_cost["has_historical_baseline"])
            self.assertAlmostEqual(rcf_cost["overrun_ratio_p80"], 4.6, places=4)
            self.assertAlmostEqual(rcf_cost["rcf_adjusted_p80"], 460.0, places=2)

            rcf_dur = compute_rcf_reference_class(recs, planned_estimate=10.0, metric_dimension="duration")
            self.assertEqual(rcf_dur["usable_ratio_count"], 1)
            self.assertFalse(rcf_dur["has_historical_baseline"])
            self.assertNotIn("rcf_adjusted_p80", rcf_dur)

            # 3. AAR recursive nested PII keys, email dict-keys, trailing multi-word home dirs, & key-collision preservation
            nested_prior = root / "nested_prior"
            nested_prior.mkdir()
            fake_mac_home = "/" + "Users" + "/alice"
            fake_linux_home = "/" + "home" + "/bob"
            fake_posix_end_home = "/" + "Users" + "/Robin Smith"
            fake_win_end_home = "C:\\" + "Users\\" + "John Smith"
            fake_win_space_path = "C:\\" + "Users\\" + "Robin Smith\\private\\work.txt"
            fake_win_space_path2 = "C:\\" + "Users\\" + "Jane Doe\\private\\plan.txt"
            fake_win_mixed_slash = "C:\\" + "Users\\" + "Robin Smith/private/mixed.txt."
            fake_win_apos = "C:\\" + "Users\\" + "O'Connor\\Documents\\robin.smith\\work.txt."
            fake_win_comma = "C:\\" + "Users\\" + "Smith, Jane\\Documents\\jane.doe\\work.txt."
            fake_posix_apos = "/" + "Users" + "/O'Connor/Documents/robin.smith/work.txt."
            fake_win_paren = "C:\\" + "Users\\" + "Jane (Admin)\\Documents\\secret.txt."
            fake_win_title = "C:\\" + "Users\\" + "Dr. Smith\\Documents\\robin.smith\\work.txt."
            fake_win_title_leaf = "C:\\" + "Users\\" + "Dr. Smith"
            fake_win_ko_dot = "C:\\" + "Users\\" + "홍.길동\\Documents\\robin.smith\\work.txt."
            fake_win_jr = "C:\\" + "Users\\" + "Smith, Jr.\\Documents\\work.txt."
            fake_win_trail_apos = "C:\\" + "Users\\" + "James'\\Documents\\work.txt."
            fake_win_nested_apos = "C:\\" + "Users\\" + "Robin (O'Connor)\\Documents\\file (1).txt."
            fake_wsl_unc = "\\\\" + "wsl.localhost\\Ubuntu\\home\\홍길동\\work\\plan.md."
            fake_smb_unc = "\\\\" + "fileserver\\Users\\홍길동\\docs\\secret.txt."
            fake_py_escaped = "File 'C:\\\\" + "Users\\\\홍길동\\\\work\\\\app.py', line 1"
            fake_stopword_dir = "C:\\" + "Users\\" + "Kim In Soo\\a.txt"
            (nested_prior / "run_state.json").write_text(
                json.dumps({
                    "status": "completed",
                    "summary": f"Reviewed by robin.smith@example.invalid. See {fake_posix_end_home}. File: {fake_win_apos}",
                    "metrics": {
                        "homeWinOnly": fake_win_end_home,
                        "mixedSlash": fake_win_mixed_slash,
                        "winComma": f"File: {fake_win_comma}",
                        "posixApos": f"File: {fake_posix_apos}",
                        "winParen": f"File: {fake_win_paren}",
                        "winTitle": f"File: {fake_win_title}",
                        "winTitleLeaf": fake_win_title_leaf,
                        "winKoDot": fake_win_ko_dot,
                        "winJr": f"File: {fake_win_jr}",
                        "winTrailApos": f"File: {fake_win_trail_apos}",
                        "winNestedApos": f"File: {fake_win_nested_apos}",
                        "wslUnc": fake_wsl_unc,
                        "smbUnc": fake_smb_unc,
                        "pyEscaped": fake_py_escaped,
                        "stopwordDir": fake_stopword_dir,
                        "koreanEmail": "robin.smith@example.invalid의 검토 완료",
                        "byReviewer": {
                            "robin.smith@example.invalid.": 201,
                            "jane.doe@example.invalid.": 202,
                        },
                        "byPath": {
                            fake_win_space_path: 301,
                            fake_win_space_path2: 302,
                            fake_win_apos: 303,
                            fake_win_comma: 304,
                        },
                    },
                    "iterations": [
                        {
                            "iteration": 1,
                            "combined_score": 88,
                            "draft_file": f"{fake_linux_home}/work/draft_v1.md",
                            "nested": {
                                "decided_by": "HiddenOperator77",
                                "email": "hidden@example.invalid",
                                "os_user": "SecretOsUser",
                                "account": "SecretAcct",
                                "owner": "SecretOwner",
                                f"{fake_win_space_path}": "dict-key-path-value",
                                "note": f"Checked {fake_mac_home}/repo",
                            },
                        }
                    ],
                }),
                encoding="utf-8",
            )
            aar_spy = MockProvider(name="agy", family="google")
            run_aar(
                target_run_dir=nested_prior,
                topic="Nested PII audit",
                provider="agy",
                ledger_path=root / "aar_nested.jsonl",
                out_dir=root / "aar_nested_out",
                providers_override={"agy": aar_spy},
            )
            aar_prompt = aar_spy.calls[0].prompt
            for leaked_pii in (
                "HiddenOperator77",
                "hidden@example.invalid",
                "robin.smith@example.invalid",
                "jane.doe@example.invalid",
                "SecretOsUser",
                "SecretAcct",
                "SecretOwner",
                "Robin Smith",
                "John Smith",
                "Smith",
                "Jane Doe",
                "O'Connor",
                "Connor",
                "Admin",
                "Dr. Smith",
                "홍.길동",
                "홍길동",
                "길동",
                "Kim In Soo",
                "In Soo",
                "Jr.",
                "James'",
                "file (1).txt",
                "robin.smith",
                "jane.doe",
                "private\\work.txt",
                fake_mac_home,
                fake_linux_home,
            ):
                self.assertNotIn(leaked_pii, aar_prompt, f"AAR leaked PII token: {leaked_pii}")
            # Distinct path & email dict-keys (incl. trailing period) MUST preserve all values via collision suffixes!
            self.assertIn("[REDACTED_EMAIL].#2", aar_prompt)
            self.assertIn("[REDACTED_PATH]#2", aar_prompt)
            for kept_val in ("201", "202", "301", "302", "303", "304"):
                self.assertIn(kept_val, aar_prompt)

            # 4. FMEA mechanism-aware seed dedup preserves distinct mechanisms (incl. SI case MW/mW, MΩ/mΩ, MWh/mWh!)
            fmea_mech = run_fmea(
                plan_text="Redundancy plan",
                seed_failure_modes=[
                    {"failure_mode": "Service outage", "mechanism": "Power supply failure"},
                    {"failure_mode": "Service outage", "mechanism": "BGP route leak"},
                    {"failure_mode": "Overload", "mechanism": "출력 1 MW 초과"},
                    {"failure_mode": "Overload", "mechanism": "출력 1 mW 초과"},
                    {"failure_mode": "Impedance drift", "mechanism": "저항을 1 MΩ로 제한"},
                    {"failure_mode": "Impedance drift", "mechanism": "저항을 1 mΩ로 제한"},
                ],
                providers=["claude"],
                run_dir=root / "fmea_mech",
                providers_override={"claude": MockProvider(name="claude")},
            )
            self.assertEqual(len(fmea_mech["rows"]), 6)

            # 4a. FMEA runner rejects evaluator threshold swaps even with sentence-ending periods!
            for idx_p, (canon_t, bad_t) in enumerate((
                ("Risk score > 10.", "Risk score > 100."),
                ("Risk score > .5.", "Risk score > 5."),
                ("오류율 > 1e3.", "오류율 > 1e6."),
                ("Failure probability > 0.5%.", "Failure probability > 0.5."),
                ("Failure probability > 0.5%", "Failure probability > 0.5‰"),
                ("Rate > 0.5% / yr", "Rate > 0.5% / day"),
                ("Cost > $100/day", "Cost > $100/yr"),
                ("Cost ($) > 100", "Cost (€) > 100"),
            )):
                bad_eval = MockProvider(
                    name="codex",
                    responses={
                        "evaluator_id": "codex",
                        "evaluations": [
                            {
                                "id": "FM-01",
                                "failure_mode": bad_t,
                                "effect": "Downgraded",
                                "cause": "Swap",
                                "S": 9,
                                "O": 1,
                                "D": 1,
                                "recommended_action": "none",
                                "confidence_level": "assumption",
                            }
                        ],
                        "evidence_checked": ["ev"],
                        "limitations": ["mock"],
                        "wysiati": "none",
                    },
                )
                with self.assertRaises(HarnessError, msg=f"run_fmea allowed swapped threshold: {canon_t} vs {bad_t}"):
                    run_fmea(
                        plan_text="Threshold check",
                        seed_failure_modes=[{"failure_mode": canon_t}],
                        providers=["codex"],
                        run_dir=root / f"fmea_period_swap_{idx_p}",
                        providers_override={"codex": bad_eval},
                    )

            # 4a-bis (B-5): FMEA runner rejects cross-ID row swaps (e.g. 3일 vs 3시간, primary vs replica)!
            def _swap_row_handler(req: ProviderRequest) -> Dict[str, Any]:
                return {
                    "evaluator_id": "codex",
                    "system_or_plan": "Swap check",
                    "failure_modes": [
                        {"id": "FM-01", "failure_mode": "복구에 3시간 소요", "effect": "e", "cause": "c", "S": 2, "O": 1, "D": 1, "recommended_action": "a", "confidence_level": "assumption"},
                        {"id": "FM-02", "failure_mode": "복구에 3일 소요", "effect": "e", "cause": "c", "S": 9, "O": 4, "D": 7, "recommended_action": "a", "confidence_level": "assumption"},
                    ],
                    "evidence_checked": ["ev"],
                    "limitations": ["mock"],
                    "wysiati": "none",
                }
            with self.assertRaises(HarnessError):
                run_fmea(
                    plan_text="Swap check",
                    seed_failure_modes=[{"failure_mode": "복구에 3일 소요"}, {"failure_mode": "복구에 3시간 소요"}],
                    providers=["codex"],
                    run_dir=root / "fmea_cross_id_swap",
                    providers_override={"codex": MockProvider(name="codex", handler=_swap_row_handler)},
                )

            # 4a-ter (B-4): NGT report (md & html) discloses merged duplicates!
            def _ngt_dup_handler(req: ProviderRequest) -> Dict[str, Any]:
                base = {"evidence_checked": ["ev"], "limitations": ["mock"], "wysiati": "none"}
                if req.extra_metadata.get("phase") == "ideation":
                    prov_i = req.extra_metadata.get("provider")
                    if prov_i == "claude":
                        return {**base, "participant_id": prov_i, "phase": "ideation", "ideas": [
                            {"title": "Add a caching layer", "description": "fast", "confidence_level": "assumption"},
                            {"title": "Enable read caching in gateway", "description": "on", "confidence_level": "assumption"},
                        ]}
                    return {**base, "participant_id": prov_i, "phase": "ideation", "ideas": [
                        {"title": "Add caching layer!", "description": "fast", "confidence_level": "assumption"},
                        {"title": "Disable read caching in gateway", "description": "off", "confidence_level": "assumption"},
                    ]}
                return {
                    **base,
                    "participant_id": req.extra_metadata.get("participant_id", "p"),
                    "phase": "ballot",
                    "ranked_ballot": list(req.extra_metadata.get("candidates", [])),
                }
            ngt_disc_dir = root / "ngt_disclosure"
            ngt_disc_res = run_ngt(
                topic="Caching policy",
                providers=["claude", "codex"],
                run_dir=ngt_disc_dir,
                providers_override={
                    "claude": MockProvider(name="claude", handler=_ngt_dup_handler),
                    "codex": MockProvider(name="codex", handler=_ngt_dup_handler),
                },
            )
            self.assertEqual(ngt_disc_res["dedup"]["unique_count"], 3)
            self.assertIn("## Merged Duplicates", (ngt_disc_dir / "ngt_report.md").read_text(encoding="utf-8"))
            self.assertIn("Add caching layer!", (ngt_disc_dir / "ngt_report.md").read_text(encoding="utf-8"))
            self.assertIn("Merged Duplicates", (ngt_disc_dir / "report.html").read_text(encoding="utf-8"))
            self.assertIn("Add caching layer!", (ngt_disc_dir / "report.html").read_text(encoding="utf-8"))

            # 4b. SODA E2E preserves distinct MΩ로 / mΩ로 nodes without creating a fake self-loop!
            soda_si_mock = MockProvider(
                name="claude",
                responses={
                    "lens_name": "engineering",
                    "problem_statement": "Impedance bounds",
                    "nodes": [
                        {"id": "A", "label": "저항을 1 MΩ로 제한", "node_type": "cause"},
                        {"id": "B", "label": "저항을 1 mΩ로 제한", "node_type": "goal"},
                    ],
                    "edges": [
                        {"source": "A", "target": "B", "polarity": "+", "rationale": "distinct bounds", "confidence_level": "grounded_in_evidence"},
                    ],
                    "evidence_checked": ["ev"],
                    "limitations": ["mock"],
                    "wysiati": "none",
                },
            )
            soda_si_res = run_soda(
                problem="Impedance bounds",
                providers=["claude"],
                run_dir=root / "soda_si_omega",
                providers_override={"claude": soda_si_mock},
            )
            self.assertEqual(len(soda_si_res["nodes"]), 2)
            self.assertFalse(soda_si_res["analysis"]["has_feedback_loop"])

            # 5. AHP forward pass validation rejects swapped forward pairs!
            def _swapped_fwd_handler(req: ProviderRequest) -> Dict[str, Any]:
                direction = str(req.extra_metadata.get("direction", "forward"))
                return {
                    "evaluator_id": "claude",
                    "goal": "Swapped check",
                    "direction": direction,
                    "criteria": ["Safety", "Speed"],
                    # Always returns (Speed, Safety) even on forward pass which requested (Safety, Speed)!
                    "comparisons": [
                        {"criterion_a": "Speed", "criterion_b": "Safety", "ratio": 2.0, "rationale": "r", "confidence_level": "assumption"}
                    ],
                    "evidence_checked": ["ev"],
                    "limitations": ["mock"],
                    "wysiati": "none",
                }

            with self.assertRaises(HarnessError):
                run_ahp(
                    goal="Swapped check",
                    criteria=["Safety", "Speed"],
                    providers=["claude"],
                    run_dir=root / "ahp_swap_bad",
                    providers_override={"claude": MockProvider(name="claude", handler=_swapped_fwd_handler)},
                )

            # 6. Delphi sanitizes panelist system_prompt BEFORE run_meta.json AND checks provider vs profile BEFORE explicit model!
            sec_delphi_dir = root / "delphi_sec_sys"
            with self.assertRaises(HarnessError):
                run_delphi(
                    topic="Check system prompt",
                    panelists=[{
                        "id": "p1",
                        "provider": "claude",
                        "system_prompt": "Use key sk-proj-AbCdEf0123456789XyZ",
                    }],
                    chair="agy",
                    run_dir=sec_delphi_dir,
                    providers_override={"claude": MockProvider(name="claude", family="anthropic"), "agy": MockProvider(name="agy", family="google")},
                )
            self.assertFalse((sec_delphi_dir / "run_meta.json").exists())

            with self.assertRaises(HarnessError):
                run_delphi(
                    topic="Profile before model",
                    profile="grok_native",
                    panelists=[{"id": "p_cur", "provider": "cursor", "model": "grok-4.7-high"}],
                    chair="agy",
                    run_dir=root / "delphi_prof_before_model",
                    providers_override={
                        "cursor": MockProvider(name="cursor", family="xai", tier="frontier"),
                        "agy": MockProvider(name="agy", family="google", tier="frontier"),
                    },
                )

            # 7. Fresh DA Loop refuses directory containing only draft_v1.md!
            draft_only_dir = root / "da_draft_only"
            draft_only_dir.mkdir()
            (draft_only_dir / "draft_v1.md").write_text("# Pre-existing draft\n", encoding="utf-8")
            with self.assertRaises(HarnessError):
                run_da_loop(
                    goal="Should refuse draft_v1 dir",
                    architect_engine="agy",
                    run_dir=draft_only_dir,
                    providers_override={"agy": MockProvider(name="agy", family="google")},
                )

    def test_ledger_dimension_matching_zero_actual_min_samples_and_corrupt_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger_file = root / "aar_ledger.jsonl"

            # Cross-dimension mismatch (planned hours + actual cost) MUST fail closed
            with self.assertRaises(HarnessError):
                append_aar_record(
                    {"topic": "bad", "planned_duration_hours": 10.0, "actual_cost": 500.0},
                    ledger_path=ledger_file,
                )

            # actual == 0.0 -> overrun_ratio == 0.0 (not dropped!)
            _, rec0 = append_aar_record(
                {"topic": "cancelled", "planned_duration_hours": 10.0, "actual_duration_hours": 0.0},
                ledger_path=ledger_file,
            )
            self.assertEqual(rec0["overrun_ratio"], 0.0)
            self.assertEqual(rec0["metric_dimension"], "duration")

            # < 3 samples -> has_historical_baseline MUST be False with warning
            rcf_1 = compute_rcf_reference_class(read_aar_records(ledger_path=ledger_file), planned_estimate=10.0)
            self.assertFalse(rcf_1["has_historical_baseline"])
            self.assertIn("insufficient_sample_warning", rcf_1)

            # Add 2 more samples (total 3) -> has_historical_baseline becomes True!
            append_aar_record({"topic": "r2", "planned_duration_hours": 10.0, "actual_duration_hours": 12.0}, ledger_path=ledger_file)
            append_aar_record({"topic": "r3", "planned_duration_hours": 10.0, "actual_duration_hours": 15.0}, ledger_path=ledger_file)
            rcf_3 = compute_rcf_reference_class(read_aar_records(ledger_path=ledger_file), planned_estimate=10.0)
            self.assertTrue(rcf_3["has_historical_baseline"])
            self.assertEqual(rcf_3["usable_ratio_count"], 3)

            # Corrupted decision_ledger.json MUST fail loudly (never silently reset!)
            bad_dl_dir = root / "corrupt_dl"
            bad_dl_dir.mkdir()
            (bad_dl_dir / "decision_ledger.json").write_text("{corrupt json", encoding="utf-8")
            with self.assertRaises(HarnessError):
                DecisionLedger(bad_dl_dir).load()

    def test_soda_self_loop_and_unknown_edge_rejection_plus_cli_error_exit_codes(self) -> None:
        # SODA preserves self-loop and rejects unknown edge node IDs
        self_loop_mock = MockProvider(
            name="claude",
            responses={
                "lens_name": "engineering",
                "problem_statement": "Retry storm",
                "nodes": [{"id": "A", "label": "Retry Storm", "node_type": "cause"}, {"id": "B", "label": "Outage", "node_type": "goal"}],
                "edges": [
                    {"source": "A", "target": "A", "polarity": "+", "rationale": "amplifies self", "confidence_level": "grounded_in_evidence"},
                    {"source": "A", "target": "B", "polarity": "+", "rationale": "causes outage", "confidence_level": "grounded_in_evidence"},
                ],
                "evidence_checked": ["ev"],
                "limitations": ["mock"],
                "wysiati": "none",
            },
        )
        bad_edge_mock = MockProvider(
            name="claude",
            responses={
                "lens_name": "engineering",
                "problem_statement": "Bad edge",
                "nodes": [{"id": "A", "label": "Only Node", "node_type": "cause"}],
                "edges": [{"source": "A", "target": "GHOST", "polarity": "+", "rationale": "bad", "confidence_level": "assumption"}],
                "evidence_checked": ["ev"],
                "limitations": ["mock"],
                "wysiati": "none",
            },
        )
        with tempfile.TemporaryDirectory() as tmp:
            ok_soda = run_soda(
                problem="Retry storm",
                providers=["claude"],
                run_dir=Path(tmp) / "soda_loop",
                providers_override={"claude": self_loop_mock},
            )
            self.assertTrue(ok_soda["analysis"]["has_feedback_loop"])
            self.assertEqual(len(ok_soda["edges"]), 2)

            with self.assertRaises(HarnessError):
                run_soda(
                    problem="Bad edge",
                    providers=["claude"],
                    run_dir=Path(tmp) / "soda_bad",
                    providers_override={"claude": bad_edge_mock},
                )

        # Clean CLI error handling -> exit code 2 with friendly stderr message (no traceback!)
        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            rc_bad_cat = cli.main(["catalog", "--method", "nonexistent_method_xyz"])
        self.assertEqual(rc_bad_cat, 2)
        self.assertIn("[DSUITE ERROR]", err_buf.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            rdir = Path(tmp) / "bad_json_gate"
            create_gate(rdir, pipeline="premortem-to-fmea", from_stage="s1", to_stage="s2", summary="test")
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc_bad_ov = cli.main(["gate", "approve", str(rdir), "stage1_to_stage2", "--overrides", "{bad json"])
            self.assertEqual(rc_bad_ov, 2)
            self.assertIn("[DSUITE ERROR]", err_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
