import argparse
import sys

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("bleschunov-youtube-mcp", log_level="WARNING")


@mcp.tool()
def list_channels() -> dict[str, list[dict[str, str]]]:
    """Показать подключённые каналы YouTube."""
    return {"channels": []}


def main() -> None:
    parser = argparse.ArgumentParser(description="Без подкоманды запускает MCP по stdio.")
    parser.parse_args()
    print("YouTube MCP: stdio", file=sys.stderr)
    mcp.run(transport="stdio")
