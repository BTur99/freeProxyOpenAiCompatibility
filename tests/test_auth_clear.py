from __future__ import annotations

import errno
import stat
from pathlib import Path

import pytest

from freeproxy.auth import cleanup
from freeproxy.auth import cli as auth_cli
from freeproxy.auth.cleanup import (
    execute,
    has_changes,
    is_confirmed,
    plan,
    render_outcome,
    render_plan,
)
from freeproxy.auth.paths import AuthPaths
from freeproxy.auth.store import TokenStore

SECRETS = {
    "glm": "glm-token-value",
    "qwen": "qwen-token-value",
    "deepseek": "deepseek-token-value",
}


def _paths(tmp_path: Path) -> AuthPaths:
    return AuthPaths(
        store=tmp_path / "secrets" / "tokens.json",
        browser_dir=tmp_path / "secrets" / "browser",
        deepseek_repo=tmp_path / "repos" / "deepseek",
        qwen_repo=tmp_path / "repos" / "qwen",
        glm_repo=tmp_path / "repos" / "glm",
    )


@pytest.fixture(autouse=True)
def _isolated_cwd(tmp_path, monkeypatch):
    """Keep the default ``.env``/relative paths inside the test tmp dir."""
    monkeypatch.chdir(tmp_path)


def _seed_store(paths: AuthPaths, providers: tuple[str, ...] = ("glm", "qwen", "deepseek")) -> None:
    store = TokenStore(paths.store)
    for provider in providers:
        store.upsert(provider, {"token": SECRETS[provider]})


def _backups(path: Path) -> list[Path]:
    return sorted(path.parent.glob(f"{path.name}.bak-*"))


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _write_env(path: Path, ca_bundle: Path | None = None) -> str:
    body = "\n".join(
        [
            "GIGA_AUTH_KEY=giga-auth-secret",
            "GIGA_CLIENT_ID=giga-client-id",
            "GIGA_CLIENT_SECRET=giga-client-secret",
            "GIGA_SCOPE=GIGACHAT_API_PERS",
            "GIGA_CA_BUNDLE="
            + (str(ca_bundle) if ca_bundle is not None else "secrets/certs/giga-ca-bundle.pem"),
            "OTHER_SETTING=keep-me",
            "FP_KEY=client-key",
        ]
    )
    path.write_text(body + "\n", encoding="utf-8")
    return body + "\n"


def test_clear_one_provider_removes_only_that_entry(tmp_path):
    paths = _paths(tmp_path)
    _seed_store(paths)
    profile = paths.browser_profile("qwen")
    profile.mkdir(parents=True)
    (profile / "Cookies").write_text("cookie-data", encoding="utf-8")
    export = paths.export_dir_for("qwen")
    export.mkdir(parents=True)
    (export / "auth_token.txt").write_text("exported", encoding="utf-8")

    cleanup_plan = plan(paths=paths, provider="qwen")
    outcome = execute(cleanup_plan)

    assert outcome.errors == []
    assert not outcome.warnings
    assert outcome.store_entries == ("qwen",)
    assert outcome.changed
    store = TokenStore(paths.store)
    assert store.provider("qwen") is None
    assert store.provider("glm") is not None
    assert store.provider("deepseek") is not None
    assert not profile.exists()
    assert not export.exists()

    backups = _backups(paths.store)
    assert len(backups) == 1
    assert _mode(backups[0]) == 0o600
    assert SECRETS["glm"] in backups[0].read_text(encoding="utf-8")


def test_clear_giga_env_keeps_ca_and_unrelated_lines(tmp_path):
    paths = _paths(tmp_path)
    env_file = tmp_path / ".env"
    ca_bundle = tmp_path / "certs" / "giga-ca-bundle.pem"
    ca_bundle.parent.mkdir(parents=True)
    ca_bundle.write_text("ca", encoding="utf-8")
    original = _write_env(env_file, ca_bundle)

    cleanup_plan = plan(paths=paths, provider="giga", env_file=env_file)
    assert cleanup_plan.ca_bundle is None
    outcome = execute(cleanup_plan)

    assert outcome.errors == []
    assert outcome.env_keys == (
        "GIGA_AUTH_KEY",
        "GIGA_CLIENT_ID",
        "GIGA_CLIENT_SECRET",
        "GIGA_CA_BUNDLE",
    )
    text = env_file.read_text(encoding="utf-8")
    assert "GIGA_AUTH_KEY=" not in text
    assert "GIGA_CLIENT_ID=" not in text
    assert "GIGA_CLIENT_SECRET=" not in text
    assert "GIGA_CA_BUNDLE=" not in text
    assert "GIGA_SCOPE=GIGACHAT_API_PERS" in text
    assert "OTHER_SETTING=keep-me" in text
    assert "FP_KEY=client-key" in text
    assert text != original
    assert ca_bundle.is_file()
    backups = _backups(env_file)
    assert len(backups) == 1
    assert _mode(backups[0]) == 0o600
    assert "giga-auth-secret" not in render_plan(cleanup_plan)
    assert "giga-auth-secret" not in render_outcome(outcome)


def test_clear_giga_include_ca_deletes_only_bundle(tmp_path):
    paths = _paths(tmp_path)
    env_file = tmp_path / ".env"
    ca_dir = tmp_path / "certs"
    ca_dir.mkdir()
    bundle = ca_dir / "giga-ca-bundle.pem"
    bundle.write_text("bundle", encoding="utf-8")
    root = ca_dir / "russian_trusted_root_ca.pem"
    root.write_text("root", encoding="utf-8")
    _write_env(env_file, bundle)

    cleanup_plan = plan(paths=paths, provider="giga", env_file=env_file, include_ca=True)
    outcome = execute(cleanup_plan)

    assert outcome.errors == []
    assert outcome.ca_removed == bundle
    assert not bundle.exists()
    assert root.is_file()
    assert ca_dir.is_dir()
    assert "giga-auth-secret" not in render_outcome(outcome)


def test_clear_all_removes_browser_providers_and_giga_env(tmp_path):
    paths = _paths(tmp_path)
    _seed_store(paths)
    for provider in ("glm", "qwen", "deepseek"):
        profile = paths.browser_profile(provider)
        profile.mkdir(parents=True)
        (profile / "marker").write_text(provider, encoding="utf-8")
        export = paths.export_dir_for(provider)
        export.mkdir(parents=True)
        (export / "marker").write_text(provider, encoding="utf-8")
    upstream_env = paths.upstream_env_path
    upstream_env.parent.mkdir(parents=True, exist_ok=True)
    upstream_env.write_text("ZAI_TOKEN=glm-token-value\n", encoding="utf-8")
    unrelated = paths.export_dir / "keep.txt"
    unrelated.write_text("keep", encoding="utf-8")

    env_file = tmp_path / ".env"
    bundle = tmp_path / "giga.pem"
    bundle.write_text("ca", encoding="utf-8")
    _write_env(env_file, bundle)
    keep_file = tmp_path / "notes.txt"
    keep_file.write_text("notes", encoding="utf-8")

    cleanup_plan = plan(
        paths=paths, provider="all", env_file=env_file, include_ca=True, dry_run=False
    )
    assert cleanup_plan.confirmation_phrase == "clear all"
    outcome = execute(cleanup_plan)

    assert outcome.errors == []
    store = TokenStore(paths.store)
    for provider in ("glm", "qwen", "deepseek"):
        assert store.provider(provider) is None
        assert not paths.browser_profile(provider).exists()
        assert not paths.export_dir_for(provider).exists()
    assert not upstream_env.exists()
    assert unrelated.is_file()
    assert keep_file.is_file()
    text = env_file.read_text(encoding="utf-8")
    assert "GIGA_AUTH_KEY=" not in text
    assert "OTHER_SETTING=keep-me" in text
    assert not bundle.exists()


def test_dry_run_changes_nothing(tmp_path):
    paths = _paths(tmp_path)
    _seed_store(paths)
    profile = paths.browser_profile("glm")
    profile.mkdir(parents=True)
    (profile / "marker").write_text("profile", encoding="utf-8")
    export = paths.export_dir_for("glm")
    export.mkdir(parents=True)
    (export / "marker").write_text("export", encoding="utf-8")
    env_file = tmp_path / ".env"
    _write_env(env_file)
    store_bytes = paths.store.read_bytes()
    env_bytes = env_file.read_bytes()

    cleanup_plan = plan(paths=paths, provider="all", env_file=env_file, dry_run=True)
    assert has_changes(cleanup_plan)
    outcome = execute(cleanup_plan)

    assert outcome.dry_run
    assert not outcome.changed
    assert outcome.would_remove
    assert not outcome.backups
    assert paths.store.read_bytes() == store_bytes
    assert env_file.read_bytes() == env_bytes
    assert profile.is_dir()
    assert export.is_dir()
    assert TokenStore(paths.store).provider("glm") is not None
    assert "Would remove" in render_outcome(outcome)


def test_confirmation_phrases():
    one = plan(paths=_paths(Path("/tmp/does-not-exist")), provider="giga")
    every = plan(paths=_paths(Path("/tmp/does-not-exist")), provider="all")
    assert one.confirmation_phrase == "yes"
    assert is_confirmed("YES\n", one)
    assert not is_confirmed("", one)
    assert every.confirmation_phrase == "clear all"
    assert is_confirmed("clear all", every)
    assert not is_confirmed("yes", every)


def _cli_paths(monkeypatch, paths: AuthPaths) -> list[str]:
    monkeypatch.setenv("FP_AUTH_STORE_PATH", str(paths.store))
    monkeypatch.setenv("FP_AUTH_BROWSER_DIR", str(paths.browser_dir))
    Path(".env").write_text(
        "GIGA_AUTH_KEY=test-giga-secret\nGIGA_SCOPE=GIGACHAT_API_PERS\nFP_KEY=keep\n",
        encoding="utf-8",
    )
    return ["--store", str(paths.store)]


def test_cli_aborts_on_eof_without_changes(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    _seed_store(paths, ("qwen",))
    args = _cli_paths(monkeypatch, paths)

    def _eof() -> str:
        raise EOFError

    monkeypatch.setattr(auth_cli, "_read_line", _eof)
    with pytest.raises(SystemExit) as exc:
        auth_cli.main([*args, "clear", "--provider", "qwen"])
    assert exc.value.code == 0
    assert TokenStore(paths.store).provider("qwen") is not None


def test_cli_typed_yes_proceeds(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    _seed_store(paths, ("qwen",))
    args = _cli_paths(monkeypatch, paths)
    monkeypatch.setattr(auth_cli, "_read_line", lambda: "yes")
    with pytest.raises(SystemExit) as exc:
        auth_cli.main([*args, "clear", "--provider", "qwen"])
    assert exc.value.code == 0
    assert TokenStore(paths.store).provider("qwen") is None


def test_cli_all_requires_stronger_phrase(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    _seed_store(paths, ("qwen",))
    args = _cli_paths(monkeypatch, paths)

    monkeypatch.setattr(auth_cli, "_read_line", lambda: "yes")
    with pytest.raises(SystemExit) as exc:
        auth_cli.main([*args, "clear", "--provider", "all"])
    assert exc.value.code == 0
    assert TokenStore(paths.store).provider("qwen") is not None

    monkeypatch.setattr(auth_cli, "_read_line", lambda: "clear all")
    with pytest.raises(SystemExit) as exc:
        auth_cli.main([*args, "clear", "--provider", "all"])
    assert exc.value.code == 0
    assert TokenStore(paths.store).provider("qwen") is None
    env_text = Path(".env").read_text(encoding="utf-8")
    assert "GIGA_AUTH_KEY=" not in env_text
    assert "FP_KEY=keep" in env_text


def test_cli_missing_files_exit_zero(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    args = _cli_paths(monkeypatch, paths)
    with pytest.raises(SystemExit) as exc:
        auth_cli.main([*args, "clear", "--provider", "deepseek", "--yes"])
    assert exc.value.code == 0


def test_cli_unknown_provider_is_usage_error(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    args = _cli_paths(monkeypatch, paths)
    with pytest.raises(SystemExit) as exc:
        auth_cli.main([*args, "clear", "--provider", "bogus", "--dry-run"])
    assert exc.value.code == 2


def test_locked_profile_warns_and_continues(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    _seed_store(paths, ("glm",))
    profile = paths.browser_profile("glm")
    profile.mkdir(parents=True)
    (profile / "marker").write_text("locked", encoding="utf-8")

    def _locked(path, *args, **kwargs):
        raise OSError(errno.EBUSY, "Device or resource busy", str(path))

    monkeypatch.setattr(cleanup.shutil, "rmtree", _locked)
    outcome = execute(plan(paths=paths, provider="glm"))

    assert outcome.errors == []
    assert outcome.warnings
    assert str(profile) in outcome.warnings[0]
    assert profile.is_dir()
    assert TokenStore(paths.store).provider("glm") is None


def test_output_never_contains_token_values(tmp_path):
    paths = _paths(tmp_path)
    _seed_store(paths, ("qwen",))
    cleanup_plan = plan(paths=paths, provider="qwen")
    before = render_plan(cleanup_plan)
    outcome = execute(cleanup_plan)
    after = render_outcome(outcome)
    for value in SECRETS.values():
        assert value not in before
        assert value not in after


def test_absent_env_keys_are_not_reported_as_missing_file(tmp_path):
    paths = _paths(tmp_path)
    env_file = tmp_path / ".env"
    env_file.write_text("OTHER_SETTING=keep-me\n", encoding="utf-8")

    cleanup_plan = plan(paths=paths, provider="giga", env_file=env_file, dry_run=True)
    outcome = execute(cleanup_plan)

    assert has_changes(cleanup_plan) is False
    assert env_file not in outcome.missing
    assert outcome.missing == []
    assert "remove none" in render_plan(cleanup_plan)
    assert "Not found (skipped)" not in render_outcome(outcome)


def test_absent_store_entries_are_not_reported_as_missing_file(tmp_path):
    paths = _paths(tmp_path)
    _seed_store(paths, ("qwen",))

    cleanup_plan = plan(paths=paths, provider="glm", dry_run=True)
    outcome = execute(cleanup_plan)

    assert paths.store.is_file()
    assert paths.store not in outcome.missing
