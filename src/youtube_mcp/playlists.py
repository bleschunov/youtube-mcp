import re
from typing import Literal

from youtube_mcp import google
from youtube_mcp.errors import UserError


def list_playlists(channel: str, page_token: str | None = None) -> dict[str, object]:
    """Показать ID и названия плейлистов выбранного канала."""
    params = {"mine": "true", "part": "snippet", "maxResults": "50"}
    if page_token:
        params["pageToken"] = page_token
    with google.verified_channel(channel) as (http, info):
        page = google.api(http, "GET", "playlists", params=params)
    return {
        "channel_id": info["id"],
        "playlists": [
            {"id": item["id"], "title": item["snippet"]["title"]} for item in page.get("items", [])
        ],
        "next_page_token": page.get("nextPageToken"),
    }


def created_id(result: dict[str, object]) -> str:
    resource_id = result.get("id")
    if not isinstance(resource_id, str) or not resource_id.strip():
        raise UserError("YouTube не вернул ID. Проверьте результат в YouTube перед повтором.")
    return resource_id


def create_playlist(
    channel: str,
    title: str,
    description: str = "",
    visibility: Literal["private", "unlisted", "public"] = "private",
) -> dict[str, str]:
    """Создать плейлист на выбранном канале. По умолчанию доступ есть только у владельца."""
    if not title.strip() or len(title) > 150:
        raise UserError("Укажите название плейлиста длиной от 1 до 150 символов.")
    with google.verified_channel(channel) as (http, info):
        playlist = google.api(
            http,
            "POST",
            "playlists",
            params={"part": "snippet,status"},
            json={
                "snippet": {"title": title, "description": description},
                "status": {"privacyStatus": visibility},
            },
        )
    return {"channel_id": info["id"], "playlist_id": created_id(playlist)}


def add_video_to_playlist(channel: str, playlist_id: str, video_id: str) -> dict[str, str]:
    """Добавить видео по ID в плейлист выбранного канала и вернуть ID нового элемента."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", playlist_id):
        raise UserError("Укажите один ID плейлиста без ссылки.")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", video_id):
        raise UserError("Укажите один ID видео без ссылки.")
    with google.verified_channel(channel) as (http, info):
        page = google.api(http, "GET", "playlists", params={"id": playlist_id, "part": "snippet"})
        playlists = page.get("items", [])
        if len(playlists) != 1 or playlists[0].get("id") != playlist_id:
            raise UserError("Плейлист не найден. Проверьте ID плейлиста и доступ к нему.")
        if playlists[0].get("snippet", {}).get("channelId") != info["id"]:
            raise UserError("Плейлист не принадлежит выбранному каналу. Проверьте ID и канал.")
        item = google.api(
            http,
            "POST",
            "playlistItems",
            params={"part": "snippet"},
            json={
                "snippet": {
                    "playlistId": playlist_id,
                    "resourceId": {"kind": "youtube#video", "videoId": video_id},
                }
            },
        )
    return {
        "channel_id": info["id"],
        "playlist_id": playlist_id,
        "video_id": video_id,
        "playlist_item_id": created_id(item),
    }
