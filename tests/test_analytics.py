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


def test_no_rows_is_an_empty_report_but_zeroes_are_data(google: Google) -> None:
    assert google.connect().returncode == 0
    table: dict[str, object] = {"columnHeaders": HEADERS}
    google.routes["/v2/reports"] = lambda request: httpx.Response(200, json=table)
    with mcp_client() as client:
        period = {"channel": "UCone", "start_date": "2025-01-01", "end_date": "2025-01-31"}
        for include_rows in (False, True):
            if include_rows:
                table["rows"] = []
            result = client.call("get_analytics", **period)
            assert not result["isError"], result
            report = result["structuredContent"]
            assert report["empty"] is True and report["metrics"] is None
            assert report["start_date"] == "2025-01-01" and report["end_date"] == "2025-01-31"
        table["rows"] = [[0, 0, 0, 0, 0, 0, 0]]
        report = client.call("get_analytics", **period)["structuredContent"]
        assert report["empty"] is False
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
