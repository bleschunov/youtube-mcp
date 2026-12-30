import argparse
import logging
import sys
from pathlib import Path

from youtube_mcp.errors import UserError


def main() -> None:
    # OAuth callbacks contain codes. Upload URLs and HTTP bodies may contain credentials.
    for name in (
        "google_auth_oauthlib",
        "oauthlib",
        "requests_oauthlib",
        "google.auth",
        "httpx",
        "httpcore",
        "urllib3",
        "keyring",
    ):
        logging.getLogger(name).setLevel(logging.CRITICAL + 1)
    parser = argparse.ArgumentParser(description="Без подкоманды запускает MCP по stdio.")
    connect = parser.add_subparsers(dest="command").add_parser(
        "connect", help="Подключить канал YouTube через браузер."
    )
    connect.add_argument("client", nargs="?", type=Path, help="JSON клиента Google OAuth Desktop")
    args = parser.parse_args()
    if args.command == "connect":
        from youtube_mcp.google import connect_channel

        try:
            channel = connect_channel(args.client)
        except UserError as error:
            parser.exit(1, f"{error}\n")
        print(f"Подключён канал {channel['title']} ({channel['id']})")
        return

    from youtube_mcp.server import mcp

    print("YouTube MCP: stdio", file=sys.stderr)
    mcp.run(transport="stdio")
