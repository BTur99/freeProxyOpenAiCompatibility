from __future__ import annotations

from .base import AgentSpec, ApplyResult, SetupContext
from .claude import ClaudeAgent
from .cline import ClineAgent
from .codex import CodexAgent
from .continue_ import ContinueAgent
from .cursor import CursorAgent
from .opencode import OpenCodeAgent
from .roo import RooAgent

AGENTS: tuple[AgentSpec, ...] = (
    OpenCodeAgent(),
    CodexAgent(),
    ContinueAgent(),
    ClineAgent(),
    RooAgent(),
    CursorAgent(),
    ClaudeAgent(),
)

AGENTS_BY_NAME: dict[str, AgentSpec] = {agent.name: agent for agent in AGENTS}

__all__ = [
    "AGENTS",
    "AGENTS_BY_NAME",
    "AgentSpec",
    "ApplyResult",
    "ClaudeAgent",
    "ClineAgent",
    "CodexAgent",
    "ContinueAgent",
    "CursorAgent",
    "OpenCodeAgent",
    "RooAgent",
    "SetupContext",
]
