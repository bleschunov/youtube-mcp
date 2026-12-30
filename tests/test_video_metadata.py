import json

import httpx

from tests.client import mcp_client
from tests.google import Google

VIDEOS = "/youtube/v3/videos"


def test_rename_keeps_other_writable_metadata_and_does_not_change_visibility(
    google: Google,
) -> None:
    assert google.connect().returncode == 0
    original = {
        "channelId": "UCone",
        "title": "Прогулка",
        "description": "От крепости до набережной",
        "tags": ["Сербия", "пешая прогулка", "A"],
        "categoryId": "19",
        "defaultLanguage": "ru",
        "defaultAudioLanguage": "sr",
        "publishedAt": "2020-10-02T09:00:00Z",
        "localized": {"title": "Прогулка", "description": "От крепости до набережной"},
    }

    def videos(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"items": [{"id": "abcdefghijk", "snippet": original}]})
        updated = {**original, "title": "Прогулка по Белграду"}
        return httpx.Response(200, json={"id": "abcdefghijk", "snippet": updated})

    google.routes[VIDEOS] = videos
    with mcp_client() as client:
        result = client.call(
            "update_video_metadata",
            channel="UCone",
            video_id="abcdefghijk",
            title="Прогулка по Белграду",
        )
        assert not result["isError"], result
        assert result["structuredContent"] == {
            "channel_id": "UCone",
            "video_id": "abcdefghijk",
            "title": "Прогулка по Белграду",
            "description": "От крепости до набережной",
            "tags": ["Сербия", "пешая прогулка", "A"],
            "category_id": "19",
        }

    read, write = [r for r in google.requests if r.url.path == VIDEOS]
    assert read.method == "GET"
    assert dict(read.url.params) == {"id": "abcdefghijk", "part": "snippet"}
    assert write.method == "PUT"
    assert dict(write.url.params) == {"part": "snippet"}
    assert json.loads(write.content) == {
        "id": "abcdefghijk",
        "snippet": {
            "title": "Прогулка по Белграду",
            "description": "От крепости до набережной",
            "tags": ["Сербия", "пешая прогулка", "A"],
            "categoryId": "19",
            "defaultLanguage": "ru",
            "defaultAudioLanguage": "sr",
        },
    }


def test_replace_description_tags_and_category_without_renaming(google: Google) -> None:
    assert google.connect().returncode == 0
    original = {"channelId": "UCone", "title": "Поездка", "categoryId": "19"}
    saved = {
        "channelId": "UCone",
        "title": "Поездка",
        "description": "Путевые заметки",
        "tags": ["дневник"],
        "categoryId": "22",
    }

    def videos(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"items": [{"id": "abcdefghijk", "snippet": original}]})
        return httpx.Response(200, json={"id": "abcdefghijk", "snippet": saved})

    google.routes[VIDEOS] = videos
    with mcp_client() as client:
        result = client.call(
            "update_video_metadata",
            channel="UCone",
            video_id="abcdefghijk",
            description="Путевые заметки",
            tags=["дневник"],
            category_id="22",
        )
        assert not result["isError"], result
        assert result["structuredContent"]["category_id"] == "22"
    (write,) = [r for r in google.requests if r.method == "PUT"]
    assert json.loads(write.content)["snippet"] == {
        "title": "Поездка",
        "description": "Путевые заметки",
        "tags": ["дневник"],
        "categoryId": "22",
    }


def test_explicit_empty_description_and_tags_clear_them(google: Google) -> None:
    assert google.connect().returncode == 0
    saved = {"channelId": "UCone", "title": "Поездка", "description": "", "categoryId": "19"}
    original = {**saved, "description": "Черновик", "tags": ["удалить"]}

    def videos(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"items": [{"id": "abcdefghijk", "snippet": original}]})
        return httpx.Response(200, json={"id": "abcdefghijk", "snippet": saved})

    google.routes[VIDEOS] = videos
    with mcp_client() as client:
        result = client.call(
            "update_video_metadata",
            channel="UCone",
            video_id="abcdefghijk",
            description="",
            tags=[],
        )
        assert not result["isError"], result
        assert result["structuredContent"]["tags"] == []
        assert result["structuredContent"]["description"] == ""
    (write,) = [r for r in google.requests if r.method == "PUT"]
    assert json.loads(write.content)["snippet"] == {
        "title": "Поездка",
        "description": "",
        "tags": [],
        "categoryId": "19",
    }


def test_empty_metadata_update_is_rejected_without_writing(google: Google) -> None:
    assert google.connect().returncode == 0
    video = {
        "id": "abcdefghijk",
        "snippet": {"channelId": "UCone", "title": "Поездка", "categoryId": "19"},
    }
    google.routes[VIDEOS] = lambda _: httpx.Response(200, json={"items": [video]})
    with mcp_client() as client:
        result = client.call("update_video_metadata", channel="UCone", video_id="abcdefghijk")
        assert result["isError"] and "хотя бы одно поле" in result["content"][0]["text"]
    assert not any(r.method == "PUT" for r in google.requests)


def test_invalid_fields_and_unavailable_category_never_reach_update(google: Google) -> None:
    assert google.connect().returncode == 0
    video = {
        "id": "abcdefghijk",
        "snippet": {"channelId": "UCone", "title": "Поездка", "categoryId": "19"},
    }
    google.routes[VIDEOS] = lambda _: httpx.Response(200, json={"items": [video]})
    with mcp_client() as client:
        for change in (
            {"title": ""},
            {"description": "<html>"},
            {"tags": [""]},
            {"tags": ["A"]},
            {"tags": ["выпуск", "выпуск"]},
            {"category_id": "999"},
        ):
            result = client.call(
                "update_video_metadata", channel="UCone", video_id="abcdefghijk", **change
            )
            assert result["isError"], result
    assert not any(r.method == "PUT" for r in google.requests)


def test_update_requires_explicit_verified_channel_owning_the_video(google: Google) -> None:
    assert google.connect().returncode == 0
    snippet = {"channelId": "UCother", "title": "Поездка", "categoryId": "19"}
    video = {"id": "abcdefghijk", "snippet": snippet}
    google.routes[VIDEOS] = lambda _: httpx.Response(200, json={"items": [video]})
    google.requests.clear()
    with mcp_client() as client:
        args = {"video_id": "abcdefghijk", "title": "Поездка в Белград"}
        foreign = client.call("update_video_metadata", channel="UCone", **args)
        assert foreign["isError"] and "не принадлежит" in foreign["content"][0]["text"]

        snippet["channelId"] = "UCone"
        missing = client.call("update_video_metadata", **args)
        assert missing["isError"] and "channel" in missing["content"][0]["text"]

        google.identities["UCone"] = "UCother"
        switched = client.call("update_video_metadata", channel="UCone", **args)
        assert switched["isError"] and "connect" in switched["content"][0]["text"]
    assert all(r.method == "GET" for r in google.requests)


def test_lost_or_incomplete_reply_never_repeats_the_update(google: Google) -> None:
    assert google.connect().returncode == 0
    snippet = {"channelId": "UCone", "title": "Поездка", "categoryId": "19"}
    video = {"id": "abcdefghijk", "snippet": snippet}

    def videos(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"items": [video]})
        if reply is None:
            raise httpx.ReadError("network-canary")
        return httpx.Response(200, json=reply)

    google.routes[VIDEOS] = videos
    with mcp_client() as client:
        for reply in (None, {}, {"id": "abcdefghijk"}, {"id": "other", "snippet": snippet}):
            google.requests.clear()
            result = client.call(
                "update_video_metadata",
                channel="UCone",
                video_id="abcdefghijk",
                title="Поездка в Белград",
            )
            assert result["isError"] and "результат" in result["content"][0]["text"], (
                reply,
                result,
            )
            assert "canary" not in str(result)
            assert [r.method for r in google.requests if r.url.path == VIDEOS] == ["GET", "PUT"]
    assert "canary" not in client.stderr
