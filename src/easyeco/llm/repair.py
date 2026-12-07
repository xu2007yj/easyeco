"""Plain-text JSON extraction and Pydantic v2 repair middleware."""

from __future__ import annotations

import json
import re
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from easyeco.core.dsl import EcoPlan
from easyeco.core.exceptions import InvalidInputError
from easyeco.llm.adapter import LlmAdapter, LlmMessage, LlmResponse, ResolvedProvider

__all__ = [
    "JsonRepairMiddleware",
    "PlanRepairResult",
    "extract_json_text",
]

ModelT = TypeVar("ModelT", bound=BaseModel)

_THINK_TAG_RE = re.compile(r"<(?:think|thought)>.*?</(?:think|thought)>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*\n?(.*?)```", re.DOTALL)
_FORBIDDEN_PLAN_OPS = frozenset(
    {
        "DELETE_COMPONENT",
        "REMOVE_COMPONENT",
        "MOVE_COMPONENT",
        "MERGE_NETS",
        "SHORT_NETS",
        "CONNECT_NETS",
        "EDIT_RAW_FILE",
    }
)


def _find_balanced_json_objects(text: str) -> list[str]:
    candidates: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        if text[i] != "{":
            i += 1
            continue
        depth = 0
        in_str = False
        escaped = False
        j = i
        while j < n:
            ch = text[j]
            if in_str:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        candidates.append(text[i : j + 1])
                        i = j
                        break
            j += 1
        i += 1
    return candidates


def extract_json_text(raw_text: str) -> str:
    """Extract a JSON object string from raw model output (handling think tags, fences, prose)."""
    cleaned = _THINK_TAG_RE.sub("", raw_text).strip()
    if not cleaned:
        raise InvalidInputError("LLM returned empty response when JSON object was expected")

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return cleaned
    except json.JSONDecodeError:
        pass

    for block in reversed(_CODE_FENCE_RE.findall(cleaned)):
        cand = block.strip()
        if not cand:
            continue
        try:
            parsed = json.loads(cand)
            if isinstance(parsed, dict):
                return cand
        except json.JSONDecodeError:
            for obj in reversed(_find_balanced_json_objects(cand)):
                try:
                    parsed_obj = json.loads(obj)
                    if isinstance(parsed_obj, dict):
                        return obj
                except json.JSONDecodeError:
                    continue

    for obj in reversed(_find_balanced_json_objects(cleaned)):
        try:
            parsed_obj = json.loads(obj)
            if isinstance(parsed_obj, dict):
                return obj
        except json.JSONDecodeError:
            continue

    raise InvalidInputError(
        f"Failed to extract valid JSON object from LLM output: {cleaned[:240]!r}"
    )


def _format_validation_error(exc: ValidationError) -> str:
    lines: list[str] = []
    for err in exc.errors()[:8]:
        loc = ".".join(str(part) for part in err.get("loc", ())) or "<root>"
        lines.append(f"- {loc}: {err.get('msg')}")
    return "\n".join(lines)


class PlanRepairResult(BaseModel):
    """Outcome from JSON extraction + schema validation/repair loop."""

    model_config = {"arbitrary_types_allowed": True}

    plan: EcoPlan
    attempts: int
    repaired: bool
    responses: list[LlmResponse]
    repair_errors: list[str] = []
    total_latency_ms: int = 0
    total_tokens: int = 0


class JsonRepairMiddleware:
    """Validates plain-text LLM output against Pydantic v2 schema with bounded repair turns."""

    def __init__(self, *, max_repairs: int = 2) -> None:
        self.max_repairs = max(0, int(max_repairs))

    def generate_plan(
        self,
        adapter: LlmAdapter,
        provider: ResolvedProvider,
        messages: Sequence[LlmMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int | None = None,
    ) -> PlanRepairResult:
        """Query `adapter`, validate as `EcoPlan`, and send exact schema errors for repair."""
        convo: list[LlmMessage] = list(messages)
        responses: list[LlmResponse] = []
        repair_errors: list[str] = []
        last_raw_plan: dict[str, Any] | None = None

        for attempt in range(1, self.max_repairs + 2):
            resp = adapter.chat(
                provider,
                convo,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            responses.append(resp)

            try:
                json_str = extract_json_text(resp.content)
                data = json.loads(json_str)
                if isinstance(data, dict):
                    last_raw_plan = data
                    ops_raw = data.get("operations")
                    is_refusal = bool(data.get("safety_refusal"))
                    if isinstance(ops_raw, list) and not is_refusal:
                        if len(ops_raw) == 0 or any(
                            isinstance(item, dict)
                            and str(item.get("op") or "").upper() in _FORBIDDEN_PLAN_OPS
                            for item in ops_raw
                        ):
                            repair_errors.append("Plan contains forbidden or empty operations requiring SafetyGate evaluation")
                            break
                plan = EcoPlan.model_validate(data)
                return PlanRepairResult(
                    plan=plan,
                    attempts=attempt,
                    repaired=(attempt > 1),
                    responses=responses,
                    repair_errors=repair_errors,
                    total_latency_ms=sum(r.latency_ms for r in responses),
                    total_tokens=sum(r.total_tokens for r in responses),
                )
            except (InvalidInputError, json.JSONDecodeError, ValidationError) as exc:
                if isinstance(exc, ValidationError):
                    err_summary = f"Schema validation error:\n{_format_validation_error(exc)}"
                elif isinstance(exc, json.JSONDecodeError):
                    err_summary = f"JSON parse error: {exc}"
                else:
                    err_summary = str(exc)
                repair_errors.append(err_summary)

                if attempt > self.max_repairs:
                    break

                convo.append(LlmMessage(role="assistant", content=resp.content))
                convo.append(
                    LlmMessage(
                        role="user",
                        content=(
                            "Your previous output could not be validated against the required EcoPlan JSON schema.\n"
                            f"{err_summary}\n\n"
                            "Return ONLY a single valid JSON object matching EcoPlan with no extra keys or commentary."
                        ),
                    )
                )

        raise InvalidInputError(
            f"LLM output failed EcoPlan JSON validation after {len(responses)} attempt(s): "
            + " | ".join(repair_errors),
            details={
                "raw_plan": last_raw_plan,
                "responses": responses,
                "raw_text": responses[-1].content if responses else "",
            },
        )
