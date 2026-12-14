"""Steam 공개 API 라이브 연동 스모크 테스트 (API 키 없이 기본 동작 검증)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dropoff_agent import steam_client  # noqa: E402


def main() -> None:
    print("1) search_games('Hollow Knight')...")
    games = steam_client.search_games("Hollow Knight", limit=3)
    assert any(g["appid"] == 367520 for g in games), f"Hollow Knight not found: {games}"
    print("   OK:", games[0])

    print("2) get_game_achievements(367520)...")
    ach = steam_client.get_game_achievements(367520)
    assert ach["total_achievements"] >= 50, f"Too few achievements: {ach}"
    print(f"   OK: {ach['name']} | source={ach['schema_source']} | count={ach['total_achievements']}")
    print("   Top 3:", ach["achievements"][:3])

    print("3) fetch_steam_reviews(367520, negative, 0~5h, keyword='map')...")
    rev = steam_client.fetch_steam_reviews(
        367520, review_type="negative", language="english",
        min_playtime_hours=0, max_playtime_hours=10, keyword="map", limit=5,
    )
    assert rev["fetched_count"] >= 1, f"No reviews returned: {rev}"
    print(f"   OK: fetched={rev['fetched_count']} | sample_id={rev['reviews'][0]['recommendation_id']} ({rev['reviews'][0]['playtime_hours']}h)")

    print("4) search_community_context(367520, 'Hollow Knight', 'boss progression')...")
    ctx = steam_client.search_community_context(367520, "Hollow Knight", "boss progression")
    assert len(ctx["results"]) >= 1, f"No community context: {ctx}"
    print(f"   OK: {len(ctx['results'])} results | first={ctx['results'][0]['source']}: {ctx['results'][0]['title']}")

    print("5) Edge case: get_game_achievements(570 Dota 2 -> 0 achievements)...")
    dota = steam_client.get_game_achievements(570)
    print(f"   OK: {dota['name']} | total_achievements={dota['total_achievements']}")
    assert dota["total_achievements"] == 0, f"Expected 0 achievements for Dota 2, got {dota['total_achievements']}"

    print("ALL STEAM LIVE TESTS PASSED!")


if __name__ == "__main__":
    main()
