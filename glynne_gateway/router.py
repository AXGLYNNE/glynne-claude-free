"""Quota-aware multi-provider router with real-time token/RPM/TPM tracking and failover."""

from __future__ import annotations

import itertools
import json
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, AsyncIterator, Deque, Dict, List, Optional, Tuple

import httpx

from .compressor import compact_openai_payload_with_stats
from .config import GatewayConfig, ProviderConfig
from .translator import _TOOL_EXTRA_CONTENT

# HTTP status codes that trigger cooldown + failover to next key/provider
RETRYABLE_STATUSES = {402, 404, 408, 413, 429, 500, 502, 503, 504}
DEFAULT_USAGE_PATH = Path.home() / ".glynne-gateway" / "usage.json"


@dataclass
class KeyState:
    """Tracks health, cooldown, and real-time token/RPM/TPM usage for a single API key."""

    provider: str
    key: str
    cooldown_until: float = 0.0
    total_requests: int = 0
    total_errors: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    last_error: str = ""
    _recent_events: Deque[Tuple[float, int]] = field(default_factory=deque)

    @property
    def is_available(self) -> bool:
        return time.monotonic() >= self.cooldown_until

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def _prune_window(self, now: float) -> None:
        cutoff = now - 60.0
        while self._recent_events and self._recent_events[0][0] < cutoff:
            self._recent_events.popleft()

    def record_usage(self, prompt_tokens: int, completion_tokens: int) -> None:
        now = time.monotonic()
        self.input_tokens += max(0, prompt_tokens)
        self.output_tokens += max(0, completion_tokens)
        self._recent_events.append((now, max(0, prompt_tokens) + max(0, completion_tokens)))
        self._prune_window(now)

    def window_stats(self) -> Tuple[int, int]:
        """Return (rpm, tpm) over the last 60 seconds."""
        now = time.monotonic()
        self._prune_window(now)
        rpm = len(self._recent_events)
        tpm = sum(tok for _, tok in self._recent_events)
        return rpm, tpm


@dataclass
class RouteCandidate:
    """A resolved (provider, key_state, model) tuple to attempt."""

    provider: ProviderConfig
    key_state: KeyState
    model: str


class ProviderRouter:
    """Selects healthy upstream providers/keys, tracks usage in real time, and handles failover."""

    def __init__(
        self,
        config: GatewayConfig,
        client: Optional[httpx.AsyncClient] = None,
        usage_path: Optional[Path] = DEFAULT_USAGE_PATH,
    ):
        self.config = config
        self._client = client
        self._owns_client = client is None
        self._usage_path = usage_path
        self._key_states: Dict[str, List[KeyState]] = {}
        self._rr_counters: Dict[str, itertools.count] = {}
        self._recent_logs: Deque[Dict[str, Any]] = deque(maxlen=25)
        self.tokens_saved_today: int = 0
        self.started_at = time.time()

        for p in sorted(config.providers, key=lambda x: x.priority):
            states = [KeyState(provider=p.name, key=k) for k in p.api_keys]
            self._key_states[p.name] = states
            self._rr_counters[p.name] = itertools.count()

        self._load_daily_usage()

    def _load_daily_usage(self) -> None:
        if not self._usage_path or not self._usage_path.exists():
            return
        try:
            data = json.loads(self._usage_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        today = date.today().isoformat()
        if data.get("date") != today:
            return
        self.tokens_saved_today = int(data.get("tokens_saved", 0))
        saved_providers = data.get("providers", {})
        for pname, states in self._key_states.items():
            p_data = saved_providers.get(pname)
            if not isinstance(p_data, dict) or not states:
                continue
            states[0].total_requests = int(p_data.get("requests", 0))
            states[0].total_errors = int(p_data.get("errors", 0))
            states[0].input_tokens = int(p_data.get("input_tokens", 0))
            states[0].output_tokens = int(p_data.get("output_tokens", 0))

    def _save_daily_usage(self) -> None:
        if not self._usage_path:
            return
        try:
            self._usage_path.parent.mkdir(parents=True, exist_ok=True)
            providers_out: Dict[str, Any] = {}
            for pname, states in self._key_states.items():
                providers_out[pname] = {
                    "requests": sum(s.total_requests for s in states),
                    "errors": sum(s.total_errors for s in states),
                    "input_tokens": sum(s.input_tokens for s in states),
                    "output_tokens": sum(s.output_tokens for s in states),
                }
            payload = {
                "date": date.today().isoformat(),
                "tokens_saved": self.tokens_saved_today,
                "providers": providers_out,
            }
            self._usage_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _log_request(
        self,
        provider: str,
        model: str,
        status: int,
        latency_ms: int,
        in_tok: int = 0,
        out_tok: int = 0,
    ) -> None:
        self._recent_logs.appendleft(
            {
                "ts": time.strftime("%H:%M:%S"),
                "provider": provider,
                "model": model,
                "status": status,
                "latency_ms": latency_ms,
                "input_tokens": in_tok,
                "output_tokens": out_tok,
            }
        )

    async def get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            # Agile 35s read timeout so slow/stalled upstreams fail over quickly
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(35.0, connect=10.0))
        return self._client

    async def close(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    def resolve_candidates(self, requested_model: str) -> List[RouteCandidate]:
        """Build ordered list of (provider, key, model) candidates for a request."""
        explicit_provider: Optional[str] = None
        explicit_model: Optional[str] = None

        if "/" in requested_model:
            prefix, rest = requested_model.split("/", 1)
            if prefix in self._key_states:
                explicit_provider = prefix
                explicit_model = rest

        ordered_providers = sorted(
            [p for p in self.config.providers if p.enabled],
            key=lambda p: (0 if p.name == explicit_provider else 1, p.priority),
        )

        candidates: List[RouteCandidate] = []
        for provider in ordered_providers:
            states = self._key_states.get(provider.name, [])
            if not states:
                continue

            offset = next(self._rr_counters[provider.name]) % len(states)
            rotated = states[offset:] + states[:offset]
            available = [s for s in rotated if s.is_available]
            if not available:
                available = sorted(rotated, key=lambda s: s.cooldown_until)[:1]

            if explicit_provider == provider.name and explicit_model:
                models_to_try = [
                    explicit_model,
                    *[
                        m
                        for m in (provider.default_model, *provider.fallback_models)
                        if m and m != explicit_model
                    ],
                ]
            elif requested_model.startswith("claude-") or requested_model in ("auto", "default", ""):
                models_to_try = [provider.default_model, *provider.fallback_models]
            elif explicit_provider is None and provider.name == "openrouter" and ":free" in requested_model:
                models_to_try = [requested_model]
            else:
                models_to_try = [provider.default_model, *provider.fallback_models]

            for model_to_use in models_to_try:
                if not model_to_use:
                    continue
                for key_state in available:
                    candidates.append(
                        RouteCandidate(provider=provider, key_state=key_state, model=model_to_use)
                    )

        return candidates

    def _mark_failure(self, candidate: RouteCandidate, reason: str, cooldown: bool) -> None:
        candidate.key_state.total_errors += 1
        candidate.key_state.last_error = reason
        if cooldown:
            candidate.key_state.cooldown_until = time.monotonic() + candidate.provider.cooldown_seconds
        self._save_daily_usage()

    def _prepare_payload(self, payload: Dict[str, Any], model: str, provider_name: str = "") -> Dict[str, Any]:
        body = {**payload, "model": model}
        if self.config.compress_context:
            max_sys = 2800 if provider_name == "groq" else 12000
            max_desc = 120 if provider_name == "groq" else 300
            body, saved = compact_openai_payload_with_stats(
                body,
                max_tool_output_chars=self.config.max_tool_output_chars,
                max_system_chars=max_sys,
                max_tool_desc_chars=max_desc,
            )
            self.tokens_saved_today += saved
        if provider_name == "gemini" and isinstance(body.get("messages"), list):
            patched_msgs = []
            for msg in body["messages"]:
                if msg.get("role") == "assistant" and isinstance(msg.get("tool_calls"), list):
                    new_tcs = []
                    for tc in msg["tool_calls"]:
                        tc_id = tc.get("id", "")
                        extra = _TOOL_EXTRA_CONTENT.get(tc_id) or {
                            "google": {"thought_signature": "skip_thought_signature_validator"}
                        }
                        new_tcs.append({**tc, "extra_content": extra})
                    msg = {**msg, "tool_calls": new_tcs}
                patched_msgs.append(msg)
            body["messages"] = patched_msgs
        return body

    async def complete_openai(
        self, payload: Dict[str, Any]
    ) -> Tuple[Dict[str, Any], Dict[str, str]]:
        """Execute a non-streaming OpenAI chat completion with automatic failover."""
        requested_model = str(payload.get("model", "auto"))
        candidates = self.resolve_candidates(requested_model)
        if not candidates:
            raise RuntimeError(
                "No enabled providers configured. Run `glynne-gateway setup` to add your GEMINI_API_KEY."
            )

        client = await self.get_client()
        errors: List[str] = []

        for candidate in candidates:
            t0 = time.monotonic()
            candidate.key_state.total_requests += 1
            body = self._prepare_payload(payload, candidate.model, candidate.provider.name)
            body["stream"] = False
            url = f"{candidate.provider.base_url.rstrip('/')}/chat/completions"
            headers = {
                "Authorization": f"Bearer {candidate.key_state.key}",
                "Content-Type": "application/json",
                **candidate.provider.extra_headers,
            }

            try:
                resp = await client.post(
                    url, json=body, headers=headers, timeout=candidate.provider.timeout_seconds
                )
            except httpx.HTTPError as exc:
                msg = f"{candidate.provider.name}: network error ({exc})"
                errors.append(msg)
                self._mark_failure(candidate, msg, cooldown=True)
                self._log_request(candidate.provider.name, candidate.model, 0, int((time.monotonic() - t0) * 1000))
                continue

            latency_ms = int((time.monotonic() - t0) * 1000)
            if resp.status_code == 200:
                data = resp.json()
                usage = data.get("usage") or {}
                in_tok = int(usage.get("prompt_tokens", 0))
                out_tok = int(usage.get("completion_tokens", 0))
                candidate.key_state.record_usage(in_tok, out_tok)
                self._save_daily_usage()
                self._log_request(candidate.provider.name, candidate.model, 200, latency_ms, in_tok, out_tok)
                meta = {
                    "X-Glynne-Provider": candidate.provider.name,
                    "X-Glynne-Model": candidate.model,
                }
                return data, meta

            msg = f"{candidate.provider.name} ({candidate.model}): HTTP {resp.status_code} {resp.text[:200]}"
            errors.append(msg)
            self._log_request(candidate.provider.name, candidate.model, resp.status_code, latency_ms)
            self._mark_failure(
                candidate, msg, cooldown=resp.status_code in RETRYABLE_STATUSES or resp.status_code == 401
            )

        raise RuntimeError("All upstream providers failed: " + " | ".join(errors))

    async def stream_openai(
        self, payload: Dict[str, Any]
    ) -> Tuple[AsyncIterator[bytes], Dict[str, str]]:
        """Open an SSE stream from the first healthy upstream provider, recording usage in real time."""
        requested_model = str(payload.get("model", "auto"))
        candidates = self.resolve_candidates(requested_model)
        if not candidates:
            raise RuntimeError(
                "No enabled providers configured. Run `glynne-gateway setup` to add your GEMINI_API_KEY."
            )

        client = await self.get_client()
        errors: List[str] = []

        for candidate in candidates:
            t0 = time.monotonic()
            candidate.key_state.total_requests += 1
            body = self._prepare_payload(payload, candidate.model, candidate.provider.name)
            body["stream"] = True
            body["stream_options"] = {"include_usage": True}
            url = f"{candidate.provider.base_url.rstrip('/')}/chat/completions"
            headers = {
                "Authorization": f"Bearer {candidate.key_state.key}",
                "Content-Type": "application/json",
                **candidate.provider.extra_headers,
            }

            req = client.build_request(
                "POST", url, json=body, headers=headers, timeout=candidate.provider.timeout_seconds
            )
            try:
                resp = await client.send(req, stream=True)
            except httpx.HTTPError as exc:
                msg = f"{candidate.provider.name}: stream connect error ({exc})"
                errors.append(msg)
                self._mark_failure(candidate, msg, cooldown=True)
                self._log_request(candidate.provider.name, candidate.model, 0, int((time.monotonic() - t0) * 1000))
                continue

            if resp.status_code == 200:
                meta = {
                    "X-Glynne-Provider": candidate.provider.name,
                    "X-Glynne-Model": candidate.model,
                }
                router_ref = self

                async def _byte_iter() -> AsyncIterator[bytes]:
                    in_tok = 0
                    out_tok = 0
                    try:
                        async for line in resp.aiter_lines():
                            if line.startswith("data:"):
                                data_str = line[5:].strip()
                                if data_str and data_str != "[DONE]":
                                    try:
                                        chunk = json.loads(data_str)
                                        usage = chunk.get("usage")
                                        if isinstance(usage, dict):
                                            in_tok = int(usage.get("prompt_tokens", in_tok))
                                            out_tok = int(usage.get("completion_tokens", out_tok))
                                    except json.JSONDecodeError:
                                        pass
                            if line:
                                yield (line + "\n").encode("utf-8")
                            else:
                                yield b"\n"
                    finally:
                        await resp.aclose()
                        candidate.key_state.record_usage(in_tok, out_tok)
                        router_ref._save_daily_usage()
                        router_ref._log_request(
                            candidate.provider.name,
                            candidate.model,
                            200,
                            int((time.monotonic() - t0) * 1000),
                            in_tok,
                            out_tok,
                        )

                return _byte_iter(), meta

            err_body = (await resp.aread()).decode("utf-8", errors="replace")[:200]
            await resp.aclose()
            latency_ms = int((time.monotonic() - t0) * 1000)
            msg = f"{candidate.provider.name} ({candidate.model}): HTTP {resp.status_code} {err_body}"
            errors.append(msg)
            self._log_request(candidate.provider.name, candidate.model, resp.status_code, latency_ms)
            self._mark_failure(
                candidate, msg, cooldown=resp.status_code in RETRYABLE_STATUSES or resp.status_code == 401
            )

        raise RuntimeError("All upstream providers failed: " + " | ".join(errors))

    def status_snapshot(self) -> Dict[str, Any]:
        """Return live health, RPM/TPM, token counters, and recent request logs."""
        now = time.monotonic()
        providers_info = []
        for p in sorted(self.config.providers, key=lambda x: x.priority):
            states = self._key_states.get(p.name, [])
            rpm_total = 0
            tpm_total = 0
            for s in states:
                r, t = s.window_stats()
                rpm_total += r
                tpm_total += t

            in_tok = sum(s.input_tokens for s in states)
            out_tok = sum(s.output_tokens for s in states)
            providers_info.append(
                {
                    "name": p.name,
                    "enabled": p.enabled,
                    "priority": p.priority,
                    "default_model": p.default_model,
                    "keys_total": len(states),
                    "keys_available": sum(1 for s in states if s.is_available),
                    "requests": sum(s.total_requests for s in states),
                    "errors": sum(s.total_errors for s in states),
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "total_tokens": in_tok + out_tok,
                    "rpm": rpm_total,
                    "tpm": tpm_total,
                    "cooldown_remaining_s": max(
                        0,
                        int(min((s.cooldown_until - now for s in states), default=0)),
                    ),
                    "last_error": next((s.last_error for s in states if s.last_error), ""),
                }
            )
        return {
            "date": date.today().isoformat(),
            "uptime_seconds": int(time.time() - self.started_at),
            "compress_context": self.config.compress_context,
            "tokens_saved": self.tokens_saved_today,
            "providers": providers_info,
            "recent_requests": list(self._recent_logs),
        }
