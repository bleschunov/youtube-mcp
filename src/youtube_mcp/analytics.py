from datetime import date
from typing import Any

from youtube_mcp import google, videos
from youtube_mcp.errors import UserError

REPORTS_URL = "https://youtubeanalytics.googleapis.com/v2/reports"
METRICS = (
    "views",
    "estimatedMinutesWatched",
    "averageViewDuration",
    "likes",
    "comments",
    "subscribersGained",
    "subscribersLost",
)


def calendar_date(value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    except ValueError:
        pass
    raise UserError("Укажите календарную дату в формате ГГГГ-ММ-ДД.")


def report_metrics(report: dict[str, Any]) -> dict[str, int | float] | None:
    rows = report.get("rows", [])
    if rows == []:
        return None
    try:
        # Without dimensions YouTube returns a single aggregate row.
        (values,) = rows
        names = [column["name"] for column in report["columnHeaders"]]
        if len(names) != len(METRICS) or set(names) != set(METRICS):
            raise ValueError
        if not all(type(value) in (int, float) for value in values):
            raise ValueError
        return dict(zip(names, values, strict=True))
    except KeyError, ValueError, TypeError:
        raise UserError("Ошибочный формат отчёта YouTube. Повторите запрос позже.") from None


def get_analytics(
    channel: str, start_date: str, end_date: str, video_id: str | None = None
) -> dict[str, object]:
    """Получить показатели канала или одного его видео (video_id).

    Период с start_date по end_date включительно, даты в формате ГГГГ-ММ-ДД.
    """
    if calendar_date(start_date) > calendar_date(end_date):
        raise UserError("Укажите начальную дату не позднее конечной.")

    with google.verified_channel(channel) as (http, info):
        params = {
            "ids": "channel==" + info["id"],
            "startDate": start_date,
            "endDate": end_date,
            "metrics": ",".join(METRICS),
        }
        if video_id is not None:
            videos.owned_video(http, info["id"], video_id)
            params["filters"] = "video==" + video_id
        report = google.api(http, "GET", REPORTS_URL, params=params)

    metrics = report_metrics(report)
    return {
        "channel_id": info["id"],
        "start_date": start_date,
        "end_date": end_date,
        "video_id": video_id,
        "empty": metrics is None,
        "metrics": metrics,
        "units": {"estimatedMinutesWatched": "minutes", "averageViewDuration": "seconds"},
    }
