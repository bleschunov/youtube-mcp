import os
import sys
from pathlib import Path

import pytest

from tests.client import COMMAND, mcp_client


def test_mcp_starts_without_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    command = [COMMAND]
    if source := os.environ.get("MCP_FROM"):
        monkeypatch.delenv("VIRTUAL_ENV", raising=False)
        monkeypatch.delenv("PYTHONPATH", raising=False)
        monkeypatch.chdir(tmp_path)
        command = ["uvx", "--isolated", "--python", sys.executable, "--from", source, COMMAND]

    with mcp_client(command) as client:
        tools = client.request("tools/list")["tools"]
        assert {tool["name"] for tool in tools} == {
            "list_channels",
            "check_channel",
            "list_videos",
            "upload_video",
            "list_pending_uploads",
            "get_video_status",
            "update_video_metadata",
            "set_thumbnail",
            "list_playlists",
            "create_playlist",
            "add_video_to_playlist",
            "get_analytics",
        }
        for tool in tools:
            assert tool["inputSchema"]["type"] == "object"

        result = client.call("list_channels")
        assert not result["isError"]
        assert result["structuredContent"] == {"channels": []}

    assert "stdio" in client.stderr
