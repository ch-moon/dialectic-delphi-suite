"""Delphi statistical utilities: cryptographic blind shuffle, speaker scrubbing, numeric convergence."""

from __future__ import annotations

import math
import random
import re
import statistics
from typing import Any, Dict, List, Optional, Sequence

# ASCII alphanumeric-only boundaries (EXCLUDING '_' so panel IDs like 'p_claude'
# and English names followed by Korean particles like 'Claude는' are scrubbed cleanly).
_LB = r"(?<![A-Za-z0-9])"
_RB = r"(?![A-Za-z0-9])"

# Product/service suffixes that indicate legitimate agenda topics rather than LLM self-IDs
_GOOGLE_PRODUCT_NEG_LA = (
    r"(?!\s+(?:Cloud|Workspace|Drive|Docs|Sheets|Slides|Meet|Calendar|Mail|"
    r"Analytics|Maps|Play|Search|OAuth|login|signin|sign-in|SSO|Auth|Account|"
    r"Fonts|BigQuery|Kubernetes|Ads|Pay|Chrome|Android|Pixel|Photos|Translate|"
    r"Scholar|Compute|Storage|Pub/Sub|GKE)(?![A-Za-z0-9]))"
)
_OPENAI_PRODUCT_NEG_LA = (
    r"(?!\s+(?:API|SDK|Embeddings?|Whisper|DALL-?E|Moderation|Batch|Realtime|Responses)(?![A-Za-z0-9]))"
)
_ANTHROPIC_PRODUCT_NEG_LA = (
    r"(?!\s+(?:API|SDK)(?![A-Za-z0-9]))"
)

# Ordered longest-first so compound model names, panel IDs, and self-IDs mask cleanly in one span.
# NOTE: Do NOT match bare "cursor" (breaks "cursor-based pagination", "PostgreSQL cursor") or
# bare "Google" (breaks "Google login", "Google Cloud", "Google Workspace") outside explicit
# speaker/model/tool contexts!
_SPEAKER_PATTERNS: Sequence[str] = (
    # Prefixed panelist IDs (e.g. p_claude, p_codex_1, p_cursor, seat_grok, panel_agy)
    rf"{_LB}(?:p|panel|seat|expert|chair)_(?:claude|codex|gemini|grok|agy|cursor|composer|openai|anthropic|xai|google)(?:[_-][A-Za-z0-9._-]+)?{_RB}",
    # Explicit Cursor CLI/agent identifiers (NOT generic "cursor-based"!)
    rf"{_LB}cursor-(?:agent|grok|cli){_RB}",
    rf"{_LB}Cursor\s+(?:CLI|Agent|IDE|model){_RB}",
    # Hyphenated model/CLI identifiers (with optional trailing codename like "GPT-6.3 Astra")
    rf"{_LB}(?:claude|gpt|gemini|grok|codex|antigravity|anthropic|openai|agy)-[A-Za-z0-9._-]*[A-Za-z0-9](?:\s+(?:Astra|Sol|Carbon|Neon|Pro|Mini|Turbo|High|XHigh|Heavy|Fast|Ultra))?{_RB}",
    # Compound human-readable model / CLI names
    rf"{_LB}Claude\s+(?:Code|Opus|Sonnet|Haiku|Fable)(?:\s+\d+(?:\.\d+)*)?{_RB}",
    rf"{_LB}GPT\s*\d+(?:\.\d+)*o?(?:\s+(?:Astra|Sol|Pro|Mini|Turbo|High|XHigh))?{_RB}",
    rf"{_LB}Gemini(?:\s+\d+(?:\.\d+)*)?(?:\s+(?:Carbon|Neon|Pro|Flash|Ultra))(?:\s+(?:High|XHigh))?{_RB}",
    rf"{_LB}Gemini\s+\d+(?:\.\d+)*{_RB}",
    rf"{_LB}Grok(?:\s+\d+(?:\.\d+)*)?(?:\s+(?:High|XHigh|Mini|Fast|Heavy))?{_RB}",
    rf"{_LB}Codex(?:\s+CLI)?{_RB}",
    rf"{_LB}Agy(?:\s+CLI)?{_RB}",
    rf"{_LB}Google\s+DeepMind{_RB}",
    rf"{_LB}Google\s+AI(?:\s+Studio)?{_RB}",
    # Explicit speaker/model contexts for ambiguous terms ("Composer", "Cursor", "Google")
    rf"{_LB}Composer(?=(?:'s|\s+(?:I|agent|model|believes|thinks|argues|recommends|notes|agrees|disagrees|said|suggests)(?![A-Za-z0-9])|(?:는|은|가|이|의|에서)))",
    rf"{_LB}Cursor(?=(?:'s\s+(?:model|agent|opinion|view|stance|response|verdict|analysis)|\s+(?:said|argued|recommended|believes|thinks|notes|agrees|disagrees)(?![A-Za-z0-9])|(?:는|은|가|이|의\s*(?:모델|판단|견해|의견))))",
    rf"{_LB}Google(?=(?:'s\s+(?:model|models|LLM|assistant|agent|opinion|view|stance|response|verdict|analysis)|\s+(?:model|models|LLM|assistant|agent|said|argued|recommended|believes|thinks|notes|agrees|disagrees)(?![A-Za-z0-9])|(?:의\s*(?:모델|판단|견해|의견|응답|입장|시각|평가)|는|은|가|이|에서)))",
    # Standalone lab / model family names (preserving agenda product nouns like "OpenAI API")
    rf"{_LB}Anthropic{_ANTHROPIC_PRODUCT_NEG_LA}{_RB}",
    rf"{_LB}OpenAI{_OPENAI_PRODUCT_NEG_LA}{_RB}",
    rf"{_LB}ChatGPT{_RB}",
    rf"{_LB}Claude{_RB}",
    rf"{_LB}Codex{_RB}",
    rf"{_LB}Gemini{_RB}",
    rf"{_LB}Antigravity{_RB}",
    rf"{_LB}DeepMind{_RB}",
    rf"{_LB}Grok{_RB}",
    rf"{_LB}x\.?AI{_RB}",
    # Korean brand/model self-references (Google/구글 only in speaker/AI context so "구글 클라우드"/"구글 로그인" stay intact)
    r"클로드(?:\s*(?:코드|오푸스|소넷|하이쿠))?",
    r"앤스로픽",
    r"코덱스",
    r"오픈\s*(?:AI|에이아이)(?!\s*(?:API|SDK))",
    r"제미나이(?:\s*\d+(?:\.\d+)?)?",
    r"안티그래비티",
    r"딥마인드",
    r"구글\s*(?:딥마인드|AI)",
    r"구글(?=(?:의\s*(?:모델|판단|견해|의견|응답|입장|평가)|는|은|가|이|에서))",
    r"그록(?:\s*\d+(?:\.\d+)?)?",
)

# Technical cursor phrases that MUST be preserved verbatim (even with Korean particles,
# e.g. "DB cursor는", "SQL cursor가", "pagination cursor는", "PostgreSQL cursor",
# "cursor-based pagination").
_KEEP_TECH_CURSOR_PATTERN = (
    rf"(?P<keep>"
    rf"{_LB}(?:DB|SQL|database|PostgreSQL|Postgres|MySQL|SQLite|Oracle|table|row|mouse|text|caret|pagination|scroll|blinking?|query|stream|file)\s+cursor{_RB}"
    rf"|{_LB}cursor-based{_RB}"
    rf"|{_LB}cursor\s+pagination{_RB}"
    rf")"
)

_COMBINED_SPEAKER_RE = re.compile(
    _KEEP_TECH_CURSOR_PATTERN + "|" + "|".join(_SPEAKER_PATTERNS),
    flags=re.IGNORECASE,
)
# Prefix-preserving self-ID scrubber for ambiguous names ("As Composer ...", "As Cursor ...", "As Google ...")
_PREFIXED_SELF_ID_RE = re.compile(
    rf"({_LB}(?:As|I\s+am|I'm|built\s+by|made\s+by|developed\s+by|trained\s+by)\s+)(?:Composer|Cursor|Google{_GOOGLE_PRODUCT_NEG_LA}){_RB}",
    flags=re.IGNORECASE,
)
_ASCII_ONLY_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _index_to_letter_tag(idx: int) -> str:
    """Convert 0-based index to A..Z, then A1..Z1, etc."""
    if idx < 26:
        return chr(65 + idx)
    return f"{chr(65 + (idx % 26))}{idx // 26}"


def delphi_blind_shuffle(
    panelist_ids: Sequence[str],
    seed: Optional[int] = None,
    label_prefix: str = "Expert",
) -> Dict[str, str]:
    """Randomly map internal panelist IDs to neutral blind labels (Expert A..N).

    Uses ``random.SystemRandom()`` when ``seed`` is ``None`` (cryptographically unbiased),
    or ``random.Random(seed)`` for deterministic reproducible tests.
    """
    if not panelist_ids:
        raise ValueError("panelist_ids must be non-empty")
    if len(set(panelist_ids)) != len(panelist_ids):
        raise ValueError("panelist_ids must be unique")

    shuffled = list(panelist_ids)
    rng = random.Random(seed) if seed is not None else random.SystemRandom()
    rng.shuffle(shuffled)

    prefix = label_prefix.strip() or "Expert"
    return {
        f"{prefix} {_index_to_letter_tag(i)}": shuffled[i]
        for i in range(len(shuffled))
    }


def _build_extra_terms_regex(extra_terms: Sequence[str]) -> Optional[re.Pattern[str]]:
    cleaned = sorted(
        {str(t).strip() for t in extra_terms if isinstance(t, str) and t.strip()},
        key=len,
        reverse=True,
    )
    if not cleaned:
        return None
    parts: List[str] = []
    for term in cleaned:
        esc = re.escape(term)
        if _ASCII_ONLY_RE.match(term):
            parts.append(rf"{_LB}{esc}{_RB}")
        else:
            parts.append(esc)
    return re.compile("|".join(parts), flags=re.IGNORECASE)


def scrub_speaker_mentions(
    text: str,
    replacement: str = "[REDACTED_MODEL]",
    extra_terms: Optional[Sequence[str]] = None,
) -> str:
    """Mask self-references to model/lab/panel IDs without mangling agenda product nouns.

    Scrubs:
    - Dynamic ``extra_terms`` (e.g. active panelist IDs like ``p_claude``, provider names,
      or custom model aliases) FIRST so exact panel tokens mask in full.
    - Built-in model/CLI/vendor self-references (Claude, Codex, Gemini, Antigravity, Agy,
      Grok, cursor-agent, Composer self-IDs, OpenAI, Anthropic, xAI, Google) across English,
      Korean, and mixed English+Korean postpositions.
    - Preserves legitimate agenda product nouns such as ``Google Cloud``, ``Google Workspace``,
      ``OpenAI API``, and ``AWS``.
    """
    if not text:
        return text

    out = text
    if extra_terms:
        extra_re = _build_extra_terms_regex(extra_terms)
        if extra_re is not None:
            out = extra_re.sub(replacement, out)

    out = _PREFIXED_SELF_ID_RE.sub(lambda m: f"{m.group(1)}{replacement}", out)
    return _COMBINED_SPEAKER_RE.sub(
        lambda m: m.group("keep") if m.group("keep") is not None else replacement,
        out,
    )


def _compute_iqr(values: Sequence[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    if n <= 1:
        return 0.0
    if n < 4:
        return ordered[-1] - ordered[0]
    quants = statistics.quantiles(ordered, n=4)
    return quants[2] - quants[0]


def delphi_numeric_convergence(
    r1_vals: Sequence[float],
    r2_vals: Sequence[float],
) -> Dict[str, Any]:
    """Compute Round 1 vs Round 2 median, IQR, mean, range, and convergence deltas."""
    if not r1_vals or not r2_vals:
        raise ValueError("Both r1_vals and r2_vals must be non-empty")

    v1 = [float(x) for x in r1_vals]
    v2 = [float(x) for x in r2_vals]
    if not all(math.isfinite(x) for x in v1 + v2):
        raise ValueError("All numeric convergence values must be finite")

    r1_med = statistics.median(v1)
    r2_med = statistics.median(v2)
    r1_iqr = _compute_iqr(v1)
    r2_iqr = _compute_iqr(v2)
    r1_mean = statistics.mean(v1)
    r2_mean = statistics.mean(v2)

    iqr_delta = r2_iqr - r1_iqr
    if r1_iqr > 0.0:
        iqr_reduction_pct = ((r1_iqr - r2_iqr) / r1_iqr) * 100.0
    else:
        iqr_reduction_pct = 0.0 if r2_iqr == 0.0 else -100.0

    return {
        "r1_count": len(v1),
        "r2_count": len(v2),
        "r1_median": round(r1_med, 4),
        "r2_median": round(r2_med, 4),
        "median_delta": round(r2_med - r1_med, 4),
        "r1_mean": round(r1_mean, 4),
        "r2_mean": round(r2_mean, 4),
        "mean_delta": round(r2_mean - r1_mean, 4),
        "r1_iqr": round(r1_iqr, 4),
        "r2_iqr": round(r2_iqr, 4),
        "iqr_delta": round(iqr_delta, 4),
        "iqr_reduction_pct": round(iqr_reduction_pct, 2),
        "r1_range": [round(min(v1), 4), round(max(v1), 4)],
        "r2_range": [round(min(v2), 4), round(max(v2), 4)],
        "iqr_narrowed": r2_iqr < r1_iqr,
        "converged_tighter": r2_iqr <= r1_iqr,
    }
