# Codex CLI

Status: verified with Codex CLI 0.80.0 on 2026-11-28 (single `exec` prompt:
`codex-ok`). The current Codex 0.172.0 is incompatible without a bridge.

## Prerequisites

- FreeProxyAPI is running at `http://127.0.0.1:8080`.
- At least one native provider is authorized: `uv run freeproxy-auth status`.
- You have a client key from `FP_API_KEYS`.
- Node.js/npm for the pinned `npx` run, or Codex CLI 0.80.x installed locally.
- `~/.codex/config.toml` is writable.

## 1. Configure

```bash
uv run freeproxy-setup --agent codex --dry-run
uv run freeproxy-setup --agent codex
```

The CLI writes `~/.codex/config.toml`. When the file already exists it merges
by table: missing `[model_providers.freeproxy]` and `[profiles.freeproxy]`
tables are appended, existing ones are not duplicated, and the rest of the
file is preserved. Existing `freeproxy` tables are not replaced without
`--force`; `--force` rewrites only those two tables and still refuses inline
or dotted-key definitions. Invalid TOML is left untouched even with `--force`.

Exact manual values:

```toml
model = "coding"
model_provider = "freeproxy"

[model_providers.freeproxy]
name = "FreeProxyAPI"
base_url = "http://127.0.0.1:8080/v1"
env_key = "FREEPROXY_API_KEY"
wire_api = "chat"

[profiles.freeproxy]
model = "coding"
model_provider = "freeproxy"
```

`env_key` is a name, not a value: Codex reads the key from the environment.
The `freeproxy` profile is useful when you do not want to change the global
`model`/`model_provider`; select it with your Codex version's profile option.

## 2. Set the API key

```bash
export FREEPROXY_API_KEY="<client key>"
```

PowerShell:

```powershell
$env:FREEPROXY_API_KEY = "<client key>"
```

The key must be present in the environment of the Codex process. Do not paste
it into `config.toml`.

## 3. Verify

Pin 0.80.0 so a newer Codex in `PATH` cannot change the wire protocol:

```bash
npx -y @openai/codex@0.80.0 exec --skip-git-repo-check \
  "Reply with exactly: codex-ok"
```

Expected output contains `codex-ok`. If Codex 0.80.0 is already the `codex` on
your `PATH`, `codex exec --skip-git-repo-check ...` is equivalent.
`--skip-git-repo-check` lets the command run outside a Git repository.

## Models

The generated file uses `coding` as the default. Change `model` (and the
profile's `model`) to any gateway alias:

- `auto` — GLM Flash → Qwen Max → DeepSeek Chat.
- `fast` — GLM Flash → Qwen Plus → DeepSeek Chat.
- `coding` — Qwen 3.7 Plus → GLM 4.7 → DeepSeek Chat.
- `reasoning` — DeepSeek Reasoner → GLM 5.3 → Qwen Max.
- `vision` — Qwen 3.8 Max → GLM-5v.

Namespaced IDs such as `glm/glm-4.7`, `qwen/qwen3.7-plus` and
`deepseek/deepseek-chat` are also accepted by the gateway. They bypass alias
fallback.

## Codex versions and bridges

`wire_api = "chat"` works through Codex 0.80.x. It is deprecated in
0.81–0.83 and removed in 0.84+, where Codex uses the Responses API only. The
gateway exposes `POST /v1/chat/completions`, not `/v1/responses`, so current
Codex releases such as 0.172.0 cannot use this config directly. Expect a
configuration error or a Responses request that the gateway cannot serve.

Two options:

1. **Pin 0.80.x** (verified):

   ```bash
   npx -y @openai/codex@0.80.0
   ```

2. **Run a Responses → Chat bridge** in front of the gateway. Community
   options include [LiteLLM](https://docs.litellm.ai/),
   [cliproxy-rs](https://github.com/search?q=cliproxy-rs&type=repositories)
   and
   [codex-proxy](https://github.com/search?q=codex-proxy&type=repositories).
   These bridges were **not verified with this gateway**; follow their own
   documentation and keep the bridge on loopback.

`freeproxy-setup` probes the `codex` found in `PATH` and prints a warning for
0.81–0.83 (deprecated) and 0.84+ (will not work). The warning does not change
the exit code. If you run a pinned old version through `npx` while `PATH`
contains a newer `codex`, the warning can appear even though the `npx` run is
correct; treat it as conservative.

## Limitations

- Only one non-interactive `exec` prompt was verified. The interactive TUI,
  streaming behaviour, tool calls and reasoning display were not part of that
  check.
- Tool calling is forwarded by the gateway, but Codex 0.80.0 tool calls were
  not verified.
- Vision input is downgraded to `[image]` by the native providers.
- A Codex upgrade can silently cross the 0.84 boundary; keep the pin or use a
  bridge.
- Codex may cache or display reasoning differently from OpenAI models; the
  gateway still forwards `reasoning_content` only when the provider sends it.

## Troubleshooting

- **401 `invalid_api_key`** — `FREEPROXY_API_KEY` is not visible to Codex, or
  the value is not in `FP_API_KEYS`. Confirm the variable name in `env_key`
  matches the exported name.
- **404 `model_not_found`** — the `model` value is not an alias or namespaced
  ID served by `/v1/models`, or `base_url` is missing `/v1`.
- **Codex rejects `wire_api`** — you are on 0.81+ (deprecated) or 0.84+
  (removed). Pin 0.80.0 or use a bridge.
- **429 `rate_limit_exceeded`** — read `Retry-After` and `X-RateLimit-*`;
  Codex retries and tool loops count against the client limits.
- **503 `provider_unavailable`** — every alias candidate is unavailable or in
  cooldown. Check `/readyz`, `/admin/status` and the gateway log.
- **Streaming stops** — the gateway emits a terminal `stream_interrupted`
  event; retry or select a direct model. Fallback happens only before the
  first byte.
