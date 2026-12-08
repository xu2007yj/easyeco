"""Vendor-agnostic multi-provider LLM client adapter decoupling model origin `vendor` vs routing `gateway`."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Literal, Sequence
from urllib.parse import urlparse

import httpx
import yaml
from pydantic import BaseModel, Field

from easyeco.core.exceptions import EasyECOError, InvalidInputError

__all__ = [
    "GatewayConfig",
    "LlmAdapter",
    "LlmMessage",
    "LlmResponse",
    "ProviderConfig",
    "ProviderRegistry",
    "ResolvedProvider",
    "RouteConfig",
    "VendorConfig",
    "load_dotenv_if_present",
    "redact_secrets",
]

_SECRET_MASK_RE = re.compile(
    r"(Bearer\s+|key=|x-api-key['\"]?\s*:\s*['\"]?|sk-|AIza[0-9A-Za-z_-]{10,}|bce-v3/[0-9A-Za-z_/-]+)(\S*)",
    re.IGNORECASE,
)

_GATEWAY_PRIORITY = ("direct", "wasu", "custom_openai", "aliyun_bailian", "openrouter", "siliconflow")
DEFAULT_MAX_TOKENS = 4096


def redact_secrets(text: str, known_secrets: Sequence[str] = ()) -> str:
    """Mask bearer headers, known key strings, and common API key token patterns."""
    masked = _SECRET_MASK_RE.sub(
        lambda m: (
            f"{m.group(1)}[REDACTED]"
            if m.group(1).lower().startswith(("bearer", "key=", "x-api-key"))
            else "[REDACTED]"
        ),
        text,
    )
    for sec in known_secrets:
        if sec and len(sec) >= 6 and sec in masked:
            masked = masked.replace(sec, "[REDACTED]")
    return masked


_redact_secrets = redact_secrets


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


class GatewayConfig(BaseModel):
    """Shared aggregation gateway definition (never counted as a model vendor)."""

    gateway: str
    protocol: Literal["openai_compat", "anthropic", "gemini"] = "openai_compat"
    base_url: str = ""
    base_url_env: str | None = None
    api_key_env: str
    chat_path: str = "/chat/completions"
    stream: bool = False
    extra_headers: dict[str, str] = Field(default_factory=dict)


class RouteConfig(BaseModel):
    """Route-specific binding under a model vendor (`direct` or gateway channel)."""

    protocol: Literal["openai_compat", "anthropic", "gemini"] | None = None
    base_url: str | None = None
    base_url_env: str | None = None
    api_key_env: str | None = None
    default_model: str
    supports_json_mode: bool = False
    chat_path: str | None = None
    stream: bool | None = None
    extra_headers: dict[str, str] = Field(default_factory=dict)
    omit_temperature: bool = False
    default_temperature: float | None = None
    default_max_tokens: int | None = None
    max_tokens_cap: int | None = None


class VendorConfig(BaseModel):
    """Canonical model origin vendor specification containing one or more access routes."""

    vendor: str
    aliases: list[str] = Field(default_factory=list)
    routes: dict[str, RouteConfig] = Field(default_factory=dict)


# Backward-compatible flat type alias exported for callers/tests inspecting route settings.
ProviderConfig = RouteConfig


class ResolvedProvider(BaseModel):
    """Runtime-resolved vendor + gateway endpoint settings including secret API key & model."""

    vendor: str
    gateway: str = "direct"
    protocol: Literal["openai_compat", "anthropic", "gemini"] = "openai_compat"
    base_url: str
    api_key: str
    model: str
    supports_json_mode: bool = False
    chat_path: str = "/chat/completions"
    stream: bool = False
    extra_headers: dict[str, str] = Field(default_factory=dict)
    omit_temperature: bool = False
    default_temperature: float | None = None
    default_max_tokens: int | None = None
    max_tokens_cap: int | None = None


class LlmMessage(BaseModel):
    """Normalized chat message across all supported protocols."""

    role: Literal["system", "user", "assistant"]
    content: str


class LlmResponse(BaseModel):
    """Normalized response + exact audit metadata returned by an upstream LLM."""

    vendor: str
    gateway: str = "direct"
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
    """Loads `providers.yaml` and resolves `(vendor, gateway)` routes without confusing gateways as vendors."""

    def __init__(
        self,
        vendors: dict[str, VendorConfig],
        gateways: dict[str, GatewayConfig] | None = None,
        *,
        default_vendor: str = "xiaomi",
        default_gateway: str = "auto",
    ) -> None:
        self.vendors = {k.lower(): v for k, v in vendors.items()}
        self.gateways = {k.lower(): v for k, v in (gateways or {}).items()}
        self.default_vendor = default_vendor.lower()
        self.default_gateway = default_gateway.lower()
        self._aliases: dict[str, str] = {}
        for canonical, cfg in self.vendors.items():
            self._aliases[canonical] = canonical
            for alias in cfg.aliases:
                self._aliases[alias.strip().lower()] = canonical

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

        raw_gateways = data.get("gateways") or {}
        parsed_gateways = {
            name.lower(): GatewayConfig(gateway=cfg.get("gateway", name), **cfg)
            if "gateway" not in cfg
            else GatewayConfig(**cfg)
            for name, cfg in raw_gateways.items()
        }

        raw_vendors = data.get("vendors")
        parsed_vendors: dict[str, VendorConfig] = {}
        if isinstance(raw_vendors, dict):
            for name, cfg in raw_vendors.items():
                vname = str(cfg.get("vendor", name)).lower()
                routes_raw = cfg.get("routes") or {}
                routes = {rk.lower(): RouteConfig(**rv) for rk, rv in routes_raw.items()}
                parsed_vendors[vname] = VendorConfig(
                    vendor=vname,
                    aliases=[str(a).lower() for a in (cfg.get("aliases") or [])],
                    routes=routes,
                )
        else:
            # Support legacy flat `providers:` YAML structure cleanly as single-direct-route vendors.
            for name, cfg in (data.get("providers") or {}).items():
                vname = str(cfg.get("vendor", name)).lower()
                parsed_vendors[vname] = VendorConfig(
                    vendor=vname,
                    routes={"direct": RouteConfig(**{k: v for k, v in cfg.items() if k != "vendor"})},
                )

        return cls(
            parsed_vendors,
            parsed_gateways,
            default_vendor=str(data.get("default_vendor") or "xiaomi"),
            default_gateway=str(data.get("default_gateway") or "auto"),
        )

    def canonical_vendor(self, vendor: str) -> str:
        """Resolve an alias (e.g. `qwen` -> `alibaba`, `gemini` -> `google`) or raise if unknown."""
        key = (vendor or "").strip().lower()
        if key in self._aliases:
            return self._aliases[key]
        if key in self.gateways:
            raise InvalidInputError(
                f"'{key}' 是聚合路由网关 (gateway)，不能作为模型原厂 (vendor) 计分；请指定具体原厂名称（如 deepseek/alibaba/zhipu 等）并配合 --gateway {key}。"
            )
        raise InvalidInputError(
            f"Unknown model vendor '{vendor}'. Supported vendors: {', '.join(self.list_vendors())}"
        )

    def list_vendors(self) -> list[str]:
        """Return deduplicated sorted canonical model origin vendor names."""
        return sorted(self.vendors.keys())

    def list_gateways(self) -> list[str]:
        """Return configured aggregation gateway names (excluding `direct`)."""
        return sorted(self.gateways.keys())

    def all_known_api_key_envs(self) -> set[str]:
        """Return every env variable name holding an API secret across vendors & gateways."""
        envs = {gw.api_key_env for gw in self.gateways.values() if gw.api_key_env}
        for v in self.vendors.values():
            for r in v.routes.values():
                if r.api_key_env:
                    envs.add(r.api_key_env)
        return envs

    def _route_env_creds(self, route_name: str, route: RouteConfig) -> tuple[str | None, str | None, GatewayConfig | None]:
        gw_cfg = self.gateways.get(route_name)
        api_env = route.api_key_env or (gw_cfg.api_key_env if gw_cfg else None)
        url_env = route.base_url_env or (gw_cfg.base_url_env if gw_cfg else None)
        return api_env, url_env, gw_cfg

    def _route_has_base_url(self, route_name: str, route: RouteConfig) -> bool:
        _, url_env, gw_cfg = self._route_env_creds(route_name, route)
        if route.base_url or (gw_cfg and gw_cfg.base_url):
            return True
        return bool(url_env and os.environ.get(url_env, "").strip())

    def _route_is_configured(self, route_name: str, route: RouteConfig) -> bool:
        api_env, _, _ = self._route_env_creds(route_name, route)
        return bool(api_env and os.environ.get(api_env, "").strip()) and self._route_has_base_url(
            route_name, route
        )

    def configured_gateways(self) -> list[str]:
        """Return configured gateway keys present in environment / `.env`."""
        load_dotenv_if_present()
        out: list[str] = []
        for name, cfg in sorted(self.gateways.items()):
            has_key = bool(cfg.api_key_env and os.environ.get(cfg.api_key_env, "").strip())
            has_url = bool(cfg.base_url or (cfg.base_url_env and os.environ.get(cfg.base_url_env, "").strip()))
            if has_key and has_url:
                out.append(name)
        return out

    def configured_vendors(
        self,
        *,
        gateway: str = "auto",
        include_local_ollama: bool = False,
    ) -> list[str]:
        """Return canonical model vendors reachable through configured credentials."""
        load_dotenv_if_present()
        gw_mode = (gateway or "auto").strip().lower()
        out: list[str] = []
        for canonical in self.list_vendors():
            cfg = self.vendors[canonical]
            if gw_mode == "auto":
                ordered_routes = self._ordered_route_names(cfg)
                if any(self._route_is_configured(rname, cfg.routes[rname]) for rname in ordered_routes):
                    out.append(canonical)
            else:
                r = cfg.routes.get(gw_mode)
                if r is not None and self._route_is_configured(gw_mode, r):
                    out.append(canonical)
        return out

    @staticmethod
    def _ordered_route_names(cfg: VendorConfig) -> list[str]:
        known = [r for r in _GATEWAY_PRIORITY if r in cfg.routes]
        extra = [r for r in sorted(cfg.routes) if r not in known]
        return known + extra

    def resolve(
        self,
        vendor: str | None = None,
        *,
        gateway: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
    ) -> ResolvedProvider:
        load_dotenv_if_present()
        raw_v = (vendor or "").strip().lower()
        gw_req = (gateway or self.default_gateway or "auto").strip().lower()

        if not raw_v:
            avail = self.configured_vendors(gateway=gw_req)
            def_can = self._aliases.get(self.default_vendor, self.default_vendor)
            if def_can in avail:
                chosen = def_can
            elif avail:
                chosen = avail[0]
            else:
                chosen = def_can
        else:
            chosen = self.canonical_vendor(raw_v)

        v_cfg = self.vendors[chosen]
        route_name: str | None = None

        if gw_req == "auto":
            for cand in self._ordered_route_names(v_cfg):
                if api_key or self._route_is_configured(cand, v_cfg.routes[cand]):
                    route_name = cand
                    break
            if route_name is None:
                needed = []
                for cand in self._ordered_route_names(v_cfg):
                    api_env, _, _ = self._route_env_creds(cand, v_cfg.routes[cand])
                    if api_env:
                        needed.append(f"{cand}:{api_env}")
                raise InvalidInputError(
                    f"Missing API key for vendor '{chosen}' (gateway=auto). Set one of: {', '.join(needed)}"
                )
        else:
            if gw_req not in v_cfg.routes:
                avail_routes = ", ".join(self._ordered_route_names(v_cfg))
                raise InvalidInputError(
                    f"Vendor '{chosen}' does not support gateway '{gw_req}'. Available routes: [{avail_routes}]"
                )
            route_name = gw_req

        route = v_cfg.routes[route_name]
        api_env, url_env, gw_cfg = self._route_env_creds(route_name, route)

        resolved_key = (api_key or "").strip() or (
            os.environ.get(api_env, "").strip() if api_env else ""
        )
        if not resolved_key:
            raise InvalidInputError(
                f"Missing API key for vendor '{chosen}' via gateway '{route_name}': set environment variable {api_env} or add it to .env."
            )

        base_fallback = route.base_url or (gw_cfg.base_url if gw_cfg else "")
        resolved_url = (
            (base_url or "").strip()
            or (os.environ.get(url_env, "").strip() if url_env else "")
            or base_fallback
        ).rstrip("/")
        if not resolved_url:
            raise InvalidInputError(f"Missing base_url for vendor '{chosen}' gateway '{route_name}'")

        protocol = route.protocol or (gw_cfg.protocol if gw_cfg else "openai_compat")
        chat_path = route.chat_path or (gw_cfg.chat_path if gw_cfg else "/chat/completions")
        stream_mode = route.stream if route.stream is not None else (gw_cfg.stream if gw_cfg else False)
        extra_headers = {
            **(gw_cfg.extra_headers if gw_cfg else {}),
            **route.extra_headers,
        }
        resolved_model = (model or "").strip() or route.default_model

        return ResolvedProvider(
            vendor=chosen,
            gateway=route_name,
            protocol=protocol,
            base_url=resolved_url,
            api_key=resolved_key,
            model=resolved_model,
            supports_json_mode=route.supports_json_mode,
            chat_path=chat_path,
            stream=stream_mode,
            extra_headers=extra_headers,
            omit_temperature=route.omit_temperature,
            default_temperature=route.default_temperature,
            default_max_tokens=route.default_max_tokens,
            max_tokens_cap=route.max_tokens_cap,
        )


class LlmAdapter:
    """Stateless HTTP chat completion adapter across OpenAI-compat, Anthropic, and Gemini."""

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        timeout_s: float = 90.0,
        max_transport_retries: int = 3,
    ) -> None:
        self._external_client = client
        self._timeout_s = timeout_s
        self._max_transport_retries = max(0, int(max_transport_retries))

    @staticmethod
    def _retry_delay(resp: httpx.Response | None, attempt: int) -> float:
        if resp is not None:
            ra = (resp.headers.get("retry-after") or "").strip()
            if ra:
                try:
                    return min(15.0, max(0.5, float(ra)))
                except ValueError:
                    pass
        return min(8.0, 0.75 * (2**attempt))

    @staticmethod
    def _adapt_openai_bad_request(payload: dict[str, Any], body: str) -> bool:
        """Mutate OpenAI-compat payload if upstream rejects `temperature` or `max_tokens`; return True if changed."""
        low = body.lower()
        changed = False
        if "temperature" in payload and "temperature" in low and (
            "unsupported" in low or "does not support" in low or "only 1" in low or "invalid" in low
        ):
            if "only 1" in low or "1.0" in low:
                payload["temperature"] = 1.0
            else:
                payload.pop("temperature", None)
            changed = True
        if "max_tokens" in payload and "max_completion_tokens" in low:
            payload["max_completion_tokens"] = payload.pop("max_tokens")
            changed = True
        return changed

    def chat(
        self,
        provider: ResolvedProvider,
        messages: Sequence[LlmMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int | None = None,
    ) -> LlmResponse:
        """Execute a single chat completion against `provider` and return normalized telemetry."""
        t0 = time.perf_counter()
        base_budget = (
            max_tokens
            if max_tokens is not None
            else (
                provider.default_max_tokens
                if provider.default_max_tokens is not None
                else DEFAULT_MAX_TOKENS
            )
        )
        eff_max_tokens = (
            min(base_budget, provider.max_tokens_cap)
            if provider.max_tokens_cap
            else base_budget
        )
        eff_temp = provider.default_temperature if provider.default_temperature is not None else temperature
        url, headers, payload = self._build_request(
            provider, messages, temperature=eff_temp, max_tokens=eff_max_tokens
        )

        own_client = self._external_client is None
        transport_retries_left = self._max_transport_retries if own_client else 1
        data: dict[str, Any] | None = None
        adapted_400 = False
        adapted_524_stream = False
        use_stream = provider.protocol == "openai_compat" and provider.stream
        secret_tokens = [provider.api_key]
        if provider.gateway == "custom_openai":
            secret_tokens.append(provider.base_url)
            host = urlparse(provider.base_url).hostname or ""
            if host and len(host) >= 6:
                secret_tokens.append(host)

        attempt = 0
        while True:
            client = self._external_client or httpx.Client(timeout=self._timeout_s)
            try:
                if use_stream and provider.protocol == "openai_compat":
                    status_code, body_text, stream_data = self._post_openai_stream(
                        client, url, headers, payload, provider
                    )
                else:
                    resp = client.post(url, headers=headers, json=payload)
                    status_code = resp.status_code
                    body_text = resp.text
                    stream_data = None
                if status_code == 524 and not adapted_524_stream and provider.protocol == "openai_compat":
                    # CDN / edge proxies (e.g. EdgeOne/Cloudflare) time out long non-streaming requests (~15s); switch to SSE.
                    adapted_524_stream = True
                    use_stream = True
                    continue
                if status_code in (429, 502, 503, 504) and transport_retries_left > 0:
                    transport_retries_left -= 1
                    time.sleep(self._retry_delay(resp if not use_stream else None, attempt))
                    attempt += 1
                    continue
                if status_code == 400 and not adapted_400 and provider.protocol == "openai_compat":
                    if self._adapt_openai_bad_request(payload, body_text):
                        adapted_400 = True
                        continue
                if status_code >= 400:
                    body_preview = _redact_secrets(body_text[:500], secret_tokens)
                    raise EasyECOError(
                        f"LLM API error from vendor '{provider.vendor}' (gateway={provider.gateway}, HTTP {status_code}): {body_preview}",
                    )
                data = stream_data if stream_data is not None else resp.json()
                break
            except httpx.HTTPError as exc:
                if transport_retries_left > 0 and own_client:
                    transport_retries_left -= 1
                    time.sleep(self._retry_delay(None, attempt))
                    attempt += 1
                    continue
                msg = _redact_secrets(str(exc), secret_tokens)
                raise EasyECOError(
                    f"Network/HTTP error calling vendor '{provider.vendor}' (gateway={provider.gateway}): {msg}",
                ) from exc
            finally:
                if own_client:
                    client.close()

        assert data is not None
        latency_ms = max(1, int(round((time.perf_counter() - t0) * 1000)))
        return self._parse_response(provider, data, latency_ms)

    @staticmethod
    def _post_openai_stream(
        client: httpx.Client,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        provider: ResolvedProvider,
    ) -> tuple[int, str, dict[str, Any] | None]:
        """Execute an OpenAI-compatible SSE streaming completion and reassemble normalized data."""
        stream_payload = {
            **payload,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        with client.stream("POST", url, headers=headers, json=stream_payload) as resp:
            if resp.status_code == 400:
                err_bytes = resp.read()
                err_txt = err_bytes.decode("utf-8", errors="replace")
                if "stream_options" in err_txt.lower():
                    fallback_payload = {**payload, "stream": True}
                    with client.stream("POST", url, headers=headers, json=fallback_payload) as resp2:
                        return LlmAdapter._consume_openai_sse(resp2, provider)
                return resp.status_code, err_txt, None
            return LlmAdapter._consume_openai_sse(resp, provider)

    @staticmethod
    def _consume_openai_sse(
        resp: httpx.Response,
        provider: ResolvedProvider,
    ) -> tuple[int, str, dict[str, Any] | None]:
        if resp.status_code >= 400:
            err_txt = resp.read().decode("utf-8", errors="replace")
            return resp.status_code, err_txt, None
        ctype = (resp.headers.get("content-type") or "").lower()
        if "application/json" in ctype and "text/event-stream" not in ctype:
            raw_json = resp.read().decode("utf-8", errors="replace")
            return resp.status_code, raw_json, json.loads(raw_json)
        raw_id: str | None = None
        model_seen: str | None = None
        finish_reason: str | None = None
        usage: dict[str, Any] = {}
        content_parts: list[str] = []
        reason_parts: list[str] = []
        for line in resp.iter_lines():
            if not line or not line.startswith("data:"):
                continue
            chunk_str = line[5:].strip()
            if not chunk_str or chunk_str == "[DONE]":
                if chunk_str == "[DONE]":
                    break
                continue
            chunk = json.loads(chunk_str)
            if not isinstance(chunk, dict):
                continue
            raw_id = str(chunk.get("id")) if chunk.get("id") else raw_id
            if chunk.get("model"):
                model_seen = str(chunk["model"])
            if isinstance(chunk.get("usage"), dict):
                usage = chunk["usage"]
            choices = chunk.get("choices") or []
            if choices and isinstance(choices[0], dict):
                ch0 = choices[0]
                if ch0.get("finish_reason"):
                    finish_reason = str(ch0["finish_reason"])
                delta = ch0.get("delta") or {}
                if isinstance(delta, dict):
                    if delta.get("content"):
                        content_parts.append(str(delta["content"]))
                    if delta.get("reasoning_content"):
                        reason_parts.append(str(delta["reasoning_content"]))
                    elif delta.get("reasoning"):
                        reason_parts.append(str(delta["reasoning"]))
        reassembled = {
            "id": raw_id,
            "model": model_seen or provider.model,
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "".join(content_parts),
                        "reasoning_content": "".join(reason_parts),
                    },
                    "finish_reason": finish_reason,
                }
            ],
            "usage": usage,
        }
        return resp.status_code, "", reassembled

    def _build_request(
        self,
        provider: ResolvedProvider,
        messages: Sequence[LlmMessage],
        *,
        temperature: float,
        max_tokens: int,
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        if provider.protocol == "openai_compat":
            path = provider.chat_path if provider.chat_path.startswith("/") else f"/{provider.chat_path}"
            url = f"{provider.base_url}{path}"
            headers = {
                "Authorization": f"Bearer {provider.api_key}",
                "Content-Type": "application/json",
                **provider.extra_headers,
            }
            payload: dict[str, Any] = {
                "model": provider.model,
                "messages": [{"role": m.role, "content": m.content} for m in messages],
                "max_tokens": max_tokens,
            }
            if not provider.omit_temperature:
                payload["temperature"] = temperature
            return url, headers, payload

        if provider.protocol == "anthropic":
            url = f"{provider.base_url}/messages"
            headers = {
                "x-api-key": provider.api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
                **provider.extra_headers,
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
            headers = {"Content-Type": "application/json", **provider.extra_headers}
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
                    f"Empty choices in response from vendor '{provider.vendor}' (gateway={provider.gateway})",
                )
            msg = choices[0].get("message") or {}
            raw_content = msg.get("content")
            if isinstance(raw_content, list):
                content = "\n".join(
                    str(part.get("text") or "")
                    for part in raw_content
                    if isinstance(part, dict)
                )
            elif isinstance(raw_content, str):
                content = raw_content
            else:
                content = ""
            if not content.strip():
                content = str(msg.get("reasoning_content") or msg.get("reasoning") or "")
            usage = data.get("usage") or {}
            pt = int(usage.get("prompt_tokens") or 0)
            ct = int(usage.get("completion_tokens") or 0)
            tt = int(usage.get("total_tokens") or (pt + ct))
            return LlmResponse(
                vendor=provider.vendor,
                gateway=provider.gateway,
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
                gateway=provider.gateway,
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
                    f"Empty candidates in response from vendor '{provider.vendor}' (gateway={provider.gateway})",
                )
            parts = ((candidates[0].get("content") or {}).get("parts")) or []
            texts = [str(p.get("text") or "") for p in parts if isinstance(p, dict)]
            meta = data.get("usageMetadata") or {}
            pt = int(meta.get("promptTokenCount") or 0)
            ct = int(meta.get("candidatesTokenCount") or 0)
            tt = int(meta.get("totalTokenCount") or (pt + ct))
            return LlmResponse(
                vendor=provider.vendor,
                gateway=provider.gateway,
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
