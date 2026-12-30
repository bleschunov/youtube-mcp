import mimetypes
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO, Literal, TypedDict

import httpx
from pydantic import Field

from youtube_mcp import google
from youtube_mcp.errors import UserError

UPLOAD = "https://youtube.googleapis.com/upload/youtube/v3/videos"
CHUNK_SIZE = 8 * 1024 * 1024
UNKNOWN_RESULT = "Результат загрузки неизвестен. Проверьте видео в YouTube Studio."


class VideoMetadata(TypedDict):
    snippet: dict[str, object]
    status: dict[str, str]


def video_snippet(
    title: str, description: str, tags: list[str] | None, category_id: str | None
) -> dict[str, object]:
    if not title.strip() or len(title) > 100 or "<" in title or ">" in title:
        raise UserError("Укажите название до 100 символов без угловых скобок.")
    if len(description) > 5000 or "<" in description or ">" in description:
        raise UserError("Укажите описание до 5000 символов без угловых скобок.")
    snippet: dict[str, object] = {"title": title, "description": description}
    if tags:
        length = len(tags) - 1 + sum(len(tag) + (2 if " " in tag else 0) for tag in tags)
        if length > 500 or any(not tag.strip() for tag in tags):
            raise UserError("Укажите непустые теги до 500 символов с разделителями и кавычками.")
        snippet["tags"] = tags
    if category_id is not None:
        if not re.fullmatch("[1-9][0-9]*", category_id):
            raise UserError("Укажите положительный числовой ID категории YouTube.")
        snippet["categoryId"] = category_id
    return snippet


def check_schedule(instant: datetime) -> None:
    if instant <= datetime.now(UTC):
        raise UserError("Укажите в publish_at будущий момент публикации.")


def video_status(visibility: str, publish_at: str) -> dict[str, str]:
    status = {"privacyStatus": visibility}
    if not publish_at:
        return status
    if visibility != "private":
        raise UserError("Для публикации по расписанию оставьте visibility=private.")
    try:
        # fromisoformat accepts arbitrary separators and normalizes offsets like +02:60.
        if not re.fullmatch(
            r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:\.\d{1,6})?)?(?:Z|[+-]\d\d:[0-5]\d)",
            publish_at,
        ):
            raise ValueError
        instant = datetime.fromisoformat(publish_at).astimezone(UTC)
    except ValueError, OverflowError:
        raise UserError(
            "Укажите в publish_at дату, время и часовой пояс, например 2035-07-01T18:00:00+02:00."
        ) from None
    check_schedule(instant)
    status["publishAt"] = instant.isoformat().replace("+00:00", "Z")
    return status


def check_category(http: httpx.Client, category_id: str) -> None:
    categories = google.api(
        http, "GET", "videoCategories", params={"part": "snippet", "id": category_id}
    )
    if not any(
        item.get("id") == category_id and item.get("snippet", {}).get("assignable") is True
        for item in categories.get("items", [])
    ):
        raise UserError("Выберите доступную категорию YouTube или пропустите category_id.")


@contextmanager
def open_video(path: str) -> Iterator[tuple[BinaryIO, int, str]]:
    source = Path(path)
    mime = mimetypes.guess_file_type(source)[0] or "application/octet-stream"
    if not mime.startswith("video/") and mime != "application/octet-stream":
        raise UserError("Укажите путь к видеофайлу.")
    try:
        if not source.is_file():
            raise OSError
        file = source.open("rb")
    except OSError:
        raise UserError("Не удалось открыть видеофайл. Проверьте путь и права на чтение.") from None
    with file:
        size = os.fstat(file.fileno()).st_size
        if not 0 < size <= 256 * 1024**3:
            raise UserError("Укажите непустой видеофайл размером до 256 ГиБ.")
        yield file, size, mime


def session_url(location: str) -> httpx.URL:
    """Only send the file and bearer token to a documented YouTube upload endpoint."""
    try:
        url = httpx.URL(location)
        if (
            url.scheme == "https"
            and url.host in {"youtube.googleapis.com", "www.googleapis.com"}
            and url.port is None
            and not url.userinfo
            and not url.fragment
            and url.path == "/upload/youtube/v3/videos"
            and url.params.get("upload_id")
        ):
            return url
    except httpx.InvalidURL:
        pass
    raise UserError("YouTube не вернул допустимый адрес загрузки. Файл не отправлен.")


def start_upload(http: httpx.Client, metadata: VideoMetadata, size: int, mime: str) -> httpx.URL:
    # Validation may take time. A past publishAt makes YouTube publish immediately.
    if publish_at := metadata["status"].get("publishAt"):
        check_schedule(datetime.fromisoformat(publish_at))
    response = http.post(
        UPLOAD,
        params={"part": "snippet,status", "uploadType": "resumable"},
        headers={
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(size),
            "X-Upload-Content-Type": mime,
        },
        json=metadata,
    )
    google.check_response(response)
    return session_url(response.headers.get("Location", ""))


def uploaded_id(response: httpx.Response) -> str:
    try:
        video_id = response.json()["id"]
        if isinstance(video_id, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", video_id):
            return video_id
    except KeyError, ValueError, TypeError:
        pass
    raise UserError(UNKNOWN_RESULT)


def transfer(http: httpx.Client, url: httpx.URL, file: BinaryIO, size: int, mime: str) -> str:
    offset = 0
    while offset < size:
        length = min(CHUNK_SIZE, size - offset)
        try:
            chunk = file.read(length)
        except OSError:
            raise UserError("Не удалось прочитать видеофайл. Проверьте доступ к файлу.") from None
        if len(chunk) != length:
            raise UserError("Размер файла изменился. Проверьте исходное видео.")
        end = offset + len(chunk) - 1
        response = http.put(
            url,
            headers={"Content-Type": mime, "Content-Range": f"bytes {offset}-{end}/{size}"},
            content=chunk,
            timeout=120,
        )
        if response.status_code == 308:
            if response.headers.get("Range") != f"bytes=0-{end}":
                break
            offset = end + 1
            continue
        if response.is_server_error:
            break
        google.check_response(response)
        if end + 1 == size:
            return uploaded_id(response)
        break
    raise UserError(UNKNOWN_RESULT)


def upload_video(
    channel: str,
    path: str,
    title: str,
    description: str = "",
    tags: list[str] | None = None,
    category_id: str | None = None,
    visibility: Literal["private", "unlisted", "public"] = "private",
    publish_at: str = Field(default_factory=str, min_length=1),
) -> dict[str, str]:
    """Загрузить локальное видео или Shorts. По умолчанию доступ private.

    Для публикации по расписанию оставьте visibility=private и укажите в publish_at
    будущий момент с часовым поясом, например 2035-07-01T18:00:00+02:00.
    """
    metadata: VideoMetadata = {
        "snippet": video_snippet(title, description, tags, category_id),
        "status": video_status(visibility, publish_at),
    }
    with open_video(path) as (file, size, mime), google.verified_channel(channel) as (http, info):
        if category_id is not None:
            check_category(http, category_id)
        try:
            url = start_upload(http, metadata, size, mime)
            video_id = transfer(http, url, file, size, mime)
        except httpx.HTTPError, httpx.InvalidURL:
            raise UserError(f"Ошибка сети. {UNKNOWN_RESULT}") from None
        return {"channel_id": info["id"], "video_id": video_id}
