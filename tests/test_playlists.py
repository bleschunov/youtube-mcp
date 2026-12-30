import json

import httpx

from tests.client import mcp_client
from tests.google import Google

PLAYLISTS = "/youtube/v3/playlists"
ITEMS = "/youtube/v3/playlistItems"


def test_create_and_fill_the_first_playlist_on_a_channel(google: Google) -> None:
    assert google.connect().returncode == 0
    google.routes[PLAYLISTS] = lambda _: httpx.Response(200, json={"items": []})
    with mcp_client() as client:
        page = client.call("list_playlists", channel="UCone")
        assert not page["isError"], page
        assert page["structuredContent"] == {
            "channel_id": "UCone",
            "playlists": [],
            "next_page_token": None,
        }
        request = google.requests[-1]
        assert request.method == "GET"
        assert request.url.params["mine"] == "true"
        assert request.url.params["part"] == "snippet"
        assert "pageToken" not in request.url.params

        playlist = {
            "id": "PLone",
            "snippet": {"channelId": "UCone", "title": "Море", "description": "Мои поездки"},
            "status": {"privacyStatus": "unlisted"},
        }
        google.routes[PLAYLISTS] = lambda _: httpx.Response(200, json=playlist)
        created = client.call(
            "create_playlist",
            channel="UCone",
            title="Море",
            description="Мои поездки",
            visibility="unlisted",
        )
        assert not created["isError"], created
        assert created["structuredContent"] == {"channel_id": "UCone", "playlist_id": "PLone"}
        request = google.requests[-1]
        assert request.method == "POST" and request.url.path == PLAYLISTS
        assert set(request.url.params["part"].split(",")) == {"snippet", "status"}
        assert json.loads(request.content) == {
            "snippet": {"title": "Море", "description": "Мои поездки"},
            "status": {"privacyStatus": "unlisted"},
        }

        google.routes[PLAYLISTS] = lambda _: httpx.Response(200, json={"items": [playlist]})
        google.routes[ITEMS] = lambda _: httpx.Response(200, json={"id": "entry123"})
        added = client.call(
            "add_video_to_playlist",
            channel="UCone",
            playlist_id=created["structuredContent"]["playlist_id"],
            video_id="abcdefghijk",
        )
        assert not added["isError"], added
        assert added["structuredContent"] == {
            "channel_id": "UCone",
            "playlist_id": "PLone",
            "video_id": "abcdefghijk",
            "playlist_item_id": "entry123",
        }
        owner, insert = google.requests[-2:]
        assert owner.method == "GET" and owner.url.path == PLAYLISTS
        assert owner.url.params["id"] == "PLone"
        assert owner.url.params["part"] == "snippet"
        assert insert.method == "POST" and insert.url.path == ITEMS
        assert insert.url.params["part"] == "snippet"
        assert json.loads(insert.content) == {
            "snippet": {
                "playlistId": "PLone",
                "resourceId": {"kind": "youtube#video", "videoId": "abcdefghijk"},
            }
        }


def test_list_follows_the_next_page_token_even_with_duplicate_titles(google: Google) -> None:
    assert google.connect().returncode == 0
    first_page = {
        "items": [{"id": "PLone", "snippet": {"title": "Море", "channelId": "UCone"}}],
        "nextPageToken": "page+/=",
    }
    last_page = {"items": [{"id": "PLtwo", "snippet": {"title": "Море", "channelId": "UCone"}}]}
    google.routes[PLAYLISTS] = lambda req: httpx.Response(
        200, json=last_page if req.url.params.get("pageToken") == "page+/=" else first_page
    )
    with mcp_client() as client:
        first = client.call("list_playlists", channel="UCone")["structuredContent"]
        assert first["playlists"] == [{"id": "PLone", "title": "Море"}]
        assert first["next_page_token"] == "page+/="
        last = client.call("list_playlists", channel="UCone", page_token=first["next_page_token"])[
            "structuredContent"
        ]
        assert last["playlists"] == [{"id": "PLtwo", "title": "Море"}]
        assert last["next_page_token"] is None


def test_only_the_requested_playlist_owned_by_the_channel_can_be_changed(google: Google) -> None:
    assert google.connect().returncode == 0
    foreign = {"id": "PLone", "snippet": {"channelId": "UCother"}}
    other = {"id": "PLother", "snippet": {"channelId": "UCone"}}
    page: dict[str, object] = {}
    google.routes[PLAYLISTS] = lambda _: httpx.Response(200, json=page)
    with mcp_client() as client:
        for items in ([foreign], [other], [], [other, foreign]):
            page["items"] = items
            result = client.call(
                "add_video_to_playlist",
                channel="UCone",
                playlist_id="PLone",
                video_id="abcdefghijk",
            )
            assert result["isError"], result
            assert "Проверьте ID" in result["content"][0]["text"]
    assert not any(request.url.path == ITEMS for request in google.requests)


def test_playlist_writes_require_an_explicit_verified_channel_each_time(google: Google) -> None:
    assert google.connect().returncode == 0
    playlist = {"id": "PLone", "snippet": {"channelId": "UCone"}}
    google.routes[PLAYLISTS] = lambda _: httpx.Response(200, json={"items": [playlist]})
    with mcp_client() as client:
        assert not client.call("check_channel", channel="UCone")["isError"]
        google.requests.clear()
        for tool, args in [
            ("create_playlist", {"title": "Море"}),
            ("add_video_to_playlist", {"playlist_id": "PLone", "video_id": "abcdefghijk"}),
        ]:
            missing = client.call(tool, **args)
            assert missing["isError"] and "channel" in missing["content"][0]["text"]

            google.identities["UCone"] = "UCother"
            mismatch = client.call(tool, channel="UCone", **args)
            assert mismatch["isError"] and "connect" in mismatch["content"][0]["text"]
    assert all(request.method == "GET" for request in google.requests)


def test_new_playlist_defaults_to_private_and_validates_title_and_visibility(
    google: Google,
) -> None:
    assert google.connect().returncode == 0
    google.routes[PLAYLISTS] = lambda _: httpx.Response(200, json={"id": "PLone"})
    with mcp_client() as client:
        for title in ("", "  ", "а" * 151):
            result = client.call("create_playlist", channel="UCone", title=title)
            assert result["isError"] and "название" in result["content"][0]["text"]
        invalid = client.call("create_playlist", channel="UCone", title="Море", visibility="open")
        assert invalid["isError"]
        result = client.call("create_playlist", channel="UCone", title="Море")
        assert not result["isError"], result
    (created,) = [r for r in google.requests if r.method == "POST" and r.url.path == PLAYLISTS]
    assert json.loads(created.content)["status"] == {"privacyStatus": "private"}


def test_add_requires_one_playlist_id_and_one_video_id(google: Google) -> None:
    assert google.connect().returncode == 0
    with mcp_client() as client:
        for playlist, video in [
            ("", "abcdefghijk"),
            ("PLone,PLother", "abcdefghijk"),
            ("PLone", " "),
            ("PLone", "abcdefghijk,other"),
        ]:
            result = client.call(
                "add_video_to_playlist", channel="UCone", playlist_id=playlist, video_id=video
            )
            assert result["isError"] and "ID" in result["content"][0]["text"]
    assert not any(request.url.path in {PLAYLISTS, ITEMS} for request in google.requests)


def test_lost_response_does_not_repeat_the_playlist_item_insert(google: Google) -> None:
    def lose_response(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadError("network-canary")

    assert google.connect().returncode == 0
    playlist = {"id": "PLone", "snippet": {"channelId": "UCone"}}
    google.routes[PLAYLISTS] = lambda _: httpx.Response(200, json={"items": [playlist]})
    google.routes[ITEMS] = lose_response
    with mcp_client() as client:
        result = client.call(
            "add_video_to_playlist", channel="UCone", playlist_id="PLone", video_id="abcdefghijk"
        )
        assert result["isError"] and "результат" in result["content"][0]["text"]
    assert "canary" not in str(result) + client.stderr
    assert [r.method for r in google.requests if r.url.path == ITEMS] == ["POST"]


def test_missing_insert_id_requires_checking_youtube_before_repeating(google: Google) -> None:
    assert google.connect().returncode == 0
    google.routes[PLAYLISTS] = lambda _: httpx.Response(200, json={})
    with mcp_client() as client:
        created = client.call("create_playlist", channel="UCone", title="Море")
        assert created["isError"] and "Проверьте" in created["content"][0]["text"]

        playlist = {"id": "PLone", "snippet": {"channelId": "UCone"}}
        google.routes[PLAYLISTS] = lambda _: httpx.Response(200, json={"items": [playlist]})
        google.routes[ITEMS] = lambda _: httpx.Response(200, json={"id": ""})
        result = client.call(
            "add_video_to_playlist", channel="UCone", playlist_id="PLone", video_id="abcdefghijk"
        )
        assert result["isError"] and "Проверьте" in result["content"][0]["text"]
    assert [
        r.url.path
        for r in google.requests
        if r.method == "POST" and r.url.path in {PLAYLISTS, ITEMS}
    ] == [PLAYLISTS, ITEMS]
