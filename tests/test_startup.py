import os
import sys
from pathlib import Path

import pytest

from tests.client import COMMAND, mcp_client


def test_mcp_starts_without_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    command = [COMMAND]
    if "MCP_WHEEL" in os.environ:
        wheel = Path(os.environ["MCP_WHEEL"]).resolve(strict=True)
        monkeypatch.delenv("VIRTUAL_ENV", raising=False)
        monkeypatch.delenv("PYTHONPATH", raising=False)
        monkeypatch.chdir(tmp_path)
        command = ["uvx", "--isolated", "--python", sys.executable, "--from", str(wheel), COMMAND]

    with mcp_client(command) as client:
        tools = client.request("tools/list")["tools"]
        channels = next(tool for tool in tools if tool["name"] == "list_channels")
        assert channels["inputSchema"]["type"] == "object"

        result = client.call("list_channels")
        assert not result["isError"]
        assert result["structuredContent"] == {"channels": []}

    assert "stdio" in client.stderr
