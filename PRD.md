# PRD: Steam Drop-off Triage Agent

> Steam 게임의 글로벌 업적 달성률과 실제 유저 리뷰를 교차 조사해 유저 이탈 구간(Drop-off Cliff)의 원인을 진단하고, 사람 승인을 거쳐 실행 가능한 개선 백로그(GitHub 이슈·패치 리포트)로 남기는 에이전틱 워크플로 서비스

| 항목 | 내용 |
|---|---|
| 문서 버전 | v1.0 |
| 작성일 | 2026-12-14 |
| 상태 | 구현 및 평가 완료 (배포 준비) |
| 배포 형태 | 웹앱 (Streamlit Community Cloud) |
| 대상 도메인 | 게임 개발 (라이브/출시 후 유저 이탈 분석 & 패치 백로그 트리아지) |

---

## 1. 문제 정의

### 1.1 해결하려는 반복 업무
인디·중소 게임 개발팀이나 라이브 서비스 기획자·PM·프로그래머는 출시·대규모 패치·세일 직후마다 아래와 같은 유저 이탈 분석 업무를 반복한다.

1. Steam 글로벌 업적 달성률을 열어보고, 플레이어들이 어느 챕터·보스·시스템에서 대거 빠져나가는지 수동으로 추린다. (Steam 업적 목록은 스토리 순서가 아니라 생성순·무작위로 섞여 있어 메인 진행 퍼널을 직접 구분해야 한다.)
2. 이탈이 의심되는 구간을 잡은 뒤, Steam 부정 리뷰를 플레이타임별·키워드별로 뒤지며 "난이도 벽인지, 크래시/진행 불가 버그인지, 튜토리얼·UI 불편인지, 최적화 문제인지" 원인을 찾는다.
3. 필요한 경우 커뮤니티/위키에서 해당 보스·구간·패치 맥락을 확인한다.
4. 이미 등록된 백로그 이슈와 중복되지 않는지 확인한 뒤, 심각도와 담당 파트(클라이언트·기획·레벨·QA)를 붙여 개선 티켓으로 정리한다.

이 작업은 게임(또는 패치 주기) 1회 분석당 1~3시간이 걸리며, 게임마다 업적 구조와 이탈 원인이 달라 단순 스크립트나 1회성 LLM 요약으로는 자동화하기 어렵다.

### 1.2 이 에이전트가 하는 일
- **입력**: Steam 게임 이름 또는 `AppID` (예: `367520` Hollow Knight, `1245620` Elden Ring 등 실제 라이브 게임), 선택적으로 분석 초점(예: "초반 2시간 이탈 위주", "최신 패치 이후 버그 위주")
- **처리**: 게임 메타 조회 → 글로벌 업적·설명 수집 → 메인 진행 퍼널 재구성 및 이탈 절벽 탐지 → 플레이타임/키워드 조건을 바꿔가며 부정 리뷰 반복 조사 → 필요 시 커뮤니티/위키 교차 검증 → 기존 이슈 중복 확인 → 진단 리포트 및 개선 티켓 초안 작성 → 근거(수치·리뷰 ID) 자동 검증 및 검토 에이전트 검증
- **결과물**:
  1. 시각화된 **업적 진행 퍼널 & 이탈 절벽 차트**
  2. 실제 Steam 리뷰 원문(`recommendationid`, 플레이타임 포함)이 근거로 연결된 **이탈 원인 진단 리포트**
  3. 사람이 선택·수정 후 승인한 항목에 대해 생성되는 **GitHub 백로그 이슈** (또는 마크다운/CSV 패치 백로그)

### 1.3 범위 밖 (v1)
- 비공개/미출시 게임의 내부 텔레메트리 로그 연동 (공개 Steam API 데이터만 사용)
- Exophase 등 공식 API가 없고 Cloudflare 차단이 걸린 서드파티 사이트 스크래핑
- 게임 코드나 밸런스 데이터 테이블 자동 수정

---

## 2. 타겟 유저

| 유저 | 상황 | 얻는 것 |
|---|---|---|
| **인디·중소 게임 개발팀 (기획자 / 프로그래머)** | 별도 데이터 분석가나 유료 BI 파이프라인 없이 출시 후 이탈 원인을 빠르게 찾아 패치해야 함 | 업적 이탈 구간 + 리뷰 근거 + 담당 파트별 개선 티켓 초안을 몇 분 안에 확보 |
| **게임 PM / QA 리드** | 패치·할인 유입 이후 부정 리뷰가 늘었는데 무엇부터 고칠지 우선순위를 정해야 함 | 심각도(P0~P3)·영향 구간·중복 여부가 정리된 승인형 백로그 |
| **경쟁작·레퍼런스 분석가 (게임 디자이너)** | 우리 게임과 같은 장르의 Steam 히트작/경쟁작에서 유저들이 어디서 하차하는지 조사해야 함 | 아무 Steam 게임 AppID만 넣으면 5분 안에 이탈 분석 리포트 생성 |

---

## 3. 워크플로 설계

### 3.1 전체 흐름

```mermaid
flowchart TD
    A[트리거: 게임명 또는 Steam AppID 제출] --> B[1. 게임 조회 및 업적·달성률 수집<br/>도구]
    B -->|업적 없음 / 잘못된 AppID| X1[중단 또는 리뷰 전용 모드로 전환 안내]
    B --> C[2. 메인 진행 퍼널 재구성 및 이탈 절벽 후보 선정<br/>에이전트 판단 + 웹/위키 검색]
    C --> D[3. 이탈 원인 조사 루프<br/>에이전트 판단 + 리뷰/커뮤니티 도구]
    D -->|플레이타임·키워드 조건 변경해 추가 조사 필요| D
    D --> E[4. 원인 분류·가설 검증 및 기존 이슈 중복 확인<br/>에이전트 판단 + 이슈 검색 도구]
    E -->|근거 리뷰 부족| D
    E --> F[5. 진단 리포트 및 개선 티켓 초안 제출<br/>구조화 출력]
    F --> G[6. 검토 단계: 결정적 근거 검증 + 검토 에이전트<br/>수치·리뷰 ID 환각 체크]
    G -->|수치/리뷰 불일치 또는 논리 결함| D
    G --> H{7. 사람 승인 및 편집}
    H -->|티켓 선택·수정 후 승인| I[8. GitHub 이슈 일괄 등록 / 백로그 내보내기<br/>시스템 전용 도구]
    H -->|거절| J[종료: 리포트만 보관]
    I --> K[완료: 생성된 이슈 링크 및 리포트 표시]
```

### 3.2 단계별 책임 분리

| 단계 | 에이전트가 판단할 일 | 도구가 처리할 일 |
|---|---|---|
| 1. 게임·업적 수집 | - (시작 시 자동 또는 검색 결과 중 정확한 AppID 선택) | Steam Store 검색, 게임 메타 조회, 글로벌 업적 달성률 및 업적 이름/설명 수집 |
| 2. 퍼널 재구성 & 절벽 탐지 | 수집된 업적 중 "메인 진행 업적"과 "수집/도전/히든 업적"을 구분하고, 진행 순서와 급락 구간(이탈 절벽) 후보를 선정 | 업적 목록 정렬·통계 요약 제공, 필요 시 위키/공략 웹 검색으로 진행 순서 확인 |
| 3. 이탈 원인 조사 루프 | 절벽 구간에 대응하는 플레이타임 구간(예: 0~2시간, 2~10시간)·언어·키워드를 정해 리뷰를 반복 조회하고 원인을 좁힘 | 조건별 Steam 리뷰 조회(부정/긍정, 플레이타임 필터, 페이지네이션), 커뮤니티 웹 검색 |
| 4. 중복 확인 | 백로그 검색어 선택, 기존 이슈와 같은 원인인지 판정 | GitHub 저장소(또는 로컬 백로그 DB) 기존 이슈 검색 |
| 5. 리포트·티켓 제출 | 이탈 구간별 원인 분류, 근거 리뷰 매핑, 심각도(P0~P3), 담당 파트, 개선 제안 작성 | 스키마 검증 (필수 필드, enum, 티켓 최소 1건, 근거 최소 1건) |
| 6. 검토 | 리포트의 주장과 인용된 리뷰·업적 수치가 논리적으로 맞는지 판정 | 이번 실행에서 실제로 수집한 업적 ID·달성률·리뷰 ID(`recommendationid`) 목록과 결정적 대조 |
| 7. 사람 승인 | - (사람: 티켓별 등록 여부 선택, 우선순위·담당 파트·문구 수정, 승인/거절) | 승인 UI, 경고 배지, 드라이런 미리보기 |
| 8. 백로그 발행 | - (에이전트 호출 불가) | 승인된 티켓만 GitHub 이슈로 생성 또는 마크다운/CSV 파일 생성 |

### 3.3 이탈 원인 분류 체계 (`cause_category`)

| 코드 | 설명 | 대표 단서 |
|---|---|---|
| `DIFFICULTY_SPIKE` | 특정 보스·구간의 급격한 난이도 상승, 불합리한 밸런스 | 특정 보스 업적 직전 급락 + "unfair", "too hard", "nerf" 리뷰 |
| `BUG_OR_CRASH` | 크래시, 세이브 손상, 진행 불가(soft-lock) 버그 | 특정 챕터/업적 정체 + "crash", "stuck", "bug", "softlock" 리뷰 |
| `ONBOARDING_UX` | 초반 튜토리얼 부족, 길찾기·UI 불편, 조작감 문제 | 첫 진행 업적 자체의 낮은 달성률 + 플레이타임 0~2시간 부정 리뷰 |
| `PERFORMANCE` | 프레임 드랍, 셰이더 스터터링, 로딩·네트워크 지연 | 초반 이탈 + "FPS", "stutter", "optimization", "lag" 리뷰 |
| `PACING_CONTENT` | 중후반 반복 노가다(grind), 콘텐츠 부족, 지루함 | 중반 이후 완만한 급락 + 플레이타임 5~20시간 "boring", "repetitive" 리뷰 |
| `MONETIZATION_POLICY` | 과금, DRM, 계정 연동, 서버 운영 불만 | 업적 진행과 무관한 전역 부정 리뷰 급증 |
| `OTHER` | 위에 해당하지 않음 | - |

---

## 4. 도구 계획

### 4.1 도구 목록과 권한

| 도구 | 설명 (에이전트용 description 요지) | 권한 | 위험도 |
|---|---|---|---|
| `search_steam_game` | 게임 이름으로 Steam Store를 검색해 AppID와 출시 정보를 찾는다. 입력이 AppID가 아니라 게임명일 때 쓴다 | Steam 공개 API 읽기 전용 | 없음 |
| `get_game_achievements` | AppID의 게임 메타 정보, 글로벌 업적 달성률(%), 업적 표시 이름·설명을 결합해 가져온다. 실행 시작 시 필수 1회 호출 | Steam 공개 API 읽기 전용 (`STEAM_API_KEY` 있으면 스키마 API, 없으면 공개 커뮤니티 통계 폴백) | 낮음 |
| `fetch_steam_reviews` | AppID의 실제 유저 리뷰를 조건별(부정/긍정, 정렬, 언어, 플레이타임 범위, 키워드 필터)로 조회한다. 이탈 구간의 원인을 검증할 때 조건을 바꿔가며 호출한다 | Steam 공개 API 읽기 전용, 호출당 최대 30건 반환, 총 호출 상한 적용 | 낮음 |
| `search_community_context` | 웹에서 해당 게임의 업적 순서(스토리 진행도), 특정 보스·구간 공략, 알려진 패치/버그 맥락을 검색한다. 업적 이름만으로 순서를 판단하기 어려울 때만 쓴다 | 웹 검색 읽기 전용, 실행당 최대 3회 | 낮음 |
| `search_existing_issues` | 연결된 GitHub 저장소(또는 데모 백로그 DB)의 기존 이슈를 검색해 중복 티켓 생성을 방지한다 | GitHub/DB 읽기 전용 | 낮음 |
| `submit_diagnosis_report` | 재구성한 진행 퍼널, 이탈 절벽 진단, 근거 리뷰, 개선 티켓 초안을 최종 제출한다. 조사 완료 시 마지막에 반드시 1회 호출한다 | 로컬 DB 저장 | 없음 |
| `create_backlog_issues` | 승인된 티켓만 GitHub 이슈로 등록한다. **에이전트 도구 목록에 포함하지 않으며, 사람이 승인 버튼을 눌렀을 때만 시스템 코드가 실행한다** | GitHub 이슈 쓰기, 지정 저장소 1개만 제한 | **높음** |

> **권한 최소화 설계 원칙**: 외부 상태를 변경하는 `create_backlog_issues`는 에이전트에게 아예 노출하지 않는다. 에이전트는 조사와 초안 제출까지만 수행하고, 실제 쓰기는 승인 화면에서 사람이 체크한 항목에 대해서만 시스템 코드가 실행한다.

### 4.2 입력·출력 스키마

```jsonc
// search_steam_game
input:  { "reason": "string", "query": "string" }
output: { "games": [ { "appid": 367520, "name": "Hollow Knight", "price": "$14.99" } ] }

// get_game_achievements
input:  { "reason": "string", "appid": 367520 }
output: {
  "appid": 367520,
  "name": "Hollow Knight",
  "genres": ["Action", "Indie"],
  "release_date": "24 Feb, 2017",
  "schema_source": "steam_api | community_fallback",
  "total_achievements": 63,
  "achievements": [
    { "api_name": "CHARMED", "display_name": "Charmed", "description": "Acquire your first Charm", "percent": 65.4, "hidden": false }
  ]
}

// fetch_steam_reviews
input: {
  "reason": "string",
  "appid": 367520,
  "review_type": "negative | positive | all",
  "language": "english | koreana | all",
  "min_playtime_hours": 0,
  "max_playtime_hours": 1000,
  "keyword": "string (선택, 빈 문자열이면 전체)",
  "sort": "helpful | recent",
  "limit": 20                               // 최대 30
}
output: {
  "summary": { "review_score_desc": "Overwhelmingly Positive", "total_positive": 300000, "total_negative": 10000 },
  "fetched_count": 20,
  "reviews": [
    { "recommendation_id": "159283741", "voted_up": false, "playtime_hours": 4.2, "votes_up": 18, "timestamp": "2026-10-12", "text": "..." }
  ]
}

// search_community_context
input:  { "reason": "string", "query": "string" }
output: { "results": [ { "title": "string", "url": "string", "snippet": "string" } ] }

// search_existing_issues
input:  { "reason": "string", "query": "string" }
output: { "issues": [ { "number": 12, "title": "string", "url": "string", "state": "open | closed" } ] }

// submit_diagnosis_report
input: {
  "appid": 367520,
  "game_name": "Hollow Knight",
  "executive_summary": "string (3문장 이내)",
  "progression_funnel": [
    { "stage_order": 1, "stage_name": "초반 탐험", "achievement_api_name": "CHARMED", "display_name": "Charmed", "percent": 65.4, "is_cliff": false }
  ],
  "dropoff_findings": [
    {
      "finding_id": "F1",
      "title": "string",
      "from_achievement": "CHARMED",
      "to_achievement": "FALSE_KNIGHT",
      "drop_percent_points": 21.3,
      "cause_category": "DIFFICULTY_SPIKE | BUG_OR_CRASH | ONBOARDING_UX | PERFORMANCE | PACING_CONTENT | MONETIZATION_POLICY | OTHER",
      "root_cause": "string (확인된 사실과 추론 구분)",
      "confidence": 0.85,
      "evidence_review_ids": ["159283741", "159284002"],
      "evidence_quotes": [ { "review_id": "159283741", "playtime_hours": 4.2, "quote": "string (원문 발췌)" } ]
    }
  ],
  "proposed_tickets": [
    {
      "title": "string",
      "priority": "P0 | P1 | P2 | P3",
      "owner_team": "Client | Design | Level | QA | Performance",
      "related_finding_id": "F1",
      "action_plan": "string",
      "acceptance_criteria": "string",
      "duplicate_of": 0
    }
  ]
}
output: { "report_id": "string" }

// create_backlog_issues (시스템 전용 — 에이전트 미노출)
input:  { "report_id": "string", "selected_ticket_indices": [0, 1] }
output: { "created": [ { "title": "string", "issue_url": "string" } ] }
```

### 4.3 실패 처리 규칙

| 상황 | 처리 규칙 |
|---|---|
| Steam API / 웹 검색 / LLM API 429·5xx·타임아웃 | 지수 백오프(429의 경우 `retryDelay` 반영)로 최대 2회 재시도 → 실패 시 오류 내용을 도구 결과로 반환해 에이전트가 대체 경로 판단 |
| `GetSchemaForGame` 키 없음 또는 권한 오류 | **대체 경로**: Steam 커뮤니티 공개 업적 페이지 파싱으로 이름·설명 자동 폴백(`schema_source: community_fallback`). 이마저 실패하면 `api_name` + 웹 검색으로 진행 |
| 대상 게임에 업적이 0개인 경우 | 실행을 억지로 진행하지 않고 중단(`failed`) 또는 사용자에게 "업적이 없는 게임은 리뷰 전용 모드가 필요함" 안내 |
| `fetch_steam_reviews` 키워드 필터 결과 0건 | 오류 대신 `fetched_count: 0`과 함께 "키워드를 넓히거나 `keyword=''`, `language='all'`로 재조회하라"는 힌트 반환 |
| `search_community_context` 실패 또는 비활성(무료 등급 제한) | 웹 검색 없이 Steam 업적·리뷰만으로 진행하고 리포트에 `web_context_unavailable` 표시, 신뢰도 상한 0.75 적용 |
| `search_existing_issues` 실패 | 중복 확인 생략 상태로 진행하고 승인 화면에 경고 표시 |
| `submit_diagnosis_report` 스키마·의미 검증 실패 | 검증 오류를 돌려주고 재제출 최대 2회 허용 (문자열 필드 오염 시 구조화 출력 복구 단계 실행) → 재실패 시 `failed` |
| 검토 단계에서 수치/리뷰 ID 환각 발견 | 조사 루프로 1회 되돌려 수정 요청 → 재불일치 시 `confidence`를 0.3 이하로 낮추고 경고와 함께 사람에게 넘김 |
| `create_backlog_issues` 실패 | 리포트와 수정된 티켓을 DB에 보존하고 "다시 시도" 버튼과 마크다운/CSV 다운로드 제공 |

---

## 5. 에이전트 루프 & 오케스트레이션

### 5.1 아키텍처
- 프레임워크에 숨기지 않고 **계획 → 도구 호출 → 결과 관찰 → 다음 행동** 루프를 Python으로 직접 구현한다.
- LLM 호출은 제공자 계층(`llm.py`)으로 분리해 **Gemini**(공개 데모 기본값, 저비용/무료 등급)와 **Claude**(비교 실험·고정밀 모드)를 동일한 루프에서 전환할 수 있게 한다.
- **멀티 에이전트 구성 (2개 역할 + 결정적 검증기)**:
  1. **조사 에이전트 (Investigator)**: 업적 퍼널 재구성, 조건별 리뷰 반복 조사, 커뮤니티 교차 확인, 중복 조회, 리포트·티켓 초안 제출
  2. **검토 에이전트 (Reviewer)**:
     - **1차 결정적 검증기**: 리포트에 적힌 `achievement_api_name`과 `percent`가 실제 API 수집 값과 일치하는지(±0.2%p 이내), `evidence_review_ids`가 이번 실행에서 실제로 읽은 리뷰 ID 목록에 존재하는지 검사 (**환각 원천 차단**)
     - **2차 LLM 검토**: 인용된 리뷰 원문과 진단 원인·개선 티켓 사이에 논리적 비약이나 과장이 없는지 판정

### 5.2 상태 관리 및 재개

```
queued → fetching_base → investigating → reviewing → awaiting_approval → publishing → done
                               ↑             │               │
                               └─────────────┘               ├→ rejected
                          (근거 불일치 시 1회 되돌림)
어느 단계에서든 → failed | stopped(종료 조건 도달)
```

SQLite 저장 테이블:

| 테이블 | 주요 컬럼 |
|---|---|
| `runs` | `id`, `appid`, `game_name`, `status`, `focus_note`, `config_json`, `messages_json`(대화 체크포인트), `total_tokens_in`, `total_tokens_out`, `total_cost`, `total_ms`, `tool_calls`, `stop_reason`, `created_at` |
| `steps` | `run_id`, `seq`, `agent`, `type`(`llm`/`tool`/`check`), `tool_name`, `reason`, `input_json`, `output_json`, `tokens_in`, `tokens_out`, `cost`, `ms`, `error` |
| `collected_facts` | `run_id`, `fact_type`(`achievement`/`review`), `fact_key`(`api_name` 또는 `recommendation_id`), `payload_json` — **검토기의 결정적 환각 검증 기준** |
| `reports` | `id`, `run_id`, `body_json`, `review_verdict`, `review_notes`, `published_urls_json` |

- **중단 후 재개**: 매 스텝 완료 시 `messages_json`, `steps`, `collected_facts`를 SQLite에 저장한다. 실행이 끊기거나 `stopped` 상태가 되면 마지막 체크포인트에서 **"이어서 실행"** 또는 **"한도 늘려 이어서 실행"**으로 중단 지점부터 재개한다.

### 5.3 종료 조건 (무한 루프 및 비용 폭주 방지)

| 조건 | 기본값 | 도달 시 동작 |
|---|---|---|
| 최대 도구 호출 수 | 15회 | `stopped`, 현재까지 수집된 근거와 함께 부분 상태 표시 |
| 실행당 비용 한도 | \$0.30 | `stopped` |
| 실행당 시간 제한 | 180초 | `stopped` |
| 동일 도구·동일 인자 반복 | 2회 | 2회째 경고 메시지 반환, 3회째 강제 `stopped` |
| `submit_diagnosis_report` 검증 통과 | - | 조사 루프 종료, 검토 단계 진입 |

---

## 6. 사람 개입 지점 (Human-in-the-loop)

| 개입 지점 | 발생 조건 | 사람이 하는 일 |
|---|---|---|
| **백로그 티켓 선별·수정·승인** (필수) | 검토 통과 후 항상 | 제안된 티켓별로 등록 여부 체크, 우선순위(P0~P3)·담당 파트·제목·액션 플랜 수정 후 승인 또는 거절 |
| **신뢰도 낮음 / 리뷰 표본 부족 경고** | `confidence < 0.6` 또는 근거 리뷰 2건 미만 | 승인 화면 상단에 경고 배지 표시, 수동 보완 유도 |
| **검토 불일치 경고** | 1회 재조사 후에도 검토 `fail` 또는 `error` | 문제 사유를 명시하고 사람 확인 후 진행 |
| **중복 이슈 의심** | `duplicate_of > 0` | 신규 이슈 생성 대신 기존 이슈 링크 참조만 할지 체크 해제 가능 |
| **종료 조건 도달** | `stopped` 상태 | 한도를 2배로 늘려 이어서 실행하거나 현재 기록만 확인하고 종료 |

> **공개 배포 안전장치**: 일반 방문자가 배포 URL에서 승인 버튼을 누르면 **드라이런 모드**(생성될 GitHub 이슈 미리보기 + 마크다운/CSV 백로그 즉시 다운로드)로 동작하고, 관리자 비밀번호를 입력한 경우에만 실제 GitHub 이슈를 등록한다.

---

## 7. 관찰 가능성 (Observability)

- **실시간 진행 로그 & Trace 화면**:
  - 모든 조사 도구에 필수 인자 `reason`(이 도구를 왜 호출했는지 한 문장)을 두어 Trace에 기록한다.
  - 단계별 에이전트, 도구명, 호출 이유, 입력/출력 JSON, 오류/재시도 여부, 입력·출력 토큰, 비용(\$), 소요 시간(ms)을 표시한다.
- **병목 분석 대시보드**:
  - 총 소요 시간, 총 토큰, 총 비용, 도구 호출 수 메트릭과 함께 **단계/도구별 소요 시간 비율 막대 차트**를 제공해 어느 단계(Steam API vs LLM 호출 vs 검토)가 병목인지 한눈에 보여준다.
- **결과물 직접 검증 UI**:
  - 에이전트가 "분석을 끝냈다"고 말하는 텍스트만 보여주지 않고, **1) 업적 달성률 퍼널 막대 차트(이탈 절벽 강조)**, **2) 근거로 인용된 실제 Steam 리뷰 원문 카드(리뷰 ID·플레이타임·추천수)**, **3) 등록된 GitHub 이슈 링크 또는 다운로드 가능한 백로그 파일**을 직접 확인할 수 있게 제공한다.

---

## 8. MVP 기능과 화면 구성

### 8.1 핵심 기능 (MVP)
1. Steam 게임 검색 / 프리셋 선택 / AppID 직접 입력 + 분석 초점 입력
2. 조사 에이전트 루프 + Steam/웹/이슈 도구 연결 + 종료 조건
3. 결정적 수치·리뷰 ID 검증기 + 검토 에이전트 (불일치 시 1회 재조사)
4. SQLite 상태 저장 및 중단 실행 재개 (`이어서 실행`)
5. 시각화 리포트 (이탈 퍼널 차트 + 근거 리뷰 원문 뷰어)
6. Trace 화면 (호출 이유, 토큰·비용·시간, 병목 차트)
7. 승인·편집 화면 (티켓별 체크·수정, 드라이런 미리보기, 실제 GitHub 등록, 마크다운/CSV 다운로드)
8. 평가 스크립트 (`eval/run_eval.py`) 및 세팅 비교표·실패 사례표 렌더링

### 8.2 화면 구성 (4개 페이지)

| 화면 | 구성 요소 |
|---|---|
| **1. 새 분석** | 인기/대표 Steam 게임 빠른 선택 버튼(Hollow Knight, Elden Ring, Hades, Palworld 등) + 게임명/AppID 검색창, 분석 초점 입력, 실행 설정(모델, 도구 description 버전, 검토 에이전트 ON/OFF, 최대 도구 호출 수), 실행 버튼 및 실시간 진행 상태 |
| **2. 실행 상세** | 상태 배지, 요약 메트릭(시간·비용·토큰·도구 호출), `이어서 실행` 버튼, 탭 3개: **[진단 리포트 & 승인]**(퍼널 차트 + 이탈 원인 + 근거 리뷰 원문 + 티켓 체크/수정 승인 패널), **[Trace]**(병목 차트 + 단계별 상세), **[수집 데이터]**(원본 업적·리뷰 요약) |
| **3. 실행 기록** | 과거 실행 목록(게임명, 상태, 탐지된 절벽 수, 비용, 시간), 클릭 시 상세 이동 및 중단 건 재개 |
| **4. 평가 결과** | 세팅별 성능 비교표, 실패 사례 및 원인 단계 분석표 (`eval/results.md` + `eval/failure_log.md`) |

---

## 9. 실험 & 평가 계획

### 9.1 평가 세트 (실제 Steam 게임 10종)
실제 라이브 Steam 데이터를 쓰되, **평가 재현성**을 위해 Steam API 응답 스냅샷(`eval/snapshots/<appid>.json`)을 저장해 두어 세팅별 비교 시 동일한 입력으로 공정하게 측정한다.

| # | 게임 (AppID) | 장르 / 특성 | 검증 포인트 (기대 패턴) |
|---|---|---|---|
| G01 | Hollow Knight (`367520`) | 메트로배니아 | 초반 보스(False Knight / Hornet) 구간 급락 + 길찾기/난이도 리뷰 |
| G02 | Elden Ring (`1245620`) | 소울라이크 오픈월드 | Margit / Godrick 등 초기 보스 벽 + PC 최적화/난이도 리뷰 |
| G03 | Hades (`1145360`) | 로그라이크 액션 | 지역별 보스(Tartarus→Asphodel→Elysium) 퍼널 순서 재구성 정확도 |
| G04 | Cuphead (`268910`) | 보스 러시 플랫폼 | 높은 난이도 이탈 절벽(`DIFFICULTY_SPIKE`) 분류 정확도 |
| G05 | Subnautica (`264710`) | 서바이벌 어드벤처 | 스토리 진행 업적 vs 제작·탐험 업적 분리 능력 |
| G06 | Cyberpunk 2077 (`1091500`) | 오픈월드 RPG | 초반 프롤로그 이후 이탈 + 버그/최적화 리뷰 필터링 |
| G07 | Baldur's Gate 3 (`1086940`) | CRPG | Act 1 → Act 2 → Act 3 장시간 이탈 퍼널 + 3막 최적화 이슈 |
| G08 | Palworld (`1623730`) | 오픈월드 서바이벌 | 초반 빠른 성장 이후 중후반 반복/버그/서버 이슈 구분 |
| G09 | Celeste (`504230`) | 정밀 플랫포머 | 챕터별 명확한 선형 업적 퍼널 + 도전 업적(딸기/B-Side) 제외 능력 |
| G10 | 엣지케이스 (업적 없음 또는 극소수 리뷰 게임) | 예외 케이스 | 환각 없이 안전 중단 또는 경고 처리 검증 |

### 9.2 측정 지표

| 지표 | 정의 |
|---|---|
| **완료율** | 사람 개입 없이 검토 통과 리포트까지 도달한 비율 (예외 케이스 G10은 정상 안내 중단 시 성공) |
| **수치·리뷰 환각률** | 리포트의 업적 달성률 불일치(±0.2%p 초과) 또는 수집하지 않은 `recommendation_id` 인용 비율 (**목표 0%**) |
| **퍼널 타당도** | 재구성된 `progression_funnel`의 업적 달성률이 단조 감소 흐름을 따르고 수집/도전 업적을 적절히 걸러낸 비율 |
| **근거 충실도** | 모든 `dropoff_findings`에 실제 리뷰 원문 2건 이상이 연결되고 원인 분류가 리뷰 내용과 일치하는 비율 |
| **평균 시간 / 비용 / 도구 호출 수** | 실행당 평균 소요 시간(초), 비용(\$), 도구 호출 횟수 |

### 9.3 세팅 비교 실험 (E1~E4)

| 실험 | 비교 세팅 | 확인하려는 가설 |
|---|---|---|
| **E1 모델** | Gemini Flash-Lite vs Gemini Flash/Pro vs Claude Haiku/Sonnet | 퍼널 추론 정확도·속도·비용 트레이드오프 |
| **E2 도구 description** | `v1` (한 줄 간단 설명) vs `v2` (호출 시점·필터 전략·예시 포함) | 불필요한 리뷰 반복 호출 감소 및 근거 충실도 개선 여부 |
| **E3 검토 에이전트** | 검토 ON (결정적 검증 + LLM 검토) vs 검토 OFF | 수치·리뷰 환각 차단 효과 및 추가 비용·시간 측정 |
| **E4 종료 한도** | 도구 호출 6회 vs 15회 | 조사 깊이 부족으로 인한 조기 종료(`stopped`) 비율 비교 |

실패한 실행(잘못된 도구 선택, 키워드 0건 반복, 환각된 수치/리뷰, 중간 포기 등)은 `eval/failure_log.md`에 원인 단계와 개선 조치를 표로 축적한다.

---

## 10. 배포와 보안

- **배포**: Streamlit Community Cloud (GitHub 공개 저장소 연동, 누구나 URL만으로 접속해 실제 Steam 게임을 분석 가능)
- **비밀 정보 관리**: `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `STEAM_API_KEY`, `GITHUB_TOKEN`, `ADMIN_PASSWORD`는 환경변수/Streamlit Secrets로만 관리하고 저장소에는 `.env.example`과 `.streamlit/secrets.toml.example`만 둔다.
- **GitHub 토큰 권한**: fine-grained 토큰, 데모 백로그 저장소 1개에 대해 `Issues: Read and write`만 부여.
- **트래픽·비용 보호**: 동시 실행 1건 락(Lock), 일일 실행 한도(`DAILY_RUN_LIMIT`), 실행당 비용·시간·도구 호출 한도 적용.

---

## 11. 수용 기준 (배포 후 재확인)

| # | 수용 기준 |
|---|---|
| AC1 | 평가 세트 10개 중 **8개 이상**이 사람 개입 없이 검토 통과 리포트까지 완료 (G10은 안전 예외 처리) |
| AC2 | 업적 수치 및 리뷰 ID **환각 0건** |
| AC3 | 실행당 평균 비용 **\$0.15 이하**, 평균 소요 시간 **90초 이하** |
| AC4 | 배포 URL에서 프리셋 외 **임의의 실제 Steam 게임**을 검색해 끝까지 실행하고, 퍼널 차트·근거 리뷰 원문·Trace를 화면에서 확인 가능 |
| AC5 | 사람 승인 없이 GitHub 이슈가 생성된 경우 **0건** (공개 드라이런에서 실제 미등록 + 마크다운/CSV 다운로드 동작 확인) |
| AC6 | 중단(`stopped`)된 실행을 **이어서 실행**으로 체크포인트부터 재개해 완료 가능 |

---

## 12. 확장 계획 (선택 / 가점 요소)

| 확장 | 내용 |
|---|---|
| **자체 MCP 서버 (`mcp_server.py`)** | `search_steam_game`, `get_game_achievements`, `fetch_steam_reviews`를 표준 MCP 서버로 노출해 Claude Code나 다른 에이전트에서도 동일한 도구를 재사용 가능하게 구성 |
| **멀티 에이전트** | 조사 + 결정적 검증 + 검토 에이전트 (MVP에 기본 포함) |
| **패치 전후 비교 / 주간 스냅샷 트리거** | 특정 AppID의 주간 리뷰 변화를 GitHub Actions 스케줄로 자동 실행해 변화가 큰 구간을 알림 |
| **피드백 사이클** | 승인 화면에서 사람이 수정한 원인 분류·우선순위를 저장해 프롬프트와 도구 설명 개선 데이터로 활용 |

---

## 13. 구현 마일스톤

| 단계 | 산출물 |
|---|---|
| M1 | 프로젝트 초기 구조 + Steam API 클라이언트(`search`, `achievements`, `reviews` + 폴백) 단위 검증 |
| M2 | 도구 6개 스키마·실행기 + 조사 에이전트 루프 + SQLite 상태/재개 + 종료 조건 |
| M3 | `collected_facts` 기반 결정적 환각 검증기 + 검토 에이전트 |
| M4 | Streamlit UI (새 분석 / 퍼널 차트·근거 리뷰·승인 패널 / Trace·병목 차트 / 실행 기록 / 평가 결과) |
| M5 | 실제 Steam 게임 10종 스냅샷 평가 세트 구축 + E1~E4 실험 및 실패 사례 분석표 작성 |
| M6 | MCP 서버 확장(선택) + Streamlit Cloud 배포 + 수용 기준 AC1~AC6 점검 + 캡처본 포함 README 완성 |
