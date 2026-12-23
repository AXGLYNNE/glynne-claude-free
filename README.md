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
  <strong>Full Power of Claude Code — 100% Free, Open Source, and No Subscription.</strong><br />
  Connect the official <strong>Claude Code CLI</strong> to the world&apos;s best free-tier models:<br />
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
  <strong>30-Second Quickstart:</strong> <code>pipx install glynne-claude-free &amp;&amp; glynne-claude-free</code> &nbsp;·&nbsp; If this saves you a subscription, please <strong>⭐ Star this repo!</strong>
</p>

---

## Why `glynne-claude-free`?

**Claude Code** is one of the most capable terminal coding agents available: it reads your entire repository, edits files with surgical precision, runs `bash` commands, fixes errors, and ships full projects. The only barrier for thousands of developers, students, and startups is the subscription cost.

**`glynne-claude-free`** solves this cleanly without invasive hacks or root certificates:

* **100% Free &amp; Open Source (MIT):** No subscriptions, no hidden intermediaries, no external telemetry. Everything runs locally on your machine (`127.0.0.1`).
* **Full Claude Code Power Intact:** Translates the native Anthropic protocol (`/v1/messages`, `tool_use`, `tool_result`, SSE streaming, and `thought_signature`) in real time so every Claude Code tool works natively.
* **Zero-Friction 1-Command Launch:** Automatically installs Claude Code if missing, bypasses the paid login screen, starts the local gateway in the background, and opens your coding session ready to go.
* **Multi-Provider with Invisible Failover:** If a free-tier API hits its per-minute rate limit (`HTTP 429`), it instantly switches to the next backup model or API key without interrupting your session.
* **Smart Token Diet:** Deduplicates repeated file reads in conversation history, compacts older turns, and trims redundant tool descriptions to maximize your free-tier quotas.
* **Real-Time Monitor (Web + Terminal):** Track requests, input/output tokens, **RPM**, **TPM**, and **tokens saved** second-by-second.

---

## Quickstart (1 Minute)

### Requirements
* **Python 3.10+**
* **Node.js (`npm`)** or `curl` (macOS/Linux) / PowerShell (Windows)

### 1. Install
```bash
# Recommended (isolated global CLI):
pipx install glynne-claude-free

# Or with pip:
pip install glynne-claude-free
```

### 2. Run
```bash
glynne-claude-free
```

On first launch, the interactive wizard guides you step-by-step:
1. **Google Gemini (Primary — 1M context):** Grab your free API key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey) and paste it.
2. **NVIDIA NIM (Backup — Nemotron 3.5 / Kimi / Qwen Coder):** Optionally paste your free key from [build.nvidia.com/models](https://build.nvidia.com/models).
3. The CLI validates your keys live, installs `@anthropic-ai/claude-code` if missing, and launches **Claude Code** ready to work.

---

## Technical Architecture

`glynne-claude-free` acts as a **local dual translator &amp; router** without installing MITM certificates or touching `/etc/hosts`:

```text
┌──────────────────────┐       ANTHROPIC_BASE_URL        ┌─────────────────────────────┐
│   Claude Code CLI    │ ──────────────────────────────► │     glynne-claude-free      │
│  (Cursor / Cline)    │   POST /v1/messages (Anthropic) │     http://127.0.0.1:20129  │
└──────────────────────┘ ◄────────────────────────────── └──────────────┬──────────────┘
                           Native Anthropic SSE                         │
                                                                        ▼
                                                         ┌─────────────────────────────┐
                                                         │  1. Compressor & Dedup      │
                                                         │  2. Bidirectional Translator│
                                                         │  3. Router + Round-Robin    │
                                                         └──────────────┬──────────────┘
                                                                        │
                  ┌───────────────────┬───────────────────┬─────────────┴───────┐
                  ▼                   ▼                   ▼                     ▼
         Google Gemini 3.5     NVIDIA NIM          OpenRouter :free       Zhipu / Groq
         (1M context, free)    (Nemotron 3.5,      (Qwen3 Coder,          (GLM-4-Flash,
                                Kimi K3.1, Qwen)    DeepSeek R1)           gpt-oss-120b)
```

### How It Achieves Full Compatibility with Gemini 3.x &amp; Open-Weights Models
1. **`thought_signature` Preservation:** Gemini 3.x models require internal signatures across multi-turn tool calls. The translator captures them automatically on every response and reinjects them into the next turn&apos;s history.
2. **Schema &amp; Header Sanitization:** Strips `x-anthropic-billing-header` and incompatible `$schema` fields, ensuring `tool_use` and `tool_result` pass strict validation.
3. **Locally Blocked Telemetry:** Returns `200 OK` on `/api/event_logging/batch` and `/v1/messages/count_tokens` to prevent unnecessary network traffic.

---

## Full Command Reference

| Command | What It Does |
| --- | --- |
| `glynne-claude-free` | **All-in-one:** configures keys, installs Claude Code if missing, and launches it connected |
| `glynne-claude-free setup` | Interactive wizard to add or live-validate your API keys |
| `glynne-claude-free monitor` | Real-time terminal monitor (requests, errors, tokens, RPM, TPM, and savings) |
| `glynne-claude-free doctor` | Full diagnostics: OS, Python, `claude` CLI, `npm`, and live key checks |
| `glynne-claude-free status` | Quick table of providers, priorities, and active models |
| `glynne-claude-free start` | Starts only the gateway server (`/v1/messages` + `/v1/chat/completions`) |
| `glynne-claude-free claude` | Connects Claude Code to a server previously started with `start` |
| `glynne-claude-free reset -y` | Removes all saved keys and resets local configuration |

### Useful Options
```bash
# Force a specific model or provider when launching Claude Code:
glynne-claude-free run --model nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b
glynne-claude-free run --model gemini/gemini-3-flash-preview

# Change the server port:
glynne-claude-free start --port 8080
```

---

## Web Monitor &amp; Real-Time Usage Tracking

While working with Claude Code, open in your browser:
👉 **`http://127.0.0.1:20129/`**

Or run in a second terminal:
```bash
glynne-claude-free monitor
```

Updated every **1 second**:
* **Google Gemini Requests &amp; Tokens Today** (Input / Output / Total).
* **Tokens Saved Today** via deduplication and turn compaction.
* **RPM** (requests per minute) and **TPM** (tokens per minute) over a 60s sliding window.
* **Live Feed** of every call with provider, model, HTTP status code, and latency in milliseconds.

---

## Multi-Key Rotation &amp; Supported Providers

Combine multiple providers and multiple accounts in `~/.glynne-claude-free/.env` using comma-separated keys to multiply your capacity via round-robin:

```env
# 1. Google Gemini (Primary - 1M context window)
GEMINI_API_KEYS=AIza_account1,AIza_account2

# 2. NVIDIA NIM (Nemotron 3.5 Super, Kimi K3.1 Pro, Qwen Coder, DeepSeek R1)
NVIDIA_API_KEY=nvapi-...

# 3. OpenRouter (:free models: qwen/qwen3-coder:free, deepseek/deepseek-r1-0528:free)
OPENROUTER_API_KEY=sk-or-...

# 4. Zhipu BigModel (free glm-4-flash with no monthly cap)
ZHIPU_API_KEY=...

# 5. Groq (Ultra-fast final fallback)
GROQ_API_KEY=gsk_...
```

### Compatibility with Other Clients (Cursor, Cline, Codex, OpenAI SDK)
`glynne-claude-free` also exposes a standard OpenAI-compatible endpoint at `http://127.0.0.1:20129/v1`:
```bash
export OPENAI_BASE_URL=http://127.0.0.1:20129/v1
export OPENAI_API_KEY=glynne-local
```

---

## Troubleshooting

* **Run `glynne-claude-free doctor`:** Validates in seconds whether Python, `claude`, `npm`, and your API keys return `HTTP 200`.
* **Changed keys and want a clean start?** Run `glynne-claude-free reset -y` and launch `glynne-claude-free` again.
* **Full uninstall:**
  ```bash
  glynne-claude-free reset -y && pip uninstall -y glynne-claude-free
  ```

---

<p align="center">
  <strong>Engineered by <a href="https://axglynne.com">AXGLYNNE (GLYNNE S.A.S.)</a></strong> · <a href="./LICENSE">MIT</a> License<br />
  <sub>Keywords: claude code free, free claude code gateway, anthropic to openai proxy, gemini claude code, nvidia nemotron 3.5 claude code, kimi openrouter claude code, ai api router, free llm gateway</sub>
</p>
