"""Local upload records. Only the native keyring ever holds a session URL."""

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from filelock import FileLock, Timeout

from youtube_mcp import state
from youtube_mcp.errors import UserError

UPLOADS = state.DATA / "uploads"
OPERATION_ID = re.compile("[a-f0-9]{32}")


def list_pending_uploads(channel: str) -> dict[str, object]:
    """Найти operation_id активных и прерванных загрузок канала после перезапуска MCP."""
    channel_id = state.resolve_channel(channel)
    uploads = []
    for path in sorted(UPLOADS.glob("*.json")):
        if not OPERATION_ID.fullmatch(path.stem):
            continue
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            # A concurrent upload finished after the directory listing.
            continue
        except OSError, ValueError:
            raise UserError("Проверьте локальные данные незавершённых загрузок.") from None
        if (
            isinstance(saved, dict)
            and saved.get("channel_id") == channel_id
            and isinstance(saved.get("title"), str)
        ):
            uploads.append({"operation_id": path.stem, "title": saved["title"]})
    return {"channel_id": channel_id, "uploads": uploads}


@contextmanager
def operation_lock(identifier: str) -> Iterator[Path]:
    if not OPERATION_ID.fullmatch(identifier):
        raise UserError("Проверьте operation_id.")
    try:
        UPLOADS.mkdir(exist_ok=True)
        with FileLock(UPLOADS / f"{identifier}.lock", timeout=0):
            yield UPLOADS / f"{identifier}.json"
    except Timeout:
        raise UserError("Другой процесс уже выполняет загрузку. Дождитесь результата.") from None
    except OSError:
        raise UserError("Проверьте доступ к каталогу загрузок.") from None


@dataclass(frozen=True)
class PendingUpload:
    entry: Path
    channel_id: str
    title: str
    digest: str

    @property
    def key(self) -> str:
        # Never derive the keyring lookup from an editable state file.
        return f"upload:{self.entry.stem}:{self.digest}"

    @property
    def record(self) -> dict[str, str]:
        return {"channel_id": self.channel_id, "title": self.title, "digest": self.digest}

    def save(self, url: str) -> None:
        state.set_secret(self.key, url)
        try:
            state.save_json(self.entry, self.record)
        except OSError:
            state.delete_secret(self.key)
            raise UserError("Не удалось сохранить загрузку. Проверьте свободное место.") from None

    def restore(self) -> str:
        try:
            saved = json.loads(self.entry.read_text(encoding="utf-8"))
        except OSError, ValueError:
            raise UserError("Загрузка не найдена. Проверьте operation_id и канал.") from None
        if saved != self.record:
            raise UserError("Проверьте канал, исходный файл и параметры загрузки.")
        url = state.get_secret(self.key)
        if not url:
            raise UserError("Сессия отсутствует в keyring. Проверьте видео в YouTube Studio.")
        return url

    def discard(self) -> str:
        """Cleanup errors must not hide a confirmed video ID."""
        warnings = []
        try:
            state.delete_secret(self.key)
        except UserError:
            warnings.append(
                f"Убедитесь, что запись upload:{self.entry.stem}:… удалена из системного keyring."
            )
        try:
            self.entry.unlink(missing_ok=True)
        except OSError:
            warnings.append(f"Удалите файл uploads/{self.entry.name} из каталога данных.")
        return " ".join(warnings)
