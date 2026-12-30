import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import httpx
from google.auth.exceptions import TransportError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow  # type: ignore[import-untyped]

from youtube_mcp import state
from youtube_mcp.errors import UserError

DATA_API = "https://youtube.googleapis.com/youtube/v3/"
THUMBNAILS = "https://youtube.googleapis.com/upload/youtube/v3/thumbnails/set"
TOKEN_URL = "https://oauth2.googleapis.com/token"
RESOURCE_ID = re.compile(r"[A-Za-z0-9_-]+")
VIDEO_NOT_FOUND = "Видео не найдено. Проверьте ID видео и доступ к нему на канале."
SCOPES = [
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]


def check_video_id(video_id: str) -> None:
    if not RESOURCE_ID.fullmatch(video_id):
        raise UserError("Укажите один ID видео без ссылки.")


def check_response(response: httpx.Response) -> None:
    """Translate API failures without echoing URLs, headers, or response bodies."""
    if response.is_success:
        return
    try:
        reason = response.json()["error"]["errors"][0]["reason"]
    except ValueError, KeyError, TypeError, IndexError:
        reason = None
    if response.status_code == 401:
        raise UserError("Авторизация недействительна. Повторите connect для канала.")
    if reason == "uploadLimitExceeded":
        raise UserError("Исчерпан дневной лимит загрузок канала. Повторите попытку позже.")
    if reason == "uploadRateLimitExceeded":
        raise UserError("Слишком много загрузок обложек. Повторите попытку позже.")
    if reason == "invalidImage":
        raise UserError("Проверьте JPEG или PNG. Для видео категории Movies лимит — 2 МиБ.")
    if response.status_code == 429 or reason in (
        "quotaExceeded",
        "dailyLimitExceeded",
        "rateLimitExceeded",
        "userRateLimitExceeded",
    ):
        raise UserError("Исчерпана квота YouTube. Проверьте лимиты проекта в Google Cloud.")
    if response.status_code == 403:
        if response.url.path == httpx.URL(THUMBNAILS).path and reason == "forbidden":
            raise UserError(
                "YouTube запретил замену обложки. Проверьте доступ к своим обложкам "
                "на канале и наличие A/B-теста видео в YouTube Studio."
            )
        raise UserError("Недостаточно прав. Проверьте разрешения канала и включённые API.")
    if reason == "videoNotFound":
        raise UserError(VIDEO_NOT_FOUND)
    raise UserError("Ошибка YouTube. Проверьте параметры и результат операции.")


def api(http: httpx.Client, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
    try:
        response = http.request(method, path, **kwargs)
    except httpx.HTTPError:
        raise UserError("Ошибка сети. Проверьте соединение и результат операции.") from None
    check_response(response)
    try:
        result = response.json()
        if isinstance(result, dict):
            return result
    except ValueError:
        pass
    raise UserError("Некорректный ответ YouTube. Проверьте результат операции.")


def mine(http: httpx.Client) -> dict[str, str]:
    result = api(
        http, "GET", "channels", params={"mine": "true", "part": "id,snippet,contentDetails"}
    )
    items = result.get("items", [])
    if (
        len(items) != 1
        or result.get("nextPageToken")
        or result.get("pageInfo", {}).get("totalResults", 1) != 1
        or not items[0].get("id")
    ):
        raise UserError("Повторите connect и выберите ровно один канал YouTube.")
    item = items[0]
    return {
        "id": item["id"],
        "title": item["snippet"]["title"],
        "uploads": item.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads", ""),
    }


def desktop_client(path: Path | None) -> dict[str, str]:
    try:
        if path:
            raw = json.loads(path.read_text(encoding="utf-8"))["installed"]
        else:
            raw = json.loads(state.get_secret("desktop") or "{}")
        if not all(isinstance(raw[k], str) and raw[k] for k in ("client_id", "client_secret")):
            raise ValueError
        return {
            "client_id": raw["client_id"],
            "client_secret": raw["client_secret"],
            "auth_uri": "https://accounts.google.com/o/oauth2/v2/auth",
            "token_uri": TOKEN_URL,
        }
    except OSError, ValueError, TypeError, KeyError:
        raise UserError("Укажите JSON клиента Google OAuth Desktop после connect.") from None


def connect_channel(path: Path | None) -> dict[str, str]:
    client = desktop_client(path)
    try:
        flow = InstalledAppFlow.from_client_config(
            {"installed": client}, scopes=SCOPES, autogenerate_code_verifier=True
        )
        credentials = flow.run_local_server(
            host="127.0.0.1",
            port=0,
            timeout_seconds=180,
            prompt="consent select_account",
            authorization_prompt_message=None,
            success_message="Ответ Google получен. Вернитесь в терминал.",
        )
    except Exception:
        raise UserError(
            "Авторизация не завершена. Проверьте браузер, повторите connect "
            "и предоставьте все запрошенные разрешения."
        ) from None
    if not credentials.refresh_token or not set(SCOPES).issubset(credentials.granted_scopes or ()):
        raise UserError("Повторите connect и предоставьте все запрошенные разрешения.")
    headers = {"Authorization": f"Bearer {credentials.token}"}
    with httpx.Client(base_url=DATA_API, headers=headers) as http:
        channel = mine(http)
    if path:
        state.set_secret("desktop", json.dumps(client))
    state.save_channel(channel["id"], channel["title"], credentials.to_json())
    return channel


def channel_credentials(channel_id: str) -> Credentials:
    name = f"channel:{channel_id}"
    with state.channels_lock():
        value = state.get_secret(name)
        if not value:
            raise UserError(f"Подключите канал {channel_id} через connect.")
        try:
            credentials = Credentials.from_authorized_user_info(json.loads(value))  # type: ignore[no-untyped-call]
            if not credentials.valid:
                credentials.refresh(Request())
                state.set_secret(name, credentials.to_json())
        except TransportError:
            raise UserError("Ошибка сети. Проверьте соединение с Google.") from None
        except UserError:
            raise
        except Exception:
            raise UserError(
                f"Доступ отозван или истёк. Повторите connect для канала {channel_id}."
            ) from None
    return cast(Credentials, credentials)


class ChannelClient(httpx.Client):
    def __init__(self, channel_id: str) -> None:
        super().__init__(base_url=DATA_API)
        self.channel_id = channel_id

    def verify(self) -> dict[str, str]:
        self.credentials = channel_credentials(self.channel_id)
        self.headers["Authorization"] = f"Bearer {self.credentials.token}"
        info = mine(self)
        if info["id"] != self.channel_id:
            raise UserError(
                f"Google вернул другой канал. Повторите connect и выберите канал {self.channel_id}."
            )
        return info

    def refresh_if_needed(self) -> None:
        # Another process may have renewed or replaced the credentials during this upload.
        if not self.credentials.valid:
            self.verify()


@contextmanager
def verified_channel(channel: str) -> Iterator[tuple[ChannelClient, dict[str, str]]]:
    """Verify the selected ID with the same credentials used for this operation."""
    channel_id = state.resolve_channel(channel)
    with ChannelClient(channel_id) as http:
        yield http, http.verify()
