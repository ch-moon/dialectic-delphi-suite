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
from typing import List, Optional, Tuple, Union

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

# Comprehensive SI / IEC prefix + base / derived / time / compound / ratio / currency unit grammar
_SI_PREFIX_PAT = r"(?:da|Ki|Mi|Gi|Ti|Pi|Ei|[QRYZEPTGMkhdcmμnpfazryq])"
_UNIT_BASE_PAT = (
    r"(?:percent|pct|Wh|VA|var|Ah|Hz|Pa|Wb|Bq|Gy|Sv|kat|mol|cd|lm|lx|rad|sr|bar|bps|Bps|bit|byte|"
    r"eV|cal|dBm|dBW|dB|ppm|ppb|ppt|bp|rpm|secs|sec|mins|min|hrs|hr|days|day|weeks|week|wk|wks|"
    r"months|month|mo|years|year|yrs|yr|USD|EUR|GBP|JPY|KRW|CNY|CHF|CAD|AUD|"
    r"Ω|W|V|A|F|H|S|T|N|J|C|K|L|l|g|m|s|B|b|h)"
)
_DENOM_ATOM_PAT = (
    rf"(?:{_SI_PREFIX_PAT}?{_UNIT_BASE_PAT}|"
    r"second|seconds|minute|minutes|hour|hours|req|reqs|request|requests|op|ops|tx|user|users|node|nodes|core|cores)"
)
_UNIT_DENOM_PAT = rf"(?:/{_DENOM_ATOM_PAT})"
_UNIT_DENOM_SPACED_PAT = rf"(?:(?:[ \t]*/[ \t]*|[ \t]+per[ \t]+){_DENOM_ATOM_PAT})(?![A-Za-zΩμ])"
_UNIT_DENOM_TIGHT_PAT = r"(?:/[A-Za-zΩμ]+)(?![A-Za-zΩμ])"
_UNIT_DENOM_ANY_PAT = rf"(?:{_UNIT_DENOM_SPACED_PAT}|{_UNIT_DENOM_TIGHT_PAT})"

# Full SI/IEC/ratio/currency unit grammar (after canonicalizing `/` spacing)
_SI_UNIT_FULL_RE = re.compile(
    rf"^(?:(?:°[CF]|%(?:pt|p)?|‰|‱|[$€£¥₩]|{_SI_PREFIX_PAT}?{_UNIT_BASE_PAT}){_UNIT_DENOM_PAT}?|{_UNIT_DENOM_PAT})$"
)

# Standalone unambiguous SI/IEC/ratio/currency symbols (used when NOT attached to a number;
# excludes ambiguous lowercase English words like "as", "am", "at", "in", "is", "pm", "da", "cd").
_STANDALONE_UNIT_BASE_UPPER = (
    r"(?:Wh|VA|Ah|Hz|Pa|Wb|Bq|Gy|Sv|Ω|W|V|A|F|H|S|T|N|J|C|K|L|B)"
)
_STANDALONE_SI_UNIT_RE = re.compile(
    rf"(?<![A-Za-zΩμ])("
    rf"(?:°[CF]|%(?:pt|p)?|‰|‱|[$€£¥₩])(?:{_UNIT_DENOM_ANY_PAT})?"
    rf"|dBm|dBW"
    rf"|{_SI_PREFIX_PAT}{_STANDALONE_UNIT_BASE_UPPER}(?:{_UNIT_DENOM_ANY_PAT})?"
    rf"|(?:Ki|Mi|Gi|Ti|Pi|Ei|[YZEPTGMkmnμpf])(?:bps|Bps|bit|byte|bar|cal|mol|rad|eV|b|s|m|g|l)(?:{_UNIT_DENOM_ANY_PAT})?"
    rf")(?![A-Za-zΩμ])"
)

# Parenthesized unit annotations preceded by whitespace (e.g. `Cost ($) > 100`, `Cost ($/day) > 100`,
# `Latency (ms) > 100`, `Latency (s) > 100`, `Cost (USD / yr) > 100`; ignores plural `error(s)`!)
_PAREN_UNIT_ATOM = (
    rf"(?:°[CF]|%(?:pt|p)?|‰|‱|[$€£¥₩]|USD|EUR|GBP|JPY|KRW|CNY|CHF|CAD|AUD|"
    rf"ms|sec|secs|min|mins|hr|hrs|day|days|wk|mo|yr|yrs|s|h|{_SI_PREFIX_PAT}?{_UNIT_BASE_PAT})"
)
_PAREN_UNIT_RE = re.compile(
    rf"(?<=\s)\([ \t]*({_PAREN_UNIT_ATOM}(?:{_UNIT_DENOM_ANY_PAT})?)[ \t]*\)"
)

# Unified prefix currency + signed quantity + optional scale + optional spaced/tight `/denom` or `per denom`
# (handles `-$100`, `$-100`, `$100/day`, `$100 / yr`, `$100 per day`, `$10M/yr`, `€100`)
_PREFIX_CURRENCY_NUM_RE = re.compile(
    rf"(?<![A-Za-z0-9_.])([+\-]?)[ \t]*([$€£¥₩])[ \t]*([+\-]?{NUM_CORE_PATTERN}){_NUM_END_GUARD}"
    rf"(?:[ \t]*([kKmMbBtT])(?![A-Za-zΩμ]))?"
    rf"({_UNIT_DENOM_ANY_PAT})?"
)

# Unified quantity + attached/spaced unit symbol + optional spaced/tight `/denom` or `per denom`
# (handles `0.5%.`, `0.5% / yr`, `0.5% / day`, `0.5%p`, `100 MB / s`, `1 MΩ로`, `100€`)
_QTY_UNIT_RE = re.compile(
    rf"(?<![A-Za-z0-9_.])([+\-]?{NUM_CORE_PATTERN}){_NUM_END_GUARD}[ \t]*"
    rf"((?:°[CF]|%(?:pt|p)?|‰|‱|[$€£¥₩]|[A-Za-zΩμ][A-Za-zΩμ]*)(?:{_UNIT_DENOM_ANY_PAT})?)"
    r"(?![A-Za-zΩμ])"
)

# Unitless numeric rate (`100 / day`, `100/s`, `100 per yr`)
_QTY_RATE_ONLY_RE = re.compile(
    rf"(?<![A-Za-z0-9_.])([+\-]?{NUM_CORE_PATTERN}){_NUM_END_GUARD}"
    rf"({_UNIT_DENOM_SPACED_PAT})"
)

_NON_UNIT_WORDS_AFTER_NUM = frozenset({
    "a", "an", "and", "any", "all", "are", "as", "at", "avg", "be", "by",
    "do", "for", "from", "go", "has", "had", "have", "if", "in", "is", "it", "item",
    "items", "max", "mode", "modes", "more", "new", "no", "not", "of", "old", "on",
    "one", "or", "out", "per", "run", "runs", "set", "so", "step", "steps",
    "ten", "the", "time", "times", "to", "try", "two", "up", "use", "user", "users", "via",
    "was", "way", "ways", "we", "with",
})

_UNIT_SLASH_SPACE_RE = re.compile(r"[ \t]*/[ \t]*")
_UNIT_PER_RE = re.compile(r"[ \t]+per[ \t]+", re.IGNORECASE)


def _canonicalize_unit_token(raw_unit: str) -> str:
    """Normalize slash / `per` spacing inside compound units (`% / yr` -> `%/yr`, `$ per day` -> `$/day`)."""
    u = raw_unit.strip()
    u = _UNIT_PER_RE.sub("/", u)
    u = _UNIT_SLASH_SPACE_RE.sub("/", u)
    return u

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
    canon = _canonicalize_unit_token(token)
    if not canon:
        return False
    if canon in ("%", "%p", "%pt", "‰", "‱", "$", "€", "£", "¥", "₩"):
        return True
    low = canon.lower()
    if low in _NON_UNIT_WORDS_AFTER_NUM and not any(ch in canon for ch in ("Ω", "μ", "°", "/")):
        return False
    if _SI_UNIT_FULL_RE.fullmatch(canon):
        return True
    if any(ch in canon for ch in ("Ω", "μ", "°", "/", "%", "‰", "‱", "$", "€", "£", "¥", "₩")):
        # If `/` is present with a non-unit prose word numerator (e.g. "run/day"), verify numerator isn't a stopword
        if "/" in canon:
            num_part = canon.split("/", 1)[0]
            if num_part and num_part.lower() in _NON_UNIT_WORDS_AFTER_NUM:
                return False
        return True
    # Preserve arbitrary short unit symbols after numbers (e.g. mixed-case like mFoo/dBm,
    # all-uppercase 1-4 chars, or SI-prefix + short stem <= 5 chars not in common English words)
    if len(canon) <= 6 and any(c.isupper() for c in canon[1:]):
        return True
    if 1 <= len(canon) <= 4 and canon.isupper():
        return True
    if 2 <= len(canon) <= 5 and canon[0] in "QRYZEPTGMkhdcmμnpfazryq" and canon[1:].islower():
        if low not in _NON_UNIT_WORDS_AFTER_NUM:
            return True
    return False


def _build_prefix_currency_unit(sym: str, scale: Optional[str], denom: Optional[str]) -> str:
    raw = sym + (scale or "") + (denom or "")
    return _canonicalize_unit_token(raw)


def extract_case_sensitive_units(text: str) -> List[str]:
    """Extract ordered canonicalized case-sensitive unit symbols from text (quantity-attached, parenthesized, & standalone)."""
    translated = translate_math_unicode(text)
    found: List[Tuple[int, str]] = []
    occupied: List[Tuple[int, int]] = []

    def _overlaps(span: Tuple[int, int]) -> bool:
        return any(span[0] < oe and span[1] > os for os, oe in occupied)

    for m in _PREFIX_CURRENCY_NUM_RE.finditer(translated):
        span = m.span()
        if _overlaps(span):
            continue
        occupied.append(span)
        unit = _build_prefix_currency_unit(m.group(2), m.group(4), m.group(5))
        found.append((m.start(2), unit))

    for m in _QTY_UNIT_RE.finditer(translated):
        raw_unit = m.group(2)
        if _is_case_sensitive_unit_after_num(raw_unit):
            span = m.span(2)
            if _overlaps(span):
                continue
            occupied.append(span)
            found.append((span[0], _canonicalize_unit_token(raw_unit)))

    for m in _QTY_RATE_ONLY_RE.finditer(translated):
        span = m.span(2)
        if _overlaps(span):
            continue
        occupied.append(span)
        found.append((span[0], _canonicalize_unit_token(m.group(2))))

    for m in _PAREN_UNIT_RE.finditer(translated):
        span = m.span(1)
        if _overlaps(span):
            continue
        unit = _canonicalize_unit_token(m.group(1))
        if unit.lower() in _NON_UNIT_WORDS_AFTER_NUM and unit.islower():
            continue
        occupied.append(span)
        found.append((span[0], unit))

    for m in _STANDALONE_SI_UNIT_RE.finditer(translated):
        span = m.span(1)
        if _overlaps(span):
            continue
        unit = _canonicalize_unit_token(m.group(1))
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

    # 0. Stash signed prefix currency + quantity + optional `/denom` FIRST
    #    (`-$100` != `$100` != `$100/day` != `$100/yr` != `€100` != `-100`)
    def _repl_prefix_currency(m: re.Match[str]) -> str:
        raw_num = _combine_currency_sign_and_num(m.group(1), m.group(3))
        unit = _build_prefix_currency_unit(m.group(2), m.group(4), m.group(5))
        return _stash_unit(unit) + _stash_num(raw_num)

    protected = _PREFIX_CURRENCY_NUM_RE.sub(_repl_prefix_currency, translated)

    # 1. Stash quantity + case-sensitive unit pairs (incl. spaced `/ yr`, `per day`) NEXT
    def _repl_qty_unit(m: re.Match[str]) -> str:
        raw_num = m.group(1)
        raw_unit = m.group(2)
        if _is_case_sensitive_unit_after_num(raw_unit):
            return _stash_num(raw_num) + _stash_unit(_canonicalize_unit_token(raw_unit))
        return _stash_num(raw_num) + " " + raw_unit

    protected = _QTY_UNIT_RE.sub(_repl_qty_unit, protected)

    # 1b. Stash unitless numeric rates (`100 / day` != `100 / yr`)
    protected = _QTY_RATE_ONLY_RE.sub(
        lambda m: _stash_num(m.group(1)) + _stash_unit(_canonicalize_unit_token(m.group(2))),
        protected,
    )

    # 2. Stash remaining standalone numbers (including leading-dot `.5`, signed `-10`, `1e3`)
    protected = SIGNED_NUM_RE.sub(lambda m: _stash_num(m.group(0)), protected)

    # 3a. Stash parenthesized unit annotations (`Cost ($) > 100`, `Latency (ms) > 100`)
    def _repl_paren_unit(m: re.Match[str]) -> str:
        unit = _canonicalize_unit_token(m.group(1))
        if unit.lower() in _NON_UNIT_WORDS_AFTER_NUM and unit.islower():
            return m.group(0)
        return "(" + _stash_unit(unit) + ")"

    protected = _PAREN_UNIT_RE.sub(_repl_paren_unit, protected)

    # 3b. Stash remaining standalone unambiguous SI/ratio/currency symbols (`MΩ로`, `MWh로`, `$`, `%`)
    def _repl_standalone_unit(m: re.Match[str]) -> str:
        unit = _canonicalize_unit_token(m.group(1))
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
