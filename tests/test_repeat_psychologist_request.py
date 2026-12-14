import pytest
from test_chatwoot_service import StubGateway

from app.agents import AgentEvaluation
from app.config import settings
from app.domain import (
    DiagnosticStatus,
    IncomingMessage,
    RiskLevel,
    SafetyDiagnostic,
    SupportDiagnostic,
    SupportIntent,
)
from app.service import ConversationService
from app.store import InMemoryConversationStore


def psychologist_request_evaluation() -> AgentEvaluation:
    return AgentEvaluation(
        safety=SafetyDiagnostic(level=RiskLevel.NONE),
        support=SupportDiagnostic(intent=SupportIntent.PSYCHOLOGIST_REQUEST, draft_text="x"),
        safety_status=DiagnosticStatus.COMPLETED,
        support_status=DiagnosticStatus.COMPLETED,
    )


async def started_conversation(monkeypatch, *, prior: bool):
    monkeypatch.setattr(settings, "llm_enabled", True)
    store = InMemoryConversationStore()
    service = ConversationService(
        store=store, gateway=StubGateway(psychologist_request_evaluation()), html_scenario=True,
    )
    start = IncomingMessage(channel="chatwoot", platform_user_id=7, chat_id=23,
                            text="/start", message_id=1)
    await service.start(start)
    record = await store.get(start)
    record.prior_psychologist_request = prior
    store.actions.clear()
    return service, store


def request_text(message_id: int = 2) -> IncomingMessage:
    return IncomingMessage(channel="chatwoot", platform_user_id=7, chat_id=23,
                           text="хочу снова записаться к психологу", message_id=message_id)


def consultation_events(store):
    return [action for action in store.actions if "consultation_requested" in str(action)]


@pytest.mark.asyncio
async def test_first_psychologist_request_shows_the_description_without_creating_a_request(monkeypatch):
    service, store = await started_conversation(monkeypatch, prior=False)

    reply = await service.handle_text(request_text())

    assert reply.audit["scenario_screen"] == "s34"
    assert not consultation_events(store)


@pytest.mark.asyncio
async def test_returning_psychologist_request_creates_the_request_and_skips_the_description(monkeypatch):
    service, store = await started_conversation(monkeypatch, prior=True)

    reply = await service.handle_text(request_text())

    assert reply.audit["scenario_screen"] == "s34b"
    assert "Передала ваш запрос" in reply.text
    events = consultation_events(store)
    assert len(events) == 1
    assert "psychologist_3_sessions" in str(events[0])


@pytest.mark.asyncio
async def test_replayed_update_does_not_create_a_second_request(monkeypatch):
    service, store = await started_conversation(monkeypatch, prior=True)

    await service.handle_text(request_text(message_id=2))
    await service.handle_text(request_text(message_id=2))

    assert len(consultation_events(store)) == 1
