<p align="center">
  <a href="https://axglynne.com">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="./assets/glynne-logo-dark.svg" />
      <source media="(prefers-color-scheme: light)" srcset="./assets/glynne-logo-light.svg" />
      <img src="./assets/glynne-logo-dark.svg" alt="AXGLYNNE Logo" height="90" />
    </picture>
  </a>
  &nbsp;&nbsp;&nbsp;&nbsp;
  <img src="./assets/claude-code-logo.svg" alt="Claude Code Logo" height="90" />
</p>

<h1 align="center">glynne-claude-free</h1>

<p align="center">
  <strong>Todo el poder de Claude Code, 100% Libre, Open Source y Sin Suscripción.</strong><br />
  Conecta la CLI oficial de <strong>Claude Code</strong> a los mejores modelos gratuitos del mundo:<br />
  <strong>Google Gemini 3.5</strong> · <strong>NVIDIA Nemotron 3.5</strong> · <strong>Kimi K3.1</strong> · <strong>Qwen3 Coder</strong> · <strong>DeepSeek R1</strong> · <strong>Groq</strong><br />
  Engineered by <a href="https://axglynne.com"><strong>AXGLYNNE (GLYNNE S.A.S.)</strong></a>
</p>

<p align="center">
  <a href="https://pypi.org/project/glynne-claude-free/"><img src="https://img.shields.io/pypi/v/glynne-claude-free?color=06b6d4&label=PyPI" alt="PyPI Version" /></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-18181b.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3b82f6.svg" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/OS-Windows%20%7C%20macOS%20%7C%20Linux-22c55e.svg" alt="Cross Platform" />
  <img src="https://img.shields.io/badge/Claude%20Code-100%25%20Compatible-D97706.svg" alt="Claude Code Compatible" />
  <img src="https://img.shields.io/badge/Zero%20MITM-100%25%20Safe-10b981.svg" alt="Zero MITM" />
</p>

<p align="center">
  <img src="./assets/interface-preview.jpg" alt="glynne-claude-free terminal interface" width="760" />
</p>

<p align="center">
  <strong>30-Second Quickstart:</strong> <code>pipx install glynne-claude-free &amp;&amp; glynne-claude-free</code> &nbsp;·&nbsp; Si te ahorra la suscripción, <strong>⭐ Dale estrella al repo!</strong>
</p>

---

## ¿Por qué `glynne-claude-free`?

**Claude Code** es el agente de programación en terminal más potente que existe: lee tu repositorio completo, edita archivos con precisión quirúrgica, ejecuta comandos en `bash`, corrige errores y despliega proyectos enteros. El único freno para miles de desarrolladores, estudiantes y startups es el costo de la suscripción.

**`glynne-claude-free`** resuelve ese problema de raíz sin hacks invasivos ni certificados raíz:

* **100% Libre y Open Source (MIT):** Sin suscripciones, sin intermediarios ocultos, sin telemetría externa. Todo corre localmente en tu máquina (`127.0.0.1`).
* **Todo el poder de Claude Code intacto:** Traduce en tiempo real el protocolo nativo de Anthropic (`/v1/messages`, `tool_use`, `tool_result`, streaming SSE y `thought_signature`) para que todas las herramientas de Claude Code funcionen de forma nativa.
* **Cero fricción en 1 comando:** Instala Claude Code automáticamente si no lo tienes, salta la pantalla de login pago, levanta el gateway en segundo plano y abre tu sesión lista para programar.
* **Multi-proveedor con Failover Invisible:** Si una API gratuita alcanza su límite por minuto (`HTTP 429`), cambia al instante al siguiente modelo o llave de respaldo sin cortar tu sesión.
* **Dieta Inteligente de Tokens:** Deduplica archivos leídos repetidos en el historial, compacta turnos antiguos y recorta descripciones redundantes de herramientas para exprimir al máximo tus cuotas gratuitas.
* **Monitor en Tiempo Real (Web + Terminal):** Visualiza segundo a segundo cuántas peticiones, tokens de entrada/salida, **RPM**, **TPM** y **tokens ahorrados** llevas hoy.

---

## Inicio Rápido (1 Minuto)

### Requisitos
* **Python 3.10+**
* **Node.js (`npm`)** o `curl` (macOS/Linux) / PowerShell (Windows)

### 1. Instalar
```bash
# Recomendado (instalación global aislada):
pipx install glynne-claude-free

# O con pip:
pip install glynne-claude-free
```

### 2. Ejecutar
```bash
glynne-claude-free
```

En tu primer arranque, el asistente interactivo te guiará paso a paso:
1. **Google Gemini (Principal — 1M de contexto):** Obtén tu llave gratis en [aistudio.google.com/apikey](https://aistudio.google.com/apikey) y pégala.
2. **NVIDIA NIM (Respaldo — Nemotron 3.5 / Kimi / Qwen Coder):** Opcionalmente pega tu llave gratuita de [build.nvidia.com/models](https://build.nvidia.com/models).
3. El sistema valida tus llaves en vivo, instala `@anthropic-ai/claude-code` si falta y te abre **Claude Code** listo para trabajar.

---

## Arquitectura Técnica

`glynne-claude-free` actúa como un **traductor y enrutador local dual** sin instalar certificados MITM ni tocar tu `/etc/hosts`:

```text
┌──────────────────────┐       ANTHROPIC_BASE_URL        ┌─────────────────────────────┐
│   Claude Code CLI    │ ──────────────────────────────► │     glynne-claude-free      │
│  (Cursor / Cline)    │   POST /v1/messages (Anthropic) │     http://127.0.0.1:20129  │
└──────────────────────┘ ◄────────────────────────────── └──────────────┬──────────────┘
                           SSE nativo Anthropic                         │
                                                                        ▼
                                                         ┌─────────────────────────────┐
                                                         │  1. Compresor & Dedup       │
                                                         │  2. Traductor Bidireccional │
                                                         │  3. Router + Round-Robin    │
                                                         └──────────────┬──────────────┘
                                                                        │
                  ┌───────────────────┬───────────────────┬─────────────┴───────┐
                  ▼                   ▼                   ▼                     ▼
         Google Gemini 3.5     NVIDIA NIM          OpenRouter :free       Zhipu / Groq
         (1M context, free)    (Nemotron 3.5,      (Qwen3 Coder,          (GLM-4-Flash,
                                Kimi K3.1, Qwen)    DeepSeek R1)           gpt-oss-120b)
```

### ¿Cómo logra compatibilidad total con Gemini 3.x y modelos Open-Source?
1. **Preservación de `thought_signature`:** Los modelos Gemini 3.x exigen firmas internas en llamadas multi-turno a herramientas. El traductor las captura automáticamente en cada respuesta y las reinyecta en el historial siguiente.
2. **Limpieza de esquemas y cabeceras:** Elimina `x-anthropic-billing-header` y campos `$schema` incompatibles, garantizando que `tool_use` y `tool_result` pasen validación estricta.
3. **Telemetría bloqueada localmente:** Responde `200 OK` en `/api/event_logging/batch` y `/v1/messages/count_tokens` para evitar tráfico innecesario.

---

## Referencia Completa de Comandos

| Comando | Qué hace |
| --- | --- |
| `glynne-claude-free` | **Todo en uno:** configura llaves, instala Claude Code si falta y lo lanza conectado |
| `glynne-claude-free setup` | Asistente interactivo para agregar o validar en vivo tus API keys |
| `glynne-claude-free monitor` | Monitor en tiempo real en terminal (peticiones, errores, tokens, RPM, TPM y ahorro) |
| `glynne-claude-free doctor` | Diagnóstico completo: sistema operativo, Python, `claude` CLI, `npm` y prueba en vivo de llaves |
| `glynne-claude-free status` | Tabla rápida de proveedores, prioridades y modelos activos |
| `glynne-claude-free start` | Inicia únicamente el servidor gateway (`/v1/messages` + `/v1/chat/completions`) |
| `glynne-claude-free claude` | Conecta Claude Code a un servidor iniciado previamente con `start` |
| `glynne-claude-free reset -y` | Elimina todas las llaves guardadas y reinicia la configuración local |

### Opciones útiles
```bash
# Forzar un modelo o proveedor específico al abrir Claude Code:
glynne-claude-free run --model nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b
glynne-claude-free run --model gemini/gemini-3-flash-preview

# Cambiar puerto del servidor:
glynne-claude-free start --port 8080
```

---

## Monitor Web y Conteo de Consumo en Tiempo Real

Mientras trabajas con Claude Code, abre en tu navegador:
👉 **`http://127.0.0.1:20129/`**

O ejecuta en una segunda terminal:
```bash
glynne-claude-free monitor
```

Verás actualizado cada **1 segundo**:
* **Peticiones y Tokens de Google Gemini Hoy** (Entrada / Salida / Total).
* **Tokens Ahorrados Hoy** gracias al motor de deduplicación y compactación.
* **RPM** (peticiones por minuto) y **TPM** (tokens por minuto) en ventana deslizante de 60s.
* **Feed en vivo** de cada llamada con proveedor, modelo, código HTTP y latencia en milisegundos.

---

## Rotación Multi-Llave y Proveedores Soportados

Puedes combinar múltiples proveedores y múltiples cuentas en `~/.glynne-claude-free/.env` separando las llaves por coma para multiplicar tu capacidad mediante *round-robin*:

```env
# 1. Google Gemini (Principal - 1M tokens de contexto)
GEMINI_API_KEYS=AIza_cuenta1,AIza_cuenta2

# 2. NVIDIA NIM (Nemotron 3.5 Super, Kimi K3.1 Pro, Qwen Coder, DeepSeek R1)
NVIDIA_API_KEY=nvapi-...

# 3. OpenRouter (:free models: qwen/qwen3-coder:free, deepseek/deepseek-r1-0528:free)
OPENROUTER_API_KEY=sk-or-...

# 4. Zhipu BigModel (glm-4-flash gratuito sin tope mensual)
ZHIPU_API_KEY=...

# 5. Groq (Ultra rápido como último respaldo)
GROQ_API_KEY=gsk_...
```

### Compatibilidad con otros clientes (Cursor, Cline, Codex, OpenAI SDK)
`glynne-claude-free` también expone un endpoint estándar OpenAI en `http://127.0.0.1:20129/v1`:
```bash
export OPENAI_BASE_URL=http://127.0.0.1:20129/v1
export OPENAI_API_KEY=glynne-local
```

---

## Solución de Problemas

* **Ejecuta `glynne-claude-free doctor`:** Valida en segundos si Python, `claude`, `npm` y tus API keys están respondiendo `HTTP 200`.
* **¿Cambiaste de llaves y quieres empezar limpio?** Ejecuta `glynne-claude-free reset -y` y vuelve a correr `glynne-claude-free`.
* **¿Desinstalar por completo?**
  ```bash
  glynne-claude-free reset -y && pip uninstall -y glynne-claude-free
  ```

---

<p align="center">
  <strong>Construido por <a href="https://axglynne.com">AXGLYNNE (GLYNNE S.A.S.)</a></strong> · Licencia <a href="./LICENSE">MIT</a><br />
  <sub>Keywords: claude code free, free claude code gateway, anthropic to openai proxy, gemini claude code, nvidia nemotron 3.5 claude code, kimi openrouter claude code, ai api router, free llm gateway</sub>
</p>
