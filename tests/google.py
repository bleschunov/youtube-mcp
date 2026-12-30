"""Simulated Google and native keyring shared by CLI and MCP subprocesses."""

import json
import os
import subprocess
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qsl, urlencode

import httpx

from tests.client import COMMAND


class Google:
    def __init__(self, home: Path) -> None:
        self.home = home
        self.requests: list[httpx.Request] = []
        self.secrets: dict[str, bytes] = {}
        self.scope = ""
        self.locked = False
        self.vault_write_delay = 0.0
        self.expires_in = 3600
        self.revoked: set[str] = set()
        self.identities: dict[str, str] = {}
        self.routes: dict[str, Callable[[httpx.Request], httpx.Response]] = {}

    def connect(
        self, channel: str = "UCone", *, reuse: bool = False
    ) -> subprocess.CompletedProcess[str]:
        desktop = self.home / f"{channel}.json"
        config = {
            "client_id": "test.apps.googleusercontent.com",
            "client_secret": "client-canary",
            "auth_uri": "https://wrong.example/authorize",
            "token_uri": "https://wrong.example/token",
        }
        desktop.write_text(json.dumps({"installed": config}))
        try:
            return subprocess.run(
                [COMMAND, "connect"] if reuse else [COMMAND, "connect", str(desktop)],
                text=True,
                capture_output=True,
                timeout=15,
                env={**os.environ, "TEST_CHANNEL": channel},
            )
        finally:
            desktop.unlink()

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if url.host == "keyring.test":
            if self.locked:
                return httpx.Response(403)
            if request.method == "PUT":
                # Windows moves the previous entry aside before replacing a shared target.
                updated = {**self.secrets, str(url): request.content}
                if self.vault_write_delay:
                    time.sleep(self.vault_write_delay)
                self.secrets = updated
            if request.method == "DELETE" and self.secrets.pop(str(url), None) is None:
                return httpx.Response(404)
            return httpx.Response(200, content=self.secrets.get(str(url)))
        self.requests.append(request)
        if url.path in self.routes:
            return self.routes[url.path](request)
        if url.host == "accounts.google.com":
            self.scope = url.params["scope"]
            callback = (
                url.params["redirect_uri"]
                + "?"
                + urlencode(
                    {
                        "state": url.params["state"],
                        "code": "code-canary-" + request.headers["Channel"],
                    }
                )
            )
            return httpx.Response(302, headers={"location": callback})
        if url.host == "oauth2.googleapis.com":
            form = dict(parse_qsl(request.content.decode()))
            if form["grant_type"] == "refresh_token":
                channel = form["refresh_token"].removeprefix("refresh-canary-")
                if channel in self.revoked:
                    return httpx.Response(
                        400, json={"error": "invalid_grant", "error_description": "revoked-canary"}
                    )
                return httpx.Response(
                    200,
                    json={
                        "access_token": "new-canary-" + channel,
                        "expires_in": self.expires_in,
                        "token_type": "Bearer",
                    },
                )
            channel = form["code"].removeprefix("code-canary-")
            return httpx.Response(
                200,
                json={
                    "access_token": "access-canary-" + channel,
                    "refresh_token": "refresh-canary-" + channel,
                    "expires_in": self.expires_in,
                    "token_type": "Bearer",
                    "scope": self.scope,
                },
            )
        if url.path == "/youtube/v3/videoCategories":
            category = {"id": "22", "snippet": {"assignable": True}}
            return httpx.Response(
                200, json={"items": [category] if url.params["id"] == "22" else []}
            )
        if url.path == "/youtube/v3/channels":
            channel = self.channel_id(request)
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": channel,
                            "snippet": {"title": "Мой канал"},
                            "contentDetails": {"relatedPlaylists": {"uploads": "UU" + channel[2:]}},
                        }
                    ]
                },
            )
        return httpx.Response(404)

    def channel_id(self, request: httpx.Request) -> str:
        channel = request.headers["Authorization"].split("-canary-")[-1]
        return self.identities.get(channel, channel)


def serve(google: Google) -> HTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            request = httpx.Request(
                self.command, self.path, headers=dict(self.headers), content=body
            )
            try:
                response = google.handle(request)
            except httpx.RequestError:
                self.close_connection = True
                return
            self.send_response_only(response.status_code)
            for name, value in response.headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(response.content)

        do_POST = do_PUT = do_DELETE = do_GET

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    return server
