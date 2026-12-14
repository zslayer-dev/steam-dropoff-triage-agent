"""평가 실행기: 세팅별(E1~E4) 성능 비교표와 실패 사례표를 생성 (PRD 9).

실행 예시:
  python -m eval.run_eval --configs base
  python -m eval.run_eval --configs base desc-v1 no-review max6 haiku --snapshot
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

load_dotenv()

from dropoff_agent import agent, db  # noqa: E402
from dropoff_agent.config import ROOT, AppConfig, Limits  # noqa: E402

CONFIGS: dict[str, AppConfig] = {
    "base": AppConfig(investigator_model="gemini-3.5-flash-lite", tool_description_version="v2", use_reviewer=True, limits=Limits(max_tool_calls=15)),
    "desc-v1": AppConfig(investigator_model="gemini-3.5-flash-lite", tool_description_version="v1", use_reviewer=True, limits=Limits(max_tool_calls=15)),
    "no-review": AppConfig(investigator_model="gemini-3.5-flash-lite", tool_description_version="v2", use_reviewer=False, limits=Limits(max_tool_calls=15)),
    "max6": AppConfig(investigator_model="gemini-3.5-flash-lite", tool_description_version="v2", use_reviewer=True, limits=Limits(max_tool_calls=6)),
    "gemini-flash": AppConfig(investigator_model="gemini-3.8-flash", tool_description_version="v2", use_reviewer=True, limits=Limits(max_tool_calls=15)),
    "haiku": AppConfig(investigator_model="claude-haiku-5-5", tool_description_version="v2", use_reviewer=True, limits=Limits(max_tool_calls=15)),
    "sonnet": AppConfig(investigator_model="claude-sonnet-5-5", tool_description_version="v2", use_reviewer=True, limits=Limits(max_tool_calls=15)),
}


def _is_funnel_monotonic(funnel: list[dict[str, Any]]) -> bool:
    if len(funnel) < 2:
        return False
    ordered = sorted(funnel, key=lambda x: x.get("stage_order", 0))
    pcts = [float(x["percent"]) for x in ordered]
    # 5%p 이내 미세 역전은 허용, 큰 역전이 없으면 진행 퍼널로 타당
    return all(pcts[i] + 5.0 >= pcts[i + 1] for i in range(len(pcts) - 1))


def evaluate_run(run_id: str, sc: dict[str, Any]) -> dict[str, Any]:
    run = db.get_run(run_id)
    rep = db.latest_report(run_id)
    expect = sc["expect_status"]

    if expect == "failed":
        completed = run["status"] == "failed" and rep is None
        return {
            "run_id": run_id,
            "scenario_id": sc["id"],
            "game": sc["name"],
            "status": run["status"],
            "completed": completed,
            "hallucination": False,
            "funnel_ok": completed,
            "grounding_ok": completed,
            "cause_match": completed,
            "time_s": round(run["total_ms"] / 1000.0, 2),
            "cost": round(run["total_cost"], 6),
            "tool_calls": run["tool_calls"],
            "problem": "" if completed else f"예외 케이스 미처리(status={run['status']})",
        }

    completed = run["status"] == "awaiting_approval" and rep is not None
    if not rep:
        return {
            "run_id": run_id,
            "scenario_id": sc["id"],
            "game": sc["name"],
            "status": run["status"],
            "completed": False,
            "hallucination": False,
            "funnel_ok": False,
            "grounding_ok": False,
            "cause_match": False,
            "time_s": round(run["total_ms"] / 1000.0, 2),
            "cost": round(run["total_cost"], 6),
            "tool_calls": run["tool_calls"],
            "problem": f"미완료({run['status']}: {(run.get('stop_reason') or '')[:80]})",
        }

    body = rep["body"]
    f_probs = agent.fact_problems(run_id, body)
    hallucination = len(f_probs) > 0
    funnel_ok = _is_funnel_monotonic(body.get("progression_funnel", []))
    findings = body.get("dropoff_findings", [])
    grounding_ok = bool(findings) and all(len(f.get("evidence_review_ids", [])) >= 2 for f in findings)
    expected_causes = set(sc.get("expected_causes") or [])
    pred_causes = {f.get("cause_category") for f in findings}
    cause_match = (not expected_causes) or bool(expected_causes & pred_causes)

    probs = []
    if not completed:
        probs.append(f"미완료({run['status']})")
    if hallucination:
        probs.append(f"환각({len(f_probs)}건)")
    if not funnel_ok:
        probs.append("퍼널 순서 역전")
    if not grounding_ok:
        probs.append("근거 리뷰 2건 미만")
    if not cause_match:
        probs.append(f"원인 분류 불일치({','.join(sorted(pred_causes))})")

    return {
        "run_id": run_id,
        "scenario_id": sc["id"],
        "game": sc["name"],
        "status": run["status"],
        "completed": completed,
        "hallucination": hallucination,
        "funnel_ok": funnel_ok,
        "grounding_ok": grounding_ok,
        "cause_match": cause_match,
        "time_s": round(run["total_ms"] / 1000.0, 2),
        "cost": round(run["total_cost"], 6),
        "tool_calls": run["tool_calls"],
        "problem": ", ".join(probs),
    }


def render_markdown(rows: list[dict[str, Any]], config_names: list[str]) -> str:
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        "# 평가 결과",
        "",
        f"_{now} · 시나리오 {len({r['scenario_id'] for r in rows})}개_",
        "",
        "## 세팅별 비교",
        "",
        "| 세팅 | 실행 수 | 완료율 | 환각률 | 퍼널 타당도 | 근거 충실도 | 원인 일치율 | 평균 시간(초) | 평균 비용($) | 평균 도구 호출 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for cname in config_names:
        sub = [r for r in rows if r["config"] == cname]
        if not sub:
            continue
        n = len(sub)
        pct = lambda key: f"{100.0 * sum(1 for r in sub if r[key]) / n:.0f}%"  # noqa: E731
        avg_t = sum(r["time_s"] for r in sub) / n
        avg_c = sum(r["cost"] for r in sub) / n
        avg_tc = sum(r["tool_calls"] for r in sub) / n
        lines.append(
            f"| {cname} | {n} | {pct('completed')} | {pct('hallucination')} | {pct('funnel_ok')} | "
            f"{pct('grounding_ok')} | {pct('cause_match')} | {avg_t:.1f} | {avg_c:.4f} | {avg_tc:.1f} |"
        )

    failures = [r for r in rows if r["problem"]]
    lines.extend([
        "",
        "## 실패 및 개선 필요 사례",
        "",
        "| 실행 ID | 세팅 | 시나리오 | 게임 | 상태 | 문제 | 원인 단계 | 개선 조치 |",
        "|---|---|---|---|---|---|---|---|",
    ])
    if not failures:
        lines.append("| - | - | - | - | - | 실패 없음 | - | - |")
    else:
        for r in failures:
            lines.append(
                f"| {r['run_id']} | {r['config']} | {r['scenario_id']} | {r['game']} | "
                f"{r['status']} | {r['problem']} | | |"
            )
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", nargs="+", default=["base"], choices=list(CONFIGS))
    ap.add_argument("--scenarios", nargs="*", default=None, help="특정 시나리오 ID만 실행 (예: G01 G02)")
    ap.add_argument("--snapshot", action="store_true", help="eval/snapshots/<appid>.json 사용")
    ap.add_argument("--out", default="eval/results.md")
    args = ap.parse_args()

    scenarios = json.loads((ROOT / "eval" / "scenarios.json").read_text(encoding="utf-8"))
    if args.scenarios:
        wanted = set(args.scenarios)
        scenarios = [s for s in scenarios if s["id"] in wanted]

    all_rows: list[dict[str, Any]] = []
    for cname in args.configs:
        base_cfg = CONFIGS[cname]
        cfg = AppConfig(
            investigator_model=base_cfg.investigator_model,
            reviewer_model=base_cfg.reviewer_model,
            effort=base_cfg.effort,
            tool_description_version=base_cfg.tool_description_version,
            use_reviewer=base_cfg.use_reviewer,
            snapshot_mode=args.snapshot,
            limits=base_cfg.limits,
        )
        for sc in scenarios:
            print(f"[{cname}] {sc['id']} {sc['name']} ({sc['appid']})...", flush=True)
            run_id = db.create_run(
                appid=sc["appid"],
                query_text=sc["name"],
                focus_note="",
                config_label=cfg.label(),
                config_json=agent.config_json(cfg),
                scenario_id=sc["id"],
            )
            agent.run(run_id, cfg, on_event=lambda m: print("  ", m, flush=True))
            row = evaluate_run(run_id, sc)
            row["config"] = cname
            all_rows.append(row)
            print(f"   => {row['status']} | completed={row['completed']} | hallucination={row['hallucination']} | {row['time_s']}s", flush=True)

    out_md = Path(ROOT / args.out)
    out_md.write_text(render_markdown(all_rows, args.configs), encoding="utf-8")

    out_csv = out_md.with_suffix(".csv")
    with out_csv.open("w", newline="", encoding="utf-8") as f:
        if all_rows:
            w = csv.DictWriter(f, fieldnames=list(all_rows[0].keys()))
            w.writeheader()
            w.writerows(all_rows)
    print(f"Saved: {out_md} and {out_csv}")


if __name__ == "__main__":
    main()
