from __future__ import annotations

import json
import ssl
from pathlib import Path

import httpx
import pytest

from freeproxy import ca
from freeproxy.ca import (
    BUNDLE_NAME,
    ROOT_NAME,
    SUB_NAME,
    CAError,
    check_bundle,
    install,
    main,
)
from tests.test_doctor import TEST_CA_PEM

ROOT_PEM = TEST_CA_PEM.encode()
# A distinct trailing marker keeps root/sub order observable without a second
# certificate; OpenSSL ignores text outside the PEM block.
SUB_PEM = ("# freeproxy test sub CA\n" + TEST_CA_PEM).encode()


def _factory_for(handler):
    """Build a ``_new_client``-compatible factory backed by MockTransport."""

    def factory(timeout: float, verify: bool = True) -> httpx.Client:
        return httpx.Client(
            transport=httpx.MockTransport(handler),
            timeout=timeout,
            follow_redirects=True,
            trust_env=False,
        )

    return factory


def _pem_handler(root: bytes = ROOT_PEM, sub: bytes = SUB_PEM):
    def handler(request: httpx.Request) -> httpx.Response:
        if "root" in str(request.url):
            return httpx.Response(200, content=root)
        if "sub" in str(request.url):
            return httpx.Response(200, content=sub)
        return httpx.Response(404)

    return handler


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


def _ok_client(monkeypatch: pytest.MonkeyPatch, **kwargs: bytes) -> None:
    monkeypatch.setattr(ca, "_new_client", _factory_for(_pem_handler(**kwargs)))


def test_install_writes_three_files_and_prints_bundle_line(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    _ok_client(monkeypatch)

    code = main(["install"])
    captured = capsys.readouterr()

    assert code == 0
    target = tmp_path / "secrets" / "certs"
    for name in (ROOT_NAME, SUB_NAME, BUNDLE_NAME):
        path = target / name
        assert path.is_file()
        assert _mode(path) == 0o600
    bundle = target / BUNDLE_NAME
    ssl.create_default_context(cafile=str(bundle))
    assert bundle.read_bytes() == ROOT_PEM.strip() + b"\n" + SUB_PEM.strip() + b"\n"
    assert f"GIGA_CA_BUNDLE={bundle.resolve()}" in captured.out
    assert "BEGIN CERTIFICATE" not in captured.out
    assert str(bundle.resolve()) in captured.out


def test_install_refuses_existing_without_force(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "certs"
    target.mkdir()
    existing = target / BUNDLE_NAME
    existing.write_text("old-bundle", encoding="utf-8")
    _ok_client(monkeypatch)

    code = main(["install", "--dir", str(target)])
    captured = capsys.readouterr()

    assert code == 1
    assert str(existing) in captured.err
    assert "--force" in captured.err
    assert existing.read_text(encoding="utf-8") == "old-bundle"
    assert not (target / ROOT_NAME).exists()
    assert not (target / SUB_NAME).exists()


def test_install_force_backs_up_and_overwrites(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "certs"
    target.mkdir()
    for name in (ROOT_NAME, SUB_NAME, BUNDLE_NAME):
        (target / name).write_text(f"old-{name}", encoding="utf-8")
    _ok_client(monkeypatch)

    code = main(["install", "--dir", str(target), "--force"])
    captured = capsys.readouterr()

    assert code == 0
    backups = sorted(target.glob(f"{BUNDLE_NAME}.bak-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == f"old-{BUNDLE_NAME}"
    assert len(list(target.glob(f"{ROOT_NAME}.bak-*"))) == 1
    assert len(list(target.glob(f"{SUB_NAME}.bak-*"))) == 1
    assert (target / BUNDLE_NAME).read_bytes().startswith(b"-----BEGIN CERTIFICATE-----")
    assert "backup" in captured.out
    assert f"GIGA_CA_BUNDLE={(target / BUNDLE_NAME).resolve()}" in captured.out


def test_invalid_pem_fails_without_partial_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "certs"
    malformed = b"-----BEGIN CERTIFICATE-----\nbm90IGEgY2VydA==\n-----END CERTIFICATE-----\n"
    _ok_client(monkeypatch, root=malformed)

    code = main(["install", "--dir", str(target)])
    captured = capsys.readouterr()

    assert code == 1
    assert "not a valid pem" in captured.err.lower()
    assert not target.exists()


def test_invalid_pem_raises_ca_error(tmp_path: Path) -> None:
    malformed = b"-----BEGIN CERTIFICATE-----\nbm90IGEgY2VydA==\n-----END CERTIFICATE-----\n"
    with pytest.raises(CAError, match="not a valid PEM"):
        install(tmp_path / "certs", client_factory=_factory_for(_pem_handler(root=malformed)))
    assert not (tmp_path / "certs").exists()


def test_non_pem_download_fails_without_partial_files(tmp_path: Path) -> None:
    with pytest.raises(CAError, match="not a PEM certificate"):
        install(tmp_path / "certs", client_factory=_factory_for(_pem_handler(root=b"junk\n")))
    assert not (tmp_path / "certs").exists()


def test_download_retries_unverified_on_certificate_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seen: list[bool] = []

    def factory(timeout: float, verify: bool = True) -> httpx.Client:
        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(verify)
            if verify:
                try:
                    raise ssl.SSLCertVerificationError(1, "certificate verify failed")
                except ssl.SSLCertVerificationError as cause:
                    raise httpx.ConnectError(
                        "CERTIFICATE_VERIFY_FAILED", request=request
                    ) from cause
            if "root" in str(request.url):
                return httpx.Response(200, content=ROOT_PEM)
            return httpx.Response(200, content=SUB_PEM)

        return httpx.Client(
            transport=httpx.MockTransport(handler),
            timeout=timeout,
            trust_env=False,
        )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ca, "_new_client", factory)

    code = main(["install"])
    captured = capsys.readouterr()

    assert code == 0
    assert seen == [True, False, True, False]
    assert "UNVERIFIED" in captured.err
    assert (tmp_path / "secrets" / "certs" / BUNDLE_NAME).is_file()


def test_non_certificate_download_error_does_not_disable_verification(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[bool] = []

    def factory(timeout: float, verify: bool = True) -> httpx.Client:
        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(verify)
            return httpx.Response(500)

        return httpx.Client(transport=httpx.MockTransport(handler), timeout=timeout)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ca, "_new_client", factory)

    code = main(["install"])
    captured = capsys.readouterr()

    assert code == 1
    assert calls == [True]
    assert "UNVERIFIED" not in captured.err
    assert not (tmp_path / "secrets" / "certs").exists()


def test_check_ok_human_and_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bundle = tmp_path / BUNDLE_NAME
    bundle.write_bytes(ROOT_PEM)

    assert main(["check", "--path", str(bundle)]) == 0
    human = capsys.readouterr().out
    assert "OK" in human
    assert str(bundle) in human
    assert str(bundle.stat().st_size) in human

    assert main(["check", "--path", str(bundle), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"ok": True, "path": str(bundle), "size": bundle.stat().st_size}


def test_check_missing_and_invalid(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "missing.pem"

    assert main(["check", "--path", str(missing), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["size"] is None
    assert "not found" in payload["error"]
    assert payload["path"] == str(missing)

    assert main(["check", "--path", str(missing)]) == 1
    assert "ERROR" in capsys.readouterr().err

    invalid = tmp_path / "invalid.pem"
    invalid.write_text("not a certificate\n", encoding="utf-8")
    result = check_bundle(invalid)
    assert result.ok is False
    assert result.size == invalid.stat().st_size
    assert main(["check", "--path", str(invalid), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_dir_override_and_gigachat_default_parent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ok_client(monkeypatch)
    explicit = tmp_path / "explicit"
    assert main(["install", "--dir", str(explicit)]) == 0
    assert (explicit / BUNDLE_NAME).is_file()

    configured = tmp_path / "configured" / "custom-name.pem"
    monkeypatch.setenv("GIGA_CA_BUNDLE", str(configured))
    assert main(["install"]) == 0
    assert (configured.parent / ROOT_NAME).is_file()
    assert (configured.parent / SUB_NAME).is_file()
    assert (configured.parent / BUNDLE_NAME).is_file()
    # check reads GIGA_CA_BUNDLE itself, not the default bundle name.
    assert main(["check", "--json"]) == 1
    result = check_bundle(configured)
    assert result.ok is False
    assert "not found" in (result.error or "")


def test_check_default_path_from_gigachat_bundle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configured = tmp_path / "custom.pem"
    configured.write_bytes(ROOT_PEM)
    monkeypatch.setenv("GIGA_CA_BUNDLE", str(configured))

    assert main(["check", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["path"] == str(configured)


def test_usage_errors_exit_two(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as missing:
        main([])
    assert missing.value.code == 2

    with pytest.raises(SystemExit) as bad_timeout:
        main(["install", "--timeout", "0"])
    assert bad_timeout.value.code == 2

    with pytest.raises(SystemExit) as bad_flag:
        main(["check", "--nope"])
    assert bad_flag.value.code == 2


def test_output_never_contains_environment_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sentinel = "giga-auth-key-sentinel-0123456789"
    monkeypatch.setenv("GIGA_AUTH_KEY", sentinel)
    monkeypatch.setenv("GIGA_CLIENT_SECRET", sentinel)
    monkeypatch.chdir(tmp_path)
    _ok_client(monkeypatch)

    assert main(["install"]) == 0
    install_out = capsys.readouterr()
    assert sentinel not in install_out.out
    assert sentinel not in install_out.err
    assert main(["check", "--json"]) == 0
    check_out = capsys.readouterr().out
    assert sentinel not in check_out
