import hashlib
import json
import mimetypes
import os
import re
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BufferedReader
from pathlib import Path
from typing import Annotated, Literal, TypedDict

import httpx
from mcp.types import CallToolResult, TextContent
from pydantic import Field

from youtube_mcp import google
from youtube_mcp.errors import UserError
from youtube_mcp.upload_state import PendingUpload, operation_lock

UPLOAD = "https://youtube.googleapis.com/upload/youtube/v3/videos"
CHUNK_SIZE = 8 * 1024 * 1024
UNKNOWN_RESULT = "Результат загрузки неизвестен. Проверьте видео в YouTube Studio."
# MIME registries vary by OS, especially for formats like MXF.
VIDEO_SUFFIXES = (
    ".3gp .3gpp .avi .flv .m2ts .m4v .mkv .mov .mp4 .mpeg .mpg .mts .mxf .ogv .webm .wmv"
).split()


class ClosedUpload(UserError):
    """The upload was rejected or the session or publication window expired."""


def check_retry_after(response: httpx.Response) -> None:
    value = response.headers.get("Retry-After")
    if value and value != "0":
        delay = f" через {int(value)} с" if re.fullmatch("[0-9]{1,9}", value) else ""
        raise UserError(f"YouTube просит повторить попытку позже{delay}.")


def check_session(response: httpx.Response) -> None:
    if response.status_code in {404, 410}:
        raise ClosedUpload(
            "Сессия загрузки истекла. Перед новой загрузкой проверьте видео в YouTube Studio."
        )
    if response.status_code in {400, 413, 415, 422}:
        raise ClosedUpload(
            "YouTube отклонил загрузку. Продолжить эту сессию нельзя. "
            "Проверьте файл, параметры видео и результат в YouTube Studio."
        )
    if response.is_server_error:
        check_retry_after(response)
        raise UserError(UNKNOWN_RESULT)
    google.check_response(response)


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
    if tags is not None:
        cleaned = [tag.strip() for tag in tags]
        if "" in cleaned or any(len(tag) > 100 for tag in tags):
            raise UserError("Укажите непустые теги до 100 символов каждый.")
        if any(len(tag) == 1 and ord(tag) <= 255 for tag in cleaned):
            raise UserError("Тег из одного символа Latin-1 недопустим. Дополните тег.")
        if len(set(cleaned)) != len(tags):
            raise UserError("Удалите повторяющиеся теги.")
        length = len(",".join(tags)) + sum(2 for tag in tags if " " in tag)
        if length > 500:
            raise UserError("Сократите теги до 500 символов с разделителями и кавычками.")
        snippet["tags"] = tags
    if category_id is not None:
        if not re.fullmatch("[1-9][0-9]*", category_id):
            raise UserError("Укажите положительный числовой ID категории YouTube.")
        snippet["categoryId"] = category_id
    return snippet


def check_schedule(instant: datetime, *, active: bool = False) -> None:
    if instant <= datetime.now(UTC):
        if active:
            raise ClosedUpload(
                "Время публикации publish_at уже прошло. Загрузка остановлена. "
                "Перед новой загрузкой проверьте видео в YouTube Studio."
            )
        raise UserError("Укажите в publish_at будущий момент публикации.")


def video_status(visibility: str, publish_at: str, *, resume: bool) -> dict[str, str]:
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
    # A completed session can still report its ID after the scheduled publication time.
    if not resume:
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


@dataclass(frozen=True)
class VideoFile:
    file: BufferedReader
    size: int
    mime: str
    modified_ns: int

    def verify(self) -> None:
        info = os.fstat(self.file.fileno())
        if info.st_size != self.size or info.st_mtime_ns != self.modified_ns:
            raise UserError("Видеофайл изменился. Проверьте исходное видео.")

    def fingerprint(self, channel_id: str, metadata: VideoMetadata) -> str:
        """Bind the session to the verified channel, local source and actual insert request."""
        try:
            source = str(Path(self.file.name).resolve())
            digest = hashlib.file_digest(self.file, "sha256")
            self.verify()
        except OSError:
            raise UserError("Проверьте доступ к исходному файлу.") from None
        options = json.dumps([source, self.mime, channel_id, metadata], sort_keys=True)
        return hashlib.sha256(digest.digest() + options.encode()).hexdigest()

    def read_chunk(self, offset: int) -> bytes:
        length = min(CHUNK_SIZE, self.size - offset)
        try:
            self.file.seek(offset)
            chunk = self.file.read(length)
            self.verify()
        except OSError:
            raise UserError("Не удалось прочитать видеофайл. Проверьте доступ к файлу.") from None
        if len(chunk) != length:
            raise UserError("Размер файла изменился. Проверьте исходное видео.")
        return chunk


def video_mime(source: Path, file: BufferedReader) -> str:
    mime = mimetypes.guess_file_type(source)[0] or ""
    if mime.startswith("video/"):
        return mime
    if source.suffix.lower() in VIDEO_SUFFIXES:
        return "application/octet-stream"
    try:
        header = file.peek(12)[:12]
    except OSError:
        raise UserError("Не удалось прочитать видеофайл. Проверьте доступ к файлу.") from None
    if header[4:8] == b"ftyp" and header[8:] in {b"isom", b"mp41", b"mp42", b"avc1", b"qt  "}:
        return "application/octet-stream"
    if header.startswith(b"\x1a\x45\xdf\xa3") or (header[:4] == b"RIFF" and header[8:] == b"AVI "):
        return "application/octet-stream"
    raise UserError("Укажите путь к видеофайлу, например MP4, MOV или WebM.")


@contextmanager
def open_video(path: str) -> Iterator[VideoFile]:
    source = Path(path)
    try:
        source = source.resolve()
        if not source.is_file():
            raise OSError
        file = source.open("rb")
    except OSError, ValueError:
        raise UserError("Не удалось открыть видеофайл. Проверьте путь и права на чтение.") from None
    with file:
        info = os.fstat(file.fileno())
        if not 0 < info.st_size <= 256 * 1024**3:
            raise UserError("Укажите непустой видеофайл размером до 256 ГиБ.")
        mime = video_mime(source, file)
        yield VideoFile(file, info.st_size, mime, info.st_mtime_ns)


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


def start_upload(
    http: google.ChannelClient, metadata: VideoMetadata, size: int, mime: str
) -> httpx.URL:
    http.refresh_if_needed()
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
        if isinstance(video_id, str) and google.RESOURCE_ID.fullmatch(video_id):
            return video_id
    except KeyError, ValueError, TypeError:
        pass
    raise UserError(UNKNOWN_RESULT)


def transfer(
    http: google.ChannelClient,
    url: httpx.URL,
    video: VideoFile,
    resume: bool,
    publish_at: str | None,
) -> str:
    size = video.size
    offset = probe(http, url, size) if resume else 0
    if isinstance(offset, str):
        return offset
    while offset < size:
        chunk = video.read_chunk(offset)
        end = offset + len(chunk) - 1
        http.refresh_if_needed()
        if publish_at:
            check_schedule(datetime.fromisoformat(publish_at), active=True)
        try:
            response = http.put(
                url,
                headers={
                    "Content-Type": video.mime,
                    "Content-Range": f"bytes {offset}-{end}/{size}",
                },
                content=chunk,
                timeout=120,
            )
        except httpx.HTTPError:
            response = None
        if response is None or response.is_server_error:
            if response is not None:
                check_retry_after(response)
            if end + 1 == size:
                result = probe(http, url, size)
                if isinstance(result, str):
                    return result
            if response is None:
                raise UserError(f"Ошибка сети. {UNKNOWN_RESULT}")
            break
        if response.status_code == 308:
            check_retry_after(response)
            if response.headers.get("Range") != f"bytes=0-{end}":
                break
            offset = end + 1
            continue
        check_session(response)
        if end + 1 == size:
            return uploaded_id(response)
        break
    raise UserError(UNKNOWN_RESULT)


def probe(http: google.ChannelClient, url: httpx.URL, size: int) -> int | str:
    """Return the first missing byte, or the video ID if YouTube already accepted it."""
    http.refresh_if_needed()
    response = http.put(url, headers={"Content-Range": f"bytes */{size}"}, content=b"")
    if response.is_success:
        return uploaded_id(response)
    if response.status_code == 308:
        check_retry_after(response)
        if "Range" not in response.headers:
            return 0
        match = re.fullmatch(r"bytes=0-([0-9]{1,12})", response.headers["Range"])
        if match and (offset := int(match[1]) + 1) < size:
            return offset
    else:
        check_session(response)
    raise UserError(UNKNOWN_RESULT)


def interrupted(channel_id: str, operation_id: str, message: str) -> CallToolResult:
    text = (
        f"{message} Для продолжения повторите upload_video с исходными параметрами "
        f"и operation_id={operation_id}."
    )
    return CallToolResult(
        isError=True,
        content=[TextContent(type="text", text=text)],
        structuredContent={"channel_id": channel_id, "operation_id": operation_id},
    )


def upload_video(
    channel: str,
    path: str,
    title: str,
    description: str = "",
    tags: list[str] | None = None,
    category_id: str | None = None,
    visibility: Literal["private", "unlisted", "public"] = "private",
    publish_at: str = Field(default_factory=str, min_length=1),
    operation_id: str = Field(default_factory=str, min_length=1),
) -> Annotated[CallToolResult, dict[str, str]]:
    """Загрузить локальное видео или Shorts. По умолчанию доступ private.

    Для публикации по расписанию оставьте visibility=private и укажите в publish_at
    будущий момент с часовым поясом, например 2035-07-01T18:00:00+02:00.
    При обрыве повторите вызов с теми же параметрами и полученным operation_id.
    Если ID неизвестен, вызовите list_pending_uploads для этого канала.
    """
    metadata: VideoMetadata = {
        "snippet": video_snippet(title, description, tags, category_id),
        "status": video_status(visibility, publish_at, resume=bool(operation_id)),
    }
    with open_video(path) as video, google.verified_channel(channel) as (http, info):
        if category_id is not None and not operation_id:
            check_category(http, category_id)
        identifier = operation_id or secrets.token_hex(16)
        channel_id = info["id"]
        with operation_lock(identifier) as entry:
            digest = video.fingerprint(channel_id, metadata)
            pending = PendingUpload(entry, channel_id, title, digest)
            if not operation_id:
                try:
                    url = start_upload(http, metadata, video.size, video.mime)
                except httpx.HTTPError, httpx.InvalidURL:
                    raise UserError(f"Ошибка сети. {UNKNOWN_RESULT}") from None
                pending.save(str(url))
            else:
                url = session_url(pending.restore())
            try:
                video_id = transfer(
                    http, url, video, bool(operation_id), metadata["status"].get("publishAt")
                )
            except ClosedUpload as error:
                raise UserError(f"{error} {pending.discard()}".strip()) from None
            except httpx.HTTPError, httpx.InvalidURL:
                return interrupted(channel_id, identifier, f"Ошибка сети. {UNKNOWN_RESULT}")
            except UserError as error:
                return interrupted(channel_id, identifier, str(error))
            result = {"channel_id": channel_id, "video_id": video_id}
            if warning := pending.discard():
                result["warning"] = warning
            return CallToolResult(
                content=[TextContent(type="text", text=json.dumps(result, ensure_ascii=False))],
                structuredContent=result,
            )
