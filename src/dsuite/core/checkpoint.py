#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Checkpointing, Run Metadata, Blind Maps, and Longitudinal Snapshot Diffs (v2.1.0 hardened).

Provides:
- Atomic JSON/text persistence (`tmp + os.replace`, strict `allow_nan=False`)
- Path-traversal-safe `validate_item_id()` + collision-free hash-suffixed checkpoint slugs
  (`<slug>_<sha8>`) so non-ASCII / Hangul IDs (`자문` vs `심사`) never collide
- Run-bound checkpoints storing `run_id`, `item_id`, `stage`, `input_hash`, `config_hash`
  with strict mismatch rejection and refusal of silent stale checkpoint reuse
- Neutral default state root (`~/.dsuite`, configurable via `DSUITE_STATE_DIR`)
- Longitudinal `history/` snapshot storage and `diff_snapshots(prev, curr)`
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from dsuite.core.isolation import HarnessError


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_stamp() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def hash_canonical_json(data: Any) -> str:
    """Returns deterministic SHA-256 hex digest of a JSON-serializable object."""
    encoded = json.dumps(
        data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_item_id(item_id: str, *, label: str = "item_id") -> str:
    """Rejects path traversal, path separators, null bytes, or control characters in IDs."""
    if not isinstance(item_id, str):
        raise HarnessError(f"{label} must be a string, got {type(item_id).__name__}")
    raw = item_id.strip()
    if not raw:
        raise HarnessError(f"{label} must be non-empty.")
    if "\x00" in raw or "/" in raw or "\\" in raw or ".." in raw:
        raise HarnessError(f"Unsafe {label} rejected (path traversal / separator / null byte): {item_id!r}")
    if any(ord(ch) < 32 for ch in raw):
        raise HarnessError(f"Unsafe {label} rejected (control character): {item_id!r}")
    return raw


def _safe_slug(text: str, max_len: int = 40, *, with_hash: bool = True) -> str:
    """Creates a filesystem-safe slug, appending an 8-char SHA-256 suffix by default to avoid collisions."""
    raw = str(text or "").strip()
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", raw).strip("_.-")
    base = (cleaned or "item")[:max_len]
    if not with_hash:
        return base
    sha8 = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
    return f"{base}_{sha8}"


def atomic_write_text(path: Path | str, content: str, encoding: str = "utf-8") -> Path:
    """Writes text atomically via a same-directory temporary file + os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as fh:
            fh.write(content)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(str(tmp_path), str(target))
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target


def atomic_write_json(path: Path | str, data: Any) -> Path:
    """Writes strict formatted UTF-8 JSON atomically (rejecting NaN/Infinity)."""
    return atomic_write_text(
        path,
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
    )


def get_state_root() -> Path:
    """Returns the runtime state root (`~/.dsuite` by default, configurable via `DSUITE_STATE_DIR`)."""
    override = os.environ.get("DSUITE_STATE_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return (Path.home() / ".dsuite").resolve()


def make_run_dir(
    method: str,
    run_dir: Optional[Path | str] = None,
    slug: Optional[str] = None,
) -> Path:
    """Creates and returns a run directory under explicit path or DSUITE_STATE_DIR/runs."""
    if run_dir is not None:
        out = Path(run_dir).expanduser().resolve()
    else:
        parts = [_safe_slug(method, 24, with_hash=False)]
        if slug:
            parts.append(_safe_slug(slug, 24, with_hash=True))
        parts.append(_utc_stamp())
        out = get_state_root() / "runs" / "_".join(parts)
    out.mkdir(parents=True, exist_ok=True)
    return out


class RunCheckpoint:
    """Manages run-bound per-expert checkpoints, run_meta.json, blind_map.json, and history snapshots."""

    def __init__(self, run_dir: Path | str) -> None:
        self.run_dir = Path(run_dir).expanduser().resolve()
        self.run_dir.mkdir(parents=True, exist_ok=True)

    @property
    def meta_path(self) -> Path:
        return self.run_dir / "run_meta.json"

    @property
    def blind_map_path(self) -> Path:
        return self.run_dir / "blind_map.json"

    @property
    def history_dir(self) -> Path:
        return self.run_dir / "history"

    # -- run_meta.json -------------------------------------------------------

    def load_meta(self, *, strict: bool = False) -> Optional[Dict[str, Any]]:
        if not self.meta_path.is_file():
            return None
        try:
            data = json.loads(self.meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            if strict:
                raise HarnessError(f"Corrupted run_meta.json at {self.meta_path}: {exc}") from exc
            return None
        if not isinstance(data, dict):
            if strict:
                raise HarnessError(f"run_meta.json must contain a JSON object: {self.meta_path}")
            return None
        return data

    def has_existing_checkpoints(self) -> bool:
        """Returns True if any `.done.json` checkpoint file already exists in run_dir."""
        return any(self.run_dir.glob("*.done.json"))

    def assert_fresh_run_dir(self) -> None:
        """Refuses silent reuse of stale checkpoints when starting a non-resumed run."""
        if self.has_existing_checkpoints():
            raise HarnessError(
                f"Target run_dir already contains checkpoints from a prior run: {self.run_dir}. "
                "Pass --resume to continue that run or specify a clean --run-dir."
            )

    def init_meta(
        self,
        method: str,
        config: Optional[Dict[str, Any]] = None,
        resumed: bool = False,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Initializes or updates run_meta.json atomically with stable run_id and config_hash."""
        now = _utc_now_iso()
        existing = self.load_meta(strict=resumed) or {}
        meta: Dict[str, Any] = dict(existing)
        meta.setdefault("schema_version", "2.1.0")
        meta.setdefault("run_id", f"run_{uuid.uuid4().hex[:16]}")
        meta.setdefault("created_at", now)
        meta["updated_at"] = now
        meta["method"] = method
        meta["run_dir"] = str(self.run_dir)
        meta["status"] = meta.get("status", "running")
        if config is not None:
            meta["config"] = config
            meta["config_hash"] = hash_canonical_json(config)
        elif "config" in meta and "config_hash" not in meta:
            meta["config_hash"] = hash_canonical_json(meta["config"])
        if resumed:
            meta["resumed_count"] = int(meta.get("resumed_count", 0)) + 1
            meta["last_resumed_at"] = now
        else:
            meta.setdefault("resumed_count", 0)
        if extra:
            meta.update(extra)
        atomic_write_json(self.meta_path, meta)
        return meta

    def update_meta(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        meta = self.load_meta() or {
            "schema_version": "2.1.0",
            "run_id": f"run_{uuid.uuid4().hex[:16]}",
            "created_at": _utc_now_iso(),
            "run_dir": str(self.run_dir),
        }
        meta.update(updates)
        meta["updated_at"] = _utc_now_iso()
        atomic_write_json(self.meta_path, meta)
        return meta

    # -- blind_map.json ------------------------------------------------------

    def save_blind_map(self, blind_map: Dict[str, str], metadata: Optional[Dict[str, Any]] = None) -> Path:
        payload: Dict[str, Any] = {
            "saved_at": _utc_now_iso(),
            "blind_to_expert": dict(blind_map),
            "expert_to_blind": {v: k for k, v in blind_map.items()},
        }
        if metadata:
            payload["metadata"] = metadata
        return atomic_write_json(self.blind_map_path, payload)

    def load_blind_map(self) -> Optional[Dict[str, str]]:
        if not self.blind_map_path.is_file():
            return None
        try:
            data = json.loads(self.blind_map_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if isinstance(data, dict):
            mapping = data.get("blind_to_expert")
            if isinstance(mapping, dict):
                return {str(k): str(v) for k, v in mapping.items()}
            if all(isinstance(v, str) for v in data.values()):
                return {str(k): str(v) for k, v in data.items()}
        return None

    # -- per-expert checkpoints (<stage>_<slug>_<sha8>.done.json) ------------

    def checkpoint_path(self, item_id: str, stage: str = "round1") -> Path:
        valid_stage = validate_item_id(stage, label="stage")
        valid_id = validate_item_id(item_id, label="item_id")
        safe_stage = _safe_slug(valid_stage, 32, with_hash=False)
        safe_id = _safe_slug(valid_id, 48, with_hash=True)
        path = (self.run_dir / f"{safe_stage}_{safe_id}.done.json").resolve()
        if path.parent != self.run_dir:
            raise HarnessError(f"Checkpoint path escaped run_dir: {path}")
        return path

    def failed_path(self, item_id: str, stage: str = "round1") -> Path:
        valid_stage = validate_item_id(stage, label="stage")
        valid_id = validate_item_id(item_id, label="item_id")
        safe_stage = _safe_slug(valid_stage, 32, with_hash=False)
        safe_id = _safe_slug(valid_id, 48, with_hash=True)
        path = (self.run_dir / f"{safe_stage}_{safe_id}.failed.json").resolve()
        if path.parent != self.run_dir:
            raise HarnessError(f"Checkpoint failure path escaped run_dir: {path}")
        return path

    def output_artifact_path(self, item_id: str, stage: str = "round1", ext: str = ".md") -> Path:
        """Collision-free, traversal-safe artifact path matching checkpoint slugging."""
        valid_stage = validate_item_id(stage, label="stage")
        valid_id = validate_item_id(item_id, label="item_id")
        safe_stage = _safe_slug(valid_stage, 32, with_hash=False)
        safe_id = _safe_slug(valid_id, 48, with_hash=True)
        path = (self.run_dir / f"{safe_stage}_{safe_id}{ext}").resolve()
        if path.parent != self.run_dir:
            raise HarnessError(f"Artifact path escaped run_dir: {path}")
        return path

    def load_done(
        self,
        item_id: str,
        stage: str = "round1",
        *,
        expected_run_id: Optional[str] = None,
        expected_input_hash: Optional[str] = None,
        expected_config_hash: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        path = self.checkpoint_path(item_id, stage=stage)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict) or data.get("status") != "ok":
            return None
        if data.get("item_id") != item_id or data.get("stage") != stage:
            return None
        if expected_run_id is not None and data.get("run_id") != expected_run_id:
            return None
        if expected_input_hash is not None and data.get("input_hash") != expected_input_hash:
            return None
        if expected_config_hash is not None and data.get("config_hash") != expected_config_hash:
            return None
        return data

    def is_done(
        self,
        item_id: str,
        stage: str = "round1",
        *,
        expected_run_id: Optional[str] = None,
        expected_input_hash: Optional[str] = None,
        expected_config_hash: Optional[str] = None,
    ) -> bool:
        return (
            self.load_done(
                item_id,
                stage=stage,
                expected_run_id=expected_run_id,
                expected_input_hash=expected_input_hash,
                expected_config_hash=expected_config_hash,
            )
            is not None
        )

    def mark_done(
        self,
        item_id: str,
        payload: Dict[str, Any],
        stage: str = "round1",
        *,
        run_id: Optional[str] = None,
        input_hash: Optional[str] = None,
        config_hash: Optional[str] = None,
    ) -> Path:
        valid_id = validate_item_id(item_id, label="item_id")
        valid_stage = validate_item_id(stage, label="stage")
        meta = self.load_meta() or {}
        record = {
            "status": "ok",
            "run_id": run_id if run_id is not None else meta.get("run_id"),
            "stage": valid_stage,
            "item_id": valid_id,
            "input_hash": input_hash,
            "config_hash": config_hash if config_hash is not None else meta.get("config_hash"),
            "completed_at": _utc_now_iso(),
            "payload": payload,
        }
        fail_file = self.failed_path(valid_id, stage=valid_stage)
        if fail_file.exists():
            try:
                fail_file.unlink()
            except OSError:
                pass
        return atomic_write_json(self.checkpoint_path(valid_id, stage=valid_stage), record)

    def mark_failed(
        self,
        item_id: str,
        error: str,
        stage: str = "round1",
        extra: Optional[Dict[str, Any]] = None,
    ) -> Path:
        valid_id = validate_item_id(item_id, label="item_id")
        valid_stage = validate_item_id(stage, label="stage")
        meta = self.load_meta() or {}
        record: Dict[str, Any] = {
            "status": "failed",
            "run_id": meta.get("run_id"),
            "stage": valid_stage,
            "item_id": valid_id,
            "failed_at": _utc_now_iso(),
            "error": error,
        }
        if extra:
            record.update(extra)
        return atomic_write_json(self.failed_path(valid_id, stage=valid_stage), record)

    def completed_ids(
        self,
        item_ids: Sequence[str],
        stage: str = "round1",
        *,
        expected_run_id: Optional[str] = None,
        expected_input_hash: Optional[str] = None,
        expected_config_hash: Optional[str] = None,
    ) -> List[str]:
        return [
            iid
            for iid in item_ids
            if self.is_done(
                iid,
                stage=stage,
                expected_run_id=expected_run_id,
                expected_input_hash=expected_input_hash,
                expected_config_hash=expected_config_hash,
            )
        ]

    def pending_ids(
        self,
        item_ids: Sequence[str],
        stage: str = "round1",
        *,
        expected_run_id: Optional[str] = None,
        expected_input_hash: Optional[str] = None,
        expected_config_hash: Optional[str] = None,
    ) -> List[str]:
        return [
            iid
            for iid in item_ids
            if not self.is_done(
                iid,
                stage=stage,
                expected_run_id=expected_run_id,
                expected_input_hash=expected_input_hash,
                expected_config_hash=expected_config_hash,
            )
        ]

    # -- longitudinal history/ snapshots -------------------------------------

    def save_snapshot(
        self,
        snapshot: Dict[str, Any],
        label: Optional[str] = None,
        history_root: Optional[Path | str] = None,
    ) -> Path:
        """Persists a longitudinal snapshot into history/ with monotonic numbering."""
        hdir = Path(history_root).expanduser().resolve() if history_root else self.history_dir
        hdir.mkdir(parents=True, exist_ok=True)
        existing = self.list_snapshots(history_root=hdir)
        seq = len(existing) + 1
        tag = f"_{_safe_slug(label, 24, with_hash=False)}" if label else ""
        filename = f"{seq:04d}_{_utc_stamp()}{tag}.json"
        out = hdir / filename
        enriched = dict(snapshot)
        enriched.setdefault("snapshot_seq", seq)
        enriched.setdefault("snapshot_at", _utc_now_iso())
        atomic_write_json(out, enriched)
        return out

    def list_snapshots(self, history_root: Optional[Path | str] = None) -> List[Path]:
        hdir = Path(history_root).expanduser().resolve() if history_root else self.history_dir
        if not hdir.is_dir():
            return []
        return sorted(p for p in hdir.glob("*.json") if p.is_file())

    def load_latest_snapshot(
        self,
        history_root: Optional[Path | str] = None,
        offset: int = 0,
    ) -> Optional[Dict[str, Any]]:
        """Loads latest snapshot (offset=0) or previous snapshot (offset=1)."""
        snaps = self.list_snapshots(history_root=history_root)
        idx = len(snaps) - 1 - offset
        if idx < 0 or idx >= len(snaps):
            return None
        try:
            data = json.loads(snaps[idx].read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, json.JSONDecodeError):
            return None


# ============================================================================
# Longitudinal Snapshot Comparison
# ============================================================================

def _normalize_item_key(item: Any, key_field: str) -> str:
    if isinstance(item, dict):
        for candidate in (key_field, "id", "failure_mode", "title", "name", "summary", "cause"):
            val = item.get(candidate)
            if isinstance(val, str) and val.strip():
                return val.strip().lower()
        return json.dumps(item, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return str(item).strip().lower()


def _extract_item_list(snapshot: Mapping[str, Any]) -> Tuple[str, List[Any]]:
    for field in ("failure_modes", "findings", "risks", "obituaries", "items", "rows", "verdicts"):
        val = snapshot.get(field)
        if isinstance(val, list):
            return field, val
    return "items", []


def _extract_metrics(snapshot: Mapping[str, Any]) -> Dict[str, float]:
    out: Dict[str, float] = {}
    metrics = snapshot.get("metrics")
    if isinstance(metrics, dict):
        for k, v in metrics.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[k] = float(v)
    scores = snapshot.get("scores")
    if isinstance(scores, dict):
        for k, v in scores.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[f"score.{k}"] = float(v)
    for k in ("cr", "kendall_w", "high_count", "medium_count", "low_count", "total_findings"):
        v = snapshot.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[k] = float(v)
    return out


def diff_snapshots(
    prev: Optional[Dict[str, Any]],
    curr: Dict[str, Any],
    key_field: str = "id",
) -> Dict[str, Any]:
    """Computes a structured longitudinal diff between two risk/decision snapshots."""
    if prev is None:
        field_name, curr_items = _extract_item_list(curr)
        return {
            "is_first_snapshot": True,
            "collection_field": field_name,
            "added": curr_items,
            "removed": [],
            "persisted": [],
            "changed": [],
            "metric_deltas": {},
            "wysiati_added": list(curr.get("wysiati", [])) if isinstance(curr.get("wysiati"), list) else [],
            "wysiati_resolved": [],
            "summary": [f"Baseline snapshot recorded with {len(curr_items)} {field_name}."],
        }

    prev_field, prev_items = _extract_item_list(prev)
    curr_field, curr_items = _extract_item_list(curr)
    field_name = curr_field or prev_field

    prev_map: Dict[str, Any] = {_normalize_item_key(it, key_field): it for it in prev_items}
    curr_map: Dict[str, Any] = {_normalize_item_key(it, key_field): it for it in curr_items}

    added = [curr_map[k] for k in curr_map if k not in prev_map]
    removed = [prev_map[k] for k in prev_map if k not in curr_map]
    persisted_keys = [k for k in curr_map if k in prev_map]
    persisted = [curr_map[k] for k in persisted_keys]

    tracked_attrs = ("severity", "action_priority", "ap", "rpn", "confidence_level", "status", "likelihood")
    changed: List[Dict[str, Any]] = []
    for k in persisted_keys:
        old_it = prev_map[k]
        new_it = curr_map[k]
        if isinstance(old_it, dict) and isinstance(new_it, dict):
            diffs: Dict[str, Dict[str, Any]] = {}
            for attr in tracked_attrs:
                if attr in old_it or attr in new_it:
                    if old_it.get(attr) != new_it.get(attr):
                        diffs[attr] = {"before": old_it.get(attr), "after": new_it.get(attr)}
            if diffs:
                changed.append({"key": k, "changes": diffs})

    prev_metrics = _extract_metrics(prev)
    curr_metrics = _extract_metrics(curr)
    metric_deltas: Dict[str, Dict[str, float]] = {}
    for mk in sorted(set(prev_metrics.keys()) | set(curr_metrics.keys())):
        if mk in prev_metrics and mk in curr_metrics:
            delta = round(curr_metrics[mk] - prev_metrics[mk], 4)
            metric_deltas[mk] = {
                "before": prev_metrics[mk],
                "after": curr_metrics[mk],
                "delta": delta,
            }

    prev_w = set(prev.get("wysiati", [])) if isinstance(prev.get("wysiati"), list) else set()
    curr_w = set(curr.get("wysiati", [])) if isinstance(curr.get("wysiati"), list) else set()
    wysiati_added = sorted(curr_w - prev_w)
    wysiati_resolved = sorted(prev_w - curr_w)

    summary = [
        f"Compared {field_name}: +{len(added)} added, -{len(removed)} resolved/removed, "
        f"{len(persisted)} persisted ({len(changed)} attribute shifts)."
    ]
    if wysiati_added:
        summary.append(f"New WYSIATI blind spots surfaced: {len(wysiati_added)}.")
    if wysiati_resolved:
        summary.append(f"Prior WYSIATI blind spots addressed: {len(wysiati_resolved)}.")

    return {
        "is_first_snapshot": False,
        "collection_field": field_name,
        "added": added,
        "removed": removed,
        "persisted": persisted,
        "changed": changed,
        "metric_deltas": metric_deltas,
        "wysiati_added": wysiati_added,
        "wysiati_resolved": wysiati_resolved,
        "summary": summary,
    }
