"""에이전트 루프, 상태 머신, 결정적 환각 검증기, 검토 에이전트 (PRD 5).

상태 머신:
  queued -> fetching_base -> investigating -> reviewing -> awaiting_approval -> (app.py) publishing -> done | rejected
  어느 단계에서든 -> failed | stopped

재개: 매 스텝 완료 시 대화 이력(messages_json)과 collected_facts를 SQLite에 저장한다.
중단되거나 종료 조건에 도달해도 run()을 다시 호출하면 마지막 체크포인트부터 이어서 진행한다.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict
from typing import Any, Callable

from . import db, llm, prompts, steam_client, tools
from .config import AppConfig, Limits

EventFn = Callable[[str], None]


class StopRun(Exception):
    """종료 조건 도달 -> stopped (한도를 늘려 이어서 실행 가능)."""


class FailRun(Exception):
    """복구 불가능한 실패 -> failed."""


def _call_key(name: str, args: dict[str, Any]) -> str:
    core = {k: v for k, v in args.items() if k != "reason"}
    return f"{name}:{json.dumps(core, ensure_ascii=False, sort_keys=True)}"


# ---------------------------------------------------------------------------
# 메인 진입점
# ---------------------------------------------------------------------------
def run(run_id: str, cfg: AppConfig, on_event: EventFn | None = None) -> str:
    emit = on_event or (lambda _m: None)
    r = db.get_run(run_id)
    if r is None:
        raise ValueError(f"run {run_id} not found")
    provider = llm.provider_for(cfg.investigator_model)

    try:
        if r["status"] in ("queued", "fetching_base"):
            _start(run_id, r, cfg, provider, emit)
        if db.get_run(run_id)["status"] in ("investigating", "stopped"):
            db.update_run(run_id, status="investigating", stop_reason=None)
            _investigate(run_id, cfg, provider, emit)
        if db.get_run(run_id)["status"] == "reviewing":
            _review(run_id, cfg, provider, emit)
            if db.get_run(run_id)["status"] == "investigating":
                _investigate(run_id, cfg, provider, emit)
                if db.get_run(run_id)["status"] == "reviewing":
                    _review(run_id, cfg, provider, emit)
    except FailRun as e:
        db.update_run(run_id, status="failed", stop_reason=str(e))
        emit(f"❌ 실패: {e}")
    except StopRun as e:
        db.update_run(run_id, status="stopped", stop_reason=str(e))
        emit(f"⏹ 종료 조건 도달: {e}")
    except llm.LLMError as e:
        db.update_run(run_id, status="stopped", stop_reason=f"API 오류: {e}")
        emit(f"⚠️ API 오류로 멈췄어요. '이어서 실행'으로 재개할 수 있어요: {e}")

    return db.get_run(run_id)["status"]


# ---------------------------------------------------------------------------
# 1. 초기 데이터 수집 (결정적 도구 호출)
# ---------------------------------------------------------------------------
def _start(run_id: str, r: dict[str, Any], cfg: AppConfig, provider: llm.Provider, emit: EventFn) -> None:
    db.update_run(run_id, status="fetching_base")
    appid = r.get("appid")
    query_text = (r.get("query_text") or "").strip()

    if appid is None and query_text.isdigit():
        appid = int(query_text)
        db.update_run(run_id, appid=appid)

    base_data: dict[str, Any] | None = None
    candidates: list[dict[str, Any]] | None = None

    if appid is not None:
        t0 = time.perf_counter()
        try:
            base_data = steam_client.get_game_achievements(int(appid), use_snapshot=cfg.snapshot_mode)
        except steam_client.SteamAPIError as e:
            ms = (time.perf_counter() - t0) * 1000
            db.add_step(run_id, "system", "tool", tool_name="get_game_achievements",
                        reason="시작 시 게임 업적 자동 수집", input_={"appid": appid}, error=str(e), ms=ms)
            db.add_metrics(run_id, ms=ms)
            raise FailRun(f"Steam 게임 데이터를 가져오지 못했어요: {e}") from e

        ms = (time.perf_counter() - t0) * 1000
        db.update_run(
            run_id,
            appid=base_data["appid"],
            game_name=base_data["name"],
            base_data_json=json.dumps(base_data, ensure_ascii=False),
        )
        db.add_facts(
            run_id,
            "achievement",
            [(a["api_name"], a) for a in base_data.get("achievements", [])],
        )
        db.add_step(
            run_id,
            "system",
            "tool",
            tool_name="get_game_achievements",
            reason="시작 시 게임 메타 및 글로벌 업적 자동 수집",
            input_={"appid": appid},
            output={
                "name": base_data["name"],
                "schema_source": base_data["schema_source"],
                "total_achievements": base_data["total_achievements"],
            },
            ms=ms,
        )
        db.add_metrics(run_id, ms=ms)

        if base_data["total_achievements"] == 0:
            raise FailRun(
                f"'{base_data['name']}'(AppID {appid})에는 Steam 글로벌 업적이 없어 업적 퍼널 이탈 분석을 진행할 수 없어요."
            )
        emit(
            f"🎮 업적 수집 완료: {base_data['name']} (업적 {base_data['total_achievements']}개, "
            f"소스: {base_data['schema_source']})"
        )
    else:
        t0 = time.perf_counter()
        try:
            candidates = steam_client.search_games(query_text, limit=5)
        except steam_client.SteamAPIError as e:
            ms = (time.perf_counter() - t0) * 1000
            db.add_step(run_id, "system", "tool", tool_name="search_steam_game",
                        reason="게임명으로 AppID 검색", input_={"query": query_text}, error=str(e), ms=ms)
            db.add_metrics(run_id, ms=ms)
            raise FailRun(f"Steam 게임 검색에 실패했어요: {e}") from e
        ms = (time.perf_counter() - t0) * 1000
        db.add_step(run_id, "system", "tool", tool_name="search_steam_game",
                    reason="게임명으로 AppID 검색", input_={"query": query_text}, output={"games": candidates}, ms=ms)
        db.add_metrics(run_id, ms=ms)
        if not candidates:
            raise FailRun(f"'{query_text}'에 해당하는 Steam 게임을 찾지 못했어요.")
        emit(f"🔎 Steam 검색 후보 {len(candidates)}건 확인")

    init_msg = prompts.initial_user_message(base_data, query_text, r.get("focus_note") or "", candidates)
    db.save_messages(run_id, provider.start(init_msg))
    db.update_run(run_id, status="investigating")


# ---------------------------------------------------------------------------
# 2~5. 조사 루프
# ---------------------------------------------------------------------------
def _check_limits(run_id: str, limits: Limits, session_start: float, base_ms: float) -> None:
    r = db.get_run(run_id)
    elapsed = base_ms / 1000.0 + (time.perf_counter() - session_start)
    if r["tool_calls"] >= limits.max_tool_calls:
        raise StopRun(f"도구 호출 {r['tool_calls']}회 (한도 {limits.max_tool_calls}회)")
    if r["total_cost"] >= limits.max_cost_usd:
        raise StopRun(f"비용 ${r['total_cost']:.3f} (한도 ${limits.max_cost_usd:.2f})")
    if elapsed >= limits.max_seconds:
        raise StopRun(f"소요 시간 {elapsed:.0f}초 (한도 {limits.max_seconds:.0f}초)")


def _call_counts(run_id: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for s in db.list_steps(run_id):
        if s["agent"] == "investigator" and s["type"] == "tool" and s["tool_name"] != "submit_diagnosis_report":
            key = _call_key(s["tool_name"], json.loads(s["input_json"] or "{}"))
            counts[key] = counts.get(key, 0) + 1
    return counts


def _investigate(run_id: str, cfg: AppConfig, provider: llm.Provider, emit: EventFn) -> None:
    limits = cfg.limits
    specs = tools.tool_specs(cfg.tool_description_version)
    history = db.load_messages(run_id)
    session_start = time.perf_counter()
    base_ms = db.get_run(run_id)["total_ms"]
    nudges = 0

    while True:
        pending = provider.pending_tool_calls(history)
        if pending is not None:
            if not pending:
                provider.append_user_text(history, "조사를 계속 진행하고, 끝나면 submit_diagnosis_report를 호출하세요.")
                db.save_messages(run_id, history)
                continue
            done = _handle_tool_calls(run_id, cfg, provider, history, pending, emit)
            db.save_messages(run_id, history)
            if done:
                return
            continue

        _check_limits(run_id, limits, session_start, base_ms)

        t0 = time.perf_counter()
        turn = provider.step(cfg.investigator_model, prompts.INVESTIGATOR_SYSTEM, history, specs, cfg.effort)
        ms = (time.perf_counter() - t0) * 1000
        db.add_step(
            run_id,
            "investigator",
            "llm",
            reason=turn.text[:2000] or None,
            output={
                "stop": turn.stop,
                "model": turn.model,
                "retries": turn.retries,
                "tool_calls": [c.name for c in turn.tool_calls],
            },
            tokens_in=turn.tokens_in,
            tokens_out=turn.tokens_out,
            cost=turn.cost,
            ms=ms,
            error=f"한도 초과 등으로 {turn.retries}회 재시도 후 성공" if turn.retries else None,
        )
        db.add_metrics(run_id, turn.tokens_in, turn.tokens_out, turn.cost, ms)
        if turn.retries:
            emit(f"⏳ 모델 호출 재시도 {turn.retries}회 ({ms / 1000:.0f}초)")

        if turn.stop in ("max_tokens", "malformed"):
            provider.append_user_text(
                history,
                "응답이 잘렸거나 도구 호출 형식이 올바르지 않아요. 도구 호출을 하나씩, 간결하게 다시 진행하세요.",
            )
            db.save_messages(run_id, history)
            emit(f"↩️ 응답 재요청 ({turn.stop})")
            continue

        if turn.stop == "refusal":
            raise FailRun("모델이 요청을 거절했어요 (refusal/safety).")

        provider.append_assistant(history, turn)
        db.save_messages(run_id, history)

        if turn.stop == "pause":
            continue
        if not turn.tool_calls:
            nudges += 1
            if nudges > 1:
                raise FailRun("리포트를 제출하지 않고 종료됐어요 (중간 포기).")
            provider.append_user_text(
                history,
                "조사를 마쳤다면 반드시 submit_diagnosis_report 도구로 최종 진단 리포트와 티켓을 제출하세요.",
            )
            db.save_messages(run_id, history)


def _handle_tool_calls(
    run_id: str,
    cfg: AppConfig,
    provider: llm.Provider,
    history: list[dict[str, Any]],
    calls: list[llm.ToolCall],
    emit: EventFn,
) -> bool:
    limits = cfg.limits
    counts = _call_counts(run_id)
    results: list[tuple[llm.ToolCall, dict[str, Any], bool]] = []
    submitted = False

    for c in calls:
        name = c.name
        args = c.args if isinstance(c.args, dict) else {}
        reason = args.get("reason")
        t0 = time.perf_counter()

        if name == "submit_diagnosis_report":
            problems = tools.validate_report(args)
            if problems and tools.markup_leak_fields(args):
                repaired = _repair_report(run_id, cfg, args, emit)
                if repaired is not None and not tools.validate_report(repaired):
                    args, problems = repaired, []
            if problems:
                r = db.get_run(run_id)
                if r["report_retries"] >= limits.max_report_retries:
                    raise FailRun("리포트 형식 검증 오류가 반복됐어요: " + "; ".join(problems))
                db.update_run(run_id, report_retries=r["report_retries"] + 1)
                out, is_err = {"error": "리포트 검증 실패: " + "; ".join(problems)}, True
            else:
                report_id = db.save_report(run_id, args)
                out, is_err = {"report_id": report_id}, False
                submitted = True
                emit(
                    f"📝 진단 리포트 제출: {args['game_name']} "
                    f"(이탈 구간 {len(args['dropoff_findings'])}건, 티켓 {len(args['proposed_tickets'])}건)"
                )
            db.add_step(
                run_id,
                "investigator",
                "tool",
                tool_name=name,
                reason="최종 진단 리포트 및 백로그 티켓 제출",
                input_=args,
                output=out,
                ms=(time.perf_counter() - t0) * 1000,
                error=out.get("error"),
            )
        else:
            key = _call_key(name, args)
            prior = counts.get(key, 0)
            if prior >= limits.max_same_call_repeats:
                raise StopRun(f"같은 도구·같은 인자 반복 호출: {name}")
            if prior == limits.max_same_call_repeats - 1:
                out, is_err = {
                    "error": "이미 같은 입력으로 호출했어요. 이전 결과를 활용하거나 필터 조건을 바꿔서 호출하세요."
                }, True
            else:
                out, is_err = tools.execute(run_id, name, args, use_snapshot=cfg.snapshot_mode)
            counts[key] = prior + 1
            ms = (time.perf_counter() - t0) * 1000
            db.add_step(
                run_id,
                "investigator",
                "tool",
                tool_name=name,
                reason=reason,
                input_=args,
                output=out,
                ms=ms,
                error=out.get("error") if is_err else None,
            )
            db.add_metrics(run_id, ms=ms, tool_calls=1)
            emit(f"🔧 {name} — {reason or ''}" + (" ⚠️" if is_err else ""))

        results.append((c, out, is_err))

    provider.append_tool_results(history, results)
    if submitted:
        db.update_run(run_id, status="reviewing" if cfg.use_reviewer else "awaiting_approval")
        if not cfg.use_reviewer:
            rep = db.latest_report(run_id)
            db.update_report(rep["id"], review_verdict="skipped")
    return submitted


def _structured(
    run_id: str,
    agent_name: str,
    reason: str,
    model: str,
    system: str,
    text: str,
    schema: dict[str, Any],
    input_: Any = None,
) -> dict[str, Any] | None:
    provider = llm.provider_for(model)
    t0 = time.perf_counter()
    try:
        data, usage = provider.structured(model, system, text, schema)
    except llm.LLMError as e:
        db.add_step(
            run_id, agent_name, "llm", reason=reason, input_=input_, error=str(e),
            ms=(time.perf_counter() - t0) * 1000,
        )
        return None
    ms = (time.perf_counter() - t0) * 1000
    db.add_step(
        run_id,
        agent_name,
        "llm",
        reason=reason,
        input_=input_,
        output=data,
        tokens_in=usage.tokens_in,
        tokens_out=usage.tokens_out,
        cost=usage.cost,
        ms=ms,
        error=None if data is not None else "구조화 출력 실패",
    )
    db.add_metrics(run_id, usage.tokens_in, usage.tokens_out, usage.cost, ms)
    return data


def _repair_report(run_id: str, cfg: AppConfig, broken: dict[str, Any], emit: EventFn) -> dict[str, Any] | None:
    repaired = _structured(
        run_id,
        "repair",
        f"리포트 필드 복구 (오염 필드: {', '.join(tools.markup_leak_fields(broken))})",
        cfg.reviewer_model,
        prompts.REPAIR_SYSTEM,
        json.dumps(broken, ensure_ascii=False, indent=2),
        tools.report_schema(),
        input_=broken,
    )
    ok = repaired is not None and not tools.validate_report(repaired)
    emit("🩹 리포트 필드 복구 " + ("성공" if ok else "실패"))
    return repaired


# ---------------------------------------------------------------------------
# 6. 검토 단계: 결정적 환각 검증기 + 검토 에이전트
# ---------------------------------------------------------------------------
REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["pass", "fail"]},
        "notes": {"type": "string"},
    },
    "required": ["verdict", "notes"],
    "additionalProperties": False,
}


def fact_problems(run_id: str, report: dict[str, Any]) -> list[str]:
    """결정적 환각 검사: 업적 api_name/percent, 리뷰 recommendation_id가 실제 수집 데이터와 일치하는가."""
    achs = db.get_facts(run_id, "achievement")
    revs = db.get_facts(run_id, "review")
    problems: list[str] = []

    for st in report.get("progression_funnel", []):
        key = str(st.get("achievement_api_name", ""))
        if key not in achs:
            problems.append(f"퍼널 업적 '{key}'는 수집된 업적 목록에 없어요.")
            continue
        actual_pct = float(achs[key]["percent"])
        reported_pct = float(st.get("percent", -999))
        if abs(actual_pct - reported_pct) > 0.25:
            problems.append(
                f"업적 '{key}' 달성률 불일치: 리포트 {reported_pct}% vs 실제 {actual_pct}%."
            )

    for f in report.get("dropoff_findings", []):
        fid = f.get("finding_id", "?")
        for fld in ("from_achievement", "to_achievement"):
            ak = str(f.get(fld, "")).strip()
            if ak and ak not in achs:
                problems.append(f"{fid}: {fld} '{ak}'가 수집된 업적 목록에 없어요.")
        for rid in f.get("evidence_review_ids", []):
            if str(rid) not in revs:
                problems.append(f"{fid}: 리뷰 ID '{rid}'는 이번 실행에서 조회하지 않은 ID예요.")
        for q in f.get("evidence_quotes", []):
            qid = str(q.get("review_id", ""))
            if qid not in revs:
                problems.append(f"{fid}: 인용 리뷰 ID '{qid}'는 이번 실행에서 조회하지 않은 ID예요.")

    return problems


def _review_context_text(run_id: str, report: dict[str, Any]) -> str:
    achs = db.get_facts(run_id, "achievement")
    revs = db.get_facts(run_id, "review")
    cited_achs = {}
    for st in report.get("progression_funnel", []):
        k = str(st.get("achievement_api_name", ""))
        if k in achs:
            cited_achs[k] = achs[k]
    cited_revs = {}
    for f in report.get("dropoff_findings", []):
        for rid in f.get("evidence_review_ids", []):
            k = str(rid)
            if k in revs:
                cited_revs[k] = revs[k]
    return (
        f"## 인용된 실제 업적 데이터\n```json\n{json.dumps(cited_achs, ensure_ascii=False, indent=2)}\n```\n\n"
        f"## 인용된 실제 Steam 리뷰 원문\n```json\n{json.dumps(cited_revs, ensure_ascii=False, indent=2)}\n```\n\n"
        f"## 제출된 진단 리포트\n```json\n{json.dumps(report, ensure_ascii=False, indent=2)}\n```"
    )


def _review(run_id: str, cfg: AppConfig, provider: llm.Provider, emit: EventFn) -> None:
    rep = db.latest_report(run_id)
    report = rep["body"]
    problems = fact_problems(run_id, report)

    if problems:
        verdict = "fail"
        notes = " ".join(problems[:8])
        db.add_step(
            run_id, "reviewer", "check", reason="수치·리뷰 ID 결정적 환각 검사",
            output={"problems": problems}, error=notes,
        )
    else:
        db.add_step(
            run_id, "reviewer", "check", reason="수치·리뷰 ID 결정적 환각 검사",
            output={"problems": [], "status": "ok"},
        )
        data = _structured(
            run_id,
            "reviewer",
            "리포트 논리·근거 일관성 검토",
            cfg.reviewer_model,
            prompts.REVIEWER_SYSTEM,
            _review_context_text(run_id, report),
            REVIEW_SCHEMA,
        )
        if data is None or data.get("verdict") not in ("pass", "fail"):
            verdict, notes = "error", "검토 모델 호출에 실패했어요. 승인 화면에서 사람이 직접 확인해 주세요."
        else:
            verdict, notes = data["verdict"], data.get("notes", "")

    db.update_report(rep["id"], review_verdict=verdict, review_notes=notes)
    emit(f"🧐 검토: {verdict} — {notes}")

    if verdict in ("pass", "error"):
        db.update_run(run_id, status="awaiting_approval")
        return

    r = db.get_run(run_id)
    if r["review_rounds"] < cfg.limits.max_review_rounds:
        db.update_run(run_id, status="investigating", review_rounds=r["review_rounds"] + 1)
        history = db.load_messages(run_id)
        provider.append_user_text(
            history,
            f"검토 단계에서 리포트에 문제가 발견됐어요: {notes}\n"
            "반드시 실제 수집된 업적 api_name/percent와 실제 조회된 recommendation_id만 사용해 "
            "필요하면 추가 조사 후 submit_diagnosis_report를 다시 제출하세요.",
        )
        db.save_messages(run_id, history)
    else:
        for f in report.get("dropoff_findings", []):
            f["confidence"] = min(float(f.get("confidence", 0.3)), 0.3)
        db.update_report(rep["id"], body_json=json.dumps(report, ensure_ascii=False))
        db.update_run(run_id, status="awaiting_approval")


def config_json(cfg: AppConfig) -> str:
    return json.dumps(asdict(cfg))


def config_from_json(s: str | None) -> AppConfig:
    if not s:
        return AppConfig()
    d = json.loads(s)
    d["limits"] = Limits(**d.get("limits", {}))
    return AppConfig(**d)
