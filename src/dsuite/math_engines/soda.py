"""SODA (Strategic Options Development & Analysis — Eden & Ackermann, 1988) graph engine.

Analyzes directed causal cognitive maps to extract:
- Tails (in_degree == 0): root causes / actionable levers
- Heads (out_degree == 0): terminal outcomes / goals / failure states
- Centrality hubs (in_degree + out_degree)
- Feedback loops via iterative Tarjan SCC decomposition + budgeted iterative cycle enumeration
- Potent options (tails ranked by distinct reachable heads)
- Clean quoted Mermaid flowchart TD export preserving distinct double vs single quotes (#quot;)
"""

from __future__ import annotations

import re
from collections import defaultdict, deque
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

EdgeInput = Union[Tuple[str, str], Tuple[str, str, str], Sequence[str], Mapping[str, Any]]
_SAFE_MERMAID_ID_RE = re.compile(r"[^A-Za-z0-9_]")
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
# postpositions (e.g. "출력을 1 MW로 제한" != "출력을 1 mW로 제한").
_SI_UNIT_BOUNDARY_RE = re.compile(
    r"(?<![A-Za-z])(MW|mW|kW|GW|TW|kB|kb|MB|Mb|GB|Gb|TB|Tb|Ms|ms|MHz|mHz|kHz|GHz|mA|MA|kA|mV|MV|kV)(?![A-Za-z])"
)
_STANDALONE_BANG_RE = re.compile(r"!(?!=)")
_NON_DECIMAL_DOT_RE = re.compile(r"(?<!\d)\.(?!\d)|\.(?!\d)|(?<!\d)\.")
_STRIP_LABEL_PUNCT_RE = re.compile(r"[^\w\s.<>=!+\-%]+", flags=re.UNICODE)
_OP_TOKEN_RE = re.compile(r"(<=|>=|!=|==|[<>=+\-%])")
_WS_RE = re.compile(r"\s+")


def soda_normalize_label(label: str) -> str:
    """Normalize a SODA node label for cross-lens merging while preserving decimals, operators, and SI unit case.

    Translates Unicode operators (``≤``->``<=``, ``≥``->``>=``, ``≠``->``!=``, etc.),
    preserves decimal numbers (``0.05`` != ``0.5``), comparison/math operators
    (``<=``, ``>=``, ``!=``, ``==``, ``<``, ``>``, ``=``, ``+``, ``-``, ``%``),
    and exact case for short SI symbols even when glued to Korean postpositions
    (``"출력을 1 MW로 제한"`` != ``"출력을 1 mW로 제한"``).
    """
    translated = (label or "").translate(_UNICODE_OP_TRANSLATION).strip()
    cleaned = _STANDALONE_BANG_RE.sub(" ", translated)
    cleaned = _NON_DECIMAL_DOT_RE.sub(" ", cleaned)
    cleaned = _STRIP_LABEL_PUNCT_RE.sub(" ", cleaned)
    cleaned = _OP_TOKEN_RE.sub(r" \1 ", cleaned)
    cleaned = _SI_UNIT_BOUNDARY_RE.sub(r" \1 ", cleaned)
    tokens = [
        tok if tok in _CASE_SENSITIVE_SI_UNITS else tok.lower()
        for tok in _WS_RE.split(cleaned.strip())
        if tok
    ]
    return " ".join(tokens)


def _parse_edges(
    nodes: Mapping[str, str],
    edges: Sequence[EdgeInput],
) -> List[Tuple[str, str, Optional[str]]]:
    parsed: List[Tuple[str, str, Optional[str]]] = []
    for edge in edges:
        polarity: Optional[str] = None
        if isinstance(edge, Mapping):
            u = str(edge.get("source", edge.get("from", "")))
            v = str(edge.get("target", edge.get("to", "")))
            pol = edge.get("polarity")
            polarity = str(pol) if pol in ("+", "-") else None
        elif isinstance(edge, (tuple, list)) and len(edge) >= 2:
            u = str(edge[0])
            v = str(edge[1])
            if len(edge) >= 3 and edge[2] in ("+", "-"):
                polarity = str(edge[2])
        else:
            raise ValueError(f"Invalid edge format: {edge!r}")

        if u not in nodes or v not in nodes:
            raise ValueError(f"Edge ({u!r} -> {v!r}) references unknown node ID")
        parsed.append((u, v, polarity))
    return parsed


def _tarjan_sccs_iterative(
    nodes: Sequence[str],
    adj: Mapping[str, Sequence[str]],
) -> List[List[str]]:
    """Compute Strongly Connected Components iteratively in O(V + E) without recursion."""
    index_counter = 0
    indices: Dict[str, int] = {}
    lowlink: Dict[str, int] = {}
    tarjan_stack: List[str] = []
    on_stack: set[str] = set()
    sccs: List[List[str]] = []

    for start in nodes:
        if start in indices:
            continue
        # Call stack frame: [node, neighbor_iterator_index]
        call_stack: List[List[Any]] = [[start, 0]]
        indices[start] = index_counter
        lowlink[start] = index_counter
        index_counter += 1
        tarjan_stack.append(start)
        on_stack.add(start)

        while call_stack:
            frame = call_stack[-1]
            u: str = frame[0]
            nbrs = adj.get(u, ())
            if frame[1] < len(nbrs):
                v = nbrs[frame[1]]
                frame[1] += 1
                if v not in indices:
                    indices[v] = index_counter
                    lowlink[v] = index_counter
                    index_counter += 1
                    tarjan_stack.append(v)
                    on_stack.add(v)
                    call_stack.append([v, 0])
                elif v in on_stack:
                    if indices[v] < lowlink[u]:
                        lowlink[u] = indices[v]
            else:
                call_stack.pop()
                if lowlink[u] == indices[u]:
                    comp: List[str] = []
                    while True:
                        w = tarjan_stack.pop()
                        on_stack.remove(w)
                        comp.append(w)
                        if w == u:
                            break
                    sccs.append(comp)
                if call_stack:
                    parent: str = call_stack[-1][0]
                    if lowlink[u] < lowlink[parent]:
                        lowlink[parent] = lowlink[u]
    return sccs


def _canonical_cycle(cycle_nodes: List[str]) -> Tuple[str, ...]:
    """Rotate a simple cycle so its lexicographically smallest node comes first."""
    min_pos = min(range(len(cycle_nodes)), key=lambda i: cycle_nodes[i])
    return tuple(cycle_nodes[min_pos:] + cycle_nodes[:min_pos])


def _find_simple_cycles_bounded(
    sccs: Sequence[Sequence[str]],
    adj: Mapping[str, Sequence[str]],
    max_cycles: int = 50,
    max_steps: int = 10_000,
) -> Tuple[List[List[str]], bool]:
    """Enumerate elementary cycles strictly inside non-trivial SCCs with a hard step budget."""
    found: List[List[str]] = []
    seen_canonical: set[Tuple[str, ...]] = set()
    steps = 0
    truncated = False

    # 1. Self-loops first (deterministic order)
    all_nodes = sorted(n for comp in sccs for n in comp)
    for u in all_nodes:
        if u in adj.get(u, ()):
            if len(found) >= max_cycles:
                truncated = True
                return found, truncated
            canon = (u,)
            if canon not in seen_canonical:
                seen_canonical.add(canon)
                found.append([u, u])

    # 2. Multi-node SCCs only (DAG edges are skipped completely!)
    for comp in sccs:
        if len(comp) < 2:
            continue
        comp_set = set(comp)
        comp_sorted = sorted(comp)
        # Deduplicated intra-SCC adjacency lists
        scc_adj: Dict[str, List[str]] = {
            u: sorted({v for v in adj.get(u, ()) if v in comp_set and v != u})
            for u in comp_sorted
        }

        for start in comp_sorted:
            if len(found) >= max_cycles or steps >= max_steps:
                truncated = True
                return found, truncated
            # Iterative DFS restricted to nodes >= start inside this SCC
            stack: List[Tuple[str, List[str], set[str]]] = [(start, [start], {start})]
            while stack:
                if len(found) >= max_cycles or steps >= max_steps:
                    truncated = True
                    return found, truncated
                curr, path, in_path = stack.pop()
                steps += 1
                for nxt in scc_adj.get(curr, ()):
                    if nxt == start:
                        canon = _canonical_cycle(path)
                        if canon not in seen_canonical:
                            seen_canonical.add(canon)
                            found.append(list(canon) + [canon[0]])
                            if len(found) >= max_cycles:
                                truncated = True
                                return found, truncated
                    elif nxt > start and nxt not in in_path:
                        stack.append((nxt, path + [nxt], in_path | {nxt}))
    return found, truncated


def soda_analyze_map(
    nodes: Mapping[str, str],
    edges: Sequence[EdgeInput],
    max_cycles: int = 50,
    max_steps: int = 10_000,
) -> Dict[str, Any]:
    """Analyze a SODA causal map for tails, heads, hubs, feedback loops, and potent options."""
    if not nodes:
        raise ValueError("nodes must be non-empty")
    if max_cycles < 1:
        raise ValueError(f"max_cycles must be >= 1, got {max_cycles}")
    if max_steps < 1:
        raise ValueError(f"max_steps must be >= 1, got {max_steps}")

    node_dict = {str(k): str(v) for k, v in nodes.items()}
    parsed_edges = _parse_edges(node_dict, edges)

    adj: Dict[str, List[str]] = defaultdict(list)
    indeg: Dict[str, int] = {nid: 0 for nid in node_dict}
    outdeg: Dict[str, int] = {nid: 0 for nid in node_dict}

    for u, v, _ in parsed_edges:
        adj[u].append(v)
        outdeg[u] += 1
        indeg[v] += 1

    tails = [nid for nid in node_dict if indeg[nid] == 0]
    heads = [nid for nid in node_dict if outdeg[nid] == 0]
    centrality = {nid: indeg[nid] + outdeg[nid] for nid in node_dict}

    # Exact O(V + E) iterative Tarjan SCC cycle detection (zero recursion stack risk!)
    sccs = _tarjan_sccs_iterative(list(node_dict.keys()), adj)
    has_self_loop = any(nid in adj.get(nid, ()) for nid in node_dict)
    has_nontrivial_scc = any(len(comp) >= 2 for comp in sccs)
    has_cycle = has_self_loop or has_nontrivial_scc

    if has_cycle:
        raw_cycles, cycles_truncated = _find_simple_cycles_bounded(
            sccs, adj, max_cycles=max_cycles, max_steps=max_steps
        )
    else:
        raw_cycles, cycles_truncated = [], False

    feedback_loops = [
        {
            "node_ids": cyc,
            "labels": [node_dict[nid] for nid in cyc],
        }
        for cyc in raw_cycles
    ]

    # Potent options: for each tail, count distinct reachable heads and total downstream reach
    head_set = set(heads)
    potent_levers: Dict[str, int] = {}
    potent_options: List[Dict[str, Any]] = []

    for t in tails:
        seen = {t}
        q = deque([t])
        reached_head_ids: List[str] = []
        while q:
            cur = q.popleft()
            if cur in head_set:
                reached_head_ids.append(cur)
            for nxt in adj[cur]:
                if nxt not in seen:
                    seen.add(nxt)
                    q.append(nxt)
        potent_levers[node_dict[t]] = len(reached_head_ids)
        potent_options.append(
            {
                "node_id": t,
                "label": node_dict[t],
                "reachable_heads_count": len(reached_head_ids),
                "reachable_heads": [node_dict[h] for h in reached_head_ids],
                "downstream_reach": len(seen) - 1,
            }
        )

    potent_options.sort(
        key=lambda item: (
            -item["reachable_heads_count"],
            -item["downstream_reach"],
            item["label"],
        )
    )

    top_hubs = sorted(
        [(node_dict[k], v) for k, v in centrality.items()],
        key=lambda x: (-x[1], x[0]),
    )[:5]

    return {
        "tails": tails,
        "tails_root_causes": [node_dict[t] for t in tails],
        "heads": heads,
        "heads_outcomes": [node_dict[h] for h in heads],
        "centrality": centrality,
        "top_hubs": top_hubs,
        "has_feedback_loop": has_cycle,
        "feedback_loops": feedback_loops,
        "cycles_truncated": cycles_truncated,
        "potent_levers": potent_levers,
        "potent_options": potent_options,
    }


def _safe_mermaid_id(raw_id: str, used: Dict[str, str]) -> str:
    if raw_id in used:
        return used[raw_id]
    cleaned = _SAFE_MERMAID_ID_RE.sub("_", raw_id).strip("_") or "node"
    if cleaned[0].isdigit():
        cleaned = f"n_{cleaned}"
    candidate = cleaned
    suffix = 2
    existing_vals = set(used.values())
    while candidate in existing_vals:
        candidate = f"{cleaned}_{suffix}"
        suffix += 1
    used[raw_id] = candidate
    return candidate


def _quote_mermaid_label(label: str) -> str:
    """Quote a Mermaid node label while preserving distinction between \" and '."""
    clean = " ".join(label.splitlines()).strip()
    clean = clean.replace('"', "#quot;")
    return f'"{clean}"'


def soda_to_mermaid(
    nodes: Mapping[str, str],
    edges: Sequence[EdgeInput],
    direction: str = "TD",
) -> str:
    """Render a SODA causal map as a clean quoted Mermaid flowchart."""
    if direction not in ("TD", "TB", "LR", "RL", "BT"):
        raise ValueError(f"Unsupported Mermaid flowchart direction: {direction!r}")
    if not nodes:
        raise ValueError("nodes must be non-empty")

    node_dict = {str(k): str(v) for k, v in nodes.items()}
    parsed_edges = _parse_edges(node_dict, edges)

    id_map: Dict[str, str] = {}
    lines: List[str] = [f"flowchart {direction}"]
    for nid, label in node_dict.items():
        mid = _safe_mermaid_id(nid, id_map)
        lines.append(f"    {mid}[{_quote_mermaid_label(label)}]")

    for u, v, polarity in parsed_edges:
        mu = id_map[u]
        mv = id_map[v]
        if polarity in ("+", "-"):
            lines.append(f'    {mu} -->|"{polarity}"| {mv}')
        else:
            lines.append(f"    {mu} --> {mv}")

    return "\n".join(lines)
