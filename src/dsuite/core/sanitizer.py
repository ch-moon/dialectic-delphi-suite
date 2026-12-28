"""Pre-flight secret scanner and redactor (fail-closed by default)."""

from __future__ import annotations

import ast
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional, Pattern, Sequence, Tuple

from dsuite.core.isolation import HarnessError


@dataclass(frozen=True)
class SecretFinding:
    """Single detected credential/secret match with safe masked preview."""

    kind: str
    line: int
    start: int
    end: int
    preview: str


class SecretLeakError(HarnessError):
    """Raised when outbound prompts, evidence, schemas, or read_paths contain secrets."""

    def __init__(self, message: str, findings: Sequence[SecretFinding] = ()) -> None:
        super().__init__(message)
        self.findings: Tuple[SecretFinding, ...] = tuple(findings)


_PLACEHOLDER_VALUES = frozenset(
    {
        "none",
        "null",
        "true",
        "false",
        "changeme",
        "placeholder",
        "example",
        "your_api_key",
        "your-api-key",
        "your_key_here",
        "your-key-here",
        "your_secret",
        "your_token",
        "your_password",
        "redacted",
        "replace_me",
        "dummy",
        "test",
        "string",
        "integer",
        "number",
        "boolean",
        "object",
        "array",
    }
)

_BENIGN_LOOKUP_PREFIXES: Tuple[str, ...] = (
    "os.environ",
    "os.getenv",
    "process.env",
    "env.",
    "env[",
    "environ.",
    "environ[",
    "$env:",
    "$env.",
    "settings.",
    "config.",
    "cfg.",
    "args.",
    "self.",
    "cls.",
    "getattr(",
    "getenv(",
)

_BENIGN_YAML_ENV_PREFIXES: Tuple[str, ...] = (
    "os.environ",
    "os.getenv",
    "process.env",
    "$env:",
    "$env.",
)

# Recognized source-code receiver roots for dotted attribute lookups on spaced lowercase `=`
# assignments (e.g. `secret = cfg.value`, `token = self.auth.token`, `auth_token = process.env.AUTH_TOKEN`),
# preventing dotted passphrases on INI/dotenv/YAML lines from ever being misclassified as code lookups.
_BENIGN_CODE_ATTR_ROOTS = frozenset(
    {
        "self", "cls", "this", "super",
        "cfg", "config", "conf", "settings", "options", "opts", "params", "args", "kwargs",
        "os", "sys", "env", "environ", "process", "runtime",
        "req", "request", "resp", "response", "headers", "ctx", "context", "state",
        "data", "payload", "body", "meta", "metadata", "result", "record", "entry", "item", "row", "obj",
        "user", "account", "client", "server", "app", "db", "session", "auth",
        "cred", "creds", "credentials", "vault", "store", "cache", "provider", "profile", "model",
    }
)

_BINARY_FALLBACK_OP_RE = re.compile(r"^(.*?)[ \t]+(or|and|\|\||\?\?)[ \t]+(.*?)$")
_TERNARY_EXPR_RE = re.compile(r"^(.+?)[ \t]+if[ \t]+(.+?)[ \t]+else[ \t]+(.+)$")
_CODE_STATEMENT_MARKERS: Tuple[str, ...] = ("==", "!=", "<=", ">=", "=>", "->", "&&", "||", ";")

_CONFIG_FILE_EXTS = frozenset({".ini", ".cfg", ".conf", ".env", ".properties", ".toml", ".yaml", ".yml", ".json"})
_INI_FILE_EXTS = frozenset({".ini", ".cfg", ".conf", ".properties"})
_SOURCE_CODE_EXTS = frozenset({".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".kt", ".c", ".cpp", ".h", ".hpp", ".cs", ".rb", ".php", ".swift"})
_INI_SECTION_HEADER_RE = re.compile(r"(?m)^[ \t]*\[[A-Za-z0-9_.\-:/ ]{1,80}\][ \t]*$")
_SOURCE_CODE_MARKER_RE = re.compile(
    r"(?m)^[ \t]*(?:def[ \t]+[A-Za-z_]|class[ \t]+[A-Za-z_]|import[ \t]+[A-Za-z_]|from[ \t]+[A-Za-z_.]+[ \t]+import\b|"
    r"async[ \t]+def\b|function[ \t]+[A-Za-z_]|export[ \t]+(?:default|const|function|class)\b|package[ \t]+[A-Za-z_])"
)


def _looks_like_ini_document(text: str) -> bool:
    """Return True if text has INI `[section]` headers without source-code structure."""
    if not _INI_SECTION_HEADER_RE.search(text):
        return False
    if _SOURCE_CODE_MARKER_RE.search(text):
        return False
    return True


def _is_benign_ast_expr(node: ast.AST, *, key: str = "", in_collection: bool = False) -> bool:
    """Validate whether a Python AST expression on a lowercase `=` line is genuine benign code."""
    if isinstance(node, ast.Constant):
        if not isinstance(node.value, str):
            return True
        sv = node.value.strip()
        return len(sv) < 8 or _is_placeholder(sv)
    if isinstance(node, ast.Name):
        if _is_placeholder(node.id) or _is_benign_bare_code_var(node.id, key=key):
            return True
        if in_collection and 1 <= len(node.id) <= 4 and node.id.islower():
            return True
        return False
    if isinstance(node, ast.Attribute):
        parts: List[str] = []
        cur: ast.AST = node
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
            parts.reverse()
            if (
                2 <= len(parts) <= 4
                and parts[0].lower() in _BENIGN_CODE_ATTR_ROOTS
                and not any(_segment_looks_like_secret_literal(seg) for seg in parts)
            ):
                return True
            if in_collection and not any(_segment_looks_like_secret_literal(seg) for seg in parts):
                return True
        elif isinstance(cur, (ast.Call, ast.Subscript)):
            return _is_benign_ast_expr(cur, key=key, in_collection=in_collection)
        return False
    if isinstance(node, ast.Subscript):
        return _is_benign_ast_expr(node.value, key=key, in_collection=True)
    if isinstance(node, ast.Call):
        if isinstance(node.func, (ast.Name, ast.Attribute)):
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    if scan_secrets(arg.value):
                        return False
            return True
        return False
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(_is_benign_ast_expr(el, key=key, in_collection=True) for el in node.elts)
    if isinstance(node, ast.Dict):
        for dk, dv in zip(node.keys, node.values):
            if dk is not None and not _is_benign_ast_expr(dk, key=key, in_collection=True):
                return False
            if not _is_benign_ast_expr(dv, key=key, in_collection=True):
                return False
        return True
    if isinstance(node, ast.IfExp):
        return (
            _is_benign_ast_expr(node.body, key=key, in_collection=in_collection)
            and _is_benign_ast_expr(node.orelse, key=key, in_collection=in_collection)
        )
    if isinstance(node, ast.BoolOp):
        return all(_is_benign_ast_expr(v, key=key, in_collection=in_collection) for v in node.values)
    if isinstance(node, ast.UnaryOp):
        return _is_benign_ast_expr(node.operand, key=key, in_collection=in_collection)
    if isinstance(node, ast.Compare):
        return _is_benign_ast_expr(node.left, key=key, in_collection=in_collection) and all(
            _is_benign_ast_expr(c, key=key, in_collection=in_collection) for c in node.comparators
        )
    if isinstance(node, ast.BinOp):
        return (
            _is_benign_ast_expr(node.left, key=key, in_collection=in_collection)
            and _is_benign_ast_expr(node.right, key=key, in_collection=in_collection)
        )
    return False


def _is_benign_code_container(val: str, *, key: str = "", assign_op: str = "", config_mode: bool = False) -> bool:
    """Return True ONLY when a bracketed value `(...)`/`[...]`/`{...}` is genuine code, NEVER an INI password."""
    if config_mode:
        return False
    if key and key.isupper():
        inner = val[1:-1].strip()
        return bool(
            inner
            and _is_benign_code_lookup(
                inner, key=key, assign_op=assign_op, full_rest=inner, allow_bare_var=False, allow_dotted_attr=False
            )
        )
    has_spaced_eq = ("=" in assign_op) and ((" " in assign_op) or ("\t" in assign_op))
    if not has_spaced_eq:
        return False
    try:
        tree = ast.parse(f"_dsuite_v = {val}", mode="exec")
    except (SyntaxError, ValueError):
        return False
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.Assign):
        return False
    return _is_benign_ast_expr(tree.body[0].value, key=key, in_collection=False)


def _is_benign_code_operand(expr: str, *, key: str = "") -> bool:
    """Return True if a single operand inside a lowercase code expression is a benign code reference."""
    op = expr.strip()
    if not op:
        return False
    if _is_placeholder(op) or op in ('""', "''", "()", "[]", "{}", "0", "1"):
        return True
    if _is_benign_bare_code_var(op, key=key):
        return True
    if ("(" in op or "[" in op) and _CODE_CALL_OR_SUBSCRIPT_RE.match(op):
        return True
    if _DOTTED_ATTR_RE.match(op):
        segments = op.split(".")
        if (
            2 <= len(segments) <= 3
            and segments[0].lower() in _BENIGN_CODE_ATTR_ROOTS
            and not any(_segment_looks_like_secret_literal(seg) for seg in segments)
        ):
            return True
    return False


def _is_benign_multiword_code_expr(
    val: str, *, key: str = "", assign_op: str = "", config_mode: bool = False
) -> bool:
    """Distinguish multi-word INI/dotenv passwords from genuine source-code expressions.

    - In `config_mode` (`.ini`/`.cfg`/`.env`/INI `[section]` doc) or for ALL-CAPS keys, NEVER skip
      due to `+`, `&`, leading `#`, parentheses, or English conjunctions (`and`, `or`); only skip
      placeholders or explicit env/call lookups.
    - For lowercase spaced `=` lines in source code, validate via Python `ast.parse` and operand checks.
    """
    cleaned = _strip_inline_code_comment(val, require_space_before_hash=True, allow_leading_hash=False)
    if not cleaned:
        return False
    if _is_placeholder(cleaned):
        return True
    if _is_benign_code_lookup(
        cleaned, key=key, assign_op=assign_op, full_rest=cleaned, allow_bare_var=False, allow_dotted_attr=False
    ):
        return True

    # Config/INI documents and ALL-CAPS keys never exempt multi-word values as code expressions.
    if config_mode or (key and key.isupper()):
        return False

    has_spaced_eq = ("=" in assign_op) and ((" " in assign_op) or ("\t" in assign_op))
    if not has_spaced_eq:
        return False

    # Genuine code statement / comparison / arrow / ternary expressions on lowercase code vars
    m_tern = _TERNARY_EXPR_RE.match(cleaned)
    if m_tern:
        if _is_benign_code_operand(m_tern.group(1), key=key) and _is_benign_code_operand(m_tern.group(3), key=key):
            return True
    if ";" in cleaned:
        lhs_stmt = cleaned.split(";", 1)[0].strip()
        if _is_benign_code_operand(lhs_stmt, key=key):
            return True
    for marker in (" == ", " != ", " <= ", " >= ", " => ", " -> ", " && ", " || "):
        if marker in cleaned:
            lhs_op = cleaned.split(marker, 1)[0].strip()
            if _is_benign_code_operand(lhs_op, key=key):
                return True

    # Genuine boolean fallback (`token = my_var or fallback`, `secret = cfg.value or None`):
    # BOTH sides must be recognized benign code operands — NOT prose like `cheese and honey`!
    m_bin = _BINARY_FALLBACK_OP_RE.match(cleaned)
    if m_bin:
        lhs, _, rhs = m_bin.group(1), m_bin.group(2), m_bin.group(3)
        if _is_benign_code_operand(lhs, key=key) and _is_benign_code_operand(rhs, key=key):
            return True

    # Unary prefix code keywords (`await fetch_token()`, `not is_set`, `new Secret(...)`)
    parts = cleaned.split(None, 1)
    if len(parts) == 2 and parts[0] in ("await", "not", "new", "lambda", "yield", "return"):
        if _is_benign_code_operand(parts[1], key=key):
            return True

    return False

_CODE_EXPR_SEGMENT = r"[A-Za-z_$][A-Za-z0-9_$]*(?:\([^()\r\n]*\)|\[[^\[\]\r\n]*\])?"
_CODE_CALL_OR_SUBSCRIPT_RE = re.compile(
    rf"^(?:await[ \t]+)?"
    r"[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*"
    r"(?:\([^()\r\n]*\)|\[[^\[\]\r\n]*\])+"
    rf"(?:\.{_CODE_EXPR_SEGMENT})*"
    r"(?:[ \t]*(?:or|\|\||\?\?)[ \t]*(?:None|null|undefined|''|\"\"|[A-Za-z_][A-Za-z0-9_.]*(?:\([^()\r\n]*\))?))?$"
)
_DOTTED_ATTR_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)+$")
_BARE_VAR_IDENT_RE = re.compile(r"^[a-z][a-zA-Z0-9_]{0,31}$")
_BENIGN_CAMEL_VAR_SUFFIXES: Tuple[str, ...] = (
    "Key", "Token", "Secret", "Password", "Passwd", "Auth", "Header", "Headers",
    "Val", "Value", "Var", "Str", "Input", "Output", "Arg", "Param", "Cred", "Creds",
    "Env", "Cfg", "Config", "Data", "Raw", "Text", "Body", "Buf", "Result", "Ref", "Name", "Id",
)
_BENIGN_SHORT_BARE_VARS = frozenset(
    {
        "val", "value", "var", "tok", "token", "pw", "pwd", "pass", "passwd", "password",
        "key", "apikey", "secret", "auth", "cred", "creds", "header", "bearer", "raw",
        "text", "line", "item", "entry", "data", "body", "payload", "result", "output",
        "input", "arg", "param", "default", "fallback", "expected", "actual", "cached",
        "stored", "loaded", "resolved", "computed", "derived", "parsed", "decoded",
        "encoded", "masked", "redacted", "sanitized", "effective", "target", "source",
        "candidate", "other", "clean", "cleaned", "prev", "curr", "next", "tmp", "buf",
    }
)


def _is_benign_bare_code_var(ident: str, *, key: str = "") -> bool:
    """Distinguish real local code variables (`api_key`, `my_var`, `authToken`) from INI secrets
    (`correctHorseBatteryStaple`, `supersecretword`)."""
    if not _BARE_VAR_IDENT_RE.match(ident):
        return False
    low = ident.lower()
    if key and low == key.lower():
        return True
    if low in _BENIGN_SHORT_BARE_VARS:
        return True
    # snake_case variable names (contain `_`, no mixed upper+lower+digit)
    if "_" in ident and not _segment_looks_like_secret_literal(ident):
        return True
    # Short camelCase code vars with at most 1 uppercase transition ending in a known code suffix
    if not _segment_looks_like_secret_literal(ident):
        upper_runs = sum(1 for i, c in enumerate(ident) if c.isupper() and (i == 0 or not ident[i - 1].isupper()))
        if upper_runs == 1 and any(ident.endswith(suf) for suf in _BENIGN_CAMEL_VAR_SUFFIXES):
            return True
    return False


def _strip_inline_code_comment(
    expr: str,
    *,
    require_space_before_hash: bool = True,
    allow_leading_hash: bool = True,
) -> str:
    """Strip trailing inline comments (``# ...`` or `` // ...``) outside quotes and trailing ``;,``.

    Requires preceding whitespace before ``#`` by default (YAML 1.2 §6.6 / PEP 8 / INI rules)
    and only treats a leading ``#`` at index 0 as a comment when followed by whitespace or EOL
    (so leading-hash INI passphrases are never mistaken for comments).
    """
    in_single = False
    in_double = False
    escaped = False
    out_end = len(expr)
    for idx, ch in enumerate(expr):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and (in_single or in_double):
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            continue
        if not in_single and not in_double:
            if ch == "#":
                if idx == 0:
                    if allow_leading_hash and (len(expr) == 1 or expr[1].isspace()):
                        out_end = idx
                        break
                elif not require_space_before_hash or expr[idx - 1].isspace():
                    out_end = idx
                    break
            if ch == "/" and idx + 1 < len(expr) and expr[idx + 1] == "/" and (idx == 0 or expr[idx - 1].isspace()):
                out_end = idx
                break
    return expr[:out_end].strip().rstrip(";,")


def _segment_looks_like_secret_literal(segment: str) -> bool:
    """Return True if a dotted identifier segment looks like a secret token rather than an attribute name."""
    has_upper = any(c.isupper() for c in segment)
    has_lower = any(c.islower() for c in segment)
    has_digit = any(c.isdigit() for c in segment)
    if has_upper and has_lower and has_digit:
        return True
    if len(segment) >= 20 and "_" not in segment and has_digit:
        return True
    return False


def _is_placeholder(value: str) -> bool:
    v = value.strip().strip("\"'")
    if not v:
        return True
    low = v.lower()
    if low in _PLACEHOLDER_VALUES:
        return True
    if low.startswith(("your_", "your-", "<", "${", "$", "[redacted")):
        return True
    if set(low) <= {"x", "*", ".", "-", "_"}:
        return True
    return False


_KNOWN_TYPE_ATOMS = frozenset(
    {
        "str",
        "int",
        "float",
        "bool",
        "bytes",
        "bytearray",
        "none",
        "any",
        "object",
        "list",
        "dict",
        "tuple",
        "set",
        "frozenset",
        "sequence",
        "mapping",
        "mutablemapping",
        "iterable",
        "iterator",
        "optional",
        "union",
        "literal",
        "annotated",
        "callable",
        "final",
        "classvar",
        "path",
        "pathlike",
        "pattern",
        "secretstr",
        "secretbytes",
        "string",
        "number",
        "boolean",
        "null",
        "undefined",
        "unknown",
        "never",
    }
)

_TYPE_CHARS_RE = re.compile(r"^[A-Za-z0-9_.\[\], |]+$")
_NUM_LITERAL_RE = re.compile(r"^-?\d+(?:\.\d+)?$")


def _split_top_level(text: str, sep: str) -> List[str]:
    """Split ``text`` by single-char ``sep`` outside ``[]``/``()`` and quotes."""
    parts: List[str] = []
    depth = 0
    in_single = False
    in_double = False
    escaped = False
    start = 0
    for idx, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and (in_single or in_double):
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            continue
        if in_single or in_double:
            continue
        if ch in "([":
            depth += 1
        elif ch in ")]" and depth > 0:
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append(text[start:idx])
            start = idx + 1
    parts.append(text[start:])
    return parts


def _is_valid_type_expr(type_expr: str) -> bool:
    """Return True if ``type_expr`` is a Python/TS type annotation (e.g. ``Optional[str]``, ``str | None``)."""
    expr = type_expr.strip().rstrip(",;")
    if not expr or not _TYPE_CHARS_RE.match(expr):
        return False
    branches = _split_top_level(expr, "|")
    if not branches:
        return False
    for raw_branch in branches:
        branch = raw_branch.strip()
        if not branch:
            return False
        if "[" in branch:
            bracket_pos = branch.find("[")
            if not branch.endswith("]"):
                return False
            outer = branch[:bracket_pos].strip()
            inner = branch[bracket_pos + 1 : -1].strip()
            if not outer or " " in outer or "\t" in outer:
                return False
            base_atom = outer.rsplit(".", 1)[-1].lower()
            if base_atom not in _KNOWN_TYPE_ATOMS:
                return False
            if inner:
                for arg in _split_top_level(inner, ","):
                    arg_clean = arg.strip()
                    if arg_clean == "...":
                        continue
                    if not _is_valid_type_expr(arg_clean):
                        return False
        else:
            if " " in branch or "\t" in branch:
                return False
            base_atom = branch.rsplit(".", 1)[-1].lower()
            if base_atom not in _KNOWN_TYPE_ATOMS:
                return False
    return True


def _is_python_type_annotation_rhs(value: str, *, key: str = "") -> bool:
    """Skip benign typed variable declarations like ``api_key: Optional[str] = None`` or ``token: str = \"\"``.

    Still catches typed assignments whose default value is a real secret literal
    (e.g. ``api_key: str = \"realSecret...\"``).
    """
    cleaned = _strip_inline_code_comment(value)
    if not cleaned:
        return False
    eq_parts = _split_top_level(cleaned, "=")
    if len(eq_parts) > 2:
        return False
    type_part = eq_parts[0].strip()
    if not _is_valid_type_expr(type_part):
        return False
    if len(eq_parts) == 1:
        return True
    default_part = eq_parts[1].strip().rstrip(",;")
    if default_part in ("", '""', "''", "...", "()", "[]", "{}"):
        return True
    if _NUM_LITERAL_RE.match(default_part):
        return True
    # Quoted non-empty defaults are only skipped if they are known placeholders
    if (default_part.startswith('"') and default_part.endswith('"')) or (
        default_part.startswith("'") and default_part.endswith("'")
    ):
        return _is_placeholder(default_part)
    if _is_placeholder(default_part):
        return True
    return _is_benign_code_lookup(
        default_part,
        key=key,
        assign_op=" = ",
        full_rest=default_part,
        allow_bare_var=True,
    )


def _is_benign_code_lookup(
    value: str,
    *,
    key: str = "",
    assign_op: str = "",
    full_rest: Optional[str] = None,
    allow_bare_var: bool = True,
    allow_dotted_attr: bool = True,
    is_yaml: bool = False,
) -> bool:
    """Skip benign unquoted source-code expressions (attribute lookups, calls, local vars).

    - ``allow_bare_var=True`` is ONLY used for spaced ``=`` code assignments
      (``token = my_var``, ``api_key = api_key``) — NEVER for YAML ``:`` lines so
      single-word YAML secrets are always detected.
    - ``allow_dotted_attr=False`` + ``is_yaml=True`` on YAML ``:`` lines ensures dotted
      YAML passphrases and ``#``-containing secrets are NEVER misclassified as code lookups.
    - NEVER called for quoted string literals or structured JSON values so secrets under
      sensitive JSON keys (even prefixed with ``config.`` or ``cfg.``) are always caught.
    """
    raw_expr = _strip_inline_code_comment(
        full_rest if full_rest is not None else value,
        require_space_before_hash=True,
    )
    v = value.strip()
    if not raw_expr and not v:
        return False

    # Extract leading statement-delimited fragment (stops at `;`, `,`, `)`, or backtick)
    # so inline expressions like `token = auth_header; next()` are evaluated cleanly without
    # masking multi-word passphrases separated by spaces.
    stmt_expr = re.split(r"[;,)`]", raw_expr, maxsplit=1)[0].strip() if raw_expr else ""
    has_spaced_eq = ("=" in assign_op) and ((" " in assign_op) or ("\t" in assign_op))

    # 1. Function / method call or subscript expression (e.g. request.headers.get("Authorization"),
    #    os.environ.get("MY_KEY"), headers["Authorization"], self.get_token().strip())
    for candidate in (raw_expr, stmt_expr, v):
        if candidate and ("(" in candidate or "[" in candidate) and _CODE_CALL_OR_SUBSCRIPT_RE.match(candidate):
            return True

    # 2. Dotted attribute lookup ONLY on spaced non-ALL-CAPS code `=` assignments whose receiver
    #    root is a recognized code object (e.g. `secret = cfg.value`, `token = self.auth.token`)
    #    with <= 3 segments — NEVER for YAML `:`, ALL-CAPS INI/env keys, unspaced `=`, or
    #    arbitrary dotted passphrases!
    if allow_dotted_attr and has_spaced_eq and key and not key.isupper():
        for candidate in (raw_expr, stmt_expr, v):
            if candidate and _DOTTED_ATTR_RE.match(candidate):
                segments = candidate.split(".")
                if (
                    2 <= len(segments) <= 3
                    and segments[0].lower() in _BENIGN_CODE_ATTR_ROOTS
                    and not any(_segment_looks_like_secret_literal(seg) for seg in segments)
                ):
                    return True

    # 3. Known env/config prefixes when not a secret-looking literal.
    #    On YAML `:`, ALL-CAPS keys, or unspaced `=` assignments, ONLY explicit env-var lookups
    #    (`os.environ`, `os.getenv`, `process.env`, `$env:`) are allowed.
    strict_env_only = is_yaml or (not has_spaced_eq) or (bool(key) and key.isupper())
    prefixes = _BENIGN_YAML_ENV_PREFIXES if strict_env_only else _BENIGN_LOOKUP_PREFIXES
    low = (stmt_expr or raw_expr or v).lower()
    if any(low.startswith(prefix) for prefix in prefixes):
        tail = (stmt_expr or raw_expr or v).split(".", 1)[-1]
        if not _segment_looks_like_secret_literal(tail):
            return True

    # 4. Plain unquoted local code variable ONLY on spaced `=` assignment with non-ALLCAPS key
    #    (never on YAML `:` lines!), distinguishing real code variables (`api_key`, `my_var`,
    #    `authToken`) from INI passwords (`correctHorseBatteryStaple`, `supersecretword`).
    if (
        allow_bare_var
        and stmt_expr
        and has_spaced_eq
        and key
        and not key.isupper()
        and _is_benign_bare_code_var(stmt_expr, key=key)
    ):
        return True

    return False


def _mask_preview(raw: str) -> str:
    cleaned = raw.strip().replace("\r", "").replace("\n", " ")
    if len(cleaned) <= 10:
        return "****"
    return f"{cleaned[:6]}...****"


_PEM_BEGIN_RE = re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")
_PEM_END_RE = re.compile(r"-----END (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")


def _scan_pem_spans(text: str) -> List[Tuple[int, int]]:
    """Scan every PEM private-key BEGIN marker in order, pairing closed blocks and extending unclosed blocks to EOF."""
    begins = list(_PEM_BEGIN_RE.finditer(text))
    if not begins:
        return []
    ends = list(_PEM_END_RE.finditer(text))
    spans: List[Tuple[int, int]] = []
    covered_until = 0

    for idx, b_match in enumerate(begins):
        if b_match.start() < covered_until:
            continue
        next_begin_start = begins[idx + 1].start() if idx + 1 < len(begins) else len(text)
        matched_end = None
        for e_match in ends:
            if e_match.start() >= b_match.end() and e_match.end() <= next_begin_start:
                matched_end = e_match
                break
        if matched_end is not None:
            span = (b_match.start(), matched_end.end())
        else:
            # Unclosed PEM block: redact/block through EOF so no trailing key bytes escape
            span = (b_match.start(), len(text))
        spans.append(span)
        covered_until = span[1]
    return spans


# ASCII-only word boundaries so Hangul-adjacent tokens (e.g. `xai-...는`, `AIza...가`) are always caught.
_L = r"(?<![A-Za-z0-9_])"
_R = r"(?![A-Za-z0-9_])"

_TOKEN_PATTERNS: Tuple[Tuple[str, Pattern[str]], ...] = (
    (
        "anthropic_api_key",
        re.compile(rf"{_L}sk-ant-(?:api\d{{2}}-)?[A-Za-z0-9_\-]{{12,}}{_R}"),
    ),
    (
        "openai_api_key",
        re.compile(rf"{_L}sk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{{16,}}{_R}"),
    ),
    (
        "xai_api_key",
        re.compile(rf"{_L}xai-[A-Za-z0-9\-_]{{20,}}{_R}"),
    ),
    (
        "google_api_key",
        re.compile(rf"{_L}AIza[0-9A-Za-z\-_]{{35}}{_R}"),
    ),
    (
        "slack_token",
        re.compile(rf"{_L}xox[baprs]-[0-9A-Za-z\-]{{10,}}{_R}"),
    ),
    (
        "gitlab_pat",
        re.compile(rf"{_L}glpat-[A-Za-z0-9\-_]{{16,}}{_R}"),
    ),
    (
        "stripe_key",
        re.compile(rf"{_L}(?:sk_live|rk_live|pk_live|whsec)_[A-Za-z0-9]{{12,}}{_R}"),
    ),
    (
        "aws_access_key",
        re.compile(rf"{_L}(?:AKIA|ASIA)[0-9A-Z]{{16}}{_R}"),
    ),
    (
        "jwt_token",
        re.compile(rf"{_L}eyJ[A-Za-z0-9_\-]{{6,}}\.eyJ[A-Za-z0-9_\-]{{6,}}\.[A-Za-z0-9_\-]{{6,}}{_R}"),
    ),
    (
        "google_oauth_token",
        re.compile(rf"(?:{_L}ya29\.[A-Za-z0-9_\-\.]{{12,}}|{_L}1//[A-Za-z0-9_\-]{{12,}}){_R}"),
    ),
    (
        "huggingface_token",
        re.compile(rf"{_L}hf_[A-Za-z0-9]{{12,}}{_R}"),
    ),
    (
        "github_token",
        re.compile(rf"{_L}(?:(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{{16,}}|github_pat_[A-Za-z0-9_]{{16,}}){_R}"),
    ),
    (
        "bearer_token",
        re.compile(r"(?i)(?<![A-Za-z0-9_])[\"']?Authorization[\"']?\s*:\s*[\"']?Bearer\s+([^\s\"'<>\r\n]{12,})[\"']?"),
    ),
)

# Matches snake_case, kebab-case, AND prefixed camelCase/PascalCase secret keys
# (e.g. `dbPassword`, `jwtSecret`, `slackBotToken`, `clientSecret`, `MY_API_KEY`, `x-api-key`).
# Prefix length is bounded to guarantee O(N) scan time even on 256 KiB single-line inputs.
_SECRET_KEY_SUFFIX_UPPER = (
    r"API[_\-]?KEY|API[_\-]?SECRET|SECRET[_\-]?KEY|ACCESS[_\-]?KEY|"
    r"PRIVATE[_\-]?KEY|AUTH[_\-]?TOKEN|ACCESS[_\-]?TOKEN|"
    r"REFRESH[_\-]?TOKEN|CLIENT[_\-]?SECRET|PASSWORD|PASSWD|"
    r"DATABASE[_\-]?URL|SIGNING[_\-]?SECRET|WEBHOOK[_\-]?SECRET|"
    r"CREDENTIAL|AUTH[_\-]?KEY|AUTHORIZATION|TOKEN|SECRET"
)
_SECRET_KEY_CAMEL_SUFFIX = (
    r"ApiKey|APIKey|ApiSecret|APISecret|SecretKey|AccessKey|PrivateKey|"
    r"AuthToken|AccessToken|RefreshToken|ClientSecret|Password|Passwd|"
    r"DatabaseUrl|DatabaseURL|SigningSecret|WebhookSecret|Credential|AuthKey|"
    r"Authorization|Token|Secret"
)
_SECRET_KEY_FRAGMENT = (
    rf"(?:(?:[A-Za-z][A-Za-z0-9_\-]{{0,63}}[_\-])?(?:{_SECRET_KEY_SUFFIX_UPPER})"
    rf"|(?-i:[A-Za-z][a-zA-Z0-9]{{0,62}}(?:{_SECRET_KEY_CAMEL_SUFFIX})))"
)
_OPTIONAL_TYPE_ANNOTATION = r"(?:[ \t]*:[ \t]*[A-Za-z0-9_.\[\], |?<>]{1,64})?"

_SECRET_KEY_NAME_RE = re.compile(rf"(?i)^{_SECRET_KEY_FRAGMENT}$")

# Quoted `=` / `:=` / typed (`const password: string = "..."`) assignments (spaces & opposite quotes allowed)
_ENV_ASSIGNMENT_DQUOTED_RE = re.compile(
    rf"(?i)(?<![A-Za-z0-9_\-])({_SECRET_KEY_FRAGMENT}){_OPTIONAL_TYPE_ANNOTATION}"
    r'[ \t]*:?=[ \t]*"((?:\\"|[^"\r\n]){8,})"'
)
_ENV_ASSIGNMENT_SQUOTED_RE = re.compile(
    rf"(?i)(?<![A-Za-z0-9_\-])({_SECRET_KEY_FRAGMENT}){_OPTIONAL_TYPE_ANNOTATION}"
    r"[ \t]*:?=[ \t]*'((?:\\'|[^'\r\n]){8,})'"
)

# Unquoted `=` / `:=` assignment (handles `.env` / INI lines and inline key=value secrets, including embedded `#` without space)
_ENV_ASSIGNMENT_UNQUOTED_RE = re.compile(
    rf"(?i)(?<![A-Za-z0-9_\-])({_SECRET_KEY_FRAGMENT})"
    r"([ \t]*:?=[ \t]*)([^\s'\"#,;}\]\r\n][^\s'\",;}\]\r\n]{7,})"
)

# Line-level unquoted INI / `.env` values (multi-word passphrases incl. `+`/`&`/`and`/`#tag`,
# leading `#`/bracket/partial-quote values, and single-token secrets containing `,` or `;`).
# Trailing `#` stops ONLY before whitespace or EOL (`# comment`), preserving embedded `#tag` suffixes.
_ENV_ASSIGNMENT_INI_LINE_RE = re.compile(
    rf"(?im)^[ \t]*({_SECRET_KEY_FRAGMENT})"
    r"([ \t]*:?=[ \t]*)([^\s\r\n][^\r\n]*?)(?=(?:[ \t]+#(?:[ \t]|$)|[ \t]*(?:$|\r?\n)))"
)

# JSON / YAML quoted key-value pairs (supports spaces and embedded opposite quotes)
_STRUCTURED_ASSIGNMENT_DQUOTED_RE = re.compile(
    rf"(?i)(?<![A-Za-z0-9_\-])(['\"]?)({_SECRET_KEY_FRAGMENT})\1"
    r'[ \t]*:[ \t]*"((?:\\"|[^"\r\n]){8,})"'
)
_STRUCTURED_ASSIGNMENT_SQUOTED_RE = re.compile(
    rf"(?i)(?<![A-Za-z0-9_\-])(['\"]?)({_SECRET_KEY_FRAGMENT})\1"
    r"[ \t]*:[ \t]*'((?:\\'|[^'\r\n]){8,})'"
)

# YAML unquoted value lines supporting BOTH unquoted keys (`key: val`) AND quoted keys
# (`'key': val`, `"key": val`, `"key":val` per YAML 1.2 §7.4.2). `#` starts a comment ONLY
# after whitespace per YAML 1.2 §6.6 so embedded `#` inside scalar values is preserved intact.
_STRUCTURED_ASSIGNMENT_YAML_LINE_RE = re.compile(
    rf"(?im)^[ \t]*(?:-[ \t]+)?(?:(['\"])({_SECRET_KEY_FRAGMENT})\1([ \t]*:[ \t]*)|({_SECRET_KEY_FRAGMENT})([ \t]*:[ \t]+))"
    r"([^'\"#\{\[\}\]\r\n][^\r\n]*?)(?=(?:[ \t]+#|[ \t]*(?:$|\r?\n)))"
)

# YAML/inline unquoted single-token key-value pairs anywhere on a line (supports quoted or unquoted keys)
_STRUCTURED_ASSIGNMENT_YAML_RE = re.compile(
    rf"(?im)(?<![A-Za-z0-9_\-])(?:(['\"])({_SECRET_KEY_FRAGMENT})\1([ \t]*:[ \t]*)|({_SECRET_KEY_FRAGMENT})([ \t]*:[ \t]+))"
    r"([^\s'\"#,\{\[\}\]\r\n][^\s'\",\{\[\}\]\r\n]{7,})(?=(?:[ \t]+#|[ \t]*(?:$|\r?\n|[,;}\]])))"
)


def _line_number(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _overlaps(span: Tuple[int, int], existing: Sequence[Tuple[int, int]]) -> bool:
    s, e = span
    for es, ee in existing:
        if s < ee and e > es:
            return True
    return False


# Strict INI line regex (supports both `=` and `:` per Python configparser, including leading `#`/brackets)
_INI_STRICT_LINE_RE = re.compile(
    rf"(?im)^[ \t]*({_SECRET_KEY_FRAGMENT})([ \t]*[=:][ \t]*)([^\s\r\n][^\r\n]*?)[ \t]*$"
)


def scan_secrets(text: str, *, file_ext: Optional[str] = None) -> List[SecretFinding]:
    """Scan text for PEM private keys, API keys, OAuth/JWT/Bearer tokens, and inline/.env/INI/JSON/YAML secrets."""
    if not text:
        return []

    norm_ext = (file_ext or "").strip().lower()
    is_ini_doc = (norm_ext in _INI_FILE_EXTS) or (
        norm_ext not in _SOURCE_CODE_EXTS and _looks_like_ini_document(text)
    )
    config_mode = (norm_ext in _CONFIG_FILE_EXTS) or is_ini_doc

    findings: List[SecretFinding] = []
    occupied: List[Tuple[int, int]] = []

    # 1. Mixed closed + unclosed PEM private keys (scanned in order)
    for span in _scan_pem_spans(text):
        occupied.append(span)
        findings.append(
            SecretFinding(
                kind="private_key_pem",
                line=_line_number(text, span[0]),
                start=span[0],
                end=span[1],
                preview=_mask_preview(text[span[0] : min(span[1], span[0] + 40)]),
            )
        )

    # 2. High-confidence token & header patterns
    for kind, pattern in _TOKEN_PATTERNS:
        for match in pattern.finditer(text):
            span = match.span()
            raw = match.group(1) if kind == "bearer_token" else match.group(0)
            if _overlaps(span, occupied):
                continue
            if _is_placeholder(raw):
                continue
            occupied.append(span)
            findings.append(
                SecretFinding(
                    kind=kind,
                    line=_line_number(text, span[0]),
                    start=span[0],
                    end=span[1],
                    preview=_mask_preview(raw),
                )
            )

    # 3. Quoted `=` assignments (spaces & embedded opposite quotes allowed; never skipped as code lookups)
    for pattern in (_ENV_ASSIGNMENT_DQUOTED_RE, _ENV_ASSIGNMENT_SQUOTED_RE):
        for match in pattern.finditer(text):
            val_span = match.span(2)
            if _overlaps(val_span, occupied):
                continue
            val = match.group(2)
            if _is_placeholder(val):
                continue
            occupied.append(val_span)
            findings.append(
                SecretFinding(
                    kind="env_secret_assignment",
                    line=_line_number(text, match.start(1)),
                    start=val_span[0],
                    end=val_span[1],
                    preview=f"{match.group(1)}={_mask_preview(val)}",
                )
            )

    # 4a. Unquoted INI / `.env` line-level values (catches multi-word passphrases containing
    #     symbols like `+`/`&`/`#tag` or English conjunctions like `and`/`or`, leading `#`/bracket/
    #     partial-quote INI values, and single-token INI secrets containing `,` or `;`, while
    #     validating code containers and expressions via AST + config-context awareness)
    if is_ini_doc:
        for match in _INI_STRICT_LINE_RE.finditer(text):
            val_span = match.span(3)
            if _overlaps(val_span, occupied):
                continue
            key = match.group(1)
            assign_op = match.group(2)
            val = match.group(3).strip()
            if len(val) < 8:
                continue
            if _is_placeholder(val) or _is_benign_code_lookup(
                val, key=key, assign_op=assign_op, full_rest=val, allow_bare_var=False, allow_dotted_attr=False, is_yaml=True
            ):
                continue
            occupied.append(val_span)
            findings.append(
                SecretFinding(
                    kind="env_secret_assignment",
                    line=_line_number(text, match.start(1)),
                    start=val_span[0],
                    end=val_span[1],
                    preview=f"{key}={_mask_preview(val)}",
                )
            )

    for match in _ENV_ASSIGNMENT_INI_LINE_RE.finditer(text):
        val_span = match.span(3)
        if _overlaps(val_span, occupied):
            continue
        key = match.group(1)
        assign_op = match.group(2)
        val = match.group(3).strip()
        if len(val) < 8:
            continue
        # Skip pure comment `# comment` ONLY outside config_mode (note `#secret42` with no space is an INI value!)
        if not config_mode and val.startswith("#") and (len(val) == 1 or val[1].isspace()):
            continue
        # Skip balanced quoted string literals (Step 3 handles >= 8 quoted strings; < 8 are benign)
        if len(val) >= 2 and val[0] in ("'", '"') and val[-1] == val[0]:
            q = val[0]
            inner = val[1:-1].replace("\\" + q, "")
            if q not in inner:
                continue
        # Validate balanced code containers (`(...)`, `[...]`, `{...}`) via Python AST + config_mode
        # so non-code INI values like `(abc secret phrase)` or `(supersecretword)` are NEVER skipped!
        if len(val) >= 2 and (
            (val[0] == "(" and val[-1] == ")")
            or (val[0] == "[" and val[-1] == "]")
            or (val[0] == "{" and val[-1] == "}")
        ):
            if _is_benign_code_container(val, key=key, assign_op=assign_op, config_mode=config_mode):
                continue
        # Skip lowercase code string concatenation like `token = "Bearer " + tok` (AST-verified)
        if not config_mode and val[0] in ("'", '"') and not (key and key.isupper()):
            if (" + " in val or " % " in val or ".format(" in val) and _is_benign_code_container(
                f"({val})", key=key, assign_op=assign_op, config_mode=False
            ):
                continue
        is_multiword = (" " in val) or ("\t" in val)
        if not is_multiword:
            # Let 4b handle clean single-token values; 4a handles single-token INI secrets with
            # `,` or `;` or leading `#`/bracket/quote (which 4b excludes) when not a benign lookup.
            if (
                "," not in val
                and ";" not in val
                and val[0] not in ("#", "(", "[", "{", "'", '"')
            ):
                continue
            if _is_placeholder(val) or _is_benign_code_lookup(
                val, key=key, assign_op=assign_op, full_rest=val, allow_dotted_attr=not config_mode
            ):
                continue
        elif _is_benign_multiword_code_expr(val, key=key, assign_op=assign_op, config_mode=config_mode):
            continue
        occupied.append(val_span)
        findings.append(
            SecretFinding(
                kind="env_secret_assignment",
                line=_line_number(text, match.start(1)),
                start=val_span[0],
                end=val_span[1],
                preview=f"{key}={_mask_preview(val)}",
            )
        )

    # 4b. Unquoted `=` assignments (skips benign code identifiers, recognized-root dotted lookups, and calls)
    for match in _ENV_ASSIGNMENT_UNQUOTED_RE.finditer(text):
        val_span = match.span(3)
        if _overlaps(val_span, occupied):
            continue
        key = match.group(1)
        assign_op = match.group(2)
        val = match.group(3)
        line_end = text.find("\n", val_span[0])
        if line_end == -1:
            line_end = len(text)
        full_rest = text[val_span[0] : line_end].rstrip("\r")
        if _is_placeholder(val) or _is_benign_code_lookup(
            val,
            key=key,
            assign_op=assign_op,
            full_rest=full_rest,
            allow_dotted_attr=True,
        ):
            continue
        occupied.append(val_span)
        findings.append(
            SecretFinding(
                kind="env_secret_assignment",
                line=_line_number(text, match.start(1)),
                start=val_span[0],
                end=val_span[1],
                preview=f"{key}={_mask_preview(val)}",
            )
        )

    # 5. JSON / YAML quoted assignments (camelCase, spaces, embedded opposite quotes; never skipped as code lookups)
    for pattern in (_STRUCTURED_ASSIGNMENT_DQUOTED_RE, _STRUCTURED_ASSIGNMENT_SQUOTED_RE):
        for match in pattern.finditer(text):
            val_span = match.span(3)
            if _overlaps(val_span, occupied):
                continue
            val = match.group(3)
            if _is_placeholder(val):
                continue
            occupied.append(val_span)
            findings.append(
                SecretFinding(
                    kind="inline_secret_assignment",
                    line=_line_number(text, match.start(2)),
                    start=val_span[0],
                    end=val_span[1],
                    preview=f"{match.group(2)}={_mask_preview(val)}",
                )
            )

    # 6a. YAML unquoted value lines with EITHER unquoted OR quoted keys (catches single-word,
    #     dotted, `#`-containing, and multi-word YAML secrets; skips Python/TS type annotations
    #     like `api_key: Optional[str] = None` and NEVER treats dotted YAML scalars as code)
    for match in _STRUCTURED_ASSIGNMENT_YAML_LINE_RE.finditer(text):
        val_span = match.span(6)
        if _overlaps(val_span, occupied):
            continue
        key = match.group(2) if match.group(2) is not None else match.group(4)
        key_start = match.start(2) if match.group(2) is not None else match.start(4)
        assign_op = match.group(3) if match.group(3) is not None else match.group(5)
        val = match.group(6).strip()
        if len(val) < 8:
            continue
        if (
            _is_placeholder(val)
            or _is_python_type_annotation_rhs(val, key=key)
            or _is_benign_code_lookup(
                val,
                key=key,
                assign_op=assign_op,
                full_rest=val,
                allow_bare_var=False,
                allow_dotted_attr=False,
                is_yaml=True,
            )
        ):
            continue
        occupied.append(val_span)
        findings.append(
            SecretFinding(
                kind="inline_secret_assignment",
                line=_line_number(text, key_start),
                start=val_span[0],
                end=val_span[1],
                preview=f"{key}={_mask_preview(val)}",
            )
        )

    # 6b. YAML/inline unquoted single-token assignments anywhere on a line (quoted or unquoted keys)
    for match in _STRUCTURED_ASSIGNMENT_YAML_RE.finditer(text):
        val_span = match.span(6)
        if _overlaps(val_span, occupied):
            continue
        key = match.group(2) if match.group(2) is not None else match.group(4)
        key_start = match.start(2) if match.group(2) is not None else match.start(4)
        assign_op = match.group(3) if match.group(3) is not None else match.group(5)
        val = match.group(6)
        if (
            _is_placeholder(val)
            or _is_python_type_annotation_rhs(val, key=key)
            or _is_benign_code_lookup(
                val,
                key=key,
                assign_op=assign_op,
                full_rest=val,
                allow_bare_var=False,
                allow_dotted_attr=False,
                is_yaml=True,
            )
        ):
            continue
        occupied.append(val_span)
        findings.append(
            SecretFinding(
                kind="inline_secret_assignment",
                line=_line_number(text, key_start),
                start=val_span[0],
                end=val_span[1],
                preview=f"{key}={_mask_preview(val)}",
            )
        )

    findings.sort(key=lambda f: (f.start, f.end))
    return findings


def _apply_redaction_pass(
    text: str,
    findings: Sequence[SecretFinding],
    *,
    preserve_lines: bool = False,
) -> str:
    chunks: List[str] = []
    cursor = 0
    for finding in findings:
        if finding.start < cursor:
            continue
        chunks.append(text[cursor : finding.start])
        marker = f"[REDACTED:{finding.kind}]"
        if preserve_lines:
            matched_text = text[finding.start : finding.end]
            parts = matched_text.splitlines(keepends=True)
            if len(parts) > 1 or (parts and parts[0].endswith(("\n", "\r"))):
                rebuilt: List[str] = []
                for part in parts:
                    if part.endswith("\r\n"):
                        eol = "\r\n"
                    elif part.endswith("\n"):
                        eol = "\n"
                    elif part.endswith("\r"):
                        eol = "\r"
                    else:
                        eol = ""
                    rebuilt.append(marker + eol)
                chunks.append("".join(rebuilt))
            else:
                chunks.append(marker)
        else:
            chunks.append(marker)
        cursor = finding.end
    chunks.append(text[cursor:])
    return "".join(chunks)


def redact_secrets(text: str, *, preserve_lines: bool = False) -> Tuple[str, List[SecretFinding]]:
    """Replace all detected secrets with ``[REDACTED:<kind>]`` markers and re-verify cleanliness."""
    all_findings: List[SecretFinding] = []
    current = text
    for _ in range(3):
        findings = scan_secrets(current)
        if not findings:
            break
        all_findings.extend(findings)
        current = _apply_redaction_pass(current, findings, preserve_lines=preserve_lines)
    return current, all_findings


def sanitize_text(
    text: str,
    *,
    redact: bool = False,
    source: str = "input",
    preserve_lines: bool = False,
) -> Tuple[str, int]:
    """Pre-flight secret gate.

    - ``redact=False`` (default): fail-closed, raising ``SecretLeakError``.
    - ``redact=True``: returns ``(redacted_text, findings_count)``.
    """
    if redact:
        redacted, findings = redact_secrets(text, preserve_lines=preserve_lines)
        return redacted, len(findings)

    findings = scan_secrets(text)
    if findings:
        details = "; ".join(
            f"{f.kind} (line {f.line}: {f.preview})" for f in findings[:6]
        )
        extra = f" (+{len(findings) - 6} more)" if len(findings) > 6 else ""
        raise SecretLeakError(
            f"Pre-flight secret scan blocked outbound {source}: {len(findings)} finding(s): "
            f"{details}{extra}. Re-run with redact=True / --redact to mask before sending.",
            findings=findings,
        )
    return text, 0


_SCHEMA_VALUE_KEYS = frozenset({"default", "const", "example", "examples", "enum"})


def _sanitize_json_inner(
    obj: Any,
    *,
    redact: bool,
    source: str,
    sensitive_context: bool,
) -> Tuple[Any, int]:
    if obj is None or isinstance(obj, (bool, int, float)):
        return obj, 0

    if isinstance(obj, str):
        # Structured JSON string values under sensitive keys are ALWAYS literal data —
        # never skip them via source-code lookup heuristics!
        if sensitive_context and len(obj.strip()) >= 6 and not _is_placeholder(obj):
            if redact:
                return "[REDACTED:inline_secret_assignment]", 1
            finding = SecretFinding(
                kind="inline_secret_assignment",
                line=1,
                start=0,
                end=len(obj),
                preview=_mask_preview(obj),
            )
            raise SecretLeakError(
                f"Pre-flight secret scan blocked outbound {source}: "
                f"inline_secret_assignment ({finding.preview}). "
                "Re-run with redact=True / --redact to mask before sending.",
                findings=(finding,),
            )
        return sanitize_text(obj, redact=redact, source=source)

    if isinstance(obj, list):
        out_list: List[Any] = []
        total = 0
        for idx, item in enumerate(obj):
            clean_item, cnt = _sanitize_json_inner(
                item,
                redact=redact,
                source=f"{source}[{idx}]",
                sensitive_context=sensitive_context,
            )
            out_list.append(clean_item)
            total += cnt
        return out_list, total

    if isinstance(obj, tuple):
        out_items: List[Any] = []
        total = 0
        for idx, item in enumerate(obj):
            clean_item, cnt = _sanitize_json_inner(
                item,
                redact=redact,
                source=f"{source}[{idx}]",
                sensitive_context=sensitive_context,
            )
            out_items.append(clean_item)
            total += cnt
        return tuple(out_items), total

    if isinstance(obj, dict):
        out_dict: dict[Any, Any] = {}
        total = 0
        for key, value in obj.items():
            key_str = str(key)
            clean_key, k_cnt = sanitize_text(key_str, redact=redact, source=f"{source}.<key>")
            total += k_cnt

            is_sensitive_key = bool(_SECRET_KEY_NAME_RE.match(key_str))
            if is_sensitive_key and isinstance(value, str):
                clean_val, v_cnt = _sanitize_json_inner(
                    value,
                    redact=redact,
                    source=f"{source}.{key_str}",
                    sensitive_context=True,
                )
                out_dict[clean_key] = clean_val
                total += v_cnt
                continue

            if is_sensitive_key and isinstance(value, dict):
                # Inspect JSON Schema property dicts (default / const / example / examples / enum)
                # under a sensitive property name such as `properties.password.default`.
                sub_dict: dict[Any, Any] = {}
                for sk, sv in value.items():
                    sk_str = str(sk)
                    c_sk, sk_cnt = sanitize_text(sk_str, redact=redact, source=f"{source}.{key_str}.<key>")
                    total += sk_cnt
                    child_sensitive = sk_str.lower() in _SCHEMA_VALUE_KEYS
                    c_sv, sv_cnt = _sanitize_json_inner(
                        sv,
                        redact=redact,
                        source=f"{source}.{key_str}.{sk_str}",
                        sensitive_context=child_sensitive,
                    )
                    sub_dict[c_sk] = c_sv
                    total += sv_cnt
                out_dict[clean_key] = sub_dict
                continue

            child_ctx = sensitive_context and (key_str.lower() in _SCHEMA_VALUE_KEYS)
            if is_sensitive_key and isinstance(value, (list, tuple)):
                child_ctx = True
            clean_val, v_cnt = _sanitize_json_inner(
                value,
                redact=redact,
                source=f"{source}.{key_str}",
                sensitive_context=child_ctx,
            )
            out_dict[clean_key] = clean_val
            total += v_cnt

        return out_dict, total

    return obj, 0


def sanitize_json_value(
    obj: Any,
    *,
    redact: bool = False,
    source: str = "json",
) -> Tuple[Any, int]:
    """Recursively scan (and optionally redact) secrets across JSON objects, keys, and strings."""
    cleaned, total = _sanitize_json_inner(
        obj,
        redact=redact,
        source=source,
        sensitive_context=False,
    )
    if not redact and isinstance(cleaned, (dict, list)):
        try:
            serialized = json.dumps(cleaned, ensure_ascii=False)
        except (TypeError, ValueError):
            serialized = ""
        if serialized:
            sanitize_text(serialized, redact=False, source=source)
    return cleaned, total


_SKIP_SCAN_DIRS = frozenset({".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache"})
_SAFE_ENV_TEMPLATES = frozenset({".env.example", ".env.sample", ".env.template"})


def _is_env_secret_filename(name: str) -> bool:
    low = name.lower()
    if low in _SAFE_ENV_TEMPLATES:
        return False
    return low == ".env" or low.startswith(".env.")


@dataclass(frozen=True)
class VerifiedReadFile:
    """Immutable verified-clean scannable text snapshot approved for isolated ``--read-path`` staging.

    Stores the exact ``content_bytes`` read and scanned once during pre-flight so staging
    NEVER re-walks or re-reads the host filesystem (eliminating TOCTOU races).
    """

    root_index: int
    source_path: Path
    stage_relpath: Path
    content_bytes: bytes = b""


def _is_mostly_printable_text(text: str) -> bool:
    if not text:
        return True
    if "\x00" in text:
        return False
    printable = sum(1 for ch in text if ch.isprintable() or ch in "\r\n\t")
    return (printable / len(text)) >= 0.85


def decode_scannable_text(raw: bytes) -> Optional[str]:
    """Decode UTF-8, UTF-16 (BOM or BOM-less LE/BE), or UTF-32 (BOM or BOM-less LE/BE) text; return ``None`` for binary."""
    if not raw:
        return ""

    # 1. Explicit UTF-32 BOM (check before UTF-16 since FF FE 00 00 shares FF FE prefix)
    if raw.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        trimmed = raw[: len(raw) - (len(raw) % 4)]
        try:
            return trimmed.decode("utf-32", errors="replace")
        except UnicodeError:
            return None

    # 2. Explicit UTF-16 BOM (LE or BE)
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        trimmed = raw[: len(raw) - (len(raw) % 2)]
        try:
            return trimmed.decode("utf-16", errors="replace")
        except UnicodeError:
            return None

    # 3. UTF-8 (with or without BOM) when no NUL bytes exist
    if b"\x00" not in raw:
        if raw.startswith(b"\xef\xbb\xbf"):
            return raw.decode("utf-8-sig", errors="replace")
        return raw.decode("utf-8", errors="replace")

    # 4. BOM-less UTF-32LE / UTF-32BE detection (check before UTF-16)
    if len(raw) >= 8 and (len(raw) % 4 == 0):
        sample4 = raw[:4096]
        sample4 = sample4[: len(sample4) - (len(sample4) % 4)]
        quads = len(sample4) // 4
        if quads >= 2:
            b0, b1, b2, b3 = sample4[0::4], sample4[1::4], sample4[2::4], sample4[3::4]
            if (
                b2.count(0) == quads
                and b3.count(0) == quads
                and b1.count(0) >= max(1, int(quads * 0.5))
                and b0.count(0) <= int(quads * 0.05)
            ):
                try:
                    decoded = raw.decode("utf-32-le", errors="strict")
                    if _is_mostly_printable_text(decoded):
                        return decoded
                except UnicodeDecodeError:
                    pass
            if (
                b0.count(0) == quads
                and b1.count(0) == quads
                and b2.count(0) >= max(1, int(quads * 0.5))
                and b3.count(0) <= int(quads * 0.05)
            ):
                try:
                    decoded = raw.decode("utf-32-be", errors="strict")
                    if _is_mostly_printable_text(decoded):
                        return decoded
                except UnicodeDecodeError:
                    pass

    # 5. BOM-less UTF-16LE / UTF-16BE detection (NUL-interleaved ASCII/text)
    sample = raw[:4096]
    sample = sample[: len(sample) - (len(sample) % 2)]
    if len(sample) >= 4:
        even_bytes = sample[0::2]
        odd_bytes = sample[1::2]
        pairs = len(even_bytes)
        even_nulls = even_bytes.count(0)
        odd_nulls = odd_bytes.count(0)
        min_nulls = max(2, int(pairs * 0.25))
        max_other_nulls = int(pairs * 0.05)

        trimmed = raw[: len(raw) - (len(raw) % 2)]
        if odd_nulls >= min_nulls and even_nulls <= max_other_nulls:
            try:
                decoded = trimmed.decode("utf-16-le", errors="strict")
                if _is_mostly_printable_text(decoded):
                    return decoded
            except UnicodeDecodeError:
                pass
        if even_nulls >= min_nulls and odd_nulls <= max_other_nulls:
            try:
                decoded = trimmed.decode("utf-16-be", errors="strict")
                if _is_mostly_printable_text(decoded):
                    return decoded
            except UnicodeDecodeError:
                pass

    return None


_decode_scannable_text = decode_scannable_text


def _is_within_root(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _is_link_or_reparse(path: Path) -> bool:
    """Detect POSIX/Windows symlinks AND Windows NTFS directory junctions / reparse points."""
    try:
        if path.is_symlink():
            return True
    except OSError:
        return True
    is_junction = getattr(os.path, "isjunction", None)
    if callable(is_junction):
        try:
            if is_junction(path):
                return True
        except OSError:
            return True
    try:
        st = os.lstat(path)
        attrs = getattr(st, "st_file_attributes", 0)
        if attrs & 0x0400:  # FILE_ATTRIBUTE_REPARSE_POINT (NTFS junctions / symlinks)
            return True
    except OSError:
        return True
    return False


def collect_verified_read_path_files(
    read_paths: Sequence[str | Path],
    *,
    max_files: int = 200,
    max_bytes: int = 262_144,
    scan_content: bool = True,
) -> List[VerifiedReadFile]:
    """Fail-closed scan and snapshot verified scannable text files from ``--read-path`` inputs.

    Guarantees:
    - Rejects missing paths, symlinks or Windows NTFS junctions/reparse points escaping
      a granted directory, unreadable files/dirs, ``.env`` files (by raw or resolved name),
      ``> max_files`` total files, and ANY file ``> max_bytes`` (checked BEFORE binary/UTF-16
      classification!).
    - Decodes and scans UTF-8, UTF-16 (with or without BOM), and UTF-32 (with or without
      BOM) text files so UTF-16/UTF-32 secrets are caught instead of skipped as binary.
    - Excludes ``_SKIP_SCAN_DIRS`` (``.git``, ``node_modules``, ``.venv``, ``__pycache__``,
      etc.) and unscanned binary files from the returned ``VerifiedReadFile`` list and
      captures exact immutable ``content_bytes`` so staging NEVER re-walks host dirs (zero TOCTOU).
    """
    if max_files < 1 or max_bytes < 1:
        raise HarnessError(
            f"Invalid scan limits: max_files={max_files}, max_bytes={max_bytes} must be positive."
        )

    files_scanned = 0
    verified: List[VerifiedReadFile] = []

    def _on_walk_error(exc: OSError) -> None:
        raise HarnessError(
            f"Pre-flight --read-path scan could not traverse directory: {exc}. "
            "Refusing to grant --read-path access to unreadable directories."
        ) from exc

    def _assert_contained(entry_path: Path, root: Path, rel_display: str) -> Path:
        is_reparse = _is_link_or_reparse(entry_path)
        try:
            target_resolved = entry_path.resolve()
            real_resolved = Path(os.path.realpath(str(entry_path)))
        except OSError as exc:
            raise HarnessError(
                f"Pre-flight --read-path scan could not resolve '{rel_display}': {exc}."
            ) from exc
        if not _is_within_root(target_resolved, root) or not _is_within_root(real_resolved, root):
            kind_label = "symlink/junction" if is_reparse else "path"
            raise HarnessError(
                f"Pre-flight --read-path scan blocked {kind_label} '{rel_display}' escaping granted directory."
            )
        return target_resolved

    def _scan_one_file(
        file_path: Path,
        display: str,
        *,
        root_index: int,
        stage_relpath: Path,
        raw_name: Optional[str] = None,
        root_bound: Optional[Path] = None,
    ) -> None:
        nonlocal files_scanned
        resolved_file = _assert_contained(file_path, root_bound, display) if root_bound is not None else file_path.resolve()
        if scan_content and (
            _is_env_secret_filename(resolved_file.name)
            or _is_env_secret_filename(file_path.name)
            or (raw_name is not None and _is_env_secret_filename(raw_name))
        ):
            finding = SecretFinding(
                kind="env_file",
                line=1,
                start=0,
                end=len(file_path.name),
                preview=display,
            )
            raise SecretLeakError(
                f"Pre-flight --read-path scan blocked '{display}': .env files are forbidden inside "
                "--read-path. Remove .env files from the directory or pass clean individual files "
                "via --read-path <file>.",
                findings=(finding,),
            )
        files_scanned += 1
        if files_scanned > max_files:
            raise HarnessError(
                f"Pre-flight --read-path scan exceeded max_files={max_files} limit at '{display}'. "
                "Pass narrower subdirectories or clean individual files via --read-path <file>."
            )
        try:
            with resolved_file.open("rb") as fh:
                raw = fh.read(max_bytes + 1)
        except OSError as exc:
            raise HarnessError(
                f"Pre-flight --read-path scan could not read '{display}': {exc}. "
                "Refusing to grant --read-path access to unreadable files."
            ) from exc
        # Check size cap BEFORE binary / UTF-16 classification so >256 KiB binary or UTF-16
        # files ALWAYS fail closed!
        if len(raw) > max_bytes:
            raise HarnessError(
                f"Pre-flight --read-path scan blocked '{display}': file exceeds "
                f"max_bytes={max_bytes} scan cap. Split the file or pass a smaller clean file "
                "via --read-path <file>."
            )
        text = decode_scannable_text(raw)
        if text is None:
            return  # unscanned binary file: excluded from staged read scope
        if scan_content:
            findings = scan_secrets(text, file_ext=resolved_file.suffix.lower())
            if findings:
                details = "; ".join(
                    f"{f.kind} (line {f.line}: {f.preview})" for f in findings[:6]
                )
                extra = f" (+{len(findings) - 6} more)" if len(findings) > 6 else ""
                raise SecretLeakError(
                    f"Pre-flight --read-path scan blocked '{display}': {len(findings)} finding(s): "
                    f"{details}{extra}. Remove secrets from the directory or pass clean individual "
                    "files via --read-path <file>.",
                    findings=findings,
                )
        verified.append(
            VerifiedReadFile(
                root_index=root_index,
                source_path=resolved_file,
                stage_relpath=stage_relpath,
                content_bytes=raw,
            )
        )

    for idx, raw_rp in enumerate(read_paths):
        raw_path = Path(raw_rp)
        rp = raw_path.resolve()
        if not rp.exists():
            raise HarnessError(f"read_path does not exist: {raw_rp}")
        if rp.is_file():
            _scan_one_file(
                rp,
                rp.name,
                root_index=idx,
                stage_relpath=Path(f"{idx:02d}_{rp.name}"),
                raw_name=raw_path.name,
            )
            continue
        if not rp.is_dir():
            raise HarnessError(f"Unsupported read_path (not a regular file or directory): {raw_rp}")
        dir_label = rp.name or "root"
        for dirpath, dirnames, filenames in os.walk(rp, followlinks=False, onerror=_on_walk_error):
            safe_dirnames: List[str] = []
            for d in sorted(dirnames):
                if d in _SKIP_SCAN_DIRS:
                    continue
                dpath = Path(dirpath) / d
                try:
                    rel_d = dpath.relative_to(rp).as_posix()
                except ValueError:
                    rel_d = d
                _assert_contained(dpath, rp, rel_d)
                safe_dirnames.append(d)
            dirnames[:] = safe_dirnames

            for fname in sorted(filenames):
                fpath = Path(dirpath) / fname
                try:
                    rel_path = fpath.relative_to(rp)
                    rel = rel_path.as_posix()
                except ValueError:
                    rel_path = Path(fname)
                    rel = fname
                _scan_one_file(
                    fpath,
                    rel,
                    root_index=idx,
                    stage_relpath=Path(f"{idx:02d}_{dir_label}") / rel_path,
                    raw_name=fname,
                    root_bound=rp,
                )

    return verified


def scan_read_paths_for_secrets(
    read_paths: Sequence[str | Path],
    *,
    max_files: int = 200,
    max_bytes: int = 262_144,
) -> List[VerifiedReadFile]:
    """Fail-closed secret scan for ``--read-path`` files and directories.

    Returns the list of verified-clean scannable text files approved for staging.
    Raises ``SecretLeakError`` on ``.env`` files or secrets, and ``HarnessError`` on
    missing/unreadable paths, escaping symlinks, ``> max_files``, or ``> max_bytes``.
    """
    return collect_verified_read_path_files(
        read_paths,
        max_files=max_files,
        max_bytes=max_bytes,
        scan_content=True,
    )


def assert_no_secrets(text: str, *, source: str = "input") -> None:
    """Convenience fail-closed check raising ``SecretLeakError`` on any finding."""
    sanitize_text(text, redact=False, source=source)


__all__ = [
    "SecretFinding",
    "SecretLeakError",
    "VerifiedReadFile",
    "decode_scannable_text",
    "scan_secrets",
    "redact_secrets",
    "sanitize_text",
    "sanitize_json_value",
    "collect_verified_read_path_files",
    "scan_read_paths_for_secrets",
    "assert_no_secrets",
]
