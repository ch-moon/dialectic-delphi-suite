#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
5-Second Zero-Subscription Offline Showcase (`dsuite demo`, v2.1.0).

Executes TWO real end-to-end workflows using deterministic MockProviders and the
real pure-Python math engines (zero API keys, zero network calls, zero CLI setup):
1. Multi-Family Blind Delphi (Evidence Parity, cryptographic blind shuffle, speaker
   mention scrubbing, neutral third-family Chair synthesis, minority opinion preservation).
2. Pre-mortem -> AIAG-VDA 2019 FMEA Pipeline (illustrating why a catastrophic low-occurrence
   failure receives Action Priority H ahead of a higher-RPN nuisance rated L).

Generates offline single-file HTML reports (`delphi/report.html` and `premortem_fmea/report.html`)
plus `demo_summary.json`.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, Optional

from dsuite import __version__
from dsuite.core.checkpoint import atomic_write_json, make_run_dir
from dsuite.core.isolation import HarnessError
from dsuite.methods.delphi import run_delphi
from dsuite.methods.pipelines import premortem_to_fmea
from dsuite.providers.base import ProviderRequest
from dsuite.providers.mock import MockProvider

_DEMO_BIASES = {
    "self_interest_bias": "Checked: no vendor lock-in incentive; pure stdlib keeps zero switching cost.",
    "affect_heuristic": "Checked: weighted rollback blast radius over architectural novelty.",
    "groupthink_sunflower": "Checked: preserved minority objection on cutover verification.",
    "saliency_availability": "Checked: avoided over-indexing on recent outage anecdotes.",
    "confirmation_anchoring": "Checked: tested counter-evidence against dual-write migration.",
    "overconfidence_planning_fallacy": "Checked: added explicit restore drill and rollback tripwire.",
}

_DEMO_PLAN = """# Database Cutover Plan (Demo Scenario)
Objective: Migrate primary production PostgreSQL database from Region A to Region B in one 4-hour maintenance window.

## Proposed Steps
1. Take final logical backup and ship snapshot to Region B.
2. Switch application DNS and connection strings to Region B.
3. Keep Region A read-only for 24 hours as fallback.
4. Clean up legacy telemetry dashboards and minor UI flicker in admin console.
"""


def _build_demo_delphi_providers() -> Dict[str, MockProvider]:
    verdict = {
        "variant": "modified",
        "consensus_summary": (
            "Adopt staged shadow-read cutover with a mandatory pre-cutover backup restore drill "
            "and automated write-freeze verification rather than a single-shot weekend switch."
        ),
        "decisions": [
            {
                "id": "DEC-01",
                "topic": "Backup & Restore Verification",
                "verdict": "Run a full timed restore drill in Region B 48 hours before maintenance window.",
                "consensus_level": "unanimous",
                "confidence_level": "grounded_in_evidence",
                "rationale": "All blinded experts flagged unverified backup integrity as the primary catastrophic failure vector.",
                "supporting_experts": ["Expert A", "Expert B", "Expert C"],
                "dissenting_experts": [],
            },
            {
                "id": "DEC-02",
                "topic": "Cutover Pattern",
                "verdict": "Use logical replication catch-up + write-freeze checksum instead of cold logical dump/restore.",
                "consensus_level": "strong_majority",
                "confidence_level": "grounded_in_evidence",
                "rationale": "Cuts downtime from hours to minutes and preserves instant failback.",
                "supporting_experts": ["Expert A", "Expert B"],
                "dissenting_experts": ["Expert C"],
            },
        ],
        "minority_opinions": [
            {
                "expert_label": "Expert C",
                "point": "Logical replication adds schema-DDL lock edge cases if migrations run during replication.",
                "why_preserved": "High-leverage operational trap requiring an explicit DDL freeze window.",
                "trigger_to_revisit": "Any schema migration scheduled within 72 hours of cutover.",
                "confidence_level": "grounded_in_evidence",
            }
        ],
        "open_risks": [
            "Unverified logical backup integrity causing irreversible data loss.",
            "Split-brain writes during DNS TTL propagation.",
        ],
        "immutable_anchors_candidate": [
            "Zero data loss: timed restore drill must pass before cutover.",
            "Explicit write-freeze & row-count checksum before switching DNS.",
        ],
        "recommended_next_method": "premortem",
        "evidence_checked": ["evidence_bundle.md", "Expert A", "Expert B", "Expert C"],
        "limitations": ["Offline demo run with deterministic mock panelists (no live cluster metrics)."],
        "wysiati": "Downstream third-party webhook retry storms during write-freeze window.",
        "bias_circuit_breaker": dict(_DEMO_BIASES),
    }
    return {
        "claude": MockProvider(
            name="claude",
            family="anthropic",
            responses=(
                "As Claude from Anthropic: Step 1 lacks a verified restore drill. "
                "Mandate a timed restore test in Region B and an explicit write-freeze checksum."
            ),
        ),
        "codex": MockProvider(
            name="codex",
            family="openai",
            responses=(
                "As Codex from OpenAI: Cold logical dump/restore risks breaching the 4-hour window. "
                "Use logical replication + checksum verification; DNS TTL propagation risks split-brain writes."
            ),
        ),
        "cursor": MockProvider(
            name="cursor",
            family="xai",
            responses=(
                "As Grok from xAI: Contrarian warning — logical replication introduces DDL lock edge cases "
                "if schema changes land mid-sync. Freeze DDL 72h prior and verify restore backups first."
            ),
        ),
        "agy": MockProvider(
            name="agy",
            family="google",
            responses=verdict,
        ),
    }


def _build_demo_risk_providers() -> Dict[str, MockProvider]:
    def _handler(req: ProviderRequest) -> Dict[str, Any]:
        role = str(req.extra_metadata.get("role", ""))
        prov = str(req.extra_metadata.get("provider", "demo"))
        if role.startswith("premortem:"):
            lens = str(req.extra_metadata.get("lens", "lens"))
            cause_by_lens = {
                "ux_operator_burnout": (
                    "Minor admin dashboard flicker during cutover",
                    "Stale CSS cache causes cosmetic chart flicker in ops console",
                    "Visual QA screenshot mismatch",
                    "Hard-refresh dashboard asset cache post-cutover",
                    3,
                ),
                "architecture_execution": (
                    "Unverified backup snapshot corrupted during Region B restore",
                    "Silent checksum mismatch destroys primary production tables with no tested rollback",
                    "Restore drill omitted before maintenance window",
                    "Execute mandatory timed restore & checksum drill 48h prior",
                    9,
                ),
                "contrarian_uncomfortable_truth": (
                    "Split-brain writes during DNS TTL propagation",
                    "Stale workers continue writing to Region A after Region B opens for writes",
                    "Active write connections still open on Region A after switch",
                    "Enforce hard read-only lock on Region A before enabling Region B writes",
                    9,
                ),
            }
            cause, mech, warn, prev, sev = cause_by_lens.get(
                lens,
                (
                    "Unverified backup snapshot corrupted during Region B restore",
                    "Silent checksum mismatch destroys primary production tables",
                    "Restore drill omitted",
                    "Run mandatory timed restore drill",
                    9,
                ),
            )
            return {
                "lens_name": lens,
                "time_horizon": "6 months post-cutover",
                "obituary_headline": f"Cutover failed via {cause}",
                "failure_causes": [
                    {
                        "id": f"PM-{prov}",
                        "cause": cause,
                        "mechanism": mech,
                        "early_warning_signal": warn,
                        "preventive_action": prev,
                        "severity_estimate": sev,
                        "confidence_level": "grounded_in_evidence",
                    }
                ],
                "evidence_checked": ["evidence_bundle.md"],
                "limitations": ["Offline demo scenario."],
                "wysiati": "Third-party webhook retry queues during read-only lock.",
                "bias_circuit_breaker": dict(_DEMO_BIASES),
            }

        # FMEA stage: score every canonical FM-XX ID independently by actual failure_mode semantics
        # (resilient to deterministic seed shuffling!)
        canonical_seeds = req.extra_metadata.get("canonical_seeds") or []
        if not canonical_seeds:
            expected_ids = req.extra_metadata.get("expected_ids") or ["FM-01", "FM-02", "FM-03"]
            canonical_seeds = [
                {"id": expected_ids[0], "failure_mode": "Unverified backup snapshot corrupted during Region B restore"},
                {"id": expected_ids[1] if len(expected_ids) > 1 else "FM-02", "failure_mode": "Split-brain writes during DNS TTL propagation"},
                {"id": expected_ids[2] if len(expected_ids) > 2 else "FM-03", "failure_mode": "Minor admin dashboard flicker during cutover"},
            ]
        # Official AIAG-VDA 2019 RPN trap showcase:
        # Backup corruption: S=9, O=2, D=7 (RPN=126) -> AP=H (catastrophic data loss!)
        # Split-brain writes: S=9, O=3, D=5 (RPN=135) -> AP=M (high-severity moderate detection)
        # Dashboard flicker:  S=3, O=6, D=8 (RPN=144, HIGHER RPN!) -> AP=L (cosmetic nuisance!)
        fms = []
        for seed_item in canonical_seeds:
            fid = str(seed_item["id"])
            fm_name = str(seed_item["failure_mode"])
            low = fm_name.lower()
            if "backup" in low or "corrupt" in low:
                s, o, d = 9, 2, 7
                eff = "Irreversible production data loss"
                act = "Run timed backup restore + SHA-256 verification 48h before cutover"
            elif "split-brain" in low or "dns" in low:
                s, o, d = 9, 3, 5
                eff = "Divergent primary records requiring manual reconciliation"
                act = "Lock Region A read-only before opening Region B write traffic"
            else:
                s, o, d = 3, 6, 8
                eff = "Cosmetic UI annoyance for internal operators"
                act = "Purge CDN/static asset cache after cutover"
            fms.append({
                "id": fid,
                "failure_mode": fm_name,
                "effect": eff,
                "cause": "Demo cutover hazard",
                "current_controls": "Manual runbook checklist",
                "S": s,
                "O": o,
                "D": d,
                "confidence_level": "grounded_in_evidence",
                "recommended_action": act,
            })
        return {
            "evaluator_id": prov,
            "system_or_plan": "demo_cutover_plan",
            "failure_modes": fms,
            "evidence_checked": ["evidence_bundle.md"],
            "limitations": ["Offline demo scoring."],
            "wysiati": "Cross-region network egress throttling limits.",
        }

    return {
        "claude": MockProvider(name="claude", family="anthropic", handler=_handler),
        "codex": MockProvider(name="codex", family="openai", handler=_handler),
        "cursor": MockProvider(name="cursor", family="xai", handler=_handler),
    }


def run_demo(out_dir: Optional[Path | str] = None) -> Dict[str, Any]:
    """Runs the 5-second zero-subscription offline demo showcase (strict mock-only, fresh out_dir)."""
    t0 = time.monotonic()
    if out_dir is not None:
        cand = Path(out_dir).expanduser().resolve()
        if cand.is_dir() and any(cand.iterdir()):
            raise HarnessError(
                f"Demo --out-dir must be empty/fresh (existing files found in {cand}). "
                "Specify a clean directory so prior runs or gates cannot interfere with the offline demo."
            )
    demo_dir = make_run_dir("demo", run_dir=out_dir, slug="showcase")

    delphi_res = run_delphi(
        topic="Region A -> Region B PostgreSQL Cutover Architecture",
        questions=[
            "Should we use cold logical dump or logical replication for cutover?",
            "What non-negotiable data-safety gates must precede DNS switch?",
        ],
        evidence_text=_DEMO_PLAN,
        variant="modified",
        chair="agy",
        exclude_chairman_from_members=True,
        seed=42,
        run_dir=demo_dir / "delphi",
        providers_override=_build_demo_delphi_providers(),
        strict_mock_only=True,
    )

    pipe_res = premortem_to_fmea(
        plan_text=_DEMO_PLAN,
        out_dir=demo_dir / "premortem_fmea",
        horizon="6 months post-cutover",
        providers=["claude", "codex", "cursor"],
        severity_policy="max",
        providers_override=_build_demo_risk_providers(),
        strict_mock_only=True,
    )
    if pipe_res.get("status") != "completed" or not isinstance(pipe_res.get("stage2_fmea"), dict) or "rows" not in pipe_res["stage2_fmea"]:
        raise HarnessError(
            f"Demo Pre-mortem->FMEA pipeline did not complete Stage 2 cleanly (status={pipe_res.get('status')!r})."
        )

    elapsed = round(time.monotonic() - t0, 3)
    summary = {
        "dsuite_version": __version__,
        "mode": "offline_demo_zero_subscription",
        "elapsed_sec": elapsed,
        "out_dir": str(demo_dir),
        "delphi": {
            "topic": delphi_res["topic"],
            "blind_map": delphi_res["blind_map"],
            "decisions_count": len(delphi_res["verdict"]["decisions"]),
            "minority_opinions_preserved": len(delphi_res["verdict"]["minority_opinions"]),
            "consensus_summary": delphi_res["verdict"]["consensus_summary"],
            "report_html": delphi_res["artifacts"]["report_html"],
            "report_md": delphi_res["artifacts"]["consensus_report"],
        },
        "premortem_to_fmea": {
            "premortem_findings_count": pipe_res["premortem_findings_count"],
            "fmea_ap_counts": pipe_res["fmea_ap_counts"],
            "top_failure_modes": [
                {
                    "id": r["id"],
                    "failure_mode": r["failure_mode"],
                    "S": r["S"],
                    "O": r["O"],
                    "D": r["D"],
                    "rpn": r["rpn"],
                    "action_priority": r["action_priority"],
                }
                for r in pipe_res["stage2_fmea"]["rows"]
            ],
            "report_html": pipe_res["artifacts"]["report_html"],
            "report_md": pipe_res["artifacts"]["pipeline_report"],
        },
        "artifacts": {
            "demo_summary_json": str(demo_dir / "demo_summary.json"),
            "delphi_report_html": delphi_res["artifacts"]["report_html"],
            "fmea_report_html": pipe_res["artifacts"]["report_html"],
        },
    }
    atomic_write_json(demo_dir / "demo_summary.json", summary)
    return summary


def format_demo_summary(summary: Dict[str, Any]) -> str:
    """Renders a crisp terminal summary for `dsuite demo`."""
    ap = summary["premortem_to_fmea"]["fmea_ap_counts"]
    lines = [
        f"dialectic-delphi-suite v{summary['dsuite_version']} — Offline Demo Complete ({summary['elapsed_sec']}s, zero subscriptions)",
        "",
        "1. Multi-Family Blind Delphi (3 mocked seats + neutral 3rd-family Chair):",
        f"   - Consensus: {summary['delphi']['consensus_summary']}",
        f"   - Preserved Minority Opinions: {summary['delphi']['minority_opinions_preserved']}",
        f"   - Offline HTML Report: {summary['artifacts']['delphi_report_html']}",
        "",
        "2. Pre-mortem -> Official AIAG-VDA 2019 FMEA Pipeline:",
        f"   - Action Priority Counts: H={ap['H']} | M={ap['M']} | L={ap['L']}",
    ]
    for fm in summary["premortem_to_fmea"]["top_failure_modes"]:
        lines.append(
            f"     [{fm['action_priority']}] {fm['id']} (S={fm['S']}, O={fm['O']}, D={fm['D']}, RPN={fm['rpn']}): "
            f"{fm['failure_mode']}"
        )
    lines.extend([
        f"   - Offline HTML Report: {summary['artifacts']['fmea_report_html']}",
        f"   - Summary JSON:        {summary['artifacts']['demo_summary_json']}",
        "",
        "Next step: run `python -X utf8 -m dsuite doctor` to check your local CLI subscriptions.",
    ])
    return "\n".join(lines)


__all__ = ["run_demo", "format_demo_summary"]
