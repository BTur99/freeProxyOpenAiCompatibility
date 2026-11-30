from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "opencode-multi-agent.jsonc"
BASE_EXAMPLE = ROOT / "examples" / "opencode.jsonc"
PROVIDERS_FILE = ROOT / "config" / "providers.json"
OPENCODE_GUIDE = ROOT / "docs" / "agents" / "opencode.md"
AGENTS_GUIDE = ROOT / "docs" / "agents.md"
README = ROOT / "README.md"

EXPECTED_AGENTS = {
    "explore": "freeproxy/fast",
    "review": "freeproxy/reasoning",
    "docs": "freeproxy/glm-flash",
}


def _strip_line_comments(text: str) -> str:
    """Remove ``//`` comments from JSONC without touching slashes inside strings.

    A regex would corrupt URLs such as ``http://127.0.0.1:8080`` in the provider
    settings, so this scan tracks string and escape state instead. Block comments
    and trailing commas are not used by the repository examples.
    """
    result: list[str] = []
    in_string = False
    escaped = False
    index = 0
    while index < len(text):
        char = text[index]
        if in_string:
            result.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            result.append(char)
            index += 1
            continue
        if char == "/" and text.startswith("//", index):
            while index < len(text) and text[index] not in "\r\n":
                index += 1
            continue
        result.append(char)
        index += 1
    return "".join(result)


def _load_jsonc(path: Path) -> dict[str, Any]:
    return json.loads(_strip_line_comments(path.read_text(encoding="utf-8")))


@pytest.fixture(scope="module")
def config() -> dict[str, Any]:
    return _load_jsonc(EXAMPLE)


def test_example_is_valid_jsonc(config: dict[str, Any]) -> None:
    assert config["$schema"] == "https://opencode.ai/config.json"
    assert set(config) == {"$schema", "model", "agents", "providers"}


def test_primary_agent_uses_auto_alias(config: dict[str, Any]) -> None:
    assert config["model"] == "freeproxy/auto"


@pytest.mark.parametrize(("name", "model"), sorted(EXPECTED_AGENTS.items()))
def test_subagent_has_its_own_model(config: dict[str, Any], name: str, model: str) -> None:
    agent = config["agents"][name]
    assert agent["mode"] == "subagent"
    assert agent["model"] == model
    assert agent["description"]


def test_subagents_use_three_distinct_models(config: dict[str, Any]) -> None:
    assert set(config["agents"]) == set(EXPECTED_AGENTS)
    models = [agent["model"] for agent in config["agents"].values()]
    assert len(set(models)) == len(EXPECTED_AGENTS)
    assert config["model"] not in models


def test_provider_block_matches_canonical_example(config: dict[str, Any]) -> None:
    """Guard the OpenAI-compat settings from drifting away from examples/opencode.jsonc."""
    assert config["providers"] == _load_jsonc(BASE_EXAMPLE)["providers"]


def test_agent_models_resolve_in_provider_registry(config: dict[str, Any]) -> None:
    registry = json.loads(PROVIDERS_FILE.read_text(encoding="utf-8"))
    aliases = set(registry["aliases"])
    models_by_prefix = {
        provider["prefix"]: set(provider["models"]) for provider in registry["providers"]
    }
    advertised = config["providers"]["freeproxy"]["models"]

    for agent in config["agents"].values():
        provider_id, key = agent["model"].split("/", 1)
        assert provider_id == "freeproxy"
        assert key in advertised
        model_id = advertised[key]["modelID"]
        if "/" in model_id:
            prefix, upstream_model = model_id.split("/", 1)
            assert upstream_model in models_by_prefix[prefix]
        else:
            assert model_id in aliases


def test_example_contains_no_secrets() -> None:
    raw = EXAMPLE.read_text(encoding="utf-8")
    parsed = _load_jsonc(EXAMPLE)
    assert parsed["providers"]["freeproxy"]["env"] == ["FREEPROXY_API_KEY"]
    assert "apiKey" not in parsed["providers"]["freeproxy"]["settings"]
    for forbidden in ("apiKey", "{file:", "Bearer ", "sk-", "FP_API_KEYS="):
        assert forbidden not in raw


@pytest.mark.parametrize("name", ["explore", "review", "docs"])
def test_subagents_are_least_privilege(config: dict[str, Any], name: str) -> None:
    rules = config["agents"][name]["permissions"]
    assert rules[0] == {"action": "edit", "resource": "*", "effect": "deny"}
    assert not any(
        rule["action"] == "edit" and rule["resource"] == "*" and rule["effect"] == "allow"
        for rule in rules
    )


@pytest.mark.parametrize("path", [OPENCODE_GUIDE, AGENTS_GUIDE, README])
def test_docs_reference_the_example(path: Path) -> None:
    assert EXAMPLE.name in path.read_text(encoding="utf-8")
