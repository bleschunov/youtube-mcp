import httpx
import pytest

from tests.client import mcp_client
from tests.google import Google

COLUMNS = [
    "likes",
    "estimatedMinutesWatched",
    "subscribersLost",
    "averageViewDuration",
    "comments",
    "views",
    "subscribersGained",
]
HEADERS = [{"name": name, "columnType": "METRIC", "dataType": "INTEGER"} for name in COLUMNS]


def test_video_from_another_channel_is_rejected_before_requesting_analytics(google: Google) -> None:
    assert google.connect().returncode == 0
    video = {"id": "abcdefghijk", "snippet": {"channelId": "UCother"}}
    google.routes["/youtube/v3/videos"] = lambda _: httpx.Response(200, json={"items": [video]})
    with mcp_client() as client:
        result = client.call(
            "get_analytics",
            channel="UCone",
            video_id="abcdefghijk",
            start_date="2025-01-01",
            end_date="2025-01-31",
        )
        assert result["isError"], result
        assert "канал" in result["content"][0]["text"]
    assert not any(r.url.path == "/v2/reports" for r in google.requests)


def test_video_filter_applies_to_one_report_only(google: Google) -> None:
    assert google.connect().returncode == 0
    video = {"id": "abcdefghijk", "snippet": {"channelId": "UCone"}}
    google.routes["/youtube/v3/videos"] = lambda _: httpx.Response(200, json={"items": [video]})

    def report(request: httpx.Request) -> httpx.Response:
        row = [9, 750, 1, 90, 7, 500, 4]
        if request.url.params.get("filters") == "video==abcdefghijk":
            row = [3, 100, 0, 60, 2, 100, 1]
        return httpx.Response(200, json={"columnHeaders": HEADERS, "rows": [row]})

    google.routes["/v2/reports"] = report
    period = {"channel": "UCone", "start_date": "2025-01-01", "end_date": "2025-01-31"}
    with mcp_client() as client:
        result = client.call("get_analytics", **period, video_id="abcdefghijk")
        filtered = result["structuredContent"]
        channel = client.call("get_analytics", **period)["structuredContent"]
    assert filtered["channel_id"] == "UCone"
    assert filtered["video_id"] == "abcdefghijk"
    assert filtered["metrics"] == {
        "views": 100,
        "estimatedMinutesWatched": 100,
        "averageViewDuration": 60,
        "likes": 3,
        "comments": 2,
        "subscribersGained": 1,
        "subscribersLost": 0,
    }
    assert channel["metrics"]["views"] == 500
    assert filtered["metrics"].keys() == channel["metrics"].keys()
    assert filtered["units"] == channel["units"]
    assert channel["video_id"] is None
    by_video, by_channel = [r.url.params for r in google.requests if r.url.path == "/v2/reports"]
    assert "filters" not in by_channel
    assert dict(by_video) == {**by_channel, "filters": "video==abcdefghijk"}


def test_one_day_channel_report_matches_values_by_column_name(google: Google) -> None:
    assert google.connect().returncode == 0
    google.routes["/v2/reports"] = lambda request: httpx.Response(
        200, json={"columnHeaders": HEADERS, "rows": [[9, 750, 1, 90, 7, 500, 4]]}
    )
    with mcp_client() as client:
        result = client.call(
            "get_analytics", channel="UCone", start_date="2024-02-29", end_date="2024-02-29"
        )
        assert not result["isError"], result
        assert result["structuredContent"] == {
            "channel_id": "UCone",
            "start_date": "2024-02-29",
            "end_date": "2024-02-29",
            "video_id": None,
            "empty": False,
            "metrics": {
                "views": 500,
                "estimatedMinutesWatched": 750,
                "averageViewDuration": 90,
                "likes": 9,
                "comments": 7,
                "subscribersGained": 4,
                "subscribersLost": 1,
            },
            "units": {"estimatedMinutesWatched": "minutes", "averageViewDuration": "seconds"},
        }
    (report,) = [r for r in google.requests if r.url.path == "/v2/reports"]
    assert report.method == "GET"
    assert report.url.host == "youtubeanalytics.googleapis.com"
    assert report.headers["Authorization"] == "Bearer access-canary-UCone"
    query = dict(report.url.params)
    assert set(query.pop("metrics").split(",")) == set(COLUMNS)
    assert query == {
        "ids": "channel==UCone",
        "startDate": "2024-02-29",
        "endDate": "2024-02-29",
    }


def test_invalid_calendar_range_stops_before_requesting_analytics(google: Google) -> None:
    assert google.connect().returncode == 0
    with mcp_client() as client:
        for start, end in [
            ("2024-03-02", "2024-03-01"),
            ("2023-02-29", "2023-03-01"),
            ("2024-03-01", "2024-03-02T00:00:00"),
        ]:
            result = client.call("get_analytics", channel="UCone", start_date=start, end_date=end)
            assert result["isError"]
            assert "дат" in result["content"][0]["text"]
    assert not any(r.url.path == "/v2/reports" for r in google.requests)


@pytest.mark.parametrize("video_id", [None, "abcdefghijk"])
def test_no_rows_is_an_empty_report_but_zeroes_are_data(
    google: Google, video_id: str | None
) -> None:
    assert google.connect().returncode == 0
    if video_id is not None:
        video = {"id": video_id, "snippet": {"channelId": "UCone"}}
        google.routes["/youtube/v3/videos"] = lambda _: httpx.Response(200, json={"items": [video]})
    table: dict[str, object] = {"columnHeaders": HEADERS}
    google.routes["/v2/reports"] = lambda request: httpx.Response(200, json=table)
    with mcp_client() as client:
        period = {"channel": "UCone", "start_date": "2025-01-01", "end_date": "2025-01-31"}
        for include_rows in (False, True):
            if include_rows:
                table["rows"] = []
            result = client.call("get_analytics", **period, video_id=video_id)
            assert not result["isError"], result
            report = result["structuredContent"]
            assert report["empty"] is True and report["metrics"] is None
            assert report["video_id"] == video_id
            assert report["start_date"] == "2025-01-01" and report["end_date"] == "2025-01-31"
        table["rows"] = [[0, 0, 0, 0, 0, 0, 0]]
        report = client.call("get_analytics", **period, video_id=video_id)["structuredContent"]
        assert report["empty"] is False
        assert report["video_id"] == video_id
        assert report["metrics"] == dict.fromkeys(COLUMNS, 0)


@pytest.mark.parametrize(
    ("reason", "hint"),
    [
        ("insufficientPermissions", "Проверьте разрешения"),
        ("quotaExceeded", "Проверьте лимиты"),
        ("offline", "Проверьте соединение"),
        ("malformed", "Повторите запрос"),
    ],
)
def test_report_errors_suggest_safe_recovery_without_echoing_google(
    google: Google, reason: str, hint: str
) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        if reason == "offline":
            raise httpx.ReadError("network-canary")
        if reason == "malformed":
            row = ["secret-canary", 0, 0, 0, 0, 0, 0]
            return httpx.Response(200, json={"columnHeaders": HEADERS, "rows": [row]})
        error = {"message": "response-canary", "errors": [{"reason": reason}]}
        return httpx.Response(403, json={"error": error})

    assert google.connect().returncode == 0
    google.routes["/v2/reports"] = fail
    with mcp_client() as client:
        result = client.call(
            "get_analytics", channel="UCone", start_date="2025-01-01", end_date="2025-01-31"
        )
        assert result["isError"], result
        assert hint in result["content"][0]["text"]
    assert "canary" not in str(result) + client.stderr
