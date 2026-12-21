from unittest.mock import AsyncMock, MagicMock

import pytest
from prometheus_client import CollectorRegistry

from app.chatwoot.monitoring import Monitor


async def test_live_queue_age_and_stale_poll(monkeypatch):
    queue = MagicMock(keys=["one", "two"], healthy=AsyncMock(return_value=True))
    pipe = MagicMock()
    queue.redis.pipeline.return_value.__aenter__.return_value = pipe
    pipe.execute = AsyncMock(return_value=[[("900000-0", {})], [("995000-1", {})], "800"])
    registry = CollectorRegistry()
    monitor = Monitor(queue, registry, telegram_id=12)
    monkeypatch.setattr("app.chatwoot.monitoring.time.time", lambda: 1000)
    await monitor.sample()
    read = registry.get_sample_value
    assert read("nevidimy_monitor_oldest_event_seconds") == 100
    assert read("nevidimy_monitor_telegram_healthy") == 0
    assert read("nevidimy_monitor_queue_healthy") == 1
    pipe.execute.return_value = [[], [], "999"]
    await monitor.sample()
    assert read("nevidimy_monitor_oldest_event_seconds") == 0
    assert read("nevidimy_monitor_telegram_healthy") == 1
    pipe.execute.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        await monitor.sample()
    assert read("nevidimy_monitor_queue_healthy") == 0


async def test_failed_sweep_does_not_refresh_success(monkeypatch):
    monkeypatch.setattr("app.chatwoot.monitoring.on_shift", lambda _: True)
    registry = CollectorRegistry()
    sla = AsyncMock()
    sla.counts.return_value = (4, 2)
    monitor = Monitor(None, registry, sla=sla)
    await monitor.sweep()
    read = registry.get_sample_value
    assert read("nevidimy_handoff_pending") == 4
    assert read("nevidimy_handoff_overdue") == 2
    stamp = read("nevidimy_monitor_last_success_timestamp_seconds")
    assert stamp > 0
    sla.check.side_effect = RuntimeError()
    with pytest.raises(RuntimeError):
        await monitor.sweep()
    assert read("nevidimy_monitor_last_success_timestamp_seconds") == stamp
