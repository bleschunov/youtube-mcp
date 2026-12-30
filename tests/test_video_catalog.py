import httpx

from tests.client import mcp_client
from tests.google import Google

ITEMS = "/youtube/v3/playlistItems"


def test_list_videos_returns_video_ids_from_the_channels_uploads(google: Google) -> None:
    assert google.connect().returncode == 0
    channel = {
        "id": "UCone",
        "snippet": {"title": "Мой канал"},
        "contentDetails": {"relatedPlaylists": {"uploads": "UUarchive"}},
    }
    google.routes["/youtube/v3/channels"] = lambda _: httpx.Response(200, json={"items": [channel]})
    page = {
        "items": [
            {
                "id": "playlist-entry",
                "snippet": {
                    "title": "Поездка",
                    "resourceId": {"kind": "youtube#video", "videoId": "abcdefghijk"},
                },
            }
        ],
        "nextPageToken": "page+/=",
    }
    google.routes[ITEMS] = lambda _: httpx.Response(200, json=page)

    with mcp_client() as client:
        result = client.call("list_videos", channel="UCone")
        assert not result["isError"], result
        assert result["structuredContent"] == {
            "channel_id": "UCone",
            "videos": [{"id": "abcdefghijk", "title": "Поездка"}],
            "next_page_token": "page+/=",
        }
    request = google.requests[-1]
    assert request.method == "GET" and request.url.path == ITEMS
    assert request.url.params["playlistId"] == "UUarchive"
    assert request.url.params["part"] == "snippet"
    assert "pageToken" not in request.url.params


def test_list_videos_can_resume_after_checking_an_empty_channel(google: Google) -> None:
    assert google.connect("UCone").returncode == 0
    assert google.connect("UCtwo", reuse=True).returncode == 0

    def uploads(request: httpx.Request) -> httpx.Response:
        playlist = request.url.params["playlistId"]
        token = request.url.params.get("pageToken")
        if playlist == "UUtwo":
            return httpx.Response(200, json={"items": []})
        if token is None:
            recent = {"title": "Новое видео", "resourceId": {"videoId": "new12345678"}}
            return httpx.Response(
                200, json={"items": [{"snippet": recent}], "nextPageToken": "page+/="}
            )
        if token != "page+/=":
            return httpx.Response(400)
        snippet = {"title": "Старое видео", "resourceId": {"videoId": "old12345678"}}
        return httpx.Response(200, json={"items": [{"snippet": snippet}]})

    google.routes[ITEMS] = uploads
    with mcp_client() as client:
        first = client.call("list_videos", channel="UCone")["structuredContent"]
        assert first["videos"] == [{"id": "new12345678", "title": "Новое видео"}]
        empty = client.call("list_videos", channel="UCtwo")["structuredContent"]
        assert empty == {"channel_id": "UCtwo", "videos": [], "next_page_token": None}
        last = client.call("list_videos", channel="UCone", page_token=first["next_page_token"])
        assert not last["isError"], last
        assert last["structuredContent"] == {
            "channel_id": "UCone",
            "videos": [{"id": "old12345678", "title": "Старое видео"}],
            "next_page_token": None,
        }

    assert [
        (google.channel_id(r), r.url.params["playlistId"], r.url.params.get("pageToken"))
        for r in google.requests
        if r.url.path == ITEMS
    ] == [("UCone", "UUone", None), ("UCtwo", "UUtwo", None), ("UCone", "UUone", "page+/=")]


def test_missing_uploads_playlist_is_not_treated_as_an_empty_channel(google: Google) -> None:
    assert google.connect().returncode == 0
    channel = {"id": "UCone", "snippet": {"title": "Мой канал"}}
    google.routes["/youtube/v3/channels"] = lambda _: httpx.Response(200, json={"items": [channel]})
    with mcp_client() as client:
        result = client.call("list_videos", channel="UCone")
        assert result["isError"], result
        assert "плейлист загрузок" in result["content"][0]["text"]
        assert "Проверьте" in result["content"][0]["text"]
    assert not any(r.url.path == ITEMS for r in google.requests)


def test_list_videos_reports_api_failures_without_returning_secrets(google: Google) -> None:
    assert google.connect().returncode == 0

    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadError("network-canary")

    error: dict[str, object] = {"message": "secret-canary"}
    google.routes[ITEMS] = lambda _: httpx.Response(403, json={"error": error})
    with mcp_client() as client:
        for reason, hint in [
            ("playlistItemsNotAccessible", "Проверьте разрешения"),
            ("quotaExceeded", "Проверьте лимиты"),
        ]:
            error["errors"] = [{"reason": reason}]
            result = client.call("list_videos", channel="UCone")
            assert result["isError"] and hint in result["content"][0]["text"]
            assert "canary" not in str(result)

        google.routes[ITEMS] = offline
        result = client.call("list_videos", channel="UCone", page_token="page-canary")
        assert result["isError"] and "Проверьте соединение" in result["content"][0]["text"]
    assert "canary" not in str(result) + client.stderr


def test_video_without_an_id_does_not_return_a_partial_catalog(google: Google) -> None:
    assert google.connect().returncode == 0
    item = {"id": "entry-canary", "snippet": {"title": "Видео", "resourceId": {}}}
    google.routes[ITEMS] = lambda _: httpx.Response(200, json={"items": [item]})
    with mcp_client() as client:
        result = client.call("list_videos", channel="UCone")
        assert result["isError"] and "Повторите" in result["content"][0]["text"]
    assert "canary" not in str(result) + client.stderr
