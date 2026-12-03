"""Map VK message attachments to the connector's file and text formats."""

import re
from urllib.parse import urlsplit

from aiohttp import FormData

from app.connectors.http import File, ProviderError, multipart

_CDN_SUFFIXES = (
    ".vk.com", ".vkuser.net", ".vk-cdn.net", ".userapi.com",
    ".vkuserphoto.ru", ".vkuserdocs.ru",
    ".vkuseraudio.com", ".vkuseraudio.net", ".vkuseraudio.ru",
    ".vkuservideo.com", ".vkuservideo.net", ".vkuservideo.ru",
)
_VIDEO_HOSTS = {"vk.com", "vk.ru", "vkvideo.ru", "www.vkvideo.ru"}
# These can reject the upload method before any file has been uploaded.
_UNAVAILABLE_UPLOAD_METHOD = {3, 7, 27}


def _object(value):
    return value if isinstance(value, dict) else {}


def _web_url(url):
    if (not isinstance(url, str) or "\\" in url
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url)):
        return None
    try:
        parsed = urlsplit(url)
        default_port = {"https": 443, "http": 80}.get(parsed.scheme)
        if (default_port and parsed.hostname and parsed.username is None
                and parsed.port in {None, default_port}):
            return parsed
    except ValueError:
        pass
    return None


def media_host(url, *, upload=False):
    parsed = _web_url(url)
    if parsed and parsed.scheme == "https":
        host = parsed.hostname
        if host.endswith(_CDN_SUFFIXES):
            return host
        if host in {"vk.com", "vk.ru"} and (
            parsed.path == "/upload_doc.php" if upload
            else re.fullmatch(r"/doc-?\d+_\d+", parsed.path)
        ):
            return host
    raise ProviderError(400, retryable=False)


def _file(url, name, mime):
    try:
        media_host(url)
    except ProviderError:
        return None
    return {"url": url, "name": name, "mime": mime}


def _voice(item):
    return (_file(item.get("link_ogg"), "voice.ogg", "audio/ogg")
            or _file(item.get("link_mp3"), "voice.mp3", "audio/mpeg"))


def _area(size):
    width, height = size.get("width"), size.get("height")
    return width * height if type(width) is int and type(height) is int else 0


def _photo(item):
    sizes = item.get("sizes")
    if isinstance(sizes, list):
        for size in sorted(map(_object, sizes), key=_area, reverse=True):
            if file := _file(size.get("url"), "photo.jpg", "image/jpeg"):
                return file
    return None


def _video(item):
    files = _object(item.get("files"))
    # Prefer the smallest supplied MP4 to stay within the attachment budget.
    for resolution in (144, 240, 360, 480, 720, 1080, 1440, 2160):
        if file := _file(files.get(f"mp4_{resolution}"), "video.mp4", "video/mp4"):
            return file, None
    player = _web_url(item.get("player"))
    if player and player.scheme == "https" and player.hostname in _VIDEO_HOSTS:
        return None, f"Видео ВКонтакте: {item['player']}"
    return None, None


def _geo(item):
    coordinates = _object(item.get("coordinates"))
    lat, lon = coordinates.get("latitude"), coordinates.get("longitude")
    if (type(lat) in {int, float} and -90 <= lat <= 90
            and type(lon) in {int, float} and -180 <= lon <= 180):
        return f"Геопозиция ВКонтакте: {lat}, {lon}"
    return "[Геопозиция ВКонтакте недоступна.]"


def normalize_media(message):
    files, notes = [], []
    attachments = message.get("attachments") or []
    for attachment in attachments if isinstance(attachments, list) else [None]:
        attachment = _object(attachment)
        kind = attachment.get("type")
        if not isinstance(kind, str) or not re.fullmatch(r"[a-z0-9_]{1,32}", kind):
            kind = "неизвестный тип"
        item = _object(attachment.get(kind))
        file, note = None, None
        if kind == "doc":
            name = item.get("title")
            file = (_voice(_object(_object(item.get("preview")).get("audio_msg")))
                    or _file(item.get("url"), name if isinstance(name, str) and name else "document",
                             "application/octet-stream"))
        elif kind == "photo":
            file = _photo(item)
        elif kind == "audio_message":
            file = _voice(item)
        elif kind == "audio":
            file = _file(item.get("url"), "audio.mp3", "audio/mpeg")
        elif kind == "video":
            file, note = _video(item)
        elif kind == "link" and _web_url(item.get("url")):
            note = f"Ссылка ВКонтакте: {item['url']}"
        if file:
            files.append(file)
        else:
            notes.append(note or f"[Вложение ВКонтакте ({kind}) недоступно коннектору.]")
    if "geo" in message and message["geo"] is not None:
        notes.append(_geo(_object(message["geo"])))
    return files, notes


def _attachment_id(prefix, item):
    item = _object(item)
    owner, identity = item.get("owner_id"), item.get("id")
    if type(owner) is not int or owner == 0 or type(identity) is not int or identity <= 0:
        raise ProviderError(502)
    access_key = item.get("access_key")
    if access_key:
        if not isinstance(access_key, str) or not re.fullmatch(r"[\w-]+", access_key, re.ASCII):
            raise ProviderError(502)
        return f"{prefix}{owner}_{identity}_{access_key}"
    return f"{prefix}{owner}_{identity}"


async def upload_attachment(api, http, peer, file):
    kind = "doc"
    if file.data.startswith(b"\xff\xd8\xff"):
        kind, mime, extensions = "photo", "image/jpeg", (".jpg", ".jpeg")
    elif file.data.startswith(b"\x89PNG\r\n\x1a\n"):
        kind, mime, extensions = "photo", "image/png", (".png",)
    elif file.data.startswith(b"OggS") and b"OpusHead" in file.data[:64]:
        kind, mime, extensions = "audio_message", "audio/ogg", (".ogg",)

    async def upload_server():
        if kind == "photo":
            return await api("photos.getMessagesUploadServer", peer_id=peer)
        return await api("docs.getMessagesUploadServer", peer_id=peer, type=kind)

    try:
        server = await upload_server()
    except ProviderError as error:
        if kind == "doc" or error.retryable or error.status not in _UNAVAILABLE_UPLOAD_METHOD:
            raise
        kind = "doc"
        server = await upload_server()

    url = _object(server).get("upload_url")
    if not url:
        raise ProviderError(502)
    media_host(url, upload=True)
    if kind != "doc":
        name = file.name if file.name.lower().endswith(extensions) else kind + extensions[0]
        file = File(name, mime, file.data)
    if kind == "photo":
        form = FormData()
        form.add_field("photo", file.data, filename=file.name, content_type=file.mime)
        uploaded = _object(await http.json("POST", url, data=form))
        if (type(uploaded.get("server")) is not int
                or not all(isinstance(uploaded.get(field), str) and uploaded[field]
                           for field in ("photo", "hash"))):
            raise ProviderError(502)
        saved = await api("photos.saveMessagesPhoto", server=uploaded["server"],
                          photo=uploaded["photo"], hash=uploaded["hash"])
        return _attachment_id("photo", saved[0] if isinstance(saved, list) and saved else None)

    uploaded = _object(await http.json("POST", url, data=multipart(file)))
    if not isinstance(uploaded.get("file"), str) or not uploaded["file"]:
        raise ProviderError(502)
    saved = _object(await api("docs.save", file=uploaded["file"], title=file.name))
    return _attachment_id("doc", saved.get(kind))
