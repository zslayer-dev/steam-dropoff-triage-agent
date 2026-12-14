"""Steam 공개 API & 커뮤니티 컨텍스트 클라이언트 (PRD 4).

사용 엔드포인트:
- Store 검색: store.steampowered.com/api/storesearch (키 불필요)
- 게임 메타: store.steampowered.com/api/appdetails (키 불필요)
- 글로벌 업적 달성률: api.steampowered.com/ISteamUserStats/GetGlobalAchievementPercentagesForApp/v2 (키 불필요)
- 업적 이름/설명 스키마: api.steampowered.com/ISteamUserStats/GetSchemaForGame/v2 (STEAM_API_KEY 선택)
  └─ 키가 없거나 실패하면 steamcommunity.com/stats/<appid>/achievements 공개 통계 페이지로 자동 폴백
- 실제 유저 리뷰: store.steampowered.com/appreviews/<appid> (키 불필요)
- 패치/커뮤니티 맥락: api.steampowered.com/ISteamNews/GetNewsForApp/v2 + Wikipedia Search API (키 불필요)
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import time
from pathlib import Path
from typing import Any

import requests

from .config import SNAPSHOTS_DIR, env_str

UA = "SteamDropoffTriageAgent/1.0 (Educational Agentic Workflow)"
TIMEOUT = 15
RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class SteamAPIError(Exception):
    """Steam 외부 호출 오류 (도구 계층에서 오류 결과로 변환)."""


def _get(url: str, params: dict[str, Any] | None = None, as_json: bool = True) -> Any:
    """지수 백오프로 최대 2회 재시도 (PRD 4.3)."""
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            resp = requests.get(url, params=params, headers={"User-Agent": UA}, timeout=TIMEOUT)
            if resp.status_code in RETRYABLE_STATUS and attempt < 2:
                time.sleep(1.5 * (2 ** attempt))
                continue
            if resp.status_code >= 400:
                raise SteamAPIError(f"HTTP {resp.status_code} ({url})")
            return resp.json() if as_json else resp.text
        except requests.RequestException as e:
            last_err = e
            if attempt < 2:
                time.sleep(1.5 * (2 ** attempt))
                continue
            raise SteamAPIError(f"네트워크 오류: {e}") from e
        except ValueError as e:
            raise SteamAPIError(f"JSON 파싱 실패: {e}") from e
    raise SteamAPIError(f"요청 실패: {last_err}")


# ---------------------------------------------------------------------------
# 스냅샷 지원 (평가 재현성, PRD 9.1)
# ---------------------------------------------------------------------------
def _snapshot_path(appid: int) -> Path:
    return SNAPSHOTS_DIR / f"{appid}.json"


def load_snapshot(appid: int) -> dict[str, Any] | None:
    p = _snapshot_path(appid)
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 1. 게임 검색
# ---------------------------------------------------------------------------
def search_games(query: str, limit: int = 8) -> list[dict[str, Any]]:
    q = query.strip()
    if not q:
        raise SteamAPIError("검색어가 비어 있어요.")
    data = _get(
        "https://store.steampowered.com/api/storesearch/",
        params={"term": q, "l": "english", "cc": "US"},
    )
    items = (data or {}).get("items", [])[: max(1, min(limit, 15))]
    out = []
    for it in items:
        price_obj = it.get("price") or {}
        final_cents = price_obj.get("final")
        price_str = f"${final_cents / 100:.2f}" if isinstance(final_cents, (int, float)) else "Free / N/A"
        out.append({
            "appid": int(it["id"]),
            "name": it.get("name", ""),
            "price": price_str,
        })
    return out


# ---------------------------------------------------------------------------
# 2. 게임 메타 + 글로벌 업적 + 스키마(폴백 포함)
# ---------------------------------------------------------------------------
def get_app_details(appid: int) -> dict[str, Any]:
    data = _get(
        "https://store.steampowered.com/api/appdetails",
        params={"appids": str(appid), "l": "english"},
    )
    entry = (data or {}).get(str(appid), {})
    if not entry.get("success"):
        raise SteamAPIError(f"AppID {appid} 게임 정보를 찾을 수 없어요.")
    d = entry.get("data", {})
    return {
        "appid": appid,
        "name": d.get("name", f"App {appid}"),
        "genres": [g.get("description", "") for g in d.get("genres", []) if g.get("description")],
        "release_date": (d.get("release_date") or {}).get("date", ""),
        "short_description": (d.get("short_description") or "")[:400],
        "header_image": d.get("header_image", ""),
    }


def _fetch_global_percentages(appid: int) -> list[dict[str, Any]]:
    try:
        data = _get(
            "https://api.steampowered.com/ISteamUserStats/GetGlobalAchievementPercentagesForApp/v2/",
            params={"gameid": str(appid)},
        )
    except SteamAPIError:
        return []
    raw = ((data or {}).get("achievementpercentages") or {}).get("achievements") or []
    rows = []
    for item in raw:
        try:
            pct = round(float(item.get("percent", 0.0)), 2)
        except (TypeError, ValueError):
            pct = 0.0
        rows.append({"api_name": str(item.get("name", "")), "percent": pct})
    rows.sort(key=lambda x: x["percent"], reverse=True)
    return rows


def _fetch_schema_api(appid: int) -> dict[str, dict[str, Any]] | None:
    key = env_str("STEAM_API_KEY")
    if not key:
        return None
    try:
        data = _get(
            "https://api.steampowered.com/ISteamUserStats/GetSchemaForGame/v2/",
            params={"key": key, "appid": str(appid), "l": "english"},
        )
    except SteamAPIError:
        return None
    achs = (((data or {}).get("game") or {}).get("availableGameStats") or {}).get("achievements") or []
    if not achs:
        return None
    return {
        str(a.get("name", "")): {
            "display_name": a.get("displayName", a.get("name", "")),
            "description": a.get("description", ""),
            "hidden": bool(a.get("hidden", 0)),
        }
        for a in achs
    }


_ROW_RE = re.compile(
    r'<div class="achieveRow[^"]*">(.*?)<div style="clear: both;"></div>\s*</div>',
    re.S,
)
_PCT_RE = re.compile(r'<div class="achievePercent">\s*([0-9.]+)%\s*</div>', re.S)
_H3_RE = re.compile(r"<h3[^>]*>(.*?)</h3>", re.S)
_H5_RE = re.compile(r"<h5[^>]*>(.*?)</h5>", re.S)
_TAG_RE = re.compile(r"<[^>]+>")


def _clean_html(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub("", s))).strip()


def _extract_ssr_achievements(page: str) -> dict[str, dict[str, Any]]:
    """steamcommunity.com/stats/<appid>/achievements SSR HTML에 내장된 업적 JSON 추출."""
    marker = r'\"achievements\":['
    idx = page.find(marker)
    escaped = True
    if idx == -1:
        marker = '"achievements":['
        idx = page.find(marker)
        escaped = False
    if idx == -1:
        return {}

    start = idx + len(marker) - 1  # '[' 위치
    depth = 0
    in_str = False
    end = -1
    i = start
    n = len(page)
    while i < n:
        ch = page[i]
        if escaped:
            if ch == "\\" and i + 1 < n and page[i + 1] == '"':
                # 이스케이프된 따옴표 \" 는 JSON 문자열 경계 (단 \\\" 는 문자열 내 따옴표)
                bs = 0
                j = i - 1
                while j >= start and page[j] == "\\":
                    bs += 1
                    j -= 1
                if bs % 2 == 0:
                    in_str = not in_str
                i += 2
                continue
        else:
            if ch == '"':
                bs = 0
                j = i - 1
                while j >= start and page[j] == "\\":
                    bs += 1
                    j -= 1
                if bs % 2 == 0:
                    in_str = not in_str
                i += 1
                continue
        if not in_str:
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        i += 1

    if end == -1:
        return {}
    raw_slice = page[start:end]
    try:
        json_text = json.loads(f'"{raw_slice}"') if escaped else raw_slice
        arr = json.loads(json_text)
    except ValueError:
        return {}

    out: dict[str, dict[str, Any]] = {}
    for item in arr:
        if not isinstance(item, dict) or not item.get("api_name"):
            continue
        api_name = str(item["api_name"])
        out[api_name] = {
            "display_name": str(item.get("name") or api_name),
            "description": str(item.get("description") or ""),
            "hidden": bool(item.get("hidden", False)),
        }
    return out


def _fetch_community_schema(appid: int) -> dict[str, dict[str, Any]]:
    """STEAM_API_KEY 없을 때의 대체 경로: Steam 커뮤니티 공개 업적 페이지 SSR 스키마 파싱."""
    try:
        page = _get(
            f"https://steamcommunity.com/stats/{appid}/achievements",
            params={"l": "english"},
            as_json=False,
        )
    except SteamAPIError:
        return {}
    return _extract_ssr_achievements(page)


def get_game_achievements(appid: int, use_snapshot: bool = False) -> dict[str, Any]:
    if use_snapshot:
        snap = load_snapshot(appid)
        if snap and "achievements_bundle" in snap:
            return snap["achievements_bundle"]

    meta = get_app_details(appid)
    schema = _fetch_schema_api(appid)
    percentages = _fetch_global_percentages(appid)

    achievements: list[dict[str, Any]] = []
    schema_source = "steam_api"

    if not schema and percentages:
        schema = _fetch_community_schema(appid)
        schema_source = "community_fallback" if schema else "api_name_only"

    if percentages:
        schema = schema or {}
        for row in percentages:
            info = schema.get(row["api_name"], {})
            achievements.append({
                "api_name": row["api_name"],
                "display_name": info.get("display_name") or row["api_name"],
                "description": info.get("description", ""),
                "percent": row["percent"],
                "hidden": bool(info.get("hidden", False)),
            })
    else:
        schema_source = "none"

    return {
        "appid": appid,
        "name": meta["name"],
        "genres": meta["genres"],
        "release_date": meta["release_date"],
        "short_description": meta["short_description"],
        "header_image": meta["header_image"],
        "schema_source": schema_source,
        "total_achievements": len(achievements),
        "achievements": achievements,
    }


# ---------------------------------------------------------------------------
# 3. Steam 유저 리뷰 조회 (조건별 필터링)
# ---------------------------------------------------------------------------
def _filter_reviews(
    raw_reviews: list[dict[str, Any]],
    review_type: str,
    language: str,
    min_playtime_hours: float,
    max_playtime_hours: float,
    keyword: str,
    limit: int,
) -> list[dict[str, Any]]:
    kw_tokens = [t.lower() for t in re.split(r"\s+", keyword.strip()) if t]
    matched: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for r in raw_reviews:
        rid = str(r.get("recommendation_id", ""))
        if not rid or rid in seen_ids:
            continue
        voted_up = bool(r.get("voted_up", False))
        if review_type == "negative" and voted_up:
            continue
        if review_type == "positive" and not voted_up:
            continue
        lang = str(r.get("language", ""))
        if language != "all" and lang and lang != language:
            continue
        hrs = float(r.get("playtime_hours", 0.0))
        if hrs < min_playtime_hours or hrs > max_playtime_hours:
            continue
        text = str(r.get("text", ""))
        if kw_tokens:
            low = text.lower()
            if not all(tok in low for tok in kw_tokens):
                continue
        seen_ids.add(rid)
        matched.append(r)
        if len(matched) >= limit:
            break
    return matched


def fetch_steam_reviews(
    appid: int,
    review_type: str = "negative",
    language: str = "english",
    min_playtime_hours: float = 0.0,
    max_playtime_hours: float = 10000.0,
    keyword: str = "",
    sort: str = "helpful",
    limit: int = 20,
    use_snapshot: bool = False,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), 30))

    if use_snapshot:
        snap = load_snapshot(appid)
        if snap and "reviews_pool" in snap:
            pool = snap["reviews_pool"]
            summary = snap.get("review_summary", {})
            filtered = _filter_reviews(
                pool, review_type, language, min_playtime_hours, max_playtime_hours, keyword, limit
            )
            return {
                "summary": summary,
                "fetched_count": len(filtered),
                "reviews": filtered,
            }

    steam_filter = "recent" if sort == "recent" else "all"
    steam_lang = "all" if language == "all" else language
    rt_code = {"all": 0, "positive": 1, "negative": 2}.get(review_type, 2)
    cursor = "*"
    raw_pool: list[dict[str, Any]] = []
    summary: dict[str, Any] = {}
    max_pages = 3 if (keyword.strip() or min_playtime_hours > 0 or max_playtime_hours < 9000) else 1
    api_key = env_str("STEAM_API_KEY")

    for _ in range(max_pages):
        params: dict[str, Any] = {
            "appid": int(appid),
            "filter": steam_filter,
            "language": steam_lang,
            "review_type": rt_code,
            "purchase_type": "all",
            "num_per_page": 100,
            "cursor": cursor,
        }
        if steam_filter == "all":
            params["day_range"] = 365
        if api_key:
            params["key"] = api_key
        raw_resp = _get("https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/", params=params)
        data = (raw_resp or {}).get("response") or {}
        if not summary:
            qs = (data or {}).get("query_summary") or {}
            summary = {
                "review_score_desc": qs.get("review_score_desc", ""),
                "total_positive": qs.get("total_positive", 0),
                "total_negative": qs.get("total_negative", 0),
                "total_reviews": qs.get("total_reviews", 0),
            }
        batch = (data or {}).get("reviews") or []
        if not batch:
            break
        for r in batch:
            author = r.get("author") or {}
            mins = author.get("playtime_at_review") or author.get("playtime_forever") or 0
            ts = r.get("timestamp_created") or 0
            date_str = dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).strftime("%Y-%m-%d") if ts else ""
            raw_pool.append({
                "recommendation_id": str(r.get("recommendationid", "")),
                "voted_up": bool(r.get("voted_up", False)),
                "playtime_hours": round(float(mins) / 60.0, 1),
                "votes_up": int(r.get("votes_up") or 0),
                "timestamp": date_str,
                "language": r.get("language", ""),
                "text": re.sub(r"\s+", " ", str(r.get("review", ""))).strip()[:700],
            })
        matched_now = _filter_reviews(
            raw_pool, review_type, language, min_playtime_hours, max_playtime_hours, keyword, limit
        )
        if len(matched_now) >= limit:
            return {"summary": summary, "fetched_count": len(matched_now), "reviews": matched_now}
        new_cursor = (data or {}).get("cursor")
        if not new_cursor or new_cursor == cursor:
            break
        cursor = new_cursor

    filtered = _filter_reviews(
        raw_pool, review_type, language, min_playtime_hours, max_playtime_hours, keyword, limit
    )
    return {"summary": summary, "fetched_count": len(filtered), "reviews": filtered}


# ---------------------------------------------------------------------------
# 4. 커뮤니티·패치 맥락 검색 (Steam 공식 뉴스/패치노트 + Wikipedia API)
# ---------------------------------------------------------------------------
def search_community_context(appid: int, game_name: str, query: str, use_snapshot: bool = False) -> dict[str, Any]:
    if use_snapshot:
        snap = load_snapshot(appid)
        if snap and "community_context" in snap:
            items = snap["community_context"]
            tokens = [t.lower() for t in re.split(r"\s+", query.strip()) if len(t) >= 2]
            scored = []
            for it in items:
                blob = f"{it.get('title', '')} {it.get('snippet', '')}".lower()
                score = sum(1 for tok in tokens if tok in blob)
                scored.append((score, it))
            scored.sort(key=lambda x: x[0], reverse=True)
            return {"results": [it for _, it in scored[:5]]}

    results: list[dict[str, Any]] = []
    tokens = [t.lower() for t in re.split(r"\s+", query.strip()) if len(t) >= 2]

    # 1) Steam 공식 패치노트/뉴스 (키 불필요)
    try:
        news_data = _get(
            "https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/",
            params={"appid": str(appid), "count": 15, "maxlength": 400, "format": "json"},
        )
        items = ((news_data or {}).get("appnews") or {}).get("newsitems") or []
        scored = []
        for it in items:
            title = str(it.get("title", ""))
            contents = _clean_html(str(it.get("contents", "")))[:350]
            blob = f"{title} {contents}".lower()
            score = sum(1 for tok in tokens if tok in blob)
            scored.append((score, {
                "source": "steam_news",
                "title": title,
                "url": str(it.get("url", "")),
                "snippet": contents,
            }))
        scored.sort(key=lambda x: x[0], reverse=True)
        for _, item in scored[:3]:
            results.append(item)
    except SteamAPIError:
        pass

    # 2) Wikipedia 검색 (보스/챕터/스토리 진행 맥락, 키 불필요)
    try:
        search_q = f"{game_name} {query}".strip()
        wiki_data = _get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": search_q,
                "format": "json",
                "srlimit": 3,
            },
        )
        for it in ((wiki_data or {}).get("query") or {}).get("search") or []:
            title = str(it.get("title", ""))
            results.append({
                "source": "wikipedia",
                "title": title,
                "url": f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}",
                "snippet": _clean_html(str(it.get("snippet", ""))),
            })
    except SteamAPIError:
        pass

    return {"results": results[:6]}
