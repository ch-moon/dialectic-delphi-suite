"""15-Methodology catalog loader and 2-of-3 decision problem router.

Evaluates the 2-of-3 high-stakes gate (`irreversible`, `cross_project`, `security_boundary`),
warns against multi-model overkill on trivial/reversible tasks, supports strategic /
market-entry / go-to-market queries in Korean & English, transparently reports each
method's ``implementation_status`` (``cli_runner`` | ``cli_calculator`` | ``spec_only``),
and always surfaces immediately runnable CLI next steps when applicable.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

CATALOG_PATH = Path(__file__).with_name("catalog.json")

_TRIVIAL_PATTERNS = (
    r"\btypo\b",
    r"\bspelling\b",
    r"\brename\s+(?:a\s+)?(?:var|variable|file|symbol)\b",
    r"\bfile\s+extension\b",
    r"\.[a-z0-9]{1,5}\s*(?:에서|to)\s*\.[a-z0-9]{1,5}",
    r"\bformat(?:ting)?\b",
    r"\bwhitespace\b",
    r"\bcolor\s+tweak\b",
    r"\bcss\s+color\b",
    r"\btrivial\b",
    r"\b5[\s-]?min(?:ute)?\b",
    r"\bquick\s+fix\b",
    r"\bminor\s+edit\b",
    r"\bdocs?\s+site\b",
    r"\b(?:locally|localhost|127\.0\.0\.1|dev\s+server)\b",
    r"오타",
    r"확장자",
    r"변수명\s*변경",
    r"간단한\s*수정",
    r"사소한\s*수정",
    r"색상\s*변경",
    r"들여쓰기",
    r"포맷팅",
    r"로컬(?:에서|로)\s*(?:실행|띄우|확인|테스트)",
    r"문서\s*사이트",
)

# NOTE: Do NOT duplicate broad tokens (like "확장" / "expand") across BOTH
# _IRREVERSIBLE_PATTERNS and _CROSS_PROJECT_PATTERNS, or a single word triggers 2-of-3!
_IRREVERSIBLE_PATTERNS = (
    r"\bmigrat(?:e|ion)\b",
    r"\birreversible\b",
    r"\block[\s-]?in\b",
    r"\bschema\s+(?:change|migration|redesign)\b",
    r"\bpublic\s+(?:api|release|launch)\b",
    r"\bcontract\b",
    r"\bvendor\b",
    r"\bcapital\b",
    r"\barchitecture\b",
    r"\bdatabase\s+(?:engine|choice|migration)\b",
    r"\bstrateg(?:y|ic)\b",
    r"\bfundamental\b",
    r"\bmarket\s+entry\b",
    r"\benter\s+(?:the\s+)?[a-z\s]*market\b",
    r"\bgo[\s-]?to[\s-]?market\b",
    r"\bgtm\b",
    r"\b(?:product|market|commercial|official|beta)\s+launch\b",
    r"\blaunch(?:ing)?\s+(?:a\s+new\s+|our\s+)?(?:product|service|startup|business|company|pricing|campaign)\b",
    r"\bacquisition\b",
    r"\bpricing\b",
    r"\bprice\s+(?:increase|hike|cut|change|raise)\b",
    r"\bbusiness\s+model\b",
    r"비가역",
    r"마이그레이션",
    r"아키텍처",
    r"선제\s*투자",
    r"전면\s*개편",
    r"공개\s*출시",
    r"벤더\s*선정",
    r"전략",
    r"시장\s*진출",
    r"진출",
    r"신규\s*사업",
    r"출시",
    r"투자",
    r"인수",
    r"가격.{0,12}(?:인상|인하|올려|올릴|내려|변경|정책)",
    r"요금.{0,12}(?:인상|인하|개편|변경)",
    r"단가",
    r"비즈니스\s*모델",
    r"수익\s*모델",
)

_CROSS_PROJECT_PATTERNS = (
    r"\bcross[\s-]?project\b",
    r"\bmulti[\s-]?(?:project|repo|service|team)\b",
    r"\bacross\s+(?:all\s+)?(?:services|systems|envs|environments|repos|teams)\b",
    r"\bshared\s+(?:interface|platform|library|schema|plugin)\b",
    r"\borg(?:anization)?[\s-]?wide\b",
    r"\bplatform\b",
    r"\becosystem\b",
    r"\bcompany[\s-]?wide\b",
    r"\bsuite\b",
    r"\bmarket(?:\s+entry|\s+expansion)?\b",
    r"\bmarket\s+expansion\b",
    r"\bexpand\s+into\b",
    r"\bgo[\s-]?to[\s-]?market\b",
    r"\broadmap\b",
    r"\bglobal\b",
    r"\binternational\b",
    r"\bnew\s+business\b",
    r"\bproduct\s+launch\b",
    r"\brevenue\b",
    r"\bmonetization\b",
    r"다중\s*프로젝트",
    r"전사",
    r"전\s*서비스",
    r"모든\s*서비스",
    r"공통\s*플랫폼",
    r"생태계",
    r"여러\s*팀",
    r"크로스",
    r"시장",
    r"신규\s*사업",
    r"해외",
    r"글로벌",
    r"로드맵",
    r"(?:사업|시장)\s*확장(?!자)",
    r"(?:일본|미국|유럽|아시아|중국|동남아)\s*(?:시장|진출|사업)?",
    r"매출",
    r"수익성",
)

_SECURITY_BOUNDARY_PATTERNS = (
    r"\bsecurity\b",
    r"\bauth(?:entication|orization)?\b",
    r"\boauth\b",
    r"\bmtls\b",
    r"\bsecret(?:s)?\b",
    r"\bcredential(?:s)?\b",
    r"\bleak(?:ed|s|ing)?\b",
    r"\brotate\b",
    r"\bbreach(?:ed)?\b",
    r"\bcompromis(?:e|ed)\b",
    r"\bhack(?:ed|ing|er|s)?\b",
    r"\bransomware\b",
    r"\bmalware\b",
    r"\bintrusion\b",
    r"\bexfiltrat(?:e|ed|ion)\b",
    r"\bunauthorized\b",
    r"\bbackdoor\b",
    r"\bddos\b",
    r"\bvulnerabilit(?:y|ies)\b",
    r"\bexploit(?:ed)?\b",
    r"\bpermission(?:s)?\b",
    r"\bsandbox\b",
    r"\bdata\s+loss\b",
    r"\bprivacy\b",
    r"\bpii\b",
    r"\bcompliance\b",
    r"\bencryption\b",
    r"\bsafety[\s-]?critical\b",
    r"\bproduction\s+outage\b",
    r"보안",
    r"인증",
    r"권한",
    r"비밀키",
    r"자격\s*증명",
    r"키\s*교체",
    r"유출",
    r"침해",
    r"해킹",
    r"탈취",
    r"랜섬웨어",
    r"악성\s*코드",
    r"무단\s*접근",
    r"취약점",
    r"데이터\s*손실",
    r"개인정보",
    r"샌드박스",
    r"치명",
)

# Targeted high-precision patterns per method (complementing catalog triggers)
_METHOD_BONUS_PATTERNS: Dict[str, Sequence[str]] = {
    "di": (
        r"\bvs\.?\b",
        r"\bversus\b",
        r"\bstrategy\s+a\b",
        r"\boption\s+a\b",
        r"\bbuild\s+vs\s+buy\b",
        r"\bshould\s+we\s+(?:enter|expand|launch|invest|pivot|build|raise|cut|increase|decrease)\b",
        r"\bgo[\s/-]?no[\s/-]?go\b",
        r"\bprice\s+(?:increase|hike|cut)\b",
        r"대결",
        r"a안\s*vs\s*b안",
        r"상반된\s*전제",
        r"(?:진출|출시|투자|확장|올려|내려|바꿔)야\s*할까",
        r"해야\s*할까",
        r"가격.{0,12}(?:인상|인하|올려|내려)",
        r"요금.{0,12}(?:인상|인하)",
    ),
    "ahp": (
        r"\bweight(?:s|ing)?\b",
        r"\bmulti[\s-]?criteria\b",
        r"\bpairwise\b",
        r"\bahp\b",
        r"\bconsistency\s+ratio\b",
        r"\bpricing\s+(?:model|strategy|tier)\b",
        r"\bbusiness\s+model\b",
        r"가중치",
        r"쌍대비교",
        r"계층분석",
        r"요금제",
        r"비즈니스\s*모델",
    ),
    "idea": (
        r"\bconfidence\s+interval\b",
        r"\b80%\s*ci\b",
        r"\b4[\s-]?point\b",
        r"\bhow\s+(?:long|many\s+days|much)\b",
        r"\bforecast\b",
        r"\bestimat(?:e|ion)\b",
        r"\brevenue\s+impact\b",
        r"\bprice\s+(?:increase|hike|cut)\b",
        r"신뢰구간",
        r"소요\s*(?:일수|기간|시간)",
        r"확률\s*추정",
        r"가격.{0,12}(?:\d+%|인상|인하|올려)",
        r"매출\s*영향",
    ),
    "ngt": (
        r"\bbrainstorm\b",
        r"\bshortlist\b",
        r"\brank(?:ing)?\s+(?:ideas|options|features)\b",
        r"\bvot(?:e|ing)\b",
        r"\bngt\b",
        r"아이디어\s*발굴",
        r"우선순위\s*투표",
    ),
    "premortem": (
        r"\bpre[\s-]?mortem\b",
        r"\bobituary\b",
        r"\bhow\s+(?:could|might|would)\s+(?:this|it)\s+fail\b",
        r"\bblind\s*spot\b",
        r"사전부검",
        r"망할\s*이유",
        r"실패\s*부고",
    ),
    "fmea": (
        r"\bfmea\b",
        r"\bfailure\s+mode\b",
        r"\baction\s+priority\b",
        r"\brpn\b",
        r"\bseverity\b",
        r"\bdetection\b",
        r"고장형태",
        r"심각도",
        r"검출도",
    ),
    "soda": (
        r"\bsoda\b",
        r"\bcausal\s+map\b",
        r"\broot\s+cause\b",
        r"\bfeedback\s+loop\b",
        r"\bmessy\s+problem\b",
        r"인과지도",
        r"근본\s*원인",
        r"악순환",
    ),
    "da_loop": (
        r"\bdevil'?s\s+advocac(?:y|e)\b",
        r"\bred\s*team\b",
        r"\bpersona\b",
        r"\bpolish\s+(?:this\s+)?(?:draft|plan|proposal)\b",
        r"\bcritique\s+(?:this\s+)?(?:draft|plan|proposal)\b",
        r"레드팀",
        r"악마의\s*변호인",
        r"초안\s*검증",
        r"딸깍",
    ),
    "delphi": (
        r"\bdelphi\b",
        r"\bconsensus\b",
        r"\bcouncil\b",
        r"\bpolicy\b",
        r"\bmarket\s+entry\b",
        r"\bgo[\s-]?to[\s-]?market\b",
        r"\bexpan(?:d|sion)\b",
        r"\bstrateg(?:y|ic)\b",
        r"델파이",
        r"합의",
        r"전문가\s*패널",
        r"시장\s*진출",
        r"신규\s*사업",
        r"사업\s*확장",
    ),
    "rcf": (
        r"\breference\s+class\b",
        r"\bbase\s+rate\b",
        r"\boutside\s+view\b",
        r"\bplanning\s+fallacy\b",
        r"참조집단",
        r"외부\s*관점",
        r"기준율",
    ),
    "logic_model": (
        r"\blogic\s+model\b",
        r"\boutput(?:s)?\s+(?:vs\.?|versus|and)\s+outcome(?:s)?\b",
        r"\btheory\s+of\s+change\b",
        r"논리모형",
        r"산출.*성과",
    ),
    "scenario_planning": (
        r"\bscenario\s+planning\b",
        r"\b2\s*[x×]\s*2\b",
        r"\bno[\s-]?regret\b",
        r"\btripwire\b",
        r"시나리오\s*플래닝",
        r"무후회\s*전략",
    ),
    "bsc": (
        r"\bbalanced\s+scorecard\b",
        r"\bbsc\b",
        r"\bkpi(?:s)?\b",
        r"\bgoodhart\b",
        r"균형성과표",
        r"성과지표",
    ),
    "cta": (
        r"\bcognitive\s+task\b",
        r"\bcta\b",
        r"\bcdm\b",
        r"\btacit\s+knowledge\b",
        r"\bexpert\s+interview\b",
        r"암묵지",
        r"인지적\s*과업",
    ),
    "aar": (
        r"\baar\b",
        r"\bafter\s+action\b",
        r"\bpost[\s-]?mortem\b",
        r"\bretrospective\b",
        r"\blessons?\s+learned\b",
        r"사후검토",
        r"회고",
    ),
}

# Runnable CLI companions when a user's top intent matches a spec-only methodology
_SPEC_ONLY_RUNNABLE_FALLBACK: Dict[str, str] = {
    "logic_model": "da_loop",
    "cta": "aar",
    "scenario_planning": "delphi",
    "bsc": "ahp",
}


def load_catalog(path: Optional[Path] = None) -> Dict[str, Any]:
    """Load and return the 15-methodology catalog dictionary."""
    target = Path(path) if path is not None else CATALOG_PATH
    return json.loads(target.read_text(encoding="utf-8"))


def list_methods(
    function: Optional[str] = None,
    phase: Optional[str] = None,
    cli_runnable: Optional[bool] = None,
    implementation_status: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """List catalog methodologies with optional filters by function, phase, CLI status, or implementation_status."""
    catalog = load_catalog()
    methods = list(catalog.get("methods", []))
    if function is not None:
        fn = function.strip().lower()
        methods = [m for m in methods if m.get("function") == fn]
    if phase is not None:
        ph = phase.strip().lower()
        methods = [m for m in methods if str(m.get("phase", "")).lower() == ph]
    if cli_runnable is not None:
        methods = [m for m in methods if bool(m.get("cli_runnable")) is cli_runnable]
    if implementation_status is not None:
        st = implementation_status.strip().lower()
        methods = [m for m in methods if str(m.get("implementation_status", "")).lower() == st]
    return methods


def get_method(method_id: str) -> Dict[str, Any]:
    """Return a single methodology record by ID (raises KeyError if unknown)."""
    mid = method_id.strip().lower()
    for method in load_catalog().get("methods", []):
        if method.get("id") == mid:
            return method
    raise KeyError(f"Unknown methodology ID: {method_id!r}")


def _matches_any(text: str, patterns: Sequence[str]) -> bool:
    return any(re.search(pat, text, flags=re.IGNORECASE) for pat in patterns)


def _score_method_fit(query: str, method: Dict[str, Any]) -> Tuple[int, List[str]]:
    q_lower = query.lower()
    score = 0
    matched: List[str] = []

    mid = str(method["id"])
    if re.search(rf"(?<![A-Za-z0-9]){re.escape(mid)}(?![A-Za-z0-9])", q_lower):
        score += 5
        matched.append(f"id:{mid}")

    for trig in method.get("triggers_en", []):
        t = str(trig).lower()
        if t and t in q_lower:
            score += 3 if " " in t else 2
            matched.append(trig)

    for trig in method.get("triggers_ko", []):
        t = str(trig).lower()
        if t and t in q_lower:
            score += 3
            matched.append(trig)

    for pat in _METHOD_BONUS_PATTERNS.get(mid, ()):
        if re.search(pat, query, flags=re.IGNORECASE):
            score += 3
            matched.append(f"pattern:{pat}")

    return score, matched


def _is_runnable_status(method: Dict[str, Any]) -> bool:
    return method.get("implementation_status") in ("cli_runner", "cli_calculator")


def route_problem(
    query: str,
    irreversible: Optional[bool] = None,
    cross_project: Optional[bool] = None,
    security_boundary: Optional[bool] = None,
) -> Dict[str, Any]:
    """Evaluate the 2-of-3 high-stakes gate and recommend the lowest-sufficient 1-2 methods.

    Args:
        query: Natural-language description of the decision or problem (English or Korean).
        irreversible: Explicit override for whether the decision is hard/costly to reverse.
        cross_project: Explicit override for whether the decision spans multiple projects/teams.
        security_boundary: Explicit override for whether security/safety/data-loss boundaries apply.
    """
    text = (query or "").strip()
    catalog = load_catalog()
    methods: List[Dict[str, Any]] = catalog.get("methods", [])
    by_id = {m["id"]: m for m in methods}

    trivial = _matches_any(text, _TRIVIAL_PATTERNS)

    irr = bool(irreversible) if irreversible is not None else _matches_any(text, _IRREVERSIBLE_PATTERNS)
    cross = bool(cross_project) if cross_project is not None else _matches_any(text, _CROSS_PROJECT_PATTERNS)
    sec = bool(security_boundary) if security_boundary is not None else _matches_any(text, _SECURITY_BOUNDARY_PATTERNS)

    # NEVER skip security/incident/credential prompts OR irreversible/strategic decisions
    # (pricing, migrations, architecture, contracts) as trivial even if "dev server" or
    # "locally" appears; also never misclassify explicit 2-of-3 high-stakes overrides.
    explicit_high_stakes = sum(
        1 for flag in (irreversible, cross_project, security_boundary) if flag is True
    )
    if sec or irr or explicit_high_stakes >= 2:
        trivial = False

    # For routine local dev/docs tasks with no explicit override, no security boundary,
    # and no irreversible/strategic signal, do not inflate incidental words like "platform"
    # into a cross-project panel trigger.
    if trivial and not sec and not irr and explicit_high_stakes == 0:
        if irreversible is None:
            irr = False
        if cross_project is None:
            cross = False

    criteria_met = int(irr) + int(cross) + int(sec)
    heavy_panel_warranted = (criteria_met >= 2) and (not trivial)

    # Score all 15 methodologies against query intent
    scored: List[Tuple[int, str, List[str]]] = []
    for m in methods:
        sc, hits = _score_method_fit(text, m)
        if sc > 0:
            scored.append((sc, m["id"], hits))

    cost_rank = {"low": 0, "medium": 1, "high": 2}
    # Prefer higher fit score, then runnable CLI over spec-only on ties, then lower cost tier
    scored.sort(
        key=lambda item: (
            -item[0],
            0 if _is_runnable_status(by_id[item[1]]) else 1,
            cost_rank.get(by_id[item[1]].get("cost_tier", "medium"), 1),
            item[1],
        )
    )

    recommended_ids: List[str] = []
    reasons: Dict[str, str] = {}

    if trivial and not heavy_panel_warranted:
        recommended_ids = []
    else:
        for sc, mid, hits in scored[:2]:
            if recommended_ids and sc < 3:
                break
            recommended_ids.append(mid)
            sample_hits = ", ".join(hits[:3])
            reasons[mid] = f"Matched intent signals ({sample_hits})."

        if not recommended_ids:
            if heavy_panel_warranted:
                recommended_ids = ["delphi"]
                reasons["delphi"] = (
                    "2-of-3 high-stakes gate triggered with strategic/broad scope; start with blind multi-family Delphi."
                )
            elif criteria_met == 1:
                recommended_ids = ["premortem" if sec else "da_loop"]
                rid = recommended_ids[0]
                reasons[rid] = (
                    "Single high-stakes criterion detected; a focused lightweight check is sufficient."
                )

    # Guarantee an immediately runnable CLI next step whenever only spec_only methods matched
    runnable_next_steps: List[str] = []
    if recommended_ids:
        for mid in recommended_ids:
            cmd = by_id[mid].get("cli_command")
            if cmd and cmd not in runnable_next_steps:
                runnable_next_steps.append(str(cmd))
        if not runnable_next_steps:
            fallback_id = _SPEC_ONLY_RUNNABLE_FALLBACK.get(recommended_ids[0], "delphi")
            fb_method = by_id[fallback_id]
            if len(recommended_ids) < 2 and fallback_id not in recommended_ids:
                recommended_ids.append(fallback_id)
                reasons[fallback_id] = (
                    f"Runnable CLI companion for spec-only '{recommended_ids[0]}' "
                    f"(use `{fb_method['cli_command']}` today)."
                )
            if fb_method.get("cli_command"):
                runnable_next_steps.append(str(fb_method["cli_command"]))

    # Detect matching built-in 2-step pipelines
    recommended_pipeline: Optional[str] = None
    rec_set = set(recommended_ids)
    if {"premortem", "fmea"}.issubset(rec_set):
        recommended_pipeline = "premortem-to-fmea"
    elif {"delphi", "da_loop"}.issubset(rec_set):
        recommended_pipeline = "delphi-to-dialectic"

    # Build overkill warning whenever 2-of-3 gate is NOT satisfied
    overkill_warning: Optional[str] = None
    if trivial and not heavy_panel_warranted:
        overkill_warning = (
            "OVERKILL WARNING (2-of-3 rule: 0/3 or trivial reversible task): "
            "Do NOT convene a multi-model panel. Handle directly with a single model."
        )
    elif not heavy_panel_warranted:
        low_cost_only = bool(recommended_ids) and all(
            by_id[mid].get("cost_tier") == "low" for mid in recommended_ids
        )
        if not low_cost_only:
            overkill_warning = (
                f"OVERKILL WARNING (2-of-3 rule: only {criteria_met}/3 high-stakes criteria met — "
                f"irreversible={irr}, cross_project={cross}, security_boundary={sec}): "
                "Avoid heavy multi-family panels unless scope is irreversible, cross-project, or touches a security boundary."
            )

    recommended_methods: List[Dict[str, Any]] = []
    anti_trigger_notes: List[str] = []
    for mid in recommended_ids:
        m = by_id[mid]
        recommended_methods.append(
            {
                "id": m["id"],
                "name_en": m["name_en"],
                "name_ko": m["name_ko"],
                "function": m["function"],
                "phase": m["phase"],
                "implementation_status": m.get("implementation_status", "spec_only"),
                "cli_runnable": bool(m.get("cli_runnable")),
                "cli_command": m.get("cli_command"),
                "cost_tier": m["cost_tier"],
                "math_engine": m["math_engine"],
                "reason": reasons.get(mid, "Recommended as lowest-sufficient method."),
            }
        )
        for note in m.get("anti_triggers", [])[:1]:
            anti_trigger_notes.append(f"[{mid}] Anti-trigger: {note}")

    return {
        "query": text,
        "two_of_three": {
            "irreversible": irr,
            "cross_project": cross,
            "security_boundary": sec,
            "criteria_met": criteria_met,
            "heavy_panel_warranted": heavy_panel_warranted,
        },
        "trivial_task_detected": trivial,
        "skip_suite": (trivial and not heavy_panel_warranted) or (criteria_met == 0 and not recommended_ids),
        "overkill_warning": overkill_warning,
        "recommended_methods": recommended_methods,
        "runnable_next_steps": runnable_next_steps,
        "recommended_pipeline": recommended_pipeline,
        "anti_trigger_notes": anti_trigger_notes,
    }
