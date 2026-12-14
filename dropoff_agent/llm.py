"""모델 제공자 계층: Gemini(Google)와 Claude(Anthropic)를 공통 인터페이스로 통합.

에이전트 루프(agent.py)는 이 인터페이스만 호출한다.
- 대화 이력(history)은 제공자 형식의 JSON 리스트로 저장(체크포인트 재개용).
- 429(retryDelay 파싱 + PerDay 즉시 중단)·5xx 재시도 및 재시도 횟수 기록.
- structured(): JSON 스키마 강제 구조화 출력 (검토 에이전트, 리포트 필드 복구).
"""
from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from .config import FALLBACK_MODELS, GEMINI_FREE_TIER, anthropic_cost, gemini_cost


class LLMError(Exception):
    """재시도 후에도 실패한 API 오류 (체크포인트 유지 후 stopped)."""


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class Turn:
    stop: str  # "tool_use" | "end" | "refusal" | "max_tokens" | "pause" | "malformed"
    text: str
    tool_calls: list[ToolCall]
    raw: Any
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost: float = 0.0
    retries: int = 0


@dataclass
class Usage:
    model: str
    tokens_in: int
    tokens_out: int
    cost: float
    retries: int = 0


def provider_for(model: str) -> "Provider":
    return GeminiProvider() if model.startswith("gemini-") else AnthropicProvider()


class Provider:
    name = "base"

    def start(self, text: str) -> list[dict[str, Any]]:
        raise NotImplementedError

    def step(
        self,
        model: str,
        system: str,
        history: list[dict[str, Any]],
        specs: list[dict[str, Any]],
        effort: str,
    ) -> Turn:
        raise NotImplementedError

    def append_assistant(self, history: list[dict[str, Any]], turn: Turn) -> None:
        raise NotImplementedError

    def pending_tool_calls(self, history: list[dict[str, Any]]) -> list[ToolCall] | None:
        raise NotImplementedError

    def append_tool_results(
        self,
        history: list[dict[str, Any]],
        results: list[tuple[ToolCall, dict[str, Any], bool]],
    ) -> None:
        raise NotImplementedError

    def append_user_text(self, history: list[dict[str, Any]], text: str) -> None:
        raise NotImplementedError

    def structured(
        self,
        model: str,
        system: str,
        text: str,
        schema: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, Usage]:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# Anthropic (Claude)
# ---------------------------------------------------------------------------
_anthropic_client = None


def anthropic_client():
    global _anthropic_client
    if _anthropic_client is None:
        import anthropic

        _anthropic_client = anthropic.Anthropic()
    return _anthropic_client


def _claude_tokens_in(usage) -> int:
    return sum(
        (getattr(usage, k, 0) or 0)
        for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    )


class AnthropicProvider(Provider):
    name = "anthropic"

    @staticmethod
    def _create(model: str, **kw: Any):
        if model in FALLBACK_MODELS:
            return anthropic_client().beta.messages.create(
                model=model,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                **kw,
            )
        return anthropic_client().messages.create(model=model, **kw)

    @staticmethod
    def _tools(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{**s, "strict": True} for s in specs]

    def start(self, text: str) -> list[dict[str, Any]]:
        return [{"role": "user", "content": text}]

    def step(self, model, system, history, specs, effort):
        import anthropic

        try:
            resp = self._create(
                model,
                max_tokens=16000,
                system=system,
                tools=self._tools(specs),
                messages=history,
                output_config={"effort": effort},
                cache_control={"type": "ephemeral"},
            )
        except (anthropic.APIError, TypeError, ValueError) as e:
            raise LLMError(f"{e.__class__.__name__}: {e}") from e

        stop = {
            "tool_use": "tool_use",
            "end_turn": "end",
            "refusal": "refusal",
            "max_tokens": "max_tokens",
            "pause_turn": "pause",
        }.get(resp.stop_reason, "end")
        calls = [ToolCall(b.id, b.name, b.input) for b in resp.content if b.type == "tool_use"]
        if calls and stop == "end":
            stop = "tool_use"
        return Turn(
            stop=stop,
            text=" ".join(b.text for b in resp.content if b.type == "text").strip(),
            tool_calls=calls,
            raw=[b.model_dump(exclude_none=True) for b in resp.content],
            model=resp.model,
            tokens_in=_claude_tokens_in(resp.usage),
            tokens_out=resp.usage.output_tokens,
            cost=anthropic_cost(resp.model, resp.usage),
        )

    def append_assistant(self, history, turn):
        history.append({"role": "assistant", "content": turn.raw})

    def pending_tool_calls(self, history):
        if not history or history[-1]["role"] != "assistant":
            return None
        return [
            ToolCall(b["id"], b["name"], b["input"])
            for b in history[-1]["content"]
            if b.get("type") == "tool_use"
        ]

    def append_tool_results(self, history, results):
        history.append({
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": c.id,
                    "content": json.dumps(out, ensure_ascii=False),
                    "is_error": is_err,
                }
                for c, out, is_err in results
            ],
        })

    def append_user_text(self, history, text):
        history.append({"role": "user", "content": text})

    def structured(self, model, system, text, schema):
        import anthropic

        try:
            resp = anthropic_client().messages.create(
                model=model,
                max_tokens=8000,
                system=system,
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
                messages=[{"role": "user", "content": text}],
            )
        except (anthropic.APIError, TypeError, ValueError) as e:
            raise LLMError(f"{e.__class__.__name__}: {e}") from e
        usage = Usage(
            resp.model,
            _claude_tokens_in(resp.usage),
            resp.usage.output_tokens,
            anthropic_cost(resp.model, resp.usage),
        )
        if resp.stop_reason in ("refusal", "max_tokens"):
            return None, usage
        return json.loads(next(b.text for b in resp.content if b.type == "text")), usage


# ---------------------------------------------------------------------------
# Google (Gemini via google-genai)
# ---------------------------------------------------------------------------
_gemini_client = None


def gemini_client():
    global _gemini_client
    if _gemini_client is None:
        from google import genai

        _gemini_client = genai.Client()
    return _gemini_client


_RETRYABLE = {429, 500, 502, 503, 504}


class GeminiProvider(Provider):
    name = "gemini"
    last_retries = 0

    @classmethod
    def _call(cls, **kw: Any):
        from google.genai import errors

        last = None
        for attempt in range(4):
            cls.last_retries = attempt
            try:
                return gemini_client().models.generate_content(**kw)
            except errors.APIError as e:
                last = e
                if "PerDay" in str(e):
                    raise LLMError(
                        "Gemini 무료 등급 일일 요청 한도를 모두 썼어요. 한도 초기화 후 '이어서 실행'해 주세요."
                    ) from e
                if getattr(e, "code", None) not in _RETRYABLE or attempt == 3:
                    break
                time.sleep(cls._retry_wait(e, attempt))
            except Exception as e:
                last = e
                if attempt == 3:
                    break
                time.sleep(min(15.0, 2.0 * (2 ** attempt)))
        raise LLMError(f"Gemini {getattr(last, 'code', '')}: {last}")

    @staticmethod
    def _retry_wait(e: Exception, attempt: int) -> float:
        m = re.search(r"retryDelay['\"]?\s*:\s*['\"](\d+(?:\.\d+)?)s", str(e))
        if m:
            return min(60.0, float(m.group(1)) + 1.0)
        return min(30.0, 4.0 * (2 ** attempt))

    @staticmethod
    def _usage(resp) -> tuple[int, int]:
        u = resp.usage_metadata
        if u is None:
            return 0, 0
        out = (u.candidates_token_count or 0) + (u.thoughts_token_count or 0)
        return u.prompt_token_count or 0, out

    def start(self, text: str) -> list[dict[str, Any]]:
        return [{"role": "user", "parts": [{"text": text}]}]

    def step(self, model, system, history, specs, effort):
        from google.genai import types

        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(
                            name=s["name"],
                            description=s["description"],
                            parameters_json_schema=s["input_schema"],
                        )
                        for s in specs
                    ]
                )
            ],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            max_output_tokens=16000,
        )
        resp = self._call(
            model=model,
            contents=[types.Content.model_validate(h) for h in history],
            config=config,
        )
        tin, tout = self._usage(resp)
        cost = 0.0 if GEMINI_FREE_TIER else gemini_cost(model, tin, tout)

        cand = resp.candidates[0] if resp.candidates else None
        reason = cand.finish_reason.name if cand and cand.finish_reason else "BLOCKED"
        content = cand.content if cand else None
        parts = (content.parts or []) if content else []
        calls = [
            ToolCall(
                p.function_call.id or f"call_{uuid.uuid4().hex[:8]}",
                p.function_call.name,
                dict(p.function_call.args or {}),
            )
            for p in parts
            if p.function_call
        ]

        raw = None
        if content is not None:
            raw = content.model_dump(mode="json", exclude_none=True)
            i = 0
            for p in raw.get("parts", []):
                if "function_call" in p:
                    p["function_call"]["id"] = calls[i].id
                    i += 1

        if reason in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION", "BLOCKED"):
            stop = "refusal"
        elif reason == "MAX_TOKENS":
            stop = "max_tokens"
        elif reason in ("MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL", "MALFORMED_RESPONSE"):
            stop = "malformed"
        else:
            stop = "tool_use" if calls else "end"

        text = " ".join(p.text for p in parts if p.text and not p.thought).strip()
        return Turn(
            stop=stop,
            text=text,
            tool_calls=calls,
            raw=raw,
            model=model,
            tokens_in=tin,
            tokens_out=tout,
            cost=cost,
            retries=GeminiProvider.last_retries,
        )

    def append_assistant(self, history, turn):
        history.append(turn.raw or {"role": "model", "parts": [{"text": turn.text or "(빈 응답)"}]})

    def pending_tool_calls(self, history):
        if not history or history[-1].get("role") != "model":
            return None
        return [
            ToolCall(p["function_call"]["id"], p["function_call"]["name"], p["function_call"].get("args") or {})
            for p in history[-1].get("parts", [])
            if "function_call" in p
        ]

    def append_tool_results(self, history, results):
        history.append({
            "role": "user",
            "parts": [
                {"function_response": {"id": c.id, "name": c.name, "response": out}}
                for c, out, _ in results
            ],
        })

    def append_user_text(self, history, text):
        if history and history[-1].get("role") == "user":
            history[-1].setdefault("parts", []).append({"text": text})
        else:
            history.append({"role": "user", "parts": [{"text": text}]})

    def structured(self, model, system, text, schema):
        from google.genai import types

        resp = self._call(
            model=model,
            contents=text,
            config=types.GenerateContentConfig(
                system_instruction=system,
                response_mime_type="application/json",
                response_json_schema=schema,
                max_output_tokens=8000,
            ),
        )
        tin, tout = self._usage(resp)
        cost = 0.0 if GEMINI_FREE_TIER else gemini_cost(model, tin, tout)
        usage = Usage(model, tin, tout, cost, retries=GeminiProvider.last_retries)
        try:
            return json.loads(resp.text), usage
        except (TypeError, ValueError):
            return None, usage
