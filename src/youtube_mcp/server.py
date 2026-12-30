from mcp.server.fastmcp import FastMCP

from youtube_mcp import google, state

mcp = FastMCP("bleschunov-youtube-mcp", log_level="WARNING")


@mcp.tool()
def list_channels() -> dict[str, list[dict[str, str]]]:
    """Показать подключённые каналы YouTube."""
    return {"channels": [{"id": key, "title": title} for key, title in state.channels().items()]}


@mcp.tool()
def check_channel(channel: str) -> dict[str, str]:
    """Проверить доступ к каналу по его YouTube ID."""
    with google.authorized(channel) as http:
        info = google.mine(http)
    return {"id": info["id"], "title": info["title"]}
