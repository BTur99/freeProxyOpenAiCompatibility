# Roo Code

Status: verified manually in the UI (user-confirmed) on 2026-11-28. Roo Code is
a GUI VS Code extension; the setup is applied through its settings, not by
`freeproxy-setup`.

## Prerequisites

- VS Code with the Roo Code extension installed.
- FreeProxyAPI is running at `http://127.0.0.1:8080`.
- At least one native provider is authorized: `uv run freeproxy-auth status`.
- You have a client key from `FP_API_KEYS`.

## 1. Configure

Print the exact values:

```bash
uv run freeproxy-setup --agent roo
```

The CLI never writes Roo's storage. In VS Code:

1. Open Roo Code → **Settings** → **Providers**.
2. **Provider**: `OpenAI Compatible`.
3. **Base URL**: `http://127.0.0.1:8080/v1`.
4. **API Key**: the client key from `FP_API_KEYS` (stored by Roo itself).
5. **Model ID**: `coding` (or `auto`, `fast`, `reasoning`, `vision`).

The Base URL must end in `/v1`; Roo appends `/chat/completions` itself.

## 2. Set the API key

Source the key from your environment, then paste the value into Roo's API Key
field:

```bash
export FREEPROXY_API_KEY="<client key>"
```

Roo keeps provider secrets in VS Code secret storage rather than a shared
config file. Do not commit the key, put it in project settings, or capture it
in a screenshot.

## 3. Verify

In a Roo Code chat, select the configured model and send:

```text
Reply with exactly: roo-ok
```

Expected reply: `roo-ok`. This is a **manual check** and was not run in the
verification environment.

## Models

Use these Model IDs directly:

- `auto` — GLM Flash → Qwen Max → DeepSeek Chat.
- `fast` — GLM Flash → Qwen Plus → DeepSeek Chat.
- `coding` — Qwen 3.7 Plus → GLM 4.7 → DeepSeek Chat.
- `reasoning` — DeepSeek Reasoner → GLM 5.3 → Qwen Max.
- `vision` — Qwen 3.8 Max → GLM-5v.

Namespaced IDs such as `glm/glm-4.7` and `deepseek/deepseek-chat` also work
and skip alias fallback. Check `/v1/models` for the current list.

## Limitations

- Roo's agentic tool use was not live-verified. The gateway forwards
  `tool_calls`, but the native providers use a prompt shim.
- Vision input is downgraded to `[image]` by the native providers.
- Roo stores secrets in VS Code secret storage; export/import or profile sync
  may carry them to another machine.
- GUI labels differ between Roo releases; the values above stay the same.

## Troubleshooting

- **401 `invalid_api_key`** — the key field is empty or contains an upstream
  provider token instead of the `FP_API_KEYS` client key.
- **404 `model_not_found`** — the Model ID is mistyped, or the Base URL is
  missing `/v1` (or already includes `/chat/completions`).
- **429 `rate_limit_exceeded`** — read `Retry-After` and `X-RateLimit-*`.
  Roo's tool loop can issue many requests; lower concurrency or wait.
- **503 `provider_unavailable`** — every alias candidate is unavailable or in
  cooldown. Check `/readyz` and the gateway log.
- **Streaming stops** — the gateway emits a terminal `stream_interrupted`
  event; retry or pick a direct model.
