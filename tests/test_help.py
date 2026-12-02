from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from freeproxy import help as help_module
from freeproxy.help import COMMANDS, COMMANDS_BY_NAME, Command

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"


def _script_targets() -> dict[str, str]:
    with PYPROJECT.open("rb") as handle:
        data = tomllib.load(handle)
    return dict(data["project"]["scripts"])


def test_registry_matches_pyproject_scripts() -> None:
    scripts = _script_targets()
    names = [command.name for command in COMMANDS]

    assert names == list(scripts), "COMMANDS must list every script once, in pyproject order"
    assert len(names) == len(set(names))

    for command in COMMANDS:
        module, _, entry = scripts[command.name].partition(":")
        assert entry == "main"
        if command.name == "freeproxy":
            # The server entry point is described, never imported by the registry.
            assert command.module is None
        else:
            assert command.module == module
            assert command.builder == "build_parser"


def test_main_lists_every_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert help_module.main([]) == 0
    output = capsys.readouterr().out

    for command in COMMANDS:
        assert command.name in output
        assert command.summary in output


def test_main_prints_argparse_help_for_one_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert help_module.main(["doctor"]) == 0
    output = capsys.readouterr().out

    assert "usage: freeproxy-doctor" in output
    assert "--no-network" in output


def test_main_describes_server_without_starting_it(capsys: pytest.CaptureFixture[str]) -> None:
    assert help_module.main(["freeproxy"]) == 0
    captured = capsys.readouterr()

    assert "uv run freeproxy" in captured.out
    assert COMMANDS_BY_NAME["freeproxy"].summary in captured.out
    assert captured.err == ""


def test_help_command_can_print_its_own_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert help_module.main(["freeproxy-help"]) == 0
    output = capsys.readouterr().out
    assert "usage: freeproxy-help" in output
    assert "--json" in output


def test_json_registry_is_stable_and_secret_free(capsys: pytest.CaptureFixture[str]) -> None:
    assert help_module.main(["--json"]) == 0
    first = capsys.readouterr().out
    assert help_module.main(["--json"]) == 0
    second = capsys.readouterr().out

    assert first == second
    payload = json.loads(first)
    assert list(payload) == ["commands"]
    assert [entry["name"] for entry in payload["commands"]] == [
        command.name for command in COMMANDS
    ]
    for entry in payload["commands"]:
        assert list(entry) == ["name", "summary", "usage"]
        assert entry["usage"].startswith("uv run ")
        blob = " ".join(entry.values()).lower()
        assert not any(word in blob for word in ("token", "secret", "cookie", "api_key"))


def test_json_for_single_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert help_module.main(["doctor", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == COMMANDS_BY_NAME["freeproxy-doctor"].as_dict()


def test_unknown_command_fails(capsys: pytest.CaptureFixture[str]) -> None:
    assert help_module.main(["nope"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "unknown command" in captured.err


def test_unknown_command_json_fails(capsys: pytest.CaptureFixture[str]) -> None:
    assert help_module.main(["nope", "--json"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "unknown command" in captured.err


def test_import_failure_is_reported_without_traceback(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken = Command("freeproxy-broken", "broken", module="freeproxy.missing_module")
    monkeypatch.setitem(help_module.COMMANDS_BY_NAME, "freeproxy-broken", broken)

    assert help_module.main(["freeproxy-broken"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "cannot load help for freeproxy-broken" in captured.err
    assert "Traceback" not in captured.err


@pytest.mark.parametrize("module_name", ["freeproxy.doctor", "freeproxy.up"])
def test_parsers_are_publicly_constructible(module_name: str) -> None:
    module = __import__(module_name, fromlist=["build_parser"])
    parser = module.build_parser()
    assert parser.prog.startswith("freeproxy-")
