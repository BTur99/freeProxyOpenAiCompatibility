from __future__ import annotations

from .base import PrintOnlyAgent, SetupContext


class CursorAgent(PrintOnlyAgent):
    name = "cursor"
    display_name = "Cursor"
    support = "manual"

    def render(self, ctx: SetupContext) -> str:
        return (
            "[Cursor] manual setup (freeproxy-setup never writes Cursor storage)\n"
            "1. Cursor Settings → Models → OpenAI API Key.\n"
            f"2. Override OpenAI Base URL: {ctx.base_url}\n"
            f"   Enter the value of ${ctx.api_key_env} in the API key field.\n"
            "3. Add a custom model named auto (Cursor appends /chat/completions itself).\n"
            "Note: Cursor allows only one OpenAI-compatible base URL at a time."
        )
