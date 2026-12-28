#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unified Command-Line Interface for `dialectic-delphi-suite` (`dsuite` v2.1.0).

Entry point for both `python -X utf8 -m dsuite ...` and the installed `dsuite` console script.
Subcommands:
- `demo [--out-dir <dir>]` (5-second zero-subscription offline showcase)
- `doctor [--live]`
- `route <query>`
- `catalog`
- `guide [topic]`
- `skills get <skill_name> [--reference <topic>]`
- `gate {list,show,approve,reject}`
- `delegate`
- `run {delphi,da-loop,di,ahp,idea,ngt,premortem,fmea,soda,aar}`
- `critique-gate`
- `finalize`
- `pipeline {delphi-to-dialectic,premortem-to-fmea}` (`premortem-fmea` alias supported)
- `aar {record,summary,rcf}`
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from dsuite import __version__
from dsuite.core.checkpoint import atomic_write_json, atomic_write_text
from dsuite.core.gates import (
    approve_gate,
    format_gate_list_text,
    format_gate_text,
    get_gate,
    list_gates,
    reject_gate,
)
from dsuite.core.guides import (
    GUIDE_TOPICS,
    SKILL_NAMES,
    get_guide,
    get_skill_guide,
    list_guide_topics,
)
from dsuite.core.isolation import HarnessError
from dsuite.core.ledger import compute_rcf_reference_class, read_aar_records
from dsuite.core.profiles import get_profile, get_seat_config
from dsuite.core.schemas import resolve_schema
from dsuite.methods.da_loop import finalize_da_loop, run_critique_gate, run_da_loop
from dsuite.methods.delphi import DELPHI_VARIANTS, load_delphi_spec, run_delphi
from dsuite.methods.demo import format_demo_summary, run_demo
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
from dsuite.methods.router import get_method, list_methods, load_catalog, route_problem
from dsuite.providers.base import ProviderRequest
from dsuite.providers.registry import get_provider, resolve_provider_name, run_doctor

PROFILE_CHOICES: Sequence[str] = ("fast", "standard", "long_context", "deep", "grok_native")


def _parse_csv_list(raw: Optional[str]) -> Optional[List[str]]:
    if not raw:
        return None
    items = [part.strip() for part in raw.split(",") if part.strip()]
    return items or None


def _load_json_spec(spec_path: Optional[str]) -> Dict[str, Any]:
    if not spec_path:
        return {}
    p = Path(spec_path).expanduser().resolve()
    if not p.is_file():
        raise HarnessError(f"Spec file not found: {p}")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HarnessError(f"Invalid JSON in spec file {p}: {exc}") from exc
    if not isinstance(data, dict):
        raise HarnessError(f"Spec file must contain a JSON object: {p}")
    return data


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2), flush=True)


# ============================================================================
# Subcommand Handlers
# ============================================================================

def _cmd_demo(args: argparse.Namespace) -> int:
    summary = run_demo(out_dir=args.out_dir)
    if args.json:
        _print_json(summary)
    else:
        print(format_demo_summary(summary), flush=True)
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    provs = _parse_csv_list(args.providers)
    report = run_doctor(live=bool(args.live), providers=provs, timeout_sec=int(args.timeout))
    _print_json(report)
    return 0 if report.get("all_ok", False) or not args.strict else 1


def _cmd_route(args: argparse.Namespace) -> int:
    query = " ".join(args.query).strip()
    if not query:
        raise HarnessError("route requires a non-empty problem description.")
    res = route_problem(
        query,
        irreversible=args.irreversible,
        cross_project=args.cross_project,
        security_boundary=args.security_boundary,
    )
    if args.json:
        _print_json(res)
        return 0

    t23 = res["two_of_three"]
    print(f"Query: {res['query']}")
    print(
        f"2-of-3 Gate: {t23['criteria_met']}/3 "
        f"(irreversible={t23['irreversible']}, cross_project={t23['cross_project']}, "
        f"security_boundary={t23['security_boundary']}) -> "
        f"{'HEAVY PANEL WARRANTED' if t23['heavy_panel_warranted'] else 'LIGHTWEIGHT / SINGLE-MODEL SUFFICIENT'}"
    )
    if res.get("overkill_warning"):
        print(f"WARNING: {res['overkill_warning']}")
    if res.get("recommended_methods"):
        print("Recommended Methods:")
        for m in res["recommended_methods"]:
            status_tag = m.get("implementation_status") or ("cli_runner" if m.get("cli_runnable") else "spec_only")
            print(
                f"  - {m['id']} ({m['name_en']} / {m['name_ko']}) "
                f"[{m['function']}, cost={m['cost_tier']}, status={status_tag}]: {m['reason']}"
            )
    else:
        print("Recommended Methods: None (handle directly without multi-model panel).")
    if res.get("recommended_pipeline"):
        print(f"Recommended Pipeline: dsuite pipeline {res['recommended_pipeline']}")
    if res.get("runnable_next_steps"):
        print("Runnable Next Steps:")
        for step in res["runnable_next_steps"]:
            print(f"  - {step}")
    return 0


def _cmd_catalog(args: argparse.Namespace) -> int:
    if args.method:
        try:
            rec = get_method(args.method)
        except KeyError as exc:
            raise HarnessError(str(exc)) from exc
        _print_json(rec)
        return 0

    methods = list_methods(
        function=args.function,
        phase=args.phase,
        cli_runnable=True if args.runnable_only else None,
    )
    if args.json:
        cat = load_catalog()
        _print_json({"count": len(methods), "functions": cat.get("functions", {}), "methods": methods})
        return 0

    print(f"dialectic-delphi-suite v{__version__} — Methodology Catalog ({len(methods)} method(s)):")
    for m in methods:
        impl = m.get("implementation_status") or ("cli_runner" if m.get("cli_runnable") else "spec_only")
        print(
            f"  [{m['function']:<10}] {m['id']:<18} ({impl:<14}, {m.get('phase', '')}, "
            f"cost={m.get('cost_tier', ''):<6}) — {m['name_en']} / {m['name_ko']}"
        )
    return 0


def _cmd_guide(args: argparse.Namespace) -> int:
    topic = args.topic
    try:
        text = get_guide(topic)
    except KeyError as exc:
        print(f"[DSUITE GUIDE ERROR] {exc.args[0]}", file=sys.stderr, flush=True)
        return 1

    if args.json:
        is_index = topic is None or topic.strip().lower() in ("", "list", "index", "topics")
        _print_json({
            "version": __version__,
            "topic": "list" if is_index else topic.strip().lower(),
            "topics": list_guide_topics() if is_index else None,
            "skills": list(SKILL_NAMES) if is_index else None,
            "content": text,
        })
    else:
        print(text, end="", flush=True)
    return 0


def _cmd_skills_get(args: argparse.Namespace) -> int:
    try:
        text = get_skill_guide(args.skill_name, reference=args.reference)
    except KeyError as exc:
        print(f"[DSUITE SKILLS ERROR] {exc.args[0]}", file=sys.stderr, flush=True)
        return 1

    if args.json:
        _print_json({
            "version": __version__,
            "skill": args.skill_name.strip().lower(),
            "reference": args.reference.strip().lower() if args.reference else None,
            "content": text,
        })
    else:
        print(text, end="", flush=True)
    return 0


def _cmd_gate_list(args: argparse.Namespace) -> int:
    gates = list_gates(args.run_dir)
    if args.json:
        _print_json({"run_dir": str(Path(args.run_dir).expanduser().resolve()), "gates": gates})
    else:
        print(format_gate_list_text(gates, args.run_dir), flush=True)
    return 0


def _cmd_gate_show(args: argparse.Namespace) -> int:
    gate = get_gate(args.run_dir, args.gate_id)
    if args.json:
        _print_json(gate)
    else:
        print(format_gate_text(gate), flush=True)
    return 0


def _cmd_gate_approve(args: argparse.Namespace) -> int:
    overrides: Optional[Dict[str, Any]] = None
    if args.overrides:
        try:
            parsed = json.loads(args.overrides)
            if not isinstance(parsed, dict):
                raise HarnessError("--overrides must be a JSON object.")
            overrides = parsed
        except json.JSONDecodeError as exc:
            raise HarnessError(f"Invalid --overrides JSON: {exc}") from exc
    gate = approve_gate(
        args.run_dir,
        args.gate_id,
        note=args.note,
        decided_by=args.by,
        overrides=overrides,
    )
    if args.json:
        _print_json(gate)
    else:
        print(format_gate_text(gate), flush=True)
    return 0


def _cmd_gate_reject(args: argparse.Namespace) -> int:
    gate = reject_gate(
        args.run_dir,
        args.gate_id,
        note=args.note,
        decided_by=args.by,
    )
    if args.json:
        _print_json(gate)
    else:
        print(format_gate_text(gate), flush=True)
    return 0


def _cmd_delegate(args: argparse.Namespace) -> int:
    prompt = args.prompt
    if args.prompt_file:
        pf = Path(args.prompt_file).expanduser().resolve()
        if not pf.is_file():
            raise HarnessError(f"Prompt file not found: {pf}")
        prompt = pf.read_text(encoding="utf-8")
    if not prompt or not prompt.strip():
        raise HarnessError("delegate requires --prompt or --prompt-file.")

    eff_profile = args.profile or "standard"
    eff_provider = resolve_provider_name(args.provider, profile=eff_profile)
    adapter = get_provider(eff_provider)
    prof = get_profile(eff_profile)
    default_model = adapter.default_model
    default_effort = None
    default_verbosity = None
    if adapter.capabilities.tier not in ("mock", "local") and not args.model:
        seat = get_seat_config(eff_provider, profile=eff_profile)
        default_model = seat.model
        default_effort = seat.effort
        default_verbosity = seat.verbosity

    schema_dict = resolve_schema(args.schema) if args.schema else None
    req = ProviderRequest(
        prompt=prompt,
        system_prompt=args.system_prompt or "",
        model=args.model or default_model,
        effort=args.effort or default_effort,
        verbosity=args.verbosity or default_verbosity,
        schema=schema_dict,
        timeout_sec=int(args.timeout or prof.timeout_sec),
        read_paths=tuple(args.read_path or ()),
        allow_no_zdr=bool(args.allow_no_zdr),
        allow_failover=False,
        redact_secrets=bool(args.redact),
    )
    resp = adapter.invoke(req)

    if args.out:
        out_path = Path(args.out).expanduser().resolve()
        if resp.structured is not None:
            atomic_write_json(out_path, resp.structured)
        else:
            atomic_write_text(out_path, resp.text)

    if args.json:
        _print_json(resp.to_dict())
    else:
        print(resp.text, flush=True)
    return 0


def _cmd_run_delphi(args: argparse.Namespace) -> int:
    spec = load_delphi_spec(args.spec) if args.spec else None
    res = run_delphi(
        topic=args.topic,
        spec=spec,
        questions=args.question if args.question else None,
        evidence_sources=args.evidence or (),
        variant=args.variant,
        chair=args.chair,
        dual_chair=args.dual_chair,
        exclude_chairman_from_members=(False if args.include_chair_in_panel else None),
        cross_exam=(True if args.cross_exam else None),
        profile=args.profile,
        run_dir=args.run_dir,
        resume_dir=args.resume,
        seed=args.seed,
        redact_secrets=bool(args.redact),
        allow_no_zdr=bool(args.allow_no_zdr),
    )
    _print_json(res)
    return 0


def _cmd_run_da_loop(args: argparse.Namespace) -> int:
    if args.finalize:
        res = finalize_da_loop(args.finalize)
        _print_json(res)
        return 0
    if not args.goal:
        raise HarnessError("run da-loop requires --goal (or --finalize <run_dir>).")
    res = run_da_loop(
        goal=args.goal,
        persona=args.persona,
        max_loops=int(args.max_loops),
        architect_engine=args.architect_engine,
        codex_model=args.codex_model,
        claude_model=args.claude_model,
        profile=args.profile or "standard",
        run_dir=args.run_dir,
        redact_secrets=bool(args.redact),
        allow_no_zdr=bool(args.allow_no_zdr),
    )
    _print_json(res)
    return 0


def _cmd_run_di(args: argparse.Namespace) -> int:
    spec = _load_json_spec(args.spec)
    premise_a = args.premise_a or spec.get("premise_a")
    premise_b = args.premise_b or spec.get("premise_b")
    if not premise_a or not premise_b:
        raise HarnessError("run di requires --premise-a and --premise-b (or --spec).")
    ev_sources = list(args.evidence or spec.get("evidence_sources", []))
    res = run_di(
        premise_a=str(premise_a),
        premise_b=str(premise_b),
        topic=args.topic or spec.get("topic"),
        evidence_sources=ev_sources,
        evidence_text=spec.get("evidence_text"),
        family_a=args.family_a or spec.get("family_a", "claude"),
        family_b=args.family_b or spec.get("family_b", "codex"),
        chair=args.chair or spec.get("chair", "agy"),
        profile=args.profile or spec.get("profile", "standard"),
        run_dir=args.run_dir,
        redact_secrets=bool(args.redact),
        allow_no_zdr=bool(args.allow_no_zdr),
    )
    _print_json(res)
    return 0


def _cmd_run_ahp(args: argparse.Namespace) -> int:
    spec = _load_json_spec(args.spec)
    goal = args.goal or spec.get("goal")
    criteria = _parse_csv_list(args.criteria) or spec.get("criteria")
    options = _parse_csv_list(args.options) or spec.get("options")
    if not goal or not criteria:
        raise HarnessError("run ahp requires --goal and --criteria (or --spec).")
    res = run_ahp(
        goal=str(goal),
        criteria=criteria,
        options=options,
        evidence_sources=args.evidence or spec.get("evidence_sources", ()),
        evidence_text=spec.get("evidence_text"),
        providers=_parse_csv_list(args.providers) or spec.get("providers"),
        max_revisions=int(args.max_revisions if args.max_revisions is not None else spec.get("max_revisions", 2)),
        profile=args.profile or spec.get("profile", "standard"),
        run_dir=args.run_dir,
        redact_secrets=bool(args.redact),
        allow_no_zdr=bool(args.allow_no_zdr),
    )
    _print_json(res)
    return 0


def _cmd_run_idea(args: argparse.Namespace) -> int:
    spec = _load_json_spec(args.spec)
    question = args.question or spec.get("question")
    if not question:
        raise HarnessError("run idea requires --question (or --spec).")
    res = run_idea(
        question=str(question),
        unit=str(args.unit or spec.get("unit", "units")),
        target_ci_pct=float(args.target_ci if args.target_ci is not None else spec.get("target_ci_pct", 80.0)),
        min_clamp=args.min_clamp if args.min_clamp is not None else spec.get("min_clamp"),
        max_clamp=args.max_clamp if args.max_clamp is not None else spec.get("max_clamp"),
        evidence_sources=args.evidence or spec.get("evidence_sources", ()),
        evidence_text=spec.get("evidence_text"),
        providers=_parse_csv_list(args.providers) or spec.get("providers"),
        seed=args.seed if args.seed is not None else spec.get("seed"),
        profile=args.profile or spec.get("profile", "standard"),
        run_dir=args.run_dir,
        redact_secrets=bool(args.redact),
        allow_no_zdr=bool(args.allow_no_zdr),
    )
    _print_json(res)
    return 0


def _cmd_run_ngt(args: argparse.Namespace) -> int:
    spec = _load_json_spec(args.spec)
    topic = args.topic or spec.get("topic")
    if not topic:
        raise HarnessError("run ngt requires --topic (or --spec).")
    res = run_ngt(
        topic=str(topic),
        evidence_sources=args.evidence or spec.get("evidence_sources", ()),
        evidence_text=spec.get("evidence_text"),
        providers=_parse_csv_list(args.providers) or spec.get("providers"),
        seed=args.seed if args.seed is not None else spec.get("seed"),
        profile=args.profile or spec.get("profile", "standard"),
        run_dir=args.run_dir,
        redact_secrets=bool(args.redact),
        allow_no_zdr=bool(args.allow_no_zdr),
    )
    _print_json(res)
    return 0


def _cmd_run_premortem(args: argparse.Namespace) -> int:
    spec = _load_json_spec(args.spec)
    target = args.target or spec.get("target_path") or spec.get("target")
    plan = args.plan or spec.get("plan_text")
    res = run_premortem(
        target_path=target,
        plan_text=plan,
        horizon=str(args.horizon or spec.get("horizon", "1 year later")),
        providers=_parse_csv_list(args.providers) or spec.get("providers"),
        history_dir=args.history_dir or spec.get("history_dir"),
        profile=args.profile or spec.get("profile", "standard"),
        run_dir=args.run_dir,
        redact_secrets=bool(args.redact),
        allow_no_zdr=bool(args.allow_no_zdr),
    )
    _print_json(res)
    return 0


def _cmd_run_fmea(args: argparse.Namespace) -> int:
    spec = _load_json_spec(args.spec)
    res = run_fmea(
        target_path=args.target or spec.get("target_path") or spec.get("target"),
        plan_text=args.plan or spec.get("plan_text"),
        seed_failure_modes=spec.get("seed_failure_modes"),
        premortem_run_dir=args.premortem_run or spec.get("premortem_run_dir"),
        severity_policy=str(args.severity_policy or spec.get("severity_policy", "max")),
        providers=_parse_csv_list(args.providers) or spec.get("providers"),
        profile=args.profile or spec.get("profile", "standard"),
        run_dir=args.run_dir,
        redact_secrets=bool(args.redact),
        allow_no_zdr=bool(args.allow_no_zdr),
    )
    _print_json(res)
    return 0


def _cmd_run_soda(args: argparse.Namespace) -> int:
    spec = _load_json_spec(args.spec)
    problem = args.problem or spec.get("problem")
    if not problem:
        raise HarnessError("run soda requires --problem (or --spec).")
    res = run_soda(
        problem=str(problem),
        evidence_sources=args.evidence or spec.get("evidence_sources", ()),
        evidence_text=spec.get("evidence_text"),
        providers=_parse_csv_list(args.providers) or spec.get("providers"),
        profile=args.profile or spec.get("profile", "standard"),
        run_dir=args.run_dir,
        redact_secrets=bool(args.redact),
        allow_no_zdr=bool(args.allow_no_zdr),
    )
    _print_json(res)
    return 0


def _cmd_run_aar(args: argparse.Namespace) -> int:
    spec = _load_json_spec(args.spec) if getattr(args, "spec", None) else {}
    # Precedence: explicit CLI --provider > spec["provider"] > default "agy"
    chosen_provider = args.provider if args.provider is not None else spec.get("provider", "agy")
    res = run_aar(
        target_run_dir=args.run_dir or spec.get("target_run_dir"),
        topic=args.topic or spec.get("topic"),
        actual_notes=args.notes or spec.get("actual_notes"),
        planned_duration_hours=args.planned if args.planned is not None else spec.get("planned_duration_hours"),
        actual_duration_hours=args.actual if args.actual is not None else spec.get("actual_duration_hours"),
        domain=args.domain or spec.get("domain"),
        task_type=args.task_type or spec.get("task_type"),
        provider=str(chosen_provider),
        manual_record=spec.get("manual_record"),
        ledger_path=args.ledger_path or spec.get("ledger_path"),
        out_dir=args.out_dir,
        profile=args.profile or spec.get("profile", "standard"),
        redact_secrets=bool(getattr(args, "redact", False)),
        allow_no_zdr=bool(getattr(args, "allow_no_zdr", False)),
    )
    _print_json(res)
    return 0


def _cmd_critique_gate(args: argparse.Namespace) -> int:
    res = run_critique_gate(
        run_dir=args.run_dir,
        iteration=int(args.iter),
        codex_model=args.codex_model,
        claude_model=args.claude_model,
        profile=args.profile or "standard",
        redact_secrets=bool(args.redact),
        allow_no_zdr=bool(args.allow_no_zdr),
    )
    _print_json(res)
    return 0


def _cmd_finalize(args: argparse.Namespace) -> int:
    res = finalize_da_loop(args.run_dir)
    _print_json(res)
    return 0


def _cmd_pipeline_delphi_to_dialectic(args: argparse.Namespace) -> int:
    res = delphi_to_dialectic(
        delphi_run_dir=args.delphi_run,
        out_dir=args.out_dir,
        goal_override=args.goal,
        persona_override=args.persona,
        gate=bool(args.gate),
        resume=bool(args.resume),
    )
    _print_json(res)
    return 3 if res.get("status") == "gate_rejected" else 0


def _cmd_pipeline_premortem_to_fmea(args: argparse.Namespace) -> int:
    res = premortem_to_fmea(
        target_path=args.target,
        out_dir=args.out_dir,
        plan_text=args.plan,
        horizon=args.horizon,
        providers=_parse_csv_list(args.providers),
        severity_policy=args.severity_policy,
        history_dir=args.history_dir,
        profile=args.profile,
        redact_secrets=bool(args.redact),
        allow_no_zdr=bool(args.allow_no_zdr),
        gate=bool(args.gate),
        resume=bool(args.resume),
    )
    _print_json(res)
    return 3 if res.get("status") == "gate_rejected" else 0


def _cmd_aar_summary(args: argparse.Namespace) -> int:
    records = read_aar_records(
        ledger_path=args.ledger_path,
        domain=args.domain,
        task_type=args.task_type,
    )
    rcf = compute_rcf_reference_class(records, planned_estimate=args.planned)
    _print_json({"count": len(records), "rcf_reference_class": rcf, "recent": records[-5:]})
    return 0


# ============================================================================
# Argument Parser Construction
# ============================================================================

def _add_common_exec_flags(p: argparse.ArgumentParser, *, default_profile: Optional[str] = None) -> None:
    p.add_argument("--profile", default=default_profile, choices=list(PROFILE_CHOICES))
    p.add_argument("--run-dir", default=None, help="Explicit output run directory")
    p.add_argument("--redact", action="store_true", help="Explicitly redact detected secrets instead of fail-closed")
    p.add_argument("--allow-no-zdr", action="store_true", help="Explicit opt-in for non-ZDR models")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dsuite",
        description=f"dialectic-delphi-suite v{__version__} — Deterministic Multi-Model Decision Science Suite",
    )
    parser.add_argument("--version", action="version", version=f"dsuite {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    # 0. demo (5-second offline showcase)
    p_demo = sub.add_parser("demo", help="Run a 5-second zero-subscription offline Delphi + Pre-mortem->FMEA showcase")
    p_demo.add_argument("--out-dir", default=None, help="Optional output directory for demo artifacts")
    p_demo.add_argument("--json", action="store_true", help="Output raw JSON summary")
    p_demo.set_defaults(func=_cmd_demo)

    # 1. doctor
    p_doc = sub.add_parser("doctor", help="Check CLI discovery, isolation readiness, and optional live smoke probes")
    p_doc.add_argument("--live", action="store_true", help="Run live read-only smoke probes across frontier CLIs")
    p_doc.add_argument("--providers", default=None, help="Comma-separated subset of providers to check")
    p_doc.add_argument("--timeout", type=int, default=90, help="Live probe timeout seconds (default: 90)")
    p_doc.add_argument("--strict", action="store_true", help="Return non-zero exit code if all_ok is False")
    p_doc.set_defaults(func=_cmd_doctor)

    # 2. route
    p_route = sub.add_parser("route", help="Recommend lowest-sufficient 1-2 methodologies (with 2-of-3 overkill check)")
    p_route.add_argument("query", nargs="+", help="Decision or problem statement")
    p_route.add_argument("--irreversible", action="store_true", default=None)
    p_route.add_argument("--cross-project", action="store_true", default=None)
    p_route.add_argument("--security-boundary", action="store_true", default=None)
    p_route.add_argument("--json", action="store_true", help="Output raw JSON")
    p_route.set_defaults(func=_cmd_route)

    # 3. catalog
    p_cat = sub.add_parser("catalog", help="Browse the 15-methodology progressive-disclosure catalog")
    p_cat.add_argument("--function", choices=["extract", "structure", "deliberate", "challenge", "learn"], default=None)
    p_cat.add_argument("--phase", default=None)
    p_cat.add_argument("--runnable-only", action="store_true")
    p_cat.add_argument("--method", default=None, help="Inspect full record for a single method ID")
    p_cat.add_argument("--json", action="store_true")
    p_cat.set_defaults(func=_cmd_catalog)

    # 4. guide (version-matched progressive guides)
    p_guide = sub.add_parser(
        "guide",
        help=f"Show version-matched operational guides (topics: {', '.join(GUIDE_TOPICS)})",
    )
    p_guide.add_argument("topic", nargs="?", default=None, help="Guide topic name or 'list'")
    p_guide.add_argument("--json", action="store_true", help="Wrap guide output in JSON")
    p_guide.set_defaults(func=_cmd_guide)

    # 5. skills get <skill_name> [--reference <topic>]
    p_skills = sub.add_parser("skills", help="Retrieve version-matched operational workflows for thin SKILL.md stubs")
    skills_sub = p_skills.add_subparsers(dest="skills_cmd", required=True)
    ps_get = skills_sub.add_parser("get", help="Print version-matched guide for an official skill")
    ps_get.add_argument("skill_name", help=f"Skill name ({', '.join(SKILL_NAMES)})")
    ps_get.add_argument("--reference", "-r", default=None, help="Optional deep reference guide topic")
    ps_get.add_argument("--json", action="store_true", help="Wrap output in JSON")
    ps_get.set_defaults(func=_cmd_skills_get)

    # 6. gate {list,show,approve,reject}
    p_gate = sub.add_parser("gate", help="Inspect, approve, or reject explicit pipeline Decision Gates")
    gate_sub = p_gate.add_subparsers(dest="gate_cmd", required=True)

    pg_list = gate_sub.add_parser("list", help="List all decision gates in a run directory")
    pg_list.add_argument("run_dir", help="Pipeline run directory")
    pg_list.add_argument("--json", action="store_true")
    pg_list.set_defaults(func=_cmd_gate_list)

    pg_show = gate_sub.add_parser("show", help="Show details, metrics, and artifacts for a decision gate")
    pg_show.add_argument("run_dir", help="Pipeline run directory")
    pg_show.add_argument("gate_id", help="Gate identifier (e.g. stage1_to_stage2)")
    pg_show.add_argument("--json", action="store_true")
    pg_show.set_defaults(func=_cmd_gate_show)

    pg_app = gate_sub.add_parser("approve", help="Approve a pending decision gate to unlock Stage 2 on --resume")
    pg_app.add_argument("run_dir", help="Pipeline run directory")
    pg_app.add_argument("gate_id", help="Gate identifier (e.g. stage1_to_stage2)")
    pg_app.add_argument("--note", default=None, help="Approval rationale or Stage 2 guidance")
    pg_app.add_argument("--by", default=None, help="Approver identity (defaults to OS username)")
    pg_app.add_argument("--overrides", default=None, help="Optional JSON object of Stage 2 overrides")
    pg_app.add_argument("--json", action="store_true")
    pg_app.set_defaults(func=_cmd_gate_approve)

    pg_rej = gate_sub.add_parser("reject", help="Reject a decision gate so Stage 2 does not execute")
    pg_rej.add_argument("run_dir", help="Pipeline run directory")
    pg_rej.add_argument("gate_id", help="Gate identifier (e.g. stage1_to_stage2)")
    pg_rej.add_argument("--note", default=None, help="Rejection rationale")
    pg_rej.add_argument("--by", default=None, help="Reviewer identity (defaults to OS username)")
    pg_rej.add_argument("--json", action="store_true")
    pg_rej.set_defaults(func=_cmd_gate_reject)

    # 7. delegate
    p_del = sub.add_parser("delegate", help="Clean-room single-seat delegation to any registered provider")
    p_del.add_argument("--provider", default="claude", help="Provider name or alias (claude|codex|agy|cursor|grok|xai|ollama|mock)")
    p_del.add_argument("--profile", default=None, choices=list(PROFILE_CHOICES))
    p_del.add_argument("--model", default=None)
    p_del.add_argument("--effort", default=None)
    p_del.add_argument("--verbosity", default=None)
    p_del.add_argument("--prompt", default=None)
    p_del.add_argument("--prompt-file", default=None)
    p_del.add_argument("--system-prompt", default="")
    p_del.add_argument("--schema", default=None, help="JSON Schema filename or path")
    p_del.add_argument("--read-path", action="append", default=[], help="Read-only directory access (repeatable)")
    p_del.add_argument("--out", default=None, help="Save response to file")
    p_del.add_argument("--timeout", type=int, default=None)
    p_del.add_argument("--redact", action="store_true")
    p_del.add_argument("--allow-no-zdr", action="store_true")
    p_del.add_argument("--json", action="store_true")
    p_del.set_defaults(func=_cmd_delegate)

    # 8. run <method>
    p_run = sub.add_parser("run", help="Execute a decision-science methodology runner")
    run_sub = p_run.add_subparsers(dest="method", required=True)

    # 8a. run delphi (defaults None so --resume preserves original variant & profile!)
    r_delphi = run_sub.add_parser("delphi", help="Multi-family blind Delphi panel")
    r_delphi.add_argument("--spec", default=None, help="Path to panel_spec.json")
    r_delphi.add_argument("--topic", default=None)
    r_delphi.add_argument("--question", action="append", default=[])
    r_delphi.add_argument("--evidence", action="append", default=[], help="Evidence file path (repeatable)")
    r_delphi.add_argument("--variant", default=None, choices=list(DELPHI_VARIANTS))
    r_delphi.add_argument("--chair", default=None, help="Neutral chair provider (default: agy)")
    r_delphi.add_argument("--dual-chair", default=None, help="Optional second independent chair")
    r_delphi.add_argument("--include-chair-in-panel", action="store_true", help="Disable exclude_chairman_from_members")
    r_delphi.add_argument("--cross-exam", action="store_true", help="Enable Round 1.5 blind cross-examination")
    r_delphi.add_argument("--resume", default=None, help="Resume an interrupted run_dir skipping completed experts")
    r_delphi.add_argument("--seed", type=int, default=None)
    _add_common_exec_flags(r_delphi, default_profile=None)
    r_delphi.set_defaults(func=_cmd_run_delphi)

    # 8b. run da-loop (default architect_engine="agy" for 3-family orthogonality!)
    r_da = run_sub.add_parser("da-loop", help="Upgraded Dialectic Goal Loop (auto mode or --finalize)")
    r_da.add_argument("--goal", "-g", default=None)
    r_da.add_argument("--persona", "-p", default=None)
    r_da.add_argument("--max-loops", "-m", type=int, default=3)
    r_da.add_argument("--architect-engine", default="agy", choices=["agy", "claude", "codex", "cursor", "grok", "mock"])
    r_da.add_argument("--codex-model", default=None)
    r_da.add_argument("--claude-model", default=None)
    r_da.add_argument("--finalize", default=None, help="Finalize an existing run_dir instead of starting auto loop")
    _add_common_exec_flags(r_da)
    r_da.set_defaults(func=_cmd_run_da_loop)

    # 8c. run di
    r_di = run_sub.add_parser("di", help="True Dialectical Inquiry (strict 3-family Strategy A vs B -> Chair)")
    r_di.add_argument("--spec", default=None)
    r_di.add_argument("--topic", default=None)
    r_di.add_argument("--premise-a", default=None)
    r_di.add_argument("--premise-b", default=None)
    r_di.add_argument("--evidence", action="append", default=[])
    r_di.add_argument("--family-a", default=None)
    r_di.add_argument("--family-b", default=None)
    r_di.add_argument("--chair", default=None)
    _add_common_exec_flags(r_di)
    r_di.set_defaults(func=_cmd_run_di)

    # 8d. run ahp
    r_ahp = run_sub.add_parser("ahp", help="Saaty AHP with swap debiasing & CR<=0.10 auto-revision")
    r_ahp.add_argument("--spec", default=None)
    r_ahp.add_argument("--goal", default=None)
    r_ahp.add_argument("--criteria", default=None, help="Comma-separated criteria names")
    r_ahp.add_argument("--options", default=None, help="Optional comma-separated options")
    r_ahp.add_argument("--evidence", action="append", default=[])
    r_ahp.add_argument("--providers", default=None)
    r_ahp.add_argument("--max-revisions", type=int, default=None)
    _add_common_exec_flags(r_ahp)
    r_ahp.set_defaults(func=_cmd_run_ahp)

    # 8e. run idea
    r_idea = run_sub.add_parser("idea", help="Hemming IDEA 4-point quantitative forecasting")
    r_idea.add_argument("--spec", default=None)
    r_idea.add_argument("--question", default=None)
    r_idea.add_argument("--unit", default=None)
    r_idea.add_argument("--target-ci", type=float, default=None)
    r_idea.add_argument("--min-clamp", type=float, default=None)
    r_idea.add_argument("--max-clamp", type=float, default=None)
    r_idea.add_argument("--evidence", action="append", default=[])
    r_idea.add_argument("--providers", default=None)
    r_idea.add_argument("--seed", type=int, default=None)
    _add_common_exec_flags(r_idea)
    r_idea.set_defaults(func=_cmd_run_idea)

    # 8f. run ngt
    r_ngt = run_sub.add_parser("ngt", help="Nominal Group Technique (silent ideation -> shuffled ballots -> Borda/W)")
    r_ngt.add_argument("--spec", default=None)
    r_ngt.add_argument("--topic", default=None)
    r_ngt.add_argument("--evidence", action="append", default=[])
    r_ngt.add_argument("--providers", default=None)
    r_ngt.add_argument("--seed", type=int, default=None)
    _add_common_exec_flags(r_ngt)
    r_ngt.set_defaults(func=_cmd_run_ngt)

    # 8g. run premortem
    r_pm = run_sub.add_parser("premortem", help="Klein Pre-mortem failure obituaries + history/ diff")
    r_pm.add_argument("--spec", default=None)
    r_pm.add_argument("--target", default=None, help="Path to draft plan/design file")
    r_pm.add_argument("--plan", default=None, help="Inline plan text")
    r_pm.add_argument("--horizon", default=None)
    r_pm.add_argument("--providers", default=None)
    r_pm.add_argument("--history-dir", default=None)
    _add_common_exec_flags(r_pm)
    r_pm.set_defaults(func=_cmd_run_premortem)

    # 8h. run fmea
    r_fmea = run_sub.add_parser("fmea", help="Official AIAG-VDA 2019 FMEA Action Priority (H/M/L)")
    r_fmea.add_argument("--spec", default=None)
    r_fmea.add_argument("--target", default=None)
    r_fmea.add_argument("--plan", default=None)
    r_fmea.add_argument("--premortem-run", default=None)
    r_fmea.add_argument("--severity-policy", choices=["max", "upper_quartile"], default=None)
    r_fmea.add_argument("--providers", default=None)
    _add_common_exec_flags(r_fmea)
    r_fmea.set_defaults(func=_cmd_run_fmea)

    # 8i. run soda
    r_soda = run_sub.add_parser("soda", help="SODA causal map extraction + graph analysis + Mermaid")
    r_soda.add_argument("--spec", default=None)
    r_soda.add_argument("--problem", default=None)
    r_soda.add_argument("--evidence", action="append", default=[])
    r_soda.add_argument("--providers", default=None)
    _add_common_exec_flags(r_soda)
    r_soda.set_defaults(func=_cmd_run_soda)

    # 8j. run aar (--provider default None so spec["provider"] is preserved!)
    r_aar = run_sub.add_parser("aar", help="4-question After Action Review -> aar_ledger.jsonl")
    r_aar.add_argument("--spec", default=None)
    r_aar.add_argument("--run-dir", default=None, help="Completed run directory to review")
    r_aar.add_argument("--out-dir", default=None, help="Output directory for AAR report")
    r_aar.add_argument("--topic", default=None)
    r_aar.add_argument("--notes", default=None)
    r_aar.add_argument("--planned", type=float, default=None, help="Planned duration hours")
    r_aar.add_argument("--actual", type=float, default=None, help="Actual duration hours")
    r_aar.add_argument("--domain", default=None)
    r_aar.add_argument("--task-type", default=None)
    r_aar.add_argument("--provider", default=None)
    r_aar.add_argument("--ledger-path", default=None)
    r_aar.add_argument("--profile", default=None, choices=list(PROFILE_CHOICES))
    r_aar.add_argument("--redact", action="store_true")
    r_aar.add_argument("--allow-no-zdr", action="store_true")
    r_aar.set_defaults(func=_cmd_run_aar)

    # 9. critique-gate
    p_cg = sub.add_parser("critique-gate", help="Run parallel Codex RedTeam + Claude Persona + Triage Gate")
    p_cg.add_argument("--run-dir", required=True)
    p_cg.add_argument("--iter", type=int, required=True)
    p_cg.add_argument("--codex-model", default=None)
    p_cg.add_argument("--claude-model", default=None)
    p_cg.add_argument("--profile", default=None, choices=list(PROFILE_CHOICES))
    p_cg.add_argument("--redact", action="store_true")
    p_cg.add_argument("--allow-no-zdr", action="store_true")
    p_cg.set_defaults(func=_cmd_critique_gate)

    # 10. finalize
    p_fin = sub.add_parser("finalize", help="Promote SHA-256-verified High-Water Mark draft & generate report.html")
    p_fin.add_argument("--run-dir", required=True)
    p_fin.set_defaults(func=_cmd_finalize)

    # 11. pipeline
    p_pipe = sub.add_parser("pipeline", help="Run multi-stage decision pipelines (with optional --gate / --resume)")
    pipe_sub = p_pipe.add_subparsers(dest="pipeline_name", required=True)

    pp_d2d = pipe_sub.add_parser("delphi-to-dialectic", help="Convert Delphi consensus_verdict.json -> 00_anchor_lock.json")
    pp_d2d.add_argument("--delphi-run", default=None, help="Completed Delphi run directory (optional when --resume)")
    pp_d2d.add_argument("--out-dir", default=None)
    pp_d2d.add_argument("--goal", default=None)
    pp_d2d.add_argument("--persona", default=None)
    pp_d2d.add_argument("--gate", action="store_true", help="Pause at stage1_to_stage2 decision gate before Stage 2")
    pp_d2d.add_argument("--resume", action="store_true", help="Resume a gated pipeline after approval (reuses Stage 1)")
    pp_d2d.set_defaults(func=_cmd_pipeline_delphi_to_dialectic)

    pp_p2f = pipe_sub.add_parser(
        "premortem-to-fmea",
        aliases=["premortem-fmea"],
        help="Chain Pre-mortem obituaries -> Official AIAG-VDA 2019 FMEA Action Priority",
    )
    pp_p2f.add_argument("--target", default=None)
    pp_p2f.add_argument("--plan", default=None)
    pp_p2f.add_argument("--out-dir", default=None)
    pp_p2f.add_argument("--horizon", default="1 year later")
    pp_p2f.add_argument("--providers", default=None)
    pp_p2f.add_argument("--severity-policy", choices=["max", "upper_quartile"], default=None)
    pp_p2f.add_argument("--history-dir", default=None)
    pp_p2f.add_argument("--profile", default=None, choices=list(PROFILE_CHOICES))
    pp_p2f.add_argument("--redact", action="store_true")
    pp_p2f.add_argument("--allow-no-zdr", action="store_true")
    pp_p2f.add_argument("--gate", action="store_true", help="Pause at stage1_to_stage2 decision gate before FMEA")
    pp_p2f.add_argument("--resume", action="store_true", help="Resume a gated pipeline after approval (reuses Stage 1)")
    pp_p2f.set_defaults(func=_cmd_pipeline_premortem_to_fmea)

    # 12. aar
    p_aar = sub.add_parser("aar", help="After Action Review ledger recording & RCF baseline lookup")
    aar_sub = p_aar.add_subparsers(dest="aar_cmd", required=True)

    pa_rec = aar_sub.add_parser("record", help="Record an After Action Review into aar_ledger.jsonl")
    pa_rec.add_argument("--spec", default=None)
    pa_rec.add_argument("--run-dir", default=None)
    pa_rec.add_argument("--out-dir", default=None)
    pa_rec.add_argument("--topic", default=None)
    pa_rec.add_argument("--notes", default=None)
    pa_rec.add_argument("--planned", type=float, default=None)
    pa_rec.add_argument("--actual", type=float, default=None)
    pa_rec.add_argument("--domain", default=None)
    pa_rec.add_argument("--task-type", default=None)
    pa_rec.add_argument("--provider", default=None)
    pa_rec.add_argument("--ledger-path", default=None)
    pa_rec.add_argument("--profile", default=None, choices=list(PROFILE_CHOICES))
    pa_rec.add_argument("--redact", action="store_true")
    pa_rec.add_argument("--allow-no-zdr", action="store_true")
    pa_rec.set_defaults(func=_cmd_run_aar)

    for sub_name in ("summary", "rcf"):
        pa_sum = aar_sub.add_parser(sub_name, help="Summarize aar_ledger.jsonl and compute RCF P50/P80 uplift")
        pa_sum.add_argument("--ledger-path", default=None)
        pa_sum.add_argument("--domain", default=None)
        pa_sum.add_argument("--task-type", default=None)
        pa_sum.add_argument("--planned", type=float, default=None, help="Apply RCF uplift to this planned estimate")
        pa_sum.set_defaults(func=_cmd_aar_summary)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        return int(args.func(args))
    except (HarnessError, json.JSONDecodeError, KeyError, ValueError) as exc:
        print(f"[DSUITE ERROR] {exc}", file=sys.stderr, flush=True)
        return 2
    except KeyboardInterrupt:
        print("[ABORTED] Interrupted by user.", file=sys.stderr, flush=True)
        return 130


if __name__ == "__main__":
    sys.exit(main())
