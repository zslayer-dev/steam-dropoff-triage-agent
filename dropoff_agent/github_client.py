"""GitHub 이슈 검색(에이전트 읽기 전용)과 등록(승인 후 시스템 전용).

권한 최소화:
- search_issues: 에이전트가 중복 백로그 확인 시 호출 (읽기 전용)
- create_issue: 에이전트에게 노출하지 않고, 승인 UI에서 사람이 선택한 티켓만 시스템이 호출
"""
from __future__ import annotations

import time
from typing import Any

import requests

from .config import env_str

API_BASE = "https://api.github.com"
RETRYABLE = {429, 500, 502, 503, 504}


class GitHubUnavailable(Exception):
    """GitHub 설정 없음 또는 호출 실패."""


def _headers(require_token: bool = False) -> dict[str, str]:
    token = env_str("GITHUB_TOKEN")
    if require_token and not token:
        raise GitHubUnavailable("GITHUB_TOKEN이 설정되지 않았어요.")
    h = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "SteamDropoffTriageAgent/1.0",
    }
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _repo() -> str:
    repo = env_str("GITHUB_REPO")
    if not repo or "/" not in repo:
        raise GitHubUnavailable("GITHUB_REPO(owner/repo)가 설정되지 않았어요.")
    return repo


def _request(method: str, url: str, **kw: Any) -> dict[str, Any]:
    last: Exception | None = None
    for attempt in range(3):
        try:
            resp = requests.request(method, url, timeout=15, **kw)
            if resp.status_code in RETRYABLE and attempt < 2:
                time.sleep(1.5 * (2 ** attempt))
                continue
            if resp.status_code >= 400:
                raise GitHubUnavailable(f"GitHub HTTP {resp.status_code}: {resp.text[:200]}")
            return resp.json()
        except requests.RequestException as e:
            last = e
            if attempt < 2:
                time.sleep(1.5 * (2 ** attempt))
                continue
            raise GitHubUnavailable(f"GitHub 네트워크 오류: {e}") from e
    raise GitHubUnavailable(f"GitHub 요청 실패: {last}")


def search_issues(query: str, limit: int = 8) -> list[dict[str, Any]]:
    repo = _repo()
    q = f"repo:{repo} is:issue {query.strip()}"
    data = _request(
        "GET",
        f"{API_BASE}/search/issues",
        headers=_headers(require_token=False),
        params={"q": q, "per_page": min(limit, 15)},
    )
    return [
        {
            "number": int(it["number"]),
            "title": it.get("title", ""),
            "url": it.get("html_url", ""),
            "state": it.get("state", "open"),
        }
        for it in (data.get("items") or [])
    ]


def create_issue(title: str, body: str, labels: list[str] | None = None) -> str:
    repo = _repo()
    payload: dict[str, Any] = {"title": title, "body": body}
    if labels:
        payload["labels"] = labels
    data = _request(
        "POST",
        f"{API_BASE}/repos/{repo}/issues",
        headers=_headers(require_token=True),
        json=payload,
    )
    return str(data["html_url"])
