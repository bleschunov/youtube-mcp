import httpx
import pytest
from PIL import Image

from tests.client import mcp_client
from tests.google import Google

VIDEOS = "/youtube/v3/videos"
THUMBNAILS = "/upload/youtube/v3/thumbnails/set"


def connect_with_video(google: Google, owner: str = "UCone") -> dict[str, str]:
    assert google.connect().returncode == 0
    snippet = {"channelId": owner}
    video = {"id": "abcdefghijk", "snippet": snippet}
    google.routes[VIDEOS] = lambda _: httpx.Response(200, json={"items": [video]})
    google.requests.clear()
    return snippet


@pytest.mark.parametrize(("format_name", "mime"), [("PNG", "image/png"), ("JPEG", "image/jpeg")])
def test_set_thumbnail_sends_the_original_image_for_the_selected_video(
    google: Google, format_name: str, mime: str
) -> None:
    connect_with_video(google)
    image = {"default": {"url": "https://i.ytimg.com/vi/abcdefghijk/default.jpg"}}
    google.routes[THUMBNAILS] = lambda _: httpx.Response(200, json={"items": [image]})
    path = google.home / "обложка"
    Image.new("RGB", (1280, 720), "green").save(path, format_name)
    with mcp_client() as client:
        result = client.call(
            "set_thumbnail", channel="UCone", video_id="abcdefghijk", path=str(path)
        )
        assert not result["isError"], result
        assert result["structuredContent"] == {
            "channel_id": "UCone",
            "video_id": "abcdefghijk",
            "thumbnail_set": True,
        }
    (write,) = [r for r in google.requests if r.url.path == THUMBNAILS]
    assert write.method == "POST"
    assert write.url.host == "youtube.googleapis.com"
    assert dict(write.url.params) == {"videoId": "abcdefghijk", "uploadType": "media"}
    assert write.headers["Authorization"] == "Bearer access-canary-UCone"
    assert write.headers["Content-Type"] == mime
    assert write.content == path.read_bytes()


def test_unreadable_or_invalid_thumbnail_is_never_sent(google: Google) -> None:
    connect_with_video(google)
    path = google.home / "private-canary.png"
    with mcp_client() as client:
        args = {"channel": "UCone", "video_id": "abcdefghijk", "path": str(path)}
        missing = client.call("set_thumbnail", **args)
        assert missing["isError"] and "путь" in missing["content"][0]["text"]
        assert "canary" not in str(missing)

        Image.new("RGB", (1280, 720)).save(path, "PNG")
        data = path.read_bytes()
        for invalid in (b"", b"not an image", data[: len(data) // 2]):
            path.write_bytes(invalid)
            result = client.call("set_thumbnail", **args)
            assert result["isError"] and "JPEG" in result["content"][0]["text"]
            assert "canary" not in str(result)
        Image.new("RGB", (1280, 720)).save(path, "GIF")
        result = client.call("set_thumbnail", **args)
        assert result["isError"] and "JPEG" in result["content"][0]["text"]
    assert all(r.method == "GET" for r in google.requests)
    assert "canary" not in client.stderr


def test_thumbnail_exceeding_the_upload_limit_is_never_sent(google: Google) -> None:
    connect_with_video(google)
    path = google.home / "large.jpg"
    Image.new("RGB", (1280, 720)).save(path)
    with path.open("ab") as file:
        file.truncate(50 * 1024**2 + 1)
    with mcp_client() as client:
        result = client.call(
            "set_thumbnail", channel="UCone", video_id="abcdefghijk", path=str(path)
        )
        assert result["isError"] and "50 МиБ" in result["content"][0]["text"]
    assert all(r.method == "GET" for r in google.requests)


def test_thumbnail_rejections_explain_the_restriction_without_exposing_secrets(
    google: Google,
) -> None:
    connect_with_video(google)
    path = google.home / "image.jpg"
    Image.new("RGB", (1280, 720)).save(path)

    def reject(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status, json={"error": {"errors": [{"reason": reason}], "message": "body-canary"}}
        )

    google.routes[THUMBNAILS] = reject
    with mcp_client() as client:
        for status, reason, action in (
            (403, "forbidden", "облож"),
            (400, "invalidImage", "JPEG"),
            (429, "uploadRateLimitExceeded", "позже"),
            (403, "quotaExceeded", "квота"),
            (401, "authError", "connect"),
        ):
            google.requests.clear()
            result = client.call(
                "set_thumbnail", channel="UCone", video_id="abcdefghijk", path=str(path)
            )
            assert result["isError"] and action in result["content"][0]["text"], (
                status,
                reason,
                result,
            )
            assert "canary" not in str(result)
            assert [r.method for r in google.requests if r.url.path == THUMBNAILS] == ["POST"]
    assert "canary" not in client.stderr


def test_unconfirmed_thumbnail_change_is_never_retried(google: Google) -> None:
    connect_with_video(google)
    path = google.home / "image.png"
    Image.new("RGB", (1280, 720)).save(path)

    def respond(request: httpx.Request) -> httpx.Response:
        if reply is None:
            raise httpx.ReadError("network-canary")
        return reply

    google.routes[THUMBNAILS] = respond
    with mcp_client() as client:
        for reply in (
            None,
            httpx.Response(503, text="body-canary"),
            httpx.Response(200, json={}),
            httpx.Response(200, json={"items": []}),
            httpx.Response(200, json={"items": [{}]}),
            httpx.Response(200, json={"items": [{"default": {}}]}),
        ):
            google.requests.clear()
            result = client.call(
                "set_thumbnail", channel="UCone", video_id="abcdefghijk", path=str(path)
            )
            assert result["isError"] and "результат" in result["content"][0]["text"], (
                reply,
                result,
            )
            assert "canary" not in str(result)
            assert [r.method for r in google.requests if r.url.path == THUMBNAILS] == ["POST"]
    assert "canary" not in client.stderr


def test_thumbnail_requires_an_explicit_verified_channel_owning_the_video(google: Google) -> None:
    snippet = connect_with_video(google, owner="UCother")
    path = google.home / "image.png"
    Image.new("RGB", (1280, 720)).save(path)
    with mcp_client() as client:
        args = {"video_id": "abcdefghijk", "path": str(path)}
        foreign = client.call("set_thumbnail", channel="UCone", **args)
        assert foreign["isError"] and "не принадлежит" in foreign["content"][0]["text"]

        snippet["channelId"] = "UCone"
        missing = client.call("set_thumbnail", **args)
        assert missing["isError"] and "channel" in missing["content"][0]["text"]

        google.identities["UCone"] = "UCother"
        switched = client.call("set_thumbnail", channel="UCone", **args)
        assert switched["isError"] and "connect" in switched["content"][0]["text"]
    assert all(r.method == "GET" for r in google.requests)
