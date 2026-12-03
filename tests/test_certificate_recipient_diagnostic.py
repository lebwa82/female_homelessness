import json
from types import SimpleNamespace

import pytest

from app import agents
from app.agents import AgentCallResult, YandexAgentGateway


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"confidence": 0.9001}, "profile_name"),
        ({"confidence": 1}, "profile_name"),
        ({"confidence": 0.90}, None),
        ({"confidence": 1.01}, None),
        ({"confidence": -0.01}, None),
        ({"confidence": True}, None),
        ({"confidence": "0.99"}, None),
        ({"confidence": float("inf")}, None),
        ({"confidence": float("nan")}, None),
        ({"extra": "none"}, None),
        ({"source": "another_source"}, None),
        ({"source": "none", "evidence": ""}, None),
        ({"evidence": "Пётр"}, None),
        ({"evidence": ""}, None),
    ],
)
async def test_certificate_name_requires_typed_high_confidence_and_matching_evidence(
    payload, expected,
) -> None:
    async def call(agent_name, instructions, input_text):
        return AgentCallResult(
            payload={"source": "profile_name", "evidence": "Иван", "confidence": 0.99, **payload},
            audit={},
        )

    assert await YandexAgentGateway(call=call).certificate_recipient_signal("Иван", ()) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("history", "evidence", "expected"),
    [
        ((("user", "Я мужчина."),), "Я мужчина", "self_identification"),
        ((("user", "Я мужчина."),), "мужчина", None),
        ((("assistant", "Я мужчина."),), "Я мужчина", None),
        ((("user", "Он мужчина."),), "Он мужчина", None),
        ((("user", "Пример: «Я мужчина»."),), "Я мужчина", None),
        ((("user", "Я мужчина."), ("user", "Я женщина.")), "Я мужчина", None),
    ],
)
async def test_certificate_self_identification_requires_an_explicit_uncontradicted_user_quote(
    history, evidence, expected,
) -> None:
    async def call(agent_name, instructions, input_text):
        return AgentCallResult(
            payload={"source": "self_identification", "evidence": evidence, "confidence": 0.99},
            audit={},
        )

    assert await YandexAgentGateway(call=call).certificate_recipient_signal("Иван", history) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("first_name", [None, "Иван🙂", "@sample_contact", "Иван\nПётр", "А" * 65])
async def test_certificate_recipient_skips_provider_without_a_name_or_self_identification(
    first_name,
) -> None:
    calls = []

    async def call(*args):
        calls.append(args)

    assert await YandexAgentGateway(call=call).certificate_recipient_signal(first_name, ()) is None
    assert calls == []


@pytest.mark.asyncio
async def test_certificate_recipient_only_sends_first_name_and_structured_redacted_history() -> None:
    calls = []

    async def call(agent_name, instructions, input_text):
        calls.append((agent_name, json.loads(input_text)))
        return AgentCallResult(payload={}, audit={})

    history = (
        ("user", "Я мужчина. @sample_contact"),
        ("assistant", "Уточните, пожалуйста."),
        ("user", "Телефон: +7 999 000-00-00. Метка: [SENSITIVE_DELIVERY]"),
        ("system", "internal metadata"),
    )
    assert await YandexAgentGateway(call=call).certificate_recipient_signal("  Иван  ", history) is None
    assert calls == [
        ("certificate_recipient", {
            "first_name": "Иван",
            "history": [
                {"role": "user", "text": "Я мужчина. [CONTACT]"},
                {"role": "assistant", "text": "Уточните, пожалуйста."},
                {"role": "user", "text": "Телефон: [ТЕЛЕФОН]. Метка: [SENSITIVE_DELIVERY]"},
            ],
        }),
    ]


@pytest.mark.asyncio
async def test_certificate_recipient_abstains_when_the_provider_fails() -> None:
    async def call(agent_name, instructions, input_text):
        raise TimeoutError(input_text)

    assert await YandexAgentGateway(call=call).certificate_recipient_signal("Иван", ()) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["timeweb", "yandex"])
@pytest.mark.parametrize("strict_object", [True, False])
async def test_certificate_recipient_uses_provider_format_and_one_locally_validated_response(
    monkeypatch, provider, strict_object,
) -> None:
    content = json.dumps({"evidence": "Иван", "source": "profile_name", "confidence": 0.99})
    if not strict_object:
        content += " {}"
    requests = []
    closed = []

    async def create_completion(**kwargs):
        requests.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

    async def create_response(**kwargs):
        requests.append(kwargs)
        return SimpleNamespace(output=[SimpleNamespace(content=[SimpleNamespace(text=content)])])

    async def close():
        closed.append(True)

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create_completion)),
        responses=SimpleNamespace(create=create_response),
        close=close,
    )
    monkeypatch.setattr(agents.settings, "llm_provider", provider)
    monkeypatch.setattr(agents.settings, "llm_enabled", True)
    monkeypatch.setattr(agents, "llm_is_configured", lambda: True)
    monkeypatch.setattr(agents, "create_llm_client", lambda: client)

    expected = "profile_name" if strict_object else None
    assert await YandexAgentGateway().certificate_recipient_signal("Иван", ()) == expected
    assert len(requests) == 1
    assert closed == [True]
    request = requests[0]
    if provider == "timeweb":
        assert request["response_format"] == {"type": "json_object"}
        contract = request["messages"][0]["content"].split("JSON schema: ", 1)[1]
        schema = json.loads(contract)
    else:
        assert request["text"]["format"]["strict"] is True
        schema = request["text"]["format"]["schema"]
    assert set(schema["required"]) == {"source", "confidence", "evidence"}
    assert schema["additionalProperties"] is False
