from __future__ import annotations

from .base import PrintOnlyAgent, SetupContext


class ClineAgent(PrintOnlyAgent):
    name = "cline"
    display_name = "Cline"
    support = "manual"

    def render(self, ctx: SetupContext) -> str:
        return (
            "[Cline] manual setup (freeproxy-setup never writes Cline storage)\n"
            "1. Open Cline → Settings → API Configuration.\n"
            "2. API Provider: OpenAI Compatible.\n"
            f"3. Base URL: {ctx.base_url}\n"
            f"4. API Key: the value of ${ctx.api_key_env} (entered in Cline's own secret store).\n"
            "5. Model ID: coding (or auto, fast, reasoning, vision).\n"
            "Tools are supported; image input is downgraded to text by native providers."
        )
