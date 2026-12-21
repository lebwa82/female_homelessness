from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from dataclasses import dataclass, field
from time import time
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.chatwoot.app import AgentBotWebhook
from app.chatwoot.contracts import ConversationChanged


@dataclass
class FakeRequest:
    body: bytes
    headers: dict[str, str]

    async def read(self) -> bytes:
        return self.body


@dataclass
class RecordingService:
    events: list[object] = field(default_factory=list)

    async def process(self, event: object) -> bool:
        self.events.append(event)
        return True


def _signed_request(
    payload: dict[str, Any], *, secret: str, delivery: str = "delivery-1"
) -> FakeRequest:
    body = json.dumps(payload, separators=(",", ":")).encode()
    timestamp = str(int(time()))
    signature = (
        "sha256="
        + hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    )
    return FakeRequest(
        body=body,
        headers={
            "X-Chatwoot-Signature": signature,
            "X-Chatwoot-Timestamp": timestamp,
            "X-Chatwoot-Delivery": delivery,
        },
    )


def _payload() -> dict[str, object]:
    return {
        "event": "message_created",
        "id": 41,
        "content": "test input",
        "message_type": "incoming",
        "private": False,
        "conversation": {"id": 23},
        "sender": {"id": 7},
        "inbox": {"id": 3},
    }


@pytest.mark.asyncio
async def test_signed_event_is_acknowledged_and_processed_once() -> None:
    service = RecordingService()
    webhook = AgentBotWebhook(
        service, route_secret="test-route-secret", signature_secret="test-hmac-secret"
    )
    request = _signed_request(_payload(), secret="test-hmac-secret")

    first = await webhook.handle(request)
    second = await webhook.handle(request)
    await asyncio.sleep(0)

    assert first.status == 204
    assert second.status == 204
    assert len(service.events) == 1


@pytest.mark.asyncio
async def test_bad_signature_is_rejected_without_starting_work() -> None:
    service = RecordingService()
    webhook = AgentBotWebhook(
        service, route_secret="test-route-secret", signature_secret="test-hmac-secret"
    )
    request = _signed_request(_payload(), secret="test-hmac-secret")
    request.headers["X-Chatwoot-Signature"] = "sha256=invalid"

    response = await webhook.handle(request)
    await asyncio.sleep(0)

    assert response.status == 401
    assert service.events == []


@pytest.mark.asyncio
async def test_legacy_unsigned_delivery_uses_message_identity_for_deduplication() -> None:
    service = RecordingService()
    webhook = AgentBotWebhook(service, route_secret="test-route-secret")
    raw_body = json.dumps(_payload(), separators=(",", ":")).encode()
    request = FakeRequest(body=raw_body, headers={})

    first = await webhook.handle(request)
    second = await webhook.handle(request)
    await asyncio.sleep(0)

    assert first.status == 204
    assert second.status == 204
    assert len(service.events) == 1


@pytest.mark.asyncio
async def test_partial_signature_headers_are_rejected() -> None:
    service = RecordingService()
    webhook = AgentBotWebhook(service, route_secret="test-route-secret")
    request = FakeRequest(
        body=json.dumps(_payload(), separators=(",", ":")).encode(),
        headers={"X-Chatwoot-Signature": "sha256=not-a-real-signature"},
    )

    response = await webhook.handle(request)
    await asyncio.sleep(0)

    assert response.status == 401
    assert service.events == []


@pytest.mark.asyncio
async def test_signed_mode_rejects_unsigned_legacy_delivery() -> None:
    service = RecordingService()
    webhook = AgentBotWebhook(
        service, route_secret="test-route-secret", signature_secret="test-hmac-secret"
    )
    request = FakeRequest(body=json.dumps(_payload(), separators=(",", ":")).encode(), headers={})

    response = await webhook.handle(request)
    await asyncio.sleep(0)

    assert response.status == 401
    assert service.events == []


@pytest.mark.asyncio
async def test_non_message_event_is_safely_ignored() -> None:
    service = RecordingService()
    webhook = AgentBotWebhook(
        service, route_secret="test-route-secret", signature_secret="test-hmac-secret"
    )
    request = _signed_request({"event": "conversation_updated"}, secret="test-hmac-secret")

    response = await webhook.handle(request)
    await asyncio.sleep(0)

    assert response.status == 204
    assert service.events == []


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["conversation_updated", "conversation_status_changed"])
async def test_signed_assignment_event_reaches_owner_synchronization(name: str) -> None:
    service = RecordingService()
    webhook = AgentBotWebhook(service, route_secret="route", signature_secret="signature")
    request = _signed_request({"event": name, "id": 23}, secret="signature")
    assert (await webhook.handle(request)).status == 204
    assert (await webhook.handle(request)).status == 204
    await asyncio.sleep(0)
    assert service.events == [ConversationChanged(23)]


async def test_each_actionable_delivery_status_is_processed_once_in_legacy_mode():
    service = RecordingService()
    webhook = AgentBotWebhook(service, route_secret="route")
    for status in ("sent", "failed", "delivered", "read", "read"):
        payload = {**_payload(), "event": "message_updated", "message_type": "outgoing",
                   "status": status}
        await webhook.handle(FakeRequest(json.dumps(payload).encode(), {}))
    await webhook.shutdown(None)
    assert [e.status for e in service.events] == ["failed", "delivered", "read"]


async def test_failed_delivery_is_not_marked_as_success_and_can_be_redelivered(monkeypatch):
    from unittest.mock import AsyncMock

    service = RecordingService()
    service.process = AsyncMock(side_effect=RuntimeError("unavailable"))
    monkeypatch.setattr("app.chatwoot.app.asyncio.sleep", AsyncMock())
    webhook = AgentBotWebhook(service, route_secret="route")
    request = FakeRequest(json.dumps(_payload()).encode(), {})
    await webhook.handle(request)
    await webhook.shutdown(None)
    assert service.process.await_count == 3
    assert not webhook._inflight and not webhook._deliveries
    service.process.side_effect = None
    await webhook.handle(request)
    await webhook.shutdown(None)
    assert service.process.await_count == 4
    await webhook.handle(request)
    assert service.process.await_count == 4


async def test_completed_delivery_cache_is_bounded():
    webhook = AgentBotWebhook(RecordingService(), route_secret="route")
    for number in range(2050):
        await webhook._process(object(), str(number))
    assert len(webhook._deliveries) == 2048
    assert "0" not in webhook._deliveries and "2049" in webhook._deliveries


async def test_shutdown_drains_inflight_work():
    from unittest.mock import AsyncMock

    service = RecordingService()
    finished = asyncio.Event()

    async def process(event):
        await asyncio.sleep(0)
        finished.set()

    service.process = AsyncMock(side_effect=process)
    webhook = AgentBotWebhook(service, route_secret="route")
    await webhook.handle(FakeRequest(json.dumps(_payload()).encode(), {}))
    await webhook.shutdown(None)
    assert finished.is_set()
    assert not webhook._inflight



@pytest.mark.asyncio
async def test_handoff_confirmation_requires_authenticated_telegram_callback():
    delivery, queue = AsyncMock(), AsyncMock()
    webhook = AgentBotWebhook(RecordingService(), route_secret="route", signature_secret="key",
                              event_queue=queue, telegram_handoff=delivery)
    payload = dict(_payload(), conversation={"id": 23, "channel": "Channel::Telegram"},
                   content_attributes={"nevidimy_telegram_callback_data": "human",
                                       "nevidimy_handoff_update_id": 101})
    assert (await webhook.handle(_signed_request(payload, secret="wrong"))).status == 401
    delivery.confirm.assert_not_awaited()
    assert (await webhook.handle(_signed_request(payload, secret="key"))).status == 204
    delivery.confirm.assert_awaited_once_with(101, 23, 41)
    queue.enqueue.assert_awaited_once()


async def test_repeat_handoff_enqueues_even_when_history_times_out():
    from contextlib import nullcontext
    from datetime import datetime
    from unittest.mock import MagicMock

    from app.chatwoot.handoff_sla import MSK, HandoffSla, TelegramHandoff

    click = datetime(2026, 12, 14, 11, tzinfo=MSK)
    redis, api, queue = AsyncMock(), AsyncMock(), AsyncMock()
    redis.lock = MagicMock(return_value=nullcontext())
    redis.pipeline = MagicMock(return_value=nullcontext(MagicMock(execute=AsyncMock())))
    redis.zscore.side_effect = [click.timestamp(), click.timestamp() + 300]
    redis.hget.return_value = "40"
    api.get_messages.side_effect = TimeoutError()
    sla = HandoffSla(redis, api, account_id=3, coordinator_id=77)
    delivery = TelegramHandoff(sla, 7, clock=lambda: click)
    webhook = AgentBotWebhook(RecordingService(), route_secret="route", signature_secret="key",
                              event_queue=queue, telegram_handoff=delivery)
    payload = dict(_payload(), conversation={"id": 23, "channel": "Channel::Telegram"},
                   content_attributes={"nevidimy_telegram_callback_data": "human",
                                       "nevidimy_handoff_update_id": 101})
    assert (await webhook.handle(_signed_request(payload, secret="key"))).status == 204
    queue.enqueue.assert_awaited_once()
    api.get_messages.assert_not_awaited()
    redis.hsetnx.assert_awaited_once_with(f"{sla.due}:repeat:23", "41", click.timestamp() + 600)
