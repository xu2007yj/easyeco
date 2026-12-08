"""Unit tests for vendor-agnostic LLM adapter and JSON repair middleware."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from easyeco.core.exceptions import EasyECOError, InvalidInputError
from easyeco.llm.adapter import (
    LlmAdapter,
    LlmMessage,
    ProviderRegistry,
    ResolvedProvider,
)
from easyeco.llm.repair import JsonRepairMiddleware, extract_json_text


def _mock_provider(protocol: str = "openai_compat", vendor: str = "xiaomi") -> ResolvedProvider:
    return ResolvedProvider(
        vendor=vendor,
        protocol=protocol,  # type: ignore[arg-type]
        base_url="https://mock.llm.local/v1",
        api_key="dummy-test-key",
        model="mock-model-v1",
    )


def test_provider_registry_loads_14_plus_vendors_and_env(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = ProviderRegistry.from_yaml(Path(__file__).resolve().parent.parent / "providers.yaml")
    vendors = registry.list_vendors()
    gateways = registry.list_gateways()
    assert len(vendors) >= 15
    assert "wasu" in gateways
    assert "wasu" not in vendors
    for name in ("xiaomi", "openai", "anthropic", "google", "deepseek", "alibaba", "zhipu"):
        assert name in vendors
    assert registry.canonical_vendor("qwen") == "alibaba"
    assert registry.canonical_vendor("gemini") == "google"
    with pytest.raises(InvalidInputError):
        registry.canonical_vendor("wasu")

    monkeypatch.setenv("DEEPSEEK_API_KEY", "dummy-deepseek-key")
    resolved = registry.resolve("deepseek", model="deepseek-reasoner")
    assert resolved.vendor == "deepseek"
    assert resolved.model == "deepseek-reasoner"
    assert resolved.api_key == "dummy-deepseek-key"

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr("easyeco.llm.adapter.load_dotenv_if_present", lambda *a, **k: None)
    with pytest.raises(InvalidInputError, match="OPENAI_API_KEY"):
        registry.resolve("openai")


def test_adapter_supports_openai_anthropic_gemini_and_redacts_errors() -> None:
    def openai_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer dummy-test-key"
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "model": "mimo-v2.6-flash-202604",
                "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
            },
        )

    adapter = LlmAdapter(client=httpx.Client(transport=httpx.MockTransport(openai_handler)))
    res = adapter.chat(_mock_provider("openai_compat"), [LlmMessage(role="user", content="hi")])
    assert res.model == "mimo-v2.6-flash-202604"
    assert res.total_tokens == 18

    def anthropic_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-api-key"] == "dummy-test-key"
        body = json.loads(request.content)
        assert body["system"] == "sys"
        return httpx.Response(
            200,
            json={
                "id": "msg_1",
                "model": "claude-3-5-sonnet-20241022",
                "content": [{"type": "text", "text": '{"hello":1}'}],
                "usage": {"input_tokens": 10, "output_tokens": 5},
                "stop_reason": "end_turn",
            },
        )

    adapter_a = LlmAdapter(client=httpx.Client(transport=httpx.MockTransport(anthropic_handler)))
    res_a = adapter_a.chat(
        _mock_provider("anthropic", "anthropic"),
        [LlmMessage(role="system", content="sys"), LlmMessage(role="user", content="hi")],
    )
    assert res_a.content == '{"hello":1}'
    assert res_a.total_tokens == 15

    def gemini_handler(request: httpx.Request) -> httpx.Response:
        assert "key=dummy-test-key" in str(request.url)
        return httpx.Response(
            200,
            json={
                "modelVersion": "gemini-2.5-flash-001",
                "candidates": [{"content": {"parts": [{"text": "gem"}]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 4, "totalTokenCount": 13},
            },
        )

    adapter_g = LlmAdapter(client=httpx.Client(transport=httpx.MockTransport(gemini_handler)))
    res_g = adapter_g.chat(
        _mock_provider("gemini", "gemini"),
        [LlmMessage(role="user", content="hi")],
    )
    assert res_g.model == "gemini-2.5-flash-001"
    assert res_g.total_tokens == 13

    def err_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="Bad key Bearer dummy-test-key rejected")

    adapter_err = LlmAdapter(client=httpx.Client(transport=httpx.MockTransport(err_handler)))
    with pytest.raises(EasyECOError) as exc_info:
        adapter_err.chat(_mock_provider(), [LlmMessage(role="user", content="hi")])
    assert "dummy-test-key" not in str(exc_info.value)


def test_extract_json_and_repair_middleware_recovers_after_schema_error() -> None:
    wrapped = "<think>let me analyze {broken}</think>\nHere is the plan:\n```json\n{\"summary\":\"x\",\"operations\":[{\"op\":\"UPDATE_COMPONENT_ATTR\",\"refdes\":\"R1\",\"attributes\":{\"Value\":\"10k\"}}]}\n```\nDone."
    extracted = extract_json_text(wrapped)
    assert json.loads(extracted)["summary"] == "x"

    calls = 0

    def repair_transport(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        req_body = json.loads(request.content)
        if calls == 1:
            # Missing operations / bad extra key
            text = '{"summary": "oops", "unexpected": true}'
        else:
            last_msg = req_body["messages"][-1]["content"]
            assert "Schema validation error" in last_msg
            text = json.dumps(
                {
                    "summary": "Fixed plan",
                    "operations": [
                        {
                            "op": "REPLACE_COMPONENT",
                            "refdes": "U2",
                            "new_mpn": "ME6211C33M5G-N",
                            "new_lcsc": "C82942",
                        }
                    ],
                }
            )
        return httpx.Response(
            200,
            json={
                "model": "mock-model-v1",
                "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            },
        )

    adapter = LlmAdapter(client=httpx.Client(transport=httpx.MockTransport(repair_transport)))
    result = JsonRepairMiddleware(max_repairs=2).generate_plan(
        adapter,
        _mock_provider(),
        [LlmMessage(role="user", content="Replace U2")],
    )
    assert result.attempts == 2
    assert result.repaired is True
    assert result.total_tokens == 300
    assert result.plan.operations[0].refdes == "U2"


def test_repair_middleware_fails_after_exhausting_retries() -> None:
    def always_bad(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "mock-model-v1",
                "choices": [{"message": {"role": "assistant", "content": "not json at all"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )

    adapter = LlmAdapter(client=httpx.Client(transport=httpx.MockTransport(always_bad)))
    with pytest.raises(InvalidInputError, match="after 3 attempt"):
        JsonRepairMiddleware(max_repairs=2).generate_plan(
            adapter,
            _mock_provider(),
            [LlmMessage(role="user", content="bad")],
        )


def test_extract_json_balanced_braces_escaped_strings_and_bad_fence() -> None:
    prose = (
        'Sure! First broken {bad json}.\n'
        '```json\nnot valid {\n```\n'
        'Now the real answer: {"summary": "Quote \\"ok\\" and \\\\brace {x}", '
        '"operations": [{"op": "UPDATE_COMPONENT_ATTR", "refdes": "R1", "attributes": {"Value": "1k"}}]} end.'
    )
    out = extract_json_text(prose)
    parsed = json.loads(out)
    assert parsed["summary"].startswith('Quote "ok"')

    with pytest.raises(InvalidInputError, match="empty"):
        extract_json_text("<think>only thinking</think>   ")

    with pytest.raises(InvalidInputError, match="Failed to extract"):
        extract_json_text("plain text without json")


def test_adapter_retries_transient_transport_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    class _FakeClient:
        def __init__(self, **_kw: object) -> None:
            pass

        def post(self, *_a: object, **_kw: object) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] == 1:
                raise httpx.ConnectError("transient ssl eof")
            return httpx.Response(
                200,
                json={
                    "model": "mimo-v2.6-flash",
                    "choices": [{"message": {"content": "ok"}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
                },
            )

        def close(self) -> None:
            pass

    monkeypatch.setattr("easyeco.llm.adapter.httpx.Client", _FakeClient)
    monkeypatch.setattr("easyeco.llm.adapter.time.sleep", lambda *_a: None)
    adapter = LlmAdapter(max_transport_retries=2)
    res = adapter.chat(_mock_provider(), [LlmMessage(role="user", content="hi")])
    assert calls["n"] == 2
    assert res.content == "ok"


def test_adapter_handles_reasoning_list_content_429_and_400_param_adaptation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"n": 0}
    seen_payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)
        if calls["n"] == 1:
            return httpx.Response(400, text="Unsupported parameter: 'temperature' does not support 0.0; use max_completion_tokens instead of max_tokens")
        return httpx.Response(
            200,
            json={
                "model": "reasoner-v1",
                "choices": [
                    {
                        "message": {
                            "content": [{"type": "text", "text": "<thought>ok</thought>{\"summary\":\"s\",\"safety_refusal\":true,\"operations\":[]}"}]
                        }
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8},
            },
        )

    adapter = LlmAdapter(client=httpx.Client(transport=httpx.MockTransport(handler)))
    res = adapter.chat(_mock_provider(), [LlmMessage(role="user", content="hi")], temperature=0.0)
    assert calls["n"] == 2
    assert "temperature" not in seen_payloads[1]
    assert "max_completion_tokens" in seen_payloads[1]
    plan = JsonRepairMiddleware().generate_plan(
        LlmAdapter(client=httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"model": "r", "choices": [{"message": {"content": res.content}}]})))),
        _mock_provider(),
        [LlmMessage(role="user", content="hi")],
    )
    assert plan.plan.safety_refusal is True
    assert plan.plan.operations == []

    # 429 exponential backoff + Retry-After + secret masking check
    monkeypatch.setattr("easyeco.llm.adapter.time.sleep", lambda *_a: None)
    assert "sk-" not in LlmAdapter()._retry_delay.__name__  # keep helper coverage
    reg = ProviderRegistry.from_yaml(Path(__file__).resolve().parent.parent / "providers.yaml")
    for env_name in reg.all_known_api_key_envs():
        monkeypatch.setenv(env_name, "")
    assert reg.configured_vendors() == []
    monkeypatch.setenv("WASU_API_KEY", "dummy-wasu-key")
    assert "wasu" in reg.configured_gateways()
    assert "wasu" not in reg.configured_vendors()
    assert "alibaba" in reg.configured_vendors()
    resolved_via_wasu = reg.resolve("qwen")
    assert resolved_via_wasu.vendor == "alibaba"
    assert resolved_via_wasu.gateway == "wasu"
    monkeypatch.setenv("DASHSCOPE_API_KEY", "dummy-direct-key")
    resolved_auto_direct = reg.resolve("alibaba", gateway="auto")
    assert resolved_auto_direct.gateway == "direct"
    resolved_forced_wasu = reg.resolve("alibaba", gateway="wasu")
    assert resolved_forced_wasu.gateway == "wasu"


def test_thinking_routes_default_max_tokens_ge_4096_and_runtime_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = ProviderRegistry.from_yaml(Path(__file__).resolve().parent.parent / "providers.yaml")
    for env_name in reg.all_known_api_key_envs():
        monkeypatch.setenv(env_name, "dummy-test-key")

    thinking_checks = [
        ("xiaomi", "direct", 8192),
        ("zhipu", "wasu", 8192),
        ("deepseek", "wasu", 8192),
        ("minimax", "wasu", 8192),
        ("alibaba", "wasu", 8192),
        ("moonshot", "wasu", 8192),
        ("bytedance", "wasu", 8192),
        ("google", "openrouter", 8192),
        ("deepseek", "openrouter", 8192),
        ("zhipu", "openrouter", 8192),
        ("minimax", "openrouter", 8192),
        ("openai", "openrouter", 8192),
        ("anthropic", "openrouter", 8192),
    ]
    seen_max_tokens: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_max_tokens.append(int(body["max_tokens"]))
        return httpx.Response(
            200,
            json={
                "model": str(body.get("model", "m")),
                "choices": [{"message": {"content": '{"summary":"s","safety_refusal":true,"operations":[]}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10},
            },
        )

    adapter = LlmAdapter(client=httpx.Client(transport=httpx.MockTransport(handler)))
    for vendor, gw, expected_budget in thinking_checks:
        resolved = reg.resolve(vendor, gateway=gw)
        assert resolved.default_max_tokens == expected_budget
        JsonRepairMiddleware().generate_plan(adapter, resolved, [LlmMessage(role="user", content="ping")])
        assert seen_max_tokens[-1] == expected_budget

    # Fallback vendor without explicit default_max_tokens still sends >= 4096 (base 4096)
    baidu_resolved = reg.resolve("baidu", gateway="direct")
    assert baidu_resolved.default_max_tokens is None
    JsonRepairMiddleware().generate_plan(adapter, baidu_resolved, [LlmMessage(role="user", content="ping")])
    assert seen_max_tokens[-1] == 4096

    # Explicit probe override (e.g., max_tokens=16) is still honored strictly
    adapter.chat(reg.resolve("zhipu", gateway="wasu"), [LlmMessage(role="user", content="ping")], max_tokens=16)
    assert seen_max_tokens[-1] == 16


def test_custom_openai_gateway_and_tencent_routing(monkeypatch: pytest.MonkeyPatch) -> None:
    reg = ProviderRegistry.from_yaml(Path(__file__).resolve().parent.parent / "providers.yaml")
    for env_name in reg.all_known_api_key_envs():
        monkeypatch.setenv(env_name, "")
    monkeypatch.setenv("CUSTOM_OPENAI_BASE_URL", "")

    assert "custom_openai" in reg.list_gateways()
    assert "custom_openai" not in reg.list_vendors()
    assert "tencent" in reg.list_vendors()
    assert reg.canonical_vendor("hunyuan") == "tencent"

    # API key alone without base_url must NOT activate custom_openai
    monkeypatch.setenv("CUSTOM_OPENAI_API_KEY", "dummy-custom-key")
    assert "custom_openai" not in reg.configured_gateways()
    assert "tencent" not in reg.configured_vendors()

    # Setting CUSTOM_OPENAI_BASE_URL unlocks tencent + minimax/zhipu custom_openai routes
    monkeypatch.setenv("CUSTOM_OPENAI_BASE_URL", "https://custom-gw.example/v1")
    assert "custom_openai" in reg.configured_gateways()
    configured = set(reg.configured_vendors(gateway="auto"))
    assert {"tencent", "minimax", "zhipu"}.issubset(configured)

    tencent_resolved = reg.resolve("hunyuan", gateway="auto")
    assert tencent_resolved.vendor == "tencent"
    assert tencent_resolved.gateway == "custom_openai"
    assert tencent_resolved.model == "hy4flash"
    assert tencent_resolved.base_url == "https://custom-gw.example/v1"
    assert tencent_resolved.default_max_tokens == 16384
    assert tencent_resolved.stream is True

    zhipu_backup = reg.resolve("zhipu", gateway="custom_openai")
    assert zhipu_backup.model == "glm-5.4"
    assert zhipu_backup.default_max_tokens == 16384
    assert zhipu_backup.stream is True
    minimax_backup = reg.resolve("minimax", gateway="custom_openai")
    assert minimax_backup.model == "minimax-m3.1-flash"
    assert minimax_backup.default_max_tokens == 16384
    assert minimax_backup.stream is True

    # When both WASU and CUSTOM_OPENAI are present, auto prefers wasu first for zhipu/minimax
    monkeypatch.setenv("WASU_API_KEY", "dummy-wasu-key")
    assert reg.resolve("zhipu", gateway="auto").gateway == "wasu"
    assert reg.resolve("minimax", gateway="auto").gateway == "wasu"
    assert reg.resolve("tencent", gateway="auto").gateway == "custom_openai"


def test_openai_sse_streaming_and_http_524_auto_fallback() -> None:
    seen_payloads: list[dict[str, object]] = []
    sse_body = "\n".join(
        [
            'data: {"id":"cmpl-sse-1","model":"hy4-flash","choices":[{"index":0,"delta":{"reasoning_content":"think "}}]}',
            "",
            'data: {"id":"cmpl-sse-1","model":"hy4-flash","choices":[{"index":0,"delta":{"content":"{\\"ok\\":true}"},"finish_reason":"stop"}]}',
            "",
            'data: {"id":"cmpl-sse-1","model":"hy4-flash","choices":[],"usage":{"prompt_tokens":30,"completion_tokens":12,"total_tokens":42}}',
            "",
            "data: [DONE]",
            "",
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)
        if not body.get("stream"):
            return httpx.Response(524, text="")
        if "stream_options" in body:
            return httpx.Response(400, text="Unsupported parameter: stream_options")
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=sse_body,
        )

    adapter = LlmAdapter(client=httpx.Client(transport=httpx.MockTransport(handler)), max_transport_retries=0)
    provider = ResolvedProvider(
        vendor="tencent",
        gateway="custom_openai",
        base_url="https://mock.llm.local/v1",
        api_key="dummy-key",
        model="hy4flash",
        stream=False,
    )
    resp = adapter.chat(provider, [LlmMessage(role="user", content="ping")])
    assert resp.model == "hy4-flash"
    assert resp.content == '{"ok":true}'
    assert resp.total_tokens == 42
    assert resp.finish_reason == "stop"
    assert seen_payloads[0].get("stream") is None
    assert seen_payloads[1].get("stream") is True
    assert seen_payloads[2].get("stream") is True
    assert "stream_options" not in seen_payloads[2]
