#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Self-Contained Single-File Offline HTML Report Generator.

Features:
- Zero external CDNs, zero JS frameworks, works completely offline in any browser
- Clean adaptive light/dark theme via CSS `prefers-color-scheme`
- All user/model content strictly HTML-escaped
- Specialized renderers for:
  - Delphi (blind verdicts, expert cards, minority insights, consensus metrics)
  - DA Loop / Dialectic Goal Loop (inline SVG score trajectory, High-Water Mark, oscillation alerts)
  - Dialectical Inquiry (Strategy A vs Strategy B side-by-side, cross-exam, synthesis boundaries)
  - AHP (criterion/option weight bars, CR<=0.10 badge, worst triad, sensitivity check)
  - IDEA (4-point 80% CI range bar SVG, median/trimmed mean/IQR)
  - NGT (Borda bar chart, Condorcet winner, Kendall's W)
  - FMEA (AIAG-VDA Action Priority H/M/L color badges vs legacy RPN table)
  - Pre-mortem (failure obituaries, WYSIATI, 6-bias checklist, longitudinal diff)
  - SODA (Tails/Heads/Hubs/Loops/Potent levers + clean Mermaid source block)
  - AAR (4-question debrief cards + planned vs actual variance)
"""

from __future__ import annotations

import datetime
import html
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from dsuite import __version__
from dsuite.core.checkpoint import atomic_write_text

_HANGUL_RE = re.compile(r"[\uac00-\ud7a3]")


def _detect_html_lang(title: str, subtitle: str, data: Any) -> str:
    sample = f"{title} {subtitle}"
    if _HANGUL_RE.search(sample):
        return "ko"
    try:
        serialized = json.dumps(data, ensure_ascii=False)[:4000]
        if _HANGUL_RE.search(serialized):
            return "ko"
    except Exception:
        pass
    return "en"


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _utc_now_str() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


_CSS = """
:root {
  color-scheme: light dark;
  --bg: #f8fafc;
  --surface: #ffffff;
  --surface-alt: #f1f5f9;
  --border: #e2e8f0;
  --text: #0f172a;
  --muted: #475569;
  --accent: #2563eb;
  --accent-soft: #dbeafe;
  --ok: #15803d;
  --ok-bg: #dcfce7;
  --warn: #b45309;
  --warn-bg: #fef3c7;
  --bad: #b91c1c;
  --bad-bg: #fee2e2;
  --code-bg: #0f172a;
  --code-text: #e2e8f0;
  --shadow: 0 1px 3px rgba(15, 23, 42, 0.08);
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0b1120;
    --surface: #111827;
    --surface-alt: #1f2937;
    --border: #334155;
    --text: #f1f5f9;
    --muted: #94a3b8;
    --accent: #60a5fa;
    --accent-soft: #1e3a8a;
    --ok: #4ade80;
    --ok-bg: #14532d;
    --warn: #fbbf24;
    --warn-bg: #78350f;
    --bad: #f87171;
    --bad-bg: #7f1d1d;
    --code-bg: #020617;
    --code-text: #e2e8f0;
    --shadow: 0 1px 4px rgba(0, 0, 0, 0.45);
  }
}
* { box-sizing: border-box; }
body {
  margin: 0;
  padding: 2rem 1.25rem 4rem;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans KR", sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.6;
}
.container { max-width: 1080px; margin: 0 auto; }
header.hero {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 1.5rem 1.75rem;
  box-shadow: var(--shadow);
  margin-bottom: 1.5rem;
}
.eyebrow {
  font-size: 0.78rem;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--accent);
}
h1 { margin: 0.35rem 0 0.4rem; font-size: 1.65rem; line-height: 1.25; }
h2 { margin: 0 0 0.85rem; font-size: 1.15rem; }
h3 { margin: 0.5rem 0; font-size: 1rem; }
.meta { color: var(--muted); font-size: 0.88rem; }
.grid { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); margin-bottom: 1.25rem; }
.grid-2 { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); margin-bottom: 1.25rem; }
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 1.15rem 1.3rem;
  box-shadow: var(--shadow);
  margin-bottom: 1.1rem;
}
.kpi-label { font-size: 0.8rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
.kpi-value { font-size: 1.6rem; font-weight: 700; margin-top: 0.25rem; }
.badge {
  display: inline-block;
  padding: 0.18rem 0.6rem;
  border-radius: 999px;
  font-size: 0.78rem;
  font-weight: 700;
  vertical-align: middle;
}
.badge-h, .badge-bad { background: var(--bad-bg); color: var(--bad); }
.badge-m, .badge-warn { background: var(--warn-bg); color: var(--warn); }
.badge-l, .badge-ok { background: var(--ok-bg); color: var(--ok); }
.badge-info { background: var(--accent-soft); color: var(--accent); }
table { width: 100%; border-collapse: collapse; font-size: 0.9rem; margin-top: 0.4rem; }
th, td {
  border-bottom: 1px solid var(--border);
  padding: 0.55rem 0.65rem;
  text-align: left;
  vertical-align: top;
}
th { background: var(--surface-alt); font-weight: 600; color: var(--muted); font-size: 0.82rem; }
tr:last-child td { border-bottom: none; }
pre {
  background: var(--code-bg);
  color: var(--code-text);
  padding: 1rem;
  border-radius: 10px;
  overflow-x: auto;
  font-size: 0.85rem;
  line-height: 1.45;
}
code { font-family: ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", monospace; }
.bar-track {
  height: 10px;
  background: var(--surface-alt);
  border-radius: 999px;
  overflow: hidden;
  min-width: 120px;
}
.bar-fill { height: 100%; background: var(--accent); border-radius: 999px; }
ul.clean { margin: 0.35rem 0 0; padding-left: 1.25rem; }
ul.clean li { margin-bottom: 0.35rem; }
.alert {
  border-left: 4px solid var(--warn);
  background: var(--warn-bg);
  color: var(--text);
  padding: 0.8rem 1rem;
  border-radius: 8px;
  margin-bottom: 0.75rem;
}
.alert-bad { border-left-color: var(--bad); background: var(--bad-bg); }
.chart-wrap { width: 100%; overflow-x: auto; }
footer {
  margin-top: 2rem;
  text-align: center;
  font-size: 0.8rem;
  color: var(--muted);
}
"""


def _svg_trajectory_chart(points: Sequence[Dict[str, Any]]) -> str:
    """Renders an offline inline SVG score trajectory chart (RedTeam vs Persona)."""
    if not points:
        return "<p class='meta'>No trajectory points recorded.</p>"

    width, height = 640, 220
    pad_l, pad_r, pad_t, pad_b = 46, 24, 24, 34
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    n = len(points)

    def x_pos(idx: int) -> float:
        if n == 1:
            return pad_l + plot_w / 2.0
        return pad_l + (idx / (n - 1)) * plot_w

    def y_pos(score: float) -> float:
        clamped = max(0.0, min(100.0, float(score)))
        return pad_t + plot_h * (1.0 - clamped / 100.0)

    grid_lines = []
    for tick in (0, 25, 50, 75, 100):
        y = y_pos(tick)
        grid_lines.append(
            f'<line x1="{pad_l}" y1="{y:.1f}" x2="{width - pad_r}" y2="{y:.1f}" '
            f'stroke="currentColor" stroke-opacity="0.14" stroke-dasharray="3,3" />'
            f'<text x="{pad_l - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" '
            f'fill="currentColor" fill-opacity="0.65">{tick}</text>'
        )

    rt_coords: List[Tuple[float, float, float]] = []
    pr_coords: List[Tuple[float, float, float]] = []
    x_labels: List[str] = []
    for idx, pt in enumerate(points):
        xp = x_pos(idx)
        rt = float(pt.get("redteam_viability", 0))
        pr = float(pt.get("persona_acceptance", 0))
        rt_coords.append((xp, y_pos(rt), rt))
        pr_coords.append((xp, y_pos(pr), pr))
        lbl = _esc(pt.get("label") or f"v{pt.get('iteration', idx + 1)}")
        x_labels.append(
            f'<text x="{xp:.1f}" y="{height - 10}" text-anchor="middle" font-size="11" '
            f'fill="currentColor" fill-opacity="0.75">{lbl}</text>'
        )

    rt_poly = " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in rt_coords)
    pr_poly = " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in pr_coords)

    dots = []
    for x, y, v in rt_coords:
        dots.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.5" fill="#2563eb"><title>RedTeam: {v:.0f}</title></circle>')
    for x, y, v in pr_coords:
        dots.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.5" fill="#16a34a"><title>Persona: {v:.0f}</title></circle>')

    return (
        f'<div class="chart-wrap">'
        f'<svg viewBox="0 0 {width} {height}" width="100%" style="max-width:{width}px;height:auto;" '
        f'role="img" aria-label="Score trajectory chart">'
        + "".join(grid_lines)
        + f'<polyline fill="none" stroke="#2563eb" stroke-width="2.5" points="{rt_poly}" />'
        + f'<polyline fill="none" stroke="#16a34a" stroke-width="2.5" points="{pr_poly}" />'
        + "".join(dots)
        + "".join(x_labels)
        + '<rect x="440" y="6" width="10" height="10" rx="2" fill="#2563eb" />'
        + '<text x="455" y="15" font-size="11" fill="currentColor">RedTeam</text>'
        + '<rect x="530" y="6" width="10" height="10" rx="2" fill="#16a34a" />'
        + '<text x="545" y="15" font-size="11" fill="currentColor">Persona</text>'
        + "</svg></div>"
    )


def _render_delphi(data: Dict[str, Any]) -> str:
    parts: List[str] = []
    variant = data.get("variant", "modified")
    chair = data.get("chair_provider") or data.get("chair") or "neutral"
    blind_map = data.get("blind_map", {})
    verdict = data.get("verdict", {}) if isinstance(data.get("verdict"), dict) else {}

    parts.append(
        '<div class="grid">'
        f'<div class="card"><div class="kpi-label">Variant</div><div class="kpi-value">{_esc(variant)}</div></div>'
        f'<div class="card"><div class="kpi-label">Panelists</div><div class="kpi-value">{len(blind_map) or len(data.get("panelists", []))}</div></div>'
        f'<div class="card"><div class="kpi-label">Chair</div><div class="kpi-value">{_esc(chair)}</div></div>'
        f'<div class="card"><div class="kpi-label">Chair Excluded</div><div class="kpi-value">'
        f'<span class="badge badge-ok">{_esc(data.get("exclude_chairman_from_members", True))}</span></div></div>'
        "</div>"
    )

    if verdict:
        summary_text = verdict.get("consensus_summary") or verdict.get("executive_summary") or ""
        decisions = verdict.get("decisions", [])
        consensus_items = verdict.get("consensus_points", [])
        divergences = verdict.get("divergences", [])
        minority = verdict.get("minority_opinions") or verdict.get("minority_insights") or []
        open_risks = verdict.get("open_risks", [])
        wysiati = verdict.get("wysiati")
        biases = verdict.get("bias_circuit_breaker")

        parts.append('<div class="card"><h2>Consensus Verdict</h2>')
        if summary_text:
            parts.append(f"<p>{_esc(summary_text)}</p>")
        if decisions:
            d_rows = []
            for d in decisions:
                if isinstance(d, dict):
                    lvl = d.get("consensus_level", "")
                    cls = "badge-ok" if lvl in ("unanimous", "strong_majority") else "badge-warn"
                    d_rows.append(
                        f"<tr><td><strong>{_esc(d.get('id', ''))}</strong></td>"
                        f"<td>{_esc(d.get('topic', ''))}</td>"
                        f"<td>{_esc(d.get('verdict', ''))}</td>"
                        f'<td><span class="badge {cls}">{_esc(lvl)}</span></td>'
                        f"<td>{_esc(d.get('confidence_level', ''))}</td>"
                        f"<td>{_esc(', '.join(d.get('supporting_experts', [])))}</td>"
                        f"<td>{_esc(', '.join(d.get('dissenting_experts', [])))}</td></tr>"
                    )
            parts.append(
                "<h3>Structured Decisions</h3>"
                "<table><thead><tr><th>ID</th><th>Topic</th><th>Verdict</th><th>Consensus</th>"
                "<th>Confidence</th><th>Supporting</th><th>Dissenting</th></tr></thead>"
                f"<tbody>{''.join(d_rows)}</tbody></table>"
            )
        if consensus_items:
            parts.append("<h3>Strong Consensus</h3><ul class='clean'>")
            for c in consensus_items:
                parts.append(f"<li>{_esc(c)}</li>")
            parts.append("</ul>")
        if divergences:
            parts.append("<h3>Key Divergences</h3><ul class='clean'>")
            for d in divergences:
                parts.append(f"<li>{_esc(d)}</li>")
            parts.append("</ul>")
        if minority:
            parts.append("<h3>Preserved Minority Insights</h3><ul class='clean'>")
            for m in minority:
                if isinstance(m, dict):
                    parts.append(
                        f"<li><strong>{_esc(m.get('expert_label', ''))}:</strong> "
                        f"{_esc(m.get('point', ''))} "
                        f"<span class='meta'>(Preserved: {_esc(m.get('why_preserved', ''))}; "
                        f"Revisit: {_esc(m.get('trigger_to_revisit', ''))})</span></li>"
                    )
                else:
                    parts.append(f"<li>{_esc(m)}</li>")
            parts.append("</ul>")
        if open_risks:
            parts.append("<h3>Open Risks</h3><ul class='clean'>")
            for r in open_risks:
                parts.append(f"<li>{_esc(r)}</li>")
            parts.append("</ul>")
        if wysiati:
            parts.append("<h3>WYSIATI Blind Spots</h3>")
            if isinstance(wysiati, list):
                parts.append("<ul class='clean'>" + "".join(f"<li>{_esc(w)}</li>" for w in wysiati) + "</ul>")
            else:
                parts.append(f"<p>{_esc(wysiati)}</p>")
        if isinstance(biases, dict) and biases:
            parts.append("<h3>6-Bias Circuit Breaker</h3><ul class='clean'>")
            for bk, bv in biases.items():
                parts.append(f"<li><strong>{_esc(bk)}:</strong> {_esc(bv)}</li>")
            parts.append("</ul>")
        parts.append("</div>")

    if blind_map:
        rows = "".join(
            f"<tr><td><strong>{_esc(lbl)}</strong></td><td><code>{_esc(exp)}</code></td></tr>"
            for lbl, exp in blind_map.items()
        )
        parts.append(
            '<div class="card"><h2>Blind Mapping (Post-Synthesis Reveal)</h2>'
            "<table><thead><tr><th>Blind Label</th><th>Panelist Slot</th></tr></thead>"
            f"<tbody>{rows}</tbody></table></div>"
        )

    if data.get("numeric_convergence"):
        parts.append(
            '<div class="card"><h2>Statistical Convergence</h2>'
            f"<pre>{_esc(json.dumps(data['numeric_convergence'], ensure_ascii=False, indent=2))}</pre></div>"
        )

    return "".join(parts)


def _render_da_loop(data: Dict[str, Any]) -> str:
    parts: List[str] = []
    history = data.get("history", [])
    best_iter = data.get("best_iter", 1)
    hwm = data.get("high_water_mark", {})
    osc = data.get("oscillation_warnings", [])

    points = []
    table_rows = []
    for h in history:
        it = h.get("iteration", 0)
        triage = h.get("triage", h)
        sc = triage.get("scores", {})
        points.append({
            "iteration": it,
            "redteam_viability": sc.get("redteam_viability", 0),
            "persona_acceptance": sc.get("persona_acceptance", 0),
        })
        conv = triage.get("converged", False)
        badge = '<span class="badge badge-ok">CONVERGED</span>' if conv else '<span class="badge badge-warn">ITERATE</span>'
        anchors_ok = triage.get("immutable_anchors_intact", True)
        a_badge = '<span class="badge badge-ok">INTACT</span>' if anchors_ok else '<span class="badge badge-bad">BREACHED</span>'
        table_rows.append(
            f"<tr><td><strong>v{_esc(it)}</strong></td>"
            f"<td>{_esc(sc.get('redteam_viability', 0))}/100</td>"
            f"<td>{_esc(sc.get('persona_acceptance', 0))}/100</td>"
            f"<td>{_esc(sc.get('critical_redteam_count', 0))} / {_esc(sc.get('critical_persona_count', 0))}</td>"
            f"<td>{a_badge}</td>"
            f"<td>{len(triage.get('approved_patches', []))} / {len(triage.get('dropped_critiques', []))}</td>"
            f"<td>{badge}</td></tr>"
        )

    parts.append(
        '<div class="grid">'
        f'<div class="card"><div class="kpi-label">Iterations</div><div class="kpi-value">{len(history)}</div></div>'
        f'<div class="card"><div class="kpi-label">High-Water Mark</div><div class="kpi-value">v{_esc(best_iter)}</div></div>'
        f'<div class="card"><div class="kpi-label">Best Combined Score</div><div class="kpi-value">{_esc(hwm.get("best_combined_score", "-"))}</div></div>'
        f'<div class="card"><div class="kpi-label">Oscillation Warnings</div><div class="kpi-value">{len(osc)}</div></div>'
        "</div>"
    )

    if osc:
        for w in osc:
            msg = w.get("warning", str(w)) if isinstance(w, dict) else str(w)
            parts.append(f'<div class="alert"><strong>Oscillation Guard:</strong> {_esc(msg)}</div>')

    parts.append(f'<div class="card"><h2>Score Trajectory</h2>{_svg_trajectory_chart(points)}</div>')
    parts.append(
        '<div class="card"><h2>Iteration Triage Summary</h2>'
        "<table><thead><tr><th>Version</th><th>RedTeam</th><th>Persona</th><th>CRIT (RT/PR)</th>"
        "<th>Anchors</th><th>Patches / Dropped</th><th>Status</th></tr></thead>"
        f"<tbody>{''.join(table_rows)}</tbody></table></div>"
    )
    return "".join(parts)


def _render_fmea(data: Dict[str, Any]) -> str:
    rows = data.get("rows", []) or data.get("failure_modes", [])
    counts = {"H": 0, "M": 0, "L": 0}
    trs = []
    for r in rows:
        ap = str(r.get("action_priority") or r.get("ap") or "L").upper()
        if ap in counts:
            counts[ap] += 1
        cls = "badge-h" if ap == "H" else ("badge-m" if ap == "M" else "badge-l")
        act = r.get("recommended_action")
        if not act and isinstance(r.get("recommended_actions"), list):
            act = "; ".join(str(x) for x in r["recommended_actions"])
        trs.append(
            f"<tr><td><strong>{_esc(r.get('id', ''))}</strong></td>"
            f"<td>{_esc(r.get('failure_mode', ''))}</td>"
            f"<td>{_esc(r.get('effect', ''))}</td>"
            f"<td>{_esc(r.get('S', r.get('severity', r.get('s', ''))))}</td>"
            f"<td>{_esc(r.get('O', r.get('occurrence', r.get('o', ''))))}</td>"
            f"<td>{_esc(r.get('D', r.get('detection', r.get('d', ''))))}</td>"
            f"<td>{_esc(r.get('rpn', ''))}</td>"
            f'<td><span class="badge {cls}">{_esc(ap)}</span></td>'
            f"<td>{_esc(act or '')}</td></tr>"
        )
    return (
        '<div class="grid">'
        f'<div class="card"><div class="kpi-label">High (AP=H)</div><div class="kpi-value"><span class="badge badge-h">{counts["H"]}</span></div></div>'
        f'<div class="card"><div class="kpi-label">Medium (AP=M)</div><div class="kpi-value"><span class="badge badge-m">{counts["M"]}</span></div></div>'
        f'<div class="card"><div class="kpi-label">Low (AP=L)</div><div class="kpi-value"><span class="badge badge-l">{counts["L"]}</span></div></div>'
        "</div>"
        '<div class="card"><h2>AIAG-VDA 2019 FMEA Action Priority Matrix</h2>'
        "<table><thead><tr><th>ID</th><th>Failure Mode</th><th>Effect</th><th>S</th><th>O</th><th>D</th>"
        "<th>RPN</th><th>AP</th><th>Action</th></tr></thead>"
        f"<tbody>{''.join(trs)}</tbody></table></div>"
    )


def _render_ahp(data: Dict[str, Any]) -> str:
    ahp = data.get("criteria_result", data)
    cr = ahp.get("cr", 0.0)
    consistent = bool(ahp.get("consistent", float(cr) <= 0.10))
    badge = '<span class="badge badge-ok">CONSISTENT (CR &le; 0.10)</span>' if consistent else '<span class="badge badge-bad">INCONSISTENT (CR &gt; 0.10)</span>'
    weights = ahp.get("weights_eigen") or ahp.get("weights_geom") or {}

    bar_rows = []
    for label, weight in sorted(weights.items(), key=lambda kv: -float(kv[1])):
        pct = max(0.0, min(100.0, float(weight) * 100.0))
        bar_rows.append(
            f"<tr><td><strong>{_esc(label)}</strong></td><td>{pct:.2f}%</td>"
            f'<td><div class="bar-track"><div class="bar-fill" style="width:{pct:.1f}%"></div></div></td></tr>'
        )

    parts = [
        '<div class="grid">'
        f'<div class="card"><div class="kpi-label">Consistency Ratio (CR)</div><div class="kpi-value">{float(cr):.4f}</div>{badge}</div>'
        f'<div class="card"><div class="kpi-label">&lambda; max</div><div class="kpi-value">{_esc(ahp.get("lambda_max", "-"))}</div></div>'
        f'<div class="card"><div class="kpi-label">Revision Rounds</div><div class="kpi-value">{_esc(data.get("revision_rounds", 0))}</div></div>'
        "</div>",
        '<div class="card"><h2>Criterion Weights</h2>'
        "<table><thead><tr><th>Criterion</th><th>Weight</th><th>Share</th></tr></thead>"
        f"<tbody>{''.join(bar_rows)}</tbody></table></div>",
    ]

    if ahp.get("worst_triad"):
        parts.append(
            '<div class="card"><h2>Worst Inconsistent Triad</h2>'
            f"<pre>{_esc(json.dumps(ahp['worst_triad'], ensure_ascii=False, indent=2))}</pre></div>"
        )
    if data.get("option_ranking"):
        opt_rows = "".join(
            f"<tr><td>#{idx + 1}</td><td><strong>{_esc(item['option'])}</strong></td><td>{float(item['score']):.4f}</td></tr>"
            for idx, item in enumerate(data["option_ranking"])
        )
        parts.append(
            '<div class="card"><h2>Option Ranking</h2>'
            "<table><thead><tr><th>Rank</th><th>Option</th><th>Weighted Score</th></tr></thead>"
            f"<tbody>{opt_rows}</tbody></table></div>"
        )
    if data.get("sensitivity"):
        parts.append(
            '<div class="card"><h2>Sensitivity Analysis (&plusmn;10%)</h2>'
            f"<pre>{_esc(json.dumps(data['sensitivity'], ensure_ascii=False, indent=2))}</pre></div>"
        )
    return "".join(parts)


def _render_soda(data: Dict[str, Any]) -> str:
    analysis = data.get("analysis", data)
    mermaid = data.get("mermaid", "")
    tails = analysis.get("tails_root_causes", [])
    heads = analysis.get("heads_outcomes", [])
    hubs = analysis.get("top_hubs", [])
    has_loop = analysis.get("has_feedback_loop", False)
    potent = analysis.get("potent_levers", {})

    def _li(items: Sequence[Any]) -> str:
        return "".join(f"<li>{_esc(x)}</li>" for x in items) or "<li class='meta'>None</li>"

    hub_items = [f"{h[0]} (degree {h[1]})" if isinstance(h, (list, tuple)) else str(h) for h in hubs]
    potent_items = [f"{k} -> reaches {v} head(s)" for k, v in potent.items()]

    return (
        '<div class="grid-2">'
        f'<div class="card"><h2>Tails (Root Causes / Levers)</h2><ul class="clean">{_li(tails)}</ul></div>'
        f'<div class="card"><h2>Heads (Terminal Outcomes / Goals)</h2><ul class="clean">{_li(heads)}</ul></div>'
        f'<div class="card"><h2>Centrality Hubs</h2><ul class="clean">{_li(hub_items)}</ul></div>'
        f'<div class="card"><h2>Potent Levers &amp; Feedback Loops</h2>'
        f'<p>Feedback Loop Detected: <span class="badge {"badge-warn" if has_loop else "badge-ok"}">{_esc(has_loop)}</span></p>'
        f'<ul class="clean">{_li(potent_items)}</ul></div>'
        "</div>"
        '<div class="card"><h2>Mermaid Causal Map Source</h2>'
        f"<pre><code>{_esc(mermaid)}</code></pre></div>"
    )


def _render_di(data: Dict[str, Any]) -> str:
    a = data.get("strategy_a", {})
    b = data.get("strategy_b", {})
    syn = data.get("synthesis", {})
    return (
        '<div class="grid-2">'
        f'<div class="card"><h2>Strategy A ({_esc(a.get("provider", "Family A"))})</h2>'
        f'<p class="meta"><strong>Premise:</strong> {_esc(a.get("premise", ""))}</p>'
        f"<pre>{_esc(json.dumps(a.get('plan', a), ensure_ascii=False, indent=2))}</pre></div>"
        f'<div class="card"><h2>Strategy B ({_esc(b.get("provider", "Family B"))})</h2>'
        f'<p class="meta"><strong>Premise:</strong> {_esc(b.get("premise", ""))}</p>'
        f"<pre>{_esc(json.dumps(b.get('plan', b), ensure_ascii=False, indent=2))}</pre></div>"
        "</div>"
        '<div class="card"><h2>Third-Family Dialectical Synthesis</h2>'
        f"<pre>{_esc(json.dumps(syn, ensure_ascii=False, indent=2))}</pre></div>"
    )


def _render_idea(data: Dict[str, Any]) -> str:
    agg = data.get("round2_aggregate") or data.get("aggregate") or data.get("round1_aggregate") or {}
    r1 = data.get("round1_aggregate") or {}
    unit = data.get("unit", "")
    parts = [
        '<div class="grid">'
        f'<div class="card"><div class="kpi-label">Aggregated Best (Median)</div><div class="kpi-value">{_esc(agg.get("agg_best_median", "-"))} {_esc(unit)}</div></div>'
        f'<div class="card"><div class="kpi-label">Trimmed Mean</div><div class="kpi-value">{_esc(agg.get("agg_best_trimmed_mean", "-"))} {_esc(unit)}</div></div>'
        f'<div class="card"><div class="kpi-label">{_esc(agg.get("target_ci_pct", 80))}% CI Range</div>'
        f'<div class="kpi-value">[{_esc(agg.get("agg_low_mean", "-"))}, {_esc(agg.get("agg_high_mean", "-"))}]</div></div>'
        f'<div class="card"><div class="kpi-label">Best IQR</div><div class="kpi-value">{_esc(agg.get("best_iqr", "-"))}</div></div>'
        "</div>"
    ]
    rows = []
    for est in data.get("round2_estimates") or data.get("estimates") or data.get("round1_estimates") or []:
        expert_name = est.get("expert_id") or est.get("expert") or est.get("id") or ""
        rationale_parts = []
        if est.get("rationale_best"):
            rationale_parts.append(f"Best: {est['rationale_best']}")
        if est.get("rationale_low"):
            rationale_parts.append(f"Low: {est['rationale_low']}")
        if est.get("rationale_high"):
            rationale_parts.append(f"High: {est['rationale_high']}")
        if est.get("stance_shift_reason"):
            rationale_parts.append(f"Shift: {est['stance_shift_reason']}")
        rationale = " | ".join(rationale_parts) if rationale_parts else str(est.get("rationale", ""))
        rows.append(
            f"<tr><td>{_esc(expert_name)}</td>"
            f"<td>{_esc(est.get('low', ''))}</td>"
            f"<td><strong>{_esc(est.get('best', ''))}</strong></td>"
            f"<td>{_esc(est.get('high', ''))}</td>"
            f"<td>{_esc(est.get('confidence', ''))}%</td>"
            f"<td>{_esc(rationale)}</td></tr>"
        )
    if rows:
        parts.append(
            '<div class="card"><h2>Final 4-Point Estimates</h2>'
            "<table><thead><tr><th>Expert</th><th>Low</th><th>Best</th><th>High</th><th>Conf</th><th>Rationale</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>"
        )
    if r1 and r1 is not agg:
        parts.append(
            '<div class="card"><h2>Round 1 vs Round 2 Shift</h2>'
            f"<pre>{_esc(json.dumps({'round1': r1, 'round2': agg, 'shift': data.get('round_shift')}, ensure_ascii=False, indent=2))}</pre></div>"
        )
    return "".join(parts)


def _render_ngt(data: Dict[str, Any]) -> str:
    agg = data.get("aggregation", data)
    ranking = agg.get("ranking", [])
    borda = agg.get("borda_scores", {})
    max_borda = max([float(v) for v in borda.values()] or [1.0]) or 1.0
    rows = []
    for idx, cand in enumerate(ranking):
        score = float(borda.get(cand, 0))
        pct = max(0.0, min(100.0, (score / max_borda) * 100.0))
        rows.append(
            f"<tr><td>#{idx + 1}</td><td><strong>{_esc(cand)}</strong></td><td>{_esc(borda.get(cand, 0))}</td>"
            f'<td><div class="bar-track"><div class="bar-fill" style="width:{pct:.1f}%"></div></div></td></tr>'
        )
    dedup = data.get("dedup", {}) if isinstance(data.get("dedup"), dict) else {}
    merged_dups = dedup.get("merged_duplicates", []) if isinstance(dedup.get("merged_duplicates"), list) else []
    merged_section = ""
    if merged_dups:
        dup_rows = "".join(
            f"<tr><td>{_esc(m.get('dropped', ''))}</td>"
            f"<td><strong>{_esc(m.get('kept', ''))}</strong></td>"
            f"<td>{_esc(m.get('similarity', ''))}</td></tr>"
            for m in merged_dups
            if isinstance(m, dict)
        )
        if dup_rows:
            merged_section = (
                '<div class="card"><h2>Merged Duplicates</h2>'
                "<table><thead><tr><th>Dropped (Merged)</th><th>Kept Candidate</th><th>Similarity</th></tr></thead>"
                f"<tbody>{dup_rows}</tbody></table></div>"
            )
    return (
        '<div class="grid">'
        f'<div class="card"><div class="kpi-label">Top Ranked</div><div class="kpi-value">{_esc(ranking[0] if ranking else "-")}</div></div>'
        f'<div class="card"><div class="kpi-label">Condorcet Winner</div><div class="kpi-value">{_esc(agg.get("condorcet_winner") or "None")}</div></div>'
        f'<div class="card"><div class="kpi-label">Kendall&apos;s W</div><div class="kpi-value">{_esc(agg.get("kendall_w", "-"))}</div></div>'
        "</div>"
        '<div class="card"><h2>NGT Borda Ranking</h2>'
        "<table><thead><tr><th>Rank</th><th>Candidate</th><th>Borda Score</th><th>Relative</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>"
        f"{merged_section}"
    )


def _render_premortem(data: Dict[str, Any]) -> str:
    findings = data.get("failure_modes") or data.get("failure_causes") or data.get("findings") or []
    wysiati = data.get("wysiati", [])
    if isinstance(wysiati, str):
        wysiati = [wysiati]
    biases = data.get("bias_checks") or data.get("bias_circuit_breaker") or []
    if isinstance(biases, dict):
        biases = [{"bias": k, "check_result": v} for k, v in biases.items()]
    diff = data.get("snapshot_diff")

    rows = []
    for f in findings:
        conf = f.get("confidence_level", "needs_verification")
        cls = "badge-ok" if conf == "grounded_in_evidence" else ("badge-warn" if conf == "needs_verification" else "badge-bad")
        rows.append(
            f"<tr><td><strong>{_esc(f.get('id', ''))}</strong></td>"
            f"<td>{_esc(f.get('failure_mode', f.get('title', '')))}</td>"
            f"<td>{_esc(f.get('cause', ''))}</td>"
            f'<td><span class="badge {cls}">{_esc(conf)}</span></td>'
            f"<td>{_esc(f.get('early_warning_signal', ''))}</td>"
            f"<td>{_esc(f.get('preventive_action', ''))}</td></tr>"
        )
    parts = [
        '<div class="grid">'
        f'<div class="card"><div class="kpi-label">Failure Modes</div><div class="kpi-value">{len(findings)}</div></div>'
        f'<div class="card"><div class="kpi-label">WYSIATI Gaps</div><div class="kpi-value">{len(wysiati)}</div></div>'
        f'<div class="card"><div class="kpi-label">Bias Checks</div><div class="kpi-value">{len(biases)}</div></div>'
        "</div>",
        '<div class="card"><h2>Failure Obituaries &amp; Preventive Actions</h2>'
        "<table><thead><tr><th>ID</th><th>Failure Mode</th><th>Cause</th><th>Confidence</th>"
        "<th>Early Warning</th><th>Preventive Action</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>",
    ]
    if wysiati:
        items = "".join(f"<li>{_esc(w)}</li>" for w in wysiati)
        parts.append(f'<div class="card"><h2>WYSIATI Blind Spots</h2><ul class="clean">{items}</ul></div>')
    if biases:
        items = "".join(
            f"<li><strong>{_esc(b.get('bias', b) if isinstance(b, dict) else b)}</strong>"
            + (f": {_esc(b.get('check_result', ''))}" if isinstance(b, dict) else "")
            + "</li>"
            for b in biases
        )
        parts.append(f'<div class="card"><h2>6-Bias Circuit Breaker</h2><ul class="clean">{items}</ul></div>')
    if diff:
        parts.append(
            '<div class="card"><h2>Longitudinal Snapshot Diff</h2>'
            f"<pre>{_esc(json.dumps(diff, ensure_ascii=False, indent=2))}</pre></div>"
        )
    return "".join(parts)


def _render_aar(data: Dict[str, Any]) -> str:
    rec = data.get("record", data)
    rcf = data.get("rcf_reference_class")
    q1 = rec.get("q1_intended_goal") or rec.get("what_was_supposed_to_happen") or ""
    q2 = rec.get("q2_actual_outcome") or rec.get("what_actually_happened") or ""
    q3_raw = rec.get("q3_variance_reasons") or rec.get("why_difference") or ""
    if isinstance(q3_raw, list):
        q3 = "; ".join(
            f"[{x.get('category', '')}] {x.get('reason', '')}" if isinstance(x, dict) else str(x)
            for x in q3_raw
        )
    else:
        q3 = str(q3_raw)
    sustain_raw = rec.get("q4_sustain") or rec.get("sustain") or ""
    improve_raw = rec.get("q4_improve") or rec.get("improve") or ""
    sustain = "; ".join(str(x) for x in sustain_raw) if isinstance(sustain_raw, list) else str(sustain_raw)
    improve = "; ".join(str(x) for x in improve_raw) if isinstance(improve_raw, list) else str(improve_raw)

    parts = [
        '<div class="grid-2">'
        f'<div class="card"><h2>1. What Was Supposed To Happen?</h2><p>{_esc(q1)}</p></div>'
        f'<div class="card"><h2>2. What Actually Happened?</h2><p>{_esc(q2)}</p></div>'
        f'<div class="card"><h2>3. Why Was There A Difference?</h2><p>{_esc(q3)}</p></div>'
        f'<div class="card"><h2>4. Sustain &amp; Improve</h2>'
        f'<p><strong>Sustain:</strong> {_esc(sustain)}</p>'
        f'<p><strong>Improve:</strong> {_esc(improve)}</p></div>'
        "</div>"
    ]
    if rcf:
        parts.append(
            '<div class="card"><h2>Updated RCF Reference Class Baseline</h2>'
            f"<pre>{_esc(json.dumps(rcf, ensure_ascii=False, indent=2))}</pre></div>"
        )
    return "".join(parts)


def _render_generic(data: Dict[str, Any]) -> str:
    return (
        '<div class="card"><h2>Structured Result</h2>'
        f"<pre>{_esc(json.dumps(data, ensure_ascii=False, indent=2))}</pre></div>"
    )


def render_report_html(
    method: str,
    title: str,
    data: Dict[str, Any],
    subtitle: str = "",
) -> str:
    """Renders a self-contained offline HTML5 report with adaptive light/dark styling."""
    m = (method or "generic").lower().replace("_", "-")
    if m == "delphi":
        body_html = _render_delphi(data)
    elif m in ("da-loop", "dialectic", "da"):
        body_html = _render_da_loop(data)
    elif m == "fmea":
        body_html = _render_fmea(data)
    elif m == "ahp":
        body_html = _render_ahp(data)
    elif m == "soda":
        body_html = _render_soda(data)
    elif m == "di":
        body_html = _render_di(data)
    elif m == "idea":
        body_html = _render_idea(data)
    elif m == "ngt":
        body_html = _render_ngt(data)
    elif m == "premortem":
        body_html = _render_premortem(data)
    elif m == "aar":
        body_html = _render_aar(data)
    else:
        body_html = _render_generic(data)

    html_lang = _detect_html_lang(title, subtitle, data)
    if m == "delphi":
        footer_text = (
            f"Quantitative stats computed deterministically; synthesis by neutral Lead Chair "
            f"&middot; dialectic-delphi-suite v{_esc(__version__)} (Pure Python stdlib)"
        )
    elif m == "di":
        footer_text = (
            f"Evidence parity &amp; scrubbing enforced deterministically; synthesis by neutral 3rd-family Chair "
            f"&middot; dialectic-delphi-suite v{_esc(__version__)} (Pure Python stdlib)"
        )
    else:
        footer_text = (
            f"Quantitative aggregation &amp; rendering computed deterministically by "
            f"dialectic-delphi-suite v{_esc(__version__)} (Pure Python stdlib)"
        )
    return f"""<!DOCTYPE html>
<html lang="{html_lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(title)} — dialectic-delphi-suite</title>
<style>{_CSS}</style>
</head>
<body>
<div class="container">
  <header class="hero">
    <div class="eyebrow">dialectic-delphi-suite v{_esc(__version__)} &middot; {_esc(m.upper())}</div>
    <h1>{_esc(title)}</h1>
    {f'<div class="meta">{_esc(subtitle)}</div>' if subtitle else ''}
    <div class="meta">Generated: {_esc(_utc_now_str())} &middot; Offline self-contained report (zero external CDNs)</div>
  </header>
  {body_html}
  <footer>{footer_text}</footer>
</div>
</body>
</html>
"""


def write_report_html(
    out_path: Path | str,
    method: str,
    title: str,
    data: Dict[str, Any],
    subtitle: str = "",
) -> Path:
    """Renders and atomically saves an offline single-file HTML report."""
    html_str = render_report_html(method=method, title=title, data=data, subtitle=subtitle)
    return atomic_write_text(out_path, html_str)
