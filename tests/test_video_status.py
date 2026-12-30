import httpx
import pytest

from tests.client import mcp_client
from tests.google import Google

VIDEOS = "/youtube/v3/videos"


def test_transferred_video_becomes_ready_only_after_processing(google: Google) -> None:
    assert google.connect().returncode == 0
    video = {
        "id": "abcdefghijk",
        "snippet": {"channelId": "UCone"},
        "status": {"uploadStatus": "uploaded"},
        "processingDetails": {"processingStatus": "processing"},
    }
    google.routes[VIDEOS] = lambda _: httpx.Response(200, json={"items": [video]})
    with mcp_client() as client:
        result = client.call("get_video_status", channel="UCone", video_id="abcdefghijk")
        assert not result["isError"], result
        assert result["structuredContent"] == {
            "channel_id": "UCone",
            "video_id": "abcdefghijk",
            "upload_status": "uploaded",
            "processing_status": "processing",
        }
        request = next(r for r in google.requests if r.url.path == VIDEOS)
        assert request.method == "GET"
        assert request.url.params["id"] == "abcdefghijk"
        assert set(request.url.params["part"].split(",")) == {
            "snippet",
            "status",
            "processingDetails",
        }

        video["status"] = {"uploadStatus": "processed"}
        video["processingDetails"] = {"processingStatus": "succeeded"}
        ready = client.call("get_video_status", channel="UCone", video_id="abcdefghijk")
        assert ready["structuredContent"]["upload_status"] == "processed"
        assert ready["structuredContent"]["processing_status"] == "succeeded"


@pytest.mark.parametrize("video_id, owner", [("abcdefghijk", "UCother"), ("other-video", "UCone")])
def test_status_requires_the_requested_video_to_belong_to_the_channel(
    google: Google, video_id: str, owner: str
) -> None:
    assert google.connect().returncode == 0
    video = {
        "id": video_id,
        "snippet": {"channelId": owner},
        "status": {"uploadStatus": "processed"},
        "processingDetails": {"processingStatus": "succeeded"},
    }
    google.routes[VIDEOS] = lambda _: httpx.Response(200, json={"items": [video]})
    with mcp_client() as client:
        result = client.call("get_video_status", channel="UCone", video_id="abcdefghijk")
        assert result["isError"], result
        assert "канал" in result["content"][0]["text"]
        assert "structuredContent" not in result


def test_missing_video_is_distinct_from_insufficient_permissions(google: Google) -> None:
    assert google.connect().returncode == 0
    with mcp_client() as client:
        google.routes[VIDEOS] = lambda _: httpx.Response(200, json={"items": []})
        missing = client.call("get_video_status", channel="UCone", video_id="abcdefghijk")
        assert missing["isError"]
        assert "Проверьте ID" in missing["content"][0]["text"]

        google.routes[VIDEOS] = lambda _: httpx.Response(
            404, json={"error": {"errors": [{"reason": "videoNotFound"}]}}
        )
        unavailable = client.call("get_video_status", channel="UCone", video_id="abcdefghijk")
        assert unavailable["isError"]
        assert "Проверьте ID" in unavailable["content"][0]["text"]

        google.routes[VIDEOS] = lambda _: httpx.Response(
            403, json={"error": {"errors": [{"reason": "forbidden"}], "message": "api-canary"}}
        )
        denied = client.call("get_video_status", channel="UCone", video_id="abcdefghijk")
        assert denied["isError"]
        assert "прав" in denied["content"][0]["text"]
        assert "разрешения" in denied["content"][0]["text"]
    assert "canary" not in client.stderr + str(denied)


def test_failed_video_reports_upload_and_processing_reasons_separately(google: Google) -> None:
    assert google.connect().returncode == 0
    video = {
        "id": "abcdefghijk",
        "snippet": {"channelId": "UCone"},
        "status": {"uploadStatus": "failed", "failureReason": "conversion"},
        "processingDetails": {
            "processingStatus": "failed",
            "processingFailureReason": "transcodeFailed",
        },
    }
    google.routes[VIDEOS] = lambda _: httpx.Response(200, json={"items": [video]})
    with mcp_client() as client:
        result = client.call("get_video_status", channel="UCone", video_id="abcdefghijk")
        assert result["structuredContent"] == {
            "channel_id": "UCone",
            "video_id": "abcdefghijk",
            "upload_status": "failed",
            "failure_reason": "conversion",
            "processing_status": "failed",
            "processing_failure_reason": "transcodeFailed",
        }


def test_rejected_video_can_lack_processing_details(google: Google) -> None:
    assert google.connect().returncode == 0
    video = {
        "id": "abcdefghijk",
        "snippet": {"channelId": "UCone"},
        "status": {"uploadStatus": "rejected", "rejectionReason": "copyright"},
    }
    google.routes[VIDEOS] = lambda _: httpx.Response(200, json={"items": [video]})
    with mcp_client() as client:
        result = client.call("get_video_status", channel="UCone", video_id="abcdefghijk")
        assert result["structuredContent"] == {
            "channel_id": "UCone",
            "video_id": "abcdefghijk",
            "upload_status": "rejected",
            "processing_status": None,
            "rejection_reason": "copyright",
        }


def test_status_requires_one_video_id_before_requesting_video_details(google: Google) -> None:
    assert google.connect().returncode == 0
    with mcp_client() as client:
        for value in ("", "  ", "abcdefghijk,other-video"):
            result = client.call("get_video_status", channel="UCone", video_id=value)
            assert result["isError"]
            assert "ID видео" in result["content"][0]["text"]
    assert not any(request.url.path == VIDEOS for request in google.requests)
