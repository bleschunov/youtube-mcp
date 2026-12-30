import warnings
from io import BytesIO
from pathlib import Path

from PIL import Image

from youtube_mcp import google, videos
from youtube_mcp.errors import UserError

MAX_BYTES = 50 * 1024**2


def read_thumbnail(path: str) -> tuple[bytes, str]:
    source = Path(path)
    try:
        if not source.is_file():
            raise OSError
        with source.open("rb") as file:
            content = file.read(MAX_BYTES + 1)
    except OSError, ValueError:
        raise UserError("Проверьте путь к обложке и права на чтение файла.") from None
    if len(content) > MAX_BYTES:
        raise UserError("Выберите обложку размером до 50 МиБ.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content), formats=("JPEG", "PNG")) as image:
                image.load()
                return content, "image/jpeg" if image.format == "JPEG" else "image/png"
    except (
        OSError,
        ValueError,
        SyntaxError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        raise UserError("Выберите читаемое изображение JPEG или PNG.") from None


def set_thumbnail(channel: str, video_id: str, path: str) -> dict[str, str | bool]:
    """Установить обложку видео выбранного канала из локального JPEG или PNG."""
    content, mime = read_thumbnail(path)
    with google.verified_channel(channel) as (http, info):
        videos.owned_video(http, info["id"], video_id)
        result = google.api(
            http,
            "POST",
            google.THUMBNAILS,
            params={"videoId": video_id, "uploadType": "media"},
            headers={"Content-Type": mime},
            content=content,
            timeout=120,
        )
    items = result.get("items")
    details = items[0] if isinstance(items, list) and items else None
    if not isinstance(details, dict) or not any(
        isinstance(size, dict) and size.get("url") for size in details.values()
    ):
        raise UserError("Неполный ответ YouTube. Проверьте результат в YouTube Studio.")
    return {"channel_id": info["id"], "video_id": video_id, "thumbnail_set": True}
