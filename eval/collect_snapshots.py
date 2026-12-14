"""실제 Steam API 데이터를 수집해 eval/snapshots/<appid>.json으로 저장 (PRD 9.1).

세팅별 실험(E1~E4)을 동일한 실제 Steam 데이터로 공정하게 비교하기 위해 스냅샷을 저장한다.
실행:
  python -m eval.collect_snapshots
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from dropoff_agent import steam_client  # noqa: E402
from dropoff_agent.config import ROOT, SNAPSHOTS_DIR  # noqa: E402


def collect_one(appid: int, name: str) -> dict:
    bundle = steam_client.get_game_achievements(appid, use_snapshot=False)
    neg_helpful = steam_client.fetch_steam_reviews(
        appid, review_type="negative", language="english", sort="helpful", limit=30, use_snapshot=False
    )
    neg_recent = steam_client.fetch_steam_reviews(
        appid, review_type="negative", language="english", sort="recent", limit=30, use_snapshot=False
    )
    neg_early = steam_client.fetch_steam_reviews(
        appid, review_type="negative", language="english",
        min_playtime_hours=0, max_playtime_hours=3.0, sort="helpful", limit=30, use_snapshot=False,
    )
    neg_mid = steam_client.fetch_steam_reviews(
        appid, review_type="negative", language="english",
        min_playtime_hours=3.0, max_playtime_hours=20.0, sort="helpful", limit=30, use_snapshot=False,
    )

    seen: set[str] = set()
    pool = []
    for batch in (neg_helpful, neg_recent, neg_early, neg_mid):
        for r in batch.get("reviews", []):
            rid = r["recommendation_id"]
            if rid not in seen:
                seen.add(rid)
                pool.append(r)

    ctx = steam_client.search_community_context(
        appid, bundle["name"], "boss progression walkthrough patch update", use_snapshot=False
    )
    return {
        "appid": appid,
        "name": bundle["name"],
        "achievements_bundle": bundle,
        "review_summary": neg_helpful.get("summary", {}),
        "reviews_pool": pool,
        "community_context": ctx.get("results", []),
    }


def main() -> None:
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    scenarios = json.loads((ROOT / "eval" / "scenarios.json").read_text(encoding="utf-8"))
    for sc in scenarios:
        appid = sc["appid"]
        print(f"[{sc['id']}] Collecting {sc['name']} ({appid})...", flush=True)
        try:
            snap = collect_one(appid, sc["name"])
            out = SNAPSHOTS_DIR / f"{appid}.json"
            out.write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
            print(
                f"  -> OK: achievements={snap['achievements_bundle']['total_achievements']} "
                f"({snap['achievements_bundle']['schema_source']}), "
                f"reviews={len(snap['reviews_pool'])}, ctx={len(snap['community_context'])}",
                flush=True,
            )
        except Exception as e:
            print(f"  -> FAILED: {e}", flush=True)
        time.sleep(0.8)


if __name__ == "__main__":
    main()
