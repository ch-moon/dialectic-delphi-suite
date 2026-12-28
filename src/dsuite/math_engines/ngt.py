"""Nominal Group Technique (NGT — Delbecq & Van de Ven, 1974) deterministic math engine.

Provides:
- Per-voter candidate shuffling to eliminate LLM position bias (`ngt_shuffle_candidates`)
- Safe lexical/token idea deduplication (`ngt_dedup_ideas`)
- Borda count, Condorcet winner, and exact tie-corrected Kendall's W concordance
  aggregation (`ngt_aggregate_rankings`)
"""

from __future__ import annotations

from collections import Counter
import difflib
import hashlib
import random
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Union

# Translate Unicode comparison/math operators FIRST, then preserve ASCII operators
# (<=, >=, !=, ==, <, >, =, +, -, %) and exact case for short SI unit symbols (MW != mW).
_UNICODE_OP_TRANSLATION = str.maketrans({
    "≤": "<=",
    "≥": ">=",
    "≠": "!=",
    "＜": "<",
    "＞": ">",
    "＝": "=",
    "−": "-",
    "＋": "+",
    "％": "%",
})
_CASE_SENSITIVE_SI_UNITS: frozenset[str] = frozenset({
    "MW", "mW", "kW", "GW", "TW",
    "kB", "kb", "MB", "Mb", "GB", "Gb", "TB", "Tb",
    "Ms", "ms",
    "MHz", "mHz", "kHz", "GHz",
    "mA", "MA", "kA",
    "mV", "MV", "kV",
})
# ASCII-letter boundaries preserve SI unit case EVEN when glued to digits OR Korean
# postpositions (e.g. "출력을 1 MW로 제한" != "출력을 1 mW로 제한", "1MW로" == "1 MW로").
_SI_UNIT_BOUNDARY_RE = re.compile(
    r"(?<![A-Za-z])(MW|mW|kW|GW|TW|kB|kb|MB|Mb|GB|Gb|TB|Tb|Ms|ms|MHz|mHz|kHz|GHz|mA|MA|kA|mV|MV|kV)(?![A-Za-z])"
)
_STANDALONE_BANG_RE = re.compile(r"!(?!=)")
_NON_DECIMAL_DOT_RE = re.compile(r"(?<!\d)\.(?!\d)|\.(?!\d)|(?<!\d)\.")
_STRIP_PUNCT_RE = re.compile(r"[^\w\s.<>=!+\-%]+", flags=re.UNICODE)
_OP_TOKEN_RE = re.compile(r"(<=|>=|!=|==|[<>=+\-%])")
_WHITESPACE_RE = re.compile(r"\s+")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")


def ngt_shuffle_candidates(
    candidates: Sequence[str],
    voter_id: str,
    seed: Optional[int] = None,
) -> List[str]:
    """Return a voter-specific shuffled copy of ``candidates`` to counter position bias.

    When ``seed`` is provided, the permutation is deterministic per ``(seed, voter_id)``
    pair (distinct voters receive distinct permutations). When ``seed`` is ``None``,
    a cryptographically secure shuffle via ``random.SystemRandom`` is used.
    """
    items = list(candidates)
    if len(items) <= 1:
        return items

    if seed is not None:
        digest = hashlib.sha256(f"{seed}:{voter_id}".encode("utf-8")).digest()
        rng = random.Random(int.from_bytes(digest, "big"))
        rng.shuffle(items)
    else:
        random.SystemRandom().shuffle(items)
    return items


def _normalize_idea(text: str) -> str:
    translated = (text or "").translate(_UNICODE_OP_TRANSLATION).strip()
    cleaned = _STANDALONE_BANG_RE.sub(" ", translated)
    cleaned = _NON_DECIMAL_DOT_RE.sub(" ", cleaned)
    cleaned = _STRIP_PUNCT_RE.sub(" ", cleaned)
    cleaned = _OP_TOKEN_RE.sub(r" \1 ", cleaned)
    cleaned = _SI_UNIT_BOUNDARY_RE.sub(r" \1 ", cleaned)
    tokens = [
        tok if tok in _CASE_SENSITIVE_SI_UNITS else tok.lower()
        for tok in _WHITESPACE_RE.split(cleaned.strip())
        if tok
    ]
    return " ".join(tokens)


def _tokenize(norm_text: str) -> set[str]:
    return {tok for tok in norm_text.split(" ") if tok}


def _extract_idea_text(item: Union[str, Mapping[str, Any]]) -> str:
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, Mapping):
        for key in ("title", "idea", "text", "name"):
            val = item.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    raise ValueError(f"Unsupported idea item: {item!r}")


def ngt_dedup_ideas(
    ideas: Sequence[Union[str, Mapping[str, Any]]],
    similarity_threshold: float = 0.82,
) -> Dict[str, Any]:
    """Deduplicate raw NGT ideas while avoiding false merges on distinct options, operators, or SI units.

    Translates Unicode operators (``≤``, ``≥``, ``≠``, etc.), preserves ASCII comparison/math
    operators, and keeps short SI unit symbols case-sensitive (``MW`` != ``mW``, ``kB`` != ``kb``).
    """
    if not (0.0 < similarity_threshold <= 1.0):
        raise ValueError(f"similarity_threshold must be in (0, 1], got {similarity_threshold}")

    unique_ideas: List[str] = []
    unique_norms: List[str] = []
    unique_tokens: List[set[str]] = []
    unique_nums: List[List[str]] = []
    unique_ops: List[List[str]] = []
    unique_si: List[List[str]] = []
    merged_duplicates: List[Dict[str, Any]] = []

    valid_count = 0
    for raw in ideas:
        text = _extract_idea_text(raw)
        if not text:
            continue
        valid_count += 1
        norm = _normalize_idea(text)
        tokens = _tokenize(norm)
        nums = _NUMBER_RE.findall(norm)
        ops = _OP_TOKEN_RE.findall(norm)
        si_units = [tok for tok in norm.split(" ") if tok in _CASE_SENSITIVE_SI_UNITS]

        matched_idx: Optional[int] = None
        matched_sim = 0.0

        for i, existing_norm in enumerate(unique_norms):
            if norm == existing_norm:
                matched_idx = i
                matched_sim = 1.0
                break
            if (
                len(norm) >= 12
                and len(existing_norm) >= 12
                and nums == unique_nums[i]
                and ops == unique_ops[i]
                and si_units == unique_si[i]
            ):
                union_len = len(tokens | unique_tokens[i])
                jaccard = (len(tokens & unique_tokens[i]) / union_len) if union_len else 0.0
                if jaccard >= 0.65:
                    seq_ratio = difflib.SequenceMatcher(None, norm, existing_norm).ratio()
                    sim = max(jaccard, seq_ratio)
                    if sim >= similarity_threshold and sim > matched_sim:
                        matched_idx = i
                        matched_sim = sim

        if matched_idx is not None:
            merged_duplicates.append(
                {
                    "kept": unique_ideas[matched_idx],
                    "dropped": text,
                    "similarity": round(matched_sim, 4),
                }
            )
        else:
            unique_ideas.append(text)
            unique_norms.append(norm)
            unique_tokens.append(tokens)
            unique_nums.append(nums)
            unique_ops.append(ops)
            unique_si.append(si_units)

    return {
        "unique_ideas": unique_ideas,
        "merged_duplicates": merged_duplicates,
        "original_count": valid_count,
        "unique_count": len(unique_ideas),
    }


def ngt_aggregate_rankings(
    candidates: Sequence[str],
    ballots: Sequence[Sequence[str]],
) -> Dict[str, Any]:
    """Aggregate independent ranked ballots via Borda count, Condorcet winner, and tie-corrected Kendall's W.

    Each ballot is ordered from rank 1 (most preferred) to rank k. Partial ballots are
    supported: unranked candidates receive 0 Borda points and tie at the average remaining
    rank. Kendall's W uses the exact tie-corrected denominator:

        W = 12 * S / (m^2 * (n^3 - n) - m * sum_j sum_g (t_{jg}^3 - t_{jg}))

    If all candidates are tied in every ballot (tie-corrected denominator <= 0),
    ``kendall_w`` is returned as ``None``.
    """
    n = len(candidates)
    m = len(ballots)
    if n < 2:
        raise ValueError("Need at least 2 candidates")
    if len(set(candidates)) != n:
        raise ValueError("candidates must be unique")
    if m < 1:
        raise ValueError("Need at least 1 ballot")

    cand_set = set(candidates)
    borda: Dict[str, int] = {c: 0 for c in candidates}
    rank_sums: Dict[str, float] = {c: 0.0 for c in candidates}
    wins: Dict[str, Dict[str, int]] = {a: {b: 0 for b in candidates} for a in candidates}
    total_tie_correction = 0

    for b_idx, ballot in enumerate(ballots):
        seen_in_ballot: set[str] = set()
        for item in ballot:
            if item not in cand_set:
                raise ValueError(f"Ballot {b_idx} contains unknown candidate {item!r}")
            if item in seen_in_ballot:
                raise ValueError(f"Ballot {b_idx} contains duplicate candidate {item!r}")
            seen_in_ballot.add(item)

        pos = {c: idx for idx, c in enumerate(ballot)}
        unranked_rank = (len(ballot) + 1 + n) / 2.0
        ballot_ranks: List[float] = []
        for c in candidates:
            if c in pos:
                borda[c] += n - 1 - pos[c]
                rk = float(pos[c] + 1)
            else:
                rk = unranked_rank
            rank_sums[c] += rk
            ballot_ranks.append(rk)

        # Accumulate exact tie-group correction T_j = sum_g (t_{jg}^3 - t_{jg})
        for group_size in Counter(ballot_ranks).values():
            if group_size > 1:
                total_tie_correction += (group_size ** 3) - group_size

        for i, a in enumerate(candidates):
            for b in candidates[i + 1 :]:
                pa = pos.get(a, n)
                pb = pos.get(b, n)
                if pa < pb:
                    wins[a][b] += 1
                elif pb < pa:
                    wins[b][a] += 1

    # Condorcet winner: strictly beats every other candidate head-to-head
    condorcet_winner: Optional[str] = None
    for a in candidates:
        if all(a == b or wins[a][b] > wins[b][a] for b in candidates):
            condorcet_winner = a
            break

    # Exact tie-corrected Kendall's W concordance coefficient
    mean_r = m * (n + 1) / 2.0
    s_stat = sum((rank_sums[c] - mean_r) ** 2 for c in candidates)
    denom = (m ** 2) * (n ** 3 - n) - m * total_tie_correction
    if denom <= 0:
        kendall_w: Optional[float] = None
    else:
        w_val = (12.0 * s_stat) / denom
        kendall_w = round(min(1.0, max(0.0, w_val)), 4)

    ranking = sorted(candidates, key=lambda c: (-borda[c], rank_sums[c], c))
    return {
        "ranking": ranking,
        "borda_scores": borda,
        "rank_sums": {c: round(rank_sums[c], 4) for c in candidates},
        "condorcet_winner": condorcet_winner,
        "kendall_w": kendall_w,
        "pairwise_wins": wins,
    }
