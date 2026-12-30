import json
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import keyring
from filelock import FileLock
from keyring.backend import KeyringBackend
from keyring.backends.chainer import ChainerBackend
from platformdirs import user_config_path, user_data_path

from youtube_mcp.errors import UserError

APP = "bleschunov-youtube-mcp"
DATA = user_data_path(APP, appauthor=False)
CHANNELS = DATA / "channels.json"
CONFIG = user_config_path(APP, appauthor=False) / "config.toml"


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
                # Windows Credential Manager moves the current service entry to a
                # different target before writing the next one. Keep that move atomic
                # across processes, including when two separate uploads are active.
                DATA.mkdir(parents=True, exist_ok=True)
                with FileLock(DATA / "keyring.lock"):
                    yield candidate
                return
    except Exception:
        # Native keyring backends raise OS-specific errors, sometimes with sensitive details.
        pass
    raise UserError("Настройте и разблокируйте системный keyring. Повторите операцию.")


def set_secret(name: str, value: str) -> None:
    with native_keyring() as backend:
        backend.set_password(APP, name, value)


def delete_secret(name: str) -> None:
    with native_keyring() as backend:
        backend.delete_password(APP, name)


def save_json(path: Path, value: dict[str, str]) -> None:
    """Atomically replace a state file under the caller's lock."""
    with TemporaryDirectory(dir=path.parent) as directory:
        temp = Path(directory) / path.name
        temp.write_text(json.dumps(value), encoding="utf-8")
        temp.replace(path)


def channels() -> dict[str, str]:
    if not CHANNELS.exists():
        return {}
    result: dict[str, str] = json.loads(CHANNELS.read_text(encoding="utf-8"))
    return result


def aliases() -> dict[str, str]:
    try:
        with CONFIG.open("rb") as file:
            result = tomllib.load(file).get("aliases", {})
        if not isinstance(result, dict) or not all(
            isinstance(name, str) and name.strip() for name in result.values()
        ):
            raise ValueError
        return result
    except FileNotFoundError:
        return {}
    except OSError, ValueError:
        raise UserError(
            "Проверьте config.toml. В [aliases] укажите для каждого ID непустой псевдоним."
        ) from None


def resolve_channel(channel: str) -> str:
    connected = channels()
    matches = {channel_id for channel_id, name in aliases().items() if name == channel}
    if channel in connected:
        matches.add(channel)
    if len(matches) > 1:
        raise UserError("Неоднозначный выбор. Исправьте псевдонимы в config.toml.")
    if not matches or not matches.issubset(connected):
        raise UserError("Укажите ID или псевдоним канала из list_channels.")
    return matches.pop()


def save_channel(channel_id: str, title: str, credentials: str) -> None:
    with channels_lock():
        entries = channels()
        entries[channel_id] = title
        set_secret(f"channel:{channel_id}", credentials)
        save_json(CHANNELS, entries)


def get_secret(name: str) -> str | None:
    with native_keyring() as backend:
        return backend.get_password(APP, name)


def channels_lock() -> FileLock:
    DATA.mkdir(parents=True, exist_ok=True)
    return FileLock(DATA / "channels.lock")
