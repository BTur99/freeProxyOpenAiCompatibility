# Claude Code

Status: incompatible without a bridge (not live-verified) on 2026-11-28.
Claude Code speaks the Anthropic Messages API; FreeProxyAPI exposes an
OpenAI-compatible API. Do not point Claude Code at the gateway directly.

## Prerequisites

- Claude Code is installed.
- A translation bridge is available (see below).
- FreeProxyAPI is running at `http://127.0.0.1:8080`.
- You have a client key from `FP_API_KEYS`.

## Why a bridge is required

Claude Code sends Anthropic Messages requests to `POST /v1/messages`, with
Anthropic-shaped messages, tool use and streaming events. FreeProxyAPI serves
`POST /v1/chat/completions` with OpenAI-shaped messages, `tool_calls` and SSE
chunks. The two protocols are not interchangeable, so a direct configuration
fails; the gateway does not expose `/v1/messages`.

```text
Claude Code  ──Anthropic Messages──▶  bridge  ──OpenAI chat──▶  FreeProxyAPI
```

## 1. Configure

`freeproxy-setup` deliberately writes nothing for Claude Code:

```bash
uv run freeproxy-setup --agent claude
```

It prints the incompatibility and points at a bridge. Two approaches:

1. **LiteLLM proxy** — run a local proxy that accepts Anthropic Messages
   requests and forwards them to the gateway's OpenAI-compatible endpoint.
   See the [LiteLLM documentation](https://docs.litellm.ai/).
2. **claude-code-router** — route Claude Code requests to an
   OpenAI-compatible provider. See
   [musistudio/claude-code-router](https://github.com/musistudio/claude-code-router).

The general shape is the same:

- Run the bridge on loopback.
- Point the bridge at `http://127.0.0.1:8080/v1`.
- Configure Claude Code to use the bridge as its Anthropic endpoint and a
  token issued by the bridge.

Exact Claude Code and bridge settings depend on the bridge version and are
**not verified here**; follow the bridge's own documentation. Do not copy an
unverified configuration from this page.

A native `/v1/messages` endpoint on the gateway is tracked as a future issue;
until then a bridge is the supported route.

## 2. Set the API key

The bridge needs the gateway key:

```bash
export FREEPROXY_API_KEY="<client key>"
```

Claude Code should authenticate to the bridge with the bridge's own token, not
with the gateway key. Keep both values in the environment or the bridge's
secret store; never put them in a committed config or a screenshot.

## 3. Verify

After the bridge is running and Claude Code points at it, send a short prompt
through Claude Code:

```text
Reply with exactly: claude-ok
```

Expected reply: `claude-ok`. This is a **manual, unverified** path; the bridge
and Claude Code were not installed in the verification environment.

## Models

The bridge maps Claude Code model names to gateway models. Map them to:

- `auto` — GLM Flash → Qwen Max → DeepSeek Chat.
- `fast` — GLM Flash → Qwen Plus → DeepSeek Chat.
- `coding` — Qwen 3.7 Plus → GLM 4.7 → DeepSeek Chat.
- `reasoning` — DeepSeek Reasoner → GLM 5.3 → Qwen Max.
- `vision` — Qwen 3.8 Max → GLM-5v.

Namespaced IDs such as `deepseek/deepseek-reasoner` bypass alias fallback.
The exact mapping syntax belongs to the bridge.

## Limitations

- No direct support: Claude Code cannot use the OpenAI-compatible endpoint
  without a translation layer.
- Tool use, thinking/reasoning blocks and streaming event translation depend
  entirely on the bridge and were not verified here.
- Vision input is downgraded to `[image]` by the native providers even when
  the bridge forwards images.
- Anthropic-specific features may be dropped or emulated by the bridge.
- A future native `/v1/messages` endpoint may remove the bridge requirement;
  it does not exist yet.

## Troubleshooting

- **404 on `/v1/messages`** — Claude Code is pointed at the gateway directly.
  Point it at the bridge instead.
- **401 `invalid_api_key`** — the bridge is using the wrong gateway key, or
  Claude Code is using the gateway key where the bridge expects its own token.
- **429 `rate_limit_exceeded`** — the bridge or Claude Code retries can
  multiply requests; read `Retry-After` and `X-RateLimit-*`.
- **503 `provider_unavailable`** — every alias candidate is unavailable or in
  cooldown. Check `/readyz` and the gateway log.
- **Streaming stops or tool calls break** — the bridge's Anthropic/OpenAI
  translation is the likely cause; test the gateway directly with `curl`
  before changing gateway settings.
