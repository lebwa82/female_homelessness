import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp
import pytest

from app.connectors.http import File, Http, ProviderError
from app.connectors.vk_profile import VKProfile, download_avatar, lookup_profile

AVATAR_URL = "https://sun9-12.userapi.com/test/avatar?size=100x100"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


async def test_lookup_reads_only_the_requested_vk_profile_fields():
    api = AsyncMock(return_value=[{
        "id": 42, "first_name": "  Мария\t Анна ", "last_name": "Новая\u202e",
        "photo_100": AVATAR_URL, "has_photo": 1, "other": "ignored",
    }])

    assert await lookup_profile(api, "42") == VKProfile(
        "Мария Анна Новая", AVATAR_URL, first_name="Мария Анна",
    )
    api.assert_awaited_once_with("users.get", user_ids="42", fields="photo_100,has_photo")


@pytest.mark.parametrize("peer", ["0", "042", "-42", "٤٢", "2000000000", "42,43"])
async def test_lookup_accepts_only_personal_peer_ids(peer):
    api = AsyncMock()
    assert await lookup_profile(api, peer) is None
    api.assert_not_awaited()


@pytest.mark.parametrize("profiles", [
    None, [], {}, [{"id": 43}], [{"id": "42"}], [{"id": 42}, {"id": 43}],
    [{"id": 42, "deactivated": "deleted"}], [42],
])
async def test_lookup_rejects_an_unavailable_or_unrelated_profile(profiles):
    assert await lookup_profile(AsyncMock(return_value=profiles), "42") is None


async def test_lookup_keeps_name_when_no_vk_photo_is_available():
    api = AsyncMock(return_value=[{
        "id": 42, "first_name": "М" * 300, "last_name": None,
        "photo_100": AVATAR_URL, "has_photo": 0,
    }])
    assert await lookup_profile(api, "42") == VKProfile("М" * 150, None, first_name="М" * 150)


async def test_lookup_does_not_infer_first_name_from_surname():
    api = AsyncMock(return_value=[{"id": 42, "first_name": "\u202e", "last_name": "Новая"}])
    assert await lookup_profile(api, "42") == VKProfile("Новая", None)


@pytest.mark.parametrize("error", [ProviderError(6), ProviderError(5), ValueError()])
async def test_lookup_degrades_without_retries_after_provider_failure(error):
    api = AsyncMock(side_effect=error)
    assert await lookup_profile(api, "42") is None
    api.assert_awaited_once()


async def test_lookup_cancels_the_slow_api_call(monkeypatch):
    monkeypatch.setattr("app.connectors.vk_profile._TIMEOUT_SECONDS", 0)
    started = asyncio.Event()

    async def stalled(*_args, **_kwargs):
        started.set()
        await asyncio.Future()

    assert await lookup_profile(stalled, "42") is None
    assert started.is_set()


@pytest.fixture
def cdn():
    get = Mock()
    http = Http(SimpleNamespace(get=get), max_bytes=20 * 1024 * 1024)
    return http, get


def response_context(*, chunks=(), status=200, location=None):
    async def iter_chunked(_size):
        for chunk in chunks:
            yield chunk

    response = SimpleNamespace(
        status=status, headers={"Location": location} if location else {}, content_length=None,
        content=SimpleNamespace(iter_chunked=iter_chunked),
    )
    context = AsyncMock()
    context.__aenter__.return_value = response
    return context


@pytest.mark.parametrize("url", [
    "http://sun9-12.userapi.com/avatar", "https://sun9-12.userapi.com:444/avatar",
    "https://user:pass@sun9-12.userapi.com/avatar",
    "https://sun9-12.userapi.com.evil.example/avatar", "https://127.0.0.1/avatar",
    "https://sun9-12.userapi.com\\@other.example/avatar",
    "https://sun9-12.userapi.com\n/avatar", "https://sun9-12.userapi.com:bad/avatar",
])
async def test_unsafe_avatar_url_is_neither_returned_nor_downloaded(cdn, url):
    http, get = cdn
    api = AsyncMock(return_value=[{"id": 42, "first_name": "Мария", "photo_100": url}])
    assert await lookup_profile(api, "42") == VKProfile("Мария", None, first_name="Мария")
    assert await download_avatar(http, url) is None
    get.assert_not_called()


async def test_download_accepts_safe_image_within_byte_budget(cdn):
    http, get = cdn
    get.return_value = response_context(chunks=[PNG[:8], PNG[8:]])

    assert await download_avatar(http, AVATAR_URL) == File("vk-avatar.png", "image/png", PNG)
    get.assert_called_once_with(AVATAR_URL, headers=None, allow_redirects=False)


@pytest.mark.parametrize("location", [
    "https://other.example/avatar", "https://sun9-20.userapi.com/avatar",
    "http://sun9-12.userapi.com/avatar",
])
async def test_download_rechecks_host_and_https_on_redirect(cdn, location):
    http, get = cdn
    get.return_value = response_context(status=302, location=location)
    assert await download_avatar(http, AVATAR_URL) is None
    assert get.call_count == 1


@pytest.mark.parametrize("chunks", [
    [b"<svg>"], [PNG, b"0" * (1024 * 1024)],
])
async def test_download_ignores_unsupported_or_oversized_avatar(cdn, chunks):
    http, get = cdn
    get.return_value = response_context(chunks=chunks)
    assert await download_avatar(http, AVATAR_URL) is None
    assert get.call_count == 1


async def test_download_degrades_after_a_network_failure(cdn):
    http, get = cdn
    get.side_effect = aiohttp.ClientConnectionError()
    assert await download_avatar(http, AVATAR_URL) is None
    assert get.call_count == 1
