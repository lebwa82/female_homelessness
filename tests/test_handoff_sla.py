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
    sla = HandoffSla(AsyncMock(), AsyncMock(), account_id=3)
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
    sla = HandoffSla(index, api, account_id=3)
    start = FRIDAY.replace(hour=19, minute=55)
    monday = FRIDAY + timedelta(days=3)
    due = monday + timedelta(minutes=5)
    assert handoff_deadline(start) == due
    await sla.start(1, start, 20)
    assert await sla.check(FRIDAY + timedelta(days=1)) == 0
    sla = HandoffSla(index, api, account_id=3)
    await sla.start(1, monday, 21)
    assert await sla.counts(monday) == (1, 0)
    assert await sla.check(due - timedelta(seconds=1)) == 0
    assert await sla.check(due) == 1
    api.get_messages.assert_awaited_once_with(1, after_id=20)


async def test_closing_boundary_is_quiet_and_weekend_reply_cancels_alert():
    sla = HandoffSla(MemoryIndex(), AsyncMock(), account_id=3)
    end = FRIDAY.replace(hour=20)
    await sla.start(1, end - timedelta(minutes=10), 20)
    assert await sla.check(end) == 0
    await sla.discard(1, 21)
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
        self.hash[member] = str(value)

    async def hget(self, key, member):
        return self.hash.get(member)

    def hdel(self, key, member):
        del self.hash[member]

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
    sla = HandoffSla(index, api, account_id=3)
    await sla.start(1, FRIDAY, 40)
    await sla.start(1, DUE, 41)
    await sla.discard(1, 39)
    assert await sla.counts(FRIDAY) == (1, 0)
    assert await sla.check(DUE - timedelta(seconds=1)) == 0
    api.get_messages.assert_not_awaited()
    assert await sla.check(DUE) == 1
    api.get_messages.assert_awaited_once_with(1, after_id=40)
    note = api.add_private_note.await_args
    assert "mention://team/8/queue" in note.args[1]
    history.append({"content_attributes": {"bot_event_key": note.kwargs["event_key"]}})
    sla = HandoffSla(index, api, account_id=3)
    assert await sla.check(DUE) == 0
    assert await sla.counts(DUE) == (1, 1)
    history.append(reply)
    assert await sla.check(DUE) == 0
    assert await sla.counts(DUE) == (0, 0)
    api.add_private_note.assert_awaited_once()
    await sla.start(1, DUE, 43)
    await sla.discard(1, 44)
    assert await sla.counts(DUE) == (0, 0)


async def test_failed_checks_are_retried_without_blocking_others():
    index, api = MemoryIndex(), AsyncMock()
    api.get_messages.side_effect = [
        TimeoutError(), [{"id": 12, "message_type": "outgoing", "sender": {"type": "user", "id": 2}}],
        [],
    ]
    api.get_conversation.return_value = {}
    sla = HandoffSla(index, api, account_id=1)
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
    sla = HandoffSla(index, api, account_id=1)
    await sla.start(1, FRIDAY, 10)
    with pytest.raises(RuntimeError):
        await sla.check(DUE)
    assert await sla.check(DUE) == 0
    assert await sla.counts(DUE) == (1, 1)
    api.add_private_note.assert_awaited_once()
