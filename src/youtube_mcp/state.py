import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import keyring
from filelock import FileLock
from keyring.backend import KeyringBackend
from keyring.backends.chainer import ChainerBackend
from platformdirs import user_data_path

from youtube_mcp.errors import UserError

APP = "bleschunov-youtube-mcp"
DATA = user_data_path(APP, appauthor=False)
CHANNELS = DATA / "channels.json"


@contextmanager
def native_keyring() -> Iterator[KeyringBackend]:
    """Never allow a chainer to fall back to a plaintext file backend."""
    try:
        backend = keyring.get_keyring()
        candidates = backend.backends if isinstance(backend, ChainerBackend) else [backend]
        for candidate in candidates:
            if type(candidate).__module__ in {
                "keyring.backends.macOS",
                "keyring.backends.Windows",
                "keyring.backends.SecretService",
                "keyring.backends.kwallet",
                "keyring.backends.libsecret",
            }:
                yield candidate
                return
    except Exception:
        # Native keyring backends raise OS-specific errors, sometimes with sensitive details.
        pass
    raise UserError("Настройте и разблокируйте системный keyring. Повторите операцию.")


def set_secret(name: str, value: str) -> None:
    with native_keyring() as backend:
        backend.set_password(APP, name, value)


def channels() -> dict[str, str]:
    if not CHANNELS.exists():
        return {}
    result: dict[str, str] = json.loads(CHANNELS.read_text(encoding="utf-8"))
    return result


def save_channel(channel_id: str, title: str, credentials: str) -> None:
    with channels_lock():
        entries = channels()
        entries[channel_id] = title
        set_secret(f"channel:{channel_id}", credentials)
        with TemporaryDirectory(dir=DATA) as directory:
            temp = Path(directory) / CHANNELS.name
            temp.write_text(json.dumps(entries), encoding="utf-8")
            temp.replace(CHANNELS)


def get_secret(name: str) -> str | None:
    with native_keyring() as backend:
        return backend.get_password(APP, name)


def channels_lock() -> FileLock:
    DATA.mkdir(parents=True, exist_ok=True)
    return FileLock(DATA / "channels.lock")
