# Continue

Status: verified with the Continue CLI 1.5.47 on 2026-11-28 (headless
`cn --config ... -p "Reply with exactly: continue-ok"` returned
`continue-ok`). The VS Code/JetBrains extension shares the same
`~/.continue/config.yaml` but was not separately verified.

## Prerequisites

- FreeProxyAPI is running at `http://127.0.0.1:8080`.
- At least one native provider is authorized: `uv run freeproxy-auth status`.
- You have a client key from `FP_API_KEYS`.
- The Continue extension (VS Code or JetBrains) is installed.
- The IDE can see the `FREEPROXY_API_KEY` environment variable.

## 1. Configure

```bash
uv run freeproxy-setup --agent continue --dry-run
uv run freeproxy-setup --agent continue
```

The CLI writes `~/.continue/config.yaml`. YAML merging is not supported: an
existing file is refused without `--force`, and `--force` backs it up and
replaces it with only the generated model. If you already have a Continue
config with other models, run `--print` and merge the generated model entry by
hand instead of replacing the file.

Exact generated values:

```yaml
name: FreeProxyAPI
version: 0.0.1
schema: v1
models:
  - name: FreeProxyAPI Auto
    provider: openai
    model: auto
    apiBase: http://127.0.0.1:8080/v1
    apiKey: ${{ secrets.FREEPROXY_API_KEY }}
    roles:
      - chat
      - edit
      - apply
```

`apiKey` is a reference to an environment-backed secret, not the key itself.
`apiBase` must include `/v1`; Continue appends `/chat/completions`.

## 2. Set the API key

```bash
export FREEPROXY_API_KEY="<client key>"
```

PowerShell:

```powershell
$env:FREEPROXY_API_KEY = "<client key>"
```

The **extension process** must inherit this variable. If you launch the IDE
from a desktop icon, a shell `export` may not reach it; start the IDE from a
terminal that has the variable, or set it in your OS user environment. Do not
paste the key into `config.yaml` and do not commit the config.

## 3. Verify

First check what the CLI would do:

```bash
uv run freeproxy-setup --agent continue --dry-run
```

Expected `action: would-create` for a new file, or `would-refuse` when a file
exists and `--force` was not passed. After writing, verify headlessly with the
Continue CLI (1.5.47, verified 2026-11-28):

```bash
export FREEPROXY_API_KEY="<client key>"
cn --config ~/.continue/config.yaml -p "Reply with exactly: continue-ok" --readonly
```

Expected output: `continue-ok`.

For the VS Code/JetBrains extension, open Continue chat, select
`FreeProxyAPI Auto`, and send:

```text
Reply with exactly: continue-ok
```

Expected reply: `continue-ok`. The extension shares the same `config.yaml` but
was not separately verified in this environment.

## Models

The generated entry uses `auto`. To add another alias, duplicate the entry and
change `name` and `model`:

| `model` | Route |
| --- | --- |
| `auto` | GLM Flash → Qwen Max → DeepSeek Chat |
| `fast` | GLM Flash → Qwen Plus → DeepSeek Chat |
| `coding` | Qwen 3.7 Plus → GLM 4.7 → DeepSeek Chat |
| `reasoning` | DeepSeek Reasoner → GLM 5.3 → Qwen Max |
| `vision` | Qwen 3.8 Max → GLM-5v |

Namespaced IDs such as `glm/glm-4.7` and `deepseek/deepseek-chat` are accepted
by the gateway and bypass alias fallback.

## Limitations

- Verified via the Continue CLI in headless (`-p`) mode on 2026-11-28; the
  VS Code/JetBrains extension was not separately verified.
- Edit, apply and the agent/tool loop were not exercised.
- Tool calling is forwarded by the gateway; the native providers use a prompt
  shim. Continue's tool/agent loop was not tested.
- Vision input is downgraded to `[image]` by the native providers.
- The CLI writes a single complete YAML file; it cannot merge into an
  existing multi-model config. Use `--print` plus manual editing.
- Continue resolves `${{ secrets.… }}` from its environment; a GUI-launched
  IDE may not see a terminal-only export.

## Troubleshooting

- **401 `invalid_api_key`** — the extension cannot see `FREEPROXY_API_KEY`, or
  the value is not in `FP_API_KEYS`. Restart the IDE from a shell that has the
  variable, then reload the Continue extension.
- **404 `model_not_found`** — `model` is not an alias or namespaced ID from
  `/v1/models`, or `apiBase` is missing `/v1`.
- **429 `rate_limit_exceeded`** — read `Retry-After` and `X-RateLimit-*`.
  Reduce concurrent chat/edit requests; the default client concurrency is 2.
- **503 `provider_unavailable`** — every alias candidate is unavailable or in
  cooldown. Check `/readyz`, `/admin/status` and the gateway log.
- **Streaming stops** — the gateway sends a terminal `stream_interrupted`
  event; retry or use a direct model. Fallback happens only before the first
  byte.
