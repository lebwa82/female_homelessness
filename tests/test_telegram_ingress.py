import json
import shutil
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import AnswerCallbackQuery
from aiogram.types import Update

from app.chatwoot.telegram_ingress import ChatwootUnavailable, Ingress, error_kinds, keep_lease
from app.config import settings
from deploy.chatwoot import activate


def update(number=101, *, callback=False, data="back"):
    sender = {"id": 9001, "is_bot": False, "first_name": "Test"}
    message = {"message_id": 7, "from": sender, "chat": {"id": 9001, "type": "private"},
               "date": 1788742800, "text": "/system_info"}
    payload = {"update_id": number}
    if callback:
        message["reply_markup"] = {"inline_keyboard": [[{
            "text": "Назад", "callback_data": data,
        }]]}
        payload["callback_query"] = {"id": "test-click", "from": sender,
                                     "chat_instance": "test", "message": message, "data": data}
    else:
        payload["message"] = message
    return Update.model_validate(payload)


class MemoryRedis:
    def __init__(self):
        self.data = {}

    async def get(self, key):
        return self.data.get(key)

    async def set(self, key, value):
        self.data[key] = value

    async def zadd(self, key, mapping, *, nx):
        assert nx
        for member, score in mapping.items():
            self.data.setdefault(key, {}).setdefault(member, score)

    async def zremrangebyscore(self, key, lower, upper):
        assert lower == "-inf"
        self.data[key] = {k: v for k, v in self.data[key].items() if v > upper}


class Http:
    def __init__(self):
        self.calls = []
        self.status = 200
        self.error = None

    @asynccontextmanager
    async def get(self, url, **kwargs):
        assert url == "http://chatwoot:3000/"
        yield SimpleNamespace(status=self.status)

    @asynccontextmanager
    async def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.error:
            raise self.error
        yield SimpleNamespace(status=self.status)


def setup(redis=None, *, callback=False):
    bot = SimpleNamespace(id=42, token="42:fixture", get_me=AsyncMock(),
                          delete_webhook=AsyncMock(), answer_callback_query=AsyncMock(),
                          get_updates=AsyncMock(return_value=[update(callback=callback)]))
    http = Http()
    return Ingress(bot, http, redis or MemoryRedis(), "http://chatwoot:3000"), bot, http


async def test_handoff_keeps_first_receipt_through_timeout_and_restart(monkeypatch):
    monkeypatch.setattr(settings, "chatwoot_handoff_sla_enabled", True)
    redis = MemoryRedis()
    key = "women-help:telegram-ingress:42:handoff-delivery"
    now = 1_800_000_000
    redis.data[key] = {"99": now - 8 * 86400, "100": now - 6 * 86400}
    click = update(callback=True, data="human")
    monkeypatch.setattr("app.chatwoot.telegram_ingress.time.time_ns", lambda: now * 10**9)
    ingress, bot, http = setup(redis)
    bot.get_updates.return_value = [click]
    http.error = TimeoutError()
    with pytest.raises(TimeoutError):
        await ingress.poll_once()
    expected = {"100": now - 6 * 86400, "101": now}
    assert redis.data[key] == expected

    now += 60
    restarted, bot, _ = setup(redis)
    bot.get_updates.return_value = [click]
    await restarted.poll_once()
    assert redis.data[key] == expected
    assert redis.data[f"{restarted.prefix}:offset"] == 102


@pytest.mark.parametrize(("enabled", "data"), [(False, "human"), (True, "back")])
async def test_only_enabled_handoffs_record_delivery(monkeypatch, enabled, data):
    monkeypatch.setattr(settings, "chatwoot_handoff_sla_enabled", enabled)
    ingress, bot, _ = setup(callback=True)
    bot.get_updates.return_value = [update(callback=True, data=data)]
    await ingress.poll_once()
    assert f"{ingress.prefix}:handoff-delivery" not in ingress.redis.data


def test_native_callback_includes_only_integer_handoff_update_id():
    ruby = shutil.which("ruby")
    if not ruby:
        pytest.skip("Ruby is required for native callback parsing")
    cases = [("human", 101), ("human", "101"), ("back", 101)]
    fixtures = [
        {"bot_name": "nevidima_bot", "params": {"update_id": number,
                                               "callback_query": {"data": data}}}
        for data, number in cases
    ]
    result = subprocess.run(
        [ruby, str(Path(__file__).with_name("timeweb_telegram_callback_probe.rb"))],
        input=json.dumps(fixtures), capture_output=True, text=True, check=True, timeout=15,
    )
    human, malformed, other = [row["content_attributes"] for row in json.loads(result.stdout)]
    field = "nevidimy_handoff_update_id"
    assert human[field] == 101
    assert field not in malformed and field not in other


async def test_prepare_preserves_pending_updates():
    ingress, bot, _ = setup()
    await ingress.prepare()
    bot.delete_webhook.assert_awaited_once_with(drop_pending_updates=False, request_timeout=15)


async def test_unready_receiver_does_not_disable_webhook():
    ingress, bot, http = setup()
    http.status = 503
    with pytest.raises(ChatwootUnavailable):
        await ingress.prepare()
    bot.delete_webhook.assert_not_awaited()


async def test_native_payload_and_restart_uses_persisted_cursor():
    redis = MemoryRedis()
    ingress, bot, http = setup(redis)
    await ingress.poll_once()
    bot.answer_callback_query.assert_not_awaited()
    request = http.calls[0][1]
    message = request["json"]["telegram"]["message"]
    assert message["from"]["id"] == 9001
    assert int(message["date"]) == 1788742800
    assert request["allow_redirects"] is False
    assert redis.data[f"{ingress.prefix}:offset"] == 102
    restarted, second_bot, second_http = setup(redis)
    second_bot.get_updates.return_value = []
    await restarted.poll_once()
    assert second_bot.get_updates.call_args.kwargs["offset"] == 102
    assert second_http.calls == []


@pytest.mark.parametrize("status", [301, 302, 401, 404, 500, 503])
async def test_no_acknowledgement_on_failed_forward(status):
    ingress, _, http = setup()
    http.status = status
    with pytest.raises(ChatwootUnavailable):
        await ingress.poll_once()
    assert f"{ingress.prefix}:offset" not in ingress.redis.data
    http.status = 200
    await ingress.poll_once()
    assert ingress.redis.data[f"{ingress.prefix}:offset"] == 102


async def test_no_acknowledgement_on_timeout():
    ingress, _, http = setup()
    http.error = TimeoutError()
    with pytest.raises(TimeoutError):
        await ingress.poll_once()
    assert f"{ingress.prefix}:offset" not in ingress.redis.data


async def test_click_payload_is_forwarded_and_spinner_acknowledged():
    ingress, bot, http = setup(callback=True)
    await ingress.poll_once()
    callback = http.calls[0][1]["json"]["telegram"]["callback_query"]
    assert callback["data"] == "back"
    assert callback["from"]["id"] == 9001
    bot.answer_callback_query.assert_awaited_once_with(
        "test-click", text="Обрабатываю выбор…", request_timeout=2,
    )


async def test_click_progress_precedes_forward_and_preserves_original_keyboard(monkeypatch):
    ingress, bot, _ = setup(callback=True)
    original = update(callback=True).model_dump()

    async def forward(received):
        bot.answer_callback_query.assert_awaited_once_with(
            "test-click", text="Обрабатываю выбор…", request_timeout=2,
        )
        assert received.model_dump() == original
        assert f"{ingress.prefix}:offset" not in ingress.redis.data

    monkeypatch.setattr(ingress, "forward", forward)
    await ingress.poll_once()
    assert ingress.redis.data[f"{ingress.prefix}:offset"] == 102


async def test_click_progress_is_not_a_delivery_acknowledgement():
    ingress, bot, http = setup(callback=True)
    http.status = 503
    with pytest.raises(ChatwootUnavailable):
        await ingress.poll_once()
    bot.answer_callback_query.assert_awaited_once()
    assert f"{ingress.prefix}:offset" not in ingress.redis.data
    http.status = 200
    await ingress.poll_once()
    assert ingress.redis.data[f"{ingress.prefix}:offset"] == 102
    assert bot.answer_callback_query.await_count == 2


async def test_already_forwarded_click_does_not_repeat_progress_or_delivery():
    ingress, bot, http = setup(callback=True)
    await ingress.poll_once()
    await ingress.poll_once()
    assert len(http.calls) == 1
    bot.answer_callback_query.assert_awaited_once()


async def test_callback_progress_timeout_does_not_block_forward(caplog):
    ingress, bot, http = setup(callback=True)
    bot.answer_callback_query.side_effect = TimeoutError("private exception content")
    await ingress.poll_once()
    assert len(http.calls) == 1
    assert ingress.redis.data[f"{ingress.prefix}:offset"] == 102
    assert "private exception content" not in caplog.text


async def test_expired_callback_does_not_replay_click(caplog):
    ingress, bot, _ = setup(callback=True)
    bot.answer_callback_query.side_effect = TelegramBadRequest(
        method=AnswerCallbackQuery(callback_query_id="fixture"), message="private exception content"
    )
    await ingress.poll_once()
    assert ingress.redis.data[f"{ingress.prefix}:offset"] == 102
    assert "private exception content" not in caplog.text


async def test_lease_loss_propagates_and_stops_owner(monkeypatch):
    monkeypatch.setattr("app.chatwoot.telegram_ingress.asyncio.sleep", AsyncMock())
    lock = SimpleNamespace(extend=AsyncMock(side_effect=RuntimeError("lease lost")))
    with pytest.raises(RuntimeError):
        await keep_lease(lock)


def test_nested_failures_log_classes_only():
    error = ExceptionGroup("private payload", [
        ExceptionGroup("private URL", [ChatwootUnavailable("private credentials")]),
        TimeoutError("private token"),
    ])
    assert error_kinds(error) == "ChatwootUnavailable,TimeoutError"


def test_ingress_env_contains_only_transport_credentials(tmp_path, monkeypatch, capsys):
    bot, agent, cw, ingress = [tmp_path / name for name in ("bot", "agent", "cw", "ingress")]
    bot.write_text("TELEGRAM_BOT_TOKEN=42:fixture\nYANDEX_AI_API_KEY=never-copy\n")
    agent.write_text("TELEGRAM_PROXY_URL=socks5://user:private@localhost:1080\nCHATWOOT_READ_TOKEN=no\n")
    cw.write_text("TELEGRAM_UPDATE_TRANSPORT=polling\n")
    for key, path in [("BOT", bot), ("AGENT", agent), ("CW", cw), ("INGRESS", ingress)]:
        monkeypatch.setattr(activate, key, path)
    activate.prepare_ingress()
    values = activate.env(ingress)
    assert set(values) == {"TELEGRAM_UPDATE_TRANSPORT", "TELEGRAM_BOT_TOKEN", "TELEGRAM_PROXY_URL",
                           "CHATWOOT_BASE_URL", "TELEGRAM_INGRESS_REDIS_URL"}
    assert ingress.stat().st_mode & 0o777 == 0o600
    assert "private" not in capsys.readouterr().out
