import re
from typing import Any

import httpx

from youtube_mcp import google, upload
from youtube_mcp.errors import UserError


def list_videos(channel: str, page_token: str | None = None) -> dict[str, object]:
    """Показать ID и названия видео канала. Для продолжения передайте next_page_token
    из ответа в поле page_token.
    """
    with google.verified_channel(channel) as (http, info):
        if not info["uploads"]:
            raise UserError("YouTube не указал плейлист загрузок. Проверьте доступ к каналу.")
        params = {"playlistId": info["uploads"], "part": "snippet", "maxResults": "50"}
        if page_token:
            params["pageToken"] = page_token
        page = google.api(http, "GET", "playlistItems", params=params)
    try:
        videos = [
            {"id": item["snippet"]["resourceId"]["videoId"], "title": item["snippet"]["title"]}
            for item in page["items"]
        ]
    except KeyError, TypeError:
        raise UserError("Неполный ответ YouTube. Повторите запрос списка видео.") from None
    return {
        "channel_id": info["id"],
        "videos": videos,
        "next_page_token": page.get("nextPageToken"),
    }


def owned_video(http: httpx.Client, channel_id: str, video_id: str, *parts: str) -> dict[str, Any]:
    """Load snippet and any additional parts only for the selected channel's video."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", video_id):
        raise UserError("Укажите один ID видео без ссылки.")
    result = google.api(
        http, "GET", "videos", params={"id": video_id, "part": ",".join(("snippet", *parts))}
    )
    items = result.get("items", [])
    if len(items) != 1:
        raise UserError(google.VIDEO_NOT_FOUND)
    video: dict[str, Any] = items[0]
    if video.get("id") != video_id or video.get("snippet", {}).get("channelId") != channel_id:
        raise UserError("Видео не принадлежит выбранному каналу. Проверьте ID видео и канал.")
    return video


def get_video_status(channel: str, video_id: str) -> dict[str, str | None]:
    """Узнать состояние загрузки и обработки видео на выбранном канале."""
    with google.verified_channel(channel) as (http, info):
        video = owned_video(http, info["id"], video_id, "status", "processingDetails")
    status = video["status"]
    details = video.get("processingDetails", {})
    result = {
        "channel_id": info["id"],
        "video_id": video["id"],
        "upload_status": status["uploadStatus"],
        "processing_status": details.get("processingStatus"),
    }
    if "failureReason" in status:
        result["failure_reason"] = status["failureReason"]
    if "rejectionReason" in status:
        result["rejection_reason"] = status["rejectionReason"]
    if "processingFailureReason" in details:
        result["processing_failure_reason"] = details["processingFailureReason"]
    return result


def update_video_metadata(
    channel: str,
    video_id: str,
    title: str | None = None,
    description: str | None = None,
    tags: list[str] | None = None,
    category_id: str | None = None,
) -> dict[str, object]:
    """Изменить название, описание, теги или категорию видео, сохранив пропущенные поля."""
    if title is None and description is None and tags is None and category_id is None:
        raise UserError(
            "Укажите хотя бы одно поле из списка title, description, tags, category_id."
        )
    with google.verified_channel(channel) as (http, info):
        current = owned_video(http, info["id"], video_id)["snippet"]
        snippet = upload.video_snippet(
            title if title is not None else current["title"],
            description if description is not None else current.get("description", ""),
            tags if tags is not None else current.get("tags"),
            category_id if category_id is not None else current["categoryId"],
        )
        if category_id is not None:
            upload.check_category(http, category_id)
        if tags == []:
            snippet["tags"] = []
        for key in ("defaultLanguage", "defaultAudioLanguage"):
            if key in current:
                snippet[key] = current[key]
        updated = google.api(
            http,
            "PUT",
            "videos",
            params={"part": "snippet"},
            json={"id": video_id, "snippet": snippet},
        )
    saved = updated.get("snippet")
    if (
        updated.get("id") != video_id
        or not isinstance(saved, dict)
        or not saved.get("title")
        or not saved.get("categoryId")
    ):
        raise UserError("Неполный ответ YouTube. Проверьте результат в YouTube Studio.")
    return {
        "channel_id": info["id"],
        "video_id": updated["id"],
        "title": saved["title"],
        "description": saved.get("description", ""),
        "tags": saved.get("tags", []),
        "category_id": saved["categoryId"],
    }
