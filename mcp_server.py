"""Steam Drop-off Triage MCP Server (JSON-RPC 2.0 over stdio, PRD 12).

표준 MCP 프로토콜로 Steam 조회 도구 4개를 외부 에이전트(Claude Code, Antigravity 등)에 노출한다.
읽기 전용 도구만 노출하며, 이슈 생성 같은 쓰기 작업은 포함하지 않는다.

실행:
  python mcp_server.py
"""
from __future__ import annotations

import json
import sys
from typing import Any

from dotenv import load_dotenv

load_dotenv()

from dropoff_agent import steam_client  # noqa: E402

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "steam-dropoff-triage-mcp", "version": "1.0.0"}

MCP_TOOLS = [
    {
        "name": "search_steam_game",
        "description": "게임 이름으로 Steam Store를 검색해 AppID, 게임명, 가격 목록을 반환한다 (읽기 전용).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "검색할 게임 이름"},
                "limit": {"type": "integer", "description": "최대 결과 수 (기본 8)"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_game_achievements",
        "description": "Steam AppID의 메타 정보, 전 세계 업적 달성률(%), 업적 이름·설명을 가져온다 (읽기 전용).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "appid": {"type": "integer", "description": "Steam AppID"},
            },
            "required": ["appid"],
        },
    },
    {
        "name": "fetch_steam_reviews",
        "description": "Steam AppID의 실제 유저 리뷰를 조건별(부정/긍정, 플레이타임, 키워드, 정렬)로 조회한다 (읽기 전용).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "appid": {"type": "integer"},
                "review_type": {"type": "string", "enum": ["negative", "positive", "all"], "default": "negative"},
                "language": {"type": "string", "enum": ["english", "koreana", "all"], "default": "english"},
                "min_playtime_hours": {"type": "number", "default": 0},
                "max_playtime_hours": {"type": "number", "default": 10000},
                "keyword": {"type": "string", "default": ""},
                "sort": {"type": "string", "enum": ["helpful", "recent"], "default": "helpful"},
                "limit": {"type": "integer", "default": 20},
            },
            "required": ["appid"],
        },
    },
    {
        "name": "search_community_context",
        "description": "Steam 공식 패치노트/뉴스와 Wikipedia에서 게임의 진행 순서나 알려진 패치·이슈를 검색한다 (읽기 전용).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "appid": {"type": "integer"},
                "game_name": {"type": "string"},
                "query": {"type": "string"},
            },
            "required": ["appid", "game_name", "query"],
        },
    },
]


def _call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    try:
        if name == "search_steam_game":
            data = {"games": steam_client.search_games(args["query"], int(args.get("limit", 8)))}
        elif name == "get_game_achievements":
            data = steam_client.get_game_achievements(int(args["appid"]))
        elif name == "fetch_steam_reviews":
            data = steam_client.fetch_steam_reviews(
                appid=int(args["appid"]),
                review_type=str(args.get("review_type", "negative")),
                language=str(args.get("language", "english")),
                min_playtime_hours=float(args.get("min_playtime_hours", 0)),
                max_playtime_hours=float(args.get("max_playtime_hours", 10000)),
                keyword=str(args.get("keyword", "")),
                sort=str(args.get("sort", "helpful")),
                limit=int(args.get("limit", 20)),
            )
        elif name == "search_community_context":
            data = steam_client.search_community_context(
                appid=int(args["appid"]),
                game_name=str(args["game_name"]),
                query=str(args["query"]),
            )
        else:
            return {"isError": True, "content": [{"type": "text", "text": f"Unknown tool: {name}"}]}
        return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}]}
    except Exception as e:
        return {"isError": True, "content": [{"type": "text", "text": f"Error: {e}"}]}


def handle_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "notifications/initialized":
        return None
    if method == "initialize":
        result = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": MCP_TOOLS}
    elif method == "tools/call":
        result = _call_tool(str(params.get("name", "")), params.get("arguments") or {})
    else:
        if req_id is None:
            return None
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    if req_id is None:
        return None
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def main() -> None:
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
