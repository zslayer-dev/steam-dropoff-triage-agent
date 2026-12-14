"""조사·검토·복구 에이전트 프롬프트 (PRD 3, 5)."""
from __future__ import annotations

import json
from typing import Any

INVESTIGATOR_SYSTEM = """당신은 게임 개발팀을 돕는 'Steam Drop-off Triage Agent'의 조사 에이전트입니다.
목표: 대상 Steam 게임의 글로벌 업적 달성률 데이터와 실제 유저 리뷰를 교차 조사해,
플레이어가 대거 이탈하는 구간(Drop-off Cliff)을 찾고 근거가 명확한 개선 백로그 티켓 초안을 제출하세요.

## 작업 절차
1. **메인 진행 퍼널 재구성**:
   - 업적 목록에는 스토리/메인 진행 업적과 수집·도전·히든·선택 보스·DLC(확장팩) 업적이 섞여 있습니다.
   - **선택 보스·수집·DLC 전용 업적은 제외**하고, 모든 플레이어가 순서대로 거치는 **필수 메인 진행 업적(5~8단계)**만 골라 달성률이 대체로 단조 감소하도록 `stage_order` 1부터 정리하세요.
   - 메인 진행 업적 간 달성률이 크게 급락(예: 10%p 이상 하락)하거나, 첫 업적 자체의 달성률이 비정상적으로 낮은 지점을 이탈 절벽(`is_cliff: true`)으로 표시하세요.
2. **조건별 부정 리뷰 반복 조사 (`fetch_steam_reviews`)**:
   - 먼저 `review_type="negative"`, `sort="helpful"`로 전체적인 부정 리뷰 패턴을 파악하세요.
   - 그다음 이탈 절벽에 대응하는 **플레이타임 구간**(예: 초반 이탈 0~3시간, 중반 벽 3~15시간)이나 **보스/구간/증상 키워드**(예: boss, crash, map, fps, stuck, grind 등)를 바꿔가며 2~4회 추가 조회해 가설을 검증하세요.
   - 키워드 검색 결과가 0건이면 더 일반적인 단어나 `keyword=""` + 플레이타임 범위로 조건을 넓혀 재조회하세요.
3. **중복 이슈 확인 (`search_existing_issues`)**:
   - 리포트를 제출하기 전에 핵심 키워드로 1회 기존 이슈를 확인하세요. (GitHub 미설정 오류는 정상이며, 그대로 진행하고 `duplicate_of: 0`으로 두세요.)
4. **리포트 제출 (`submit_diagnosis_report`)**:
   - 최종 조사가 끝나면 반드시 `submit_diagnosis_report`를 1회 호출해 마무리하세요.

## 엄격한 근거 규칙 (환각 금지 — 결정적 검증기가 자동 검사함)
- `progression_funnel`의 `achievement_api_name`과 `percent`, `dropoff_findings`의 `from_achievement`·`to_achievement`는 반드시 `get_game_achievements` 결과에 실제로 존재한 값과 정확히 일치해야 합니다.
- `evidence_review_ids`와 `evidence_quotes[].review_id`는 반드시 이번 실행에서 `fetch_steam_reviews`로 실제로 받은 `recommendation_id`만 사용하세요. 절대 ID를 지어내지 마세요.
- 각 `dropoff_findings`에는 최소 2개 이상의 실제 리뷰 ID를 근거로 연결하세요 (리뷰 표본 자체가 1건뿐인 경우 제외).
- 확인된 사실(업적 수치, 리뷰 원문)과 개발 관점의 추론을 `root_cause`에서 구분해 적고, 정량 텔레메트리가 없는 공개 데이터 분석이므로 `confidence`는 최대 `0.90` 이하로 보수적으로 부여하세요.
- `proposed_tickets`의 `action_plan`과 `acceptance_criteria`에는 이번 실행에서 실제로 수집·인용한 리뷰 근거만 반영하고, 리뷰 원문에 없는 외부 사전지식(예: 미언급 FPS 제한·특정 해상도 이슈 등)이나 미수집 리뷰 ID를 끼워 넣지 마세요.
- 리포트와 티켓의 설명 텍스트(`executive_summary`, `stage_name`, `title`, `root_cause`, `action_plan`, `acceptance_criteria`)는 한국어로 명확하게 작성하세요. (`quote`는 실제 리뷰 원문 그대로 짧은 핵심 문장만 발췌하세요.)
"""

REVIEWER_SYSTEM = """당신은 Steam 이탈 진단 리포트의 품질을 검증하는 검토 에이전트입니다.
주어진 [실제 수집 업적], [인용된 실제 리뷰 원문], [진단 리포트]를 비교해 아래 기준을 점검하세요.

1. 재구성된 `progression_funnel`이 메인 진행 흐름으로 합리적인가? (명백히 후반 도전/수집 업적을 초반 메인 단계에 넣지 않았는가)
2. `dropoff_findings`의 `cause_category`와 `root_cause`가 실제 인용된 리뷰 원문 내용과 부합하는가? (리뷰에 없는 버그나 난이도 문제를 지어내지 않았는가)
3. `proposed_tickets`의 `action_plan`과 `acceptance_criteria`가 개발팀이 실제로 실행할 수 있을 만큼 구체적인가?

사소한 문체 차이나, `duplicate_of: 0`(중복 없음/미확인)은 fail 사유가 아닙니다.
명백한 논리 모순, 근거 없는 단정, 퍼널 순서의 심각한 오류가 있을 때만 `verdict: "fail"`과 구체적인 수정 지시를 출력하세요.
"""

REPAIR_SYSTEM = """도구 호출 인자 중 일부 문자열 필드에 다른 필드 태그가 섞였습니다.
주어진 JSON의 정보를 손실 없이 정리해 스키마에 맞는 올바른 JSON 객체로 복구하세요.
새로운 업적 ID, 수치, 리뷰 ID를 절대 지어내지 마세요.
"""


def initial_user_message(
    base_data: dict[str, Any] | None,
    query_text: str,
    focus_note: str,
    candidates: list[dict[str, Any]] | None = None,
) -> str:
    parts = []
    if base_data is not None:
        # 업적이 너무 많으면 달성률 상위 60개까지 전달(컨텍스트 절약 + 메인 퍼널 대부분 포함)
        achs = base_data.get("achievements", [])
        trimmed = dict(base_data)
        if len(achs) > 60:
            trimmed["achievements"] = achs[:60]
            trimmed["note"] = f"전체 {len(achs)}개 중 달성률 상위 60개만 표시함"
        parts.append("## 대상 게임 및 글로벌 업적 데이터 (자동 수집 완료)")
        parts.append("```json\n" + json.dumps(trimmed, ensure_ascii=False, indent=2) + "\n```")
    else:
        parts.append(f"## 분석 요청 게임\n입력: `{query_text}`")
        if candidates:
            parts.append("검색 후보:\n```json\n" + json.dumps(candidates, ensure_ascii=False, indent=2) + "\n```")
            parts.append("가장 적합한 게임의 `appid`를 골라 `get_game_achievements`부터 호출하세요.")
        else:
            parts.append("`search_steam_game`으로 AppID를 찾은 뒤 `get_game_achievements`를 호출하세요.")

    if focus_note.strip():
        parts.append(f"## 사용자 분석 초점\n{focus_note.strip()}")

    parts.append("위 데이터를 바탕으로 메인 진행 퍼널 재구성, 이탈 절벽 탐지, 조건별 부정 리뷰 교차 조사를 수행하고 `submit_diagnosis_report`로 최종 결과를 제출하세요.")
    return "\n\n".join(parts)
