import re
from typing import Any

import httpx

from youtube_mcp import google
from youtube_mcp.errors import UserError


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
