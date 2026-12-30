import subprocess


def test_help_explains_default_transport() -> None:
    help_text = subprocess.run(
        ["bleschunov-youtube-mcp", "--help"], capture_output=True, text=True, timeout=15, check=True
    ).stdout
    assert "stdio" in help_text
