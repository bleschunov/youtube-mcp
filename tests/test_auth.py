import json
from base64 import urlsafe_b64encode
from hashlib import sha256
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest

from tests.client import mcp_client
from tests.google import Google


def test_desktop_connect_verifies_channel_and_lists_it_after_restart(
    google: Google, tmp_path: Path
) -> None:
    connected = google.connect()
    assert connected.returncode == 0, connected.stderr
    assert "UCone" in connected.stdout and "Мой канал" in connected.stdout

    browser, exchange, channel = google.requests
    assert str(browser.url).startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    params = browser.url.params
    assert params["access_type"] == "offline"
    assert "consent" in params["prompt"]
    assert params["state"]
    assert set(params["scope"].split()) == {
        "https://www.googleapis.com/auth/youtube.force-ssl",
        "https://www.googleapis.com/auth/youtube.readonly",
        "https://www.googleapis.com/auth/yt-analytics.readonly",
    }
    redirect = urlsplit(params["redirect_uri"])
    assert redirect.hostname == "127.0.0.1" and redirect.port
    assert str(exchange.url) == "https://oauth2.googleapis.com/token"
    form = dict(parse_qsl(exchange.content.decode()))
    assert form["code"] == "code-canary-UCone"
    assert form["redirect_uri"] == params["redirect_uri"]
    assert params["code_challenge_method"] == "S256"
    digest = sha256(form["code_verifier"].encode()).digest()
    assert params["code_challenge"] == urlsafe_b64encode(digest).decode().rstrip("=")
    assert channel.url.path == "/youtube/v3/channels"
    assert channel.url.params["mine"] == "true"
    assert channel.headers["Authorization"] == "Bearer access-canary-UCone"

    with mcp_client() as client:
        result = client.call("list_channels")
        assert result["structuredContent"]["channels"] == [{"id": "UCone", "title": "Мой канал"}]
    assert "canary" not in connected.stdout + connected.stderr + client.stderr + json.dumps(result)
    assert all(b"canary" not in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())


@pytest.mark.parametrize("count", [0, 2])
def test_ambiguous_grant_never_changes_connections(google: Google, count: int) -> None:
    assert google.connect().returncode == 0
    items = [{"id": f"UC{i}", "snippet": {"title": "Other"}} for i in range(count)]
    google.routes["/youtube/v3/channels"] = lambda request: httpx.Response(
        200, json={"items": items}
    )
    result = google.connect("UCtwo")
    assert result.returncode != 0
    assert "один канал" in result.stderr
    assert "canary" not in result.stdout + result.stderr
    with mcp_client() as client:
        channels = client.call("list_channels")["structuredContent"]["channels"]
        assert [channel["id"] for channel in channels] == ["UCone"]


def test_locked_keyring_keeps_secrets_off_disk(google: Google, tmp_path: Path) -> None:
    google.locked = True
    result = google.connect()
    assert result.returncode != 0
    assert "keyring" in result.stderr and "разблокируйте" in result.stderr
    assert "canary" not in result.stdout + result.stderr
    assert all(b"canary" not in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
    with mcp_client() as client:
        assert client.call("list_channels")["structuredContent"] == {"channels": []}


def test_check_channel_automatically_refreshes_and_reuses_tokens(google: Google) -> None:
    google.expires_in = 1
    assert google.connect().returncode == 0
    google.expires_in = 3600
    for _ in range(2):
        with mcp_client() as client:
            result = client.call("check_channel", channel="UCone")
            assert not result["isError"], result
            assert result["structuredContent"]["id"] == "UCone"
        assert google.requests[-1].headers["Authorization"] == "Bearer new-canary-UCone"
        assert "canary" not in client.stderr + json.dumps(result)
    refreshes = [r for r in google.requests if b"grant_type=refresh_token" in r.content]
    assert len(refreshes) == 1
    assert b"refresh_token=refresh-canary-UCone" in refreshes[0].content


def test_revocation_prompts_reconnection_using_saved_desktop_client(google: Google) -> None:
    google.expires_in = 1
    assert google.connect().returncode == 0
    google.revoked.add("UCone")
    with mcp_client() as client:
        result = client.call("check_channel", channel="UCone")
        assert result["isError"]
        assert "connect" in result["content"][0]["text"]
    assert "canary" not in client.stderr + json.dumps(result)

    google.expires_in = 3600
    google.revoked.clear()
    reconnected = google.connect(reuse=True)
    assert reconnected.returncode == 0, reconnected.stderr
    with mcp_client() as client:
        result = client.call("check_channel", channel="UCone")
        assert not result["isError"], result
        assert result["structuredContent"]["id"] == "UCone"


@pytest.mark.parametrize("problem", ["sparse_grant", "no_refresh", "wrong_state"])
def test_incomplete_authorization_stops_before_data_api(google: Google, problem: str) -> None:
    if problem == "wrong_state":

        def bad_state(request: httpx.Request) -> httpx.Response:
            callback = request.url.params["redirect_uri"] + "?state=wrong&code=code-canary-bad"
            return httpx.Response(302, headers={"location": callback})

        google.routes["/o/oauth2/v2/auth"] = bad_state
    else:

        def incomplete(request: httpx.Request) -> httpx.Response:
            token = {
                "access_token": "access-canary-bad",
                "expires_in": 3600,
                "token_type": "Bearer",
                "scope": google.scope,
            }
            if problem == "sparse_grant":
                token["scope"] = "https://www.googleapis.com/auth/youtube.readonly"
                token["refresh_token"] = "refresh-canary-bad"
            return httpx.Response(200, json=token)

        google.routes["/token"] = incomplete

    result = google.connect()
    assert result.returncode != 0
    assert "connect" in result.stderr
    assert "Traceback" not in result.stderr
    assert "canary" not in result.stderr + result.stdout
    assert not any(r.url.path.startswith("/youtube") for r in google.requests)


def test_connect_requires_desktop_json_on_first_use(google: Google, tmp_path: Path) -> None:
    import subprocess

    from tests.client import COMMAND

    web = tmp_path / "web.json"
    web.write_text('{"web":{"client_secret":"client-canary"}}')
    for args in [[], [str(web)]]:
        result = subprocess.run(
            [COMMAND, "connect", *args], text=True, capture_output=True, timeout=10
        )
        assert result.returncode != 0 and "Desktop" in result.stderr
        assert "canary" not in result.stderr + result.stdout
        assert "Traceback" not in result.stderr
    assert not google.requests


@pytest.mark.parametrize(
    ("status", "reason", "hint"),
    [
        (401, "authError", "connect"),
        (403, "insufficientPermissions", "прав"),
        (403, "quotaExceeded", "квот"),
        (500, "backendError", "YouTube"),
        (None, "offline", "сети"),
    ],
)
def test_channel_api_failures_offer_safe_recovery(
    google: Google, status: int | None, reason: str, hint: str
) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        if status is None:
            raise httpx.ReadTimeout("network-canary")
        error = {"message": "response-canary", "errors": [{"reason": reason}]}
        return httpx.Response(status, json={"error": error})

    assert google.connect().returncode == 0
    google.routes["/youtube/v3/channels"] = fail
    with mcp_client() as client:
        result = client.call("check_channel", channel="UCone")
        assert result["isError"]
        assert hint in result["content"][0]["text"]
    assert "canary" not in client.stderr + json.dumps(result)


def test_network_failure_during_refresh_does_not_require_consent_again(google: Google) -> None:
    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("network-canary")

    google.expires_in = 1
    assert google.connect().returncode == 0
    google.routes["/token"] = offline
    with mcp_client() as client:
        result = client.call("check_channel", channel="UCone")
        assert result["isError"]
        assert "сети" in result["content"][0]["text"]
        del google.routes["/token"]
        assert not client.call("check_channel", channel="UCone")["isError"]
    assert "canary" not in client.stderr + json.dumps(result)
