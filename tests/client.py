"""Minimal synchronous MCP client that also checks stdout and exit on EOF."""

import json
import subprocess
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from threading import Timer
from typing import IO, Any

COMMAND = "bleschunov-youtube-mcp"


class Client:
    def __init__(self, stdin: IO[str], stdout: IO[str]) -> None:
        self.stdin = stdin
        self.stdout = stdout
        self.stderr = ""
        self.request_id = 0

    def send(self, message: dict[str, Any]) -> None:
        print(json.dumps({"jsonrpc": "2.0", **message}), file=self.stdin, flush=True)

    def request(self, method: str, **params: object) -> dict[str, Any]:
        self.request_id += 1
        self.send({"method": method, "id": self.request_id, "params": params})
        response = json.loads(self.stdout.readline())
        assert response["jsonrpc"] == "2.0"
        assert response["id"] == self.request_id
        assert "error" not in response, response
        result = response["result"]
        assert isinstance(result, dict)
        return result

    def call(self, name: str, **arguments: object) -> dict[str, Any]:
        return self.request("tools/call", name=name, arguments=arguments)


@contextmanager
def mcp_client(
    command: Sequence[str] = (COMMAND,), *, kill_on_exit: bool = False
) -> Iterator[Client]:
    with subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    ) as process:
        assert process.stdin and process.stdout
        client = Client(process.stdin, process.stdout)
        timer = Timer(120, process.kill)
        timer.start()
        try:
            info = client.request(
                "initialize",
                protocolVersion="2025-06-18",
                clientInfo={"name": "test", "version": "1"},
                capabilities={},
            )
            assert "tools" in info["capabilities"]
            client.send({"method": "notifications/initialized"})
            yield client
        finally:
            try:
                if kill_on_exit:
                    process.kill()
                rest, client.stderr = process.communicate(timeout=10)
            finally:
                timer.cancel()
                if process.poll() is None:
                    process.kill()
            assert (process.returncode != 0) == kill_on_exit, client.stderr
            assert not rest
