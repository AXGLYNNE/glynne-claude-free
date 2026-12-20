"""FastAPI dual-protocol gateway server (/v1/messages + /v1/chat/completions)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, Dict, Optional

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse

from . import __version__
from .config import GatewayConfig
from .router import ProviderRouter
from .translator import (
    anthropic_to_openai,
    openai_sse_to_anthropic_sse,
    openai_to_anthropic,
)


def _check_gateway_auth(
    config: GatewayConfig,
    authorization: Optional[str],
    x_api_key: Optional[str],
) -> None:
    """Enforce optional local gateway key when GLYNNE_GATEWAY_API_KEY is configured."""
    expected = config.gateway_api_key
    if not expected:
        return

    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    elif x_api_key:
        token = x_api_key.strip()

    if token != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing gateway API key")


def create_app(
    config: Optional[GatewayConfig] = None,
    router: Optional[ProviderRouter] = None,
) -> FastAPI:
    """Create and configure the FastAPI gateway application."""
    cfg = config or GatewayConfig.from_env()
    gw_router = router or ProviderRouter(cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        await gw_router.close()

    app = FastAPI(
        title="GLYNNE AI Gateway",
        version=__version__,
        description="Dual Anthropic/OpenAI local gateway with free-tier fallback",
        lifespan=lifespan,
    )
    app.state.config = cfg
    app.state.router = gw_router

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/", response_class=HTMLResponse)
    async def live_dashboard() -> str:
        return """<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>GLYNNE Claude Free — Monitor en Tiempo Real</title>
<style>
  body { font-family: ui-sans-serif, system-ui, -apple-system, sans-serif; background:#0b0f17; color:#e5e7eb; margin:0; padding:24px; }
  h1 { margin:0 0 6px; font-size:22px; color:#38bdf8; }
  .sub { color:#9ca3af; font-size:13px; margin-bottom:20px; }
  .cards { display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:12px; margin-bottom:20px; }
  .card { background:#111827; border:1px solid #1f2937; border-radius:10px; padding:14px; }
  .label { font-size:12px; color:#9ca3af; }
  .val { font-size:24px; font-weight:700; margin-top:4px; color:#f9fafb; }
  table { width:100%; border-collapse:collapse; background:#111827; border:1px solid #1f2937; border-radius:10px; overflow:hidden; margin-bottom:20px; }
  th, td { padding:10px 12px; text-align:left; border-bottom:1px solid #1f2937; font-size:13px; }
  th { color:#9ca3af; font-weight:600; background:#0f172a; }
  .ok { color:#34d399; font-weight:600; }
  .off { color:#fbbf24; }
  .err { color:#f87171; }
</style>
</head>
<body>
  <h1>GLYNNE Claude Free — Consumo en Tiempo Real</h1>
  <div class="sub" id="meta">Conectando...</div>
  <div class="cards" id="gemini-cards"></div>
  <table>
    <thead><tr><th>Proveedor</th><th>Estado</th><th>Modelo</th><th>Peticiones</th><th>Errores</th><th>Tokens In</th><th>Tokens Out</th><th>Total Tokens</th><th>RPM</th><th>TPM</th></tr></thead>
    <tbody id="prov-body"></tbody>
  </table>
  <table>
    <thead><tr><th>Hora</th><th>Proveedor</th><th>Modelo</th><th>HTTP</th><th>Latencia</th><th>In</th><th>Out</th></tr></thead>
    <tbody id="log-body"></tbody>
  </table>
<script>
const fmt = n => Number(n || 0).toLocaleString('es-CO');
async function refresh() {
  try {
    const r = await fetch('/status');
    const d = await r.json();
    document.getElementById('meta').textContent = `Fecha: ${d.date} · Uptime: ${d.uptime_seconds}s · Actualización: 1s`;
    const g = (d.providers || []).find(p => p.name === 'gemini') || {requests:0,input_tokens:0,output_tokens:0,total_tokens:0,rpm:0,tpm:0};
    document.getElementById('gemini-cards').innerHTML = `
      <div class="card"><div class="label">Gemini Peticiones Hoy</div><div class="val">${fmt(g.requests)}</div></div>
      <div class="card"><div class="label">Gemini Tokens Hoy</div><div class="val">${fmt(g.total_tokens)}</div></div>
      <div class="card"><div class="label">Tokens Ahorrados Hoy</div><div class="val" style="color:#34d399">~${fmt(d.tokens_saved)}</div></div>
      <div class="card"><div class="label">Gemini In / Out</div><div class="val" style="font-size:18px">${fmt(g.input_tokens)} / ${fmt(g.output_tokens)}</div></div>
      <div class="card"><div class="label">Gemini RPM / TPM (1m)</div><div class="val" style="font-size:18px">${fmt(g.rpm)} rpm · ${fmt(g.tpm)} tpm</div></div>
    `;
    document.getElementById('prov-body').innerHTML = (d.providers || []).map(p => `
      <tr>
        <td><b>${p.name}</b></td>
        <td class="${p.enabled ? 'ok' : 'off'}">${p.enabled ? 'ACTIVO' : 'SIN LLAVE'}</td>
        <td>${p.default_model}</td>
        <td>${fmt(p.requests)}</td>
        <td class="${p.errors ? 'err' : ''}">${fmt(p.errors)}</td>
        <td>${fmt(p.input_tokens)}</td>
        <td>${fmt(p.output_tokens)}</td>
        <td><b>${fmt(p.total_tokens)}</b></td>
        <td>${fmt(p.rpm)}</td>
        <td>${fmt(p.tpm)}</td>
      </tr>
    `).join('');
    document.getElementById('log-body').innerHTML = (d.recent_requests || []).map(l => `
      <tr>
        <td>${l.ts}</td><td>${l.provider}</td><td>${l.model}</td>
        <td class="${l.status === 200 ? 'ok' : 'err'}">${l.status}</td>
        <td>${l.latency_ms} ms</td><td>${fmt(l.input_tokens)}</td><td>${fmt(l.output_tokens)}</td>
      </tr>
    `).join('') || '<tr><td colspan="7">Sin peticiones aún...</td></tr>';
  } catch (e) {}
}
refresh();
setInterval(refresh, 1000);
</script>
</body>
</html>"""

    @app.get("/health")
    async def health() -> Dict[str, Any]:
        enabled = [p.name for p in cfg.providers if p.enabled]
        return {
            "status": "ok",
            "version": __version__,
            "enabled_providers": enabled,
        }

    @app.get("/status")
    async def status() -> Dict[str, Any]:
        return gw_router.status_snapshot()

    @app.get("/v1/models")
    async def list_models() -> Dict[str, Any]:
        data = []
        for p in cfg.providers:
            if not p.enabled:
                continue
            for model_id in [p.default_model, *p.fallback_models]:
                if model_id:
                    data.append(
                        {
                            "id": f"{p.name}/{model_id}",
                            "object": "model",
                            "owned_by": p.name,
                        }
                    )
        return {"object": "list", "data": data}

    @app.post("/api/event_logging/batch")
    async def event_logging_stub() -> Dict[str, str]:
        """Acknowledge Claude Code telemetry calls locally without leaking traffic."""
        return {"status": "ok"}

    @app.post("/v1/messages/count_tokens")
    async def count_tokens(
        request: Request,
        authorization: Optional[str] = Header(None),
        x_api_key: Optional[str] = Header(None),
    ) -> Dict[str, int]:
        _check_gateway_auth(cfg, authorization, x_api_key)
        body = await request.json()
        approx_chars = len(str(body.get("system", ""))) + len(str(body.get("messages", "")))
        return {"input_tokens": max(1, approx_chars // 4)}

    @app.post("/v1/messages")
    async def anthropic_messages(
        request: Request,
        authorization: Optional[str] = Header(None),
        x_api_key: Optional[str] = Header(None),
    ):
        _check_gateway_auth(cfg, authorization, x_api_key)
        body = await request.json()
        requested_model = str(body.get("model", "auto"))
        openai_payload = anthropic_to_openai(body)

        try:
            if openai_payload.get("stream"):
                stream_iter, meta = await gw_router.stream_openai(openai_payload)
                return StreamingResponse(
                    openai_sse_to_anthropic_sse(stream_iter, requested_model),
                    media_type="text/event-stream",
                    headers={
                        "Cache-Control": "no-cache",
                        "Connection": "keep-alive",
                        **meta,
                    },
                )

            openai_resp, meta = await gw_router.complete_openai(openai_payload)
            anthropic_resp = openai_to_anthropic(openai_resp, requested_model)
            return JSONResponse(content=anthropic_resp, headers=meta)
        except RuntimeError as exc:
            return JSONResponse(
                status_code=502,
                content={
                    "type": "error",
                    "error": {"type": "api_error", "message": str(exc)},
                },
            )

    @app.post("/v1/chat/completions")
    async def openai_chat_completions(
        request: Request,
        authorization: Optional[str] = Header(None),
        x_api_key: Optional[str] = Header(None),
    ):
        _check_gateway_auth(cfg, authorization, x_api_key)
        body = await request.json()

        try:
            if body.get("stream"):
                stream_iter, meta = await gw_router.stream_openai(body)
                return StreamingResponse(
                    stream_iter,
                    media_type="text/event-stream",
                    headers={
                        "Cache-Control": "no-cache",
                        "Connection": "keep-alive",
                        **meta,
                    },
                )

            resp_json, meta = await gw_router.complete_openai(body)
            return JSONResponse(content=resp_json, headers=meta)
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    return app
