import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier, Event

import httpx
import pytest

from tests.client import mcp_client
from tests.google import Google
from tests.test_upload import SESSION, UPLOAD


def test_restart_resumes_at_googles_offset_in_the_middle_of_a_chunk(google: Google) -> None:
    assert google.connect().returncode == 0
    credentials = set(google.secrets)
    video = google.home / "film.mp4"
    video.write_bytes(b"film-data")
    args = {"channel": "UCone", "path": str(video), "title": "Фильм"}

    def interrupted(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, headers={"Location": SESSION})
        raise httpx.ReadError("network-canary")

    google.routes[UPLOAD] = interrupted
    with mcp_client() as client:
        error = client.call("upload_video", **args)
        assert error["isError"]
        operation = error["structuredContent"]
        assert operation["channel_id"] == "UCone"
        operation_id = operation["operation_id"]
        assert operation_id and operation_id in error["content"][0]["text"]
    assert "canary" not in str(error) + client.stderr
    assert credentials < google.secrets.keys()
    for path in google.home.rglob("*"):
        if path.is_file():
            assert b"canary" not in path.read_bytes()

    def resumed(request: httpx.Request) -> httpx.Response:
        if not request.content:
            return httpx.Response(308, headers={"Range": "bytes=0-2"})
        return httpx.Response(201, json={"id": "video-id"})

    google.routes[UPLOAD] = resumed
    with mcp_client() as client:
        result = client.call("upload_video", operation_id=operation_id, **args)
        assert not result["isError"], result
        assert result["structuredContent"] == {"channel_id": "UCone", "video_id": "video-id"}
    assert "canary" not in str(result) + client.stderr
    assert google.secrets.keys() == credentials
    start, first, lost_probe, probe, tail = [r for r in google.requests if r.url.path == UPLOAD]
    assert not lost_probe.content
    assert start.method == "POST" and first.content == video.read_bytes()
    for request in (probe, tail):
        assert request.method == "PUT" and str(request.url) == SESSION
        assert request.headers["Authorization"] == "Bearer access-canary-UCone"
    assert probe.headers["Content-Range"] == "bytes */9"
    assert probe.headers["Content-Length"] == "0" and probe.content == b""
    assert tail.headers["Content-Range"] == "bytes 3-8/9"
    assert tail.content == b"m-data"


def pause_upload(google: Google) -> dict[str, str]:
    assert google.connect().returncode == 0
    video = google.home / "film.mp4"
    video.write_bytes(b"film")
    args = {"channel": "UCone", "path": str(video), "title": "Фильм"}

    def interrupted(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, headers={"Location": SESSION})
        raise httpx.ReadError("network-canary")

    google.routes[UPLOAD] = interrupted
    with mcp_client() as client:
        error = client.call("upload_video", **args)
        assert error["isError"]
        return {**args, "operation_id": error["structuredContent"]["operation_id"]}


def test_resume_rejects_changed_file_parameters_and_channel_before_any_put(google: Google) -> None:
    args = pause_upload(google)
    assert google.connect("UCtwo", reuse=True).returncode == 0
    copy = google.home / "copy.mp4"
    copy.write_bytes(b"film")
    google.requests.clear()
    with mcp_client() as client:
        invalid: list[dict[str, object]] = [
            {"operation_id": "../channels"},
            {"operation_id": ""},
            {"operation_id": "null"},
            {"operation_id": None},
            {"channel": "UCtwo"},
            {"title": "Другой фильм"},
            {"description": "Новая версия"},
            {"tags": ["обновление"]},
            {"category_id": "22"},
            {"visibility": "public"},
            {"publish_at": "2099-01-01T00:00:00Z"},
            {"path": str(copy)},
        ]
        for changes in invalid:
            error = client.call("upload_video", **(args | changes))
            assert error["isError"] and "canary" not in str(error)
            assert all(r.method == "GET" for r in google.requests), changes
        google.identities["UCone"] = "UCtwo"
        error = client.call("upload_video", **args)
        assert error["isError"] and "connect" in str(error)
        google.identities.clear()
        video = google.home / "film.mp4"
        original = video.stat()
        video.write_bytes(b"edit")
        os.utime(video, ns=(original.st_atime_ns, original.st_mtime_ns))
        error = client.call("upload_video", **args)
        assert error["isError"] and "файл" in str(error)
    assert all(r.method == "GET" for r in google.requests)
    assert "canary" not in client.stderr


def test_recover_id_for_one_channel_after_kill_and_confirm_completed_upload(google: Google) -> None:
    assert google.connect().returncode == 0
    assert google.connect("UCtwo", reuse=True).returncode == 0
    video = google.home / "film.mp4"
    video.write_bytes(b"film")
    args = {"channel": "UCone", "path": str(video), "title": "Фильм"}
    sent = Event()
    killed = Event()

    def lost(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, headers={"Location": SESSION})
        if request.content:
            sent.set()
            killed.wait(10)
            raise httpx.ReadError("network-canary")
        return httpx.Response(201, json={"id": "published"})

    google.routes[UPLOAD] = lost
    try:
        with mcp_client(kill_on_exit=True) as client:
            client.send(
                {
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "upload_video", "arguments": args},
                }
            )
            assert sent.wait(5)
    finally:
        killed.set()
    with mcp_client() as client:
        pending = client.call("list_pending_uploads", channel="UCone")
        assert not pending["isError"] and "canary" not in str(pending)
        [entry] = pending["structuredContent"]["uploads"]
        assert entry["title"] == "Фильм"
        other = client.call("list_pending_uploads", channel="UCtwo")
        assert other["structuredContent"]["uploads"] == []
        result = client.call("upload_video", **args, operation_id=entry["operation_id"])
        assert result["structuredContent"] == {"channel_id": "UCone", "video_id": "published"}
        assert client.call("list_pending_uploads", channel="UCone")["structuredContent"] == {
            "channel_id": "UCone",
            "uploads": [],
        }
    assert [r.method for r in google.requests if r.url.path == UPLOAD] == ["POST", "PUT", "PUT"]
    assert "canary" not in client.stderr


def test_lost_final_response_returns_the_id_from_one_empty_probe(google: Google) -> None:
    assert google.connect().returncode == 0
    credentials = set(google.secrets)
    video = google.home / "film.mp4"
    video.write_bytes(b"film")

    def completed(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, headers={"Location": SESSION})
        if request.content:
            raise httpx.ReadError("network-canary")
        return httpx.Response(201, json={"id": "video-id"})

    google.routes[UPLOAD] = completed
    with mcp_client() as client:
        result = client.call("upload_video", channel="UCone", path=str(video), title="Фильм")
        assert not result["isError"], result
        assert result["structuredContent"] == {"channel_id": "UCone", "video_id": "video-id"}
    assert "canary" not in str(result) + client.stderr
    assert google.secrets.keys() == credentials
    start, first, probe = [r for r in google.requests if r.url.path == UPLOAD]
    assert start.method == "POST" and first.content == b"film"
    assert probe.method == "PUT" and str(probe.url) == SESSION
    assert probe.headers["Content-Range"] == "bytes */4" and not probe.content


@pytest.mark.parametrize("reject_probe", [False, True])
def test_rejected_metadata_closes_session_without_advising_resume(
    google: Google, reject_probe: bool
) -> None:
    assert google.connect().returncode == 0
    credentials = set(google.secrets)
    video = google.home / "film.mp4"
    video.write_bytes(b"film")

    def reject(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, headers={"Location": SESSION})
        if reject_probe and request.content:
            raise httpx.ReadError("network-canary")
        error = {"errors": [{"reason": "invalidVideoMetadata"}], "message": SESSION}
        return httpx.Response(400, json={"error": error})

    google.routes[UPLOAD] = reject
    with mcp_client() as client:
        result = client.call("upload_video", channel="UCone", path=str(video), title="Фильм")
        assert result["isError"] and "параметр" in str(result)
        assert "operation_id" not in str(result) and "повторите" not in str(result).lower()
        pending = client.call("list_pending_uploads", channel="UCone")
        assert pending["structuredContent"]["uploads"] == []
    assert google.secrets.keys() == credentials
    assert "canary" not in client.stderr + str(result)
    requests = [r for r in google.requests if r.url.path == UPLOAD]
    assert [r.method for r in requests if r.content] == ["POST", "PUT"]
    assert len(requests) == 2 + int(reject_probe)


def test_uncertain_and_expired_sessions_never_start_another_upload(google: Google) -> None:
    args = pause_upload(google)
    pending = set(google.secrets)
    google.requests.clear()

    def status(request: httpx.Request) -> httpx.Response:
        return response

    google.routes[UPLOAD] = status
    with mcp_client() as client:
        for response in [
            httpx.Response(308, headers={"Range": "bytes=1-2"}),
            httpx.Response(308, headers={"Range": "bytes=0-3"}),
            httpx.Response(308, headers={"Range": "bytes=0-4"}),
            httpx.Response(200, json={"id": SESSION}),
            httpx.Response(503, text=SESSION),
        ]:
            result = client.call("upload_video", **args)
            assert result["isError"] and "YouTube Studio" in str(result), response
            assert result["structuredContent"]["operation_id"] == args["operation_id"]
            assert "canary" not in str(result)
        response = httpx.Response(404, text=SESSION)
        result = client.call("upload_video", **args)
        assert result["isError"] and "истек" in str(result) and "YouTube Studio" in str(result)
        assert "canary" not in str(result)
        assert google.secrets.keys() < pending
        assert not client.call("list_pending_uploads", channel="UCone")["structuredContent"][
            "uploads"
        ]
        assert client.call("upload_video", **args)["isError"]
    requests = [r for r in google.requests if r.url.path == UPLOAD]
    assert len(requests) == 6
    assert all(r.method == "PUT" and not r.content and str(r.url) == SESSION for r in requests)
    assert "canary" not in client.stderr


def test_concurrent_uploads_keep_both_sessions_in_a_shared_keyring(google: Google) -> None:
    assert google.connect().returncode == 0
    credentials = set(google.secrets)
    video = google.home / "film.mp4"
    video.write_bytes(b"film")
    args = {"channel": "UCone", "path": str(video), "title": "Фильм"}
    starts = Barrier(2, timeout=5)
    google.vault_write_delay = 0.2

    def upload(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            location = f"{SESSION}-{starts.wait()}"
            return httpx.Response(200, headers={"Location": location})
        if request.content != b"lm":
            return httpx.Response(308, headers={"Range": "bytes=0-1"})
        return httpx.Response(201, json={"id": "video-" + str(request.url)[-1]})

    google.routes[UPLOAD] = upload
    with mcp_client() as first, mcp_client() as second, ThreadPoolExecutor() as pool:
        uploads = [pool.submit(c.call, "upload_video", **args) for c in (first, second)]
        operations = [
            job.result(timeout=10)["structuredContent"]["operation_id"] for job in uploads
        ]
    with mcp_client() as client:
        results = [client.call("upload_video", operation_id=op, **args) for op in operations]
        assert all(not result["isError"] for result in results), results
        assert {r["structuredContent"]["video_id"] for r in results} == {"video-0", "video-1"}
    assert google.secrets.keys() == credentials


def test_only_one_process_can_check_and_resume_the_same_session(google: Google) -> None:
    args = pause_upload(google)
    google.requests.clear()
    probing, release = Event(), Event()

    def resume(request: httpx.Request) -> httpx.Response:
        if not request.content:
            probing.set()
            release.wait(5)
            return httpx.Response(308)
        return httpx.Response(201, json={"id": "video-id"})

    google.routes[UPLOAD] = resume
    with mcp_client() as first, mcp_client() as second, ThreadPoolExecutor() as pool:
        future = pool.submit(first.call, "upload_video", **args)
        try:
            assert probing.wait(5)
            conflict = second.call("upload_video", **args)
            assert conflict["isError"] and "уже" in str(conflict)
        finally:
            release.set()
        result = future.result(timeout=5)
        assert result["structuredContent"]["video_id"] == "video-id"
    probe, upload = [r for r in google.requests if r.url.path == UPLOAD]
    assert probe.content == b"" and upload.content == b"film"


def test_resume_rechecks_file_if_rewritten_while_querying_offset(google: Google) -> None:
    args = pause_upload(google)
    google.requests.clear()

    def changed(request: httpx.Request) -> httpx.Response:
        (google.home / "film.mp4").write_bytes(b"edit")
        return httpx.Response(308, headers={"Range": "bytes=0-1"})

    google.routes[UPLOAD] = changed
    with mcp_client() as client:
        result = client.call("upload_video", **args)
        assert result["isError"] and "файл" in str(result)
    [probe] = [r for r in google.requests if r.url.path == UPLOAD]
    assert not probe.content


@pytest.mark.parametrize("failure", ["locked", "missing"])
def test_cleanup_failure_preserves_confirmed_video_id(google: Google, failure: str) -> None:
    args = pause_upload(google)

    def finished(request: httpx.Request) -> httpx.Response:
        if failure == "locked":
            google.locked = True
        else:
            google.secrets.clear()
        return httpx.Response(201, json={"id": "done"})

    google.routes[UPLOAD] = finished
    with mcp_client() as client:
        result = client.call("upload_video", **args)
        assert not result["isError"] and result["structuredContent"]["video_id"] == "done"
        assert "keyring" in str(result) and "canary" not in str(result)
        assert (
            client.call("list_pending_uploads", channel="UCone")["structuredContent"]["uploads"]
            == []
        )
    assert "canary" not in client.stderr


def test_resume_observes_youtube_retry_after_before_sending_more_data(google: Google) -> None:
    args = pause_upload(google)
    google.requests.clear()

    def retry_later(request: httpx.Request) -> httpx.Response:
        return httpx.Response(308, headers={"Retry-After": "60"})

    google.routes[UPLOAD] = retry_later
    with mcp_client() as client:
        result = client.call("upload_video", **args)
        assert result["isError"] and "позже" in str(result)
        assert result["structuredContent"]["operation_id"] == args["operation_id"]
    [probe] = [r for r in google.requests if r.url.path == UPLOAD]
    assert not probe.content


def test_resume_stops_if_publish_time_passes_during_the_probe(google: Google) -> None:
    assert google.connect().returncode == 0
    video = google.home / "film.mp4"
    video.write_bytes(b"film")

    def paused(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, headers={"Location": SESSION})
        if request.content:
            return httpx.Response(308, headers={"Range": "bytes=0-1"})
        time.sleep(max((deadline - datetime.now(UTC)).total_seconds(), 0))
        return httpx.Response(308, headers={"Range": "bytes=0-1"})

    google.routes[UPLOAD] = paused
    with mcp_client() as client:
        deadline = datetime.now(UTC) + timedelta(seconds=2)
        args = {
            "channel": "UCone",
            "path": str(video),
            "title": "Фильм",
            "publish_at": deadline.isoformat(),
        }
        error = client.call("upload_video", **args)
        operation_id = error["structuredContent"]["operation_id"]
        result = client.call("upload_video", operation_id=operation_id, **args)
        assert result["isError"] and "publish_at" in str(result) and "YouTube Studio" in str(result)
    start, first, probe = [r for r in google.requests if r.url.path == UPLOAD]
    assert start.method == "POST" and first.content == b"film" and not probe.content
