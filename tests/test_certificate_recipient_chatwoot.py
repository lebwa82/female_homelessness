from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_chatwoot_fast_buttons import NeutralRouter
from test_chatwoot_service import FakeChatwoot, event, ordinary_evaluation

from app.chatwoot.contracts import StaffMessage, parse_message_created, parse_staff_message
from app.chatwoot.service import ChatwootAgentService
from app.scenario import AID_SCREENS, CERTIFICATES
from app.store import CertificateClaimResult, StoredCertificate

APPROVAL = "[women-help:certificate-recipient-approved]"
REVIEW = "certificate_recipient_review"


@pytest.fixture
def runtime():
    api = FakeChatwoot(messages=())
    api.conversation["custom_attributes"].update(
        ownership_version=3,
        workflow_state="certificate_preview",
        workflow_need="food_money",
        pending_aid_id="food_card",
        scenario={"screen": "s31", "variant": 0, "dynamic_certificates": True},
    )
    signal = AsyncMock(return_value="profile_name")
    gateway = SimpleNamespace(
        certificate_recipient_signal=signal,
        evaluate=AsyncMock(return_value=ordinary_evaluation()),
    )
    claim = AsyncMock(return_value=CertificateClaimResult("issued", StoredCertificate(
        aid_id="food_card",
        provider="Test provider",
        nominal_rubles=1000,
        activation_code="TEST-CODE",
        expires_at=datetime(2099, 1, 1, tzinfo=UTC),
        serial_number="TEST-SERIAL",
    )))
    service = ChatwootAgentService(
        api,
        duty_team_id=9,
        gateway=gateway,
        queue_router=NeutralRouter(),
        certificate_available=AsyncMock(return_value=frozenset({"food_card"})),
        certificate_claim=claim,
    )
    return api, service, signal, claim


def incoming(api, message_id, content, *, callback=False, first_name=None, provider="telegram"):
    attributes = {}
    if callback:
        attributes[f"nevidimy_{provider}_callback_data"] = content
    if first_name is not None:
        attributes[f"nevidimy_{provider}_first_name"] = first_name
    api.messages += ({
        "id": message_id,
        "message_type": "incoming",
        "private": False,
        "content": content,
        "content_attributes": attributes,
        "sender": {"id": 7, "type": "contact"},
        **({"source_id": f"vk:3:42:{message_id}"} if provider == "vk" else {}),
    },)
    return event(content, message_id)


def choice(api, label):
    return next(button.id for button in api.replies[-1]["choices"] if button.label == label)


def approval_payload(message_id, *, sender_type="user", private=True, content=APPROVAL):
    return {
        "event": "message_created",
        "message_type": "outgoing",
        "id": message_id,
        "conversation": {"id": 23},
        "sender": {"id": 4, "type": sender_type},
        "private": private,
        "content": content,
    }


@pytest.mark.parametrize("source,first_name", [("profile_name", "Иван"), ("self_identification", None)])
@pytest.mark.parametrize("aid_id", CERTIFICATES)
@pytest.mark.parametrize("provider", ["telegram", "vk"])
async def test_certificate_confirmation_pauses_before_claim(runtime, source, first_name, aid_id, provider):
    api, service, signal, claim = runtime
    signal.return_value = source
    api.conversation["custom_attributes"].update(
        pending_aid_id=aid_id,
        scenario={"screen": AID_SCREENS[aid_id], "variant": 0, "dynamic_certificates": True},
    )
    confirmation = incoming(api, 41, "certificate:confirm", callback=True,
                            first_name=first_name, provider=provider)

    assert await service.process(confirmation)
    assert not await service.process(confirmation)

    assert api.conversation["custom_attributes"]["scenario"]["screen"] == "i10"
    review = api.conversation["custom_attributes"][REVIEW]
    assert (review["contact_id"], review["aid_id"], review["source"], review["message_id"]) == (
        7, aid_id, source, 41,
    )
    assert signal.await_args.args[0] == first_name
    signal.assert_awaited_once()
    claim.assert_not_awaited()
    assert len(api.replies) == 1


async def test_certificate_confirmation_without_signal_claims_normally(runtime):
    api, service, signal, claim = runtime
    signal.return_value = None

    assert await service.process(incoming(api, 41, "certificate:confirm", callback=True))

    signal.assert_awaited_once()
    claim.assert_awaited_once()
    assert not api.conversation["custom_attributes"].get(REVIEW)
    assert api.conversation["custom_attributes"]["scenario"]["screen"] == "s31b"


async def test_certificate_signal_uses_only_the_current_button_message(runtime):
    api, service, signal, claim = runtime
    incoming(api, 40, "certificate:confirm", callback=True, first_name="Иван")

    assert await service.process(incoming(api, 41, "certificate:confirm", first_name="Иван"))

    signal.assert_not_awaited()
    claim.assert_awaited_once()
    assert not api.conversation["custom_attributes"].get(REVIEW)


@pytest.mark.parametrize("typed", [False, True])
async def test_helping_a_friend_gets_the_link_without_claim_or_handoff(runtime, typed):
    api, service, _, claim = runtime
    await service.process(incoming(api, 41, "certificate:confirm", callback=True))

    answer = "Я хочу помочь подруге" if typed else choice(api, "Хочу помочь знакомой")
    assert await service.process(incoming(api, 42, answer, callback=not typed))
    assert api.conversation["custom_attributes"]["scenario"]["screen"] == "i10a"
    copy = next(button.id for button in api.replies[-1]["choices"] if "Скопировать" in button.label)
    assert await service.process(incoming(api, 43, copy, callback=True))

    assert "t.me/nevidima_bot" in api.replies[-1]["text"]
    assert not api.teams
    claim.assert_not_awaited()


async def test_assigned_operator_cannot_approve_before_recipient_requests_handoff(runtime):
    api, service, _, claim = runtime
    await service.process(incoming(api, 41, "certificate:confirm", callback=True))
    await api.assign_human(23, 4)
    await api.set_status(23, "open")
    reply_count = len(api.replies)

    await service.process(StaffMessage(42, 23, 4, certificate_recipient_approval=True))

    assert api.conversation["assignee_id"] == 4
    assert not api.conversation["custom_attributes"][REVIEW].get("approved_message_id")
    assert len(api.replies) == reply_count
    claim.assert_not_awaited()


@pytest.mark.parametrize("answer", ["Для себя", "Не знаю"])
@pytest.mark.parametrize("provider", ["telegram", "vk"])
async def test_review_handoff_requires_separate_approval_before_final_claim(runtime, answer, provider):
    api, service, signal, claim = runtime
    await service.process(incoming(api, 41, "certificate:confirm", callback=True, provider=provider))
    callback = answer == "Для себя"
    if callback:
        answer = choice(api, answer)
    handoff = incoming(api, 42, answer, callback=callback, provider=provider)
    assert await service.process(handoff)
    assert not await service.process(handoff)
    assert api.teams == [9]
    assert api.conversation["custom_attributes"]["handoff_requested"] is True
    assert api.conversation["custom_attributes"][REVIEW]["handoff_message_id"] == 42
    claim.assert_not_awaited()

    await api.assign_human(23, 4)
    await api.set_status(23, "open")
    await service.process(StaffMessage(43, 23, 4, return_to_bot=True))
    assert not api.conversation["custom_attributes"][REVIEW].get("approved_message_id")
    await service.process(incoming(api, 44, "certificate:confirm", callback=True, provider=provider))
    claim.assert_not_awaited()

    await api.assign_human(23, 4)
    await api.set_status(23, "open")
    await service.process(StaffMessage(45, 23, 5, certificate_recipient_approval=True))
    assert api.conversation["assignee_id"] == 4
    assert not api.conversation["custom_attributes"][REVIEW].get("approved_message_id")

    approval = parse_staff_message(approval_payload(46))
    assert approval is not None and approval.certificate_recipient_approval
    await service.process(approval)
    assert api.conversation["assignee_id"] is None
    assert api.conversation["status"] == "pending"
    assert api.conversation["custom_attributes"][REVIEW]["approved_message_id"] == 46
    claim.assert_not_awaited()

    reply_count = len(api.replies)
    await service.process(approval)
    assert len(api.replies) == reply_count
    confirmation = choice(api, "Выбрать сертификат")
    await service.process(incoming(api, 47, confirmation, provider=provider))
    claim.assert_not_awaited()
    assert api.conversation["custom_attributes"][REVIEW]["approved_message_id"] == 46

    finish = incoming(api, 48, confirmation, callback=True, provider=provider)
    assert await service.process(finish)
    assert not await service.process(finish)

    signal.assert_awaited_once()
    claim.assert_awaited_once()
    aid_id, issuance_key, contact_id = claim.await_args.args
    assert (aid_id, contact_id) == ("food_card", 7)
    assert issuance_key
    assert sum(reply["sensitive_content"] == "certificate" for reply in api.replies) == 1


async def test_clear_invalidates_an_approved_confirmation_and_old_macro(runtime):
    api, service, _, claim = runtime
    await service.process(incoming(api, 41, "certificate:confirm", callback=True))
    await service.process(incoming(api, 42, choice(api, "Для себя"), callback=True))
    await api.assign_human(23, 4)
    await api.set_status(23, "open")
    approval = StaffMessage(43, 23, 4, certificate_recipient_approval=True)
    await service.process(approval)
    stale_confirmation = choice(api, "Выбрать сертификат")

    assert await service.process(incoming(api, 44, "/clear"))
    reply_count = len(api.replies)
    await service.process(approval)
    assert len(api.replies) == reply_count
    await service.process(incoming(api, 45, stale_confirmation, callback=True))

    assert not (api.conversation["custom_attributes"].get(REVIEW) or {}).get("approved_message_id")
    claim.assert_not_awaited()


async def test_approval_retry_reuses_committed_reply_after_response_loss(runtime, monkeypatch):
    api, service, _, claim = runtime
    await service.process(incoming(api, 41, "certificate:confirm", callback=True))
    await service.process(incoming(api, 42, choice(api, "Для себя"), callback=True))
    await api.assign_human(23, 4)
    await api.set_status(23, "open")
    approval = StaffMessage(43, 23, 4, certificate_recipient_approval=True)
    send_reply = api.send_reply

    async def lose_response(*args, **kwargs):
        await send_reply(*args, **kwargs)
        raise TimeoutError("synthetic response loss")

    monkeypatch.setattr(api, "send_reply", lose_response)
    with pytest.raises(TimeoutError):
        await service.process(approval)
    reply_count = len(api.replies)
    await service.process(approval)

    assert len(api.replies) == reply_count
    assert api.conversation["custom_attributes"][REVIEW]["approved_message_id"] == 43
    claim.assert_not_awaited()


def test_telegram_certificate_confirmation_requires_callback_metadata():
    payload = {
        "event": "message_created",
        "message_type": "incoming",
        "id": 41,
        "conversation": {"id": 23, "channel": "Channel::Telegram"},
        "sender": {"id": 7},
        "inbox": {"id": 3},
        "content": "certificate:confirm",
    }
    assert parse_message_created(payload) is None
    clicked = parse_message_created({
        **payload,
        "content": "Выбрать сертификат",
        "content_attributes": {"nevidimy_telegram_callback_data": "certificate:confirm"},
    })
    assert clicked is not None and clicked.content == "certificate:confirm"


def test_vk_certificate_confirmation_requires_signed_webhook_and_button_metadata():
    payload = {
        "event": "message_created", "message_type": "incoming", "id": 41,
        "conversation": {"id": 23, "channel": "Channel::Api"}, "sender": {"id": 7},
        "inbox": {"id": 51}, "source_id": "vk:3:42:11", "content": "certificate:confirm",
    }
    assert parse_message_created(payload, trusted_snapshot=True) is None
    payload["content_attributes"] = {"nevidimy_vk_callback_data": "certificate:confirm"}
    assert parse_message_created(payload) is None
    payload["content"] = "Нажата кнопка."
    clicked = parse_message_created(payload, trusted_snapshot=True)
    assert clicked is not None and clicked.content == "certificate:confirm"


async def test_old_queued_vk_confirmation_redraws_preview_without_claim(runtime):
    api, service, signal, claim = runtime
    await service.process(incoming(api, 41, "certificate:confirm", provider="vk"))
    assert any(button.id == "certificate:confirm" for button in api.replies[-1]["choices"])
    signal.assert_not_awaited()
    claim.assert_not_awaited()


@pytest.mark.parametrize("changes", [
    {"private": False},
    {"sender_type": "contact"},
    {"sender_type": "agent_bot"},
    {"content": f"{APPROVAL} extra"},
])
def test_only_exact_private_operator_macro_is_approval(changes):
    staff = parse_staff_message(approval_payload(45, **changes))
    assert staff is None or not staff.certificate_recipient_approval
