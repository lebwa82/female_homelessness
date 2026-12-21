"""First public staff reply deadlines, indexed by account and conversation."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.chatwoot.contracts import parse_staff_message

MSK = ZoneInfo("Europe/Moscow")


def on_shift(now: datetime) -> bool:
    local = now.astimezone(MSK)
    return local.weekday() < 5 and 10 <= local.hour < 20


def handoff_deadline(now: datetime) -> datetime | None:
    """Only on-shift calls start a timer. Carry unused minutes to the next shift."""
    if now.utcoffset() is None:
        raise ValueError("handoff time must include a timezone")
    local = now.astimezone(MSK)
    if not on_shift(local):
        return None
    closing = local.replace(hour=20, minute=0, second=0, microsecond=0)
    due = local + timedelta(minutes=10)
    if due <= closing:
        return due
    opening = closing.replace(hour=10) + timedelta(days=1)
    while opening.weekday() >= 5:
        opening += timedelta(days=1)
    return opening + (due - closing)


def _public_reply(message: dict, conversation_id: int, after: int) -> bool:
    if message.get("private") or message.get("status") == "failed":
        return False
    staff = parse_staff_message({
        **message,
        "event": "message_created",
        "conversation": {"id": conversation_id},
        "message_type": "outgoing" if message.get("message_type") == 1
        else message.get("message_type"),
    })
    return staff is not None and staff.message_id > after


class HandoffSla:
    def __init__(self, redis, client, *, account_id: int, coordinator_id: int):
        self.coordinator_id = coordinator_id
        self.redis = redis
        self.client = client
        self.due = f"women-help:handoff-sla:{account_id}"
        self.starts = f"{self.due}:messages"

    def _lock(self, conversation_id: int):
        return self.redis.lock(f"{self.due}:lock:{conversation_id}", timeout=120, blocking_timeout=5)

    async def start(self, conversation_id: int, now: datetime, message_id: int) -> None:
        deadline = handoff_deadline(now)
        if deadline is None:
            return
        async with self._lock(conversation_id):
            previous = await self.redis.zscore(self.due, str(conversation_id))
            if previous is not None:
                # Keep every click until history tells us which one followed a reply.
                first = int(await self.redis.hget(self.starts, str(conversation_id)))
                if message_id > first:
                    await self.redis.hsetnx(
                        f"{self.due}:repeat:{conversation_id}", str(message_id), deadline.timestamp()
                    )
                return
            async with self.redis.pipeline() as pipe:
                pipe.hset(self.starts, str(conversation_id), message_id)
                pipe.zadd(self.due, {str(conversation_id): deadline.timestamp()})
                await pipe.execute()

    async def _after_reply(self, conversation_id: int, reply_id: int) -> tuple[int, float] | None:
        """Keep the first unanswered click after the latest successful staff reply."""
        key = f"{self.due}:repeat:{conversation_id}"
        member = str(conversation_id)
        async with self._lock(conversation_id):
            repeats = await self.redis.hgetall(key)
            remaining = sorted(
                (int(mid), float(deadline)) for mid, deadline in repeats.items()
                if int(mid) > reply_id
            )
            async with self.redis.pipeline() as pipe:
                pipe.delete(key)
                if remaining:
                    first, deadline = remaining[0]
                    pipe.hset(self.starts, member, first)
                    pipe.zadd(self.due, {member: deadline})
                    for mid, due in remaining[1:]:
                        pipe.hset(key, str(mid), due)
                else:
                    pipe.hdel(self.starts, member)
                    pipe.zrem(self.due, member)
                await pipe.execute()
            return remaining[0] if remaining else None

    async def counts(self, now: datetime) -> tuple[int, int]:
        """Return all outstanding handoffs and the overdue subset."""
        async with self.redis.pipeline() as pipe:
            pipe.zcard(self.due)
            pipe.zcount(self.due, "-inf", now.timestamp())
            pending, overdue = await pipe.execute()
        return pending, overdue

    async def check(self, now: datetime) -> int:
        if not on_shift(now):
            return 0
        sent = failures = 0
        for member in await self.redis.zrangebyscore(self.due, "-inf", now.timestamp()):
            try:
                conversation_id = int(member)
                # Serialize sweepers without blocking clicks during Chatwoot I/O.
                async with self.redis.lock(
                    f"{self.due}:sweep:{conversation_id}", timeout=120, blocking_timeout=5
                ):
                    sent += await self._check_one(conversation_id, now)
            except Exception:  # noqa: BLE001 - isolate conversations and report partial failure
                # A failed read or ambiguous write stays indexed for the next sweep.
                failures += 1
        if failures:
            raise RuntimeError(f"handoff checks failed: {failures}")
        return sent

    async def _check_one(self, conversation_id: int, now: datetime) -> int:
        # A reply and a new request may have arrived since the initial range query.
        due = await self.redis.zscore(self.due, str(conversation_id))
        if due is None or due > now.timestamp():
            return 0
        first = int(await self.redis.hget(self.starts, str(conversation_id)))
        messages = await self.client.get_messages(conversation_id, after_id=first)
        # A created message may later fail delivery. Reconcile its current status here.
        replies = [m["id"] for m in messages if _public_reply(m, conversation_id, first)]
        if replies:
            pending = await self._after_reply(conversation_id, max(replies))
            if pending is None or pending[1] > now.timestamp():
                return 0
            first = pending[0]

        key = f"handoff-sla:{conversation_id}:{first}"
        if any((m.get("content_attributes") or {}).get("bot_event_key") == key for m in messages):
            return 0
        mention = f"[Координатор](mention://user/{self.coordinator_id}/staff) "
        await self.client.add_private_note(
            conversation_id,
            mention + "Прошло 10 рабочих минут без ответа специалистки. "
            "Пожалуйста, ответьте в чате.",
            event_key=key,
        )
        return 1


DELIVERY_SECONDS = 60


class TelegramHandoff:
    """Match the signed Chatwoot creation event to the original polling timestamp."""

    def __init__(self, sla: HandoffSla, bot_id: int, *, clock=lambda: datetime.now(UTC)):
        self.clock = clock
        self.sla = sla
        self.key = f"women-help:telegram-ingress:{bot_id}:handoff-delivery"

    async def confirm(self, update_id: object, conversation_id: int, message_id: int):
        if type(update_id) is not int or update_id < 0:
            return
        received = self.clock().timestamp()
        stamp = await self.sla.redis.zscore(self.key, str(update_id))
        if stamp is None:
            return
        await self.sla.start(conversation_id, datetime.fromtimestamp(stamp, UTC), message_id)
        # Keep the original deadline as the score. A late acknowledgement
        # must not erase a violation between scrapes or count a second event.
        deadline = stamp + DELIVERY_SECONDS
        outcome = "timely" if received <= deadline else "late"
        async with self.sla.redis.pipeline() as pipe:
            pipe.zadd(f"{self.key}:{outcome}", {str(update_id): deadline}, nx=True)
            pipe.zrem(self.key, str(update_id))
            await pipe.execute()

    async def statistics(self, now: datetime) -> tuple[int, int, int, int]:
        """Open overdue, deadlines in 24h, missed in 24h, missed in 5m."""
        end = now.timestamp()
        cutoff = end - 86400
        # Exclusive upper bounds: exactly 60 seconds is still compliant.
        async with self.sla.redis.pipeline() as pipe:
            pipe.zremrangebyscore(self.key, "-inf", end - 7 * 86400)
            for outcome in ("timely", "late"):
                pipe.zremrangebyscore(f"{self.key}:{outcome}", "-inf", f"({cutoff}")
            pipe.zcount(self.key, "-inf", f"({end - DELIVERY_SECONDS}")
            pipe.zcount(self.key, cutoff - DELIVERY_SECONDS, f"({end - DELIVERY_SECONDS}")
            pipe.zcount(self.key, end - 300 - DELIVERY_SECONDS, f"({end - DELIVERY_SECONDS}")
            pipe.zcount(f"{self.key}:timely", cutoff, f"({end}")
            pipe.zcount(f"{self.key}:late", cutoff, f"({end}")
            pipe.zcount(f"{self.key}:late", end - 300, f"({end}")
            *_, pending, unresolved, recent, timely, late, recent_late = await pipe.execute()
        missed = unresolved + late
        return pending, timely + missed, missed, recent + recent_late
