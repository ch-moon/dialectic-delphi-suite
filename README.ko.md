# Dialectic & Delphi Suite (`dsuite` v2.1.0)

**BYOS (Bring Your Own Subscriptions) · 결정론적 멀티모델 의사결정과학 스위트**

[English](README.md) | [한국어](README.ko.md) | [Orca 통합 가이드](docs/orca-integration.md) | [검증 기록 (VALIDATION.md)](VALIDATION.md) | [보안 정책](SECURITY.md) | [기여 가이드](CONTRIBUTING.md)

`Python >= 3.10` · **외부 의존성 0개** · **4+1 격리 로컬 AI CLI** · **4-호스트 호환** · **15대 프레임워크 (실행 러너 10 + RCF 계산기 1 + 스펙 4)** · **MIT 라이선스**

- **BYOS 종량제 API 0원 다진영 숙의:** 이미 보유한 로컬 정액제 AI CLI 구독(`claude`, `codex`, `agy`, `cursor-agent`, 네이티브 `grok`)을 클린룸 샌드박스로 묶어 추가 API 키나 외부 `pip` 패키지 없이 실행합니다.
- **결정론 Python 수리 엔진 + 제3진영 중립 좌장 합성:** 모든 정량 집계·일관성 검증·순위 투표·공식 AIAG-VDA 2019 FMEA 우선순위·인과지도·트리아지 게이트는 **순수 Python**이 계산하고, 블라인드 델파이 2라운드 산문 합의는 **제3진영 중립 좌장 LLM**이 합성합니다.
- **5초 무구독 오프라인 데모 + CLI 강제 Decision Gate:** 구독 없이 즉시 `dsuite demo`로 결과를 확인하고, `--gate` / `dsuite gate approve|reject` 인간 승인 게이트와 4대 호스트(Antigravity · Claude Code · Codex · Orca)를 지원합니다.

### 일반 LLM 의회(Council) 도구와의 결정적 차이
- **진짜 이종 진영 다양성, 추가 API 비용 0원:** 단일 모델 페르소나 스킬(단일 모델 진영 자기선호 편향)이나 OpenRouter 유료 웹 의회와 달리, `dsuite`는 로컬 정액 구독 CLI(`Claude` × `Codex` × `Gemini` × `Grok`)를 빈 임시 샌드박스에서 독립 실행합니다.
- **자유 토론을 넘어선 의사결정과학:** 단순 채팅 투표 1종이 아니라 순수 Python 수리 엔진으로 뒷받침되는 **10개 실행 방법론 + 1개 RCF 계산기 (+ 4개 로드맵 스펙)**을 제공합니다(LLM 암산 금지).
- **프롬프트 경고문이 아닌 코드 수준 보안·게이트 강제:** Fail-closed 시크릿 스캔(프롬프트·파일 전문·`--read-path`·스키마), 접두사/접미사 env 정제, SHA-256 고정 `--gate` 체크포인트를 코드로 강제합니다.

---

## 60초 빠른 시작 (구독 없이 오프라인 데모부터)

### 1. 클론, 0-의존성 설치, 5초 오프라인 쇼케이스

**macOS / Linux (`bash`):**
```bash
git clone https://github.com/ch-moon/dialectic-delphi-suite.git
cd dialectic-delphi-suite
pip install --no-deps -e .
dsuite demo
```

**Windows (`PowerShell`):**
```powershell
git clone https://github.com/ch-moon/dialectic-delphi-suite.git
cd dialectic-delphi-suite
pip install --no-deps -e .
dsuite demo
```

> **격리 설치 안내 (`venv` / `pipx`):** PEP 668 관리 환경(Debian/Ubuntu/Homebrew)에서는 가상환경(`python3 -m venv .venv && source .venv/bin/activate && pip install --no-deps -e .`)이나 `pipx install --editable .`을 권장합니다. 설치 없이 실행하려면 bash: `PYTHONPATH=src python -X utf8 -m dsuite demo`, PowerShell: `$env:PYTHONPATH = "src"; python -X utf8 -m dsuite demo`.

`dsuite demo`는 CLI 로그인 없이 엄격 모의 전용(strict mock-only) 모드로 1초 미만 완료되며, 블라인드 델파이(3개 모의 시트 + 제3진영 좌장)와 Pre-mortem -> 공식 AIAG-VDA 2019 FMEA 파이프라인(RPN 함정 예시: `S=9, O=2, D=7` [RPN 126] -> **`H`** vs `S=3, O=6, D=8` [RPN 144] -> **`L`**)을 실행해 오프라인 `report.html` 리포트를 `~/.dsuite`(또는 `--out-dir`)에 생성합니다.

### 2. 단계적 도입: CLI 1개로 시작해 4+1로 확장

첫날부터 5개 AI 구독을 모두 갖출 필요가 없습니다:

| 현재 로그인된 CLI 수 | 즉시 사용 가능한 기능 | 예시 명령어 |
| :--- | :--- | :--- |
| **0개** | 오프라인 `demo`, `route`, `catalog`, `guide`, `aar summary/rcf`, 전체 모의 테스트 | `dsuite demo` |
| **1개** (`claude`, `agy`, `grok`, 또는 `codex`) | 클린룸 단독 감사 위임 (`claude`/`agy`/`grok`은 `--read-path` 절대경로 해석 및 시크릿 사전 스캔 지원; `codex`는 중립 `evidence_bundle.md`/`--prompt-file` 사용) | `dsuite delegate --provider claude --prompt "examples/sample_plan.md 감사" --read-path examples` |
| **2개** (예: Claude + Codex) | 정량·위험 패널(`AHP`, `IDEA`, `NGT`, `Pre-mortem -> FMEA`, `SODA`) 및 병렬 DA 비평가(`critique-gate`) | `dsuite run ahp --spec examples/ahp_spec.json --providers claude,codex` |
| **3개 이상** (서로 다른 3진영) | **정통 변증법적 탐구(`di`)** (엄격한 3진영 분리: 전략 A + 전략 B + 중립 좌장) 및 3진영 `da-loop` | `dsuite run di --evidence examples/sample_plan.md --premise-a "무결성 우선" --premise-b "단순성 우선"` |
| **핵심 4개 (+ 선택 네이티브 `grok`)** | 4진영 직교 블라인드 델파이 + 제3진영 중립 좌장 + `--profile grok_native` | `dsuite doctor --live --strict` |

> **BYOS 쿼터 및 API 키 차단 원칙:** 일반 `dsuite doctor`는 설치된 CLI만 정직하게 진단하며 미설치 시트로 실패하지 않습니다(`--strict`는 핵심 4대 프론티어 시트 및 설치·인증된 `grok` 전체 통과를 검증). 모든 서브프로세스는 민감한 벤더/클라우드 env 접두사·접미사를 제거하고 `GROK_DISABLE_API_KEY_AUTH=1`을 강제해 정액 구독만 사용하며, 침묵 모델 폴백(`allow_failover=False`)을 금지합니다.

---

## 15대 의사결정과학 프레임워크 (정직한 구현 상태표)

[`src/dsuite/methods/catalog.json`](src/dsuite/methods/catalog.json)은 5대 경영 기능별 15개 방법론을 체계화하되, 호스트 토큰 비대화를 막기 위해 **초경량 스킬 스텁 2개 · Verdict-5 에이전트 2개 · 훅/상시규칙/MCP 0개**를 유지하고 `dsuite route`, `dsuite catalog`, `dsuite guide <topic>`(15개 토픽)으로 점진적 탐색을 제공합니다.

**구현 상태 요약:** **CLI 실행 러너 10종** (`cli_runner`) + **CLI 기준율 계산기 1종** (`cli_calculator`) + **로드맵 카탈로그 스펙 4종** (`spec_only`, `dsuite route`가 실행 가능한 CLI 대안과 함께 투명하게 안내).

| 경영 기능 | 프레임워크 | 상태 | 결정론 Python vs LLM 역할 구분 |
| :--- | :--- | :---: | :--- |
| **① 지식 추출** | **CTA** (CDM / ACTA / Think-Aloud) | `spec_only` | `catalog.json` 로드맵 스펙; 현재 `route`가 `delphi` / `aar`를 실행 대안으로 안내. |
| **② 구조화·전략** | **SODA** (인과 인지지형도) | **`cli_runner`** | LLM이 이해관계자별 인과 엣지 추출 -> **Python**이 비교/수학 연산자(`<`, `>`, `=`, `%`) 및 자기루프를 보존하며 반복 Tarjan SCC, 유한 예산 사이클 탐지, Tail/Head/Hub/유력 대안 및 `#quot;` 이스케이프 Mermaid 생성. |
| | **Logic Model**, **Scenario Planning**, **BSC** | `spec_only` | `catalog.json` 로드맵 스펙; `route`가 실행 가능한 CLI 동반자(`di`, `ahp`, `premortem`, `soda`)를 함께 추천. |
| **③ 판단 종합·예측** | **Delphi** (Classical / Policy / Modified / Dialectic) | **`cli_runner`** | **Python**이 패널 시트 사전 검증, `evidence_bundle.md` SHA-256 고정, 암호학적 블라인드 셔플, 일반 공학 용어(`cursor-based pagination`, `Google Cloud`)를 보존하는 화자 스크러빙, 체크포인트·좌장(단일/이중) 배제 강제; **제3진영 중립 좌장 LLM**이 2라운드 산문 합의와 구조화 평결 합성. |
| | **NGT** (명목집단기법) | **`cli_runner`** | LLM이 독립 발산 후 셔플된 정규 후보 ID(`C1..`) 투표 -> **Python**이 연산자 보존 중복 통합 및 **Borda · Condorcet · 동점 보정 Kendall's W** 계산. |
| | **AHP** (계층분석법) | **`cli_runner`** | LLM이 정/검증 역방향 쌍대비교 제출 -> **Python**이 위치편향 제거, 비반올림 float64 **Saaty 고유벡터**(`n <= 10`), `CR <= 0.10`, `worst_triad` 재평가 트리거, ±10% 민감도 역전 검사 수행. |
| | **IDEA Protocol** (Hemming, 2018) | **`cli_runner`** | LLM이 4점 추정(`low`/`best`/`high`/`confidence`) 제출 -> **Python**이 SI 대소문자 구분 단위(`MW` != `mW`) 및 라운드 일치 검증, 단조 클램프 투영, **80% 신뢰구간 표준화**, 중앙값/절사평균/IQR 집계. |
| | **RCF** (참조집단 예측법) | **`cli_calculator`** | `dsuite aar rcf --planned <N>`이 `aar_ledger.jsonl`에서 단일 측정 차원(`duration`/`cost`/`generic`)별로만 P50/P80 외부 관점 보정 계산 (`min_samples >= 3` 미달 시 활성 기준선 미보고). |
| **④ 비판·위험 검증** | **Devil's Advocacy (`da-loop`)** | **`cli_runner`** | 3진영 직교 루프(기본 Architect=`agy`, Red Team=`codex`, Beneficiary Persona=`claude`) -> **Python**이 `CRITICAL <= 2` 쿼터, `immutable_anchors_intact` 실검증, 공정 P1 슬롯(보안 발견은 Red Team 상위 3개 캡에서 면제), 연속 라운드 핑퐁 진동 감지, SHA-256 하이워터마크 확정 처리. |
| | **Dialectical Inquiry (`di`)** | **`cli_runner`** | 엄격한 3진영 분리(`family_a != family_b != chair`): 서로 다른 2개 진영이 동일 증거로 상반된 전략 A·B 독립 작성 -> 스크러빙 교차 심문 -> 제3진영 좌장 통합. |
| | **Pre-mortem** (Klein) | **`cli_runner`** | 병렬 클린룸 실패 부고 + `wysiati` + 6대 편향 체크 + **Python** 시계열 `history/` 스냅샷 diff. |
| | **FMEA** (공식 AIAG-VDA 2019) | **`cli_runner`** | 셔플된 정규 `FM-01..` ID별 비앵커링 독립 S/O/D 채점(단독 실행 시 Stage 0 후보 식별 및 의미 명칭 호환성 검증) -> **Python**이 보수적 심각도 집계 및 **공식 AIAG-VDA 2019 Action Priority (`H`/`M`/`L`)** 산출. |
| **⑤ 조직 학습** | **AAR** (사후검토법) | **`cli_runner`** | PII가 제거된 허용 목록 기반 4대 질문 사후검토를 `~/.dsuite/ledger/aar_ledger.jsonl`에 누적(`aar rcf` 환류) + 인간 승인 전제 초안 `proposed_rules.md` 생성. |

---

## 공식 AIAG-VDA 2019 (1st Edition) FMEA Action Priority 결정표

`src/dsuite/math_engines/fmea.py`는 **100개 구간 셀(1,000개 전체 `(S, O, D)` 튜플: `H=318`, `M=214`, `L=468`)** 공식 AIAG-VDA 2019 Action Priority 표를 그대로 구현해 전통 RPN(`S × O × D`)의 순위 역전 함정을 제거했습니다:

| 심각도 (`S`) | 발생도 (`O`) | `D 7–10` | `D 5–6` | `D 2–4` | `D 1` |
| :---: | :---: | :---: | :---: | :---: | :---: |
| **9–10** | **8–10** / **6–7** | **H** | **H** | **H** | **H** |
| **9–10** | **4–5** | **H** | **H** | **H** | **M** |
| **9–10** | **2–3** | **H** | **M** | **L** | **L** |
| **7–8** | **8–10** | **H** | **H** | **H** | **H** |
| **7–8** | **6–7** | **H** | **H** | **H** | **M** |
| **7–8** | **4–5** | **H** | **M** | **M** | **M** |
| **7–8** | **2–3** | **M** | **M** | **L** | **L** |
| **4–6** | **8–10** | **H** | **H** | **M** | **M** |
| **4–6** | **6–7** | **M** | **M** | **M** | **L** |
| **4–6** | **4–5** | **M** | **L** | **L** | **L** |
| **2–3** | **8–10** | **M** | **M** | **L** | **L** |
| *그 외 조합 (`O=1`, `S=1`, `S 4–6 & O 2–3`, `S 2–3 & O 2–7`)* | — | **L** | **L** | **L** | **L** |

**RPN 함정 실례:** 치명적 백업 손상(`S=9, O=2, D=7`, `RPN=126`)은 **`H`(높음)**로 판정되는 반면, RPN이 더 높은 경미한 UI 깜빡임(`S=3, O=6, D=8`, `RPN=144`)은 **`L`(낮음)**로 정확히 분류됩니다.

---

## 4계층 아키텍처 (Zero-Dependency 설계)

```mermaid
flowchart TD
    HOST["4대 호스트: Antigravity / Claude Code / Codex / Orca + 독립 CLI"] --> GUIDES["점진적 탐색: 초경량 SKILL 스텁 2개 + dsuite guide / skills get / route / catalog / demo"]
    GUIDES --> RUNNERS["Layer 4: 실행 러너 10종 + CLI 강제 게이트 파이프라인 (--gate / dsuite gate / --resume)"]
    RUNNERS --> MATH["Layer 3: 순수 Python 수리 엔진 (Saaty AHP, Hemming IDEA, 동점보정 NGT, 공식 AIAG-VDA 2019 FMEA, SODA Tarjan SCC, Triage)"]
    RUNNERS --> CORE["Layer 2: 클린룸 코어 (격리, Fail-Closed 시크릿 스캔, 패키징 스키마, 증거 동등성, 해시 체크포인트, 게이트, 원장, HTML 리포트)"]
    CORE --> P1["Pool 1: Claude Code 2.1.358 (Opus 5.6 / Sonnet 5.6)"]
    CORE --> P2["Pool 2: Codex CLI 0.180.0 (GPT-6.3 Astra / 6.2 Sol 500K)"]
    CORE --> P3["Pool 3: Antigravity CLI 1.6.4 (Gemini 4 Neon / Carbon 중립 좌장)"]
    CORE --> P4["Pool 4A: Cursor CLI 2026.12.10 (xAI Grok 4.7 기본)"]
    CORE --> P5["Pool 4B: 네이티브 xAI Grok CLI 1.0.116 (grok-4.7-build)"]
```

---

## 4-호스트 설치 & 4+1 라이브 검증 시트 카드

### 4-호스트 설치 및 호환 매트릭스

| 호스트 | 패키징 / 탐색 | 설치 · 활성화 방법 | 비고 |
| :--- | :--- | :--- | :--- |
| **Antigravity** | [`plugin.json`](plugin.json) (허용 최상위 필드 엄격 준수) | `~/.gemini/config/plugins/dialectic-delphi-suite/`에 배치 후 **Customizations -> Plugins**에서 활성화; `pip install --no-deps -e .`로 `dsuite` 설치. | 초경량 스킬 2개, Verdict-5 에이전트 2개, 훅/규칙/MCP 0개. |
| **Claude Code** | [`.claude-plugin/plugin.json`](.claude-plugin/plugin.json) | Claude Code 플러그인으로 등록(또는 `skills/*`를 `~/.claude/skills/`에 심볼릭 링크) + `pip install --no-deps -e .`. | 대소문자 비구분 OS에서 `CLAUDE.md` 자동 로딩 방지를 위해 `seats/anthropic-claude.md`로 명명. |
| **Codex** | [`.codex-plugin/plugin.json`](.codex-plugin/plugin.json) | Codex 플러그인 설정으로 설치(또는 `skills/*`를 `~/.codex/skills/`에 심볼릭 링크) + `pip install --no-deps -e .`. | `-s read-only`, `--no-read-memories`, 6대 `--disable` 강제. |
| **Orca (`stablyai/orca`)** | [`docs/orca-integration.md`](docs/orca-integration.md) (**문서 스펙 검증 호환**) | `pip install --no-deps -e .` 설치 후 Orca가 실행하는 하위 CLI 호스트에 스킬 활성화; 선택적으로 `orca.yaml`에 `dsuite doctor` 추가. | 네이티브 에이전트 스킬, 초경량 스텁, `dsuite guide orca`, `--gate` 게이트 연계. *(Orca Format 2 스펙상 `contributes.skills`는 미구현 예약 필드이므로 가짜 `orca-plugin.json` 미포함.)* |

### 4+1 라이브 검증 프로바이더 시트 카드 (`seats/*.md`)

| 풀 / 시트 | 시트 카드 | 상태 | 핵심 클린룸 격리 보장 |
| :--- | :--- | :--- | :--- |
| **Pool 1 — Anthropic** | [`seats/anthropic-claude.md`](seats/anthropic-claude.md) | 핵심 (라이브 검증) | `claude 2.1.358`, `claude-opus-5-6`, `--setting-sources ""`, `disableAllHooks`, `--permission-mode dontAsk`, 서버 실측 `modelUsage`, Constitution v2 인간 주체 위임 프레이밍. |
| **Pool 2 — OpenAI** | [`seats/codex.md`](seats/codex.md) | 핵심 (라이브 검증) | `codex 0.180.0`, `gpt-6.3-astra` / `gpt-6.2-sol` (500K), `--no-read-memories`, `--no-subagents`, `--web-search disabled`, 6대 `--disable`, `-s read-only`. |
| **Pool 3 — Google** | [`seats/agy.md`](seats/agy.md) | 핵심 좌장 (라이브 검증) | `agy 1.6.4`, `gemini-4-neon` / `gemini-4-carbon`, `--mode accept-edits --disable-slash-commands --sandbox` + 6대 deny 규칙, `--json-schema`, 8 KB 초과 시 브리프 파일 자동 전달. |
| **Pool 4A — xAI (Cursor)** | [`seats/cursor-grok.md`](seats/cursor-grok.md) | 핵심 기본 xAI (라이브 검증) | `cursor-agent 2026.12.10`, `grok-4.7-high` / `xhigh`, `--mode ask --trust`, OS별 `--sandbox`, **`CURSOR_CONFIG_DIR=<temp>` 필수 격리** (`cursor_user_config_untouched: true`), 알려진 `no_zdr` 차단. |
| **Pool 4B — xAI (네이티브 CLI)** | [`seats/grok-cli.md`](seats/grok-cli.md) | 라이브 검증 Opt-In (`--profile grok_native`) | `grok 1.0.116` (`xAI.GrokBuild`, 실측 `grok-4.7-build`, WinGet 자동 탐색), 임시 **`GROK_HOME=<temp>`** (`grok_user_config_untouched: true`), **`GROK_DISABLE_API_KEY_AUTH=1`**, 13종 교차 벤더 누수 차단, `--permission-mode dontAsk` + `--tools ""` + 정확한 `--disallowed-tools` (`write`) + 5x `--deny` + 네이티브 `--json-schema` (`structuredOutput`), Cursor `grok-build.cmd` 심 자동 거부. |

*(선택적 오프라인 Pool 5: `ollama` 기본 `qwen2.5:7b`, `tier="local"`, `zdr_status="known_zdr"`, 프론티어 패널에 자동 혼합 금지.)*

---

## 실행 가능 예제 (`examples/`) & Decision Gate 워크플로우

[`examples/sample_plan.md`](examples/sample_plan.md), [`examples/panel_spec.json`](examples/panel_spec.json), [`examples/panel_spec_grok_native.json`](examples/panel_spec_grok_native.json), [`examples/ahp_spec.json`](examples/ahp_spec.json)으로 즉시 실행할 수 있습니다.

### 탐색 · 라우팅 · 숙의 명령어

```bash
# 버전 일치 가이드 (15개 평문 토픽) & 15대 프레임워크 카탈로그
dsuite guide list
dsuite skills get claude-code-delegate
dsuite route "내년에 일본 시장에 진출해야 할까?"
dsuite catalog

# 4진영 블라인드 델파이 (기본 Cursor Grok 또는 네이티브 전용 스펙; `"provider": "xai"`는 프로파일에 따라 자동 라우팅)
dsuite run delphi --spec examples/panel_spec.json --profile standard
dsuite run delphi --spec examples/panel_spec_grok_native.json --profile grok_native

# 정량 · 적대적 방법론 러너
dsuite run ahp --spec examples/ahp_spec.json
dsuite run di --evidence examples/sample_plan.md --premise-a "즉각 폐기·무결성 우선" --premise-b "저지연·단순성 우선"
dsuite run idea --question "멀티리전 JWT 마이그레이션 총 공수" --unit "hours"
dsuite run ngt --topic "2주차 카나리 배포 전 핵심 안전장치"
dsuite run soda --problem "인증 전환 시 롤백이 반복되는 구조적 원인"
dsuite aar record --run-dir "<completed_run_dir>" --planned 8 --actual 11
dsuite aar rcf --planned 10
```

### CLI 강제 인간 의사결정 게이트 (`--gate`)

Decision Gate는 **CLI 재개 전반에서 강제**됩니다(플래그를 생략해도 건너뛸 수 없으며, Stage 1 실행 전 `gate_required=True`를 기록하고 Stage 1 아티팩트 SHA-256, Stage 2 설정 해시, `decision_history`를 검증합니다. `--by` 운영자명은 암호학적 사용자 인증이 아닌 로컬 감사 라벨입니다).

```bash
# 1단계: Pre-mortem 실행 후 status="awaiting_gate"로 안전 정지 (2단계 미실행)
dsuite pipeline premortem-to-fmea --target examples/sample_plan.md --out-dir ./my_risk_run --gate

# 게이트 요약(gate_summary.md) 및 지표 확인
dsuite gate list ./my_risk_run
dsuite gate show ./my_risk_run stage1_to_stage2
```

**경로 A — 승인 후 2단계 재개** (`--note` 지시가 2단계 FMEA 컨텍스트에 직접 전달됨):
```bash
dsuite gate approve ./my_risk_run stage1_to_stage2 --note "모바일 동시 리프레시 경합 및 60초 이내 폐기 우선 점검"
dsuite pipeline premortem-to-fmea --out-dir ./my_risk_run --resume
```

**경로 B — 반려 및 중단** (`dsuite gate reject`는 반려를 기록하고 종료 코드 `0`을 반환하며, 이후 `dsuite pipeline ... --resume` 호출은 2단계를 실행하지 않고 종료 코드 `3`으로 종료합니다. 반려 후 수정 재실행 시에는 새 `--out-dir`을 사용하세요):
```bash
dsuite gate reject ./my_risk_run stage1_to_stage2 --note "모바일 재시도 텔레메트리 누락; 기획안 보완 후 재실행"
```

---

## 보안 · 프라이버시(ZDR) · 클린룸 불변식

1. **Fail-Closed 사전 시크릿 스캐너 (`core/sanitizer.py`):** 프롬프트, **라인 슬라이싱 전 파일 전문**(`evidence.py`에서 UTF-8 · UTF-16 LE/BE · UTF-32 LE/BE 디코딩 지원), `--read-path` 대상(UTF-8 · UTF-16 LE/BE · UTF-32 LE/BE), JSON 스키마까지 검사해 OpenAI(`sk-`), Anthropic(`sk-ant-`), Google(`AIza...`), xAI(`xai-...`), Stripe, AWS(`AKIA`), GitHub(`ghp_`/`gho_`), GitLab(`glpat-`), Slack(`xox[baprs]-`), Hugging Face(`hf_`), `Authorization: Bearer`, JWT(`eyJ...`), 혼합 닫힘/미종결 PEM 개인키, camelCase·단일/점(`.`)·`#` 포함/다중 단어 YAML·JSON·인라인 시크릿 할당(따옴표 중첩 및 한글 인접 키 포함; `os.environ.get(...)`·`request.headers.get(...)`·`api_key: Optional[str] = None` 같은 정상 코드는 오탐 제외)을 감지하면 즉시 차단합니다(프롬프트·번들은 `--redact` 명시 시 마스킹). `--read-path`는 **단일 파일과 디렉터리 모두** 사전 검사 단계에서 1회 읽고 스캔한 불변 바이트 스냅샷만 `iso_dir/_staged_read_paths/`에 기록해 호스트 디렉터리 재탐색(TOCTOU)을 차단하며(`.git`·`node_modules`·`.venv`·`__pycache__`·미스캔 바이너리 파일 물리 제외, 원본/상위 디렉터리는 `--add-dir`에 절대 미노출), `.env`·시크릿·경로 이탈 심볼릭 링크/Windows NTFS 정션·읽기 실패 또는 200개 / 파일당 256 KiB 상한 초과 시 즉시 fail-closed 차단합니다. 증거 헤더는 상대 경로·파일명만 노출하며 호스트 절대 경로를 노출하지 않습니다.
2. **패키징 내장 스키마 & 엄격 JSON (`src/dsuite/schemas/`):** 14개 내장 스키마를 Python 휠 내부(`importlib.resources`)에서 로드해 CWD 스키마 섀도잉을 차단하고, `NaN`/`Infinity` 및 잘린 JSON을 엄격히 거부합니다.
3. **접두사/접미사 환경변수 정제 & 엄격 종료 검사:** 민감한 접두사(`ANTIGRAVITY_*`, `OPENAI_*`, `ANTHROPIC_*`, `AWS_*`, `SLACK_*`, `GROK_*`, `XAI_*`, `GITHUB_*`, `GITLAB_*`, `OPENROUTER_*`, `AZURE_OPENAI_*`, `HF_*`, `HUGGING_FACE_*`)와 접미사(`*_API_KEY`, `*_SECRET_KEY`, `*_ACCESS_KEY`, `*_AUTH_TOKEN`) 환경변수를 모두 제거한 뒤 어댑터 설정 변수를 병합하며 `DSUITE_GUEST=1`을 강제합니다. `supports_read_paths`를 지원하지 않는 프로바이더(`codex`, `cursor`, `ollama`)는 `--read-path` 요청 시 즉시 오류를 발생시키며, 5대 CLI 어댑터 모두 0이 아닌 종료 코드에서 `HarnessError`를 발생시킵니다.
4. **정직한 3단계 ZDR 분류 (`core/profiles.py`):** 모델을 `known_zdr`(로컬 Ollama `qwen2.5:7b`), `no_zdr`(`claude-fable-5-2-*`, `--allow-no-zdr` 없이 차단), `unknown`(클라우드 프론티어/미등록 모델 — 근거 없이 ZDR 보장으로 표기하지 않음)으로 투명하게 분류합니다.
5. **읽기 전용 서브에이전트 프로토콜 & 개인 설정 보호:** `agents/delphi.md`와 `agents/dialectic.md`의 읽기 전용 서브에이전트 프로토콜은 읽기 전용 도구 집합을 부여하는 호스트에서 강제되며 도구를 상속하는 호스트에서는 프롬프트 수준 가드로 동작합니다. `CURSOR_CONFIG_DIR`와 `GROK_HOME`은 디렉터리 생성 전 `~/.cursor`/`~/.grok`(및 하위 경로) 사용을 차단합니다. 상세 내용은 [`SECURITY.md`](SECURITY.md) 참고.

---

## 검증 및 CI

```bash
python -X utf8 scripts/validate.py
PYTHONPATH=src python -X utf8 -m unittest discover -s tests -v
```

GitHub Actions([`.github/workflows/ci.yml`](.github/workflows/ci.yml))는 `windows-latest`, `ubuntu-latest`, `macos-15-intel`(Python `3.10`, `3.12`)에서 `scripts/validate.py`, 오프라인 `unittest`, 레포 외부 클린 휠 설치(`pip install --no-deps .` -> 14개 패키징 스키마 로드, `python -m dsuite --version`, `dsuite catalog`, `dsuite route`, `dsuite demo`)를 자동 실행하도록 구성되어 있습니다. Windows 11 로컬 **5/5 프론티어 CLI 동시 라이브 실측**, 적대적 쓰기 차단 검증 및 알려진 한계는 [`VALIDATION.md`](VALIDATION.md)를 참고하세요.

## 라이선스

[MIT](LICENSE)
