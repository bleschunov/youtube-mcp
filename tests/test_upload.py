import json
import time
from datetime import UTC, datetime, timedelta

import httpx

from tests.client import mcp_client
from tests.google import Google

UPLOAD = "/upload/youtube/v3/videos"
SESSION = f"https://www.googleapis.com{UPLOAD}?uploadType=resumable&upload_id=session-canary"


def test_upload_video_sends_metadata_and_private_video_to_verified_channel(google: Google) -> None:
    assert google.connect().returncode == 0
    video = google.home / "Выпуск.mp4"
    video.write_bytes(b"\x00film\xff")

    def upload(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, headers={"Location": SESSION})
        return httpx.Response(201, json={"id": "video-id"})

    google.routes[UPLOAD] = upload
    google.requests.clear()
    with mcp_client() as client:
        result = client.call(
            "upload_video",
            channel="UCone",
            path=str(video),
            title="Выпуск 1",
            description="Тестовый выпуск",
            tags=["выпуск", "первая серия"],
            category_id="22",
        )
        assert not result["isError"], result
        assert result["structuredContent"] == {"channel_id": "UCone", "video_id": "video-id"}

    verify, category, start, transfer = google.requests
    assert verify.url.path == "/youtube/v3/channels" and verify.url.params["mine"] == "true"
    assert category.url.path == "/youtube/v3/videoCategories"
    assert dict(category.url.params) == {"part": "snippet", "id": "22"}
    assert verify.headers["Authorization"] == start.headers["Authorization"]
    assert transfer.headers["Authorization"] == start.headers["Authorization"]
    assert start.method == "POST" and start.url.host == "youtube.googleapis.com"
    assert dict(start.url.params) == {"part": "snippet,status", "uploadType": "resumable"}
    assert start.headers["X-Upload-Content-Length"] == "6"
    assert start.headers["X-Upload-Content-Type"] == "video/mp4"
    assert json.loads(start.content) == {
        "snippet": {
            "title": "Выпуск 1",
            "description": "Тестовый выпуск",
            "tags": ["выпуск", "первая серия"],
            "categoryId": "22",
        },
        "status": {"privacyStatus": "private"},
    }
    assert transfer.method == "PUT" and str(transfer.url) == SESSION
    assert transfer.headers["Content-Type"] == "video/mp4"
    assert transfer.headers["Content-Length"] == "6"
    assert transfer.headers["Content-Range"] == "bytes 0-5/6"
    assert transfer.content == b"\x00film\xff"
    assert "canary" not in str(result) + client.stderr


def test_upload_sends_visibility_and_schedules_private_video_in_utc(google: Google) -> None:
    assert google.connect().returncode == 0
    video = google.home / "film.mp4"
    video.write_bytes(b"film")

    def upload(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, headers={"Location": SESSION})
        return httpx.Response(201, json={"id": "video-id"})

    google.routes[UPLOAD] = upload
    schedule = {"privacyStatus": "private", "publishAt": "2099-01-01T22:30:00Z"}
    with mcp_client() as client:
        for options, expected in [
            ({"visibility": "private"}, {"privacyStatus": "private"}),
            ({"visibility": "unlisted"}, {"privacyStatus": "unlisted"}),
            ({"visibility": "public"}, {"privacyStatus": "public"}),
            ({"publish_at": "2099-01-01T22:30:00Z"}, schedule),
            ({"publish_at": "2099-01-02T04:00:00+05:30", "visibility": "private"}, schedule),
            ({"publish_at": "2099-01-01T14:30:00-08:00"}, schedule),
        ]:
            google.requests.clear()
            result = client.call(
                "upload_video", channel="UCone", path=str(video), title="Фильм", **options
            )
            assert not result["isError"], result
            (start,) = [r for r in google.requests if r.method == "POST" and r.url.path == UPLOAD]
            assert json.loads(start.content)["status"] == expected


def test_unknown_arguments_cannot_start_a_second_or_unscheduled_upload(google: Google) -> None:
    assert google.connect().returncode == 0
    video = google.home / "film.mp4"
    video.write_bytes(b"film")
    google.requests.clear()
    with mcp_client() as client:
        for args in [
            {"operationId": "a" * 32},
            {"publishAt": "2099-01-01T12:00:00Z", "visibility": "public"},
            {"client_secret": "secret-canary"},
        ]:
            result = client.call(
                "upload_video", channel="UCone", path=str(video), title="Фильм", **args
            )
            assert result["isError"] and "параметр" in str(result)
            assert "canary" not in str(result)
            assert not google.requests
        for tool in client.request("tools/list")["tools"]:
            assert tool["inputSchema"]["additionalProperties"] is False
    assert "canary" not in client.stderr


def test_invalid_visibility_or_schedule_never_starts_upload(google: Google) -> None:
    assert google.connect().returncode == 0
    video = google.home / "film.mp4"
    video.write_bytes(b"film")
    google.requests.clear()
    with mcp_client() as client:
        invalid: list[dict[str, object]] = [
            {"visibility": "open"},
            {"visibility": "public", "publish_at": "2099-01-01T12:00:00Z"},
            {"visibility": "unlisted", "publish_at": "2099-01-01T12:00:00Z"},
            {"publish_at": "2000-01-01T12:00:00-08:00"},
            {"publish_at": "2099-01-01T12:00:00"},
            {"publish_at": "2099-01-01"},
            {"publish_at": "2099-02-29T00:00:00Z"},
            {"publish_at": "2099-01-01T00:00:00+02:60"},
            {"publish_at": "9999-12-31T23:00:00-02:00"},
            {"publish_at": ""},
            {"publish_at": 4070908800},
            {"publish_at": "null"},
            {"visibility": "public", "publish_at": None},
        ]
        for options in invalid:
            result = client.call(
                "upload_video", channel="UCone", path=str(video), title="Фильм", **options
            )
            assert result["isError"], options
            assert not any(r.url.path == UPLOAD for r in google.requests), options
            assert "publish_at" in str(result) or "visibility" in str(result), result


def test_schedule_that_expires_while_verifying_category_never_starts_upload(google: Google) -> None:
    assert google.connect().returncode == 0
    video = google.home / "film.mp4"
    video.write_bytes(b"film")

    def slow_categories(request: httpx.Request) -> httpx.Response:
        time.sleep(0.25)
        return httpx.Response(200, json={"items": [{"id": "22", "snippet": {"assignable": True}}]})

    google.routes["/youtube/v3/videoCategories"] = slow_categories
    with mcp_client() as client:
        soon = datetime.now(UTC) + timedelta(milliseconds=200)
        result = client.call(
            "upload_video",
            channel="UCone",
            path=str(video),
            title="Фильм",
            category_id="22",
            publish_at=soon.isoformat(),
        )
        assert result["isError"] and "publish_at" in str(result)
    assert not any(r.url.path == UPLOAD for r in google.requests)


def test_large_upload_uses_contiguous_chunks_acknowledged_by_youtube(google: Google) -> None:
    assert google.connect().returncode == 0
    video = google.home / "long.webm"
    content = bytes(range(251)) * 70000
    video.write_bytes(content)
    received = bytearray()

    def upload(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, headers={"Location": SESSION})
        received.extend(request.content)
        if len(received) < len(content):
            return httpx.Response(308, headers={"Range": f"bytes=0-{len(received) - 1}"})
        return httpx.Response(201, json={"id": "long-id"})

    google.routes[UPLOAD] = upload
    with mcp_client() as client:
        result = client.call("upload_video", channel="UCone", path=str(video), title="Фильм")
        assert not result["isError"], result
        assert result["structuredContent"]["video_id"] == "long-id"

    assert received == content
    chunks = [r for r in google.requests if r.method == "PUT"]
    assert len(chunks) > 1
    block = len(chunks[0].content)
    assert block % (256 * 1024) == 0
    offset = 0
    for chunk in chunks:
        assert str(chunk.url) == SESSION
        assert len(chunk.content) == min(block, len(content) - offset)
        end = offset + len(chunk.content)
        assert chunk.headers["Content-Range"] == f"bytes {offset}-{end - 1}/{len(content)}"
        offset = end


def test_long_upload_refreshes_and_verifies_before_insert_chunks_and_probe(google: Google) -> None:
    assert google.connect().returncode == 0
    video = google.home / "long.mp4"
    video.write_bytes(b"x" * (9 * 1024 * 1024))
    google.requests.clear()

    def categories(request: httpx.Request) -> httpx.Response:
        item = {"id": "22", "snippet": {"assignable": True}}
        return httpx.Response(200, headers={"X-Test-Elapsed-Hours": "2"}, json={"items": [item]})

    def upload(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, headers={"Location": SESSION, "X-Test-Elapsed-Hours": "4"})
        if not request.content:
            return httpx.Response(201, json={"id": "done"})
        if request.headers["Content-Range"].startswith("bytes 0-"):
            ack = {"Range": f"bytes=0-{len(request.content) - 1}", "X-Test-Elapsed-Hours": "6"}
            return httpx.Response(308, headers=ack)
        return httpx.Response(503, headers={"X-Test-Elapsed-Hours": "8"})

    google.routes["/youtube/v3/videoCategories"] = categories
    google.routes[UPLOAD] = upload
    with mcp_client() as client:
        result = client.call(
            "upload_video", channel="UCone", path=str(video), title="Фильм", category_id="22"
        )
        assert result["structuredContent"] == {"channel_id": "UCone", "video_id": "done"}
    calls = [r for r in google.requests if r.url.path == UPLOAD]
    assert [r.method for r in calls] == ["POST", "PUT", "PUT", "PUT"]
    assert not calls[-1].content
    assert len([r for r in google.requests if r.url.path == "/token"]) == 4
    for call in calls:
        assert call.headers["Authorization"] == "Bearer new-canary-UCone"
        verified = google.requests[google.requests.index(call) - 1]
        assert verified.url.path == "/youtube/v3/channels"
        assert verified.headers["Authorization"] == call.headers["Authorization"]
    assert "canary" not in client.stderr + str(result)


def test_changed_channel_after_refresh_stops_before_sending_file(google: Google) -> None:
    assert google.connect().returncode == 0
    video = google.home / "film.mp4"
    video.write_bytes(b"film")

    def switched(request: httpx.Request) -> httpx.Response:
        google.identities["UCone"] = "UCother"
        return httpx.Response(200, headers={"Location": SESSION, "X-Test-Elapsed-Hours": "2"})

    google.routes[UPLOAD] = switched
    with mcp_client() as client:
        result = client.call("upload_video", channel="UCone", path=str(video), title="Фильм")
        assert result["isError"] and "connect" in str(result)
        assert result["structuredContent"]["operation_id"]
    assert [r.method for r in google.requests if r.url.path == UPLOAD] == ["POST"]
    assert "canary" not in client.stderr + str(result)


def test_invalid_session_destinations_never_receive_a_token_or_bytes(google: Google) -> None:
    assert google.connect().returncode == 0
    video = google.home / "film.mp4"
    video.write_bytes(b"secret film")
    google.requests.clear()

    def upload(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Location": location})

    google.routes[UPLOAD] = upload
    with mcp_client() as client:
        for location in [
            SESSION.replace("https:", "http:"),
            SESSION.replace(".com", ".com.example.org"),
            SESSION.replace("www.", "user@www."),
            SESSION.replace(".com", ".com:8443"),
            SESSION.replace(UPLOAD, "/other"),
            SESSION + "#fragment",
            "https://www.googleapis.com:canary/",
            "",
        ]:
            result = client.call("upload_video", channel="UCone", path=str(video), title="Фильм")
            assert result["isError"], location
            assert "canary" not in str(result)
            assert not any(r.method == "PUT" for r in google.requests)
    assert "canary" not in client.stderr


def test_uncertain_result_never_repeats_upload_or_exposes_session(google: Google) -> None:
    assert google.connect().returncode == 0
    video = google.home / "film.mp4"
    video.write_bytes(b"film")

    def upload(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, headers={"Location": SESSION})
        if outcome is None:
            raise httpx.ReadError("network-canary")
        return outcome

    google.routes[UPLOAD] = upload
    with mcp_client() as client:
        for outcome in [
            None,
            httpx.Response(503, text=SESSION),
            httpx.Response(201, json={"id": SESSION}),
            httpx.Response(201, json={}),
            httpx.Response(201, text=SESSION),
            httpx.Response(308, headers={"Range": "bytes=0-40"}),
        ]:
            google.requests.clear()
            result = client.call("upload_video", channel="UCone", path=str(video), title="Фильм")
            assert result["isError"], outcome
            assert "canary" not in str(result)
            assert "YouTube Studio" in str(result)
            writes = [r.method for r in google.requests if r.url.path == UPLOAD and r.content]
            assert writes == ["POST", "PUT"]
    assert "canary" not in client.stderr


def test_upload_requires_a_readable_nonempty_video_before_opening_session(google: Google) -> None:
    assert google.connect().returncode == 0
    empty = google.home / "empty.mp4"
    empty.touch()
    other = google.home / "notes.txt"
    other.write_text("private")
    dotenv = google.home / ".env"
    dotenv.write_text("API_KEY=canary")
    secret = google.home / "private.key"
    secret.write_bytes(b"\x00canary")
    google.requests.clear()
    with mcp_client() as client:
        for path in [google.home / "missing.mp4", google.home, empty, other, dotenv, secret]:
            result = client.call("upload_video", channel="UCone", path=str(path), title="Фильм")
            assert result["isError"]
            assert "файл" in str(result).lower()
            assert "canary" not in str(result)
    assert not any(r.method in {"POST", "PUT"} for r in google.requests)


def test_upload_accepts_unusual_video_extensions_and_mp4_signature(google: Google) -> None:
    assert google.connect().returncode == 0

    def upload(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, headers={"Location": SESSION})
        return httpx.Response(201, json={"id": "video-id"})

    google.routes[UPLOAD] = upload
    with mcp_client() as client:
        for name, data in [
            ("film.MXF", b"film"),
            ("film", b"\x00\x00\x00\x14ftypisom\x00\x00\x02\x00mp41"),
        ]:
            video = google.home / name
            video.write_bytes(data)
            result = client.call("upload_video", channel="UCone", path=str(video), title="Фильм")
            assert not result["isError"], result
    assert len([r for r in google.requests if r.method == "PUT"]) == 2


def test_file_truncated_during_upload_does_not_send_an_invalid_range(google: Google) -> None:
    assert google.connect().returncode == 0
    video = google.home / "film.mp4"
    video.write_bytes(b"film")

    def truncate(request: httpx.Request) -> httpx.Response:
        video.write_bytes(b"")
        return httpx.Response(200, headers={"Location": SESSION})

    google.routes[UPLOAD] = truncate
    with mcp_client() as client:
        result = client.call("upload_video", channel="UCone", path=str(video), title="Фильм")
        assert result["isError"]
        assert "файл" in str(result).lower()
    assert not any(r.method == "PUT" for r in google.requests)


def test_invalid_video_metadata_cannot_start_a_session(google: Google) -> None:
    assert google.connect().returncode == 0
    video = google.home / "film.mp4"
    video.write_bytes(b"film")
    google.requests.clear()
    with mcp_client() as client:
        inputs: list[dict[str, object]] = [
            {"title": " "},
            {"title": "я" * 101},
            {"title": "фильм <3"},
            {"description": "описание>"},
            {"description": "я" * 5001},
            {"tags": ["выпуск", "  "]},
            {"tags": ["я" * 101]},
            {"tags": ["a"]},
            {"tags": ["é"]},
            {"tags": ["выпуск", "выпуск"]},
            # The five separators and quotes around the final tag bring this to 501.
            {"tags": [letter * 98 for letter in "abcde"] + ["a bc"]},
            {"category_id": "0"},
            {"category_id": "22,23"},
            {"category_id": ""},
        ]
        for invalid in inputs:
            arguments = {"title": "Фильм", **invalid}
            result = client.call("upload_video", channel="UCone", path=str(video), **arguments)
            assert result["isError"], invalid
            assert not any(r.method in {"POST", "PUT"} for r in google.requests), invalid


def test_category_must_exist_and_allow_video_uploads(google: Google) -> None:
    assert google.connect().returncode == 0
    video = google.home / "film.mp4"
    video.write_bytes(b"film")

    def categories(request: httpx.Request) -> httpx.Response:
        retired = {"id": "18", "snippet": {"assignable": False}}
        items = [retired] if request.url.params["id"] == "18" else []
        return httpx.Response(200, json={"items": items})

    google.routes["/youtube/v3/videoCategories"] = categories
    google.requests.clear()
    with mcp_client() as client:
        for category_id in ["18", "999999"]:
            result = client.call(
                "upload_video",
                channel="UCone",
                path=str(video),
                title="Фильм",
                category_id=category_id,
            )
            assert result["isError"]
            assert "категори" in str(result)
    assert all(r.method == "GET" for r in google.requests)


def test_same_short_gets_independent_sessions_only_for_explicit_verified_channels(
    google: Google,
) -> None:
    assert google.connect().returncode == 0
    assert google.connect("UCtwo", reuse=True).returncode == 0
    video = google.home / "portrait.mov"
    video.write_bytes(b"short 9:16")

    def upload(request: httpx.Request) -> httpx.Response:
        channel = google.channel_id(request)
        location = SESSION.replace("www.", "youtube.") + "-" + channel
        if request.method == "POST":
            return httpx.Response(200, headers={"Location": location})
        if str(request.url) != location:
            return httpx.Response(403)
        return httpx.Response(201, json={"id": "short-" + channel})

    google.routes[UPLOAD] = upload
    google.requests.clear()
    with mcp_client() as client:
        args = {"path": str(video), "title": "Прогулка"}
        for channel in ["UCone", "UCtwo"]:
            result = client.call("upload_video", channel=channel, **args)
            assert not result["isError"], result
            assert result["structuredContent"] == {
                "channel_id": channel,
                "video_id": "short-" + channel,
            }
            assert client.call("upload_video", **args)["isError"]
        google.identities["UCone"] = "UCtwo"
        mismatch = client.call("upload_video", channel="UCone", **args)
        assert mismatch["isError"] and "connect" in str(mismatch)

    starts = [r for r in google.requests if r.method == "POST"]
    assert [r.headers["Authorization"] for r in starts] == [
        "Bearer access-canary-UCone",
        "Bearer access-canary-UCtwo",
    ]
    for start in starts:
        assert json.loads(start.content) == {
            "snippet": {"title": "Прогулка", "description": ""},
            "status": {"privacyStatus": "private"},
        }
    assert [r.content for r in google.requests if r.method == "PUT"] == [b"short 9:16"] * 2
    assert "canary" not in client.stderr


def test_upload_distinguishes_channel_limit_from_project_quota_and_permissions(
    google: Google,
) -> None:
    assert google.connect().returncode == 0
    video = google.home / "film.mp4"
    video.write_bytes(b"film")

    def denied(request: httpx.Request) -> httpx.Response:
        return rejection

    google.routes[UPLOAD] = denied
    with mcp_client() as client:
        for status, reason, guidance in [
            (400, "uploadLimitExceeded", "лимит загрузок канала"),
            (403, "quotaExceeded", "квота"),
            (403, "forbidden", "прав"),
        ]:
            rejection = httpx.Response(
                status, json={"error": {"errors": [{"reason": reason}], "message": SESSION}}
            )
            result = client.call("upload_video", channel="UCone", path=str(video), title="Фильм")
            assert result["isError"] and guidance in str(result)
            assert "canary" not in str(result)
    assert not any(r.method == "PUT" for r in google.requests)
    assert "canary" not in client.stderr
