import pytest

from app.chatwoot.service import _has_psychologist_request


def _request(aid_id: str, state: str) -> dict:
    return {"aid_id": aid_id, "state": state}


@pytest.mark.parametrize("state", ["requested", "completed"])
def test_requested_or_completed_psychologist_request_counts(state: str) -> None:
    attributes = {"scenario_requests": {"k1": _request("psychologist_3_sessions", state)}}

    assert _has_psychologist_request(attributes) is True


@pytest.mark.parametrize(
    "attributes",
    [
        {},
        {"scenario_requests": None},
        {"scenario_requests": "broken"},
        {"scenario_requests": {"k1": _request("legal_consultation", "completed")}},
        {"scenario_requests": {"k1": _request("psychologist_3_sessions", "cancelled")}},
        {"scenario_requests": {"k1": "not-a-dict"}},
    ],
)
def test_other_attributes_do_not_count(attributes: dict) -> None:
    assert _has_psychologist_request(attributes) is False
