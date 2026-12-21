from contextlib import nullcontext
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.chatwoot.handoff_sla import MSK, HandoffSla, TelegramHandoff, handoff_deadline

FRIDAY = datetime(2026, 12, 11, 10, tzinfo=MSK)
DUE = FRIDAY + timedelta(minutes=10)


@pytest.mark.parametrize("start", ["11 09:59", "11 20:00", "12 14:00", "13 12:00"])
async def test_off_shift_only_acknowledges_delivery(start):
    stamp = datetime.fromisoformat("2026-12-" + start + "+03:00")
    sla = HandoffSla(AsyncMock(), AsyncMock(), account_id=3, coordinator_id=77)
    delivery = TelegramHandoff(sla, 7)
    pipe = MagicMock(execute=AsyncMock())
    sla.redis.pipeline = MagicMock(return_value=nullcontext(pipe))
    sla.redis.zscore.return_value = stamp.timestamp()
    await delivery.confirm(101, 42, 30)
    pipe.zrem.assert_called_once_with(delivery.key, "101")
    sla.redis.lock.assert_not_called()
    sla.client.add_private_note.assert_not_awaited()


async def test_weekend_preserves_deadline_and_repeat_does_not_reset_it():
    index, api = MemoryIndex(), AsyncMock()
    api.get_messages.return_value = []
    api.get_conversation.return_value = {}
    sla = HandoffSla(index, api, account_id=3, coordinator_id=77)
    start = FRIDAY.replace(hour=19, minute=55)
    monday = FRIDAY + timedelta(days=3)
    due = monday + timedelta(minutes=5)
    assert handoff_deadline(start) == due
    await sla.start(1, start, 20)
    assert await sla.check(FRIDAY + timedelta(days=1)) == 0
    sla = HandoffSla(index, api, account_id=3, coordinator_id=77)
    await sla.start(1, monday, 21)
    assert await sla.counts(monday) == (1, 0)
    assert await sla.check(due - timedelta(seconds=1)) == 0
    assert await sla.check(due) == 1
    assert api.get_messages.await_count == 1
    api.get_messages.assert_awaited_with(1, after_id=20)


async def test_closing_boundary_is_quiet_and_weekend_reply_cancels_alert():
    sla = HandoffSla(MemoryIndex(), AsyncMock(), account_id=3, coordinator_id=77)
    end = FRIDAY.replace(hour=20)
    await sla.start(1, end - timedelta(minutes=10), 20)
    assert await sla.check(end) == 0
    sla.client.get_messages.return_value = [
        {"id": 21, "message_type": 1, "sender": {"type": "user", "id": 7}},
    ]
    assert await sla.check(FRIDAY + timedelta(days=3)) == 0
    sla.client.add_private_note.assert_not_awaited()


def test_weekday_carry_preserves_seconds():
    monday = FRIDAY + timedelta(days=3)
    assert handoff_deadline(monday.replace(hour=19, minute=59, second=30)) == (
        monday + timedelta(days=1, minutes=9, seconds=30)
    )


async def test_delivery_matches_original_timestamp_not_callback_processing_time():
    sla = AsyncMock()
    delivery = TelegramHandoff(sla, 7)
    pipe = MagicMock(execute=AsyncMock())
    sla.redis.pipeline = MagicMock(return_value=nullcontext(pipe))
    sla.redis.zscore.return_value = FRIDAY.timestamp()
    await delivery.confirm(101, 42, 30)
    sla.start.assert_awaited_once_with(42, FRIDAY, 30)
    pipe.zrem.assert_called_once_with(delivery.key, "101")
    pipe.execute.assert_awaited_once()


@pytest.mark.parametrize(("seconds", "result"), [(59, "timely"), (60, "timely"), (61, "late")])
async def test_delivery_deadline_does_not_depend_on_polling(seconds, result):
    sla = AsyncMock()
    pipe = MagicMock(execute=AsyncMock())
    sla.redis.pipeline = MagicMock(return_value=nullcontext(pipe))
    sla.redis.zscore.return_value = FRIDAY.timestamp()
    delivery = TelegramHandoff(sla, 7, clock=lambda: FRIDAY + timedelta(seconds=seconds))
    await delivery.confirm(101, 42, 30)
    pipe.zadd.assert_called_once_with(
        f"{delivery.key}:{result}", {"101": FRIDAY.timestamp() + 60}, nx=True,
    )
    pipe.zrem.assert_called_once_with(delivery.key, "101")
    pipe.execute.assert_awaited_once()



class MemoryIndex:
    def __init__(self):
        self.hash = {}
        self.due = {}

    def lock(self, *args, **kwargs):
        return nullcontext()

    def pipeline(self):
        return nullcontext(self)

    def hset(self, key, member, value):
        self.hash.setdefault(key, {})[member] = str(value)

    async def hsetnx(self, key, member, value):
        self.hash.setdefault(key, {}).setdefault(member, str(value))

    async def hgetall(self, key):
        return self.hash.get(key, {}).copy()

    def delete(self, key):
        self.hash.pop(key, None)

    async def hget(self, key, member):
        return self.hash.get(key, {}).get(member)

    def hdel(self, key, member):
        del self.hash[key][member]

    def zadd(self, key, mapping):
        self.due.update(mapping)

    def zrem(self, key, member):
        del self.due[member]

    async def zscore(self, key, member):
        return self.due.get(member)

    async def zrangebyscore(self, key, low, high):
        return [k for k, score in self.due.items() if score <= high]

    def zcard(self, key):
        self.size = len(self.due)

    def zcount(self, key, low, high):
        self.overdue = sum(score <= high for score in self.due.values())

    async def execute(self):
        return getattr(self, "size", None), getattr(self, "overdue", None)


async def test_handoff_restart_and_history_reconciliation():
    index, api = MemoryIndex(), AsyncMock()
    api.get_conversation.return_value = {"meta": {"team": {"id": 8}}}
    reply = {"id": 42, "message_type": 1, "sender": {"type": "user", "id": 7}}
    history = [
        {**reply, "id": 39},
        {**reply, "private": True},
        {**reply, "sender": {"type": "agent_bot", "id": 7}},
        {**reply, "status": "failed"},
    ]
    api.get_messages.return_value = history
    sla = HandoffSla(index, api, account_id=3, coordinator_id=77)
    await sla.start(1, FRIDAY, 40)
    await sla.start(1, FRIDAY, 40)
    assert await sla.counts(FRIDAY) == (1, 0)
    assert await sla.check(DUE - timedelta(seconds=1)) == 0
    api.get_messages.assert_not_awaited()
    assert await sla.check(DUE) == 1
    api.get_messages.assert_awaited_once_with(1, after_id=40)
    note = api.add_private_note.await_args
    assert "mention://user/77/staff" in note.args[1]
    history.append({"content_attributes": {"bot_event_key": note.kwargs["event_key"]}})
    sla = HandoffSla(index, api, account_id=3, coordinator_id=77)
    assert await sla.check(DUE) == 0
    assert await sla.counts(DUE) == (1, 1)
    history.append(reply)
    assert await sla.check(DUE) == 0
    assert await sla.counts(DUE) == (0, 0)
    api.add_private_note.assert_awaited_once()
    await sla.start(1, DUE, 43)
    history.append({**reply, "id": 44})
    assert await sla.check(DUE + timedelta(minutes=10)) == 0
    assert await sla.counts(DUE) == (0, 0)


async def test_failed_checks_are_retried_without_blocking_others():
    index, api = MemoryIndex(), AsyncMock()
    api.get_messages.side_effect = [
        TimeoutError(), [{"id": 12, "message_type": "outgoing", "sender": {"type": "user", "id": 2}}],
        [],
    ]
    api.get_conversation.return_value = {}
    sla = HandoffSla(index, api, account_id=1, coordinator_id=77)
    await sla.start(1, FRIDAY, 10)
    await sla.start(2, FRIDAY, 11)
    with pytest.raises(RuntimeError, match="failed: 1"):
        await sla.check(DUE)
    api.add_private_note.assert_not_awaited()
    assert await sla.counts(DUE) == (1, 1)
    assert await sla.check(DUE) == 1
    assert api.add_private_note.await_args.args[0] == 1


async def test_lost_note_ack_is_reconciled_before_retry():
    index, api = MemoryIndex(), AsyncMock()
    api.get_messages.return_value = []
    api.get_conversation.return_value = {"team_id": 12}

    async def lost_ack(conversation_id, content, *, event_key):
        api.get_messages.return_value.append({"content_attributes": {"bot_event_key": event_key}})
        raise TimeoutError

    api.add_private_note.side_effect = lost_ack
    sla = HandoffSla(index, api, account_id=1, coordinator_id=77)
    await sla.start(1, FRIDAY, 10)
    with pytest.raises(RuntimeError):
        await sla.check(DUE)
    assert await sla.check(DUE) == 0
    assert await sla.counts(DUE) == (1, 1)
    api.add_private_note.assert_awaited_once()


async def test_failed_reply_keeps_deadline_and_mentions_coordinator_without_team():
    api = AsyncMock()
    sla = HandoffSla(MemoryIndex(), api, account_id=3, coordinator_id=77)
    await sla.start(1, FRIDAY, 10)
    api.get_messages.return_value = [
        {"id": 11, "message_type": 1, "sender": {"type": "user", "id": 7}, "status": "failed"},
    ]
    await sla.start(1, FRIDAY + timedelta(minutes=5), 12)
    assert await sla.check(DUE) == 1
    assert "mention://user/77/staff" in api.add_private_note.await_args.args[1]
    api.get_conversation.assert_not_awaited()


async def test_new_request_after_reply_gets_its_own_deadline():
    api = AsyncMock()
    sla = HandoffSla(MemoryIndex(), api, account_id=3, coordinator_id=77)
    await sla.start(1, FRIDAY, 10)
    api.get_messages.return_value = [
        {"id": 11, "message_type": 1, "sender": {"type": "user", "id": 7}, "status": "sent"},
    ]
    await sla.start(1, FRIDAY + timedelta(minutes=5), 12)
    assert await sla.check(DUE) == 0
    assert await sla.check(DUE + timedelta(minutes=5)) == 1


@pytest.mark.parametrize("missing", [
    "chatwoot_monitor_telegram_id", "chatwoot_sla_coordinator_id", "chatwoot_webhook_hmac_secret",
])
def test_sla_requires_complete_backend_configuration(missing):
    from app.config import Settings

    config = Settings(
        _env_file=None, chatwoot_base_url="https://example.org", chatwoot_account_id=3,
        chatwoot_read_token="read", chatwoot_bot_token="bot", chatwoot_webhook_secret="x" * 32,
        chatwoot_duty_team_id=8, chatwoot_handoff_sla_enabled=True,
        chatwoot_monitor_telegram_id=7, chatwoot_sla_coordinator_id=77,
        chatwoot_webhook_hmac_secret="secret",
    )
    assert config.chatwoot_configuration_error() is None
    setattr(config, missing, " " if missing.endswith("secret") else 0)
    assert missing.upper() in config.chatwoot_configuration_error()
    config.chatwoot_handoff_sla_enabled = False
    assert config.chatwoot_configuration_error() is None


async def test_repeat_history_timeout_preserves_first_unanswered_deadline_after_restart():
    index, api = MemoryIndex(), AsyncMock()
    sla = HandoffSla(index, api, account_id=3, coordinator_id=77)
    api.get_messages.side_effect = TimeoutError()
    for minutes, mid in [(0, 10), (1, 11), (4, 13), (6, 14), (7, 13)]:
        await sla.start(1, FRIDAY + timedelta(minutes=minutes), mid)
    api.get_messages.assert_not_awaited()
    with pytest.raises(RuntimeError, match="failed: 1"):
        await sla.check(DUE)
    sla = HandoffSla(index, api, account_id=3, coordinator_id=77)
    api.get_messages.side_effect = None
    api.get_messages.return_value = [
        {"id": 12, "message_type": 1, "sender": {"type": "user", "id": 7}},
    ]
    assert await sla.check(DUE + timedelta(minutes=3)) == 0
    assert await sla.check(DUE + timedelta(minutes=4)) == 1
    assert api.add_private_note.await_args.kwargs["event_key"] == "handoff-sla:1:13"
