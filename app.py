"""Streamlit 웹앱: Steam Drop-off Triage Agent (Steam Dark Analytics UI).

화면: 새 분석 / 실행 상세 / 실행 기록 / 평가 결과
실행: streamlit run app.py
"""
from __future__ import annotations

import hmac
import html
import json
import os
import threading
from dataclasses import replace
from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

# Streamlit Secrets -> 환경변수 통일 (문자열/숫자/불리언 모두 지원)
try:
    for k, v in st.secrets.items():
        if isinstance(v, (str, int, float, bool)):
            val = str(v).lower() if isinstance(v, bool) else str(v)
            if val.strip():
                os.environ[k] = val
except Exception:
    from dotenv import load_dotenv

    load_dotenv()

from dropoff_agent import agent, db, github_client, steam_client  # noqa: E402
from dropoff_agent.config import (  # noqa: E402
    DAILY_RUN_LIMIT,
    MODEL_CHOICES,
    PRESET_GAMES,
    ROOT,
    AppConfig,
    Limits,
    env_str,
)
from dropoff_agent.report_format import (  # noqa: E402
    report_to_markdown,
    ticket_issue_body,
    ticket_issue_labels,
    ticket_issue_title,
    tickets_to_csv,
)
from dropoff_agent.tools import OWNER_TEAMS, PRIORITIES  # noqa: E402

st.set_page_config(
    page_title="Steam Drop-off Triage Agent",
    page_icon="🎮",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------------------------
# 테마 스타일 (Steam Midnight Slate + Electric Sky / Rose Coral)
# ---------------------------------------------------------------------------
CUSTOM_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');

html, body, [class*="css"] {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Malgun Gothic', sans-serif;
}

.block-container {
    padding-top: 1.4rem !important;
    padding-bottom: 3rem !important;
    max-width: 1280px;
}

#MainMenu, footer { visibility: hidden; }

/* 사이드바 정돈 */
section[data-testid="stSidebar"] {
    background: linear-gradient(180deg, #0D1526 0%, #09101E 100%);
    border-right: 1px solid rgba(148, 163, 184, 0.12);
}

/* 히어로 배너 */
.hero-banner {
    background: radial-gradient(circle at 85% 20%, rgba(56, 189, 248, 0.16), transparent 45%),
                radial-gradient(circle at 15% 90%, rgba(244, 63, 94, 0.10), transparent 45%),
                linear-gradient(135deg, #131C31 0%, #1B2838 55%, #0F172A 100%);
    border: 1px solid rgba(56, 189, 248, 0.22);
    border-radius: 16px;
    padding: 1.5rem 1.8rem;
    margin-bottom: 1.25rem;
    box-shadow: 0 12px 32px rgba(2, 6, 23, 0.45);
}
.hero-title {
    font-size: 1.75rem;
    font-weight: 800;
    letter-spacing: -0.02em;
    color: #F8FAFC;
    margin: 0 0 0.35rem 0;
}
.hero-sub {
    color: #94A3B8;
    font-size: 0.95rem;
    margin: 0 0 0.9rem 0;
}
.pill-row { display: flex; flex-wrap: wrap; gap: 0.45rem; }
.pill {
    display: inline-flex;
    align-items: center;
    gap: 0.3rem;
    padding: 0.22rem 0.65rem;
    border-radius: 999px;
    font-size: 0.74rem;
    font-weight: 600;
    border: 1px solid rgba(148, 163, 184, 0.22);
    background: rgba(15, 23, 42, 0.7);
    color: #CBD5E1;
}
.pill-blue { border-color: rgba(56, 189, 248, 0.45); background: rgba(56, 189, 248, 0.14); color: #7DD3FC; }
.pill-green { border-color: rgba(52, 211, 153, 0.45); background: rgba(16, 185, 129, 0.14); color: #6EE7B7; }
.pill-rose { border-color: rgba(244, 63, 94, 0.45); background: rgba(244, 63, 94, 0.15); color: #FDA4AF; }
.pill-amber { border-color: rgba(251, 191, 36, 0.45); background: rgba(245, 158, 11, 0.15); color: #FDE68A; }
.pill-purple { border-color: rgba(167, 139, 250, 0.45); background: rgba(139, 92, 246, 0.16); color: #DDD6FE; }

/* 게임 카드 */
.game-card {
    background: #131C31;
    border: 1px solid rgba(148, 163, 184, 0.16);
    border-radius: 12px;
    overflow: hidden;
    transition: border-color 0.2s ease, transform 0.2s ease;
    margin-bottom: 0.45rem;
}
.game-card-active {
    border: 1.5px solid #38BDF8;
    box-shadow: 0 0 0 3px rgba(56, 189, 248, 0.16);
}
.game-card img {
    width: 100%;
    aspect-ratio: 460 / 215;
    object-fit: cover;
    display: block;
}
.game-card-body {
    padding: 0.65rem 0.8rem 0.75rem 0.8rem;
}
.game-card-name {
    font-size: 0.92rem;
    font-weight: 700;
    color: #F8FAFC;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.game-card-hint {
    font-size: 0.76rem;
    color: #94A3B8;
    margin-top: 0.18rem;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}

/* KPI 카드 */
.kpi-grid {
    display: grid;
    grid-template-columns: repeat(5, minmax(0, 1fr));
    gap: 0.75rem;
    margin: 0.8rem 0 1.1rem 0;
}
.kpi-card {
    background: linear-gradient(180deg, #152038 0%, #10192D 100%);
    border: 1px solid rgba(148, 163, 184, 0.16);
    border-radius: 12px;
    padding: 0.85rem 1rem;
}
.kpi-label {
    font-size: 0.74rem;
    font-weight: 600;
    color: #94A3B8;
    text-transform: uppercase;
    letter-spacing: 0.04em;
}
.kpi-value {
    font-size: 1.35rem;
    font-weight: 800;
    color: #F8FAFC;
    margin-top: 0.2rem;
}

/* 진단 & 리뷰 카드 */
.finding-card {
    background: #131C31;
    border: 1px solid rgba(148, 163, 184, 0.16);
    border-radius: 14px;
    padding: 1.15rem 1.3rem;
    margin-bottom: 0.9rem;
}
.finding-header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 0.5rem;
    margin-bottom: 0.45rem;
}
.finding-title {
    font-size: 1.05rem;
    font-weight: 700;
    color: #F8FAFC;
}
.review-quote {
    background: rgba(11, 17, 32, 0.72);
    border-left: 3px solid #38BDF8;
    border-radius: 0 10px 10px 0;
    padding: 0.7rem 0.95rem;
    margin: 0.45rem 0;
    font-size: 0.88rem;
    color: #E2E8F0;
}
.review-meta {
    font-size: 0.75rem;
    color: #94A3B8;
    margin-bottom: 0.25rem;
}

/* 실행 상세 게임 헤더 */
.detail-hero {
    display: flex;
    gap: 1.25rem;
    align-items: center;
    background: linear-gradient(135deg, #131C31 0%, #1B2838 100%);
    border: 1px solid rgba(148, 163, 184, 0.18);
    border-radius: 14px;
    padding: 1rem 1.2rem;
    margin-bottom: 0.75rem;
}
.detail-hero img {
    width: 240px;
    border-radius: 10px;
    object-fit: cover;
    border: 1px solid rgba(148, 163, 184, 0.2);
}

/* 버튼 톤 다듬기 */
div.stButton > button[kind="primary"] {
    background: linear-gradient(135deg, #0284C7 0%, #38BDF8 100%);
    border: none;
    color: #06131F;
    font-weight: 700;
    border-radius: 10px;
    padding: 0.55rem 1.1rem;
}
div.stButton > button[kind="secondary"] {
    background: #17233B;
    border: 1px solid rgba(148, 163, 184, 0.22);
    color: #E2E8F0;
    border-radius: 10px;
}
div.stButton > button[kind="secondary"]:hover {
    border-color: #38BDF8;
    color: #7DD3FC;
}

/* 탭 스타일 */
button[data-baseweb="tab"] {
    font-weight: 600 !important;
    font-size: 0.92rem !important;
}

/* 반응형 KPI */
@media (max-width: 900px) {
    .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .detail-hero { flex-direction: column; align-items: flex-start; }
    .detail-hero img { width: 100%; }
}
</style>
"""
st.markdown(CUSTOM_CSS, unsafe_allow_html=True)

STATUS_META = {
    "queued": ("⏳ 대기", "pill"),
    "fetching_base": ("📥 업적 수집 중", "pill-blue"),
    "investigating": ("🔍 조사 중", "pill-blue"),
    "reviewing": ("🧐 검토 중", "pill-purple"),
    "awaiting_approval": ("🙋 승인 대기", "pill-amber"),
    "publishing": ("📤 이슈 등록 중", "pill-blue"),
    "done": ("✅ 완료", "pill-green"),
    "rejected": ("🚫 거절", "pill-rose"),
    "failed": ("❌ 실패", "pill-rose"),
    "stopped": ("⏹ 중단", "pill-amber"),
}

CAUSE_PILL = {
    "DIFFICULTY_SPIKE": "pill-rose",
    "BUG_OR_CRASH": "pill-rose",
    "PERFORMANCE": "pill-purple",
    "ONBOARDING_UX": "pill-blue",
    "PACING_CONTENT": "pill-amber",
    "MONETIZATION_POLICY": "pill-amber",
    "OTHER": "pill",
}


def steam_header_img(appid: int | None) -> str:
    if not appid:
        return ""
    return f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{int(appid)}/header.jpg"


def is_admin() -> bool:
    admin_pw = env_str("ADMIN_PASSWORD")
    pw = st.session_state.get("admin_pw", "")
    return bool(admin_pw) and hmac.compare_digest(pw, admin_pw)


@st.cache_resource
def run_lock() -> threading.Lock:
    return threading.Lock()


def run_with_status(run_id: str, cfg: AppConfig) -> None:
    lock = run_lock()
    if not lock.acquire(blocking=False):
        st.warning("다른 실행이 진행 중이에요. 잠시 후 '실행 상세'에서 '이어서 실행'을 눌러 주세요.")
        return
    try:
        with st.status("에이전트 워크플로 실행 중…", expanded=True) as status:
            final = agent.run(run_id, cfg, on_event=st.write)
            label, _ = STATUS_META.get(final, (final, "pill"))
            status.update(
                label=f"결과: {label}",
                state="error" if final in ("failed", "stopped") else "complete",
            )
    finally:
        lock.release()


def badge_html(text: str, cls: str = "pill") -> str:
    return f'<span class="pill {cls}">{html.escape(text)}</span>'


def render_html(markup: str) -> None:
    """CommonMark 빈 줄/들여쓰기 코드블록 오파싱 방지용 HTML 렌더러."""
    clean = "\n".join(line.strip() for line in markup.splitlines() if line.strip())
    st.markdown(clean, unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# 사이드바 & 네비게이션
# ---------------------------------------------------------------------------
if "goto" in st.session_state:
    st.session_state["page"] = st.session_state.pop("goto")

PAGES = ["새 분석", "실행 상세", "실행 기록", "평가 결과"]

with st.sidebar:
    st.markdown(
        """
        <div style="padding: 0.2rem 0 0.8rem 0;">
            <div style="font-size: 1.25rem; font-weight: 800; color: #F8FAFC; letter-spacing: -0.02em;">
                🎮 Drop-off Triage
            </div>
            <div style="font-size: 0.78rem; color: #94A3B8; margin-top: 0.2rem;">
                Steam 업적 · 리뷰 이탈 진단 에이전트
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    page = st.radio(
        "메뉴",
        PAGES,
        key="page",
        label_visibility="collapsed",
        format_func=lambda p: {
            "새 분석": "🚀  새 분석",
            "실행 상세": "📊  실행 상세",
            "실행 기록": "🗂️  실행 기록",
            "평가 결과": "🧪  평가 결과",
        }[p],
    )
    st.divider()
    today_cnt = db.runs_today()
    st.markdown(
        f"""
        <div class="kpi-card" style="padding: 0.7rem 0.85rem; margin-bottom: 0.7rem;">
            <div class="kpi-label">오늘 실행량</div>
            <div style="font-size: 1.15rem; font-weight: 800; color: #7DD3FC; margin-top: 0.15rem;">
                {today_cnt} / {DAILY_RUN_LIMIT}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.text_input("관리자 비밀번호 (실제 GitHub 등록)", type="password", key="admin_pw")
    mode_badge = (
        badge_html("관리자 모드 · 실제 이슈 등록", "pill-green")
        if is_admin()
        else badge_html("공개 드라이런 · 미리보기 + 다운로드", "pill-blue")
    )
    st.markdown(mode_badge, unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# 1. 새 분석
# ---------------------------------------------------------------------------
def page_new() -> None:
    st.markdown(
        """
        <div class="hero-banner">
            <div class="hero-title">Steam Drop-off Triage Agent</div>
            <div class="hero-sub">
                실제 Steam 글로벌 업적 달성률로 유저 이탈 절벽을 탐지하고, 부정 리뷰를 교차 조사해
                검증된 개선 백로그 티켓을 생성하는 에이전틱 워크플로
            </div>
            <div class="pill-row">
                <span class="pill pill-blue">Steam Live API</span>
                <span class="pill pill-green">수치·리뷰 ID 환각 0% 검증</span>
                <span class="pill pill-purple">조사 + 검토 멀티 에이전트</span>
                <span class="pill pill-amber">사람 승인 후 이슈 발행</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    tab_preset, tab_search, tab_appid = st.tabs([
        "🎯 대표 게임 바로 선택",
        "🔎 실시간 Steam 게임 검색",
        "🔢 AppID 직접 입력",
    ])

    if "selected_preset_appid" not in st.session_state:
        st.session_state["selected_preset_appid"] = PRESET_GAMES[0]["appid"]

    selected_appid: int | None = None
    selected_name = ""

    with tab_preset:
        cols = st.columns(4)
        for idx, g in enumerate(PRESET_GAMES):
            with cols[idx % 4]:
                is_sel = st.session_state["selected_preset_appid"] == g["appid"]
                active_cls = "game-card-active" if is_sel else ""
                img_url = steam_header_img(g["appid"])
                st.markdown(
                    f"""
                    <div class="game-card {active_cls}">
                        <img src="{img_url}" alt="{html.escape(g['name'])}" />
                        <div class="game-card-body">
                            <div class="game-card-name">{html.escape(g['name'])}</div>
                            <div class="game-card-hint">{html.escape(g['hint'])}</div>
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                btn_label = "✓ 선택됨" if is_sel else "선택"
                if st.button(btn_label, key=f"preset_{g['appid']}", width="stretch"):
                    st.session_state["selected_preset_appid"] = g["appid"]
                    st.session_state["input_source"] = "preset"
                    st.rerun()

    with tab_search:
        c1, c2 = st.columns([4, 1])
        q = c1.text_input(
            "Steam 게임 이름 검색",
            placeholder="예: Hades, Stardew Valley, Lies of P, Dave the Diver",
            label_visibility="collapsed",
        )
        if c2.button("Steam 검색", width="stretch") and q.strip():
            try:
                st.session_state["steam_search_results"] = steam_client.search_games(q.strip(), limit=8)
                st.session_state["input_source"] = "search"
            except steam_client.SteamAPIError as e:
                st.error(f"검색 실패: {e}")

        results = st.session_state.get("steam_search_results", [])
        if results:
            r_idx = st.selectbox(
                "검색 결과에서 선택",
                range(len(results)),
                format_func=lambda i: f"{results[i]['name']} (AppID {results[i]['appid']} · {results[i]['price']})",
            )
            st.session_state["search_selected_game"] = results[r_idx]
            st.session_state["input_source"] = "search"

    with tab_appid:
        raw_id = st.text_input("Steam AppID 입력", placeholder="예: 367520 (Hollow Knight), 1245620 (ELDEN RING)")
        if raw_id.strip().isdigit():
            st.session_state["direct_appid"] = int(raw_id.strip())
            st.session_state["input_source"] = "direct"

    # 최종 선택 대상 확정
    src = st.session_state.get("input_source", "preset")
    if src == "search" and st.session_state.get("search_selected_game"):
        sg = st.session_state["search_selected_game"]
        selected_appid, selected_name = sg["appid"], sg["name"]
    elif src == "direct" and st.session_state.get("direct_appid"):
        selected_appid = int(st.session_state["direct_appid"])
        selected_name = f"AppID {selected_appid}"
    else:
        cur_p = next((g for g in PRESET_GAMES if g["appid"] == st.session_state["selected_preset_appid"]), PRESET_GAMES[0])
        selected_appid, selected_name = cur_p["appid"], cur_p["name"]

    st.markdown("---")
    c_left, c_right = st.columns([3, 1.4])
    with c_left:
        st.markdown(
            f'<div style="font-size:0.9rem; color:#94A3B8;">분석 대상</div>'
            f'<div style="font-size:1.15rem; font-weight:700; color:#F8FAFC; margin-bottom:0.5rem;">'
            f'{html.escape(selected_name)} <span class="pill pill-blue">AppID {selected_appid}</span></div>',
            unsafe_allow_html=True,
        )
        focus_note = st.text_input(
            "분석 초점 (선택)",
            placeholder="예: 초반 2시간 이탈 원인 위주 / 보스 난이도 vs 버그 구분 / 최근 패치 최적화",
        )
    with c_right:
        st.markdown('<div style="height:1.7rem;"></div>', unsafe_allow_html=True)
        start_clicked = st.button("🚀 이탈 분석 시작", type="primary", width="stretch")

    with st.expander("⚙️ 실행 설정 (모델 · 실험 E1~E4 옵션)"):
        c1, c2, c3 = st.columns(3)
        available_models = [
            m for m in MODEL_CHOICES
            if (m.startswith("gemini-") and (env_str("GEMINI_API_KEY") or env_str("GOOGLE_API_KEY")))
            or (not m.startswith("gemini-") and env_str("ANTHROPIC_API_KEY"))
        ] or MODEL_CHOICES
        model = c1.selectbox("조사 모델 (E1)", available_models)
        desc = c2.radio("도구 description (E2)", ["v2", "v1"], horizontal=True)
        use_reviewer = c3.checkbox("검토 에이전트 사용 (E3)", value=True)
        c4, c5 = st.columns(2)
        effort = c4.selectbox("Claude effort", ["low", "medium", "high"], index=1)
        max_calls = c5.slider("최대 도구 호출 수 (E4)", 4, 20, 15)

    if start_clicked:
        if db.runs_today() >= DAILY_RUN_LIMIT and not is_admin():
            st.error("오늘 실행 한도에 도달했어요. 내일 다시 시도하거나 관리자 비밀번호를 입력해 주세요.")
            return
        cfg = AppConfig(
            investigator_model=model,
            effort=effort,
            tool_description_version=desc,
            use_reviewer=use_reviewer,
            limits=Limits(max_tool_calls=max_calls),
        )
        run_id = db.create_run(
            appid=selected_appid,
            query_text=selected_name,
            focus_note=focus_note,
            config_label=cfg.label(),
            config_json=agent.config_json(cfg),
        )
        st.session_state["run_id"] = run_id
        run_with_status(run_id, cfg)
        st.session_state["goto"] = "실행 상세"
        st.rerun()


# ---------------------------------------------------------------------------
# 2. 실행 상세 (다크 Altair 퍼널 차트 + 리뷰 카드 + 승인 패널 + Trace)
# ---------------------------------------------------------------------------
def render_funnel_chart(funnel: list[dict[str, Any]]) -> None:
    if not funnel:
        return
    ordered = sorted(funnel, key=lambda x: x.get("stage_order", 0))
    rows = []
    for st_item in ordered:
        rows.append({
            "단계": f"{st_item['stage_order']}. {st_item['stage_name']} ({st_item['display_name']})",
            "순서": st_item["stage_order"],
            "달성률(%)": float(st_item["percent"]),
            "구분": "⚠️ 이탈 절벽" if st_item.get("is_cliff") else "정상 진행",
            "api_name": st_item["achievement_api_name"],
            "label_pct": f"{float(st_item['percent']):.1f}%",
        })
    df = pd.DataFrame(rows)

    base = alt.Chart(df).encode(
        x=alt.X(
            "달성률(%):Q",
            scale=alt.Scale(domain=[0, 108]),
            axis=alt.Axis(gridColor="rgba(148,163,184,0.14)", labelColor="#94A3B8", titleColor="#94A3B8"),
        ),
        y=alt.Y(
            "단계:N",
            sort=alt.EncodingSortField(field="순서", order="ascending"),
            title=None,
            axis=alt.Axis(labelColor="#E2E8F0", labelLimit=340, domainColor="rgba(148,163,184,0.2)"),
        ),
    )
    bars = base.mark_bar(cornerRadiusEnd=6, height=24).encode(
        color=alt.Color(
            "구분:N",
            scale=alt.Scale(domain=["정상 진행", "⚠️ 이탈 절벽"], range=["#38BDF8", "#F43F5E"]),
            legend=alt.Legend(orient="top", title=None, labelColor="#CBD5E1"),
        ),
        tooltip=["단계", "api_name", "달성률(%)", "구분"],
    )
    labels = base.mark_text(align="left", dx=7, fontWeight="bold", fontSize=12).encode(
        text="label_pct:N",
        color=alt.value("#F8FAFC"),
    )
    chart = (
        (bars + labels)
        .properties(height=max(230, 44 * len(rows)), background="transparent")
        .configure_view(strokeWidth=0)
    )
    st.altair_chart(chart, width="stretch")


def render_bottleneck_chart(steps: list[dict[str, Any]]) -> None:
    df = pd.DataFrame(steps)
    df["단계"] = df["agent"] + " · " + df["tool_name"].fillna(df["type"])
    agg = df.groupby("단계", as_index=False)["ms"].sum()
    agg["초"] = (agg["ms"] / 1000.0).round(2)

    chart = (
        alt.Chart(agg)
        .mark_bar(cornerRadiusEnd=6, color="#38BDF8")
        .encode(
            x=alt.X("초:Q", title="소요 시간 (초)", axis=alt.Axis(gridColor="rgba(148,163,184,0.14)", labelColor="#94A3B8", titleColor="#94A3B8")),
            y=alt.Y("단계:N", sort="-x", title=None, axis=alt.Axis(labelColor="#E2E8F0", labelLimit=260)),
            tooltip=["단계", "초"],
        )
        .properties(height=max(180, 36 * len(agg)), background="transparent")
        .configure_view(strokeWidth=0)
    )
    st.altair_chart(chart, width="stretch")


def render_approval_panel(run: dict[str, Any], rep: dict[str, Any]) -> None:
    report = json.loads(json.dumps(rep["body"]))
    st.markdown("---")
    st.markdown("### 🙋 사람 검토 및 백로그 승인 (Human-in-the-loop)")

    findings = report.get("dropoff_findings", [])
    low_conf = [f["finding_id"] for f in findings if float(f.get("confidence", 0)) < 0.6]
    low_ev = [f["finding_id"] for f in findings if len(f.get("evidence_review_ids", [])) < 2]
    if low_conf:
        st.warning(f"신뢰도가 0.6 미만인 진단이 있어요 ({', '.join(low_conf)}). 원문 리뷰를 확인하고 수정해 주세요.")
    if low_ev:
        st.warning(f"근거 리뷰가 2건 미만인 진단이 있어요 ({', '.join(low_ev)}).")
    if rep["review_verdict"] in ("fail", "error"):
        st.warning(f"검토 단계 경고: {rep['review_notes']}")
    if not any(s["tool_name"] == "search_existing_issues" and not s["error"] for s in db.list_steps(run["id"])):
        st.info("GitHub 기존 이슈 중복 확인이 생략되었거나 실패했어요 (로컬/미설정 상태).")

    tickets = report.get("proposed_tickets", [])
    edited_tickets: list[dict[str, Any]] = []
    selected_indices: list[int] = []

    with st.form(f"approve_form_{rep['id']}"):
        for i, t in enumerate(tickets):
            with st.container(border=True):
                st.markdown(
                    f"**티켓 #{i + 1}** &nbsp; "
                    + badge_html(t["priority"], "pill-rose" if t["priority"] in ("P0", "P1") else "pill-blue")
                    + " "
                    + badge_html(t["owner_team"], "pill-purple")
                    + " "
                    + badge_html(f"진단 {t.get('related_finding_id', '-')}", "pill"),
                    unsafe_allow_html=True,
                )
                if t.get("duplicate_of"):
                    st.caption(f"⚠️ 기존 이슈 #{t['duplicate_of']}와 중복 의심")
                c0, c1, c2 = st.columns([1.2, 1, 1.3])
                include = c0.checkbox("승인 목록에 포함", value=not bool(t.get("duplicate_of")), key=f"inc_{rep['id']}_{i}")
                prio = c1.selectbox(
                    "우선순위", PRIORITIES,
                    index=PRIORITIES.index(t["priority"]) if t["priority"] in PRIORITIES else 1,
                    key=f"prio_{rep['id']}_{i}",
                )
                team = c2.selectbox(
                    "담당 파트", OWNER_TEAMS,
                    index=OWNER_TEAMS.index(t["owner_team"]) if t["owner_team"] in OWNER_TEAMS else 1,
                    key=f"team_{rep['id']}_{i}",
                )
                title = st.text_input("티켓 제목", value=t["title"], key=f"title_{rep['id']}_{i}")
                plan = st.text_area("개선 액션 플랜", value=t["action_plan"], height=85, key=f"plan_{rep['id']}_{i}")
                ac = st.text_area("수용 기준", value=t["acceptance_criteria"], height=65, key=f"ac_{rep['id']}_{i}")
                edited_tickets.append({
                    **t,
                    "priority": prio,
                    "owner_team": team,
                    "title": title,
                    "action_plan": plan,
                    "acceptance_criteria": ac,
                })
                if include:
                    selected_indices.append(i)

        b1, b2 = st.columns(2)
        approve_btn = b1.form_submit_button("✅ 선택 티켓 승인", type="primary", width="stretch")
        reject_btn = b2.form_submit_button("🚫 전체 거절 (리포트만 보관)", width="stretch")

    if reject_btn:
        db.update_run(run["id"], status="rejected")
        st.rerun()

    if approve_btn:
        report["proposed_tickets"] = edited_tickets
        db.update_report(rep["id"], body_json=json.dumps(report, ensure_ascii=False))
        if not selected_indices:
            st.warning("승인할 티켓을 최소 1개 이상 체크해 주세요.")
            return

        if not is_admin():
            st.success(f"드라이런 완료: 선택된 {len(selected_indices)}건의 티켓을 미리보기로 생성했어요 (실제 GitHub 미등록).")
            for idx in selected_indices:
                tk = edited_tickets[idx]
                with st.expander(f"미리보기: {ticket_issue_title(report, tk)}", expanded=True):
                    st.caption("라벨: " + ", ".join(ticket_issue_labels(report, tk)))
                    st.markdown(ticket_issue_body(report, tk, run))
            d1, d2 = st.columns(2)
            d1.download_button(
                "📥 승인 리포트 Markdown 다운로드",
                data=report_to_markdown(report, run, selected_indices),
                file_name=f"dropoff_report_{report['appid']}_{run['id']}.md",
                mime="text/markdown",
                width="stretch",
            )
            d2.download_button(
                "📥 승인 백로그 CSV 다운로드",
                data=tickets_to_csv(report, selected_indices),
                file_name=f"dropoff_tickets_{report['appid']}_{run['id']}.csv",
                mime="text/csv",
                width="stretch",
            )
            return

        db.update_run(run["id"], status="publishing")
        created_urls: list[dict[str, str]] = []
        failed_msgs: list[str] = []
        for idx in selected_indices:
            tk = edited_tickets[idx]
            title = ticket_issue_title(report, tk)
            body = ticket_issue_body(report, tk, run)
            labels = ticket_issue_labels(report, tk)
            try:
                url = github_client.create_issue(title, body, labels)
                created_urls.append({"title": title, "url": url})
            except github_client.GitHubUnavailable as e:
                failed_msgs.append(f"{title}: {e}")

        if failed_msgs:
            db.update_run(run["id"], status="awaiting_approval")
            st.error("일부 이슈 등록에 실패했어요:\n" + "\n".join(failed_msgs))
            if created_urls:
                db.update_report(rep["id"], published_urls_json=json.dumps(created_urls, ensure_ascii=False))
            return

        db.update_report(rep["id"], published_urls_json=json.dumps(created_urls, ensure_ascii=False))
        db.update_run(run["id"], status="done")
        st.rerun()


def page_detail() -> None:
    runs = db.list_runs(80)
    if not runs:
        st.info("아직 실행 기록이 없어요. '새 분석'에서 Steam 게임을 분석해 보세요.")
        return

    ids = [r["id"] for r in runs]
    cur = st.session_state.get("run_id", ids[0])
    run_id = st.selectbox(
        "실행 기록 전환",
        ids,
        index=ids.index(cur) if cur in ids else 0,
        format_func=lambda i: next(
            f"{r['game_name'] or r['query_text']} · {STATUS_META.get(r['status'], (r['status'],))[0]} · {r['config_label']} ({i})"
            for r in runs
            if r["id"] == i
        ),
    )
    st.session_state["run_id"] = run_id
    run = db.get_run(run_id)
    cfg = agent.config_from_json(run["config_json"])
    rep = db.latest_report(run_id)

    status_label, status_cls = STATUS_META.get(run["status"], (run["status"], "pill"))
    verdict_badge = ""
    if rep and rep.get("review_verdict"):
        v = rep["review_verdict"]
        v_cls = "pill-green" if v == "pass" else ("pill-rose" if v == "fail" else "pill-amber")
        verdict_badge = badge_html(f"검토: {v}", v_cls)

    img_html = f'<img src="{steam_header_img(run["appid"])}" alt="banner" />' if run.get("appid") else ""
    pills_html = " ".join(
        p for p in [
            badge_html(status_label, status_cls),
            verdict_badge,
            badge_html(f"AppID {run['appid'] or '-'}", "pill-blue"),
            badge_html(run["config_label"], "pill"),
            badge_html(f"Run {run_id}", "pill"),
        ] if p
    )
    render_html(
        f"""
        <div class="detail-hero">
            {img_html}
            <div style="flex:1;">
                <div style="font-size:1.45rem; font-weight:800; color:#F8FAFC; margin-bottom:0.4rem;">
                    {html.escape(run['game_name'] or run['query_text'])}
                </div>
                <div class="pill-row">{pills_html}</div>
            </div>
        </div>
        """
    )

    if run["stop_reason"]:
        st.warning(f"중단/실패 사유: {run['stop_reason']}")

    st.markdown(
        f"""
        <div class="kpi-grid">
            <div class="kpi-card"><div class="kpi-label">소요 시간</div><div class="kpi-value">{run['total_ms'] / 1000:.1f}s</div></div>
            <div class="kpi-card"><div class="kpi-label">실행 비용</div><div class="kpi-value">${run['total_cost']:.4f}</div></div>
            <div class="kpi-card"><div class="kpi-label">입력 토큰</div><div class="kpi-value">{run['total_tokens_in']:,}</div></div>
            <div class="kpi-card"><div class="kpi-label">출력 토큰</div><div class="kpi-value">{run['total_tokens_out']:,}</div></div>
            <div class="kpi-card"><div class="kpi-label">도구 호출</div><div class="kpi-value">{run['tool_calls']}회</div></div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if run["status"] in db.RESUMABLE:
        c1, c2 = st.columns(2)
        if c1.button("▶️ 이어서 실행", width="stretch"):
            run_with_status(run_id, cfg)
            st.rerun()
        if run["status"] == "stopped" and c2.button("⏩ 한도 2배로 이어서 실행", width="stretch"):
            lim = cfg.limits
            cfg = replace(
                cfg,
                limits=replace(
                    lim,
                    max_tool_calls=lim.max_tool_calls * 2,
                    max_cost_usd=lim.max_cost_usd * 2,
                    max_seconds=lim.max_seconds * 2,
                ),
            )
            db.update_run(run_id, config_json=agent.config_json(cfg))
            run_with_status(run_id, cfg)
            st.rerun()

    tab_report, tab_trace, tab_facts = st.tabs([
        "📊 진단 리포트 & 승인",
        "🔎 Trace (병목 · 실행 로그)",
        "📦 수집 원천 데이터",
    ])

    with tab_report:
        if not rep:
            st.info("아직 제출된 진단 리포트가 없어요.")
        else:
            r = rep["body"]
            revs_map = db.get_facts(run_id, "review")
            render_html(
                f"""
                <div class="finding-card" style="border-color: rgba(56, 189, 248, 0.35);">
                    <div class="kpi-label" style="margin-bottom: 0.35rem;">핵심 진단 요약</div>
                    <div style="font-size: 0.98rem; line-height: 1.65; color: #F1F5F9;">
                        {html.escape(r['executive_summary'])}
                    </div>
                </div>
                """
            )
            if rep.get("review_notes"):
                with st.expander(f"🧐 검토 에이전트 판정 의견 ({rep['review_verdict']})"):
                    st.write(rep["review_notes"])

            if rep["published_urls"]:
                st.success("실제 등록된 GitHub 이슈:")
                for item in rep["published_urls"]:
                    st.markdown(f"- [{item['title']}]({item['url']})")

            st.markdown("#### 1. 메인 진행 퍼널 (업적 달성률 & 이탈 절벽)")
            render_funnel_chart(r.get("progression_funnel", []))

            st.markdown("#### 2. 이탈 구간별 원인 진단 & 검증된 Steam 리뷰 근거")
            for f in r.get("dropoff_findings", []):
                cause_cls = CAUSE_PILL.get(f["cause_category"], "pill")
                render_html(
                    f"""
                    <div class="finding-card">
                        <div class="finding-header">
                            <div class="finding-title">{html.escape(f['finding_id'])}. {html.escape(f['title'])}</div>
                            <div class="pill-row">
                                {badge_html(f['cause_category'], cause_cls)}
                                {badge_html(f"-{float(f['drop_percent_points']):.1f}%p", "pill-rose")}
                                {badge_html(f"신뢰도 {float(f['confidence']):.2f}", "pill-blue")}
                            </div>
                        </div>
                        <div style="font-size:0.78rem; color:#94A3B8; margin-bottom:0.55rem;">
                            업적 구간: <code>{html.escape(f['from_achievement'])}</code> → <code>{html.escape(f['to_achievement'])}</code>
                        </div>
                        <div style="font-size:0.93rem; line-height:1.65; color:#E2E8F0; margin-bottom:0.75rem;">
                            {html.escape(f['root_cause'])}
                        </div>
                    </div>
                    """
                )
                for q in f.get("evidence_quotes", []):
                    rid = str(q["review_id"])
                    actual = revs_map.get(rid)
                    v_txt = "✅ 실제 수집 원문 검증됨" if actual else "⚠️ 미수집 ID"
                    votes_txt = f" · 도움됨 {actual['votes_up']}표 · {actual['timestamp']}" if actual else ""
                    render_html(
                        f"""
                        <div class="review-quote">
                            <div class="review-meta">
                                Steam 리뷰 <code>{html.escape(rid)}</code> · 플레이타임 <b>{q['playtime_hours']}h</b>{votes_txt} · {v_txt}
                            </div>
                            "{html.escape(q['quote'])}"
                        </div>
                        """
                    )
                    if actual:
                        with st.expander(f"리뷰 {rid} 전체 원문 펼치기"):
                            st.write(actual["text"])

            d1, d2 = st.columns(2)
            d1.download_button(
                "📥 전체 리포트 Markdown 다운로드",
                data=report_to_markdown(r, run),
                file_name=f"dropoff_report_{r['appid']}_{run_id}.md",
                mime="text/markdown",
                width="stretch",
            )
            d2.download_button(
                "📥 제안 백로그 CSV 다운로드",
                data=tickets_to_csv(r),
                file_name=f"dropoff_tickets_{r['appid']}_{run_id}.csv",
                mime="text/csv",
                width="stretch",
            )

            if run["status"] == "awaiting_approval":
                render_approval_panel(run, rep)

    with tab_trace:
        steps = db.list_steps(run_id)
        if not steps:
            st.info("기록된 스텝이 없어요.")
        else:
            st.markdown("#### 단계별 소요 시간 (병목 확인)")
            render_bottleneck_chart(steps)
            st.markdown("#### 실행 스텝 로그")
            for s in steps:
                icon = "🤖" if s["type"] == "llm" else ("✅" if s["type"] == "check" else "🔧")
                label = (
                    f"{s['seq']}. {icon} {s['agent']} · {s['tool_name'] or s['type']} · "
                    f"{s['ms'] / 1000:.2f}s · ${s['cost']:.4f}" + (" ⚠️" if s["error"] else "")
                )
                with st.expander(label):
                    if s["reason"]:
                        st.markdown(f"**호출/판단 이유:** {s['reason']}")
                    st.caption(f"토큰 in {s['tokens_in']:,} / out {s['tokens_out']:,}")
                    if s["input_json"]:
                        st.markdown("입력")
                        st.code(s["input_json"][:4000], language="json")
                    if s["output_json"]:
                        st.markdown("출력")
                        st.code(s["output_json"][:5000], language="json")
                    if s["error"]:
                        st.error(s["error"])

    with tab_facts:
        achs = list(db.get_facts(run_id, "achievement").values())
        revs = list(db.get_facts(run_id, "review").values())
        st.markdown(f"#### 수집된 업적 ({len(achs)}개)")
        if achs:
            achs_sorted = sorted(achs, key=lambda x: x["percent"], reverse=True)
            st.dataframe(achs_sorted, width="stretch", hide_index=True)
        st.markdown(f"#### 수집된 리뷰 ({len(revs)}건)")
        if revs:
            st.dataframe(revs, width="stretch", hide_index=True)


# ---------------------------------------------------------------------------
# 3. 실행 기록 / 4. 평가 결과
# ---------------------------------------------------------------------------
def page_history() -> None:
    st.markdown(
        """
        <div class="hero-banner" style="padding: 1.1rem 1.5rem;">
            <div class="hero-title" style="font-size: 1.4rem;">실행 기록</div>
            <div class="hero-sub" style="margin-bottom: 0;">과거 분석 실행 상태, 비용, 소요 시간 및 체크포인트 이력</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    runs = db.list_runs(200)
    if not runs:
        st.info("아직 실행 기록이 없어요.")
        return
    rows = []
    for r in runs:
        rep = db.latest_report(r["id"])
        findings_n = len(rep["body"].get("dropoff_findings", [])) if rep else 0
        tickets_n = len(rep["body"].get("proposed_tickets", [])) if rep else 0
        rows.append({
            "ID": r["id"],
            "게임": r["game_name"] or r["query_text"],
            "AppID": r["appid"] or "-",
            "상태": STATUS_META.get(r["status"], (r["status"],))[0],
            "이탈 진단": findings_n,
            "제안 티켓": tickets_n,
            "설정": r["config_label"],
            "비용($)": round(r["total_cost"], 4),
            "시간(초)": round(r["total_ms"] / 1000, 1),
            "도구 호출": r["tool_calls"],
        })
    st.dataframe(rows, width="stretch", hide_index=True)


def page_eval() -> None:
    st.markdown(
        """
        <div class="hero-banner" style="padding: 1.1rem 1.5rem;">
            <div class="hero-title" style="font-size: 1.4rem;">실험 & 평가 결과 (E1~E4)</div>
            <div class="hero-sub" style="margin-bottom: 0;">실제 Steam 게임 10종 스냅샷 × 세팅 5종(50회) 성능 비교표 및 실패 사례 분석</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    t1, t2 = st.tabs(["📊 세팅 비교표 (eval/results.md)", "🔬 실패 사례 & 개선 기록 (eval/failure_log.md)"])
    with t1:
        p = ROOT / "eval" / "results.md"
        if p.exists():
            st.markdown(p.read_text(encoding="utf-8"))
        else:
            st.info("아직 평가 결과가 없어요. `python -m eval.run_eval --configs base`로 실행해 주세요.")
    with t2:
        p2 = ROOT / "eval" / "failure_log.md"
        if p2.exists():
            st.markdown(p2.read_text(encoding="utf-8"))
        else:
            st.info("아직 실패 분석 기록이 없어요.")


{
    "새 분석": page_new,
    "실행 상세": page_detail,
    "실행 기록": page_history,
    "평가 결과": page_eval,
}[page]()
