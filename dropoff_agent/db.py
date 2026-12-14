"""SQLite 실행 상태, Trace, 수집 근거(환각 검증용), 리포트 저장소 (PRD 5.2)."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import uuid
from contextlib import contextmanager
from typing import Any

from .config import DB_PATH

RESUMABLE = ("queued", "fetching_base", "investigating", "reviewing", "stopped")

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    appid INTEGER,
    game_name TEXT DEFAULT '',
    query_text TEXT DEFAULT '',
    focus_note TEXT DEFAULT '',
    status TEXT NOT NULL,
    config_label TEXT DEFAULT '',
    config_json TEXT DEFAULT '',
    scenario_id TEXT DEFAULT '',
    base_data_json TEXT,
    messages_json TEXT,
    total_tokens_in INTEGER DEFAULT 0,
    total_tokens_out INTEGER DEFAULT 0,
    total_cost REAL DEFAULT 0.0,
    total_ms REAL DEFAULT 0.0,
    tool_calls INTEGER DEFAULT 0,
    report_retries INTEGER DEFAULT 0,
    review_rounds INTEGER DEFAULT 0,
    stop_reason TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    agent TEXT NOT NULL,
    type TEXT NOT NULL,
    tool_name TEXT,
    reason TEXT,
    input_json TEXT,
    output_json TEXT,
    tokens_in INTEGER DEFAULT 0,
    tokens_out INTEGER DEFAULT 0,
    cost REAL DEFAULT 0.0,
    ms REAL DEFAULT 0.0,
    error TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS collected_facts (
    run_id TEXT NOT NULL,
    fact_type TEXT NOT NULL,
    fact_key TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, fact_type, fact_key)
);

CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    body_json TEXT NOT NULL,
    review_verdict TEXT,
    review_notes TEXT,
    published_urls_json TEXT,
    created_at TEXT NOT NULL
);
"""


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB_PATH), timeout=30)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init_db() -> None:
    with _conn() as con:
        con.executescript(SCHEMA)


init_db()


def create_run(
    appid: int | None,
    query_text: str,
    focus_note: str,
    config_label: str,
    config_json: str,
    scenario_id: str = "",
) -> str:
    run_id = uuid.uuid4().hex[:12]
    with _conn() as con:
        con.execute(
            """INSERT INTO runs
               (id, appid, query_text, focus_note, status, config_label, config_json, scenario_id, created_at)
               VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?)""",
            (run_id, appid, query_text, focus_note, config_label, config_json, scenario_id, _now()),
        )
    return run_id


def get_run(run_id: str) -> dict[str, Any] | None:
    with _conn() as con:
        row = con.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    return dict(row) if row else None


def list_runs(limit: int = 100) -> list[dict[str, Any]]:
    with _conn() as con:
        rows = con.execute("SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def runs_today() -> int:
    """웹 UI에서 오늘 실행된 건수만 집계 (eval 배치 실행 제외)."""
    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    with _conn() as con:
        row = con.execute(
            "SELECT COUNT(*) AS c FROM runs WHERE created_at LIKE ? AND COALESCE(scenario_id, '') = ''",
            (f"{today}%",),
        ).fetchone()
    return int(row["c"]) if row else 0


def update_run(run_id: str, **fields: Any) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    vals = list(fields.values()) + [run_id]
    with _conn() as con:
        con.execute(f"UPDATE runs SET {cols} WHERE id = ?", vals)


def add_metrics(
    run_id: str,
    tokens_in: int = 0,
    tokens_out: int = 0,
    cost: float = 0.0,
    ms: float = 0.0,
    tool_calls: int = 0,
) -> None:
    with _conn() as con:
        con.execute(
            """UPDATE runs
               SET total_tokens_in = total_tokens_in + ?,
                   total_tokens_out = total_tokens_out + ?,
                   total_cost = total_cost + ?,
                   total_ms = total_ms + ?,
                   tool_calls = tool_calls + ?
               WHERE id = ?""",
            (tokens_in, tokens_out, cost, ms, tool_calls, run_id),
        )


def save_messages(run_id: str, history: list[dict[str, Any]]) -> None:
    update_run(run_id, messages_json=json.dumps(history, ensure_ascii=False))


def load_messages(run_id: str) -> list[dict[str, Any]]:
    r = get_run(run_id)
    if not r or not r.get("messages_json"):
        return []
    return json.loads(r["messages_json"])


def add_step(
    run_id: str,
    agent: str,
    type_: str,
    tool_name: str | None = None,
    reason: str | None = None,
    input_: Any = None,
    output: Any = None,
    tokens_in: int = 0,
    tokens_out: int = 0,
    cost: float = 0.0,
    ms: float = 0.0,
    error: str | None = None,
) -> int:
    with _conn() as con:
        row = con.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM steps WHERE run_id = ?", (run_id,)).fetchone()
        seq = int(row["m"]) + 1
        in_str = json.dumps(input_, ensure_ascii=False) if input_ is not None else None
        out_str = json.dumps(output, ensure_ascii=False) if output is not None else None
        con.execute(
            """INSERT INTO steps
               (run_id, seq, agent, type, tool_name, reason, input_json, output_json,
                tokens_in, tokens_out, cost, ms, error, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (run_id, seq, agent, type_, tool_name, reason, in_str, out_str,
             tokens_in, tokens_out, cost, ms, error, _now()),
        )
    return seq


def list_steps(run_id: str) -> list[dict[str, Any]]:
    with _conn() as con:
        rows = con.execute("SELECT * FROM steps WHERE run_id = ? ORDER BY seq ASC", (run_id,)).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# 수집된 사실(업적·리뷰) 저장 — 결정적 환각 검증기용
# ---------------------------------------------------------------------------
def add_facts(run_id: str, fact_type: str, items: list[tuple[str, dict[str, Any]]]) -> None:
    if not items:
        return
    with _conn() as con:
        con.executemany(
            """INSERT OR REPLACE INTO collected_facts (run_id, fact_type, fact_key, payload_json)
               VALUES (?, ?, ?, ?)""",
            [(run_id, fact_type, key, json.dumps(payload, ensure_ascii=False)) for key, payload in items],
        )


def get_facts(run_id: str, fact_type: str) -> dict[str, dict[str, Any]]:
    with _conn() as con:
        rows = con.execute(
            "SELECT fact_key, payload_json FROM collected_facts WHERE run_id = ? AND fact_type = ?",
            (run_id, fact_type),
        ).fetchall()
    return {r["fact_key"]: json.loads(r["payload_json"]) for r in rows}


# ---------------------------------------------------------------------------
# 리포트 저장
# ---------------------------------------------------------------------------
def save_report(run_id: str, body: dict[str, Any]) -> str:
    report_id = uuid.uuid4().hex[:10]
    with _conn() as con:
        con.execute(
            "INSERT INTO reports (id, run_id, body_json, created_at) VALUES (?, ?, ?, ?)",
            (report_id, run_id, json.dumps(body, ensure_ascii=False), _now()),
        )
    return report_id


def latest_report(run_id: str) -> dict[str, Any] | None:
    with _conn() as con:
        row = con.execute(
            "SELECT * FROM reports WHERE run_id = ? ORDER BY created_at DESC LIMIT 1",
            (run_id,),
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    d["body"] = json.loads(d["body_json"])
    d["published_urls"] = json.loads(d["published_urls_json"]) if d.get("published_urls_json") else []
    return d


def update_report(report_id: str, **fields: Any) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    vals = list(fields.values()) + [report_id]
    with _conn() as con:
        con.execute(f"UPDATE reports SET {cols} WHERE id = ?", vals)
