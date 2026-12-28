"""Decision-science methodology runners, router, and multi-stage pipelines."""

from __future__ import annotations

from dsuite.methods.da_loop import (
    build_persona_prompt,
    build_redteam_prompt,
    enforce_critical_quotas,
    finalize_da_loop,
    generate_anchor_lock,
    generate_initial_thesis,
    generate_synthesis,
    run_critique_gate,
    run_da_loop,
    run_parallel_adversarial_critique,
    run_triage_and_convergence_gate,
    write_final_report,
)
from dsuite.methods.delphi import DELPHI_VARIANTS, load_delphi_spec, run_delphi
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
from dsuite.methods.router import (
    CATALOG_PATH,
    get_method,
    list_methods,
    load_catalog,
    route_problem,
)

__all__ = [
    # Router & catalog
    "CATALOG_PATH",
    "load_catalog",
    "list_methods",
    "get_method",
    "route_problem",
    # Delphi
    "DELPHI_VARIANTS",
    "load_delphi_spec",
    "run_delphi",
    # Dialectic Goal Loop (DA)
    "enforce_critical_quotas",
    "build_redteam_prompt",
    "build_persona_prompt",
    "generate_anchor_lock",
    "generate_initial_thesis",
    "run_parallel_adversarial_critique",
    "run_triage_and_convergence_gate",
    "generate_synthesis",
    "write_final_report",
    "run_critique_gate",
    "finalize_da_loop",
    "run_da_loop",
    # Dialectical Inquiry (DI)
    "run_di",
    # Quantitative / Risk / Structuring / Learning
    "run_ahp",
    "run_idea",
    "run_ngt",
    "run_premortem",
    "run_fmea",
    "run_soda",
    "run_aar",
    # Pipelines
    "delphi_to_dialectic",
    "premortem_to_fmea",
]
