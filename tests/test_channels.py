from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

import pytest
from platformdirs import user_config_path

from tests.client import mcp_client
from tests.google import Google


@pytest.fixture
def config() -> Path:
    config = user_config_path("bleschunov-youtube-mcp", appauthor=False) / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    return config


def test_list_channels_distinguishes_same_title_after_restart(google: Google, config: Path) -> None:
    assert google.connect("UCone").returncode == 0
    assert google.connect("UCtwo", reuse=True).returncode == 0
    config.write_text('[aliases]\nUCone = "основной"\nUCtwo = "архив"\n', encoding="utf-8")
    google.requests.clear()
    with mcp_client() as client:
        channels = client.call("list_channels")["structuredContent"]["channels"]
        assert channels == [
            {"id": "UCone", "title": "Мой канал", "alias": "основной"},
            {"id": "UCtwo", "title": "Мой канал", "alias": "архив"},
        ]
    assert not google.requests


def test_alias_selects_only_its_channel_and_refresh_preserves_toml(
    google: Google, config: Path
) -> None:
    assert google.connect("UCone").returncode == 0
    google.expires_in = 1
    assert google.connect("UCtwo", reuse=True).returncode == 0
    google.expires_in = 3600
    settings = '# Комментарий\n[aliases]\nUCtwo = "архив"\n'.encode()
    config.write_bytes(settings)
    for choice, expected in [("архив", "UCtwo"), ("UCone", "UCone"), ("архив", "UCtwo")]:
        with mcp_client() as client:
            result = client.call("check_channel", channel=choice)
            assert not result["isError"], result
            assert result["structuredContent"] == {"id": expected, "title": "Мой канал"}
        assert google.requests[-1].headers["Authorization"].endswith("-" + expected)
    refreshes = [r for r in google.requests if b"grant_type=refresh_token" in r.content]
    assert len(refreshes) == 1 and b"refresh-canary-UCtwo" in refreshes[0].content
    assert config.read_bytes() == settings


def test_only_an_explicit_unambiguous_choice_reaches_google(google: Google, config: Path) -> None:
    assert google.connect("UCone").returncode == 0
    with mcp_client() as client:
        assert not client.call("check_channel", channel="UCone")["isError"]
        google.requests.clear()
        for arguments in ({}, {"channel": ""}, {"channel": "UCmissing"}, {"channel": "Мой канал"}):
            assert client.call("check_channel", **arguments)["isError"]

        assert not google.requests
        assert google.connect("UCtwo", reuse=True).returncode == 0
        google.requests.clear()
        for alias, settings in [
            ("shared", 'UCone = "shared"\nUCtwo = "shared"'),
            ("UCone", 'UCtwo = "UCone"'),
            ("old", 'UCone = "old"\nUCmissing = "old"'),
        ]:
            config.write_text("[aliases]\n" + settings, encoding="utf-8")
            result = client.call("check_channel", channel=alias)
            assert result["isError"]
            assert "псевдоним" in result["content"][0]["text"]
        assert not google.requests


def test_check_channel_rejects_a_different_id_under_the_same_title(google: Google) -> None:
    assert google.connect("UCone").returncode == 0
    google.identities["UCone"] = "UCother"
    with mcp_client() as client:
        result = client.call("check_channel", channel="UCone")
        assert result["isError"]
        assert "connect" in result["content"][0]["text"]
        assert "UCone" in result["content"][0]["text"]
        assert "canary" not in str(result)
    assert "canary" not in client.stderr


def test_concurrent_cli_connections_keep_all_channels_visible(google: Google) -> None:
    assert google.connect("UCinitial").returncode == 0
    expected = {"UCone", "UCtwo", "UCthree", "UCfour"}
    with mcp_client() as client, ThreadPoolExecutor(max_workers=4) as pool:
        connecting = [pool.submit(google.connect, channel, reuse=True) for channel in expected]
        seen = {"UCinitial"}
        while True:
            _, pending = wait(connecting, timeout=0.025)
            result = client.call("list_channels")
            assert not result["isError"], result
            visible = {item["id"] for item in result["structuredContent"]["channels"]}
            assert seen <= visible
            seen = visible
            if not pending:
                break
        for future in connecting:
            result_cli = future.result()
            assert result_cli.returncode == 0, result_cli.stderr
        assert visible == expected | {"UCinitial"}
    with mcp_client() as client:
        for channel in expected:
            result = client.call("check_channel", channel=channel)
            assert result["structuredContent"]["id"] == channel


def test_revocation_and_reconnecting_one_channel_leave_the_other_usable(
    google: Google, config: Path
) -> None:
    google.expires_in = 1
    assert google.connect("UCone").returncode == 0
    google.expires_in = 3600
    assert google.connect("UCtwo", reuse=True).returncode == 0
    google.revoked.add("UCone")
    config.write_text('[aliases]\nUCone = "основной"\n', encoding="utf-8")

    with mcp_client() as client:
        failure = client.call("check_channel", channel="основной")
        assert failure["isError"]
        message = failure["content"][0]["text"]
        assert "connect" in message and "UCone" in message
        other = client.call("check_channel", channel="UCtwo")
        assert other["structuredContent"]["id"] == "UCtwo"
    assert "canary" not in client.stderr + str(failure)

    google.revoked.clear()
    assert google.connect("UCone", reuse=True).returncode == 0
    with mcp_client() as client:
        restored = client.call("check_channel", channel="основной")
        assert restored["structuredContent"]["id"] == "UCone"
        assert client.call("check_channel", channel="UCtwo")["structuredContent"]["id"] == "UCtwo"


def test_invalid_settings_offer_safe_recovery_before_channel_selection(
    google: Google, config: Path
) -> None:
    assert google.connect("UCone").returncode == 0
    google.requests.clear()
    with mcp_client() as client:
        for invalid in [
            '[aliases]\nUCone = "canary',
            'aliases = "canary"',
            '[aliases]\nUCone = ["canary"]',
            '[aliases]\nUCone = " "',
        ]:
            config.write_text(invalid, encoding="utf-8")
            result = client.call("check_channel", channel="UCone")
            assert result["isError"]
            assert "config.toml" in result["content"][0]["text"]
            assert "canary" not in str(result)
    assert not google.requests
    assert "canary" not in client.stderr
