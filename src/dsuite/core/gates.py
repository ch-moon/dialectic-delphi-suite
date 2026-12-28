#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Explicit Pipeline Decision Gates (`dsuite.core.gates`, v2.1.0 hardened).

Hardened guarantees:
- Gate records stored atomically at `<run_dir>/gates/<gate_id>.json` and validated
  strictly against packaged `decision_gate.schema.json`
- Binds `approved` status to `pipeline`, `run_id`, and `stage1_artifact_sha256`
- Preserves full append-only `decision_history` across approve/reject actions
- Mirrors gate state and `gate_required=True` into `<run_dir>/run_state.json`
- Fails loudly on corrupted `run_state.json` or missing required gate files (zero bypass!)
- Renders operator-ready `<run_dir>/gate_summary.md`
"""

from __future__ import annotations

import contextlib
import datetime
import getpass
import io
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence

from dsuite import __version__
from dsuite.core.checkpoint import atomic_write_json, atomic_write_text, hash_canonical_json
from dsuite.core.isolation import HarnessError
from dsuite.core.profiles import get_profile
from dsuite.core.sanitizer import sanitize_json_value, sanitize_text
from dsuite.core.schemas import load_builtin_schema, strict_json_loads, validate_payload

GATE_STATUSES = ("pending", "approved", "rejected")
DEFAULT_STAGE_GATE_ID = "stage1_to_stage2"
_GATE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

_RUN_LOCKS_GUARD = threading.Lock()
_RUN_LOCKS: Dict[str, threading.RLock] = {}
_THREAD_LOCK_DEPTH = threading.local()


def _run_lock_key(run_dir: Path | str) -> str:
    resolved = str(Path(run_dir).expanduser().resolve())
    return resolved.lower() if os.name == "nt" else resolved


def _get_inproc_lock(key: str) -> threading.RLock:
    with _RUN_LOCKS_GUARD:
        lock = _RUN_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _RUN_LOCKS[key] = lock
        return lock


@contextlib.contextmanager
def run_dir_lock(run_dir: Path | str) -> Iterator[None]:
    """Serialize gate decisions and Stage 2 completion commits per canonical ``run_dir``.

    Always acquires an in-process per-directory ``threading.RLock`` (serializing threads
    even under memory virtual filesystems) and additionally acquires a cross-process OS
    advisory file lock at ``<run_dir>/.run.lock`` on outermost entry per thread when
    ``run_dir`` exists on disk (never writing outside ``run_dir``).
    """
    rdir = Path(run_dir).expanduser().resolve()
    key = _run_lock_key(rdir)
    rlock = _get_inproc_lock(key)
    rlock.acquire()
    depths: Dict[str, int] = getattr(_THREAD_LOCK_DEPTH, "counts", None)  # type: ignore[assignment]
    if depths is None:
        depths = {}
        _THREAD_LOCK_DEPTH.counts = depths
    prev_depth = depths.get(key, 0)
    depths[key] = prev_depth + 1
    lock_fh = None
    locked_os = False
    try:
        if prev_depth == 0 and rdir.is_dir():
            try:
                lock_path = rdir / ".run.lock"
                lock_fh = open(lock_path, "a+b")
                fd = lock_fh.fileno()
                if os.name == "nt":
                    import msvcrt

                    lock_fh.seek(0, os.SEEK_END)
                    if lock_fh.tell() == 0:
                        lock_fh.write(b"\x00")
                        lock_fh.flush()
                    lock_fh.seek(0)
                    msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                    locked_os = True
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX)
                    locked_os = True
            except (OSError, AttributeError, ImportError, ValueError, io.UnsupportedOperation):
                # In-process RLock remains held (covers virtual/read-only-hook filesystems cleanly).
                pass
        yield
    finally:
        if prev_depth == 0:
            depths.pop(key, None)
        else:
            depths[key] = prev_depth
        if lock_fh is not None:
            try:
                if locked_os:
                    if os.name == "nt":
                        import msvcrt

                        lock_fh.seek(0)
                        msvcrt.locking(lock_fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                lock_fh.close()
            except Exception:
                pass
        rlock.release()


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_gate_id(gate_id: str) -> str:
    gid = (gate_id or "").strip()
    if not _GATE_ID_RE.match(gid):
        raise HarnessError(
            f"Invalid gate_id {gate_id!r}. Must match ^[A-Za-z0-9][A-Za-z0-9._-]{{0,63}}$."
        )
    return gid


def gates_dir(run_dir: Path | str) -> Path:
    return Path(run_dir).expanduser().resolve() / "gates"


def gate_file_path(run_dir: Path | str, gate_id: str) -> Path:
    gid = _validate_gate_id(gate_id)
    return gates_dir(run_dir) / f"{gid}.json"


def _load_gate_schema() -> Dict[str, Any]:
    return load_builtin_schema("decision_gate.schema.json")[1]


def _validate_gate_record(record: Mapping[str, Any], label: str = "DecisionGate") -> Dict[str, Any]:
    data = dict(record)
    validate_payload(data, _load_gate_schema(), label=label)
    return data


def load_run_state_strict(run_dir: Path | str) -> Optional[Dict[str, Any]]:
    """Loads `<run_dir>/run_state.json` if present; FAILS LOUDLY on corruption."""
    rdir = Path(run_dir).expanduser().resolve()
    state_path = rdir / "run_state.json"
    if not state_path.is_file():
        return None
    try:
        loaded = strict_json_loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError, HarnessError) as exc:
        raise HarnessError(f"Corrupted run_state.json at {state_path}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise HarnessError(f"run_state.json must contain a JSON object: {state_path}")
    return loaded


def has_gate_enforcement(run_dir: Path | str, gate_id: str = DEFAULT_STAGE_GATE_ID) -> bool:
    """Returns True if any gate file exists in run_dir or run_state.json requires gating."""
    rdir = Path(run_dir).expanduser().resolve()
    state = load_run_state_strict(rdir)
    if state is not None:
        if state.get("gate_required") is True:
            return True
        gates_map = state.get("gates")
        if isinstance(gates_map, dict) and gate_id in gates_map:
            return True
    gdir = gates_dir(rdir)
    if gdir.is_dir() and any(gdir.glob("*.json")):
        return True
    return False


def _compute_decision_hash(entry: Mapping[str, Any]) -> str:
    """Computes deterministic SHA-256 over the canonical decision payload."""
    ov = entry.get("overrides")
    return hash_canonical_json({
        "action": str(entry.get("action") or entry.get("decision") or "").strip().lower(),
        "decided_by": entry.get("decided_by"),
        "decided_at": entry.get("decided_at"),
        "stage1_artifact_sha256": entry.get("stage1_artifact_sha256"),
        "config_sha256": entry.get("config_sha256"),
        "note": "" if entry.get("note") is None else str(entry.get("note")),
        "overrides": dict(ov) if isinstance(ov, Mapping) else None,
    })


def _mirror_gate_to_run_state(run_dir: Path, gate: Mapping[str, Any]) -> Path:
    """Mirrors gate state, decision_hash, and `gate_required=True` into `<run_dir>/run_state.json`."""
    state = load_run_state_strict(run_dir) or {}
    now = _utc_now_iso()
    state.setdefault("schema_version", __version__)
    state.setdefault("created_at", now)
    state["updated_at"] = now
    state["run_dir"] = str(run_dir)
    state.setdefault("pipeline", gate["pipeline"])
    if gate.get("run_id"):
        state["run_id"] = gate["run_id"]
    state["gate_required"] = True

    gates_map = state.get("gates")
    if not isinstance(gates_map, dict):
        gates_map = {}
    mirrored = dict(gate)
    history = gate.get("decision_history")
    if isinstance(history, list) and history and isinstance(history[-1], Mapping):
        dec_hash = history[-1].get("decision_hash") or _compute_decision_hash(history[-1])
        mirrored["decision_hash"] = dec_hash
    gates_map[str(gate["gate_id"])] = mirrored
    state["gates"] = gates_map
    state["latest_gate_id"] = str(gate["gate_id"])
    state["latest_gate_status"] = str(gate["status"])
    state["gate_approved"] = gate["status"] == "approved"

    if gate["status"] == "pending":
        state["status"] = "awaiting_gate"
    elif gate["status"] == "approved":
        state["status"] = "gate_approved"
    elif gate["status"] == "rejected":
        state["status"] = "gate_rejected"

    return atomic_write_json(run_dir / "run_state.json", state)


def update_run_state_status(
    run_dir: Path | str,
    status: str,
    extra: Optional[Mapping[str, Any]] = None,
) -> Path:
    """Updates `<run_dir>/run_state.json` top-level status while preserving mirrored gates."""
    rdir = Path(run_dir).expanduser().resolve()
    state = load_run_state_strict(rdir) or {}
    now = _utc_now_iso()
    state.setdefault("schema_version", __version__)
    state.setdefault("created_at", now)
    state["updated_at"] = now
    state["run_dir"] = str(rdir)
    state["status"] = status
    if extra:
        for k, v in extra.items():
            state[k] = v
    return atomic_write_json(rdir / "run_state.json", state)


_VALID_SEVERITY_POLICIES = frozenset({"max", "upper_quartile"})


def validate_gate_overrides(
    overrides: Optional[Mapping[str, Any]],
    *,
    gate_id: str = DEFAULT_STAGE_GATE_ID,
) -> Optional[Dict[str, Any]]:
    """Sanitizes and strictly type-validates gate overrides BEFORE persisting or executing."""
    if overrides is None:
        return None
    if not isinstance(overrides, Mapping):
        raise HarnessError(f"Gate '{gate_id}' overrides must be a JSON object, got {type(overrides).__name__}.")
    clean_ov, _ = sanitize_json_value(dict(overrides), redact=False, source=f"gate {gate_id} overrides")
    if not isinstance(clean_ov, dict):
        raise HarnessError(f"Gate '{gate_id}' overrides must be a JSON object.")

    if "providers" in clean_ov and clean_ov["providers"] is not None:
        provs = clean_ov["providers"]
        if not isinstance(provs, list) or not provs or not all(isinstance(p, str) and p.strip() for p in provs):
            raise HarnessError(
                f"Gate '{gate_id}' override 'providers' must be a non-empty list of non-empty strings, got {provs!r}."
            )
        clean_ov["providers"] = [p.strip() for p in provs]

    if "severity_policy" in clean_ov and clean_ov["severity_policy"] is not None:
        sp = clean_ov["severity_policy"]
        if not isinstance(sp, str) or sp.strip() not in _VALID_SEVERITY_POLICIES:
            raise HarnessError(
                f"Gate '{gate_id}' override 'severity_policy' must be one of {sorted(_VALID_SEVERITY_POLICIES)}, got {sp!r}."
            )
        clean_ov["severity_policy"] = sp.strip()

    if "profile" in clean_ov and clean_ov["profile"] is not None:
        prof = clean_ov["profile"]
        if not isinstance(prof, str) or not prof.strip():
            raise HarnessError(f"Gate '{gate_id}' override 'profile' must be a non-empty string, got {prof!r}.")
        get_profile(prof.strip())
        clean_ov["profile"] = prof.strip()

    for str_key in ("goal_override", "persona_override"):
        if str_key in clean_ov and clean_ov[str_key] is not None:
            val = clean_ov[str_key]
            if not isinstance(val, str):
                raise HarnessError(
                    f"Gate '{gate_id}' override '{str_key}' must be a string, got {type(val).__name__}."
                )
            clean_ov[str_key] = val.strip()

    return clean_ov


def create_gate(
    run_dir: Path | str,
    *,
    gate_id: str = DEFAULT_STAGE_GATE_ID,
    pipeline: str,
    from_stage: str,
    to_stage: str,
    summary: str,
    metrics: Optional[Mapping[str, Any]] = None,
    stage_artifacts: Sequence[str | Path] = (),
    overrides: Optional[Mapping[str, Any]] = None,
    run_id: Optional[str] = None,
    stage1_artifact_sha256: Optional[str] = None,
    config_sha256: Optional[str] = None,
) -> Dict[str, Any]:
    """Creates a `pending` decision gate bound to run_id, Stage 1 SHA-256 & Stage 2 config_sha256."""
    rdir = Path(run_dir).expanduser().resolve()
    rdir.mkdir(parents=True, exist_ok=True)
    gid = _validate_gate_id(gate_id)
    validated_ov = validate_gate_overrides(overrides, gate_id=gid)

    record: Dict[str, Any] = {
        "gate_id": gid,
        "pipeline": str(pipeline).strip(),
        "from_stage": str(from_stage).strip(),
        "to_stage": str(to_stage).strip(),
        "status": "pending",
        "summary": str(summary).strip(),
        "metrics": dict(metrics or {}),
        "stage_artifacts": [str(a) for a in stage_artifacts if str(a).strip()],
        "created_at": _utc_now_iso(),
        "decided_at": None,
        "decided_by": None,
        "note": None,
        "overrides": validated_ov,
        "run_id": run_id,
        "stage1_artifact_sha256": stage1_artifact_sha256,
        "decision_history": [],
    }
    schema = _load_gate_schema()
    if "config_sha256" in (schema.get("properties") or {}):
        record["config_sha256"] = config_sha256
    validated = _validate_gate_record(record)
    with run_dir_lock(rdir):
        atomic_write_json(gate_file_path(rdir, gid), validated)
        _mirror_gate_to_run_state(rdir, validated)
    return validated


def load_gate(run_dir: Path | str, gate_id: str) -> Optional[Dict[str, Any]]:
    """Loads and validates a gate record if present, returning None if absent."""
    path = gate_file_path(run_dir, gate_id)
    if not path.is_file():
        return None
    try:
        raw = strict_json_loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError, HarnessError) as exc:
        raise HarnessError(f"Failed to read decision gate '{gate_id}' at {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise HarnessError(f"Decision gate file must contain a JSON object: {path}")
    return _validate_gate_record(raw, label=f"DecisionGate({gate_id})")


def get_gate(run_dir: Path | str, gate_id: str) -> Dict[str, Any]:
    """Loads a gate record or raises HarnessError if missing."""
    gate = load_gate(run_dir, gate_id)
    if gate is None:
        rdir = Path(run_dir).expanduser().resolve()
        available = [g["gate_id"] for g in list_gates(rdir)]
        hint = f" Available gates: {', '.join(available)}" if available else " No gates exist in this run directory."
        raise HarnessError(f"Decision gate '{gate_id}' not found in {rdir}.{hint}")
    return gate


def assert_gate_binding(
    gate: Mapping[str, Any],
    *,
    expected_pipeline: str,
    expected_run_id: Optional[str] = None,
    expected_stage1_sha256: Optional[str] = None,
    expected_config_sha256: Optional[str] = None,
    run_state: Optional[Mapping[str, Any]] = None,
) -> None:
    """
    Strictly verifies that a decision gate matches pipeline, run_id, Stage 1 artifact SHA-256,
    Stage 2 config_sha256, run_state.json mirror, and (when approved) a complete consistent
    decision_history trail (action, decided_by, decided_at, hashes, note, and overrides).
    """
    gid = str(gate.get("gate_id") or "")
    if str(gate.get("pipeline", "")) != expected_pipeline:
        raise HarnessError(
            f"Decision gate '{gid}' belongs to pipeline '{gate.get('pipeline')}', "
            f"not '{expected_pipeline}'."
        )
    if expected_run_id is not None and gate.get("run_id") is not None:
        if str(gate["run_id"]) != str(expected_run_id):
            raise HarnessError(
                f"Decision gate '{gid}' is bound to run_id '{gate['run_id']}', "
                f"which does not match current run_id '{expected_run_id}'."
            )

    if gate.get("overrides") is not None:
        validate_gate_overrides(gate.get("overrides"), gate_id=gid or DEFAULT_STAGE_GATE_ID)

    if gate.get("status") == "approved":
        decided_by = gate.get("decided_by")
        if not isinstance(decided_by, str) or not decided_by.strip():
            raise HarnessError(f"Approved gate '{gid}' is missing required non-empty decided_by.")
        decided_at = gate.get("decided_at")
        if not isinstance(decided_at, str) or not decided_at.strip():
            raise HarnessError(f"Approved gate '{gid}' is missing required non-empty decided_at.")

        bound_run_id = gate.get("run_id")
        if not isinstance(bound_run_id, str) or not bound_run_id.strip():
            raise HarnessError(
                f"Approved gate '{gid}' is missing required non-null run_id binding."
            )
        if expected_run_id is not None and bound_run_id != str(expected_run_id):
            raise HarnessError(
                f"Approved gate '{gid}' run_id '{bound_run_id}' does not match '{expected_run_id}'."
            )

        bound_sha = gate.get("stage1_artifact_sha256")
        if not isinstance(bound_sha, str) or not bound_sha.strip():
            raise HarnessError(
                f"Approved gate '{gid}' is missing required non-null stage1_artifact_sha256 binding."
            )
        if expected_stage1_sha256 is not None and bound_sha != str(expected_stage1_sha256):
            raise HarnessError(
                f"Approved gate '{gid}' is bound to stage1_artifact_sha256={bound_sha}, "
                f"but current Stage 1 artifact hash is {expected_stage1_sha256}. "
                "Stage 1 output changed after approval; re-review and re-approve required."
            )

        bound_cfg = gate.get("config_sha256")
        if expected_config_sha256 is not None:
            if not isinstance(bound_cfg, str) or not bound_cfg.strip():
                raise HarnessError(
                    f"Approved gate '{gid}' is missing required non-null config_sha256 binding."
                )
            if bound_cfg != str(expected_config_sha256):
                raise HarnessError(
                    f"Approved gate '{gid}' is bound to config_sha256={bound_cfg}, "
                    f"but current Stage 2 config hash is {expected_config_sha256}. "
                    "Stage 2 configuration changed after approval; re-review and re-approve required."
                )

        history = gate.get("decision_history")
        if not isinstance(history, list) or not history:
            raise HarnessError(
                f"Approved gate '{gid}' has empty or missing decision_history "
                "(manual status edits without an approval record are rejected)."
            )
        last = history[-1]
        if not isinstance(last, Mapping):
            raise HarnessError(f"Approved gate '{gid}' has malformed decision_history tail entry.")
        last_action = str(last.get("action") or last.get("decision") or "").strip().lower()
        if last_action != "approved":
            raise HarnessError(
                f"Approved gate '{gid}' final decision_history entry has action={last_action!r}, "
                "expected 'approved'."
            )
        if last.get("decided_by") != decided_by:
            raise HarnessError(
                f"Approved gate '{gid}' decided_by ({decided_by!r}) does not match final decision_history entry ({last.get('decided_by')!r})."
            )
        if last.get("decided_at") != decided_at:
            raise HarnessError(
                f"Approved gate '{gid}' decided_at ({decided_at!r}) does not match final decision_history entry ({last.get('decided_at')!r})."
            )
        if last.get("stage1_artifact_sha256") != bound_sha:
            raise HarnessError(
                f"Approved gate '{gid}' decision_history stage1_artifact_sha256 ({last.get('stage1_artifact_sha256')!r}) "
                f"does not match gate binding ({bound_sha!r})."
            )
        if expected_config_sha256 is not None and last.get("config_sha256") != str(expected_config_sha256):
            raise HarnessError(
                f"Approved gate '{gid}' decision_history config_sha256 ({last.get('config_sha256')!r}) "
                f"does not match expected Stage 2 config ({expected_config_sha256!r})."
            )
        if "note" not in last:
            raise HarnessError(f"Approved gate '{gid}' final decision_history entry is missing 'note' binding.")
        gate_note_norm = "" if gate.get("note") is None else str(gate.get("note"))
        last_note_norm = "" if last.get("note") is None else str(last.get("note"))
        if last_note_norm != gate_note_norm:
            raise HarnessError(
                f"Approved gate '{gid}' note was modified after approval "
                f"(gate note {gate_note_norm!r} != history note {last_note_norm!r})."
            )
        last_ov = dict(last.get("overrides") or {}) if isinstance(last.get("overrides"), Mapping) else {}
        gate_ov = dict(gate.get("overrides") or {}) if isinstance(gate.get("overrides"), Mapping) else {}
        if last_ov != gate_ov:
            raise HarnessError(
                f"Approved gate '{gid}' overrides were modified after approval "
                "(gate overrides do not match final decision_history entry)."
            )

        expected_dec_hash = _compute_decision_hash(last)
        recorded_dec_hash = last.get("decision_hash")
        if not isinstance(recorded_dec_hash, str) or recorded_dec_hash != expected_dec_hash:
            raise HarnessError(
                f"Approved gate '{gid}' decision_hash mismatch in decision_history "
                f"(recorded={recorded_dec_hash!r}, computed={expected_dec_hash!r})."
            )

        if run_state is not None:
            if not isinstance(run_state, Mapping):
                raise HarnessError(f"Gate consistency failure: malformed run_state for approved gate '{gid}'.")
            rs_run_id = run_state.get("run_id")
            if not isinstance(rs_run_id, str) or not rs_run_id.strip():
                raise HarnessError(
                    f"Gate consistency failure: run_state.json is missing required non-empty run_id for gate '{gid}'."
                )
            if rs_run_id != bound_run_id or (expected_run_id is not None and rs_run_id != str(expected_run_id)):
                raise HarnessError(
                    f"Gate consistency failure: run_state.json run_id ({rs_run_id!r}) does not match "
                    f"approved gate '{gid}' run_id ({bound_run_id!r})."
                )
            rs_status = str(run_state.get("status") or "").strip().lower()
            if rs_status not in ("gate_approved", "completed"):
                raise HarnessError(
                    f"Gate consistency failure: run_state.json records status={rs_status!r}, "
                    f"expected 'gate_approved' or 'completed' for approved gate '{gid}'."
                )
            if run_state.get("gate_approved") is not True:
                raise HarnessError(
                    f"Gate consistency failure: run_state.json must record gate_approved=True for approved gate '{gid}', "
                    f"got {run_state.get('gate_approved')!r}."
                )
            rs_latest_id = run_state.get("latest_gate_id")
            rs_latest = str(run_state.get("latest_gate_status") or "").strip().lower()
            if (rs_latest_id in (None, "", gid) or "latest_gate_status" in run_state) and rs_latest != "approved":
                raise HarnessError(
                    f"Gate consistency failure: run_state.json records latest_gate_status={rs_latest!r} "
                    f"for gate '{gid}', expected 'approved'."
                )
            rs_gates = run_state.get("gates")
            if not isinstance(rs_gates, Mapping) or gid not in rs_gates or not isinstance(rs_gates[gid], Mapping):
                raise HarnessError(
                    f"Gate consistency failure: run_state.json is missing mirrored gate entry for '{gid}'."
                )
            rs_gate = rs_gates[gid]
            rs_g_status = str(rs_gate.get("status") or "").strip().lower()
            if rs_g_status != "approved":
                raise HarnessError(
                    f"Gate consistency failure: run_state.json mirrors gate '{gid}' as '{rs_g_status}', "
                    "which conflicts with gate file status='approved'."
                )
            rs_g_run_id = rs_gate.get("run_id")
            if rs_g_run_id is not None and str(rs_g_run_id) != bound_run_id:
                raise HarnessError(
                    f"Gate consistency failure: run_state.json mirrored gate '{gid}' run_id ({rs_g_run_id!r}) "
                    f"does not match gate run_id ({bound_run_id!r})."
                )
            rs_dec_hash = rs_gate.get("decision_hash")
            if not isinstance(rs_dec_hash, str) or rs_dec_hash != expected_dec_hash:
                raise HarnessError(
                    f"Gate consistency failure: run_state.json mirrored decision_hash ({rs_dec_hash!r}) "
                    f"does not match gate '{gid}' decision_hash ({expected_dec_hash!r})."
                )


def list_gates(run_dir: Path | str) -> List[Dict[str, Any]]:
    """Lists all decision gates in `<run_dir>/gates/` ordered by creation time then gate_id."""
    gdir = gates_dir(run_dir)
    if not gdir.is_dir():
        return []
    out: List[Dict[str, Any]] = []
    for fpath in sorted(gdir.glob("*.json")):
        if not fpath.is_file():
            continue
        try:
            raw = json.loads(fpath.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise HarnessError(f"Corrupt gate file {fpath}: {exc}") from exc
        if isinstance(raw, dict):
            out.append(_validate_gate_record(raw, label=f"DecisionGate({fpath.stem})"))
    out.sort(key=lambda g: (str(g.get("created_at", "")), str(g.get("gate_id", ""))))
    return out


def decide_gate(
    run_dir: Path | str,
    gate_id: str,
    *,
    decision: str,
    note: Optional[str] = None,
    decided_by: Optional[str] = None,
    overrides: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Marks a gate `approved` or `rejected`, appends to `decision_history`, and mirrors to run_state.json."""
    dec = (decision or "").strip().lower()
    if dec not in ("approved", "rejected"):
        raise HarnessError(f"Gate decision must be 'approved' or 'rejected', got {decision!r}")

    rdir = Path(run_dir).expanduser().resolve()
    actor = (decided_by or "").strip()
    if not actor:
        try:
            actor = getpass.getuser() or "operator"
        except Exception:
            actor = "operator"

    with run_dir_lock(rdir):
        gate = get_gate(rdir, gate_id)
        now = _utc_now_iso()
        updated = dict(gate)
        if overrides is not None:
            merged_ov = dict(updated.get("overrides") or {})
            merged_ov.update(dict(overrides))
            updated["overrides"] = validate_gate_overrides(merged_ov, gate_id=gate_id)
        elif updated.get("overrides") is not None:
            updated["overrides"] = validate_gate_overrides(updated.get("overrides"), gate_id=gate_id)

        if note is not None and str(note).strip():
            clean_note, _ = sanitize_text(str(note), redact=False, source=f"gate {gate_id} note")
            effective_note = clean_note
        else:
            effective_note = ""

        history = list(updated.get("decision_history") or [])
        history_entry: Dict[str, Any] = {
            "action": dec,
            "decision": dec,
            "decided_at": now,
            "decided_by": actor,
            "note": effective_note,
            "overrides": dict(updated["overrides"]) if updated.get("overrides") is not None else None,
            "stage1_artifact_sha256": updated.get("stage1_artifact_sha256"),
            "config_sha256": updated.get("config_sha256"),
        }
        history_entry["decision_hash"] = _compute_decision_hash(history_entry)
        history.append(history_entry)

        updated["status"] = dec
        updated["decided_at"] = now
        updated["decided_by"] = actor
        updated["note"] = effective_note
        updated["decision_history"] = history

        validated = _validate_gate_record(updated, label=f"DecisionGate({gate_id})")
        gpath = gate_file_path(rdir, gate_id)
        prev_gate_text: Optional[str] = gpath.read_text(encoding="utf-8") if gpath.is_file() else None
        atomic_write_json(gpath, validated)
        try:
            _mirror_gate_to_run_state(rdir, validated)
        except OSError:
            if prev_gate_text is not None:
                try:
                    atomic_write_text(gpath, prev_gate_text)
                except OSError:
                    pass
            raise
        write_gate_summary_md(rdir, validated)
    return validated


def approve_gate(
    run_dir: Path | str,
    gate_id: str,
    *,
    note: Optional[str] = None,
    decided_by: Optional[str] = None,
    overrides: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Approves a pipeline decision gate."""
    return decide_gate(
        run_dir,
        gate_id,
        decision="approved",
        note=note,
        decided_by=decided_by,
        overrides=overrides,
    )


def reject_gate(
    run_dir: Path | str,
    gate_id: str,
    *,
    note: Optional[str] = None,
    decided_by: Optional[str] = None,
) -> Dict[str, Any]:
    """Rejects a pipeline decision gate."""
    return decide_gate(
        run_dir,
        gate_id,
        decision="rejected",
        note=note,
        decided_by=decided_by,
    )


def write_gate_summary_md(
    run_dir: Path | str,
    gate: Mapping[str, Any],
    *,
    resume_command: Optional[str] = None,
) -> Path:
    """Writes a clear operator-facing `gate_summary.md` in `run_dir`."""
    rdir = Path(run_dir).expanduser().resolve()
    gid = str(gate["gate_id"])
    status = str(gate["status"]).upper()
    metrics = gate.get("metrics") or {}
    artifacts = gate.get("stage_artifacts") or []

    metrics_lines = (
        "\n".join(f"- **{k}:** `{json.dumps(v, ensure_ascii=False)}`" for k, v in metrics.items())
        if metrics
        else "- (none)"
    )
    art_lines = "\n".join(f"- `{a}`" for a in artifacts) if artifacts else "- (none)"

    default_resume = f'python -X utf8 -m dsuite pipeline {gate["pipeline"]} --out-dir "{rdir}" --resume'
    resume_cmd = resume_command or default_resume

    lines = [
        f"# Decision Gate Summary: `{gid}`",
        "",
        f"- **Pipeline:** `{gate['pipeline']}`",
        f"- **Transition:** `{gate['from_stage']}` -> `{gate['to_stage']}`",
        f"- **Status:** **{status}**",
        f"- **Created At:** `{gate['created_at']}`",
    ]
    if gate.get("run_id"):
        lines.append(f"- **Run ID:** `{gate['run_id']}`")
    if gate.get("stage1_artifact_sha256"):
        lines.append(f"- **Stage 1 SHA-256:** `{gate['stage1_artifact_sha256']}`")
    if gate.get("decided_at"):
        lines.append(f"- **Decided At:** `{gate['decided_at']}` by `{gate.get('decided_by') or 'operator'}`")
    if gate.get("note"):
        lines.append(f"- **Note:** {gate['note']}")

    lines.extend([
        "",
        "## Stage 1 Review Summary",
        "",
        str(gate.get("summary", "")),
        "",
        "## Deterministic Metrics",
        "",
        metrics_lines,
        "",
        "## Stage 1 Artifacts to Inspect",
        "",
        art_lines,
        "",
        "## Operator Actions",
        "",
        "### Approve & Resume",
        "```powershell",
        f'python -X utf8 -m dsuite gate approve "{rdir}" {gid} --note "Reviewed Stage 1; proceed"',
        resume_cmd,
        "```",
        "",
        "### Or Reject",
        "```powershell",
        f'python -X utf8 -m dsuite gate reject "{rdir}" {gid} --note "Revise upstream draft first"',
        "```",
        "",
    ])
    return atomic_write_text(rdir / "gate_summary.md", "\n".join(lines))


def format_gate_text(gate: Mapping[str, Any]) -> str:
    """Formats a single gate record for clean plain-text CLI display."""
    lines = [
        f"Gate:       {gate['gate_id']}",
        f"Pipeline:   {gate['pipeline']} ({gate['from_stage']} -> {gate['to_stage']})",
        f"Status:     {str(gate['status']).upper()}",
        f"Created:    {gate['created_at']}",
    ]
    if gate.get("run_id"):
        lines.append(f"Run ID:     {gate['run_id']}")
    if gate.get("stage1_artifact_sha256"):
        lines.append(f"Stage1 SHA: {gate['stage1_artifact_sha256']}")
    if gate.get("decided_at"):
        lines.append(f"Decided:    {gate['decided_at']} by {gate.get('decided_by') or 'operator'}")
    if gate.get("note"):
        lines.append(f"Note:       {gate['note']}")
    lines.append(f"Summary:    {gate['summary']}")
    metrics = gate.get("metrics") or {}
    if metrics:
        lines.append("Metrics:")
        for k, v in metrics.items():
            lines.append(f"  - {k}: {json.dumps(v, ensure_ascii=False)}")
    artifacts = gate.get("stage_artifacts") or []
    if artifacts:
        lines.append("Artifacts:")
        for a in artifacts:
            lines.append(f"  - {a}")
    hist = gate.get("decision_history") or []
    if hist:
        lines.append(f"History:    {len(hist)} decision(s) recorded")
    return "\n".join(lines)


def format_gate_list_text(gates: Sequence[Mapping[str, Any]], run_dir: Path | str) -> str:
    """Formats all gates in a run directory for plain-text CLI display."""
    rdir = Path(run_dir).expanduser().resolve()
    if not gates:
        return f"No decision gates found in: {rdir}"
    lines = [f"Decision gates in {rdir} ({len(gates)}):"]
    for g in gates:
        decided = f" by {g['decided_by']}" if g.get("decided_by") else ""
        lines.append(
            f"  - {g['gate_id']:<20} [{str(g['status']).upper():<8}] "
            f"{g['pipeline']} ({g['from_stage']} -> {g['to_stage']}){decided}"
        )
    return "\n".join(lines)


__all__ = [
    "GATE_STATUSES",
    "DEFAULT_STAGE_GATE_ID",
    "run_dir_lock",
    "gates_dir",
    "gate_file_path",
    "load_run_state_strict",
    "has_gate_enforcement",
    "validate_gate_overrides",
    "assert_gate_binding",
    "create_gate",
    "load_gate",
    "get_gate",
    "list_gates",
    "decide_gate",
    "approve_gate",
    "reject_gate",
    "update_run_state_status",
    "write_gate_summary_md",
    "format_gate_text",
    "format_gate_list_text",
]
