"""Only loaded in test subprocesses. Route external I/O to the fixture in pytest."""

import os
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection
from threading import Thread
from unittest.mock import Mock, patch
from urllib.parse import urlencode, urlsplit

import httpx
import keyring
import requests
from keyring.backend import KeyringBackend


def relay(request: httpx.Request) -> httpx.Response:
    conn = HTTPConnection("127.0.0.1", int(os.environ["TEST_GOOGLE_PORT"]), timeout=10)
    try:
        conn.request(request.method, str(request.url), request.read(), dict(request.headers))
        response = conn.getresponse()
        if elapsed := response.getheader("X-Test-Elapsed-Hours"):
            # Move only the Google SDK clock so an upload can span several token lifetimes.
            now = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=int(elapsed))
            patch("google.auth._helpers.utcnow", return_value=now).start()
        return httpx.Response(
            response.status, headers=response.getheaders(), content=response.read()
        )
    except OSError as error:
        raise httpx.ReadError(f"network-canary {request.url}") from error
    finally:
        conn.close()


def browser(url: str, **options: object) -> bool:
    response = relay(httpx.Request("GET", url, headers={"Channel": os.environ["TEST_CHANNEL"]}))
    target = urlsplit(response.headers["location"])
    assert target.hostname == "127.0.0.1"

    def callback() -> None:
        conn = HTTPConnection("127.0.0.1", target.port, timeout=5)
        try:
            conn.request("GET", target.path + "?" + target.query)
            conn.getresponse().read()
        finally:
            conn.close()

    Thread(target=callback).start()
    return True


def exchange(request: requests.PreparedRequest, **kwargs: object) -> requests.Response:
    body = request.body
    assert isinstance(body, str | bytes)
    try:
        response = relay(httpx.Request("POST", str(request.url), content=body))
    except httpx.RequestError as error:
        raise requests.ConnectionError("token-canary") from error
    result = requests.Response()
    result.status_code = response.status_code
    result._content = response.content
    result.url = str(request.url)
    result.request = request
    return result


def password(method: str, service: str, name: str, value: str | None = None) -> str | None:
    url = "https://keyring.test/?" + urlencode({"service": service, "name": name})
    response = relay(httpx.Request(method, url, content=value))
    if response.status_code == 403:
        raise keyring.errors.KeyringLocked("keyring-canary")
    if response.status_code == 404:
        raise keyring.errors.PasswordDeleteError("missing-canary")
    return response.text or None


patch("webbrowser.get", return_value=Mock(open=browser)).start()
patch("requests.adapters.HTTPAdapter.send", side_effect=exchange).start()
patch("httpx.HTTPTransport.handle_request", side_effect=relay).start()


class TestKeyring(KeyringBackend):
    # Stand in for a native OS backend on every CI platform.
    __module__ = "keyring.backends.SecretService"

    def get_password(self, service: str, username: str) -> str | None:
        return password("GET", service, username)

    def set_password(self, service: str, username: str, password_value: str) -> None:
        password("PUT", service, username, password_value)

    def delete_password(self, service: str, username: str) -> None:
        password("DELETE", service, username)


keyring.set_keyring(TestKeyring())  # type: ignore[no-untyped-call]
