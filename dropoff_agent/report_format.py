"""승인된 진단 리포트 & 티켓을 GitHub 이슈 / 마크다운 / CSV로 변환."""
from __future__ import annotations

import csv
import io
from typing import Any


def ticket_issue_title(report: dict[str, Any], ticket: dict[str, Any]) -> str:
    return f"[{ticket['priority']}][{ticket['owner_team']}] {report['game_name']}: {ticket['title']}"


def ticket_issue_labels(report: dict[str, Any], ticket: dict[str, Any]) -> list[str]:
    finding = _find_finding(report, ticket.get("related_finding_id", ""))
    labels = ["dropoff-triage", ticket["priority"], f"team:{ticket['owner_team']}"]
    if finding:
        labels.append(f"cause:{finding['cause_category']}")
    return labels


def _find_finding(report: dict[str, Any], finding_id: str) -> dict[str, Any] | None:
    for f in report.get("dropoff_findings", []):
        if f.get("finding_id") == finding_id:
            return f
    return None


def ticket_issue_body(report: dict[str, Any], ticket: dict[str, Any], run: dict[str, Any]) -> str:
    finding = _find_finding(report, ticket.get("related_finding_id", ""))
    lines = [
        f"## 대상 게임: {report['game_name']} (Steam AppID `{report['appid']}`)",
        f"- **우선순위**: `{ticket['priority']}` · **담당 파트**: `{ticket['owner_team']}`",
        f"- **실행 ID**: `{run['id']}` · **모델**: `{run['config_label']}`",
    ]
    if ticket.get("duplicate_of"):
        lines.append(f"- **중복 의심 기존 이슈**: #{ticket['duplicate_of']}")
    lines.append("")

    if finding:
        lines.extend([
            f"### 관련 이탈 구간 ({finding['finding_id']}: {finding['title']})",
            f"- **원인 분류**: `{finding['cause_category']}` (신뢰도 `{finding['confidence']:.2f}`)",
            f"- **업적 구간**: `{finding['from_achievement']}` → `{finding['to_achievement']}` (**-{finding['drop_percent_points']:.1f}%p**)",
            "",
            "#### 원인 분석",
            finding["root_cause"],
            "",
            "#### 근거 Steam 리뷰",
        ])
        for q in finding.get("evidence_quotes", []):
            lines.append(f"- 리뷰 `{q['review_id']}` ({q['playtime_hours']}h): \"{q['quote']}\"")
        lines.append("")

    lines.extend([
        "### 개선 액션 플랜",
        ticket["action_plan"],
        "",
        "### 수용 기준 (Acceptance Criteria)",
        ticket["acceptance_criteria"],
        "",
        "---",
        "_Steam Drop-off Triage Agent로 생성되고 사람 검토·승인을 거쳐 발행되었습니다._",
    ])
    return "\n".join(lines)


def report_to_markdown(report: dict[str, Any], run: dict[str, Any], selected_indices: list[int] | None = None) -> str:
    tickets = report.get("proposed_tickets", [])
    if selected_indices is not None:
        tickets = [tickets[i] for i in selected_indices if 0 <= i < len(tickets)]

    lines = [
        f"# Steam 이탈 진단 리포트: {report['game_name']} (AppID: {report['appid']})",
        "",
        f"> 실행 ID: `{run['id']}` | 설정: `{run['config_label']}` | 소요 시간: `{run['total_ms'] / 1000:.1f}s` | 비용: `${run['total_cost']:.4f}`",
        "",
        "## 1. 핵심 요약",
        report.get("executive_summary", ""),
        "",
        "## 2. 재구성된 진행 퍼널 (업적 달성률)",
        "| 단계 | 스테이지 | 업적 이름 (`api_name`) | 달성률 | 이탈 절벽 |",
        "|---|---|---|---|---|",
    ]
    for st in report.get("progression_funnel", []):
        cliff = "⚠️ 절벽" if st.get("is_cliff") else "-"
        lines.append(
            f"| {st['stage_order']} | {st['stage_name']} | {st['display_name']} (`{st['achievement_api_name']}`) | {st['percent']:.1f}% | {cliff} |"
        )

    lines.extend(["", "## 3. 이탈 구간별 원인 진단"])
    for f in report.get("dropoff_findings", []):
        lines.extend([
            f"### {f['finding_id']}. {f['title']} (`{f['cause_category']}`)",
            f"- 구간: `{f['from_achievement']}` → `{f['to_achievement']}` (-{f['drop_percent_points']:.1f}%p) · 신뢰도 {f['confidence']:.2f}",
            f"- 원인: {f['root_cause']}",
            "- 근거 리뷰:",
        ])
        for q in f.get("evidence_quotes", []):
            lines.append(f"  - `{q['review_id']}` ({q['playtime_hours']}h): \"{q['quote']}\"")
        lines.append("")

    lines.extend(["## 4. 승인된 개선 백로그 티켓"])
    for idx, t in enumerate(tickets, start=1):
        lines.extend([
            f"### T{idx}. [{t['priority']}][{t['owner_team']}] {t['title']}",
            f"- 관련 진단: `{t['related_finding_id']}`",
            f"- 액션 플랜: {t['action_plan']}",
            f"- 수용 기준: {t['acceptance_criteria']}",
            "",
        ])
    return "\n".join(lines)


def tickets_to_csv(report: dict[str, Any], selected_indices: list[int] | None = None) -> str:
    tickets = report.get("proposed_tickets", [])
    if selected_indices is not None:
        tickets = [tickets[i] for i in selected_indices if 0 <= i < len(tickets)]

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "game_name", "appid", "priority", "owner_team", "title",
        "related_finding_id", "cause_category", "action_plan", "acceptance_criteria", "duplicate_of",
    ])
    for t in tickets:
        f = _find_finding(report, t.get("related_finding_id", ""))
        writer.writerow([
            report["game_name"], report["appid"], t["priority"], t["owner_team"], t["title"],
            t["related_finding_id"], f["cause_category"] if f else "",
            t["action_plan"], t["acceptance_criteria"], t.get("duplicate_of", 0),
        ])
    return buf.getvalue()
