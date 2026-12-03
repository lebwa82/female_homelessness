from unittest.mock import AsyncMock, call

import pytest

from app.connectors.http import File, ProviderError, TransportError
from app.connectors.vk_media import media_host, normalize_media, upload_attachment


def test_normalizes_vk_files_and_preserves_every_unsupported_item():
    safe = "https://cdn.userapi.com/"
    files, notes = normalize_media({
        "attachments": [
            {"type": "doc", "doc": {"title": "sample.pdf", "url": safe + "doc"}},
            {"type": "photo", "photo": {"sizes": [
                {"width": 50, "height": 50, "url": safe + "small"},
                {"width": 80, "height": 80, "url": safe + "large"},
                {"width": 100, "height": 100, "url": "https://example.test/large"},
            ]}},
            {"type": "audio_message", "audio_message": {
                "link_ogg": "https://vk.com/doc-3_4?hash=sample", "link_mp3": safe + "mp3",
            }},
            {"type": "doc", "doc": {"preview": {"audio_msg": {"link_mp3": safe + "mp3"}}}},
            {"type": "audio", "audio": {"url": safe + "audio"}},
            {"type": "video", "video": {"files": {"mp4_360": safe + "360", "mp4_720": safe + "720"}}},
            {"type": "video", "video": {"player": "https://vkvideo.ru/video_ext.php?oid=-3&id=4"}},
            {"type": "video", "video": {"id": 4, "owner_id": -3}},
            {"type": "link", "link": {"url": "https://example.test/page"}},
            {"type": "link", "link": {"url": "file:///blocked"}},
            {"type": "contact"},
            {"type": "sticker"},
            None,
        ],
        "geo": {"coordinates": {"latitude": 0, "longitude": 179.1}},
    })
    assert [(item["name"], item["mime"], item["url"]) for item in files] == [
        ("sample.pdf", "application/octet-stream", safe + "doc"),
        ("photo.jpg", "image/jpeg", safe + "large"),
        ("voice.ogg", "audio/ogg", "https://vk.com/doc-3_4?hash=sample"),
        ("voice.mp3", "audio/mpeg", safe + "mp3"),
        ("audio.mp3", "audio/mpeg", safe + "audio"),
        ("video.mp4", "video/mp4", safe + "360"),
    ]
    assert notes == [
        "Видео ВКонтакте: https://vkvideo.ru/video_ext.php?oid=-3&id=4",
        "[Вложение ВКонтакте (video) недоступно коннектору.]",
        "Ссылка ВКонтакте: https://example.test/page",
        "[Вложение ВКонтакте (link) недоступно коннектору.]",
        "[Вложение ВКонтакте (contact) недоступно коннектору.]",
        "[Вложение ВКонтакте (sticker) недоступно коннектору.]",
        "[Вложение ВКонтакте (неизвестный тип) недоступно коннектору.]",
        "Геопозиция ВКонтакте: 0, 179.1",
    ]


@pytest.mark.parametrize("url", [
    "http://cdn.vkuseraudio.net/a", "https://cdn.vkuseraudio.net.evil.test/a",
    "https://cdn.vkuservideo.net:8000/a", "https://@pu.vk.com/a", "https://vk.com/other",
    "https://pu.vk.com:invalid/a", "https://[::1", "https://pu.vk.com/\na",
])
def test_media_host_rejects_non_media_and_malformed_urls(url):
    with pytest.raises(ProviderError) as error:
        media_host(url)
    assert error.value.retryable is False


@pytest.mark.parametrize("url,host", [
    ("https://vk.com/doc-3_4?hash=sample", "vk.com"),
    ("https://cdn.vkuserdocs.ru/d", "cdn.vkuserdocs.ru"),
    ("https://cdn.vkuserphoto.ru/p", "cdn.vkuserphoto.ru"),
    ("https://cdn.vkuseraudio.net/a", "cdn.vkuseraudio.net"),
    ("https://cdn.vkuservideo.net:443/v", "cdn.vkuservideo.net"),
])
def test_media_host_allows_vk_endpoints(url, host):
    assert media_host(url) == host


async def test_native_photo_upload_uses_peer_bound_server_and_vk_fields(http):
    photo = File("sample.bin", "application/octet-stream", b"\x89PNG\r\n\x1a\nsynthetic")
    api = AsyncMock(side_effect=[
        {"upload_url": "https://pu.vk.com/upload"},
        [{"owner_id": -3, "id": 4, "access_key": "sample-key"}],
    ])
    http.json.return_value = {"server": 12, "photo": '["sample"]', "hash": "sample-hash"}
    assert await upload_attachment(api, http, "42", photo) == "photo-3_4_sample-key"
    assert api.await_args_list == [
        call("photos.getMessagesUploadServer", peer_id="42"),
        call("photos.saveMessagesPhoto", server=12, photo='["sample"]', hash="sample-hash"),
    ]
    sent = http.json.await_args.kwargs["data"]()
    headers = next(iter(sent))[0].headers
    assert 'name="photo"' in headers["Content-Disposition"]
    assert 'filename="photo.png"' in headers["Content-Disposition"]
    assert headers["Content-Type"] == "image/png"


async def test_native_voice_upload_selects_doc_voice_type(http):
    voice = File("sample.webm", "audio/webm", b"OggS" + b"\x00" * 24 + b"OpusHead")
    api = AsyncMock(side_effect=[
        {"upload_url": "https://vk.com/upload_doc.php?hash=sample"},
        {"type": "audio_message", "audio_message": {"owner_id": -3, "id": 4}},
    ])
    http.json.return_value = {"file": "upload-handle"}
    assert await upload_attachment(api, http, "42", voice) == "doc-3_4"
    assert api.await_args_list == [
        call("docs.getMessagesUploadServer", peer_id="42", type="audio_message"),
        call("docs.save", file="upload-handle", title="audio_message.ogg"),
    ]
    sent = http.json.await_args.kwargs["data"]()
    headers = next(iter(sent))[0].headers
    assert 'name="file"' in headers["Content-Disposition"]
    assert 'filename="audio_message.ogg"' in headers["Content-Disposition"]
    assert headers["Content-Type"] == "audio/ogg"


async def test_capability_error_can_fall_back_before_upload(http):
    photo = File("sample.jpg", "image/jpeg", b"\xff\xd8\xffsynthetic")
    api = AsyncMock(side_effect=[
        ProviderError(27, retryable=False),
        {"upload_url": "https://pu.vk.com/upload"},
        {"doc": {"owner_id": -3, "id": 4}},
    ])
    http.json.return_value = {"file": "upload-handle"}
    assert await upload_attachment(api, http, "42", photo) == "doc-3_4"
    assert api.await_args_list[:2] == [
        call("photos.getMessagesUploadServer", peer_id="42"),
        call("docs.getMessagesUploadServer", peer_id="42", type="doc"),
    ]
    http.json.assert_awaited_once()


@pytest.mark.parametrize("upload_started", [False, True])
async def test_does_not_fall_back_after_uncertain_or_mutating_operation(http, upload_started):
    photo = File("sample.jpg", "image/jpeg", b"\xff\xd8\xffsynthetic")
    error = ProviderError(27, retryable=not upload_started)
    api = AsyncMock(side_effect=[{"upload_url": "https://pu.vk.com/upload"}, error]
                    if upload_started else [error])
    http.json.return_value = {"server": 12, "photo": '["sample"]', "hash": "sample-hash"}
    with pytest.raises(ProviderError) as caught:
        await upload_attachment(api, http, "42", photo)
    assert caught.value is error
    assert api.await_count == 1 + upload_started
    assert http.json.await_count == upload_started


async def test_upload_timeout_does_not_fall_back(http):
    photo = File("sample.jpg", "image/jpeg", b"\xff\xd8\xffsynthetic")
    api = AsyncMock(return_value={"upload_url": "https://pu.vk.com/upload"})
    http.json.side_effect = TransportError(0)
    with pytest.raises(TransportError):
        await upload_attachment(api, http, "42", photo)
    api.assert_awaited_once_with("photos.getMessagesUploadServer", peer_id="42")
    http.json.assert_awaited_once()
