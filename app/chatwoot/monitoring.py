"""Sample infrastructure independently of the SLA worker and HTTP scrapes."""

import asyncio
import logging
import time
from datetime import UTC, datetime

from prometheus_client import Gauge

from app.chatwoot.handoff_sla import on_shift
from app.chatwoot.telegram_healthcheck import LEASE_SECONDS

logger = logging.getLogger(__name__)


class Monitor:
    def __init__(self, queue, registry, *, telegram_id=0, sla=None, delivery=None):
        self.queue = queue
        self.telegram_id = telegram_id
        self.sla = sla
        self.delivery = delivery

        def gauge(name, description):
            return Gauge(f"nevidimy_{name}", description, registry=registry)

        self.healthy = gauge("monitor_queue_healthy", "Redis and all event workers healthy.")
        self.oldest = gauge("monitor_oldest_event_seconds", "Age of oldest unacknowledged event.")
        if telegram_id:
            self.telegram = gauge("monitor_telegram_healthy", "Fresh Telegram poll heartbeat.")
        if delivery:
            self.delivery_total = gauge("monitor_delivery_due_24h", "Delivery deadlines in 24h.")
            self.delivery_missed = gauge("monitor_delivery_missed_24h", "Deadlines missed in 24h.")
            self.delivery_recent = gauge("monitor_delivery_missed_5m", "Deadlines missed in 5m.")
            self.unconfirmed = gauge("monitor_handoff_unconfirmed",
                                     "Telegram handoffs without Chatwoot confirmation after 60s.")
        if sla:
            self.pending = gauge("handoff_pending", "Handoff timers awaiting reconciliation, including overdue.")
            self.overdue = gauge("handoff_overdue", "Overdue handoffs requiring attention during the duty shift.")
            self.success = gauge("monitor_last_success_timestamp_seconds",
                                 "Time of last successful handoff sweep.")

    async def sample(self):
        try:
            async with self.queue.redis.pipeline(transaction=False) as pipe:
                for key in self.queue.keys:
                    # Acknowledged entries are deleted in the same transaction as XACK.
                    pipe.xrange(key, count=1)
                if self.telegram_id:
                    pipe.get(f"women-help:telegram-ingress:{self.telegram_id}:last_poll")
                rows = await pipe.execute()
            now = time.time()
            if self.telegram_id:
                stamp = rows.pop()
                self.telegram.set(int(bool(stamp) and 0 <= now - int(stamp) < LEASE_SECONDS))
            earliest = min((int(row[0][0].split("-", 1)[0]) / 1000 for row in rows if row),
                           default=now)
            self.oldest.set(max(0, now - earliest))
            self.healthy.set(int(await self.queue.healthy()))
        except Exception:
            self.healthy.set(0)
            if self.telegram_id:
                self.telegram.set(0)
            raise

    async def sweep(self):
        now = datetime.now(UTC)
        if self.delivery:
            pending, total, missed, recent = await self.delivery.statistics(now)
            self.unconfirmed.set(pending)
            self.delivery_total.set(total)
            self.delivery_missed.set(missed)
            self.delivery_recent.set(recent)
        await self.sla.check(now)
        pending, overdue = await self.sla.counts(now)
        self.pending.set(pending)
        self.overdue.set(overdue if on_shift(now) else 0)
        self.success.set(time.time())


async def periodic(operation):
    while True:
        try:
            await operation()
        except Exception as exc:  # noqa: BLE001 - retry without exposing payloads
            logger.warning("monitor %s failed: %s", operation.__name__, type(exc).__name__)
        await asyncio.sleep(30)
