"""Pure-Python JSON Schema validator, packaged schema loader, and strict CLI envelope unwrapper."""

from __future__ import annotations

import importlib.resources
import json
import math
import re
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from dsuite.core.isolation import HarnessError

_JSON_TYPES: Dict[str, Any] = {
    "object": dict,
    "array": list,
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "null": type(None),
}

BUILTIN_SCHEMA_NAMES: FrozenSet[str] = frozenset(
    {
        "aar_schema.json",
        "ahp_schema.json",
        "anchor_schema.json",
        "decision_gate.schema.json",
        "delphi_verdict_schema.json",
        "di_schema.json",
        "fmea_schema.json",
        "idea_schema.json",
        "ngt_schema.json",
        "persona_schema.json",
        "premortem_schema.json",
        "redteam_schema.json",
        "soda_schema.json",
        "triage_schema.json",
    }
)


def _reject_non_finite_constant(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant {token!r} is forbidden.")


def strict_json_loads(raw_text: str) -> Any:
    """Parse JSON strictly, rejecting ``NaN``, ``Infinity``, and ``-Infinity``."""
    return json.loads(raw_text, parse_constant=_reject_non_finite_constant)


def _packaged_schemas_traversable() -> Any:
    return importlib.resources.files("dsuite") / "schemas"


def get_schemas_dir() -> Path:
    """Resolve the packaged ``dsuite/schemas`` directory (NEVER falls back to CWD)."""
    pkg_schemas = Path(__file__).resolve().parent.parent / "schemas"
    if pkg_schemas.is_dir():
        return pkg_schemas
    traversable = _packaged_schemas_traversable()
    return Path(str(traversable))


def _is_bare_filename(name: str) -> bool:
    return (
        bool(name)
        and "/" not in name
        and "\\" not in name
        and ".." not in name
        and "\x00" not in name
    )


def load_builtin_schema(name: str) -> Tuple[Path, Dict[str, Any]]:
    """Load a built-in schema STRICTLY from packaged ``dsuite/schemas`` (anti-shadowing)."""
    if not _is_bare_filename(name):
        raise HarnessError(f"Invalid built-in schema name: {name!r}")

    resource = _packaged_schemas_traversable().joinpath(name)
    if not resource.is_file():
        raise HarnessError(f"Built-in schema not found in packaged dsuite/schemas: {name}")

    try:
        raw = resource.read_text(encoding="utf-8")
        data = strict_json_loads(raw)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise HarnessError(f"Failed to load built-in schema {name}: {exc}") from exc

    if not isinstance(data, dict):
        raise HarnessError(f"Built-in schema root must be a JSON object: {name}")

    disk_path = get_schemas_dir() / name
    return disk_path, data


def load_user_schema(path: str | Path) -> Tuple[Path, Dict[str, Any]]:
    """Load an explicit user-supplied JSON Schema file strictly."""
    candidate = Path(path)
    if not candidate.is_file():
        raise HarnessError(f"User schema file not found: {path}")
    try:
        raw = candidate.read_text(encoding="utf-8")
        data = strict_json_loads(raw)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise HarnessError(f"Failed to load user schema {candidate}: {exc}") from exc
    if not isinstance(data, dict):
        raise HarnessError(f"User schema root must be a JSON object: {candidate}")
    return candidate, data


def load_schema(schema_name_or_path: str | Path) -> Tuple[Path, Dict[str, Any]]:
    """Load a JSON Schema, preferring packaged built-ins for bare filenames so CWD cannot shadow them."""
    raw = str(schema_name_or_path)
    if _is_bare_filename(raw):
        resource = _packaged_schemas_traversable().joinpath(raw)
        if raw in BUILTIN_SCHEMA_NAMES or resource.is_file():
            return load_builtin_schema(raw)
    return load_user_schema(schema_name_or_path)


def resolve_schema(schema: str | Path | Dict[str, Any]) -> Dict[str, Any]:
    """Accept an in-memory schema dict or a schema filename/path."""
    if isinstance(schema, dict):
        return schema
    if isinstance(schema, (str, Path)):
        return load_schema(schema)[1]
    raise HarnessError(f"Schema must be a dict, str, or Path; got {type(schema).__name__}")


def _matches_type(value: Any, type_name: str) -> bool:
    py_type = _JSON_TYPES.get(type_name)
    if py_type is None:
        return True
    if isinstance(value, bool) and type_name in ("integer", "number"):
        return False
    return isinstance(value, py_type)


def _resolve_local_ref(ref: str, root_schema: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not ref.startswith("#/"):
        return None
    node: Any = root_schema
    for segment in ref[2:].split("/"):
        segment = segment.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and segment in node:
            node = node[segment]
        else:
            return None
    return node if isinstance(node, dict) else None


def _check_finite_recursive(data: Any, path: str = "$") -> List[str]:
    """Reject any non-finite float (NaN / Infinity / -Infinity) anywhere in payload."""
    if isinstance(data, float) and not math.isfinite(data):
        return [f"{path}: non-finite number {data!r} is forbidden"]
    if isinstance(data, dict):
        errs: List[str] = []
        for k, v in data.items():
            errs.extend(_check_finite_recursive(v, f"{path}.{k}"))
        return errs
    if isinstance(data, list):
        errs = []
        for idx, item in enumerate(data):
            errs.extend(_check_finite_recursive(item, f"{path}[{idx}]"))
        return errs
    return []


def validate_schema(
    data: Any,
    schema: Dict[str, Any],
    path: str = "$",
    *,
    _root: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """Pure-Python JSON Schema validator (stdlib only).

    Supports: ``type``, ``enum``, ``const``, ``required``, ``properties``,
    ``additionalProperties``, ``minProperties``, ``maxProperties``, ``items``,
    ``minItems``, ``maxItems``, ``uniqueItems``, ``minLength``, ``maxLength``,
    ``pattern``, ``minimum``, ``maximum``, ``exclusiveMinimum``,
    ``exclusiveMaximum``, ``anyOf``, ``oneOf``, ``allOf``, local ``$ref``,
    and strict finiteness validation (rejecting NaN / Infinity).
    """
    root = schema if _root is None else _root
    errors: List[str] = []

    if isinstance(data, float) and not math.isfinite(data):
        return [f"{path}: non-finite number {data!r} is forbidden"]

    if "$ref" in schema and isinstance(schema["$ref"], str):
        target = _resolve_local_ref(schema["$ref"], root)
        if target is None:
            return [f"{path}: unresolved $ref '{schema['$ref']}'"]
        errors.extend(validate_schema(data, target, path, _root=root))

    if "allOf" in schema and isinstance(schema["allOf"], list):
        for sub in schema["allOf"]:
            if isinstance(sub, dict):
                errors.extend(validate_schema(data, sub, path, _root=root))

    if "anyOf" in schema and isinstance(schema["anyOf"], list):
        sub_results = [
            validate_schema(data, sub, path, _root=root)
            for sub in schema["anyOf"]
            if isinstance(sub, dict)
        ]
        if sub_results and not any(len(r) == 0 for r in sub_results):
            errors.append(f"{path}: value does not satisfy anyOf constraint")

    if "oneOf" in schema and isinstance(schema["oneOf"], list):
        sub_results = [
            validate_schema(data, sub, path, _root=root)
            for sub in schema["oneOf"]
            if isinstance(sub, dict)
        ]
        matched = sum(1 for r in sub_results if len(r) == 0)
        if sub_results and matched != 1:
            errors.append(f"{path}: value matched {matched} schemas in oneOf (expected 1)")

    declared = schema.get("type")
    if declared is not None:
        types = declared if isinstance(declared, list) else [declared]
        if schema.get("nullable") is True and "null" not in types:
            types = [*types, "null"]
        if not any(_matches_type(data, t) for t in types):
            return [*errors, f"{path}: expected type {declared}, got {type(data).__name__}"]

    if "const" in schema and data != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}, got {data!r}")

    if "enum" in schema:
        enum_vals = schema["enum"]
        if not any(
            type(data) is type(v) and data == v
            if isinstance(data, bool) or isinstance(v, bool)
            else data == v
            for v in enum_vals
        ):
            errors.append(f"{path}: {data!r} not in enum {enum_vals!r}")

    if isinstance(data, str):
        if "minLength" in schema and len(data) < schema["minLength"]:
            errors.append(f"{path}: string length {len(data)} < minLength {schema['minLength']}")
        if "maxLength" in schema and len(data) > schema["maxLength"]:
            errors.append(f"{path}: string length {len(data)} > maxLength {schema['maxLength']}")
        if "pattern" in schema and isinstance(schema["pattern"], str):
            if re.search(schema["pattern"], data) is None:
                errors.append(f"{path}: string does not match pattern {schema['pattern']!r}")

    if isinstance(data, (int, float)) and not isinstance(data, bool):
        if "minimum" in schema and data < schema["minimum"]:
            errors.append(f"{path}: {data} < minimum {schema['minimum']}")
        if "maximum" in schema and data > schema["maximum"]:
            errors.append(f"{path}: {data} > maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema:
            ex_min = schema["exclusiveMinimum"]
            if isinstance(ex_min, (int, float)) and data <= ex_min:
                errors.append(f"{path}: {data} <= exclusiveMinimum {ex_min}")
        if "exclusiveMaximum" in schema:
            ex_max = schema["exclusiveMaximum"]
            if isinstance(ex_max, (int, float)) and data >= ex_max:
                errors.append(f"{path}: {data} >= exclusiveMaximum {ex_max}")

    if isinstance(data, dict):
        if "minProperties" in schema and len(data) < schema["minProperties"]:
            errors.append(
                f"{path}: object has {len(data)} properties < minProperties {schema['minProperties']}"
            )
        if "maxProperties" in schema and len(data) > schema["maxProperties"]:
            errors.append(
                f"{path}: object has {len(data)} properties > maxProperties {schema['maxProperties']}"
            )

        props = schema.get("properties", {})
        for req_key in schema.get("required", []):
            if req_key not in data:
                errors.append(f"{path}: missing required property '{req_key}'")

        extra = schema.get("additionalProperties", True)
        for key, value in data.items():
            if key in props:
                errors.extend(validate_schema(value, props[key], f"{path}.{key}", _root=root))
            elif extra is False:
                errors.append(f"{path}: unexpected additional property '{key}'")
            elif isinstance(extra, dict):
                errors.extend(validate_schema(value, extra, f"{path}.{key}", _root=root))
            else:
                errors.extend(_check_finite_recursive(value, f"{path}.{key}"))

    if isinstance(data, list):
        if "minItems" in schema and len(data) < schema["minItems"]:
            errors.append(f"{path}: array length {len(data)} < minItems {schema['minItems']}")
        if "maxItems" in schema and len(data) > schema["maxItems"]:
            errors.append(f"{path}: array length {len(data)} > maxItems {schema['maxItems']}")
        if schema.get("uniqueItems") is True:
            seen: List[str] = []
            for item in data:
                try:
                    canonical = json.dumps(item, sort_keys=True, ensure_ascii=False, allow_nan=False)
                except ValueError:
                    errors.append(f"{path}: array contains non-finite number")
                    break
                if canonical in seen:
                    errors.append(f"{path}: array contains duplicate item {item!r}")
                    break
                seen.append(canonical)
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(data):
                errors.extend(validate_schema(item, item_schema, f"{path}[{idx}]", _root=root))
        else:
            for idx, item in enumerate(data):
                errors.extend(_check_finite_recursive(item, f"{path}[{idx}]"))

    return errors


def validate_payload(
    payload: Any,
    schema: str | Path | Dict[str, Any],
    label: str = "Payload",
) -> None:
    """Validate ``payload`` against ``schema`` (including strict finiteness) and raise ``HarnessError`` on violation."""
    schema_dict = resolve_schema(schema)
    finite_errors = _check_finite_recursive(payload)
    schema_errors = validate_schema(payload, schema_dict)
    # Deduplicate preserving order
    errors: List[str] = []
    for err in (*finite_errors, *schema_errors):
        if err not in errors:
            errors.append(err)
    if errors:
        shown = "; ".join(errors[:5])
        more = f" (+{len(errors) - 5} more)" if len(errors) > 5 else ""
        raise HarnessError(f"{label} output violates schema: {shown}{more}")


_ENVELOPE_MARKER_KEYS = frozenset(
    {
        "session_id",
        "sessionId",
        "modelUsage",
        "subtype",
        "duration_ms",
        "is_error",
        "cost_usd",
        "total_cost_usd",
        "num_turns",
        "model",
        "usage",
        "stats",
        "request_id",
        "requestId",
        "stopReason",
    }
)


def _is_cli_envelope(parsed: Dict[str, Any]) -> bool:
    if parsed.get("type") == "result":
        return True
    if ("structured_output" in parsed or "structuredOutput" in parsed) and any(
        k in parsed for k in _ENVELOPE_MARKER_KEYS
    ):
        return True
    if any(k in parsed for k in ("result", "response", "message", "text")):
        if any(k in parsed for k in _ENVELOPE_MARKER_KEYS):
            return True
    return False


def unwrap_cli_envelope(raw_text: str) -> Tuple[str, Dict[str, Any]]:
    """Unwrap JSON CLI envelopes from Claude, Agy, Cursor, Grok, or Codex.

    Returns ``(extracted_text, meta)`` where ``meta`` may contain
    ``observed_model``, ``is_error``, ``structured_output``, and ``raw_envelope``.
    """
    text = raw_text.strip()
    meta: Dict[str, Any] = {
        "observed_model": "",
        "is_error": False,
        "structured_output": None,
        "raw_envelope": None,
    }
    if not text:
        return "", meta

    try:
        parsed = strict_json_loads(text)
    except (ValueError, json.JSONDecodeError):
        return text, meta

    if not isinstance(parsed, dict) or not _is_cli_envelope(parsed):
        return text, meta

    meta["raw_envelope"] = parsed
    meta["is_error"] = bool(parsed.get("is_error"))

    # Observed model extraction across Claude / Agy / Cursor / Grok / Codex envelopes
    model_usage = parsed.get("modelUsage")
    if isinstance(model_usage, dict) and model_usage:
        meta["observed_model"] = ", ".join(str(k) for k in model_usage.keys())
    elif isinstance(parsed.get("model"), str) and parsed["model"].strip():
        meta["observed_model"] = parsed["model"].strip()
    elif isinstance(parsed.get("usage"), dict) and isinstance(parsed["usage"].get("model"), str):
        meta["observed_model"] = parsed["usage"]["model"].strip()

    for struct_key in ("structured_output", "structuredOutput"):
        if isinstance(parsed.get(struct_key), dict):
            meta["structured_output"] = parsed[struct_key]
            return json.dumps(parsed[struct_key], ensure_ascii=False, allow_nan=False), meta

    for key in ("result", "response", "text", "message", "output"):
        if key in parsed and parsed[key] is not None:
            val = parsed[key]
            if isinstance(val, dict):
                return json.dumps(val, ensure_ascii=False, allow_nan=False), meta
            if isinstance(val, str):
                return val.strip(), meta

    return text, meta


def _extract_from_fences(text: str) -> Optional[Dict[str, Any]]:
    fence_re = re.compile(r"(`{3,})(json|JSON)?[ \t]*\r?\n([\s\S]*?)\r?\n\1")
    for match in fence_re.finditer(text):
        lang = (match.group(2) or "").lower()
        body = match.group(3).strip()
        if not body:
            continue
        try:
            parsed = strict_json_loads(body)
            if isinstance(parsed, dict):
                return parsed
        except (ValueError, json.JSONDecodeError) as exc:
            if lang == "json" or body.startswith(("{", "[")):
                raise HarnessError(
                    f"Malformed or truncated JSON inside code fence: {exc}\nSnippet: {body[:400]}"
                ) from exc
    return None


_JSON_PRIMITIVE_START_RE = re.compile(
    r"(?:true|false|null)(?=$|[\s,\]}])|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?(?=$|[\s,\]}])"
)


def _looks_like_json_container_start(text: str, pos: int) -> bool:
    """Return True if ``text[pos]`` ('{' or '[') looks like the beginning of a JSON literal."""
    ch = text[pos]
    rest = text[pos + 1 :].lstrip()
    if not rest:
        return True  # bare trailing '{' or '[' at EOF is truncated
    if ch == "{":
        return rest[0] in ('"', "}")
    if ch == "[":
        if rest[0] in ('"', "{", "[", "]"):
            return True
        return _JSON_PRIMITIVE_START_RE.match(rest) is not None
    return False


def _find_next_json_container(text: str, start: int) -> int:
    pos_obj = text.find("{", start)
    pos_arr = text.find("[", start)
    if pos_obj == -1:
        return pos_arr
    if pos_arr == -1:
        return pos_obj
    return min(pos_obj, pos_arr)


def _extract_balanced_object(text: str) -> Optional[Dict[str, Any]]:
    decoder = json.JSONDecoder(parse_constant=_reject_non_finite_constant)
    idx = 0
    best: Optional[Dict[str, Any]] = None
    while True:
        pos = _find_next_json_container(text, idx)
        if pos == -1:
            break
        ch = text[pos]
        try:
            obj, end = decoder.raw_decode(text, pos)
            if isinstance(obj, dict):
                best = obj
                if obj:
                    return obj
            idx = end
        except (ValueError, json.JSONDecodeError) as exc:
            # Fail closed if prose opened a JSON object OR array that is structurally truncated
            # (e.g. `result: {"result":{"ok":true}` or `result: [{"ok":true}`), instead of
            # falling through to extract an inner sub-object.
            if "Non-finite JSON constant" in str(exc) or _looks_like_json_container_start(text, pos):
                kind = "object" if ch == "{" else "array"
                raise HarnessError(
                    f"Malformed or truncated JSON {kind} in output: {exc}\nSnippet: {text[pos:pos + 400]}"
                ) from exc
            idx = pos + 1
    return best


def extract_json_payload(raw_text: str) -> Dict[str, Any]:
    """Extract a JSON object payload strictly from raw CLI output, envelopes, or fenced markdown.

    Rejects non-finite constants (NaN/Infinity) and truncated top-level JSON objects
    (never silently returning an inner sub-object from a truncated root envelope).
    """
    text = raw_text.strip()
    if not text:
        raise HarnessError("Provider returned empty output when JSON payload was expected.")

    # 1. If output starts with a JSON container (`{` or `[`) that looks like JSON
    # (not a prose log prefix like `[INFO]`), require it to parse intact as JSON
    # so structurally truncated JSON like `{"result":{"ok":true}` or `[{"ok":true}`
    # fails closed instead of silently returning an inner `{"ok": true}` sub-object.
    if text.startswith(("{", "[")) and _looks_like_json_container_start(text, 0):
        try:
            parsed = strict_json_loads(text)
        except (ValueError, json.JSONDecodeError) as exc:
            raise HarnessError(
                f"Malformed or truncated JSON payload: {exc}\nSnippet: {text[:400]}"
            ) from exc

        if not isinstance(parsed, dict):
            raise HarnessError(
                f"Expected top-level JSON object, got {type(parsed).__name__}."
            )

        if _is_cli_envelope(parsed):
            if parsed.get("is_error") is True:
                err_detail = parsed.get("result") or parsed.get("error") or parsed.get("message") or parsed
                raise HarnessError(f"Provider CLI error: {err_detail}")
            for struct_key in ("structured_output", "structuredOutput"):
                if isinstance(parsed.get(struct_key), dict):
                    return parsed[struct_key]
            for key in ("result", "response", "text", "message", "output"):
                inner = parsed.get(key)
                if isinstance(inner, dict):
                    return inner
                if isinstance(inner, str) and inner.strip():
                    return extract_json_payload(inner)
            raise HarnessError(f"CLI envelope contained no JSON payload: {text[:400]}")
        return parsed

    # 2. Markdown code fence extraction (for prose-wrapped responses)
    fenced_obj = _extract_from_fences(text)
    if fenced_obj is not None:
        return fenced_obj

    # 3. Balanced JSON object scan via strict raw_decode (only for non-JSON-prefixed prose)
    balanced_obj = _extract_balanced_object(text)
    if balanced_obj is not None:
        return balanced_obj

    raise HarnessError(f"No valid JSON object found in output:\n{text[:500]}")


def fenced(content: str, lang: str = "") -> str:
    """Wrap content in a markdown backtick fence longer than any backtick run inside it."""
    longest = max((len(run) for run in re.findall(r"`{3,}", content)), default=2)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{lang}\n{content}\n{fence}"


__all__ = [
    "BUILTIN_SCHEMA_NAMES",
    "strict_json_loads",
    "get_schemas_dir",
    "load_builtin_schema",
    "load_user_schema",
    "load_schema",
    "resolve_schema",
    "validate_schema",
    "validate_payload",
    "unwrap_cli_envelope",
    "extract_json_payload",
    "fenced",
]
