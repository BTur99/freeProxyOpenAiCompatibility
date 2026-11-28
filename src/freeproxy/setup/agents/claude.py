from __future__ import annotations

from .base import PrintOnlyAgent, SetupContext


class ClaudeAgent(PrintOnlyAgent):
    name = "claude"
    display_name = "Claude Code"
    support = "incompatible"

    def render(self, ctx: SetupContext) -> str:
        return (
            "[Claude Code] not directly compatible\n"
            "Claude Code speaks the Anthropic Messages API (POST /v1/messages), while\n"
            f"FreeProxyAPI exposes an OpenAI-compatible API at {ctx.base_url}.\n"
            "Do not point Claude Code at this gateway without a translation layer.\n"
            "Recommended bridge: run LiteLLM or claude-code-router in front of\n"
            f"{ctx.base_url} and point Claude Code at the bridge.\n"
            "A native /v1/messages endpoint is tracked as a future issue; this setup\n"
            "tool deliberately does not write Claude configuration."
        )
