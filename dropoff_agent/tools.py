"""에이전트 도구 정의(스키마 + v1/v2 description)와 실행기 (PRD 4).

권한 원칙:
- 에이전트에게 주어지는 도구는 모두 읽기 전용(Steam 공개 API, 패치/위키 검색, GitHub 이슈 읽기) 또는 로컬 리포트 제출뿐이다.
- 외부 쓰기 도구(create_backlog_issues)는 여기 포함하지 않으며, 승인 화면(app.py)에서 사람 승인 후 시스템 코드가 직접 실행한다.
"""
from __future__ import annotations

import re
from typing import Any

from . import db, github_client, steam_client

CAUSE_CATEGORIES = [
    "DIFFICULTY_SPIKE",
    "BUG_OR_CRASH",
    "ONBOARDING_UX",
    "PERFORMANCE",
    "PACING_CONTENT",
    "MONETIZATION_POLICY",
    "OTHER",
]
PRIORITIES = ["P0", "P1", "P2", "P3"]
OWNER_TEAMS = ["Client", "Design", "Level", "QA", "Performance"]

MAX_CONTEXT_CALLS_PER_RUN = 3

# ---------------------------------------------------------------------------
# 실험 E2: 도구 description v1(간단 1줄) vs v2(사용 시점·필터 전략·제약 포함)
# ---------------------------------------------------------------------------
DESCRIPTIONS = {
    "v1": {
        "search_steam_game": "Steam 스토어에서 게임을 검색한다.",
        "get_game_achievements": "게임의 업적과 달성률을 가져온다.",
        "fetch_steam_reviews": "Steam 유저 리뷰를 가져온다.",
        "search_community_context": "게임 패치노트와 위키 정보를 검색한다.",
        "search_existing_issues": "기존 GitHub 이슈를 검색한다.",
        "submit_diagnosis_report": "최종 진단 리포트와 개선 티켓을 제출한다.",
    },
    "v2": {
        "search_steam_game": (
            "게임 이름으로 Steam Store를 검색해 AppID, 게임명, 가격 목록을 반환한다 (읽기 전용). "
            "초기 데이터에 AppID가 아직 확정되지 않았을 때만 사용한다."
        ),
        "get_game_achievements": (
            "지정 AppID의 게임 메타 정보와 전 세계 유저 업적 달성률(%), 업적 이름·설명을 가져온다 (읽기 전용). "
            "이미 시작 시 자동 수집됐다면 다시 부를 필요 없고, 새로운 AppID를 확정했을 때 1회 호출한다."
        ),
        "fetch_steam_reviews": (
            "Steam의 실제 유저 리뷰를 조건별로 조회한다 (읽기 전용, 1회 최대 30건). "
            "1) 먼저 review_type='negative', sort='helpful', keyword=''로 전반적 불만 패턴을 본 뒤, "
            "2) 이탈 절벽 구간에 맞춰 min_playtime_hours/max_playtime_hours(예: 초반 0~3h, 중반 3~15h)나 "
            "keyword(예: 'boss', 'crash', 'fps', 'map', 'stuck')를 좁혀 2~4회 교차 검증한다. "
            "리포트의 evidence_review_ids에는 이 도구로 실제로 받은 recommendation_id만 인용할 수 있다."
        ),
        "search_community_context": (
            "Steam 공식 패치노트/뉴스와 Wikipedia에서 게임의 챕터·보스 순서나 알려진 패치·이슈 맥락을 검색한다 "
            "(읽기 전용, 실행당 최대 3회). 업적 이름만으로 메인 진행 순서를 판단하기 어렵거나, "
            "리뷰에 언급된 버그/밸런스가 최근 패치됐는지 확인할 때만 사용한다."
        ),
        "search_existing_issues": (
            "연결된 GitHub 백로그 저장소의 기존 이슈를 검색해 중복 티켓을 확인한다 (읽기 전용). "
            "원인을 정리한 뒤 리포트를 제출하기 전에 핵심 키워드로 1회 호출한다. "
            "저장소가 설정되지 않아 오류가 나면 무시하고 duplicate_of=0으로 진행한다."
        ),
        "submit_diagnosis_report": (
            "조사를 마치면 마지막에 반드시 1회 호출해 진행 퍼널, 이탈 원인 진단, 개선 티켓 초안을 제출한다. "
            "progression_funnel의 achievement_api_name·percent는 get_game_achievements 결과와 정확히 일치해야 하며, "
            "evidence_review_ids·evidence_quotes의 review_id는 fetch_steam_reviews로 받은 실제 ID만 넣는다. "
            "confidence는 0~0.9 사이로 보수적으로 적고, 각 문자열 필드에는 해당 내용만 넣는다."
        ),
    },
}


def report_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "appid": {"type": "integer"},
            "game_name": {"type": "string"},
            "executive_summary": {"type": "string", "description": "한국어 3문장 이내 핵심 요약"},
            "progression_funnel": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "stage_order": {"type": "integer"},
                        "stage_name": {"type": "string", "description": "단계 설명 (예: 1장 첫 보스)"},
                        "achievement_api_name": {"type": "string"},
                        "display_name": {"type": "string"},
                        "percent": {"type": "number"},
                        "is_cliff": {"type": "boolean"},
                    },
                    "required": [
                        "stage_order", "stage_name", "achievement_api_name",
                        "display_name", "percent", "is_cliff",
                    ],
                    "additionalProperties": False,
                },
            },
            "dropoff_findings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "finding_id": {"type": "string", "description": "예: F1, F2"},
                        "title": {"type": "string"},
                        "from_achievement": {"type": "string", "description": "직전 업적 api_name"},
                        "to_achievement": {"type": "string", "description": "이탈 발생 업적 api_name"},
                        "drop_percent_points": {"type": "number"},
                        "cause_category": {"type": "string", "enum": CAUSE_CATEGORIES},
                        "root_cause": {"type": "string", "description": "한국어 5문장 이내, 사실과 추론 구분"},
                        "confidence": {"type": "number", "description": "0~0.9"},
                        "evidence_review_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "evidence_quotes": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "review_id": {"type": "string"},
                                    "playtime_hours": {"type": "number"},
                                    "quote": {"type": "string", "description": "실제 리뷰 핵심 문장 원문 발췌"},
                                },
                                "required": ["review_id", "playtime_hours", "quote"],
                                "additionalProperties": False,
                            },
                        },
                    },
                    "required": [
                        "finding_id", "title", "from_achievement", "to_achievement",
                        "drop_percent_points", "cause_category", "root_cause",
                        "confidence", "evidence_review_ids", "evidence_quotes",
                    ],
                    "additionalProperties": False,
                },
            },
            "proposed_tickets": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "priority": {"type": "string", "enum": PRIORITIES},
                        "owner_team": {"type": "string", "enum": OWNER_TEAMS},
                        "related_finding_id": {"type": "string"},
                        "action_plan": {"type": "string"},
                        "acceptance_criteria": {"type": "string"},
                        "duplicate_of": {"type": "integer", "description": "중복 이슈 번호, 없으면 0"},
                    },
                    "required": [
                        "title", "priority", "owner_team", "related_finding_id",
                        "action_plan", "acceptance_criteria", "duplicate_of",
                    ],
                    "additionalProperties": False,
                },
            },
        },
        "required": [
            "appid", "game_name", "executive_summary",
            "progression_funnel", "dropoff_findings", "proposed_tickets",
        ],
        "additionalProperties": False,
    }


def tool_specs(version: str = "v2") -> list[dict[str, Any]]:
    d = DESCRIPTIONS[version]
    return [
        {
            "name": "search_steam_game",
            "description": d["search_steam_game"],
            "input_schema": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "이 호출이 필요한 이유 한 문장"},
                    "query": {"type": "string", "description": "검색할 게임 이름"},
                },
                "required": ["reason", "query"],
                "additionalProperties": False,
            },
        },
        {
            "name": "get_game_achievements",
            "description": d["get_game_achievements"],
            "input_schema": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "이 호출이 필요한 이유 한 문장"},
                    "appid": {"type": "integer", "description": "Steam AppID"},
                },
                "required": ["reason", "appid"],
                "additionalProperties": False,
            },
        },
        {
            "name": "fetch_steam_reviews",
            "description": d["fetch_steam_reviews"],
            "input_schema": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "이 호출이 필요한 이유 한 문장"},
                    "appid": {"type": "integer"},
                    "review_type": {"type": "string", "enum": ["negative", "positive", "all"]},
                    "language": {"type": "string", "enum": ["english", "koreana", "all"]},
                    "min_playtime_hours": {"type": "number"},
                    "max_playtime_hours": {"type": "number"},
                    "keyword": {"type": "string", "description": "필터 키워드(빈 문자열이면 전체)"},
                    "sort": {"type": "string", "enum": ["helpful", "recent"]},
                    "limit": {"type": "integer", "description": "최대 30"},
                },
                "required": [
                    "reason", "appid", "review_type", "language",
                    "min_playtime_hours", "max_playtime_hours", "keyword", "sort", "limit",
                ],
                "additionalProperties": False,
            },
        },
        {
            "name": "search_community_context",
            "description": d["search_community_context"],
            "input_schema": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "이 호출이 필요한 이유 한 문장"},
                    "appid": {"type": "integer"},
                    "game_name": {"type": "string"},
                    "query": {"type": "string", "description": "검색어 (예: boss progression order, patch fix)"},
                },
                "required": ["reason", "appid", "game_name", "query"],
                "additionalProperties": False,
            },
        },
        {
            "name": "search_existing_issues",
            "description": d["search_existing_issues"],
            "input_schema": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "이 호출이 필요한 이유 한 문장"},
                    "query": {"type": "string"},
                },
                "required": ["reason", "query"],
                "additionalProperties": False,
            },
        },
        {
            "name": "submit_diagnosis_report",
            "description": d["submit_diagnosis_report"],
            "input_schema": report_schema(),
        },
    ]


# ---------------------------------------------------------------------------
# 리포트 검증 & 마크업 혼입 검출
# ---------------------------------------------------------------------------
_MARKUP_LEAK = re.compile(
    r"</?(parameter|invoke|function_calls)\b|</(executive_summary|progression_funnel|"
    r"dropoff_findings|proposed_tickets|root_cause|action_plan)>"
)


def _strings(v: Any):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from _strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from _strings(x)


def markup_leak_fields(report: dict[str, Any]) -> list[str]:
    return [k for k, v in report.items() if any(_MARKUP_LEAK.search(s) for s in _strings(v))]


def validate_report(report: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    leaked = markup_leak_fields(report)
    if leaked:
        problems.append(f"{', '.join(leaked)} 필드에 도구 호출 태그가 섞였어요.")
    if not report.get("progression_funnel") or len(report["progression_funnel"]) < 2:
        problems.append("progression_funnel에 최소 2개 이상의 진행 단계가 필요해요.")
    findings = report.get("dropoff_findings") or []
    if not findings:
        problems.append("dropoff_findings가 최소 1개 이상 필요해요.")
    for f in findings:
        if f.get("cause_category") not in CAUSE_CATEGORIES:
            problems.append(f"{f.get('finding_id')}: cause_category가 허용 값이 아니에요.")
        c = f.get("confidence")
        if not isinstance(c, (int, float)) or not 0 <= c <= 1:
            problems.append(f"{f.get('finding_id')}: confidence는 0~1 숫자여야 해요.")
        if not f.get("evidence_review_ids"):
            problems.append(f"{f.get('finding_id')}: evidence_review_ids가 비어 있어요.")
    tickets = report.get("proposed_tickets") or []
    if not tickets:
        problems.append("proposed_tickets가 최소 1개 이상 필요해요.")
    for t in tickets:
        if t.get("priority") not in PRIORITIES:
            problems.append(f"티켓 '{t.get('title')}': priority가 허용 값이 아니에요.")
        if t.get("owner_team") not in OWNER_TEAMS:
            problems.append(f"티켓 '{t.get('title')}': owner_team이 허용 값이 아니에요.")
    return problems


# ---------------------------------------------------------------------------
# 도구 실행기: 예외를 던지지 않고 (dict, is_error) 반환
# ---------------------------------------------------------------------------
def _context_call_count(run_id: str) -> int:
    return sum(
        1 for s in db.list_steps(run_id)
        if s["tool_name"] == "search_community_context" and not s["error"]
    )


def execute(run_id: str, name: str, args: dict[str, Any], use_snapshot: bool = False) -> tuple[dict[str, Any], bool]:
    clean = {k: v for k, v in args.items() if k != "reason"}
    try:
        if name == "search_steam_game":
            games = steam_client.search_games(**clean)
            return {"games": games}, False

        if name == "get_game_achievements":
            bundle = steam_client.get_game_achievements(int(clean["appid"]), use_snapshot=use_snapshot)
            db.update_run(run_id, appid=bundle["appid"], game_name=bundle["name"])
            db.add_facts(
                run_id,
                "achievement",
                [(a["api_name"], a) for a in bundle.get("achievements", [])],
            )
            if bundle["total_achievements"] == 0:
                return {
                    "error": f"'{bundle['name']}'(AppID {bundle['appid']})은 Steam 업적이 0개예요. "
                             "업적 기반 이탈 퍼널 분석을 수행할 수 없어요."
                }, True
            out = dict(bundle)
            if len(out["achievements"]) > 60:
                out["achievements"] = out["achievements"][:60]
                out["truncated_note"] = f"전체 {bundle['total_achievements']}개 중 달성률 상위 60개만 반환함"
            return out, False

        if name == "fetch_steam_reviews":
            res = steam_client.fetch_steam_reviews(
                appid=int(clean["appid"]),
                review_type=str(clean.get("review_type", "negative")),
                language=str(clean.get("language", "english")),
                min_playtime_hours=float(clean.get("min_playtime_hours", 0)),
                max_playtime_hours=float(clean.get("max_playtime_hours", 10000)),
                keyword=str(clean.get("keyword", "")),
                sort=str(clean.get("sort", "helpful")),
                limit=int(clean.get("limit", 20)),
                use_snapshot=use_snapshot,
            )
            db.add_facts(
                run_id,
                "review",
                [(r["recommendation_id"], r) for r in res.get("reviews", [])],
            )
            if res["fetched_count"] == 0:
                res["hint"] = (
                    "조건에 맞는 리뷰가 0건이에요. keyword를 비우거나 더 일반적인 단어로 바꾸고, "
                    "language='all' 또는 플레이타임 범위를 넓혀 재조회하세요."
                )
            return res, False

        if name == "search_community_context":
            if _context_call_count(run_id) >= MAX_CONTEXT_CALLS_PER_RUN:
                return {
                    "error": f"커뮤니티 검색은 실행당 최대 {MAX_CONTEXT_CALLS_PER_RUN}회까지만 허용돼요. "
                             "이미 수집한 업적과 리뷰로 분석을 마무리하세요."
                }, True
            res = steam_client.search_community_context(
                appid=int(clean["appid"]),
                game_name=str(clean.get("game_name", "")),
                query=str(clean.get("query", "")),
                use_snapshot=use_snapshot,
            )
            return res, False

        if name == "search_existing_issues":
            try:
                issues = github_client.search_issues(str(clean["query"]))
                return {"issues": issues}, False
            except github_client.GitHubUnavailable as e:
                return {
                    "error": f"GitHub 이슈 검색 불가({e}). 중복 확인 없이 진행하고 duplicate_of=0으로 적으세요."
                }, True

        return {"error": f"알 수 없는 도구예요: {name}"}, True

    except steam_client.SteamAPIError as e:
        return {"error": str(e)}, True
    except (TypeError, ValueError, KeyError) as e:
        return {"error": f"도구 인자가 잘못됐어요: {e}"}, True
