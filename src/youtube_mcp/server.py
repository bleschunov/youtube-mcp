from collections.abc import Sequence
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ContentBlock, Tool

from youtube_mcp import (
    analytics,
    google,
    playlists,
    state,
    thumbnails,
    upload,
    upload_state,
    videos,
)
from youtube_mcp.errors import UserError


class YouTubeMCP(FastMCP[None]):
    """Reject unknown arguments before FastMCP can silently drop e.g. operationId."""

    async def list_tools(self) -> list[Tool]:
        tools = await super().list_tools()
        for tool in tools:
            tool.inputSchema["additionalProperties"] = False
        return tools

    async def call_tool(
        self, name: str, arguments: dict[str, Any]
    ) -> Sequence[ContentBlock] | dict[str, Any]:
        for tool in await self.list_tools():
            if tool.name == name:
                fields = tool.inputSchema["properties"]
                if arguments.keys() - fields.keys():
                    raise UserError(
                        f"Неизвестный параметр. Проверьте имена параметров {name} по схеме."
                    )
                break
        return await super().call_tool(name, arguments)


def list_channels() -> dict[str, list[dict[str, str]]]:
    """Показать ID, названия и локальные псевдонимы подключённых каналов YouTube."""
    aliases = state.aliases()
    channels = []
    for channel_id, title in state.channels().items():
        item = {"id": channel_id, "title": title}
        if channel_id in aliases:
            item["alias"] = aliases[channel_id]
        channels.append(item)
    return {"channels": channels}


def check_channel(channel: str) -> dict[str, str]:
    """Проверить доступ через Google по YouTube ID или локальному псевдониму канала."""
    with google.verified_channel(channel) as (_, info):
        return {"id": info["id"], "title": info["title"]}


mcp = YouTubeMCP("bleschunov-youtube-mcp", log_level="WARNING")
mcp.add_tool(list_channels)
mcp.add_tool(check_channel)
mcp.add_tool(videos.list_videos)
mcp.add_tool(upload.upload_video)
mcp.add_tool(upload_state.list_pending_uploads)
mcp.add_tool(videos.get_video_status)
mcp.add_tool(videos.update_video_metadata)
mcp.add_tool(thumbnails.set_thumbnail)
mcp.add_tool(playlists.list_playlists)
mcp.add_tool(playlists.create_playlist)
mcp.add_tool(playlists.add_video_to_playlist)
mcp.add_tool(analytics.get_analytics)
