#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Multi-Stage Decision Science Pipelines (v2.1.0 hardened with CLI-enforced Decision Gates).

Hardened guarantees:
1. ZERO gate bypass: if ANY gate exists in `<out_dir>/gates/` OR `run_state.json` has
   `gate_required=True`, gate enforcement ALWAYS runs even if caller omits `--gate` and `--resume`.
   If `gate_required=True` and the gate file is missing, fails loudly with `HarnessError`.
2. Binds `approved` status to `pipeline`, `run_id`, and `stage1_artifact_sha256` (detects
   post-approval tampering of Stage 1 artifacts or evidence bundles).
3. Sets `gate_approved` ONLY when status is strictly `"approved"`.
4. Persists `target_type: "inline" | "file"`, saved `evidence_bundle.md`, `evidence_sha256`,
   `profile`, and `severity_policy` so `--resume` never misreads an inline string as a local file
   and preserves original Stage 1 settings.
5. Forwards `gate["note"]` into Stage 2 prompt/context so operator approval notes take effect.
6. Validates Delphi `consensus_verdict.json` against built-in `delphi_verdict_schema.json`
   before `delphi-to-dialectic` Stage 1 executes.
7. Idempotent Stage 2 resume: if Stage 2 already completed for the same run, `--resume` returns
   saved results cleanly without duplicating work.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from dsuite.core.checkpoint import (
    atomic_write_json,
    atomic_write_text,
    hash_canonical_json,
    make_run_dir,
)
from dsuite.core.evidence import hash_text
from dsuite.core.gates import (
    DEFAULT_STAGE_GATE_ID,
    assert_gate_binding,
    create_gate,
    has_gate_enforcement,
    load_gate,
    load_run_state_strict,
    run_dir_lock,
    update_run_state_status,
    validate_gate_overrides,
    write_gate_summary_md,
)
from dsuite.core.isolation import HarnessError
from dsuite.core.profiles import resolve_provider_name
from dsuite.core.report_html import write_report_html
from dsuite.core.sanitizer import sanitize_text
from dsuite.core.schemas import load_builtin_schema, validate_payload
from dsuite.math_engines.fmea import fmea_action_priority
from dsuite.methods.quant_runners import run_fmea, run_premortem
from dsuite.providers.base import ProviderAdapter


_OPERATOR_NOTE_HEADING = "## Operator Gate Approval Note"
_OPERATOR_NOTE_SECTION_RE = re.compile(r"\n*## Operator Gate Approval Note[ \t]*\r?\n[\s\S]*$")


def _norm_note(val: Any) -> str:
    """Normalize gate note line endings (CRLF/CR -> LF) so Windows CRLF notes match cleanly."""
    if val is None:
        return ""
    return str(val).replace("\r\n", "\n").replace("\r", "\n")


def _hash_file_bytes(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        raise HarnessError(f"Failed to read input file {path}: {exc}") from exc


def _assert_delphi_input_unchanged(
    extract_data: Mapping[str, Any],
    delphi_run_dir: Path | str,
    target_dir: Path,
) -> None:
    """Fail closed (0 calls) if caller passes a different --delphi-run or modified verdict into an existing gated run."""
    new_src = Path(delphi_run_dir).expanduser().resolve()
    new_verdict_path = new_src / "consensus_verdict.json"
    if not new_verdict_path.is_file():
        raise HarnessError(
            f"Delphi consensus_verdict.json not found in {new_src}. "
            "Specify a new --out-dir to run delphi-to-dialectic on a different input."
        )
    new_sha = _hash_file_bytes(new_verdict_path)
    saved_src_raw = extract_data.get("source_delphi_run")
    saved_src = Path(str(saved_src_raw)).expanduser().resolve() if saved_src_raw else None
    saved_sha = extract_data.get("source_verdict_sha256")
    if saved_src is not None and new_src != saved_src:
        raise HarnessError(
            f"Input changed for existing delphi-to-dialectic run directory {target_dir}: "
            f"--delphi-run '{new_src}' differs from Stage 1 source '{saved_src}'. "
            "Refusing to reuse stale Stage 1 / approval; specify a new --out-dir for the new input."
        )
    if isinstance(saved_sha, str) and saved_sha:
        if new_sha != saved_sha:
            raise HarnessError(
                f"Input changed for existing delphi-to-dialectic run directory {target_dir}: "
                f"consensus_verdict.json changed since Stage 1 ({new_sha[:12]} != {saved_sha[:12]}). "
                "Refusing to reuse stale Stage 1 / approval; specify a new --out-dir for the updated input."
            )
    else:
        try:
            new_verdict = json.loads(new_verdict_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise HarnessError(f"Corrupted consensus_verdict.json at {new_verdict_path}: {exc}") from exc
        if new_verdict != extract_data.get("verdict"):
            raise HarnessError(
                f"Input changed for existing delphi-to-dialectic run directory {target_dir}: "
                "consensus_verdict.json differs from Stage 1 snapshot. "
                "Specify a new --out-dir for the updated input."
            )


def _assert_premortem_input_unchanged(
    s1_meta: Mapping[str, Any],
    target_path: Optional[Path | str],
    plan_text: Optional[str],
    pipe_dir: Path,
) -> None:
    """Fail closed (0 provider calls) if caller passes a changed plan/file into an existing gated run."""
    if target_path is None and plan_text is None:
        return
    saved_type = str(s1_meta.get("target_type") or "")
    saved_sha = s1_meta.get("source_input_sha256")
    if target_path is not None:
        new_tp = Path(target_path).expanduser().resolve()
        if not new_tp.is_file():
            raise HarnessError(f"Target file not found: {new_tp}")
        if saved_type and saved_type != "file":
            raise HarnessError(
                f"Input changed for existing premortem-to-fmea run directory {pipe_dir}: "
                f"Stage 1 used {saved_type!r} input, but caller passed file '{new_tp}'. "
                "Refusing to reuse stale Stage 1 / approval; specify a new --out-dir for the new input."
            )
        new_sha = _hash_file_bytes(new_tp)
        saved_tp_raw = s1_meta.get("target_path")
        saved_tp = Path(str(saved_tp_raw)).expanduser().resolve() if saved_tp_raw else None
        if isinstance(saved_sha, str) and saved_sha:
            if new_sha != saved_sha:
                raise HarnessError(
                    f"Input changed for existing premortem-to-fmea run directory {pipe_dir}: "
                    f"target file '{new_tp.name}' content changed since Stage 1 ({new_sha[:12]} != {saved_sha[:12]}). "
                    "Refusing to reuse stale Stage 1 / approval; specify a new --out-dir for the updated plan."
                )
        elif saved_tp is not None and new_tp != saved_tp:
            raise HarnessError(
                f"Input changed for existing premortem-to-fmea run directory {pipe_dir}: "
                f"target path '{new_tp}' differs from Stage 1 '{saved_tp}'. "
                "Specify a new --out-dir for the new plan."
            )
    elif plan_text is not None:
        if saved_type and saved_type != "inline":
            raise HarnessError(
                f"Input changed for existing premortem-to-fmea run directory {pipe_dir}: "
                f"Stage 1 used {saved_type!r} input, but caller passed inline plan text. "
                "Refusing to reuse stale Stage 1 / approval; specify a new --out-dir for the new input."
            )
        new_sha = hashlib.sha256(str(plan_text).encode("utf-8")).hexdigest()
        if isinstance(saved_sha, str) and saved_sha and new_sha != saved_sha:
            raise HarnessError(
                f"Input changed for existing premortem-to-fmea run directory {pipe_dir}: "
                f"inline plan text changed since Stage 1 ({new_sha[:12]} != {saved_sha[:12]}). "
                "Refusing to reuse stale Stage 1 / approval; specify a new --out-dir for the updated plan."
            )


def _upsert_operator_gate_note_section(context_text: str, gate_note: Optional[str]) -> str:
    """Replace or remove the trailing Operator Gate Approval Note section idempotently."""
    base = _OPERATOR_NOTE_SECTION_RE.sub("", _norm_note(context_text)).rstrip()
    note_s = _norm_note(gate_note).strip()
    if note_s:
        return f"{base}\n\n{_OPERATOR_NOTE_HEADING}\n\n{note_s}\n"
    return f"{base}\n"


def _extract_operator_gate_note_section(context_text: str) -> str:
    norm_ctx = _norm_note(context_text)
    m = _OPERATOR_NOTE_SECTION_RE.search(norm_ctx)
    if not m:
        return ""
    body = m.group(0)
    idx = body.find(_OPERATOR_NOTE_HEADING)
    if idx == -1:
        return ""
    return body[idx + len(_OPERATOR_NOTE_HEADING) :].strip()


def _rewrite_stage_text(text: str, stage_dir: Path, target_dir: Path) -> str:
    """Rewrite plain, POSIX, and JSON-escaped staging directory paths back to target_dir."""
    out = text
    pairs = (
        (json.dumps(str(stage_dir))[1:-1], json.dumps(str(target_dir))[1:-1]),
        (str(stage_dir), str(target_dir)),
        (stage_dir.as_posix(), target_dir.as_posix()),
    )
    for src_s, dst_s in pairs:
        if src_s and src_s in out:
            out = out.replace(src_s, dst_s)
    return out


def _rewrite_stage_paths(obj: Any, stage_dir: Path, target_dir: Path) -> Any:
    """Rewrite attempt-private staging directory prefixes back to canonical target_dir paths."""
    src_str = str(stage_dir)
    dst_str = str(target_dir)
    src_posix = stage_dir.as_posix()
    dst_posix = target_dir.as_posix()

    def _walk(val: Any) -> Any:
        if isinstance(val, str):
            if src_str in val:
                return val.replace(src_str, dst_str)
            if src_posix in val:
                return val.replace(src_posix, dst_posix)
            return val
        if isinstance(val, list):
            return [_walk(x) for x in val]
        if isinstance(val, dict):
            return {k: _walk(v) for k, v in val.items()}
        return val

    return _walk(obj)


def _rmtree_quiet(path: Path) -> None:
    """Remove an attempt-private staging directory cleanly on real or virtual filesystems."""
    try:
        if not path.exists():
            return
        if path.is_file() or path.is_symlink():
            path.unlink(missing_ok=True)
            return
        entries = sorted(path.rglob("*"), key=lambda p: len(p.parts), reverse=True)
        for entry in entries:
            try:
                if entry.is_file() or entry.is_symlink():
                    entry.unlink(missing_ok=True)
                elif entry.is_dir():
                    entry.rmdir()
            except OSError:
                pass
        path.rmdir()
    except OSError:
        pass


def _require_strict_int(
    val: Any,
    *,
    field: str,
    label: str,
    row_id: Any,
    min_val: Optional[int] = None,
    max_val: Optional[int] = None,
) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise HarnessError(
            f"Corrupted {label}: row {row_id!r} field {field!r} must be a strict integer, "
            f"got {val!r} ({type(val).__name__})."
        )
    if min_val is not None and val < min_val:
        raise HarnessError(
            f"Corrupted {label}: row {row_id!r} field {field!r}={val} is below minimum {min_val}."
        )
    if max_val is not None and val > max_val:
        raise HarnessError(
            f"Corrupted {label}: row {row_id!r} field {field!r}={val} exceeds maximum {max_val}."
        )
    return val


def _require_strict_str(
    val: Any,
    *,
    field: str,
    label: str,
    row_id: Any,
    allow_empty: bool = False,
) -> str:
    if not isinstance(val, str):
        raise HarnessError(
            f"Corrupted {label}: row {row_id!r} field {field!r} must be a string, "
            f"got {type(val).__name__}."
        )
    if not allow_empty and not val.strip():
        raise HarnessError(f"Corrupted {label}: row {row_id!r} field {field!r} must be non-empty.")
    return val


def _strict_ap_counts_equal(actual: Any, expected: Mapping[str, int]) -> bool:
    """Compare AP count dicts with strict integer typing (rejecting float 1.0 or bool True)."""
    if not isinstance(actual, Mapping):
        return False
    if set(actual.keys()) != set(expected.keys()):
        return False
    for k, exp_v in expected.items():
        v = actual.get(k)
        if isinstance(v, bool) or not isinstance(v, int) or v != exp_v:
            return False
    return True


def _extract_approved_decision_hash(gate: Optional[Mapping[str, Any]]) -> Optional[str]:
    if not isinstance(gate, Mapping) or gate.get("status") != "approved":
        return None
    history = gate.get("decision_history")
    if not isinstance(history, list) or not history or not isinstance(history[-1], Mapping):
        return None
    dec_hash = history[-1].get("decision_hash")
    return str(dec_hash) if isinstance(dec_hash, str) and dec_hash.strip() else None


def _canonical_fmea_row_signature(row: Any, *, label: str) -> tuple:
    """Extract and strictly type-validate canonical FMEA row fields (S/O/D in 1..10, rpn==S*O*D, AIAG-VDA AP)."""
    if not isinstance(row, Mapping):
        raise HarnessError(f"Corrupted {label}: expected row object, got {type(row).__name__}.")
    required = ("id", "failure_mode", "action_priority", "S", "O", "D", "rpn")
    missing = [k for k in required if k not in row or row[k] is None]
    if missing:
        raise HarnessError(f"Corrupted {label}: row {row.get('id')!r} is missing required field(s): {missing}.")

    rid = _require_strict_str(row["id"], field="id", label=label, row_id=row.get("id"))
    fm_name = _require_strict_str(row["failure_mode"], field="failure_mode", label=label, row_id=rid)
    ap = _require_strict_str(row["action_priority"], field="action_priority", label=label, row_id=rid)
    if ap not in ("H", "M", "L"):
        raise HarnessError(f"Corrupted {label}: row {rid!r} invalid action_priority {ap!r}.")

    s_val = _require_strict_int(row["S"], field="S", label=label, row_id=rid, min_val=1, max_val=10)
    o_val = _require_strict_int(row["O"], field="O", label=label, row_id=rid, min_val=1, max_val=10)
    d_val = _require_strict_int(row["D"], field="D", label=label, row_id=rid, min_val=1, max_val=10)
    rpn_val = _require_strict_int(row["rpn"], field="rpn", label=label, row_id=rid, min_val=1, max_val=1000)

    if rpn_val != s_val * o_val * d_val:
        raise HarnessError(
            f"Corrupted {label}: row {rid!r} rpn={rpn_val} != S*O*D ({s_val}*{o_val}*{d_val}={s_val * o_val * d_val})."
        )
    expected_ap = fmea_action_priority(s_val, o_val, d_val)
    if ap != expected_ap:
        raise HarnessError(
            f"Corrupted {label}: row {rid!r} action_priority={ap!r} does not match AIAG-VDA 2019 "
            f"table for S={s_val}, O={o_val}, D={d_val} (expected {expected_ap!r})."
        )

    eff_raw = row.get("effect")
    effect = "" if eff_raw is None else _require_strict_str(eff_raw, field="effect", label=label, row_id=rid, allow_empty=True)
    cause_raw = row.get("cause")
    cause = "" if cause_raw is None else _require_strict_str(cause_raw, field="cause", label=label, row_id=rid, allow_empty=True)
    return (rid, fm_name, ap, s_val, o_val, d_val, rpn_val, effect, cause)


def _assert_run_id_agreement(
    stage1_run_id: Optional[str],
    state_run_id: Optional[str],
    *,
    context: str,
) -> str:
    s1 = str(stage1_run_id or "").strip()
    rs = str(state_run_id or "").strip()
    if s1 and rs and s1 != rs:
        raise HarnessError(
            f"Run ID mismatch in {context}: Stage 1 manifest run_id ({s1!r}) != run_state.json run_id ({rs!r})."
        )
    run_id = s1 or rs
    if not run_id:
        raise HarnessError(f"Cannot resume {context}: run_id missing from Stage 1 state and run_state.json.")
    return run_id


def _safe_child_path(parent_dir: Path, filename: str) -> Path:
    """Constructs a strictly contained child path inside parent_dir (no path traversal)."""
    parent_resolved = parent_dir.expanduser().resolve()
    child = (parent_resolved / filename).resolve()
    if child.parent != parent_resolved:
        raise HarnessError(f"Path '{filename}' escaped directory {parent_resolved}: {child}")
    return child


def delphi_to_dialectic(
    delphi_run_dir: Optional[Path | str] = None,
    out_dir: Optional[Path | str] = None,
    *,
    goal_override: Optional[str] = None,
    persona_override: Optional[str] = None,
    gate: bool = False,
    resume: bool = False,
    gate_id: str = DEFAULT_STAGE_GATE_ID,
    redact_secrets: bool = False,
) -> Dict[str, Any]:
    """
    Converts a schema-validated Delphi `consensus_verdict.json` into `00_anchor_lock.json`
    for downstream Dialectic Goal Loop hardening, with CLI-enforced optional Decision Gate.
    """
    if resume and out_dir is None:
        raise HarnessError("delphi-to-dialectic with --resume requires --out-dir pointing to the gated run directory.")

    clean_goal_override: Optional[str] = None
    if goal_override is not None and str(goal_override).strip():
        clean_goal_override, _ = sanitize_text(
            str(goal_override).strip(), redact=redact_secrets, source="delphi-to-dialectic goal_override"
        )
    clean_persona_override: Optional[str] = None
    if persona_override is not None and str(persona_override).strip():
        clean_persona_override, _ = sanitize_text(
            str(persona_override).strip(), redact=redact_secrets, source="delphi-to-dialectic persona_override"
        )

    target_dir_candidate = Path(out_dir).expanduser().resolve() if out_dir is not None else None
    if target_dir_candidate and target_dir_candidate.is_dir():
        with run_dir_lock(target_dir_candidate):
            existing_state = load_run_state_strict(target_dir_candidate)
            cand_extract_check = target_dir_candidate / "stage1_delphi_extract.json"
            if (
                delphi_run_dir is not None
                and cand_extract_check.is_file()
                and (resume or has_gate_enforcement(target_dir_candidate, gate_id))
            ):
                try:
                    existing_extract_meta = json.loads(cand_extract_check.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    raise HarnessError(f"Corrupted stage1_delphi_extract.json in {target_dir_candidate}: {exc}") from exc
                if isinstance(existing_extract_meta, Mapping):
                    _assert_delphi_input_unchanged(existing_extract_meta, delphi_run_dir, target_dir_candidate)
            # Idempotent resume when already completed — re-verify gate state & Stage 2 artifact integrity!
            if resume and existing_state and existing_state.get("status") == "completed":
                anchor_file = _safe_child_path(target_dir_candidate, "00_anchor_lock.json")
                manifest_file = _safe_child_path(target_dir_candidate, "handoff_manifest.json")
                extract_file = _safe_child_path(target_dir_candidate, "stage1_delphi_extract.json")
                context_file = _safe_child_path(target_dir_candidate, "delphi_context.md")
                if not (anchor_file.is_file() and manifest_file.is_file() and extract_file.is_file() and context_file.is_file()):
                    raise HarnessError(
                        f"Cannot resume completed delphi-to-dialectic run in {target_dir_candidate}: "
                        "required Stage 1/Stage 2 artifacts are missing."
                    )
                try:
                    saved_anchor = json.loads(anchor_file.read_text(encoding="utf-8"))
                    saved_manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
                    saved_extract = json.loads(extract_file.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    raise HarnessError(f"Corrupted Stage 1/2 artifacts in {target_dir_candidate}: {exc}") from exc

                validate_payload(saved_anchor, load_builtin_schema("anchor_schema.json")[1], label="Saved Anchor Lock")

                s1_run_id = _assert_run_id_agreement(
                    saved_extract.get("run_id"),
                    existing_state.get("run_id"),
                    context=f"completed delphi-to-dialectic in {target_dir_candidate}",
                )
                if saved_manifest.get("run_id") and str(saved_manifest["run_id"]) != s1_run_id:
                    raise HarnessError(
                        f"Handoff manifest run_id ({saved_manifest['run_id']!r}) does not match run_id ({s1_run_id!r})."
                    )

                existing_gate = load_gate(target_dir_candidate, gate_id)
                if has_gate_enforcement(target_dir_candidate, gate_id):
                    if existing_gate is None or existing_gate.get("status") != "approved":
                        raise HarnessError(
                            f"Gate integrity check failed on completed resume in {target_dir_candidate}: "
                            f"gate '{gate_id}' is missing or not approved."
                        )
                    s1_sha = hash_canonical_json({
                        "run_id": s1_run_id,
                        "topic": str(saved_extract.get("topic", "")),
                        "verdict": saved_extract.get("verdict"),
                    })
                    s2_cfg_sha = hash_canonical_json({
                        "goal_override": clean_goal_override if clean_goal_override is not None else saved_extract.get("goal_override"),
                        "persona_override": clean_persona_override if clean_persona_override is not None else saved_extract.get("persona_override"),
                    })
                    assert_gate_binding(
                        existing_gate,
                        expected_pipeline="delphi-to-dialectic",
                        expected_run_id=s1_run_id,
                        expected_stage1_sha256=s1_sha,
                        expected_config_sha256=s2_cfg_sha,
                        run_state=existing_state,
                    )
                    current_dec_hash = _extract_approved_decision_hash(existing_gate)
                    saved_dec_hash = saved_manifest.get("gate_decision_hash")
                    if not isinstance(saved_dec_hash, str) or saved_dec_hash != current_dec_hash:
                        raise HarnessError(
                            f"Approval attribution mismatch on completed delphi-to-dialectic resume in {target_dir_candidate}: "
                            f"Stage 2 handoff_manifest decision_hash ({saved_dec_hash!r}) != current gate ({current_dec_hash!r})."
                        )
                    rs_saved_dec_hash = existing_state.get("gate_decision_hash")
                    if not isinstance(rs_saved_dec_hash, str) or rs_saved_dec_hash != current_dec_hash:
                        raise HarnessError(
                            f"Approval attribution mismatch in run_state.json for {target_dir_candidate}: "
                            f"recorded Stage 2 decision_hash ({rs_saved_dec_hash!r}) != current gate ({current_dec_hash!r})."
                        )
                    if saved_manifest.get("gate_approved") != gate_id:
                        raise HarnessError(
                            f"Approval attribution mismatch in {target_dir_candidate}: "
                            f"handoff_manifest gate_approved ({saved_manifest.get('gate_approved')!r}) != {gate_id!r}."
                        )
                    exp_note_norm = _norm_note(existing_gate.get("note"))
                    man_note_norm = _norm_note(saved_manifest.get("gate_note"))
                    if man_note_norm != exp_note_norm:
                        raise HarnessError(
                            f"Approval attribution mismatch in {target_dir_candidate}: "
                            f"handoff_manifest gate_note ({man_note_norm!r}) != approved note ({exp_note_norm!r})."
                        )
                    ctx_note_norm = _extract_operator_gate_note_section(context_file.read_text(encoding="utf-8"))
                    if ctx_note_norm != exp_note_norm.strip():
                        raise HarnessError(
                            f"Approval attribution mismatch in {target_dir_candidate}: "
                            f"delphi_context.md gate note ({ctx_note_norm!r}) != approved note ({exp_note_norm.strip()!r})."
                        )

                out: Dict[str, Any] = {
                    "status": "completed",
                    "resumed_idempotent": True,
                    "run_id": saved_manifest.get("run_id") or existing_state.get("run_id"),
                    "out_dir": str(target_dir_candidate),
                    "anchor": saved_anchor,
                    "manifest": saved_manifest,
                    "artifacts": {
                        "stage1_extract": str(extract_file),
                        "anchor_lock": str(anchor_file),
                        "context_brief": str(context_file),
                        "handoff_manifest": str(manifest_file),
                    },
                }
                if existing_gate is not None:
                    out["gate"] = existing_gate
                return out
    else:
        existing_state = None

    extract_file_existing: Optional[Path] = None
    if target_dir_candidate is not None:
        cand_extract = target_dir_candidate / "stage1_delphi_extract.json"
        if cand_extract.is_file() and (resume or has_gate_enforcement(target_dir_candidate, gate_id)):
            extract_file_existing = cand_extract

    if extract_file_existing is not None:
        target_dir = target_dir_candidate  # type: ignore[assignment]
        if resume and (existing_state is None or not existing_state.get("run_id") or not existing_state.get("status")):
            raise HarnessError(
                f"Cannot resume delphi-to-dialectic in {target_dir}: run_state.json is missing or incomplete "
                "(pre-Stage-1 durable state required for gated resume)."
            )
        stage1 = json.loads(extract_file_existing.read_text(encoding="utf-8"))
        run_id = _assert_run_id_agreement(
            stage1.get("run_id"),
            (existing_state or {}).get("run_id"),
            context=f"delphi-to-dialectic in {target_dir}",
        )
        src_dir = Path(stage1["source_delphi_run"]).expanduser().resolve()
        verdict_path = Path(stage1["source_verdict"]).expanduser().resolve()
        topic = str(stage1["topic"])
        verdict = stage1["verdict"]
        # Strictly reconstruct context_brief inside target_dir (never trust arbitrary manifest paths!)
        context_path = _safe_child_path(target_dir, "delphi_context.md")
        extract_path = extract_file_existing
    else:
        if delphi_run_dir is None:
            raise HarnessError("delphi-to-dialectic requires --delphi-run (unless resuming an existing --out-dir).")
        src_dir = Path(delphi_run_dir).expanduser().resolve()
        verdict_path = src_dir / "consensus_verdict.json"
        if not verdict_path.is_file():
            raise HarnessError(f"Delphi consensus_verdict.json not found in {src_dir}")

        try:
            verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise HarnessError(f"Corrupted consensus_verdict.json at {verdict_path}: {exc}") from exc

        # Validate Delphi verdict strictly against packaged schema before Stage 1!
        verdict_schema = load_builtin_schema("delphi_verdict_schema.json")[1]
        validate_payload(verdict, verdict_schema, label="Delphi Consensus Verdict")

        meta_path = src_dir / "run_meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
        raw_topic = str(meta.get("config", {}).get("topic") or src_dir.name)
        topic, _ = sanitize_text(raw_topic, redact=redact_secrets, source="delphi-to-dialectic topic")
        target_dir = make_run_dir("da_from_delphi", run_dir=out_dir, slug=topic[:24])
        run_id = f"d2d_{uuid.uuid4().hex[:12]}"

        # Pre-Stage-1 durable gate state persistence BEFORE Stage 1 runs!
        if gate:
            update_run_state_status(
                target_dir,
                "running_stage1",
                extra={
                    "pipeline": "delphi-to-dialectic",
                    "run_id": run_id,
                    "gate_required": True,
                    "gate_id": gate_id,
                    "gate_approved": False,
                },
            )

        minorities = verdict.get("minority_opinions", [])
        context_lines = [
            f"# Delphi -> Dialectic Handoff Context: {topic}",
            "",
            f"- **Source Delphi Run:** `{src_dir.name}`",
            f"- **Consensus Summary:** {verdict.get('consensus_summary', '')}",
            f"- **WYSIATI Blind Spots:** {verdict.get('wysiati', '')}",
            "",
            "## Preserved Minority Opinions to Respect",
            "",
        ]
        for m in minorities:
            if isinstance(m, dict):
                context_lines.append(
                    f"- **{m.get('expert_label', '')}:** {m.get('point', '')} "
                    f"(Revisit if: {m.get('trigger_to_revisit', '')})"
                )
        context_path = atomic_write_text(_safe_child_path(target_dir, "delphi_context.md"), "\n".join(context_lines) + "\n")

        stage1 = {
            "run_id": run_id,
            "topic": topic,
            "source_delphi_run": str(src_dir),
            "source_verdict": str(verdict_path),
            "source_verdict_sha256": _hash_file_bytes(verdict_path),
            "context_brief": str(context_path),
            "goal_override": clean_goal_override,
            "persona_override": clean_persona_override,
            "verdict": verdict,
        }
        extract_path = atomic_write_json(target_dir / "stage1_delphi_extract.json", stage1)

    stage1_sha = hash_canonical_json({
        "run_id": run_id,
        "topic": topic,
        "verdict": verdict,
    })
    base_goal_for_cfg = clean_goal_override if clean_goal_override is not None else stage1.get("goal_override")
    base_persona_for_cfg = clean_persona_override if clean_persona_override is not None else stage1.get("persona_override")
    stage2_config_sha = hash_canonical_json({
        "goal_override": base_goal_for_cfg,
        "persona_override": base_persona_for_cfg,
    })

    decisions = verdict.get("decisions", [])
    minorities = verdict.get("minority_opinions", [])
    open_risks = [str(r) for r in verdict.get("open_risks", []) if str(r).strip()]
    limitations = [str(x) for x in verdict.get("limitations", []) if str(x).strip()]
    candidate_anchors = [
        str(a).strip() for a in verdict.get("immutable_anchors_candidate", []) if str(a).strip()
    ]

    # NEVER allow gate bypass when any gate exists or run_state.json marks gate_required=True!
    # Read initial gate snapshot under run_dir_lock so concurrent decide_gate() calls never tear state.
    with run_dir_lock(target_dir):
        state_now = load_run_state_strict(target_dir)
        gate_enforced = gate or has_gate_enforcement(target_dir, gate_id)
        existing_gate = load_gate(target_dir, gate_id)
        active_gate: Optional[Dict[str, Any]] = existing_gate

        if gate_enforced:
            fresh_stage1 = extract_file_existing is None
            if not fresh_stage1 and state_now and state_now.get("gate_required") is True and existing_gate is None:
                raise HarnessError(
                    f"Gate enforcement failed: run_state.json requires gate '{gate_id}', "
                    f"but gate file is missing in {target_dir / 'gates'}."
                )

            resume_cmd = f'python -X utf8 -m dsuite pipeline delphi-to-dialectic --out-dir "{target_dir}" --resume'
            if existing_gate is None:
                unanimous_cnt = sum(1 for d in decisions if d.get("consensus_level") == "unanimous")
                active_gate = create_gate(
                    target_dir,
                    gate_id=gate_id,
                    pipeline="delphi-to-dialectic",
                    from_stage="stage1_delphi_extract",
                    to_stage="stage2_anchor_lock",
                    summary=(
                        f"Extracted Delphi consensus for '{topic}' ({len(decisions)} decision(s), "
                        f"{len(minorities)} minority opinion(s), {len(open_risks)} open risk(s)). "
                        "Review before locking 00_anchor_lock.json."
                    ),
                    metrics={
                        "decisions_count": len(decisions),
                        "unanimous_count": unanimous_cnt,
                        "minority_opinions_count": len(minorities),
                        "open_risks_count": len(open_risks),
                        "candidate_anchors_count": len(candidate_anchors),
                    },
                    stage_artifacts=[str(extract_path), str(context_path), str(verdict_path)],
                    run_id=run_id,
                    stage1_artifact_sha256=stage1_sha,
                    config_sha256=stage2_config_sha,
                )
                summary_md_path = write_gate_summary_md(target_dir, active_gate, resume_command=resume_cmd)
                return {
                    "status": "awaiting_gate",
                    "pipeline": "delphi-to-dialectic",
                    "run_id": run_id,
                    "out_dir": str(target_dir),
                    "gate": active_gate,
                    "artifacts": {
                        "stage1_extract": str(extract_path),
                        "context_brief": str(context_path),
                        "gate_summary": str(summary_md_path),
                    },
                }

            if existing_gate["status"] == "approved" and state_now is None:
                raise HarnessError(
                    f"Gate consistency failure: run_state.json is missing for approved gate '{gate_id}' in {target_dir}."
                )
            assert_gate_binding(
                existing_gate,
                expected_pipeline="delphi-to-dialectic",
                expected_run_id=run_id,
                expected_stage1_sha256=stage1_sha,
                expected_config_sha256=stage2_config_sha,
                run_state=state_now,
            )

            if existing_gate["status"] == "pending":
                summary_md_path = write_gate_summary_md(target_dir, existing_gate, resume_command=resume_cmd)
                return {
                    "status": "awaiting_gate",
                    "pipeline": "delphi-to-dialectic",
                    "run_id": run_id,
                    "out_dir": str(target_dir),
                    "gate": existing_gate,
                    "artifacts": {
                        "stage1_extract": str(extract_path),
                        "context_brief": str(context_path),
                        "gate_summary": str(summary_md_path),
                    },
                }

            if existing_gate["status"] == "rejected":
                return {
                    "status": "gate_rejected",
                    "pipeline": "delphi-to-dialectic",
                    "run_id": run_id,
                    "out_dir": str(target_dir),
                    "gate": existing_gate,
                    "artifacts": {
                        "stage1_extract": str(extract_path),
                        "context_brief": str(context_path),
                    },
                }

    # Stage 2: Lock validated 00_anchor_lock.json + handoff_manifest.json
    gate_overrides = validate_gate_overrides((active_gate or {}).get("overrides"), gate_id=gate_id) or {}
    gate_note = (active_gate or {}).get("note")
    exec_decision_hash = _extract_approved_decision_hash(active_gate) if gate_enforced else None
    eff_goal = gate_overrides.get("goal_override") or base_goal_for_cfg
    eff_persona = gate_overrides.get("persona_override") or base_persona_for_cfg

    non_negotiables: List[str] = list(candidate_anchors)
    for d in decisions:
        if d.get("consensus_level") in ("unanimous", "strong_majority"):
            item = f"[{d.get('id', 'DEC')}] {d.get('topic', '')}: {d.get('verdict', '')}".strip()
            if item and item not in non_negotiables:
                non_negotiables.append(item)
    if not non_negotiables:
        non_negotiables = [str(verdict.get("consensus_summary", f"Preserve validated Delphi consensus for {topic}"))]

    deliverables = [
        f"Concrete implementation plan for {d.get('topic', d.get('id', 'decision'))}: {d.get('verdict', '')}"
        for d in decisions
    ] or [f"Actionable specification fulfilling: {topic}"]

    pain_points = open_risks[:4] or [f"Resolve ambiguity and execution risk around {topic}"]
    constraints = limitations[:4] or [
        "Limited operator time and high maintenance-fatigue sensitivity",
        "Zero silent failover and strict security/isolation boundaries",
    ]
    if gate_note:
        constraints = [f"Operator Gate Note: {gate_note}"] + constraints[:3]

    rejection_triggers = [
        f"Ignoring preserved minority warning: {m.get('point', '')}"
        for m in minorities[:3]
        if isinstance(m, dict) and m.get("point")
    ] + [f"Unmitigated risk: {r}" for r in open_risks[:2]]
    if not rejection_triggers:
        rejection_triggers = [
            "Over-engineered bureaucracy that increases daily operator toil",
            "Watering down validated Delphi consensus constraints",
        ]

    anchor: Dict[str, Any] = {
        "goal_summary": str(eff_goal or verdict.get("consensus_summary") or topic),
        "beneficiary_persona": {
            "role_and_context": str(
                eff_persona
                or f"Primary decision owner and operator executing the '{topic}' Delphi consensus under real-world resource constraints."
            ),
            "core_pain_points": pain_points,
            "constraints_and_scarcity": constraints,
            "instant_rejection_triggers": rejection_triggers,
        },
        "immutable_non_negotiables": non_negotiables[:6],
        "convergence_criteria": {
            "min_viability_score": 82,
            "min_persona_acceptance_score": 82,
            "max_critical_issues": 0,
            "must_have_deliverables": deliverables[:6],
        },
    }

    anchor_schema = load_builtin_schema("anchor_schema.json")[1]
    validate_payload(anchor, anchor_schema, label="Delphi->Dialectic Anchor Lock")

    # Serialize final gate re-verification + Stage 2 completion commit under run_dir_lock so
    # concurrent approve_gate/reject_gate calls can NEVER race with completion commit!
    gate_is_approved = bool(active_gate and active_gate.get("status") == "approved")
    anchor_target = target_dir / "00_anchor_lock.json"
    manifest_target = target_dir / "handoff_manifest.json"
    manifest = {
        "pipeline": "delphi-to-dialectic",
        "run_id": run_id,
        "source_delphi_run": str(src_dir),
        "source_verdict": str(verdict_path),
        "out_dir": str(target_dir),
        "anchor_lock": str(anchor_target),
        "context_brief": str(context_path),
        "gate_approved": active_gate["gate_id"] if gate_is_approved else None,
        "gate_decision_hash": exec_decision_hash if gate_is_approved else None,
        "gate_note": gate_note if gate_is_approved else None,
        "next_steps": [
            f"1. Review/refine {anchor_target}",
            f"2. Author {target_dir / 'draft_v1.md'}",
            f"3. Run: python -X utf8 -m dsuite critique-gate --run-dir \"{target_dir}\" --iter 1",
        ],
    }

    with run_dir_lock(target_dir):
        if gate_enforced:
            fresh_gate = load_gate(target_dir, gate_id)
            fresh_state = load_run_state_strict(target_dir)
            if fresh_gate is None or fresh_gate.get("status") != "approved":
                raise HarnessError(
                    f"Gate '{gate_id}' is no longer approved before Stage 2 completion in {target_dir}; "
                    "refusing to finalize delphi-to-dialectic."
                )
            assert_gate_binding(
                fresh_gate,
                expected_pipeline="delphi-to-dialectic",
                expected_run_id=run_id,
                expected_stage1_sha256=stage1_sha,
                expected_config_sha256=stage2_config_sha,
                run_state=fresh_state,
            )
            fresh_dec_hash = _extract_approved_decision_hash(fresh_gate)
            if fresh_dec_hash != exec_decision_hash:
                raise HarnessError(
                    f"Gate '{gate_id}' changed during delphi-to-dialectic Stage 2 execution "
                    f"(started under {exec_decision_hash!r}, current {fresh_dec_hash!r}). "
                    "Refusing to attribute Stage 2 output to a different approval; re-run --resume."
                )

        prev_ctx = context_path.read_text(encoding="utf-8") if context_path.is_file() else None
        prev_anchor = anchor_target.read_text(encoding="utf-8") if anchor_target.is_file() else None
        prev_manifest = manifest_target.read_text(encoding="utf-8") if manifest_target.is_file() else None

        try:
            if prev_ctx is not None:
                updated_ctx = _upsert_operator_gate_note_section(prev_ctx, gate_note if gate_is_approved else None)
                if updated_ctx != prev_ctx:
                    atomic_write_text(context_path, updated_ctx)

            anchor_path = atomic_write_json(anchor_target, anchor)
            manifest_path = atomic_write_json(manifest_target, manifest)

            if gate_enforced:
                update_run_state_status(
                    target_dir,
                    "completed",
                    extra={
                        "pipeline": "delphi-to-dialectic",
                        "run_id": run_id,
                        "anchor_lock": str(anchor_path),
                        "gate_approved": gate_is_approved,
                        "gate_decision_hash": exec_decision_hash,
                    },
                )
        except OSError:
            for path_obj, prev_text in (
                (manifest_target, prev_manifest),
                (anchor_target, prev_anchor),
                (context_path, prev_ctx),
            ):
                try:
                    if prev_text is not None:
                        atomic_write_text(path_obj, prev_text)
                    else:
                        path_obj.unlink(missing_ok=True)
                except OSError:
                    pass
            raise

    res: Dict[str, Any] = {
        "status": "completed",
        "run_id": run_id,
        "out_dir": str(target_dir),
        "anchor": anchor,
        "manifest": manifest,
        "artifacts": {
            "stage1_extract": str(extract_path),
            "anchor_lock": str(anchor_path),
            "context_brief": str(context_path),
            "handoff_manifest": str(manifest_path),
        },
    }
    if active_gate is not None:
        res["gate"] = active_gate
    return res


def premortem_to_fmea(
    target_path: Optional[Path | str] = None,
    out_dir: Optional[Path | str] = None,
    *,
    plan_text: Optional[str] = None,
    horizon: str = "1 year later",
    providers: Optional[Sequence[str]] = None,
    severity_policy: Optional[str] = None,
    history_dir: Optional[Path | str] = None,
    profile: Optional[str] = None,
    redact_secrets: bool = False,
    allow_no_zdr: bool = False,
    providers_override: Optional[Mapping[str, ProviderAdapter]] = None,
    strict_mock_only: bool = False,
    gate: bool = False,
    resume: bool = False,
    gate_id: str = DEFAULT_STAGE_GATE_ID,
) -> Dict[str, Any]:
    """
    Two-stage Risk Hardening Pipeline with CLI-enforced optional Decision Gate:
    Stage 1: Klein Pre-mortem parallel failure obituaries (+ WYSIATI + 6-bias + history/ diff)
    Stage 2: Official AIAG-VDA 2019 FMEA independent S/O/D scoring -> Action Priority (H/M/L)
    """
    t0 = time.monotonic()
    if resume and out_dir is None:
        raise HarnessError("premortem-to-fmea with --resume requires --out-dir pointing to the gated run directory.")

    clean_horizon, _ = sanitize_text(
        str(horizon or "1 year later").strip(),
        redact=redact_secrets,
        source="premortem-to-fmea horizon",
    )

    pipe_dir_candidate = Path(out_dir).expanduser().resolve() if out_dir is not None else None
    if pipe_dir_candidate and pipe_dir_candidate.is_dir():
        with run_dir_lock(pipe_dir_candidate):
            existing_state = load_run_state_strict(pipe_dir_candidate)
            cand_s1_manifest = pipe_dir_candidate / "stage1_manifest.json"
            if (
                (target_path is not None or plan_text is not None)
                and cand_s1_manifest.is_file()
                and (resume or has_gate_enforcement(pipe_dir_candidate, gate_id))
            ):
                try:
                    existing_s1_meta = json.loads(cand_s1_manifest.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    raise HarnessError(f"Corrupted stage1_manifest.json in {pipe_dir_candidate}: {exc}") from exc
                if isinstance(existing_s1_meta, Mapping):
                    _assert_premortem_input_unchanged(existing_s1_meta, target_path, plan_text, pipe_dir_candidate)
            # Idempotent resume if pipeline already completed cleanly — re-verify gate & Stage 2 artifacts!
            if resume and existing_state and existing_state.get("status") == "completed":
                sum_file = _safe_child_path(pipe_dir_candidate, "pipeline_summary.json")
                s1_manifest_f = _safe_child_path(pipe_dir_candidate, "stage1_manifest.json")
                pm_res_f = pipe_dir_candidate / "stage1_premortem" / "premortem_result.json"
                fmea_res_f = pipe_dir_candidate / "stage2_fmea" / "fmea_result.json"
                report_md_f = _safe_child_path(pipe_dir_candidate, "pipeline_report.md")
                report_html_f = _safe_child_path(pipe_dir_candidate, "report.html")
                if not (sum_file.is_file() and pm_res_f.is_file() and fmea_res_f.is_file() and report_md_f.is_file() and report_html_f.is_file()):
                    raise HarnessError(
                        f"Cannot resume completed premortem-to-fmea run in {pipe_dir_candidate}: "
                        "required Stage 1/Stage 2 artifacts are missing."
                    )
                try:
                    saved_sum = json.loads(sum_file.read_text(encoding="utf-8"))
                    saved_pm = json.loads(pm_res_f.read_text(encoding="utf-8"))
                    saved_fmea = json.loads(fmea_res_f.read_text(encoding="utf-8"))
                    saved_s1 = json.loads(s1_manifest_f.read_text(encoding="utf-8")) if s1_manifest_f.is_file() else {}
                except (OSError, json.JSONDecodeError) as exc:
                    raise HarnessError(f"Corrupted pipeline artifacts in {pipe_dir_candidate}: {exc}") from exc

                # Cross-verify pipeline_summary.json ap_counts, required stage2_fmea object, EVERY row's
                # canonical fields (id, failure_mode, action_priority, S, O, D, rpn, effect, cause), and
                # high_priority_failure_modes against on-disk fmea_result.json (P1-04)!
                if not isinstance(saved_sum, Mapping) or not isinstance(saved_fmea, Mapping):
                    raise HarnessError(f"Corrupted pipeline summary or FMEA result in {pipe_dir_candidate}.")
                disk_rows = saved_fmea.get("rows")
                if not isinstance(disk_rows, list):
                    raise HarnessError(f"Corrupted stage2_fmea/fmea_result.json (rows missing) in {pipe_dir_candidate}.")
                disk_sigs = [
                    _canonical_fmea_row_signature(r, label="stage2_fmea/fmea_result.json")
                    for r in disk_rows
                ]
                recomputed_ap = {
                    "H": sum(1 for sig in disk_sigs if sig[2] == "H"),
                    "M": sum(1 for sig in disk_sigs if sig[2] == "M"),
                    "L": sum(1 for sig in disk_sigs if sig[2] == "L"),
                }
                if not _strict_ap_counts_equal(saved_fmea.get("ap_counts"), recomputed_ap):
                    raise HarnessError(
                        f"Corrupted stage2_fmea/fmea_result.json ap_counts ({saved_fmea.get('ap_counts')!r}) != "
                        f"recomputed counts ({recomputed_ap!r}) in {pipe_dir_candidate}."
                    )
                if not _strict_ap_counts_equal(saved_sum.get("fmea_ap_counts"), recomputed_ap):
                    raise HarnessError(
                        f"Pipeline summary integrity check failed on completed resume in {pipe_dir_candidate}: "
                        f"pipeline_summary.json fmea_ap_counts ({saved_sum.get('fmea_ap_counts')!r}) != "
                        f"stage2_fmea/fmea_result.json ap_counts ({recomputed_ap!r})."
                    )

                sum_stage2 = saved_sum.get("stage2_fmea")
                if not isinstance(sum_stage2, Mapping):
                    raise HarnessError(
                        f"Pipeline summary integrity check failed on completed resume in {pipe_dir_candidate}: "
                        "required 'stage2_fmea' object is missing or null."
                    )
                if not _strict_ap_counts_equal(sum_stage2.get("ap_counts"), recomputed_ap):
                    raise HarnessError(
                        f"Pipeline summary stage2_fmea ap_counts does not match on-disk fmea_result.json in {pipe_dir_candidate}."
                    )
                sum_rows = sum_stage2.get("rows")
                if not isinstance(sum_rows, list):
                    raise HarnessError(
                        f"Pipeline summary stage2_fmea missing required 'rows' list in {pipe_dir_candidate}."
                    )
                sum_sigs = [
                    _canonical_fmea_row_signature(r, label="pipeline_summary.json stage2_fmea.rows")
                    for r in sum_rows
                ]
                if sum_sigs != disk_sigs:
                    raise HarnessError(
                        f"Pipeline summary stage2_fmea rows do not match on-disk fmea_result.json "
                        f"(row fields, AP ratings, scores, or descriptions altered) in {pipe_dir_candidate}."
                    )

                disk_high_sigs = [sig for sig in disk_sigs if sig[2] == "H"]
                sum_high = saved_sum.get("high_priority_failure_modes")
                if not isinstance(sum_high, list):
                    raise HarnessError(f"Pipeline summary missing high_priority_failure_modes list in {pipe_dir_candidate}.")
                sum_high_sigs = [
                    _canonical_fmea_row_signature(r, label="pipeline_summary.json high_priority_failure_modes")
                    for r in sum_high
                ]
                if sum_high_sigs != disk_high_sigs:
                    raise HarnessError(
                        f"Pipeline summary high_priority_failure_modes does not match on-disk fmea_result.json AP=H rows "
                        f"in {pipe_dir_candidate}."
                    )
                pm_cnt = saved_sum.get("premortem_findings_count")
                expected_pm_cnt = len(saved_pm.get("failure_modes", [])) if isinstance(saved_pm.get("failure_modes"), list) else None
                if expected_pm_cnt is not None and pm_cnt is not None:
                    if isinstance(pm_cnt, bool) or not isinstance(pm_cnt, int) or pm_cnt != expected_pm_cnt:
                        raise HarnessError(
                            f"Pipeline summary premortem_findings_count ({pm_cnt!r}) does not match "
                            f"Stage 1 failure_modes count ({expected_pm_cnt}) in {pipe_dir_candidate}."
                        )

                s1_run_id = _assert_run_id_agreement(
                    saved_s1.get("run_id"),
                    existing_state.get("run_id"),
                    context=f"completed premortem-to-fmea in {pipe_dir_candidate}",
                )
                if saved_sum.get("run_id") and str(saved_sum["run_id"]) != s1_run_id:
                    raise HarnessError(
                        f"Pipeline summary run_id ({saved_sum['run_id']!r}) does not match run_id ({s1_run_id!r})."
                    )

                if has_gate_enforcement(pipe_dir_candidate, gate_id):
                    existing_gate = load_gate(pipe_dir_candidate, gate_id)
                    if existing_gate is None or existing_gate.get("status") != "approved":
                        raise HarnessError(
                            f"Gate integrity check failed on completed resume in {pipe_dir_candidate}: "
                            f"gate '{gate_id}' is missing or not approved."
                        )
                    ev_path = Path(saved_s1.get("evidence_bundle_path") or (pipe_dir_candidate / "stage1_premortem" / "evidence_bundle.md"))
                    ev_sha = saved_s1.get("evidence_sha256") or saved_pm.get("evidence_sha256")
                    if not ev_path.is_file() or (ev_sha and hash_text(ev_path.read_text(encoding="utf-8")) != ev_sha):
                        raise HarnessError(f"Evidence integrity check failed on completed resume in {pipe_dir_candidate}.")
                    s1_sha = hash_canonical_json({
                        "run_id": s1_run_id,
                        "evidence_sha256": ev_sha,
                        "failure_modes": saved_pm.get("failure_modes", []),
                    })
                    chk_profile = str(profile or saved_s1.get("profile") or "standard")
                    chk_sev = str(severity_policy or saved_s1.get("severity_policy") or "max")
                    chk_provs = list(providers) if providers else saved_s1.get("providers") or saved_pm.get("providers") or []
                    s2_cfg_sha = hash_canonical_json({
                        "providers": list(chk_provs),
                        "profile": chk_profile,
                        "severity_policy": chk_sev,
                    })
                    assert_gate_binding(
                        existing_gate,
                        expected_pipeline="premortem-to-fmea",
                        expected_run_id=s1_run_id,
                        expected_stage1_sha256=s1_sha,
                        expected_config_sha256=s2_cfg_sha,
                        run_state=existing_state,
                    )
                    current_dec_hash = _extract_approved_decision_hash(existing_gate)
                    saved_dec_hash = saved_sum.get("gate_decision_hash")
                    if not isinstance(saved_dec_hash, str) or saved_dec_hash != current_dec_hash:
                        raise HarnessError(
                            f"Approval attribution mismatch on completed premortem-to-fmea resume in {pipe_dir_candidate}: "
                            f"saved Stage 2 decision_hash ({saved_dec_hash!r}) != current gate ({current_dec_hash!r}). "
                            "Refusing to attribute prior Stage 2 output to a different approval."
                        )
                    rs_saved_dec_hash = existing_state.get("gate_decision_hash")
                    if not isinstance(rs_saved_dec_hash, str) or rs_saved_dec_hash != current_dec_hash:
                        raise HarnessError(
                            f"Approval attribution mismatch in run_state.json for {pipe_dir_candidate}: "
                            f"recorded Stage 2 decision_hash ({rs_saved_dec_hash!r}) != current gate ({current_dec_hash!r})."
                        )
                    exp_note_norm = _norm_note(existing_gate.get("note"))
                    saved_gate_obj = saved_sum.get("gate")
                    if isinstance(saved_gate_obj, Mapping):
                        saved_gate_note = _norm_note(saved_gate_obj.get("note"))
                        if (
                            saved_gate_obj.get("gate_id") != gate_id
                            or saved_gate_obj.get("status") != "approved"
                            or saved_gate_note != exp_note_norm
                            or _extract_approved_decision_hash(saved_gate_obj) != current_dec_hash
                        ):
                            raise HarnessError(
                                f"Pipeline summary embedded gate object mismatch in {pipe_dir_candidate}."
                            )
                    # Cross-verify effective approval overrides (providers / severity_policy / profile / note)
                    # against saved Stage 2 execution provenance & on-disk fmea_result.json!
                    cur_ov = validate_gate_overrides(existing_gate.get("overrides"), gate_id=gate_id) or {}
                    exp_prof = str(cur_ov.get("profile") or chk_profile)
                    exp_sev = str(cur_ov.get("severity_policy") or chk_sev)
                    exp_raw_provs = cur_ov.get("providers") or chk_provs
                    exp_resolved_provs = [
                        resolve_provider_name(str(p).strip(), profile=exp_prof)
                        for p in exp_raw_provs
                    ]
                    if saved_fmea.get("severity_policy") != exp_sev:
                        raise HarnessError(
                            f"Approval attribution mismatch in {pipe_dir_candidate}: "
                            f"fmea_result.json severity_policy ({saved_fmea.get('severity_policy')!r}) != approved ({exp_sev!r})."
                        )
                    if exp_resolved_provs and saved_fmea.get("providers") != exp_resolved_provs:
                        raise HarnessError(
                            f"Approval attribution mismatch in {pipe_dir_candidate}: "
                            f"fmea_result.json providers ({saved_fmea.get('providers')!r}) != approved ({exp_resolved_provs!r})."
                        )
                    if sum_stage2.get("providers") != saved_fmea.get("providers") or sum_stage2.get("severity_policy") != saved_fmea.get("severity_policy"):
                        raise HarnessError(
                            f"Pipeline summary stage2_fmea execution metadata does not match on-disk fmea_result.json in {pipe_dir_candidate}."
                        )
                    fmea_note_norm = _norm_note(saved_fmea.get("gate_note"))
                    if fmea_note_norm != exp_note_norm:
                        raise HarnessError(
                            f"Approval attribution mismatch in {pipe_dir_candidate}: "
                            f"fmea_result.json gate_note ({fmea_note_norm!r}) != approved note ({exp_note_norm!r})."
                        )
                    sum_s2_note = _norm_note(sum_stage2.get("gate_note"))
                    if sum_s2_note != exp_note_norm:
                        raise HarnessError(
                            f"Approval attribution mismatch in {pipe_dir_candidate}: "
                            f"pipeline_summary stage2_fmea.gate_note ({sum_s2_note!r}) != approved note ({exp_note_norm!r})."
                        )
                    saved_prov = saved_sum.get("gate_execution_provenance")
                    if not isinstance(saved_prov, Mapping):
                        raise HarnessError(
                            f"Pipeline summary missing required gate_execution_provenance in {pipe_dir_candidate}."
                        )
                    prov_note_norm = _norm_note(saved_prov.get("note"))
                    if (
                        saved_prov.get("gate_id") != gate_id
                        or saved_prov.get("decision_hash") != current_dec_hash
                        or prov_note_norm != exp_note_norm
                        or saved_prov.get("profile") != exp_prof
                        or saved_prov.get("severity_policy") != exp_sev
                        or saved_prov.get("providers") != saved_fmea.get("providers")
                        or (exp_resolved_provs and saved_prov.get("providers") != exp_resolved_provs)
                    ):
                        raise HarnessError(
                            f"Pipeline summary gate_execution_provenance mismatch in {pipe_dir_candidate}."
                        )
                    saved_sum["gate"] = existing_gate
                saved_sum["resumed_idempotent"] = True
                return saved_sum
    else:
        existing_state = None

    if pipe_dir_candidate is not None and (resume or has_gate_enforcement(pipe_dir_candidate, gate_id)):
        pipe_dir = pipe_dir_candidate
    else:
        slug_preview = Path(target_path).stem if target_path else "inline_plan"
        pipe_dir = make_run_dir("premortem_to_fmea", run_dir=out_dir, slug=slug_preview)

    pm_dir = pipe_dir / "stage1_premortem"
    fmea_dir = pipe_dir / "stage2_fmea"
    shared_history = Path(history_dir).expanduser().resolve() if history_dir else (pipe_dir / "history")
    pm_result_file = pm_dir / "premortem_result.json"
    stage1_manifest_file = pipe_dir / "stage1_manifest.json"

    reuse_stage1 = pm_result_file.is_file() and (resume or has_gate_enforcement(pipe_dir, gate_id))
    if reuse_stage1:
        if resume and (existing_state is None or not existing_state.get("run_id") or not existing_state.get("status")):
            raise HarnessError(
                f"Cannot resume premortem-to-fmea in {pipe_dir}: run_state.json is missing or incomplete "
                "(pre-Stage-1 durable state required for gated resume)."
            )
        pm_res = json.loads(pm_result_file.read_text(encoding="utf-8"))
        s1_meta = (
            json.loads(stage1_manifest_file.read_text(encoding="utf-8"))
            if stage1_manifest_file.is_file()
            else {}
        )
        run_id = _assert_run_id_agreement(
            s1_meta.get("run_id"),
            (existing_state or {}).get("run_id"),
            context=f"premortem-to-fmea in {pipe_dir}",
        )
        saved_target_type = str(s1_meta.get("target_type") or pm_res.get("target_type") or "inline")
        saved_ev_path = Path(s1_meta.get("evidence_bundle_path") or (pm_dir / "evidence_bundle.md"))
        saved_ev_sha = s1_meta.get("evidence_sha256") or pm_res.get("evidence_sha256")

        if not saved_ev_path.is_file():
            raise HarnessError(f"Cannot resume premortem-to-fmea: Stage 1 evidence_bundle.md missing at {saved_ev_path}")
        pinned_ev_text = saved_ev_path.read_text(encoding="utf-8")
        if saved_ev_sha and hash_text(pinned_ev_text) != saved_ev_sha:
            raise HarnessError(
                f"Evidence integrity check failed on resume: Stage 1 evidence_bundle.md hash changed "
                f"({hash_text(pinned_ev_text)} != {saved_ev_sha})."
            )

        # NEVER misread an inline string like "notes.md" as a local file on resume!
        if saved_target_type == "file" and s1_meta.get("target_path"):
            eff_target_path: Optional[Path | str] = s1_meta["target_path"]
            eff_plan_text: Optional[str] = pinned_ev_text
            stage2_target_path: Optional[Path | str] = None
        else:
            eff_target_path = None
            eff_plan_text = pinned_ev_text
            stage2_target_path = None

        eff_profile = str(profile or s1_meta.get("profile") or "standard")
        eff_severity_policy = str(severity_policy or s1_meta.get("severity_policy") or "max")
        eff_horizon = str(s1_meta.get("horizon") or pm_res.get("horizon") or clean_horizon)
        eff_providers = list(providers) if providers else s1_meta.get("providers") or pm_res.get("providers")
    else:
        eff_profile = str(profile or "standard")
        eff_severity_policy = str(severity_policy or "max")
        eff_horizon = clean_horizon
        run_id = f"p2f_{uuid.uuid4().hex[:12]}"

        # Pre-Stage-1 durable gate state persistence BEFORE Stage 1 executes!
        if gate:
            update_run_state_status(
                pipe_dir,
                "running_stage1",
                extra={
                    "pipeline": "premortem-to-fmea",
                    "run_id": run_id,
                    "gate_required": True,
                    "gate_id": gate_id,
                    "gate_approved": False,
                },
            )

        source_input_sha: Optional[str] = None
        if target_path is not None:
            tp_resolved = Path(target_path).expanduser().resolve()
            if tp_resolved.is_file():
                source_input_sha = _hash_file_bytes(tp_resolved)
        elif plan_text is not None:
            source_input_sha = hashlib.sha256(str(plan_text).encode("utf-8")).hexdigest()

        pm_res = run_premortem(
            target_path=target_path,
            plan_text=plan_text,
            horizon=eff_horizon,
            providers=providers,
            history_dir=shared_history,
            profile=eff_profile,
            run_dir=pm_dir,
            redact_secrets=redact_secrets,
            allow_no_zdr=allow_no_zdr,
            providers_override=providers_override,
            strict_mock_only=strict_mock_only,
        )
        saved_target_type = "file" if target_path else "inline"
        saved_ev_path = pm_dir / "evidence_bundle.md"
        saved_ev_sha = pm_res.get("evidence_sha256") or hash_text(saved_ev_path.read_text(encoding="utf-8"))
        eff_target_path = str(Path(target_path).expanduser().resolve()) if target_path else None
        stage2_target_path = target_path
        eff_plan_text = plan_text
        eff_providers = list(providers) if providers else pm_res.get("providers")

        atomic_write_json(stage1_manifest_file, {
            "run_id": run_id,
            "target_type": saved_target_type,
            "target_path": eff_target_path,
            "source_input_sha256": source_input_sha,
            "display_name": pm_res.get("display_name") or (Path(target_path).name if target_path else "inline_plan"),
            "evidence_bundle_path": str(saved_ev_path),
            "evidence_sha256": saved_ev_sha,
            "profile": eff_profile,
            "severity_policy": eff_severity_policy,
            "horizon": eff_horizon,
            "providers": eff_providers,
        })

    display_name = str(pm_res.get("display_name") or (Path(target_path).name if target_path else "plan"))
    stage1_sha = hash_canonical_json({
        "run_id": run_id,
        "evidence_sha256": saved_ev_sha,
        "failure_modes": pm_res.get("failure_modes", []),
    })
    stage2_config_sha = hash_canonical_json({
        "providers": list(eff_providers or []),
        "profile": eff_profile,
        "severity_policy": eff_severity_policy,
    })

    # NEVER allow gate bypass! Capture initial gate snapshot under run_dir_lock so
    # concurrent decide_gate() calls never tear state between gate file and run_state.json.
    with run_dir_lock(pipe_dir):
        state_now = load_run_state_strict(pipe_dir)
        gate_enforced = gate or has_gate_enforcement(pipe_dir, gate_id)
        existing_gate = load_gate(pipe_dir, gate_id)
        active_gate: Optional[Dict[str, Any]] = existing_gate

        if gate_enforced:
            fresh_stage1 = not reuse_stage1
            if not fresh_stage1 and state_now and state_now.get("gate_required") is True and existing_gate is None:
                raise HarnessError(
                    f"Gate enforcement failed: run_state.json requires gate '{gate_id}', "
                    f"but gate file is missing in {pipe_dir / 'gates'}."
                )

            resume_cmd = f'python -X utf8 -m dsuite pipeline premortem-to-fmea --out-dir "{pipe_dir}" --resume'
            pm_arts = pm_res.get("artifacts", {})
            stage1_artifact_paths = [
                p for p in (
                    pm_arts.get("result_json", str(pm_result_file)),
                    pm_arts.get("report_md"),
                    pm_arts.get("report_html"),
                    pm_arts.get("snapshot"),
                )
                if p
            ]
            if existing_gate is None:
                high_sev_count = sum(1 for f in pm_res.get("failure_modes", []) if int(f.get("severity_estimate", 0)) >= 8)
                active_gate = create_gate(
                    pipe_dir,
                    gate_id=gate_id,
                    pipeline="premortem-to-fmea",
                    from_stage="stage1_premortem",
                    to_stage="stage2_fmea",
                    summary=(
                        f"Pre-mortem discovered {len(pm_res.get('failure_modes', []))} failure cause(s) "
                        f"({high_sev_count} high-severity >=8, {len(pm_res.get('wysiati', []))} WYSIATI gap(s)). "
                        "Review before running AIAG-VDA 2019 FMEA S/O/D scoring."
                    ),
                    metrics={
                        "premortem_findings_count": len(pm_res.get("failure_modes", [])),
                        "high_severity_count": high_sev_count,
                        "wysiati_count": len(pm_res.get("wysiati", [])),
                        "is_first_snapshot": bool(pm_res.get("snapshot_diff", {}).get("is_first_snapshot", True)),
                    },
                    stage_artifacts=stage1_artifact_paths,
                    run_id=run_id,
                    stage1_artifact_sha256=stage1_sha,
                    config_sha256=stage2_config_sha,
                )
                summary_md_path = write_gate_summary_md(pipe_dir, active_gate, resume_command=resume_cmd)
                return {
                    "status": "awaiting_gate",
                    "pipeline": "premortem-to-fmea",
                    "run_id": run_id,
                    "out_dir": str(pipe_dir),
                    "target": display_name,
                    "horizon": eff_horizon,
                    "premortem_findings_count": len(pm_res.get("failure_modes", [])),
                    "snapshot_diff": pm_res.get("snapshot_diff"),
                    "stage1_premortem": pm_res,
                    "stage2_fmea": None,
                    "gate": active_gate,
                    "artifacts": {
                        "premortem_dir": str(pm_dir),
                        "history_dir": str(shared_history),
                        "gate_summary": str(summary_md_path),
                    },
                }

            if existing_gate["status"] == "approved" and state_now is None:
                raise HarnessError(
                    f"Gate consistency failure: run_state.json is missing for approved gate '{gate_id}' in {pipe_dir}."
                )
            assert_gate_binding(
                existing_gate,
                expected_pipeline="premortem-to-fmea",
                expected_run_id=run_id,
                expected_stage1_sha256=stage1_sha,
                expected_config_sha256=stage2_config_sha,
                run_state=state_now,
            )

            if existing_gate["status"] == "pending":
                summary_md_path = write_gate_summary_md(pipe_dir, existing_gate, resume_command=resume_cmd)
                return {
                    "status": "awaiting_gate",
                    "pipeline": "premortem-to-fmea",
                    "run_id": run_id,
                    "out_dir": str(pipe_dir),
                    "target": display_name,
                    "horizon": eff_horizon,
                    "premortem_findings_count": len(pm_res.get("failure_modes", [])),
                    "snapshot_diff": pm_res.get("snapshot_diff"),
                    "stage1_premortem": pm_res,
                    "stage2_fmea": None,
                    "gate": existing_gate,
                    "artifacts": {
                        "premortem_dir": str(pm_dir),
                        "history_dir": str(shared_history),
                        "gate_summary": str(summary_md_path),
                    },
                }

            if existing_gate["status"] == "rejected":
                return {
                    "status": "gate_rejected",
                    "pipeline": "premortem-to-fmea",
                    "run_id": run_id,
                    "out_dir": str(pipe_dir),
                    "target": display_name,
                    "horizon": eff_horizon,
                    "premortem_findings_count": len(pm_res.get("failure_modes", [])),
                    "snapshot_diff": pm_res.get("snapshot_diff"),
                    "stage1_premortem": pm_res,
                    "stage2_fmea": None,
                    "gate": existing_gate,
                    "artifacts": {
                        "premortem_dir": str(pm_dir),
                        "history_dir": str(shared_history),
                    },
                }

    # Stage 2: Execute official AIAG-VDA 2019 FMEA using pinned Stage 1 failure modes & gate note!
    gate_overrides = validate_gate_overrides((active_gate or {}).get("overrides"), gate_id=gate_id) or {}
    gate_note = (active_gate or {}).get("note")
    exec_decision_hash = _extract_approved_decision_hash(active_gate) if gate_enforced else None
    final_severity_policy = str(gate_overrides.get("severity_policy") or eff_severity_policy)
    final_providers = gate_overrides.get("providers") or eff_providers
    final_profile = str(gate_overrides.get("profile") or eff_profile)

    # Attempt-isolated staging paths: ALL Stage 2 work (FMEA run + Markdown/HTML rendering)
    # executes into attempt-private staging paths OUTSIDE run_dir_lock so concurrent attempts
    # NEVER deadlock, NEVER overwrite each other's files, and a rejected/stale attempt NEVER
    # deletes or mutates canonical artifacts published by a newer winning approval!
    attempt_id = uuid.uuid4().hex[:12]
    stage_fmea_dir = pipe_dir / f".stage2_{attempt_id}_fmea"
    stage_md_path = pipe_dir / f".stage2_{attempt_id}_pipeline_report.md"
    stage_html_path = pipe_dir / f".stage2_{attempt_id}_report.html"

    p_md_path = pipe_dir / "pipeline_report.md"
    p_html_path = pipe_dir / "report.html"
    p_json_path = pipe_dir / "pipeline_summary.json"

    def _verify_gate_still_matches() -> None:
        if not gate_enforced:
            return
        fresh_gate = load_gate(pipe_dir, gate_id)
        fresh_state = load_run_state_strict(pipe_dir)
        if fresh_gate is None or fresh_gate.get("status") != "approved":
            raise HarnessError(
                f"Gate '{gate_id}' is no longer approved after Stage 2 execution in {pipe_dir}; "
                "refusing to finalize premortem-to-fmea."
            )
        assert_gate_binding(
            fresh_gate,
            expected_pipeline="premortem-to-fmea",
            expected_run_id=run_id,
            expected_stage1_sha256=stage1_sha,
            expected_config_sha256=stage2_config_sha,
            run_state=fresh_state,
        )
        fresh_dec_hash = _extract_approved_decision_hash(fresh_gate)
        if fresh_dec_hash != exec_decision_hash:
            raise HarnessError(
                f"Gate '{gate_id}' changed during Stage 2 FMEA execution "
                f"(started under decision_hash={exec_decision_hash!r}, current={fresh_dec_hash!r}). "
                "Refusing to attribute Stage 2 output to a different approval; re-run --resume "
                "to execute Stage 2 under the latest approval."
            )

    try:
        raw_fmea_res = run_fmea(
            target_path=stage2_target_path,
            plan_text=eff_plan_text,
            seed_failure_modes=pm_res["failure_modes"],
            severity_policy=final_severity_policy,
            providers=final_providers,
            profile=final_profile,
            run_dir=stage_fmea_dir,
            redact_secrets=redact_secrets,
            allow_no_zdr=allow_no_zdr,
            providers_override=providers_override,
            strict_mock_only=strict_mock_only,
            gate_note=gate_note,
        )

        # Fast pre-report check (avoids rendering reports if gate already changed during run_fmea).
        _verify_gate_still_matches()

        # Rewrite staging paths -> canonical `stage2_fmea` paths in memory and staged fmea_result.json.
        fmea_res: Dict[str, Any] = _rewrite_stage_paths(raw_fmea_res, stage_fmea_dir, fmea_dir)
        staged_fmea_json = stage_fmea_dir / "fmea_result.json"
        if staged_fmea_json.is_file():
            atomic_write_json(staged_fmea_json, fmea_res)

        # Render reports into attempt-private staging files OUTSIDE run_dir_lock so concurrent
        # approve_gate/reject_gate/resume threads cannot deadlock or interfere.
        high_items = [r for r in fmea_res["rows"] if r["action_priority"] == "H"]
        md_content = (
            f"# Pre-mortem -> FMEA Risk Hardening Pipeline: {display_name}\n\n"
            f"- **Stage 1 Pre-mortem Causes:** `{len(pm_res['failure_modes'])}`\n"
            f"- **Stage 2 FMEA Action Priority:** `H={fmea_res['ap_counts']['H']}` | "
            f"`M={fmea_res['ap_counts']['M']}` | `L={fmea_res['ap_counts']['L']}`\n"
            f"- **Snapshot Diff:** {'; '.join(pm_res['snapshot_diff']['summary'])}\n\n"
            f"## Immediate Blockers (AP = H)\n\n"
            + (
                "\n".join(
                    f"- **[{r['id']}]** {r['failure_mode']} (S={r['S']}, O={r['O']}, D={r['D']}, RPN={r['rpn']})"
                    for r in high_items
                )
                or "- None (zero AP=H items)."
            )
            + "\n"
        )
        atomic_write_text(stage_md_path, md_content)
        write_report_html(
            stage_html_path,
            method="fmea",
            title=f"Pre-mortem -> FMEA: {display_name}",
            data=fmea_res,
            subtitle=(
                f"Pre-mortem Causes: {len(pm_res['failure_modes'])} -> "
                f"FMEA H={fmea_res['ap_counts']['H']}, M={fmea_res['ap_counts']['M']}, L={fmea_res['ap_counts']['L']}"
            ),
        )
        html_content = stage_html_path.read_text(encoding="utf-8") if stage_html_path.is_file() else ""

        summary: Dict[str, Any] = {
            "status": "completed",
            "pipeline": "premortem-to-fmea",
            "run_id": run_id,
            "out_dir": str(pipe_dir),
            "target": display_name,
            "target_type": saved_target_type,
            "horizon": eff_horizon,
            "premortem_findings_count": len(pm_res["failure_modes"]),
            "fmea_ap_counts": fmea_res["ap_counts"],
            "high_priority_failure_modes": high_items,
            "snapshot_diff": pm_res["snapshot_diff"],
            "stage1_premortem": pm_res,
            "stage2_fmea": fmea_res,
            "elapsed_sec": round(time.monotonic() - t0, 3),
            "artifacts": {
                "pipeline_summary": str(p_json_path),
                "pipeline_report": str(p_md_path),
                "report_html": str(p_html_path),
                "premortem_dir": str(pm_dir),
                "fmea_dir": str(fmea_dir),
                "history_dir": str(shared_history),
            },
        }
        if active_gate is not None:
            summary["gate"] = active_gate
            summary["gate_decision_hash"] = exec_decision_hash
            summary["gate_execution_provenance"] = {
                "gate_id": gate_id,
                "decision_hash": exec_decision_hash,
                "providers": list(fmea_res.get("providers") or []),
                "profile": final_profile,
                "severity_policy": final_severity_policy,
                "note": gate_note or "",
            }

        # Collect staged FMEA files into memory before acquiring lock and rewrite any staging path
        # references (including JSON-escaped paths in run_meta.json!) back to canonical `stage2_fmea`.
        staged_fmea_payloads: List[tuple[Path, str]] = []
        if stage_fmea_dir.is_dir():
            for sp in sorted(stage_fmea_dir.rglob("*")):
                if sp.is_file():
                    rewritten = _rewrite_stage_text(sp.read_text(encoding="utf-8"), stage_fmea_dir, fmea_dir)
                    staged_fmea_payloads.append((sp.relative_to(stage_fmea_dir), rewritten))

        # Critical section serialized with decide_gate() and concurrent resumes under run_dir_lock:
        # 1. Re-verify gate state & decision_hash BEFORE touching ANY canonical file.
        # 2. Snapshot ONLY the exact files we are publishing this run (NEVER reading or deleting
        #    unrelated user files or binary blobs such as review_notes.md / .DS_Store / .png in stage2_fmea/).
        # 3. Publish stage2_fmea files, pipeline_report.md, report.html, pipeline_summary.json, run_state.json.
        with run_dir_lock(pipe_dir):
            _verify_gate_still_matches()

            target_publish_paths: List[Path] = [fmea_dir / rel for rel, _ in staged_fmea_payloads]
            target_publish_paths.extend([p_md_path, p_html_path, p_json_path])
            prev_canonical: Dict[Path, Optional[bytes]] = {
                tp: tp.read_bytes() if tp.is_file() else None
                for tp in target_publish_paths
            }

            try:
                fmea_dir.mkdir(parents=True, exist_ok=True)
                for rel, text_body in staged_fmea_payloads:
                    atomic_write_text(fmea_dir / rel, text_body)

                atomic_write_text(p_md_path, md_content)
                atomic_write_text(p_html_path, html_content)
                p_json = atomic_write_json(p_json_path, summary)

                if gate_enforced:
                    update_run_state_status(
                        pipe_dir,
                        "completed",
                        extra={
                            "pipeline": "premortem-to-fmea",
                            "run_id": run_id,
                            "fmea_ap_counts": fmea_res["ap_counts"],
                            "pipeline_summary": str(p_json),
                            "gate_approved": bool(active_gate and active_gate.get("status") == "approved"),
                            "gate_decision_hash": exec_decision_hash,
                        },
                    )
            except OSError:
                for path_obj, prev_bytes in prev_canonical.items():
                    try:
                        if prev_bytes is not None:
                            try:
                                atomic_write_text(path_obj, prev_bytes.decode("utf-8"))
                            except UnicodeDecodeError:
                                path_obj.write_bytes(prev_bytes)
                        else:
                            path_obj.unlink(missing_ok=True)
                    except OSError:
                        pass
                raise
    finally:
        # Clean ONLY this attempt's private staging artifacts — NEVER shared canonical outputs!
        for tmp_file in (stage_md_path, stage_html_path):
            try:
                tmp_file.unlink(missing_ok=True)
            except OSError:
                pass
        _rmtree_quiet(stage_fmea_dir)
    return summary
