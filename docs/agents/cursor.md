# Cursor

Status: **incompatible** with Cursor 3.32.10 (checked 2026-11-28).

## Why it does not work

- The Cursor IDE 3.32.10 no longer exposes an **Override OpenAI Base URL**
  setting, and its model settings do not accept a custom OpenAI-compatible
  endpoint.
- The Cursor Agent CLI (`cursor-agent`, build `2026.11.22`) uses Cursor's
  proprietary API. Pointed at the gateway with
  `--endpoint http://127.0.0.1:8080/v1`, it called
  `POST /v1/auth/exchange_user_api_key` and failed with 404 — it does not speak
  the OpenAI Chat Completions protocol.

`freeproxy-setup --agent cursor` therefore only prints the values; it cannot
configure Cursor.

## Alternatives

Use an agent with native OpenAI-compatible provider support:

- OpenCode (verified);
- Codex CLI ≤ 0.80.x (verified) or a Responses bridge for newer versions;
- Continue (verified via CLI);
- Cline / Roo Code (verified manually in the UI).

Older Cursor builds that still had an OpenAI base URL override may work, but
pinning an old IDE build is not recommended and was not verified with this
gateway. If Cursor brings the override back, use the values below.

## Values (for reference)

- Base URL: `http://127.0.0.1:8080/v1`
- API key: a client key from `FP_API_KEYS` (never paste it into a file in this
  repository)
- Model IDs: `auto`, `coding`, `reasoning`, `fast`, `vision`, or namespaced
  IDs such as `deepseek/deepseek-chat`

## Limitations

- Cursor 3.32.10 has no **Override OpenAI Base URL** setting, so the values
  above cannot be applied in the IDE.
- The Cursor Agent CLI (`cursor-agent`) speaks Cursor's proprietary API and
  fails against the gateway (`/v1/auth/exchange_user_api_key` → 404).
- Vision and reasoning modes are not exposed to an external OpenAI-compatible
  gateway in this version.
- `freeproxy-setup --agent cursor` is reference-only: it cannot configure the
  IDE or the CLI.

## Test evidence

```text
POST http://127.0.0.1:8080/v1/auth/exchange_user_api_key -> 404
agent: "Warning: The provided API key is invalid."
```

The IDE 3.32.10 settings UI has no `Override OpenAI Base URL` field.
