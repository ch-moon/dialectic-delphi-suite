"""Deterministic programmable MockProvider with schema-conforming payload synthesis."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from dsuite.core.isolation import HarnessError, scrub_env
from dsuite.core.schemas import extract_json_payload, validate_payload
from dsuite.providers.base import (
    BuiltCommand,
    DetectionInfo,
    ProviderAdapter,
    ProviderCapabilities,
    ProviderRequest,
    ProviderResponse,
)

MockReply = Union[str, Dict[str, Any], ProviderResponse, Exception]
MockHandler = Callable[[ProviderRequest], MockReply]


def _synth_value(schema: Dict[str, Any], key_hint: str = "field", depth: int = 0) -> Any:
    """Recursively synthesize a deterministic value satisfying a JSON Schema node."""
    if depth > 8:
        return "mock_value"

    if "const" in schema:
        return schema["const"]

    if "enum" in schema and isinstance(schema["enum"], list) and schema["enum"]:
        return schema["enum"][0]

    declared = schema.get("type")
    if isinstance(declared, list):
        non_null = [t for t in declared if t != "null"]
        chosen = non_null[0] if non_null else "null"
    else:
        chosen = declared

    if chosen is None:
        if "properties" in schema:
            chosen = "object"
        elif "items" in schema:
            chosen = "array"
        else:
            chosen = "string"

    if chosen == "null":
        return None

    if chosen == "boolean":
        return True

    if chosen == "integer":
        lo = schema.get("minimum")
        hi = schema.get("maximum")
        if "exclusiveMinimum" in schema and isinstance(schema["exclusiveMinimum"], (int, float)):
            ex_lo = int(schema["exclusiveMinimum"]) + 1
            lo = ex_lo if lo is None else max(int(lo), ex_lo)
        if "exclusiveMaximum" in schema and isinstance(schema["exclusiveMaximum"], (int, float)):
            ex_hi = int(schema["exclusiveMaximum"]) - 1
            hi = ex_hi if hi is None else min(int(hi), ex_hi)
        if lo is not None and hi is not None:
            return int((int(lo) + int(hi)) // 2)
        if lo is not None:
            return int(lo)
        if hi is not None:
            return int(hi)
        return 5

    if chosen == "number":
        lo = schema.get("minimum")
        hi = schema.get("maximum")
        if "exclusiveMinimum" in schema and isinstance(schema["exclusiveMinimum"], (int, float)):
            ex_lo = float(schema["exclusiveMinimum"]) + 0.5
            lo = ex_lo if lo is None else max(float(lo), ex_lo)
        if "exclusiveMaximum" in schema and isinstance(schema["exclusiveMaximum"], (int, float)):
            ex_hi = float(schema["exclusiveMaximum"]) - 0.5
            hi = ex_hi if hi is None else min(float(hi), ex_hi)
        if lo is not None and hi is not None:
            return round((float(lo) + float(hi)) / 2.0, 2)
        if lo is not None:
            return float(lo)
        if hi is not None:
            return float(hi)
        return 5.0

    if chosen == "string":
        min_len = int(schema.get("minLength") or 0)
        max_len = schema.get("maxLength")
        base = f"mock_{key_hint}"
        if "id" in key_hint.lower():
            base = "M-01"
        elif "timestamp" in key_hint.lower() or key_hint.endswith("_at"):
            base = "2026-12-28T00:00:00Z"
        elif "wysiati" in key_hint.lower():
            base = "Mock synthesis note: verify unseen operational constraints offline."
        if len(base) < min_len:
            base = (base + " " + ("detail " * ((min_len // 7) + 2)))[: max(min_len, len(base))]
        if isinstance(max_len, int) and len(base) > max_len:
            base = base[:max_len]
        return base

    if chosen == "array":
        min_items = int(schema.get("minItems") or 1)
        max_items = schema.get("maxItems")
        count = max(1, min_items)
        if isinstance(max_items, int):
            count = min(count, max_items)
        item_schema = schema.get("items")
        if not isinstance(item_schema, dict):
            return [f"mock_{key_hint}_{i + 1}" for i in range(count)]
        out: List[Any] = []
        for idx in range(count):
            val = _synth_value(item_schema, key_hint=f"{key_hint}_{idx + 1}", depth=depth + 1)
            if schema.get("uniqueItems") and isinstance(val, str):
                val = f"{val}_{idx + 1}"
                max_len = item_schema.get("maxLength")
                if isinstance(max_len, int) and len(val) > max_len:
                    val = val[:max_len]
            out.append(val)
        return out

    if chosen == "object":
        props = schema.get("properties") or {}
        req_keys = list(schema.get("required") or [])
        obj: Dict[str, Any] = {}
        for k in req_keys:
            sub = props.get(k, {"type": "string"})
            obj[k] = _synth_value(sub, key_hint=k, depth=depth + 1)
        if not obj and props:
            for k, sub in props.items():
                obj[k] = _synth_value(sub, key_hint=k, depth=depth + 1)
        return obj

    return "mock_value"


def _apply_domain_refinements(
    payload: Dict[str, Any],
    schema: Dict[str, Any],
    request: Optional[ProviderRequest] = None,
) -> Dict[str, Any]:
    """Ensure domain-specific semantic invariants (IDEA ordering, SODA node/edge IDs, AHP/FMEA/NGT)."""
    title = str(schema.get("title") or "")
    prompt = request.prompt if request is not None else ""
    meta = request.extra_metadata if request is not None else {}

    # IDEA: low <= best <= high, realistic confidence, and exact unit / round_number / expert_id
    if title == "IDEAEstimate" or {"low", "best", "high", "confidence"}.issubset(payload.keys()):
        payload["low"] = 10.0
        payload["best"] = 15.0
        payload["high"] = 22.0
        payload["confidence"] = 80
        if "round_number" in payload:
            m_round = re.search(r"(?i)round\s*[:#]?\s*(\d+)", prompt)
            payload["round_number"] = int(meta.get("round_number") or (m_round.group(1) if m_round else 1))
        if "unit" in payload:
            if meta.get("unit"):
                payload["unit"] = str(meta["unit"])
            else:
                m_unit = re.search(r"(?im)^Unit\s*:\s*`?([^`\r\n]+)`?", prompt)
                if m_unit:
                    payload["unit"] = m_unit.group(1).strip()
        if "expert_id" in payload:
            if meta.get("expert_id"):
                payload["expert_id"] = str(meta["expert_id"])
            else:
                m_exp = re.search(r"(?im)^Expert(?:\s+ID)?\s*:\s*`?([^`\r\n]+)`?", prompt)
                if m_exp:
                    payload["expert_id"] = m_exp.group(1).strip()
        if "question" in payload and meta.get("question"):
            payload["question"] = str(meta["question"])

    # SODA: edges MUST reference declared node IDs
    if title == "SODACausalMap" or ("nodes" in payload and "edges" in payload):
        payload["nodes"] = [
            {"id": "N1", "label": "Root operational bottleneck", "node_type": "cause"},
            {"id": "N2", "label": "Strategic intervention option", "node_type": "option"},
            {"id": "N3", "label": "Target reliability outcome", "node_type": "goal"},
        ]
        payload["edges"] = [
            {
                "source": "N1",
                "target": "N2",
                "polarity": "+",
                "rationale": "Bottleneck motivates intervention.",
                "confidence_level": "grounded_in_evidence",
            },
            {
                "source": "N2",
                "target": "N3",
                "polarity": "+",
                "rationale": "Intervention improves target outcome.",
                "confidence_level": "grounded_in_evidence",
            },
        ]

    # AHP: consistent pairwise comparisons honoring direction (forward/reversed) + full option_scores
    if title == "AHPPairwiseEvaluation" or ("criteria" in payload and "comparisons" in payload):
        criteria = meta.get("criteria")
        if not isinstance(criteria, list) or len(criteria) < 2:
            criteria = ["Reliability", "Speed", "Cost"]
        payload["criteria"] = [str(c) for c in criteria]
        direction = str(meta.get("direction") or ("reversed" if "reversed" in prompt.lower() else "forward"))
        if "direction" in (schema.get("properties") or {}):
            payload["direction"] = direction if direction in ("forward", "reversed", "revision") else "forward"
        if "evaluator_id" in payload and meta.get("evaluator_id"):
            payload["evaluator_id"] = str(meta["evaluator_id"])
        if "goal" in payload and meta.get("goal"):
            payload["goal"] = str(meta["goal"])

        comparisons = []
        n_crit = len(payload["criteria"])
        for i in range(n_crit):
            for j in range(i + 1, n_crit):
                base_ratio = 2.0 if (j - i) == 1 else min(9.0, float(2 ** (j - i)))
                if direction == "reversed":
                    comparisons.append(
                        {
                            "criterion_a": payload["criteria"][j],
                            "criterion_b": payload["criteria"][i],
                            "ratio": round(1.0 / base_ratio, 4),
                            "rationale": "Mock consistent reversed pairwise preference.",
                            "confidence_level": "grounded_in_evidence",
                        }
                    )
                else:
                    comparisons.append(
                        {
                            "criterion_a": payload["criteria"][i],
                            "criterion_b": payload["criteria"][j],
                            "ratio": base_ratio,
                            "rationale": "Mock consistent pairwise preference.",
                            "confidence_level": "grounded_in_evidence",
                        }
                    )
        payload["comparisons"] = comparisons
        options = meta.get("options")
        if isinstance(options, list) and options and "option_scores" in (schema.get("properties") or {}):
            payload["option_scores"] = [
                {
                    "option": str(opt),
                    "criterion": crit,
                    "score": round(max(1.0, min(10.0, 8.5 - (idx * 1.5))), 2),
                    "confidence_level": "grounded_in_evidence",
                }
                for idx, opt in enumerate(options)
                for crit in payload["criteria"]
            ]

    # FMEA: align canonical_seeds / expected_ids and keep S/O/D within 1..10
    if title == "FMEAEvaluation" or "failure_modes" in payload:
        seeds = meta.get("canonical_seeds")
        seed_rows: List[Tuple[str, str]] = []
        if isinstance(seeds, list) and seeds:
            for item in seeds:
                if isinstance(item, dict) and item.get("id"):
                    seed_rows.append((str(item["id"]), str(item.get("failure_mode") or item.get("cause") or item["id"])))
        if not seed_rows:
            exp_ids = meta.get("expected_ids")
            if isinstance(exp_ids, list) and exp_ids:
                seed_rows = [(str(eid), f"Failure mode {eid}") for eid in exp_ids]
            else:
                found_ids = sorted(set(re.findall(r"\bFM-\d{2,}\b", prompt)))
                seed_rows = [(fid, f"Failure mode {fid}") for fid in found_ids]

        if seed_rows and isinstance(payload.get("failure_modes"), list) and payload["failure_modes"]:
            template = dict(payload["failure_modes"][0])
            rebuilt = []
            for idx, (fm_id, fm_name) in enumerate(seed_rows):
                row = dict(template)
                row["id"] = fm_id
                if "failure_mode" in row:
                    row["failure_mode"] = fm_name
                if "severity" in row:
                    row["severity"] = min(10, max(1, 8 - (idx % 3)))
                if "occurrence" in row:
                    row["occurrence"] = min(10, max(1, 4 + (idx % 3)))
                if "detection" in row:
                    row["detection"] = min(10, max(1, 5 + (idx % 2)))
                rebuilt.append(row)
            payload["failure_modes"] = rebuilt

    # NGT: emit >=2 distinct ideas in ideation and exact candidate permutation in ballot
    if title == "NGTSubmission" and "phase" in payload:
        if "participant_id" in payload and meta.get("participant_id"):
            payload["participant_id"] = str(meta["participant_id"])
        is_ballot = meta.get("phase") == "ballot" or "ballot" in prompt.lower()
        if is_ballot:
            payload["phase"] = "ballot"
            cands = meta.get("candidates")
            if isinstance(cands, list) and cands:
                payload["ranked_ballot"] = [str(c) for c in cands]
            else:
                found_cids = sorted(set(re.findall(r"\bC\d+\b", prompt)))
                payload["ranked_ballot"] = found_cids or ["C1", "C2"]
            payload.pop("ideas", None)
        else:
            payload["phase"] = "ideation"
            pid = str(meta.get("participant_id") or payload.get("participant_id") or "P1")
            payload["ideas"] = [
                {
                    "title": f"Structured Option Alpha ({pid})",
                    "description": "Deterministic offline first candidate emphasizing reliability and clear verification.",
                    "confidence_level": "grounded_in_evidence",
                },
                {
                    "title": f"Structured Option Beta ({pid})",
                    "description": "Deterministic offline second candidate emphasizing fast incremental rollout.",
                    "confidence_level": "needs_verification",
                },
            ]

    return payload


def synthesize_schema_payload(
    schema: Dict[str, Any],
    request: Optional[ProviderRequest] = None,
) -> Dict[str, Any]:
    """Synthesize a deterministic, schema-valid JSON object for offline ``--provider mock`` runs."""
    raw = _synth_value(schema, key_hint=str(schema.get("title") or "root"), depth=0)
    if not isinstance(raw, dict):
        raw = {"result": raw}
    refined = _apply_domain_refinements(raw, schema, request=request)
    # Strip any keys forbidden by additionalProperties=False
    if schema.get("additionalProperties") is False and isinstance(schema.get("properties"), dict):
        allowed = set(schema["properties"].keys())
        refined = {k: v for k, v in refined.items() if k in allowed}
    return refined


class MockProvider(ProviderAdapter):
    """Deterministic programmable provider for offline testing & ``--provider mock`` CLI usage.

    Supports:
    - ``responses``: single reply, sequential list/tuple of replies.
    - ``response_map``: keyed routing by ``role``, ``model``, prompt substring, or ``"__default__"``.
    - ``handler``: dynamic callable ``(ProviderRequest) -> str | dict | ProviderResponse``.
    - ``fail_with``: exception or error string to test zero-silent-failover paths.
    - Automatic schema-conforming JSON synthesis when ``request.schema`` is provided and
      no explicit override is configured.
    - Full pre-flight enforcement (recursion guard, ZDR check, secret scanner) unless
      ``skip_preflight=True``.
    """

    name = "mock"
    default_model = "mock-deterministic-v2"

    def __init__(
        self,
        *,
        name: str = "mock",
        family: str = "mock",
        tier: str = "mock",
        default_model: str = "mock-deterministic-v2",
        responses: Optional[Union[MockReply, Sequence[MockReply]]] = None,
        response_map: Optional[Mapping[str, MockReply]] = None,
        handler: Optional[MockHandler] = None,
        fail_with: Optional[Union[Exception, str]] = None,
        cycle_responses: bool = True,
        skip_preflight: bool = False,
    ) -> None:
        self.name = name
        self.default_model = default_model
        self.capabilities = ProviderCapabilities(
            tier=tier,
            family=family,
            supports_json_schema=True,
            supports_read_paths=True,
            supports_stdin=True,
            supports_effort=True,
            supports_verbosity=True,
            zdr_default=True,
        )
        self._responses = responses
        self._response_map = response_map
        self._handler = handler
        self._fail_with = fail_with
        self._cycle_responses = cycle_responses
        self._skip_preflight = skip_preflight
        self._call_index = 0
        self.calls: List[ProviderRequest] = []

    def reset(self) -> None:
        """Clear recorded calls and rewind response sequence cursor."""
        self.calls.clear()
        self._call_index = 0

    def detect(self) -> DetectionInfo:
        return DetectionInfo(
            provider=self.name,
            available=True,
            binary_path="mock://deterministic",
            command=("mock",),
            version="2.1.0-mock",
            tier=self.capabilities.tier,
            family=self.capabilities.family,
            details={"default_model": self.default_model},
        )

    def build_command(
        self,
        request: ProviderRequest,
        iso_dir: Path,
        **kwargs: Any,
    ) -> BuiltCommand:
        target_model = request.model or self.default_model
        return BuiltCommand(
            cmd=["mock", "--model", target_model],
            env=scrub_env(),
            stdin_text=request.prompt,
        )

    def _select_reply(self, request: ProviderRequest) -> MockReply:
        if self._fail_with is not None:
            if isinstance(self._fail_with, Exception):
                raise self._fail_with
            raise HarnessError(str(self._fail_with))

        if self._handler is not None:
            return self._handler(request)

        if self._response_map is not None:
            target_model = request.model or self.default_model
            role = str(request.extra_metadata.get("role") or "")
            for lookup in (role, target_model):
                if lookup and lookup in self._response_map:
                    return self._response_map[lookup]
            for key, val in self._response_map.items():
                if key != "__default__" and (key in request.prompt or key in request.system_prompt):
                    return val
            if "__default__" in self._response_map:
                return self._response_map["__default__"]
            raise HarnessError(f"MockProvider '{self.name}' had no matching response_map entry.")

        if self._responses is None:
            if request.schema is not None:
                return synthesize_schema_payload(request.schema, request=request)
            return "OK"

        if isinstance(self._responses, (str, dict, ProviderResponse, Exception)):
            return self._responses

        if isinstance(self._responses, Sequence):
            if not self._responses:
                raise HarnessError(f"MockProvider '{self.name}' response list is empty.")
            if self._call_index >= len(self._responses):
                if self._cycle_responses:
                    idx = self._call_index % len(self._responses)
                else:
                    raise HarnessError(
                        f"MockProvider '{self.name}' exhausted {len(self._responses)} scripted responses."
                    )
            else:
                idx = self._call_index
            self._call_index += 1
            return self._responses[idx]

        return "OK"

    def invoke(self, request: ProviderRequest) -> ProviderResponse:
        if self._skip_preflight:
            target_model = request.model or self.default_model
            effective_req = request
            redacted_count = 0
        else:
            target_model, clean_prompt, clean_sys, clean_schema, redacted_count = self._preflight(
                request
            )
            effective_req = ProviderRequest(
                prompt=clean_prompt,
                system_prompt=clean_sys,
                model=target_model,
                effort=request.effort,
                verbosity=request.verbosity,
                schema=clean_schema,
                timeout_sec=request.timeout_sec,
                read_paths=request.read_paths,
                allow_no_zdr=request.allow_no_zdr,
                allow_failover=request.allow_failover,
                redact_secrets=request.redact_secrets,
                skip_sanitizer=True,
                allow_recursive=request.allow_recursive,
                extra_metadata=request.extra_metadata,
            )

        self.calls.append(effective_req)
        reply = self._select_reply(effective_req)

        if isinstance(reply, Exception):
            if isinstance(reply, HarnessError):
                raise reply
            raise HarnessError(f"MockProvider '{self.name}' simulated failure: {reply}") from reply

        if isinstance(reply, ProviderResponse):
            if effective_req.schema is not None:
                payload = (
                    reply.structured
                    if reply.structured is not None
                    else extract_json_payload(reply.text)
                )
                validate_payload(payload, effective_req.schema, label=f"Mock({self.name})")
                reply.structured = payload
            return reply

        structured: Optional[Dict[str, Any]] = None
        if isinstance(reply, dict):
            if effective_req.schema is not None:
                validate_payload(reply, effective_req.schema, label=f"Mock({self.name})")
            text = json.dumps(reply, ensure_ascii=False, indent=2, allow_nan=False)
            structured = dict(reply)
        else:
            text = str(reply)
            if effective_req.schema is not None:
                structured = extract_json_payload(text)
                validate_payload(structured, effective_req.schema, label=f"Mock({self.name})")
                text = json.dumps(structured, ensure_ascii=False, indent=2, allow_nan=False)

        return ProviderResponse(
            provider=self.name,
            family=self.capabilities.family,
            tier=self.capabilities.tier,
            requested_model=target_model,
            observed_model=target_model,
            text=text,
            structured=structured,
            raw_stdout=text,
            raw_stderr="",
            returncode=0,
            elapsed_sec=0.001,
            command=("mock", "--model", target_model),
            metadata={"redacted_secrets": redacted_count, "mock": True},
        )


__all__ = [
    "MockReply",
    "MockHandler",
    "synthesize_schema_payload",
    "MockProvider",
]
