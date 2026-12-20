"""Configuration and provider catalog for glynne-gateway."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, List


@dataclass(frozen=True)
class ProviderConfig:
    """Configuration for a single upstream LLM provider."""

    name: str
    base_url: str
    api_keys: List[str] = field(default_factory=list)
    default_model: str = ""
    fallback_models: List[str] = field(default_factory=list)
    priority: int = 10
    cooldown_seconds: int = 60
    timeout_seconds: float = 90.0
    extra_headers: Dict[str, str] = field(default_factory=dict)

    @property
    def enabled(self) -> bool:
        return len(self.api_keys) > 0


def _parse_keys(*env_names: str) -> List[str]:
    """Read single or comma-separated API keys from environment variables."""
    keys: List[str] = []
    for name in env_names:
        raw = os.getenv(name, "")
        if not raw:
            continue
        for item in raw.split(","):
            cleaned = item.strip()
            if cleaned and cleaned not in keys:
                keys.append(cleaned)
    return keys


@dataclass
class GatewayConfig:
    """Runtime settings for the gateway server and upstream providers."""

    host: str = field(default_factory=lambda: os.getenv("GLYNNE_GATEWAY_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(os.getenv("GLYNNE_GATEWAY_PORT", "20129")))
    gateway_api_key: str = field(default_factory=lambda: os.getenv("GLYNNE_GATEWAY_API_KEY", ""))
    compress_context: bool = field(
        default_factory=lambda: os.getenv("GLYNNE_COMPRESS_CONTEXT", "true").lower() in ("1", "true", "yes")
    )
    max_tool_output_chars: int = field(
        default_factory=lambda: int(os.getenv("GLYNNE_MAX_TOOL_OUTPUT_CHARS", "12000"))
    )
    providers: List[ProviderConfig] = field(default_factory=list)

    @classmethod
    def from_env(cls) -> "GatewayConfig":
        """Build gateway configuration from environment variables."""
        providers = [
            ProviderConfig(
                name="gemini",
                base_url=os.getenv(
                    "GEMINI_OPENAI_BASE_URL",
                    "https://generativelanguage.googleapis.com/v1beta/openai",
                ),
                api_keys=_parse_keys("GEMINI_API_KEYS", "GEMINI_API_KEY", "GOOGLE_API_KEY"),
                default_model=os.getenv("GEMINI_DEFAULT_MODEL", "gemini-3.5-flash-lite"),
                fallback_models=["gemini-flash-latest", "gemini-3-flash-preview"],
                priority=1,
                cooldown_seconds=60,
            ),
            ProviderConfig(
                name="nvidia",
                base_url=os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1"),
                api_keys=_parse_keys("NVIDIA_API_KEYS", "NVIDIA_API_KEY"),
                default_model=os.getenv("NVIDIA_DEFAULT_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
                fallback_models=[
                    "moonshotai/kimi-k3.1-pro",
                    "nvidia/nemotron-3.5-lightning-30b-a3b",
                    "qwen/qwen2.5-coder-32b-instruct",
                    "deepseek-ai/deepseek-r1",
                ],
                priority=2,
                cooldown_seconds=60,
            ),
            ProviderConfig(
                name="openrouter",
                base_url=os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
                api_keys=_parse_keys("OPENROUTER_API_KEYS", "OPENROUTER_API_KEY"),
                default_model=os.getenv(
                    "OPENROUTER_DEFAULT_MODEL", "qwen/qwen3-coder:free"
                ),
                fallback_models=[
                    "deepseek/deepseek-r1-0528:free",
                    "meta-llama/llama-3.3-70b-instruct:free",
                    "google/gemma-3-27b-it:free",
                ],
                priority=3,
                cooldown_seconds=90,
                extra_headers={
                    "HTTP-Referer": os.getenv("OPENROUTER_REFERER", "https://axglynne.com"),
                    "X-Title": os.getenv("OPENROUTER_TITLE", "GLYNNE Gateway"),
                },
            ),
            ProviderConfig(
                name="zhipu",
                base_url=os.getenv("ZHIPU_BASE_URL", "https://open.bigmodel.cn/api/paas/v4"),
                api_keys=_parse_keys("ZHIPU_API_KEYS", "ZHIPU_API_KEY"),
                default_model=os.getenv("ZHIPU_DEFAULT_MODEL", "glm-4-flash"),
                fallback_models=["glm-4.5-flash"],
                priority=4,
                cooldown_seconds=60,
            ),
            ProviderConfig(
                name="groq",
                base_url=os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1"),
                api_keys=_parse_keys("GROQ_API_KEYS", "GROQ_API_KEY"),
                default_model=os.getenv("GROQ_DEFAULT_MODEL", "openai/gpt-oss-120b"),
                fallback_models=["qwen/qwen3.8-27b", "openai/gpt-oss-20b"],
                priority=5,
                cooldown_seconds=60,
            ),
        ]
        return cls(providers=providers)
