# Steam Drop-off Triage Agent

Steam 게임의 **글로벌 업적 달성률**과 **실제 유저 리뷰**를 교차 조사해 유저 이탈 구간(Drop-off Cliff)의 원인을 진단하고, 사람 승인을 거쳐 실행 가능한 개선 백로그(GitHub 이슈 · 마크다운/CSV 리포트)로 남기는 에이전틱 워크플로 서비스입니다.

- 기획 문서: [PRD.md](PRD.md)
- 회고 문서: [RETROSPECTIVE.md](RETROSPECTIVE.md)
- 배포 URL: https://zslayer-dev-steam-dropoff-triage-agent-app-kcpqly.streamlit.app/ (Gemini 무료 키 기반 공개 데모 · 하루 실행 20회 제한 · 이슈 등록은 드라이런 + MD/CSV 다운로드)

## 실제 결과물 캡처 (배포 환경 라이브 실행)

### 1. 새 분석 (대표 Steam 게임 프리셋 & 실시간 Steam 검색)
![새 분석 화면](docs/screenshots/01_home.png)

### 2. 실행 상세 — 업적 이탈 퍼널 차트 & 검증된 Steam 리뷰 근거 (`Lies of P` 실시간 검색 실행)
![이탈 퍼널 및 진단 리포트](docs/screenshots/02_report_funnel.png)

### 3. 사람 검토·수정·승인 (HITL) 및 드라이런 미리보기 · MD/CSV 백로그 다운로드
![사람 승인 및 드라이런 미리보기](docs/screenshots/03_approval_dryrun.png)

### 4. Trace — 단계별 병목 차트 & 실행 스텝 로그
![Trace 병목 및 실행 로그](docs/screenshots/04_trace.png)

### 5. 실험 & 평가 결과 (E1~E4 세팅 비교표 & 실패 사례 분석)
![평가 결과 화면](docs/screenshots/05_eval.png)

## 동작 개요

```
Steam 게임(AppID/이름) → 업적·달성률 수집(결정적)
  → 조사 에이전트 루프 ⟲ (fetch_steam_reviews / search_community_context / search_existing_issues)
  → submit_diagnosis_report
  → 검토 (수치·리뷰 ID 결정적 환각 검사 + 검토 에이전트, 불일치 시 1회 재조사)
  → 🙋 사람 선별·수정·승인 → GitHub 이슈 일괄 등록 / Markdown·CSV 백로그 다운로드
```

| 구성 | 위치 |
|---|---|
| 에이전트 루프, 상태 머신, 종료 조건, 재개, 환각 검증기 | `dropoff_agent/agent.py` |
| 모델 제공자 계층 (Gemini / Claude) | `dropoff_agent/llm.py` |
| Steam 공개 API & 커뮤니티/패치 검색 클라이언트 | `dropoff_agent/steam_client.py` |
| 도구 정의(스키마·v1/v2 description)와 실행기 | `dropoff_agent/tools.py` |
| 상태 저장(SQLite): runs / steps / collected_facts / reports | `dropoff_agent/db.py` |
| GitHub 이슈 검색(읽기)·등록(승인 후 시스템 전용) | `dropoff_agent/github_client.py` |
| 리포트·이슈·CSV 포매터 | `dropoff_agent/report_format.py` |
| 웹 화면 (새 분석 / 실행 상세 / 실행 기록 / 평가 결과) | `app.py` |
| 표준 MCP 서버 (JSON-RPC 2.0 over stdio, 읽기 전용 도구 4개) | `mcp_server.py` |
| 실제 Steam 게임 10종 스냅샷 수집기 및 평가 실행기 | `eval/` |

### 안전장치 & 권한 최소화
- **이슈 쓰기 도구는 에이전트에게 제공하지 않습니다.** 에이전트는 조사와 티켓 초안 제출까지만 수행하고, 승인 화면에서 사람이 체크·수정한 티켓만 시스템 코드가 등록합니다.
- 관리자 비밀번호가 없으면 승인 시 **드라이런 모드**(GitHub 이슈 미리보기 + Markdown/CSV 즉시 다운로드)로 동작합니다.
- **결정적 환각 검증기(`fact_problems`)**: 리포트에 적힌 업적 `api_name`·달성률(%)과 인용된 리뷰 `recommendation_id`를 `collected_facts` DB와 대조해 없는 수치·가짜 리뷰 ID를 100% 차단합니다.
- **종료 조건 & 재개**: 도구 호출 15회, 비용 \$0.30, 시간 180초, 동일 호출 반복 감지. 중단 시 체크포인트(`messages_json`)에서 `이어서 실행` 가능합니다.

## 로컬 실행

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env   # GEMINI_API_KEY 등 입력
streamlit run app.py
```

- `GEMINI_API_KEY`: [Google AI Studio](https://aistudio.google.com)에서 무료 발급 (기본 모델 `gemini-3.5-flash-lite`)
- `STEAM_API_KEY` (선택): [Steam Web API Key](https://steamcommunity.com/dev/apikey). 비워 두어도 Steam 공개 커뮤니티 통계 폴백으로 동작합니다.
- `ANTHROPIC_API_KEY` (선택): Claude 모델(`claude-haiku-5-5` 등) 비교 실험 시 필요
- `GITHUB_REPO`, `GITHUB_TOKEN`, `ADMIN_PASSWORD` (선택): 실제 GitHub 이슈 등록 시 필요

## MCP 서버로 사용하기 (확장)

동일한 Steam 조사 도구 4개(`search_steam_game`, `get_game_achievements`, `fetch_steam_reviews`, `search_community_context`)를 표준 MCP 서버로 노출합니다.

```json
{
  "mcpServers": {
    "steam-dropoff-triage": {
      "command": "python",
      "args": ["C:/antigravity/steam-dropoff-triage-agent/mcp_server.py"]
    }
  }
}
```

## 실험 및 평가

```powershell
# 1. 실제 Steam 게임 10종 스냅샷 수집 (재현성 확보)
python -m eval.collect_snapshots

# 2. 세팅 비교 실험 (E1~E4)
python -m eval.run_eval --configs base desc-v1 no-review max6 haiku --snapshot
```

결과는 [eval/results.md](eval/results.md)와 [eval/failure_log.md](eval/failure_log.md)에 저장되며 웹앱의 **평가 결과** 탭에서도 확인할 수 있습니다.

### 실험 결과 요약 (실제 Steam 게임 10종 × 세팅 5종 = 50회)

| 세팅 | 완료율 | 환각률 | 퍼널 타당도 | 근거 충실도 | 원인 일치율 | 평균 시간(초) | 평균 비용($) | 평균 도구 호출 |
|---|---|---|---|---|---|---|---|---|
| `base` (`gemini-3.5-flash-lite`, v2, review ON, max15) | **100%** | **0%** | **100%** | **100%** | **100%** | 17.0 | 0.0000 | 2.7 |
| `desc-v1` (도구 설명 1줄 버전) | 100% | 0% | 100% | 100% | 100% | 19.8 | 0.0000 | 3.1 |
| `no-review` (검토 에이전트 OFF) | 100% | 0% | 100% | 100% | 100% | 16.5 | 0.0000 | 2.8 |
| `max6` (최대 도구 호출 6회) | 100% | 0% | 100% | 100% | 100% | 17.2 | 0.0000 | 2.8 |
| `haiku` (`claude-haiku-5-5`, v2, review ON, max15) | 100% | 0% | 80% | 100% | 100% | 67.6 | 0.0130 | 7.3 |

### 수용 기준 점검 (2026-12-14, 로컬 50회 평가 + 배포 URL 라이브 재확인)

| 기준 | 목표 | 결과 | 확인 내용 |
|---|---|---|---|
| AC1 완료율 | 10종 중 8개 이상 | ✅ 10/10 | `base` 100% (G10 Dota 2 업적 0개 예외 안전 중단 포함) |
| AC2 환각 | 수치·리뷰 ID 환각 0건 | ✅ 0건 (50회 + 라이브 전체) | `collected_facts` 대조 + 검토 에이전트가 1차 오류 3건 자가 복구 |
| AC3 비용·시간 | \$0.15 이하, 90초 이하 | ✅ \$0 / 17.0초 (`base`), \$0.013 / 67.6초 (`haiku`) | 배포 라이브(`Lies of P`): **15.9초 / \$0** |
| AC4 임의 게임 실행 | 라이브 Steam 검색·실행 | ✅ 배포 URL 확인 완료 | 프리셋 외 `Lies of P` (`AppID 1627720`) 실시간 검색 → 업적 53개 수집 → 15.9초, 도구 3회, 검토 `pass`, 퍼널 6단계·근거 리뷰 5건·Trace 확인 |
| AC5 승인 없는 등록 | 0건 | ✅ 배포 URL 확인 완료 | 쓰기 도구 에이전트 미노출. 배포 앱에서 승인 시 *"드라이런 완료 (실제 GitHub 미등록)"* + MD/CSV 다운로드 확인 |
| AC6 중단 후 재개 | 체크포인트 재개 가능 | ⚠️ 로컬 구현 확인 | SQLite `messages_json` 체크포인트 + `이어서 실행` 구현 (Streamlit Cloud는 컨테이너 재시작 시 로컬 SQLite 초기화 한계 존재) |

## 배포 (Streamlit Community Cloud)

1. 이 저장소를 GitHub에 공개로 업로드합니다.
2. [share.streamlit.io](https://share.streamlit.io)에서 **Create app** → 저장소, `main` 브랜치, 메인 파일 `app.py`를 선택합니다.
3. **Secrets**에 `.streamlit/secrets.toml.example` 형식으로 `GEMINI_API_KEY`(필수) 등을 입력하고 Deploy합니다.
