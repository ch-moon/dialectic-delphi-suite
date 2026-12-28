"""Shared canonical numeric, operator, and case-sensitive SI/physical unit normalization.

Used consistently across FMEA, NGT, SODA, and runner seed deduplication so:
- Signed decimals, leading-dot decimals (``.5`` != ``5``), and scientific notation
  (``1e3`` != ``1e6``, ``1.5e-3``) are extracted and normalized accurately.
- Case-sensitive SI/IEC/physical/computing units (``MW`` != ``mW``, ``MΩ`` != ``mΩ``,
  ``MWh`` != ``mWh``, ``MB/s`` != ``Mb/s``, ``pF`` != ``PF``, ``Ms`` != ``ms``) preserve
  exact case even when glued to digits or Korean postpositions (``1 MΩ로``, ``1 MWh로``).
- Unicode math operators and unit glyphs (``≤``, ``≥``, ``≠``, ``−``, ``Ω``, ``µ``, ``℃``)
  canonicalize cleanly without corrupting ordinary English words.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re
from typing import List, Tuple, Union

UNICODE_OP_AND_UNIT_TRANSLATION = str.maketrans({
    "≤": "<=",
    "≥": ">=",
    "≠": "!=",
    "＜": "<",
    "＞": ">",
    "＝": "=",
    "−": "-",
    "＋": "+",
    "％": "%",
    "Ω": "Ω",  # U+2126 OHM SIGN -> U+03A9 GREEK CAPITAL LETTER OMEGA
    "µ": "μ",  # U+00B5 MICRO SIGN -> U+03BC GREEK SMALL LETTER MU
    "℃": "°C",
    "℉": "°F",
})

# Matches signed decimals, leading-dot decimals (.5, -.5), and scientific notation (1e3, 1.5e-3).
# Trailing lookahead forbids continuing digits, decimal continuations (.\d), and exponent
# continuations ([eE][+-]?\d) so sentence-ending periods ("10.", ".5.", "1e3.") are NEVER dropped
# and scientific notation never partially backtracks ("1e3." -> "1").
NUM_CORE_PATTERN = r"(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+\-]?\d+)?"
_NUM_END_GUARD = r"(?![0-9]|\.\d|[eE][+\-]?\d)"
SIGNED_NUM_RE = re.compile(rf"(?<![A-Za-z0-9_.])[+\-]?{NUM_CORE_PATTERN}{_NUM_END_GUARD}")
# Also capture multi-dot version tuples (e.g. "1.2.3" != "1.2.4") in document order
_VERSION_TUPLE_RE = re.compile(r"(?<![A-Za-z0-9_.])\d+(?:\.\d+){2,}(?![0-9]|\.\d)")

# Comprehensive SI / IEC prefix + base / derived / compound / ratio unit grammar
_SI_PREFIX_PAT = r"(?:da|Ki|Mi|Gi|Ti|Pi|Ei|[QRYZEPTGMkhdcmμnpfazryq])"
_UNIT_BASE_PAT = (
    r"(?:percent|pct|Wh|VA|var|Ah|Hz|Pa|Wb|Bq|Gy|Sv|kat|mol|cd|lm|lx|rad|sr|bar|bps|Bps|bit|byte|"
    r"eV|cal|dBm|dBW|dB|ppm|ppb|ppt|bp|rpm|min|hr|Ω|W|V|A|F|H|S|T|N|J|C|K|L|l|g|m|s|B|b|h)"
)
_UNIT_DENOM_PAT = rf"(?:/(?:{_SI_PREFIX_PAT}?{_UNIT_BASE_PAT}|min|hr|day|yr|h|s|m|L|g|mol))"

# Full SI/IEC/ratio/currency unit grammar (used when immediately following a numeric quantity)
_SI_UNIT_FULL_RE = re.compile(
    rf"^(?:(?:°[CF]|%(?:pt|p)?|‰|‱|[$€£¥₩]|{_SI_PREFIX_PAT}?{_UNIT_BASE_PAT}){_UNIT_DENOM_PAT}?)$"
)

# Standalone multi-char unambiguous SI/IEC/ratio symbols (used when NOT preceded by a number;
# excludes ambiguous lowercase English words like "as", "am", "at", "in", "is", "pm", "da", "cd").
_STANDALONE_UNIT_BASE_UPPER = (
    r"(?:Wh|VA|Ah|Hz|Pa|Wb|Bq|Gy|Sv|Ω|W|V|A|F|H|S|T|N|J|C|K|L|B)"
)
_STANDALONE_SI_UNIT_RE = re.compile(
    rf"(?<![A-Za-zΩμ])("
    rf"(?:°[CF]|%(?:pt|p)?|‰|‱){_UNIT_DENOM_PAT}?"
    rf"|dBm|dBW"
    rf"|{_SI_PREFIX_PAT}{_STANDALONE_UNIT_BASE_UPPER}{_UNIT_DENOM_PAT}?"
    rf"|(?:Ki|Mi|Gi|Ti|Pi|Ei|[YZEPTGMkmnμpf])(?:bps|Bps|bit|byte|bar|cal|mol|rad|eV|b|s|m|g|l){_UNIT_DENOM_PAT}?"
    rf")(?![A-Za-zΩμ])"
)

# Quantity + attached/spaced unit symbol (incl. %, %p, %/yr, ‰, ‱, trailing currency;
# stops BEFORE Korean postpositions or punctuation!). `_NUM_END_GUARD` prevents `1e3.` backtracking.
_QTY_UNIT_RE = re.compile(
    rf"(?<![A-Za-z0-9_.])([+\-]?{NUM_CORE_PATTERN}){_NUM_END_GUARD}[ \t]*"
    r"((?:°[CF]|%(?:pt|p)?|‰|‱|[$€£¥₩]|[A-Za-zΩμ][A-Za-zΩμ]*)(?:/[A-Za-zΩμ]+)?)"
    r"(?![A-Za-zΩμ])"
)

_NON_UNIT_WORDS_AFTER_NUM = frozenset({
    "a", "an", "and", "any", "all", "are", "as", "at", "avg", "be", "by", "day", "days",
    "do", "for", "from", "go", "has", "had", "have", "hrs", "if", "in", "is", "it", "item",
    "items", "max", "min", "mode", "modes", "more", "new", "no", "not", "of", "old", "on",
    "one", "or", "out", "per", "run", "runs", "sec", "secs", "set", "so", "step", "steps",
    "ten", "the", "time", "times", "to", "try", "two", "up", "use", "user", "users", "via",
    "was", "way", "ways", "we", "week", "weeks", "with", "year", "years",
})

# Prefix currency with optional leading sign before OR after currency symbol (`-$100`, `$-100`, `$100`, `-€50`)
_PREFIX_CURRENCY_NUM_RE = re.compile(
    rf"(?<![A-Za-z0-9_.])([+\-]?)[ \t]*([$€£¥₩])[ \t]*([+\-]?{NUM_CORE_PATTERN}){_NUM_END_GUARD}"
)

_STANDALONE_BANG_RE = re.compile(r"!(?!=)")
_NON_DECIMAL_DOT_RE = re.compile(r"\.(?!\d)")
_STRIP_PUNCT_RE = re.compile(r"[^\w\s.<>=!+\-%‰‱°Ωμ$€£¥₩/\x00]+", flags=re.UNICODE)
_OP_TOKEN_RE = re.compile(r"(<=|>=|!=|==|[<>=+\-%‰‱])")
_WS_RE = re.compile(r"\s+")

_PLACEHOLDER_RE = re.compile(r"\x00([nu])(\d+)\x00")


def translate_math_unicode(text: str) -> str:
    """Translate Unicode comparison operators and unit glyphs to canonical ASCII/SI forms."""
    return (text or "").translate(UNICODE_OP_AND_UNIT_TRANSLATION)


def _parse_canonical_number(raw: str) -> Union[Decimal, str]:
    cleaned = raw.strip()
    try:
        dec = Decimal(cleaned)
        if not dec.is_finite():
            return cleaned.lower()
        # Guard against adversarial huge exponents (e.g. 1e9999999)
        if abs(dec.adjusted()) > 50:
            return cleaned.lower()
        return dec
    except (InvalidOperation, ValueError):
        return cleaned.lower()


def _format_canonical_number(raw: str) -> str:
    val = _parse_canonical_number(raw)
    if isinstance(val, str):
        return val
    if val == 0:
        return "0"
    norm = val.normalize()
    if abs(norm.adjusted()) <= 18:
        out = format(norm, "f")
        if "." in out:
            out = out.rstrip("0").rstrip(".")
        return out
    return str(norm).lower()


def _combine_currency_sign_and_num(outer_sign: str, inner_num: str) -> str:
    if outer_sign and not inner_num.startswith(("+", "-")):
        return outer_sign + inner_num
    return inner_num


def extract_canonical_numbers(text: str) -> List[Union[Decimal, str]]:
    """Extract all signed decimal / leading-dot / scientific values, signed currency values, and version tuples."""
    translated = translate_math_unicode(text)
    found: List[Tuple[int, Union[Decimal, str]]] = []
    occupied: List[Tuple[int, int]] = []

    for m in _VERSION_TUPLE_RE.finditer(translated):
        span = m.span()
        occupied.append(span)
        found.append((span[0], m.group(0)))

    for m in _PREFIX_CURRENCY_NUM_RE.finditer(translated):
        span = m.span()
        if any(span[0] < oe and span[1] > os for os, oe in occupied):
            continue
        occupied.append(span)
        raw_num = _combine_currency_sign_and_num(m.group(1), m.group(3))
        found.append((span[0], _parse_canonical_number(raw_num)))

    for m in SIGNED_NUM_RE.finditer(translated):
        span = m.span()
        if any(span[0] < oe and span[1] > os for os, oe in occupied):
            continue
        found.append((span[0], _parse_canonical_number(m.group(0))))

    found.sort(key=lambda item: item[0])
    return [val for _, val in found]


def _is_case_sensitive_unit_after_num(token: str) -> bool:
    if not token:
        return False
    if token in ("%", "%p", "%pt", "‰", "‱", "$", "€", "£", "¥", "₩"):
        return True
    low = token.lower()
    if low in _NON_UNIT_WORDS_AFTER_NUM and not any(ch in token for ch in ("Ω", "μ", "°", "/")):
        return False
    if _SI_UNIT_FULL_RE.fullmatch(token):
        return True
    if any(ch in token for ch in ("Ω", "μ", "°", "/", "%", "‰", "‱", "$", "€", "£", "¥", "₩")):
        return True
    # Preserve arbitrary short unit symbols after numbers (e.g. mixed-case like mFoo/dBm,
    # all-uppercase 1-4 chars, or SI-prefix + short stem <= 5 chars not in common English words)
    if len(token) <= 6 and any(c.isupper() for c in token[1:]):
        return True
    if 1 <= len(token) <= 4 and token.isupper():
        return True
    if 2 <= len(token) <= 5 and token[0] in "QRYZEPTGMkhdcmμnpfazryq" and token[1:].islower():
        if low not in _NON_UNIT_WORDS_AFTER_NUM:
            return True
    return False


def extract_case_sensitive_units(text: str) -> List[str]:
    """Extract ordered case-sensitive unit symbols from text (quantity-attached & standalone)."""
    translated = translate_math_unicode(text)
    found: List[Tuple[int, str]] = []
    occupied: List[Tuple[int, int]] = []

    for m in _PREFIX_CURRENCY_NUM_RE.finditer(translated):
        span = m.span(2)
        if any(span[0] < oe and span[1] > os for os, oe in occupied):
            continue
        occupied.append(span)
        found.append((span[0], m.group(2)))

    for m in _QTY_UNIT_RE.finditer(translated):
        unit = m.group(2)
        if _is_case_sensitive_unit_after_num(unit):
            span = m.span(2)
            if any(span[0] < oe and span[1] > os for os, oe in occupied):
                continue
            occupied.append(span)
            found.append((span[0], unit))

    for m in _STANDALONE_SI_UNIT_RE.finditer(translated):
        span = m.span(1)
        if any(span[0] < oe and span[1] > os for os, oe in occupied):
            continue
        unit = m.group(1)
        if unit.lower() in _NON_UNIT_WORDS_AFTER_NUM and unit.islower():
            continue
        occupied.append(span)
        found.append((span[0], unit))

    found.sort(key=lambda item: item[0])
    return [unit for _, unit in found]


def normalize_math_text(text: str) -> str:
    """Normalize text while preserving canonical signed/scientific numbers, operators, and exact SI unit case.

    Preserves:
    - Exact decimal & scientific values (``.5`` -> ``0.5`` != ``5``, ``1e3`` -> ``1000`` != ``1e6``)
    - Signed numbers (``-10`` != ``10``)
    - Comparison/math operators (``<=``, ``>=``, ``!=``, ``==``, ``<``, ``>``, ``=``, ``+``, ``-``, ``%``)
    - Exact case of SI/IEC/physical unit symbols even when glued to digits or Korean postpositions
      (``"저항을 1 MΩ로 제한"`` != ``"저항을 1 mΩ로 제한"``, ``"1 MWh로"`` != ``"1 mWh로"``)
    """
    translated = translate_math_unicode(text).strip()
    if not translated:
        return ""

    num_tokens: List[str] = []
    unit_tokens: List[str] = []

    def _stash_num(raw_num: str) -> str:
        idx = len(num_tokens)
        num_tokens.append(_format_canonical_number(raw_num))
        return f" \x00n{idx}\x00 "

    def _stash_unit(unit: str) -> str:
        idx = len(unit_tokens)
        unit_tokens.append(unit)
        return f" \x00u{idx}\x00 "

    # 0. Stash signed prefix currency + quantity FIRST (`-$100` != `$100` != `€100` != `-100`)
    def _repl_prefix_currency(m: re.Match[str]) -> str:
        raw_num = _combine_currency_sign_and_num(m.group(1), m.group(3))
        return _stash_unit(m.group(2)) + _stash_num(raw_num)

    protected = _PREFIX_CURRENCY_NUM_RE.sub(_repl_prefix_currency, translated)

    # 1. Stash quantity + case-sensitive unit pairs NEXT (before lowercasing or punctuation strip)
    def _repl_qty_unit(m: re.Match[str]) -> str:
        raw_num = m.group(1)
        unit = m.group(2)
        if _is_case_sensitive_unit_after_num(unit):
            return _stash_num(raw_num) + _stash_unit(unit)
        return _stash_num(raw_num) + " " + unit

    protected = _QTY_UNIT_RE.sub(_repl_qty_unit, protected)

    # 2. Stash remaining standalone numbers (including leading-dot `.5`, signed `-10`, `1e3`)
    protected = SIGNED_NUM_RE.sub(lambda m: _stash_num(m.group(0)), protected)

    # 3. Stash remaining standalone unambiguous SI unit symbols (e.g. `MΩ로`, `MWh로`, `MW`, `mW`)
    def _repl_standalone_unit(m: re.Match[str]) -> str:
        unit = m.group(1)
        if unit.lower() in _NON_UNIT_WORDS_AFTER_NUM and unit.islower():
            return unit
        return _stash_unit(unit)

    protected = _STANDALONE_SI_UNIT_RE.sub(_repl_standalone_unit, protected)

    # 4. Standard punctuation / operator cleanup + lowercase ONLY non-protected text
    cleaned = _STANDALONE_BANG_RE.sub(" ", protected)
    cleaned = _NON_DECIMAL_DOT_RE.sub(" ", cleaned)
    cleaned = _STRIP_PUNCT_RE.sub(" ", cleaned)
    cleaned = _OP_TOKEN_RE.sub(r" \1 ", cleaned)
    cleaned = cleaned.lower()

    # 5. Restore canonical numbers and exact-case unit symbols
    def _restore(m: re.Match[str]) -> str:
        kind, idx_s = m.group(1), int(m.group(2))
        return num_tokens[idx_s] if kind == "n" else unit_tokens[idx_s]

    restored = _PLACEHOLDER_RE.sub(_restore, cleaned)
    return _WS_RE.sub(" ", restored).strip()


__all__ = [
    "UNICODE_OP_AND_UNIT_TRANSLATION",
    "NUM_CORE_PATTERN",
    "SIGNED_NUM_RE",
    "translate_math_unicode",
    "extract_canonical_numbers",
    "extract_case_sensitive_units",
    "normalize_math_text",
]
