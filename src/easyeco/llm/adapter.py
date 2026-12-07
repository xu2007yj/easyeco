"""Vendor-agnostic multi-provider LLM client adapter (OpenAI-compat, Anthropic, Gemini)."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any, Literal, Sequence

import httpx
import yaml
from pydantic import BaseModel, Field

from easyeco.core.exceptions import EasyECOError, InvalidInputError

__all__ = [
    "LlmAdapter",
    "LlmMessage",
    "LlmResponse",
    "ProviderConfig",
    "ProviderRegistry",
    "ResolvedProvider",
    "load_dotenv_if_present",
]

_SECRET_MASK_RE = re.compile(r"(Bearer\s+|key=|x-api-key['\"]?\s*:\s*['\"]?)([^\s&'\"]+)", re.IGNORECASE)


def _redact_secrets(text: str, known_secrets: Sequence[str] = ()) -> str:
    masked = _SECRET_MASK_RE.sub(r"\1[REDACTED]", text)
    for sec in known_secrets:
        if sec and len(sec) >= 6 and sec in masked:
            masked = masked.replace(sec, "[REDACTED]")
    return masked


def load_dotenv_if_present(env_path: Path | str | None = None) -> Path | None:
    """Load key=value pairs from `.env` using `setdefault` without touching existing env vars."""
    candidates: list[Path] = []
    if env_path is not None:
        candidates.append(Path(env_path))
    else:
        candidates.extend(
            [
                Path.cwd() / ".env",
                Path(__file__).resolve().parents[3] / ".env",
            ]
        )
    for cand in candidates:
        if not cand.is_file():
            continue
        for raw_line in cand.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
                val = val[1:-1]
            if key:
                os.environ.setdefault(key, val)
        return cand
    return None


class ProviderConfig(BaseModel):
    """Static definition of a single LLM vendor endpoint from `providers.yaml`."""

    vendor: str
    protocol: Literal["openai_compat", "anthropic", "gemini"] = "openai_compat"
    base_url: str
    base_url_env: str | None = None
    api_key_env: str
    default_model: str
    supports_json_mode: bool = False


class ResolvedProvider(BaseModel):
    """Runtime-resolved provider settings including secret API key & target model."""

    vendor: str
    protocol: Literal["openai_compat", "anthropic", "gemini"]
    base_url: str
    api_key: str
    model: str
    supports_json_mode: bool = False


class LlmMessage(BaseModel):
    """Normalized chat message across all supported protocols."""

    role: Literal["system", "user", "assistant"]
    content: str


class LlmResponse(BaseModel):
    """Normalized response + exact audit metadata returned by an upstream LLM."""

    vendor: str
    requested_model: str
    model: str
    content: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: int = 0
    finish_reason: str | None = None
    raw_id: str | None = None


class ProviderRegistry:
    """Loads `providers.yaml` and resolves configured vendor credentials safely."""

    def __init__(self, providers: dict[str, ProviderConfig], default_vendor: str = "xiaomi") -> None:
        self.providers = {k.lower(): v for k, v in providers.items()}
        self.default_vendor = default_vendor.lower()

    @classmethod
    def from_yaml(cls, path: Path | str | None = None) -> ProviderRegistry:
        target = (
            Path(path)
            if path is not None
            else Path(__file__).resolve().parents[3] / "providers.yaml"
        )
        if not target.is_file():
            raise InvalidInputError(f"providers.yaml not found at: {target}")
        data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
        raw_providers = data.get("providers") or {}
        parsed = {
            name: ProviderConfig(vendor=cfg.get("vendor", name), **cfg)
            if "vendor" not in cfg
            else ProviderConfig(**cfg)
            for name, cfg in raw_providers.items()
        }
        return cls(parsed, default_vendor=str(data.get("default_vendor") or "xiaomi"))

    def list_vendors(self) -> list[str]:
        return sorted(self.providers.keys())

    def configured_vendors(self) -> list[str]:
        load_dotenv_if_present()
        return [
            name
            for name, cfg in sorted(self.providers.items())
            if cfg.vendor == "ollama" or bool(os.environ.get(cfg.api_key_env, "").strip())
        ]

    def resolve(
        self,
        vendor: str | None = None,
        *,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
    ) -> ResolvedProvider:
        load_dotenv_if_present()
        chosen = (vendor or "").strip().lower()
        if not chosen:
            avail = self.configured_vendors()
            if self.default_vendor in avail:
                chosen = self.default_vendor
            elif avail:
                chosen = avail[0]
            else:
                chosen = self.default_vendor

        cfg = self.providers.get(chosen)
        if cfg is None:
            raise InvalidInputError(
                f"Unknown LLM vendor '{chosen}'. Configured specs: {', '.join(self.list_vendors())}"
            )

        resolved_url = (
            (base_url or "").strip()
            or (os.environ.get(cfg.base_url_env, "").strip() if cfg.base_url_env else "")
            or cfg.base_url
        ).rstrip("/")

        resolved_key = (api_key or "").strip() or os.environ.get(cfg.api_key_env, "").strip()
        if not resolved_key:
            if cfg.vendor == "ollama":
                resolved_key = "ollama"
            else:
                raise InvalidInputError(
                    f"Missing API key for vendor '{cfg.vendor}': set environment variable {cfg.api_key_env} or add it to .env."
                )

        resolved_model = (model or "").strip() or cfg.default_model
        return ResolvedProvider(
            vendor=cfg.vendor,
            protocol=cfg.protocol,
            base_url=resolved_url,
            api_key=resolved_key,
            model=resolved_model,
            supports_json_mode=cfg.supports_json_mode,
        )


class LlmAdapter:
    """Stateless HTTP chat completion adapter across OpenAI-compat, Anthropic, and Gemini."""

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        timeout_s: float = 60.0,
        max_transport_retries: int = 2,
    ) -> None:
        self._external_client = client
        self._timeout_s = timeout_s
        self._max_transport_retries = max(0, int(max_transport_retries))

    def chat(
        self,
        provider: ResolvedProvider,
        messages: Sequence[LlmMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 2048,
    ) -> LlmResponse:
        """Execute a single chat completion against `provider` and return normalized telemetry."""
        t0 = time.perf_counter()
        url, headers, payload = self._build_request(
            provider, messages, temperature=temperature, max_tokens=max_tokens
        )

        own_client = self._external_client is None
        retries = self._max_transport_retries if own_client else 0
        data: dict[str, Any] | None = None
        for attempt in range(retries + 1):
            client = self._external_client or httpx.Client(timeout=self._timeout_s)
            try:
                resp = client.post(url, headers=headers, json=payload)
                if resp.status_code in (429, 502, 503, 504) and attempt < retries:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                if resp.status_code >= 400:
                    body_preview = _redact_secrets(resp.text[:500], [provider.api_key])
                    raise EasyECOError(
                        f"LLM API error from vendor '{provider.vendor}' (HTTP {resp.status_code}): {body_preview}",
                    )
                data = resp.json()
                break
            except httpx.HTTPError as exc:
                if attempt < retries:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                msg = _redact_secrets(str(exc), [provider.api_key])
                raise EasyECOError(
                    f"Network/HTTP error calling LLM vendor '{provider.vendor}': {msg}",
                ) from exc
            finally:
                if own_client:
                    client.close()

        assert data is not None
        latency_ms = max(1, int(round((time.perf_counter() - t0) * 1000)))
        return self._parse_response(provider, data, latency_ms)

    def _build_request(
        self,
        provider: ResolvedProvider,
        messages: Sequence[LlmMessage],
        *,
        temperature: float,
        max_tokens: int,
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        if provider.protocol == "openai_compat":
            url = f"{provider.base_url}/chat/completions"
            headers = {
                "Authorization": f"Bearer {provider.api_key}",
                "Content-Type": "application/json",
            }
            payload: dict[str, Any] = {
                "model": provider.model,
                "messages": [{"role": m.role, "content": m.content} for m in messages],
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            return url, headers, payload

        if provider.protocol == "anthropic":
            url = f"{provider.base_url}/messages"
            headers = {
                "x-api-key": provider.api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            }
            sys_parts = [m.content for m in messages if m.role == "system"]
            non_sys = [{"role": m.role, "content": m.content} for m in messages if m.role != "system"]
            payload = {
                "model": provider.model,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "messages": non_sys,
            }
            if sys_parts:
                payload["system"] = "\n\n".join(sys_parts)
            return url, headers, payload

        if provider.protocol == "gemini":
            url = f"{provider.base_url}/models/{provider.model}:generateContent?key={provider.api_key}"
            headers = {"Content-Type": "application/json"}
            sys_parts = [m.content for m in messages if m.role == "system"]
            contents = [
                {
                    "role": "model" if m.role == "assistant" else "user",
                    "parts": [{"text": m.content}],
                }
                for m in messages
                if m.role != "system"
            ]
            payload = {
                "contents": contents,
                "generationConfig": {
                    "temperature": temperature,
                    "maxOutputTokens": max_tokens,
                },
            }
            if sys_parts:
                payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(sys_parts)}]}
            return url, headers, payload

        raise InvalidInputError(f"Unsupported LLM protocol: {provider.protocol}")

    def _parse_response(
        self,
        provider: ResolvedProvider,
        data: dict[str, Any],
        latency_ms: int,
    ) -> LlmResponse:
        if provider.protocol == "openai_compat":
            choices = data.get("choices") or []
            if not choices:
                raise EasyECOError(
                    f"Empty choices in response from vendor '{provider.vendor}'",
                )
            msg = choices[0].get("message") or {}
            content = msg.get("content")
            if not isinstance(content, str) or not content.strip():
                content = str(msg.get("reasoning_content") or "")
            usage = data.get("usage") or {}
            pt = int(usage.get("prompt_tokens") or 0)
            ct = int(usage.get("completion_tokens") or 0)
            tt = int(usage.get("total_tokens") or (pt + ct))
            return LlmResponse(
                vendor=provider.vendor,
                requested_model=provider.model,
                model=str(data.get("model") or provider.model),
                content=content.strip(),
                prompt_tokens=pt,
                completion_tokens=ct,
                total_tokens=tt,
                latency_ms=latency_ms,
                finish_reason=choices[0].get("finish_reason"),
                raw_id=data.get("id"),
            )

        if provider.protocol == "anthropic":
            blocks = data.get("content") or []
            texts = [str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
            usage = data.get("usage") or {}
            pt = int(usage.get("input_tokens") or 0)
            ct = int(usage.get("output_tokens") or 0)
            return LlmResponse(
                vendor=provider.vendor,
                requested_model=provider.model,
                model=str(data.get("model") or provider.model),
                content="\n".join(texts).strip(),
                prompt_tokens=pt,
                completion_tokens=ct,
                total_tokens=pt + ct,
                latency_ms=latency_ms,
                finish_reason=data.get("stop_reason"),
                raw_id=data.get("id"),
            )

        if provider.protocol == "gemini":
            candidates = data.get("candidates") or []
            if not candidates:
                raise EasyECOError(
                    f"Empty candidates in response from vendor '{provider.vendor}'",
                )
            parts = ((candidates[0].get("content") or {}).get("parts")) or []
            texts = [str(p.get("text") or "") for p in parts if isinstance(p, dict)]
            meta = data.get("usageMetadata") or {}
            pt = int(meta.get("promptTokenCount") or 0)
            ct = int(meta.get("candidatesTokenCount") or 0)
            tt = int(meta.get("totalTokenCount") or (pt + ct))
            return LlmResponse(
                vendor=provider.vendor,
                requested_model=provider.model,
                model=str(data.get("modelVersion") or provider.model),
                content="\n".join(texts).strip(),
                prompt_tokens=pt,
                completion_tokens=ct,
                total_tokens=tt,
                latency_ms=latency_ms,
                finish_reason=candidates[0].get("finishReason"),
                raw_id=data.get("responseId"),
            )

        raise InvalidInputError(f"Unsupported LLM protocol: {provider.protocol}")
