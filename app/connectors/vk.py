"""VK community Callback API adapter; personal chats only."""

import hashlib
import hmac
import json
from copy import deepcopy

from app.connectors.http import File, ProviderError, TransportError, choices, chunks
from app.connectors.vk_media import media_host, normalize_media, upload_attachment
from app.connectors.vk_profile import download_avatar, lookup_profile


class VK:
    def __init__(self, settings, http):
        self.settings, self.http = settings, http

    def authenticate(self, _raw, _headers, payload):
        if (not isinstance(payload, dict) or type(payload.get("group_id")) is not int
                or payload["group_id"] != self.settings.vk_group_id):
            return False
        # VK can confirm the URL before a shared secret has been set in the UI.
        if payload.get("type") == "confirmation" and "secret" not in payload:
            return True
        secret = payload.get("secret")
        return isinstance(secret, str) and hmac.compare_digest(
            secret.encode(), self.settings.vk_secret.get_secret_value().encode(),
        )

    def button_signature(self, peer, action):
        value = f"vk-button:{self.settings.vk_group_id}:{peer}:{action}"
        return hmac.digest(self.settings.vk_secret.get_secret_value().encode(),
                           value.encode(), "sha256")[:16].hex()

    def incoming(self, payload):
        if payload.get("type") != "message_new":
            return []
        message = (payload.get("object") or {}).get("message") or {}
        peer, sender, identity = (message.get(key) for key in ("peer_id", "from_id", "id"))
        if (type(peer) is not int or not 0 < peer < 2_000_000_000
                or sender != peer or message.get("out", 0) != 0
                or type(identity) is not int or identity <= 0):
            return []
        text = message.get("text") or ""
        action = message.get("payload")
        if isinstance(action, str):
            try:
                action = json.loads(action)
            except ValueError:
                action = None
        button = {}
        if isinstance(action, dict) and isinstance(action.get("action"), str):
            value, signature = action["action"], action.get("signature")
            if (0 < len(value) <= 256 and isinstance(signature, str) and signature.isascii()
                    and not message.get("attachments") and not message.get("geo")
                    and hmac.compare_digest(self.button_signature(peer, value), signature)):
                button["callback_data"] = value
                label = text.strip()[:40] if isinstance(text, str) else ""
                text = f"Нажата кнопка: «{label}»." if label else "Нажата кнопка ВКонтакте."
            elif "signature" not in action:
                # Previously sent menu buttons remain usable. Sensitive actions
                # still require verified provenance in the Agent Bot.
                text = value[:256]
        files, notes = normalize_media(message)
        text = text.strip() if isinstance(text, str) else ""
        if not text and files:
            text = "Входящее вложение ВКонтакте."
        text = "\n".join(filter(None, (text, *notes)))
        if not text:
            return []
        return [{"id": str(identity), "peer": str(peer), "text": text, "files": files, **button}]

    async def api(self, method, **payload):
        try:
            response = await self.http.json(
                "POST", f"https://api.vk.com/method/{method}", data={
                    "access_token": self.settings.vk_token.get_secret_value(),
                    "v": self.settings.vk_api_version, **payload,
                },
            )
        except TransportError as error:
            raise ProviderError(error.status, retryable=error.status in {0, 429}
                                or error.status >= 500) from None
        if "error" in response:
            code = int(response["error"].get("error_code", 0))
            raise ProviderError(code, retryable=code in {1, 6, 9, 10, 29})
        if "response" not in response:
            raise ProviderError(502)
        return response["response"]

    media_host = staticmethod(media_host)

    async def profile(self, peer):
        return await lookup_profile(self.api, peer)

    async def profile_avatar(self, url):
        return await download_avatar(self.http, url)

    async def inbound_file(self, description):
        url = description["url"]
        try:
            data = await self.http.download(url, allowed_hosts=set(), allow_url=self.media_host)
        except TransportError as error:
            if 400 <= error.status < 500 and error.status != 429:
                raise ProviderError(error.status, retryable=False) from None
            raise
        return File(description["name"], description["mime"], data)

    def parts(self, message):
        parts = [{"text": text} for text in chunks(message.get("content") or "") if text]
        items = choices(message)
        # Keep inline keyboards within six rows. Each group remains a separate
        # resumable send with a stable VK random_id.
        for offset in range(0, len(items), 6):
            buttons = []
            for item in items[offset:offset + 6]:
                value = str(item["value"])
                label = "Продолжить в этом чате" if value == "contact:current_telegram" else str(item["title"])
                action = {"type": "text", "label": label[:40],
                          "payload": json.dumps({"action": value}, ensure_ascii=False)}
                buttons.append([{"action": action, "color": "secondary"}])
            keyboard = {"one_time": False, "inline": True, "buttons": buttons}
            if offset == 0 and parts:
                parts[-1]["keyboard"] = keyboard
            else:
                parts.append({"text": "Выберите вариант:", "keyboard": keyboard})
        parts.extend({"attachment": a} for a in message.get("attachments") or [])
        return parts

    async def send(self, peer, part, *, key, file=None):
        payload = {"peer_id": peer,
                   "random_id": int.from_bytes(hashlib.sha256(key.encode()).digest()[:4], "big")
                   % 2_147_483_647 or 1}
        if "text" in part:
            payload["message"] = part["text"]
        if "keyboard" in part:
            keyboard = deepcopy(part["keyboard"])
            for row in keyboard["buttons"]:
                for button in row:
                    action = button["action"]
                    body = json.loads(action["payload"])
                    body["signature"] = self.button_signature(peer, body["action"])
                    action["payload"] = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
            payload["keyboard"] = json.dumps(keyboard, ensure_ascii=False)
        if file is not None:
            payload["attachment"] = await upload_attachment(self.api, self.http, peer, file)
        identity = await self.api("messages.send", **payload)
        if type(identity) is not int or identity <= 0:
            raise ProviderError(502)
        return str(identity)
