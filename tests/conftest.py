from collections.abc import Iterator
from pathlib import Path

import pytest
from platformdirs import user_config_path, user_data_path

from tests.google import Google, serve


@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(name, str(tmp_path))
    # On Windows platformdirs consults native known folders before LOCALAPPDATA.
    monkeypatch.setenv("WIN_PD_OVERRIDE_LOCAL_APPDATA", str(tmp_path))
    monkeypatch.setenv("WIN_PD_OVERRIDE_APPDATA", str(tmp_path))
    for name in ("CONFIG", "DATA", "STATE", "CACHE"):
        monkeypatch.setenv(f"XDG_{name}_HOME", str(tmp_path / name.lower()))
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")
    for folder in (user_config_path, user_data_path):
        path = folder("bleschunov-youtube-mcp", appauthor=False)
        assert path.resolve().is_relative_to(tmp_path.resolve()), path


@pytest.fixture
def google(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Google]:
    google = Google(tmp_path)
    with serve(google) as server:
        monkeypatch.setenv("TEST_GOOGLE_PORT", str(server.server_port))
        monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parent / "fakes"))
        try:
            yield google
        finally:
            server.shutdown()
