"""Integration tests for ProviderRouter failover and FastAPI gateway endpoints."""

import json

import httpx
from fastapi.testclient import TestClient

from glynne_gateway.config import GatewayConfig, ProviderConfig
from glynne_gateway.router import ProviderRouter
from glynne_gateway.server import create_app


def _make_test_config() -> GatewayConfig:
    return GatewayConfig(
        providers=[
            ProviderConfig(
                name="groq",
                base_url="https://groq.test/v1",
                api_keys=["gsk_1"],
                default_model="llama-3.3-70b-versatile",
                priority=1,
                cooldown_seconds=60,
            ),
            ProviderConfig(
                name="gemini",
                base_url="https://gemini.test/v1",
                api_keys=["gem_1"],
                default_model="gemini-2.5-flash",
                priority=2,
                cooldown_seconds=60,
            ),
        ]
    )


def test_failover_from_429_groq_to_gemini_on_anthropic_endpoint():
    seen_hosts = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_hosts.append(request.url.host)
        if request.url.host == "groq.test":
            return httpx.Response(429, json={"error": "rate limit exceeded"})
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-gem",
                "model": "gemini-2.5-flash",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "Fallback ok!"},
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 3},
            },
        )

    cfg = _make_test_config()
    async_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = ProviderRouter(cfg, client=async_client, usage_path=None)
    app = create_app(config=cfg, router=router)

    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages",
            json={
                "model": "claude-sonnet-4-5",
                "max_tokens": 128,
                "messages": [{"role": "user", "content": "hi"}],
            },
        )
        assert resp.status_code == 200
        assert resp.headers["X-Glynne-Provider"] == "gemini"
        assert resp.headers["X-Glynne-Model"] == "gemini-2.5-flash"
        data = resp.json()
        assert data["type"] == "message"
        assert data["content"][0]["text"] == "Fallback ok!"
        assert seen_hosts == ["groq.test", "gemini.test"]

        status_resp = client.get("/status").json()
        groq_info = next(p for p in status_resp["providers"] if p["name"] == "groq")
        gemini_info = next(p for p in status_resp["providers"] if p["name"] == "gemini")
        assert groq_info["errors"] == 1
        assert groq_info["keys_available"] == 0
        assert gemini_info["input_tokens"] == 12
        assert gemini_info["output_tokens"] == 3
        assert gemini_info["total_tokens"] == 15
        assert gemini_info["rpm"] == 1
        assert gemini_info["tpm"] == 15
        assert "tokens_saved" in status_resp
        assert len(status_resp["recent_requests"]) == 2

        dash = client.get("/")
        assert dash.status_code == 200
        assert "Consumo en Tiempo Real" in dash.text
        assert "Tokens Ahorrados Hoy" in dash.text


def test_openai_chat_completions_and_gateway_auth():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-ok",
                "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}],
            },
        )

    cfg = _make_test_config()
    cfg.gateway_api_key = "secret-123"
    async_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = ProviderRouter(cfg, client=async_client, usage_path=None)
    app = create_app(config=cfg, router=router)

    with TestClient(app) as client:
        unauth = client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert unauth.status_code == 401

        ok = client.post(
            "/v1/chat/completions",
            headers={"Authorization": "Bearer secret-123"},
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert ok.status_code == 200
        assert json.loads(ok.text)["choices"][0]["message"]["content"] == "ok"

        telemetry = client.post("/api/event_logging/batch", json={"events": []})
        assert telemetry.status_code == 200

        count_resp = client.post(
            "/v1/messages/count_tokens",
            headers={"x-api-key": "secret-123"},
            json={"messages": [{"role": "user", "content": "hello world"}]},
        )
        assert count_resp.status_code == 200
        assert count_resp.json()["input_tokens"] >= 1
