"""Optional display metadata for an authenticated VK direct-message peer."""

import asyncio
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import aiohttp

from app.connectors.http import File, Http, TransportError

_TIMEOUT_SECONDS = 2
_MAX_AVATAR_BYTES = 1024 * 1024
_AVATAR_HOST_SUFFIXES = (".userapi.com", ".vkuserphoto.ru", ".vkuser.net", ".vk-cdn.net", ".vk.com")
_MAX_NAME_LENGTH = 150


@dataclass(frozen=True)
class VKProfile:
    name: str | None
    avatar_url: str | None
    first_name: str | None = None


def _avatar_host(url):
    if (not isinstance(url, str) or len(url) > 4096 or not url.isascii()
            or "\\" in url or any(not 33 <= ord(char) <= 126 for char in url)):
        return None
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        if (parsed.scheme == "https" and parsed.port in {None, 443}
                and parsed.username is None and parsed.password is None
                and parsed.path and not parsed.fragment
                and re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host)
                and host.endswith(_AVATAR_HOST_SUFFIXES)):
            return host
    except ValueError:
        pass
    return None


def _name_part(value):
    if not isinstance(value, str):
        return ""
    visible = "".join(char for char in value if char.isprintable() or char.isspace())
    return " ".join(visible.split())[:_MAX_NAME_LENGTH].rstrip()


async def lookup_profile(api, peer: str) -> VKProfile | None:
    if not isinstance(peer, str) or not re.fullmatch(r"[1-9][0-9]{0,9}", peer):
        return None
    user_id = int(peer)
    if user_id >= 2_000_000_000:
        return None
    try:
        async with asyncio.timeout(_TIMEOUT_SECONDS):
            profiles = await api("users.get", user_ids=peer, fields="photo_100,has_photo")
    except (TransportError, TimeoutError, AttributeError, TypeError, ValueError, OverflowError):
        # VK API or envelope failures must leave the already authenticated message usable.
        return None
    if not isinstance(profiles, list) or len(profiles) != 1:
        return None
    profile = profiles[0]
    if (not isinstance(profile, dict) or type(profile.get("id")) is not int
            or profile["id"] != user_id or profile.get("deactivated")):
        return None
    first_name = _name_part(profile.get("first_name"))
    last_name = _name_part(profile.get("last_name"))
    name = f"{first_name} {last_name}".strip()[:_MAX_NAME_LENGTH].rstrip()
    photo = profile.get("photo_100")
    has_photo = profile.get("has_photo")
    avatar_url = photo if has_photo in (None, 1) and _avatar_host(photo) else None
    return VKProfile(name or None, avatar_url, first_name or None)


async def download_avatar(http: Http, avatar_url: str) -> File | None:
    host = _avatar_host(avatar_url)
    if not host:
        return None
    avatar_http = Http(http.session, max_bytes=min(http.max_bytes, _MAX_AVATAR_BYTES))
    try:
        async with asyncio.timeout(_TIMEOUT_SECONDS):
            data = await avatar_http.download(avatar_url, allowed_hosts={host})
    except (TransportError, aiohttp.ClientError, TimeoutError, ValueError):
        return None

    # VK serves thumbnails from CDN URLs without a reliable file extension.
    if data.startswith(b"\xff\xd8\xff"):
        return File("vk-avatar.jpg", "image/jpeg", data)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return File("vk-avatar.png", "image/png", data)
    if data.startswith((b"GIF87a", b"GIF89a")):
        return File("vk-avatar.gif", "image/gif", data)
    if (data.startswith(b"RIFF") and data[8:12] == b"WEBP"
            and data[12:16] in (b"VP8 ", b"VP8L", b"VP8X")):
        return File("vk-avatar.webp", "image/webp", data)
    return None
