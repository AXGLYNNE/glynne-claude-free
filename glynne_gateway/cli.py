"""CLI entrypoint and all-in-one Claude Code launcher for glynne-gateway."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

import httpx
import uvicorn
from dotenv import load_dotenv
from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table

from . import __version__
from .config import GatewayConfig
from .server import create_app

console = Console()
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

GLOBAL_ENV_PATH = Path.home() / ".glynne-claude-free" / ".env"
LEGACY_ENV_PATH = Path.home() / ".glynne-gateway" / ".env"

PROVIDER_GUIDE = [
    {
        "env": "GEMINI_API_KEY",
        "name": "1. Google Gemini (Recomendada #1 — Contexto 1M tokens)",
        "url": "https://aistudio.google.com/apikey",
        "steps": "Entra con tu cuenta Google → clic en 'Create API Key' → copia la llave (AIza...).",
        "why": "Soporta proyectos grandes sin lanzar error 413.",
    },
    {
        "env": "NVIDIA_API_KEY",
        "name": "2. NVIDIA NIM (Modelos abiertos: Qwen Coder, Nemotron, DeepSeek)",
        "url": "https://build.nvidia.com",
        "steps": "Inicia sesión → entra a cualquier modelo → clic en 'Get API Key' (nvapi-...).",
        "why": "Contexto de 128K ideal para editar archivos largos.",
    },
    {
        "env": "OPENROUTER_API_KEY",
        "name": "3. OpenRouter (Modelos chinos abiertos :free: Qwen3 Coder, DeepSeek)",
        "url": "https://openrouter.ai/keys",
        "steps": "Inicia sesión → 'Create Key' → copia tu llave (sk-or-...).",
        "why": "Acceso a varios modelos gratuitos :free como respaldo.",
    },
    {
        "env": "ZHIPU_API_KEY",
        "name": "4. Zhipu BigModel (GLM-4-Flash chino gratis sin límite de tokens)",
        "url": "https://open.bigmodel.cn/usercenter/apikeys",
        "steps": "Regístrate → crea una API Key → úsala gratis con glm-4-flash.",
        "why": "Sin tope mensual de tokens (solo límite por concurrencia).",
    },
    {
        "env": "GROQ_API_KEY",
        "name": "5. Groq (Ultra rápido, ideal para tareas cortas / respaldo)",
        "url": "https://console.groq.com/keys",
        "steps": "Inicia sesión → 'Create API Key' → copia tu llave (gsk_...).",
        "why": "Muy veloz, aunque su capa gratis tiene tope de 8,000 tokens/min.",
    },
]


def _load_env_files() -> None:
    """Load local .env first, then ~/.glynne-claude-free/.env (with legacy fallback)."""
    if Path(".env").exists():
        load_dotenv(Path(".env"), override=False)
    if GLOBAL_ENV_PATH.exists():
        load_dotenv(GLOBAL_ENV_PATH, override=False)
    if LEGACY_ENV_PATH.exists():
        load_dotenv(LEGACY_ENV_PATH, override=False)


def _print_banner(config: GatewayConfig) -> None:
    console.print(
        Panel.fit(
            f"[bold cyan]GLYNNE Claude Free[/bold cyan] [dim]v{__version__}[/dim]\n"
            "Usa [bold]Claude Code[/bold] gratis con [bold green]Google Gemini[/bold green] y respaldos automáticos\n"
            "[dim]Endpoints: /v1/messages (Anthropic) + /v1/chat/completions (OpenAI)[/dim]",
            border_style="cyan",
        )
    )
    table = Table(show_header=True, header_style="bold magenta")
    table.add_column("Prioridad", style="cyan", justify="right")
    table.add_column("Proveedor", style="bold")
    table.add_column("Estado")
    table.add_column("Llaves", justify="right")
    table.add_column("Modelo por defecto", style="dim")

    for p in sorted(config.providers, key=lambda x: x.priority):
        status = "[green]ACTIVO[/green]" if p.enabled else "[yellow]SIN LLAVE[/yellow]"
        table.add_row(str(p.priority), p.name, status, str(len(p.api_keys)), p.default_model)
    console.print(table)


def _upsert_global_env(updates: dict[str, str]) -> None:
    """Save or update API keys in ~/.glynne-gateway/.env cleanly."""
    GLOBAL_ENV_PATH.parent.mkdir(parents=True, exist_ok=True)
    lines = GLOBAL_ENV_PATH.read_text(encoding="utf-8").splitlines() if GLOBAL_ENV_PATH.exists() else []
    env_map: dict[str, str] = {}
    order: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        k = k.strip()
        env_map[k] = v.strip()
        order.append(k)
    for k, v in updates.items():
        env_map[k] = v
        os.environ[k] = v
        if k not in order:
            order.append(k)
    GLOBAL_ENV_PATH.write_text(
        "\n".join(f"{k}={env_map[k]}" for k in order) + "\n",
        encoding="utf-8",
    )
    if os.name == "posix":
        try:
            os.chmod(GLOBAL_ENV_PATH, 0o600)
        except OSError:
            pass


def _validate_provider_key(provider: str, api_key: str) -> tuple[bool, str]:
    """Quickly validate an API key against the provider's models endpoint."""
    try:
        if provider == "gemini":
            r = httpx.get(
                "https://generativelanguage.googleapis.com/v1beta/models",
                params={"key": api_key},
                timeout=6.0,
            )
            return (r.status_code == 200, f"HTTP {r.status_code}")
        urls = {
            "nvidia": "https://integrate.api.nvidia.com/v1/models",
            "groq": "https://api.groq.com/openai/v1/models",
            "openrouter": "https://openrouter.ai/api/v1/models",
        }
        url = urls.get(provider)
        if not url:
            return (True, "no-probe")
        r = httpx.get(url, headers={"Authorization": f"Bearer {api_key}"}, timeout=6.0)
        return (r.status_code == 200, f"HTTP {r.status_code}")
    except httpx.HTTPError as exc:
        return (False, str(exc))


def _run_setup_wizard(force: bool = False) -> GatewayConfig:
    """Simple 2-step terminal onboarding for Google Gemini and NVIDIA NIM (Nemotron 3.5)."""
    config = GatewayConfig.from_env()
    enabled_count = sum(1 for p in config.providers if p.enabled)
    if not force and enabled_count > 0:
        return config

    console.print(
        Panel.fit(
            "[bold cyan]Configuración rápida — GLYNNE Claude Free[/bold cyan]\n"
            "Usa [bold]Claude Code[/bold] gratis con [bold green]Google Gemini 3.5[/bold green] y/o [bold green]NVIDIA Nemotron 3.5[/bold green].\n\n"
            "• [bold]1. Google Gemini (Principal, 1M contexto):[/bold] [underline cyan]https://aistudio.google.com/apikey[/underline cyan]\n"
            "• [bold]2. NVIDIA NIM (Respaldo open-source Nemotron 3.5 / Qwen Coder):[/bold] [underline cyan]https://build.nvidia.com/models[/underline cyan]\n"
            "[dim]Presiona Enter en cualquiera para saltarlo (puedes pegar varias llaves separadas por coma).[/dim]",
            border_style="cyan",
        )
    )

    saved: dict[str, str] = {}

    gem_already = "[green](ya configurada)[/green] " if os.getenv("GEMINI_API_KEY") or os.getenv("GEMINI_API_KEYS") else ""
    gem_val = Prompt.ask(
        f"\n{gem_already}Pega tu [bold]GEMINI_API_KEY[/bold] (Enter para saltar)",
        default="",
        password=True,
        show_default=False,
    ).strip()
    if gem_val:
        first_gem = gem_val.split(",")[0].strip()
        ok, detail = _validate_provider_key("gemini", first_gem)
        console.print(
            f"[green]✓ GEMINI_API_KEY válida ({detail})[/green]"
            if ok
            else f"[yellow]⚠ No se pudo verificar GEMINI_API_KEY ({detail}); se guardará de todas formas.[/yellow]"
        )
        saved["GEMINI_API_KEYS" if "," in gem_val else "GEMINI_API_KEY"] = gem_val

    nv_already = "[green](ya configurada)[/green] " if os.getenv("NVIDIA_API_KEY") or os.getenv("NVIDIA_API_KEYS") else ""
    nv_val = Prompt.ask(
        f"\n{nv_already}Pega tu [bold]NVIDIA_API_KEY[/bold] para Nemotron 3.5 (Enter para saltar)",
        default="",
        password=True,
        show_default=False,
    ).strip()
    if nv_val:
        first_nv = nv_val.split(",")[0].strip()
        ok, detail = _validate_provider_key("nvidia", first_nv)
        console.print(
            f"[green]✓ NVIDIA_API_KEY válida ({detail})[/green]"
            if ok
            else f"[yellow]⚠ No se pudo verificar NVIDIA_API_KEY ({detail}); se guardará de todas formas.[/yellow]"
        )
        saved["NVIDIA_API_KEYS" if "," in nv_val else "NVIDIA_API_KEY"] = nv_val

    if saved:
        _upsert_global_env(saved)
        console.print(f"\n[bold green]✓ {len(saved)} configuración(es) guardada(s) en {GLOBAL_ENV_PATH}[/bold green]\n")

    updated = GatewayConfig.from_env()
    if not any(p.enabled for p in updated.providers):
        console.print("[red]Debes pegar al menos 1 API key (Gemini o NVIDIA) para continuar. Ejecuta `glynne-claude-free setup`.[/red]")
        sys.exit(1)
    return updated


def _ensure_api_key_interactive(config: GatewayConfig) -> GatewayConfig:
    """Launch 1-step Gemini setup if no API key is configured."""
    if not any(p.enabled for p in config.providers):
        return _run_setup_wizard(force=True)
    return config


def _find_claude_bin() -> Optional[str]:
    """Locate claude CLI across PATH and common macOS/Linux/Windows install paths."""
    found = shutil.which("claude")
    if found:
        return found
    candidates = [
        Path.home() / ".local" / "bin" / "claude",
        Path.home() / ".npm-global" / "bin" / "claude",
    ]
    if sys.platform == "win32":
        appdata = os.getenv("APPDATA", "")
        if appdata:
            candidates.append(Path(appdata) / "npm" / "claude.cmd")
        candidates.append(Path.home() / ".local" / "bin" / "claude.exe")
    for cand in candidates:
        if cand.exists():
            return str(cand)
    return None


def _ensure_claude_cli() -> str:
    """Ensure Claude Code CLI is installed automatically (npm, macOS/Linux curl, or Windows PowerShell)."""
    claude_bin = _find_claude_bin()
    if claude_bin:
        return claude_bin

    console.print("[cyan]Claude Code no detectado. Instalando automáticamente...[/cyan]")
    npm_bin = shutil.which("npm")
    if npm_bin:
        res = subprocess.run([npm_bin, "install", "-g", "@anthropic-ai/claude-code"], check=False)
        if res.returncode == 0:
            claude_bin = _find_claude_bin()
            if claude_bin:
                console.print("[green]Claude Code instalado correctamente vía npm.[/green]")
                return claude_bin

    if sys.platform == "win32":
        ps_bin = shutil.which("powershell") or shutil.which("pwsh")
        if ps_bin:
            console.print("[cyan]Intentando instalación oficial en Windows...[/cyan]")
            res = subprocess.run(
                [ps_bin, "-NoProfile", "-Command", "irm https://claude.ai/install.ps1 | iex"],
                check=False,
            )
            claude_bin = _find_claude_bin()
            if res.returncode == 0 and claude_bin:
                console.print("[green]Claude Code instalado correctamente.[/green]")
                return claude_bin
    else:
        curl_bin = shutil.which("curl")
        if curl_bin:
            console.print("[cyan]Intentando instalación oficial de Claude Code...[/cyan]")
            res = subprocess.run(
                ["bash", "-c", "curl -fsSL https://claude.ai/install.sh | bash"],
                check=False,
            )
            claude_bin = _find_claude_bin()
            if res.returncode == 0 and claude_bin:
                console.print("[green]Claude Code instalado correctamente.[/green]")
                return claude_bin

    console.print(
        "[red]No se pudo instalar `claude` automáticamente. Instala Node.js (npm) y ejecuta:[/red]\n"
        "  npm install -g @anthropic-ai/claude-code"
    )
    sys.exit(1)


def _ensure_claude_onboarding() -> None:
    """Skip Anthropic's interactive login/onboarding screen when routing via local gateway."""
    claude_cfg = Path.home() / ".claude.json"
    data = {}
    if claude_cfg.exists():
        try:
            data = json.loads(claude_cfg.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            data = {}
    if not isinstance(data, dict):
        data = {}
    if data.get("hasCompletedOnboarding") is True:
        return
    data["hasCompletedOnboarding"] = True
    claude_cfg.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _pick_free_port(host: str, preferred_port: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex((host, preferred_port)) != 0:
            return preferred_port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def _start_background_server(config: GatewayConfig, host: str, port: int) -> uvicorn.Server:
    app = create_app(config=config)
    uv_config = uvicorn.Config(app, host=host, port=port, log_level="warning")
    server = uvicorn.Server(uv_config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    health_url = f"http://{host}:{port}/health"
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            r = httpx.get(health_url, timeout=1.0)
            if r.status_code == 200:
                return server
        except httpx.HTTPError:
            pass
        time.sleep(0.15)
    raise RuntimeError(f"Gateway did not become healthy on {health_url}")


def cmd_start(args: argparse.Namespace) -> int:
    _load_env_files()
    config = GatewayConfig.from_env()
    host = args.host or config.host
    port = args.port or config.port
    _print_banner(config)

    if not any(p.enabled for p in config.providers):
        console.print("[bold red]Aviso:[/bold red] Configura al menos una API key en .env.")

    console.print(
        f"\n[bold green]Escuchando en[/bold green] http://{host}:{port}\n"
        f"  Claude Code: [cyan]ANTHROPIC_BASE_URL=http://{host}:{port} ANTHROPIC_API_KEY=glynne-local claude[/cyan]\n"
        f"  OpenAI SDK : [cyan]OPENAI_BASE_URL=http://{host}:{port}/v1[/cyan]\n"
    )
    uvicorn.run(create_app(config=config), host=host, port=port, log_level="info")
    return 0


def cmd_setup(_args: argparse.Namespace) -> int:
    _load_env_files()
    config = _run_setup_wizard(force=True)
    _print_banner(config)
    return 0


def cmd_reset(args: argparse.Namespace) -> int:
    """Remove saved API keys and local configuration in ~/.glynne-gateway."""
    if not GLOBAL_ENV_PATH.parent.exists():
        console.print("[yellow]No hay configuración guardada en ~/.glynne-gateway.[/yellow]")
        return 0

    if not args.yes:
        ans = Prompt.ask(
            f"¿Seguro que quieres borrar {GLOBAL_ENV_PATH.parent} y todas tus API keys guardadas? (s/N)",
            default="n",
        ).strip().lower()
        if ans not in ("s", "si", "y", "yes"):
            console.print("[dim]Cancelado.[/dim]")
            return 0

    shutil.rmtree(GLOBAL_ENV_PATH.parent, ignore_errors=True)
    console.print(f"[bold green]✓ Eliminado {GLOBAL_ENV_PATH.parent}[/bold green]")
    return 0


def _render_monitor_view(status_data: dict) -> Panel:
    providers = status_data.get("providers", [])
    gemini = next((p for p in providers if p.get("name") == "gemini"), {})

    g_summary = (
        f"[bold green]Google Gemini Hoy ({status_data.get('date', '')}):[/bold green] "
        f"[bold]{gemini.get('requests', 0):,}[/bold] reqs · "
        f"[bold]{gemini.get('total_tokens', 0):,}[/bold] tokens "
        f"([dim]in {gemini.get('input_tokens', 0):,} / out {gemini.get('output_tokens', 0):,}[/dim]) · "
        f"[cyan]{gemini.get('rpm', 0)} RPM[/cyan] · [cyan]{gemini.get('tpm', 0):,} TPM[/cyan] · "
        f"[bold yellow]Ahorrados: ~{status_data.get('tokens_saved', 0):,}[/bold yellow]"
    )

    ptable = Table(show_header=True, header_style="bold magenta", expand=True)
    ptable.add_column("Proveedor", style="bold")
    ptable.add_column("Estado")
    ptable.add_column("Reqs", justify="right")
    ptable.add_column("Errs", justify="right")
    ptable.add_column("Tokens Hoy", justify="right")
    ptable.add_column("RPM", justify="right")
    ptable.add_column("TPM", justify="right")

    for p in providers:
        st = "[green]ACTIVO[/green]" if p.get("enabled") else "[yellow]SIN LLAVE[/yellow]"
        ptable.add_row(
            p.get("name", ""),
            st,
            f"{p.get('requests', 0):,}",
            f"{p.get('errors', 0):,}",
            f"{p.get('total_tokens', 0):,}",
            str(p.get("rpm", 0)),
            f"{p.get('tpm', 0):,}",
        )

    ltable = Table(show_header=True, header_style="bold cyan", expand=True, title="Últimas peticiones en vivo")
    ltable.add_column("Hora", style="dim")
    ltable.add_column("Proveedor")
    ltable.add_column("Modelo")
    ltable.add_column("HTTP", justify="right")
    ltable.add_column("Latencia", justify="right")
    ltable.add_column("In/Out", justify="right")
    for log in status_data.get("recent_requests", [])[:8]:
        code = log.get("status", 0)
        code_str = f"[green]{code}[/green]" if code == 200 else f"[red]{code}[/red]"
        ltable.add_row(
            str(log.get("ts", "")),
            str(log.get("provider", "")),
            str(log.get("model", "")),
            code_str,
            f"{log.get('latency_ms', 0)}ms",
            f"{log.get('input_tokens', 0)}/{log.get('output_tokens', 0)}",
        )

    layout = Layout()
    layout.split_column(
        Layout(Panel(g_summary, border_style="green"), size=3),
        Layout(ptable, size=10),
        Layout(ltable),
    )
    return Panel(
        layout,
        title=f"[bold cyan]GLYNNE Claude Free — Monitor en Tiempo Real[/bold cyan] (Uptime: {status_data.get('uptime_seconds', 0)}s)",
        subtitle="[dim]Ctrl+C para salir[/dim]",
        border_style="cyan",
    )


def cmd_monitor(args: argparse.Namespace) -> int:
    _load_env_files()
    config = GatewayConfig.from_env()
    host = args.host or config.host
    port = args.port or config.port
    url = f"http://{host}:{port}/status"

    try:
        with Live(console=console, refresh_per_second=1, screen=True) as live:
            while True:
                try:
                    resp = httpx.get(url, timeout=1.5)
                    if resp.status_code == 200:
                        live.update(_render_monitor_view(resp.json()))
                    else:
                        live.update(Panel(f"[red]HTTP {resp.status_code} desde {url}[/red]"))
                except httpx.HTTPError:
                    live.update(Panel(f"[yellow]Esperando gateway en {url}...[/yellow]"))
                time.sleep(1.0)
    except KeyboardInterrupt:
        return 0


def cmd_doctor(_args: argparse.Namespace) -> int:
    """Run full environment and API key health diagnostics."""
    _load_env_files()
    config = GatewayConfig.from_env()
    table = Table(title=f"GLYNNE Claude Free v{__version__} — Doctor", show_header=True)
    table.add_column("Componente", style="bold")
    table.add_column("Estado")
    table.add_column("Detalle", style="dim")

    table.add_row("Sistema / Python", "[green]OK[/green]", f"{sys.platform} · Python {sys.version.split()[0]}")
    claude_bin = _find_claude_bin()
    table.add_row(
        "Claude Code CLI",
        "[green]OK[/green]" if claude_bin else "[yellow]NO INSTALADO[/yellow]",
        claude_bin or "Se instalará automáticamente al correr `glynne-claude-free`",
    )
    npm_bin = shutil.which("npm")
    table.add_row("Node / npm", "[green]OK[/green]" if npm_bin else "[yellow]FALTA[/yellow]", npm_bin or "Opcional si usas instalador oficial")

    for p in config.providers:
        if not p.enabled:
            continue
        ok, detail = _validate_provider_key(p.name, p.api_keys[0])
        table.add_row(
            f"API {p.name}",
            "[green]VÁLIDA[/green]" if ok else "[red]ERROR[/red]",
            f"{len(p.api_keys)} llave(s) · {detail}",
        )

    console.print(table)
    return 0


def cmd_status(_args: argparse.Namespace) -> int:
    _load_env_files()
    _print_banner(GatewayConfig.from_env())
    return 0


def cmd_claude(args: argparse.Namespace) -> int:
    _load_env_files()
    config = GatewayConfig.from_env()
    base_url = f"http://{config.host}:{config.port}"
    env = os.environ.copy()
    env["ANTHROPIC_BASE_URL"] = base_url
    env["ANTHROPIC_API_KEY"] = config.gateway_api_key or "glynne-local"
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"

    if args.print_only:
        console.print(f"export ANTHROPIC_BASE_URL={base_url}")
        console.print(f"export ANTHROPIC_API_KEY={env['ANTHROPIC_API_KEY']}")
        console.print("export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1")
        return 0

    active = next((p for p in sorted(config.providers, key=lambda x: x.priority) if p.enabled), None)
    if active:
        env["ANTHROPIC_MODEL"] = f"{active.name}/{active.default_model}"
    claude_bin = _ensure_claude_cli()
    _ensure_claude_onboarding()
    return subprocess.run([claude_bin, *args.claude_args], env=env, check=False).returncode


def cmd_run(args: argparse.Namespace) -> int:
    """All-in-one: show banner, ensure key & Claude CLI, start gateway, launch Claude."""
    _load_env_files()
    config = _ensure_api_key_interactive(GatewayConfig.from_env())
    _print_banner(config)

    claude_bin = _ensure_claude_cli()
    _ensure_claude_onboarding()
    host = config.host
    port = _pick_free_port(host, config.port)

    console.print(f"\n[cyan]Iniciando GLYNNE Gateway en http://{host}:{port}...[/cyan]")
    server = _start_background_server(config, host, port)
    console.print(
        f"[bold green]GLYNNE Claude Free listo.[/bold green] Monitor en vivo: [underline cyan]http://{host}:{port}/[/underline cyan] "
        "(o ejecuta [cyan]glynne-claude-free monitor[/cyan] en otra terminal). Abriendo Claude Code...\n"
    )

    env = os.environ.copy()
    env["ANTHROPIC_BASE_URL"] = f"http://{host}:{port}"
    env["ANTHROPIC_API_KEY"] = config.gateway_api_key or "glynne-local"
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    if args.model:
        env["ANTHROPIC_MODEL"] = args.model
    else:
        active = next((p for p in sorted(config.providers, key=lambda x: x.priority) if p.enabled), None)
        if active:
            env["ANTHROPIC_MODEL"] = f"{active.name}/{active.default_model}"

    try:
        proc = subprocess.run([claude_bin, *args.claude_args], env=env, check=False)
        return proc.returncode
    finally:
        server.should_exit = True


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="glynne-claude-free",
        description="GLYNNE Claude Free — Run Claude Code with free Gemini & multi-provider fallback",
    )
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="All-in-one: setup, start gateway, and launch Claude Code")
    p_run.add_argument("--model", default=None, help="Optional provider/model override (e.g. groq/llama-3.3-70b-versatile)")
    p_run.add_argument("claude_args", nargs=argparse.REMAINDER, help="Extra args for claude")
    p_run.set_defaults(func=cmd_run)

    p_start = sub.add_parser("start", help="Start the gateway server only")
    p_start.add_argument("--host", default=None, help="Bind host (default: 127.0.0.1)")
    p_start.add_argument("--port", type=int, default=None, help="Bind port (default: 20129)")
    p_start.set_defaults(func=cmd_start)

    p_status = sub.add_parser("status", help="Show configured providers and keys")
    p_status.set_defaults(func=cmd_status)

    p_setup = sub.add_parser("setup", help="Interactive guide to set your free Gemini API key")
    p_setup.set_defaults(func=cmd_setup)

    p_reset = sub.add_parser("reset", help="Delete saved API keys and ~/.glynne-gateway config")
    p_reset.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt")
    p_reset.set_defaults(func=cmd_reset)

    p_monitor = sub.add_parser("monitor", help="Live real-time terminal dashboard for Gemini & provider token usage")
    p_monitor.add_argument("--host", default=None, help="Gateway host (default: 127.0.0.1)")
    p_monitor.add_argument("--port", type=int, default=None, help="Gateway port (default: 20129)")
    p_monitor.set_defaults(func=cmd_monitor)

    p_doctor = sub.add_parser("doctor", help="Check OS, Python, Claude CLI, and validate configured API keys")
    p_doctor.set_defaults(func=cmd_doctor)

    p_claude = sub.add_parser("claude", help="Launch Claude Code against an already-running gateway")
    p_claude.add_argument("--print-only", action="store_true", help="Only print env exports")
    p_claude.add_argument("claude_args", nargs=argparse.REMAINDER, help="Args passed to claude")
    p_claude.set_defaults(func=cmd_claude)

    args = parser.parse_args(argv)
    if args.command is None:
        return cmd_run(argparse.Namespace(model=None, claude_args=[]))
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
