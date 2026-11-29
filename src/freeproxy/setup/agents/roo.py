from __future__ import annotations

from .base import PrintOnlyAgent, SetupContext


class RooAgent(PrintOnlyAgent):
    name = "roo"
    display_name = "Roo Code"
    support = "manual"

    def render(self, ctx: SetupContext) -> str:
        return (
            "[Roo Code] manual setup (freeproxy-setup never writes Roo storage)\n"
            "1. Open Roo Code → Settings → Providers.\n"
            "2. Provider: OpenAI Compatible.\n"
            f"3. Base URL: {ctx.base_url}\n"
            f"4. API Key: the value of ${ctx.api_key_env} (stored by Roo itself).\n"
            "5. Model ID: coding (or auto, fast, reasoning, vision).\n"
            "Roo keeps provider secrets in VS Code secret storage, not in a shared file."
        )
