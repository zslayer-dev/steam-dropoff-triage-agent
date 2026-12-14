"""핵심 로직 오프라인 단위 테스트: 환각 검증기, 리포트 검증, 체크포인트 재개, MCP 프로토콜."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def run_tests() -> None:
    import dropoff_agent.config as cfg_mod
    import dropoff_agent.db as db
    from dropoff_agent import agent, report_format, tools
    import mcp_server

    with tempfile.TemporaryDirectory() as tmp:
        db.DB_PATH = Path(tmp) / "test.sqlite3"
        cfg_mod.DB_PATH = db.DB_PATH
        db.init_db()

        # 1. 수집 근거 기반 결정적 환각 검증기 테스트
        run_id = db.create_run(367520, "Hollow Knight", "", "test", agent.config_json(cfg_mod.AppConfig()))
        db.add_facts(run_id, "achievement", [
            ("CHARMED", {"api_name": "CHARMED", "display_name": "Charmed", "percent": 65.4}),
            ("FALSE_KNIGHT", {"api_name": "FALSE_KNIGHT", "display_name": "Falsehood", "percent": 52.1}),
        ])
        db.add_facts(run_id, "review", [
            ("1001", {"recommendation_id": "1001", "playtime_hours": 2.5, "votes_up": 10, "timestamp": "2026-01-01", "text": "Too hard boss"}),
            ("1002", {"recommendation_id": "1002", "playtime_hours": 1.8, "votes_up": 5, "timestamp": "2026-01-02", "text": "Map is confusing"}),
        ])

        good_report = {
            "appid": 367520,
            "game_name": "Hollow Knight",
            "executive_summary": "초반 보스 구간에서 급락이 관찰됩니다.",
            "progression_funnel": [
                {"stage_order": 1, "stage_name": "초반 탐험", "achievement_api_name": "CHARMED", "display_name": "Charmed", "percent": 65.4, "is_cliff": False},
                {"stage_order": 2, "stage_name": "첫 보스", "achievement_api_name": "FALSE_KNIGHT", "display_name": "Falsehood", "percent": 52.1, "is_cliff": True},
            ],
            "dropoff_findings": [
                {
                    "finding_id": "F1",
                    "title": "첫 보스 구간 이탈",
                    "from_achievement": "CHARMED",
                    "to_achievement": "FALSE_KNIGHT",
                    "drop_percent_points": 13.3,
                    "cause_category": "DIFFICULTY_SPIKE",
                    "root_cause": "초반 보스 난이도와 길찾기 장벽이 겹쳐 이탈합니다.",
                    "confidence": 0.85,
                    "evidence_review_ids": ["1001", "1002"],
                    "evidence_quotes": [
                        {"review_id": "1001", "playtime_hours": 2.5, "quote": "Too hard boss"},
                        {"review_id": "1002", "playtime_hours": 1.8, "quote": "Map is confusing"},
                    ],
                }
            ],
            "proposed_tickets": [
                {
                    "title": "초반 보스 전 힌트 및 체크포인트 보강",
                    "priority": "P1",
                    "owner_team": "Level",
                    "related_finding_id": "F1",
                    "action_plan": "보스 방 직전 벤치 안내 표식을 추가한다.",
                    "acceptance_criteria": "초반 2시간 내 첫 보스 클리어율 5%p 개선",
                    "duplicate_of": 0,
                }
            ],
        }

        assert tools.validate_report(good_report) == []
        assert agent.fact_problems(run_id, good_report) == []

        # 2. 환각 수치 & 가짜 리뷰 ID 검출 테스트
        bad_report = json.loads(json.dumps(good_report))
        bad_report["progression_funnel"][1]["percent"] = 40.0  # 실제 52.1%와 불일치
        bad_report["dropoff_findings"][0]["evidence_review_ids"].append("9999999")  # 가짜 ID
        probs = agent.fact_problems(run_id, bad_report)
        assert len(probs) == 2, f"Expected 2 hallucination catches, got: {probs}"

        # 3. 권한 최소화 확인: create_backlog_issues는 에이전트 도구 목록에 없어야 함
        names = {s["name"] for s in tools.tool_specs("v2")}
        assert "create_backlog_issues" not in names
        assert "submit_diagnosis_report" in names

        # 4. 마크다운/CSV 출력 확인
        run_row = db.get_run(run_id)
        md = report_format.report_to_markdown(good_report, run_row, [0])
        csv_text = report_format.tickets_to_csv(good_report, [0])
        assert "Hollow Knight" in md and "FALSE_KNIGHT" in md
        assert "P1" in csv_text and "DIFFICULTY_SPIKE" in csv_text

        # 5. MCP 프로토콜 initialize & tools/list 확인
        init_resp = mcp_server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert init_resp["result"]["serverInfo"]["name"] == "steam-dropoff-triage-mcp"
        list_resp = mcp_server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        mcp_names = {t["name"] for t in list_resp["result"]["tools"]}
        assert mcp_names == {"search_steam_game", "get_game_achievements", "fetch_steam_reviews", "search_community_context"}

    print("ALL CORE TESTS PASSED!")


if __name__ == "__main__":
    run_tests()
