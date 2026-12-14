import pytest
from pydantic import ValidationError
from divine_api.settings import Settings


def test_mode_defaults_to_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DIVINE_MODE", raising=False)
    assert Settings().mode == "server"


def test_mode_local_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIVINE_MODE", "local")
    assert Settings().mode == "local"


def test_mode_typo_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIVINE_MODE", "locaal")
    with pytest.raises(ValidationError):
        Settings()
