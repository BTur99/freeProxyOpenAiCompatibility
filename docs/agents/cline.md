# Cline

Status: verified manually in the UI (user-confirmed) on 2026-11-28. Cline is a
GUI VS Code extension; the setup is applied through its settings, not by
`freeproxy-setup`.

## Prerequisites

- VS Code with the Cline extension installed.
- FreeProxyAPI is running at `http://127.0.0.1:8080`.
- At least one native provider is authorized: `uv run freeproxy-auth status`.
- You have a client key from `FP_API_KEYS`.

## 1. Configure

Print the exact values:

```bash
uv run freeproxy-setup --agent cline
```

The CLI never writes Cline's storage. In VS Code:

1. Open Cline → **Settings** → **API Configuration**.
2. **API Provider**: `OpenAI Compatible`.
3. **Base URL**: `http://127.0.0.1:8080/v1`.
4. **API Key**: the client key from `FP_API_KEYS` (entered in Cline's own
   settings).
5. **Model ID**: `coding` (or `auto`, `fast`, `reasoning`, `vision`).

The Base URL must end in `/v1`; Cline appends `/chat/completions` itself.

## 2. Set the API key

Source the key from your environment, then paste the value into Cline's API Key
field. Cline stores it in its own extension settings, not in this repository.

```bash
export FREEPROXY_API_KEY="<client key>"
```

Do not put the key in a project file, a `.env` committed to Git, or a
screenshot. If Cline offers an environment-variable reference in your version,
prefer that; the field layout differs between releases.

## 3. Verify

In a Cline chat, select the configured model and send:

```text
Reply with exactly: cline-ok
```

Expected reply: `cline-ok`. This is a **manual check** and was not run in the
verification environment.

## Models

Use these Model IDs directly:

- `auto` — GLM Flash → Qwen Max → DeepSeek Chat.
- `fast` — GLM Flash → Qwen Plus → DeepSeek Chat.
- `coding` — Qwen 3.7 Plus → GLM 4.7 → DeepSeek Chat.
- `reasoning` — DeepSeek Reasoner → GLM 5.3 → Qwen Max.
- `vision` — Qwen 3.8 Max → GLM-5v.

Namespaced IDs such as `glm/glm-4.7` and `qwen/qwen3.7-plus` also work and
skip alias fallback. Check `/v1/models` for the current list.

## Limitations

- Cline's agentic tool use was not live-verified. The gateway forwards
  `tool_calls`, but the native providers use a prompt shim.
- Vision input is downgraded to `[image]` by the native providers.
- Cline keeps the key in its own settings; clearing the extension data removes
  it, and exporting settings may expose it.
- GUI labels and field names change between Cline releases; the values above
  stay the same.

## Troubleshooting

- **401 `invalid_api_key`** — the key field is empty, contains a provider
  token instead of the `FP_API_KEYS` client key, or has surrounding spaces.
- **404 `model_not_found`** — the Model ID is mistyped or the Base URL is
  missing `/v1` (or already includes `/chat/completions`).
- **429 `rate_limit_exceeded`** — read `Retry-After` and `X-RateLimit-*`;
  Cline's tool loop can issue many requests. Lower concurrency or wait.
- **503 `provider_unavailable`** — every alias candidate is unavailable or in
  cooldown. Check `/readyz` and the gateway log.
- **Streaming stops** — the gateway emits a terminal `stream_interrupted`
  event; retry or pick a direct model.
