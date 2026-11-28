"""Independent namespace and fail-closed broker configuration."""
import pytest

from trading_system.marketdata import _credential, MarketDataError, MoomooDesktopSource
from trading_system.runtime import resolve_runtime_dir, RuntimeError
from trading_system.rest_transport import _private_bytes, RestTransportError


def test_quote_key_never_discovers_alpha_or_other_app_credentials(monkeypatch):
    monkeypatch.delenv("TRADING_MOOMOO_APPKEY", raising=False)
    monkeypatch.delenv("TRADING_MOOMOO_KEY_FILE", raising=False)
    monkeypatch.setenv("OPENAPI_HOST_APPKEY", "old-project-secret-do-not-use")
    monkeypatch.setenv("LOCALAPPDATA", "C:/old-project-private-keys")
    with pytest.raises(MarketDataError, match="HOST_CREDENTIAL_NOT_CONFIGURED"):
        _credential()


def test_only_explicit_trading_quote_key_is_used(monkeypatch):
    monkeypatch.setenv("TRADING_MOOMOO_APPKEY", "synthetic-test-key")
    monkeypatch.setenv("OPENAPI_HOST_APPKEY", "wrong-legacy-key")
    assert _credential() == "synthetic-test-key"


def test_quote_host_does_not_follow_legacy_project_environment(monkeypatch):
    monkeypatch.delenv("TRADING_MOOMOO_HOST", raising=False)
    monkeypatch.setenv("OPENAPI_HOST_URL", "https://example.invalid")
    assert MoomooDesktopSource().host == "http://127.0.0.1:22222"


@pytest.mark.parametrize("folder", ["OneDrive", "Google Drive", "alpha-lab", "alpha-paper-runtime"])
def test_runtime_and_credentials_refuse_synced_or_reference_paths_before_io(tmp_path, folder, monkeypatch):
    path = tmp_path / folder / "private.json"
    with pytest.raises(RuntimeError):
        resolve_runtime_dir(path.parent)
    def forbidden(*args, **kwargs):
        pytest.fail("Rejected private path must not be opened")
    monkeypatch.setattr(type(path), "open", forbidden)
    with pytest.raises(RestTransportError):
        _private_bytes(path)

