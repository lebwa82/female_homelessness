"""HTML copy and explicit, side-effect-aware transitions for the active Chatwoot flow."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from app.catalog import available_aid_for_need
from app.domain import AgentTurn, Choice, ConversationState, NeedKind

SCREENS = json.loads(Path(__file__).with_name("scenario_copy.json").read_text())
NEEDS = dict(zip(("s21", "s22", "s23", "s24", "s25", "s36"), NeedKind, strict=True))
AIDS = {
    "s31": "food_card", "s32": "medicine_card", "s33": "hostel_3_nights",
    "s37": "children_card", "s34": "psychologist_3_sessions",
    "s35": "legal_consultation", "s38": "peer_consultation",
}
AID_SCREENS = {value: key for key, value in AIDS.items()}
CONSULTATIONS = {"s34": "s34b", "s35": "s35b", "s38": "s38b"}
CERTIFICATES = ("food_card", "medicine_card", "hostel_3_nights", "children_card")
CONSULTATION_IDS = ("psychologist_3_sessions", "legal_consultation", "peer_consultation")
CONSULTATION_TEXT_TARGETS = {
    "s7": "s71", "s71": "s72", "s72": "s73", "s721": "s73", "s73": "s74",
    "s52": "s54",  # Neutral acknowledgement, not an inferred wellbeing score.
}
TEXT_TARGETS = {"s35d": "s35c", "s36": "s36b", "s511": "s52", "s57": "s57",
                "s6": "s61", "s74": "s75", "i1": "i1", "s39b": "s39c"}
STOCK_MENU_SPLITS = {"s21": 5, "s22": 5, "s25": 6}
REFERRAL_SOURCES = ("website", "friend", "organization", "leaflet")
HUMAN = Choice(id="human", label="💬 Поговорить с человеком")
CERTIFICATE_PAUSED_TEXT = (
    "Сейчас сертификатов нет. Мы пока не можем обещать их появление или выдачу. "
    "Мы выдаём не больше одного сертификата на человека. Если вы уже получали сертификат, "
    "повторно выдать его не сможем. Сейчас можно выбрать другую помощь:"
)
CERTIFICATE_PAUSED_CONSULTATIONS = (
    ("Консультация психолога", "s34"),
    ("Консультация юриста", "s35"),
    ("Разговор с консультанткой по теме зависимости/созависимости", "s38"),
)


def copy_text(screen: str, variant: int = 0, *, context: dict | None = None) -> str:
    if (context and context.get("historical_survey") is True
            and context.get("aid_id") in CERTIFICATES):
        if screen == "s5":
            subject = {
                "food_card": "продукты", "medicine_card": "лекарства",
                "hostel_3_nights": "проживание", "children_card": "детские товары",
            }[context["aid_id"]]
            return f"Удалось ли вам воспользоваться сертификатом на {subject}?"
        if screen == "s56":
            return ("Спасибо за ответ. Если с сертификатом возникли сложности, "
                    "можно написать человеку из команды.")
    return SCREENS[screen]["texts"][variant]


def variant_for(screen: str, context: dict) -> int:
    aid = context.get("aid_id")
    if screen == "s5":
        if aid in CERTIFICATES:
            return CERTIFICATES.index(aid)
        if context.get("completed"):
            return 7
        return 4 + CONSULTATION_IDS.index(aid)
    if screen == "s51":
        return CERTIFICATES.index(aid) if aid in CERTIFICATES else 0
    if screen in {"s56", "s59"}:
        return int(aid not in CERTIFICATES)
    if screen == "s7":
        return CONSULTATION_IDS.index(aid)
    return 0


def button_indices(screen: str, variant: int) -> range:
    size = len(SCREENS[screen]["buttons"])
    if screen in STOCK_MENU_SPLITS:
        split = STOCK_MENU_SPLITS[screen]
        return range(split) if variant == 0 else range(split, size)
    if screen in {"s5", "s59"}:
        return range(variant * 4, variant * 4 + 4)
    if screen in {"s51", "s7"}:
        return range(variant * 2, variant * 2 + 2)
    if screen == "s56":
        return range(variant * 3, variant * 3 + 3)
    if screen == "i9":
        return (range(2), range(2, 6), range(6, 8))[variant]
    return range(size)


def render(screen: str, *, revision: int = 0, context: dict | None = None,
           variant: int | None = None) -> AgentTurn:
    context = context or {}
    variant = variant_for(screen, context) if variant is None else variant
    if (not context.get("dynamic_certificates") and (
            screen in AIDS and AIDS[screen] in CERTIFICATES
            or screen == "i8" or screen == "i9" and variant == 1)):
        # Persisted previews and waitlist acknowledgements cannot replay offers
        # or promises from before the pause.
        screen = "i8"
        choices = tuple(
            Choice(id=f"sc:i8:{index}:{revision}", label=label)
            for index, (label, _) in enumerate(CERTIFICATE_PAUSED_CONSULTATIONS)
        )
        return AgentTurn(text=CERTIFICATE_PAUSED_TEXT, choices=(*choices, HUMAN),
                         audit={"scenario_screen": screen})
    texts = SCREENS[screen]["texts"]
    body = copy_text(screen, variant, context=context)
    if screen in {"s31b", "s32b", "s33b", "s37b"} and "code" not in context:
        body = "Сертификат сохранён в предыдущем сообщении этого чата."
    elif screen in {"s31b", "s32b", "s33b", "s37b"} and "nominal_rubles" in context:
        # Retry an older issued document using its own terms, not today's offer.
        nominal = f"{int(context['nominal_rubles']):,}".replace(",", " ")
        body = body.replace("2 000 ₽", f"{nominal} ₽")
    if screen == "s51":
        body = texts[0] + "\n\n" + texts[variant + 1]
    for placeholder, key in (("[ДАТА]", "expiry_date"), ("[НОМЕР СЕРТИФИКАТА]", "code")):
        body = body.replace(placeholder, str(context.get(key, "указано в сообщении с сертификатом")))
    choices = []
    for index in button_indices(screen, variant):
        button = SCREENS[screen]["buttons"][index]
        label, target = button["label"], button["target"]
        if (screen in STOCK_MENU_SPLITS and target in AIDS and AIDS[target] in CERTIFICATES
                and "available_certificate_aids" in context
                and AIDS[target] not in context["available_certificate_aids"]):
            continue
        if label.startswith("Вернуться") or target == "i1" and screen not in {"i1", "i10"}:
            continue
        if context.get("awaiting_text") and label.startswith("Написать"):
            continue
        if screen == "i8" and variant == 1 and index == 0:
            continue
        if screen == "s57" and variant == 1 and label.startswith("Написать"):
            continue
        callback = f"sc:{screen}:{index}:{revision}"
        if screen == "s1":
            callback = "continue" if target == "s2" else "pause"
        elif screen == "s2" and target in NEEDS:
            callback = f"need:{NEEDS[target].value}"
        elif screen in NEEDS and target in AIDS:
            callback = f"aid:{AIDS[target]}"
        elif screen in AIDS and AIDS[screen] in CERTIFICATES:
            callback = "certificate:confirm"
        choices.append(Choice(id=callback, label=label))
    if screen != "i1" or variant != 0:
        choices.append(HUMAN)
    return AgentTurn(text=body, choices=tuple(choices), audit={"scenario_screen": screen})


class ScenarioFlow:
    def __init__(self, service):
        self.service = service
        self.store = service.store

    async def show(self, record, screen: str, *, variant: int | None = None, **context):
        dynamic = self.service.certificate_available is not None
        context = {**context, "dynamic_certificates": dynamic}
        if screen in STOCK_MENU_SPLITS or screen in AIDS and AIDS[screen] in CERTIFICATES:
            available = await self.service.available_certificate_aids()
            context["available_certificate_aids"] = sorted(available)
            if screen in STOCK_MENU_SPLITS:
                relevant = {AIDS[b["target"]] for b in SCREENS[screen]["buttons"]
                            if b["target"] in AIDS and AIDS[b["target"]] in CERTIFICATES}
                variant = int(not (relevant & available))
            elif dynamic and AIDS[screen] not in available:
                context["aid_id"] = AIDS[screen]
                screen, variant = "i8", 0
        if not dynamic and (screen in AIDS and AIDS[screen] in CERTIFICATES
                            or screen == "i8" or screen == "i9" and variant == 1):
            screen, variant = "i8", 0
            context = {**context, "certificate_paused": True}
        data = {**record.scenario, **context, "screen": screen, "awaiting_text": False}
        if (screen in {"s5", "s59"} and "job_key" in context
                and context["job_key"] != record.scenario.get("job_key")
                and "historical_survey" not in context):
            data.pop("historical_survey", None)
        if screen != "i8" or dynamic:
            data.pop("certificate_paused", None)
        data["variant"] = variant_for(screen, data) if variant is None else variant
        if screen == "i1" and data["variant"] == 0:
            data["awaiting_text"] = True
        state = ConversationState.SCENARIO.value
        if screen in NEEDS and screen != "s36":
            state = ConversationState.CHOOSING_AID.value
        if screen == "s2":
            state = ConversationState.DISCOVERING_NEED.value
        if screen == "s1":
            data = {"screen": "s1", "variant": 0}
            state = ConversationState.GREETING.value
        if screen == "s1a":
            state = ConversationState.CLOSED.value
        if screen in AIDS and AIDS[screen] in CERTIFICATES:
            state = ConversationState.CERTIFICATE_PREVIEW.value
        need = NEEDS.get(screen)
        await self.store.update(record, state=state, scenario=data,
                                need=need.value if need else record.need,
                                pending_aid_id=AIDS.get(screen))
        return self.current(record)

    def current(self, record):
        data = record.scenario
        return render(data["screen"], revision=record.navigation.get("revision", 0),
                      context=data, variant=data.get("variant", 0))

    async def home(self, record):
        """Return to help categories without touching requests, certificates or history."""
        await self.store.update(
            record, state=ConversationState.DISCOVERING_NEED.value,
            need=None, pending_aid_id=None, pending_contact_method=None,
            pending_city=None, pending_district=None, pending_offer=None,
            scenario={"screen": "s2", "variant": 0, "awaiting_text": False},
        )
        return self.current(record)

    async def event(self, record, kind: str, request_key: str, **payload):
        key = hashlib.sha256(f"{record.id}:{request_key}:{kind}".encode()).hexdigest()[:24]
        await self.store.record_action(record, "scenario_event", "completed",
                                      {"key": key, "kind": kind, **payload}, effect_key=key)
        return key

    async def _select_aid(self, record, target: str, request_key: str):
        aid_id = AIDS[target]
        turn = await self.show(record, target, draft_key=request_key, job_key=None)
        if aid_id in CERTIFICATES and record.scenario.get("screen") == "i8":
            await self.event(record, "certificate_requested", request_key,
                             aid_id=aid_id, reason=("out_of_stock"
                                 if self.service.certificate_available is not None else "paused"))
        return turn

    async def callback(self, record, callback: str, request_key: str,
                       *, answer_text: str | None = None) -> AgentTurn | None:
        data = record.scenario
        screen = data.get("screen")
        if callback.startswith("sc:"):
            if screen == "i1" and callback.startswith("sc:i1:"):
                # Previously sent i1 buttons used indices 0 (write) and 1 (home).
                if callback == f"sc:i1:1:{record.navigation.get('revision', 0)}":
                    return await self.home(record)
                return self.current(record)
            if not data.get("dynamic_certificates") and (
                    screen in AIDS and AIDS[screen] in CERTIFICATES
                    or screen == "i8" and not data.get("certificate_paused")
                    or screen == "i9" and data.get("variant") == 1):
                # Old indices refer to waitlist/issued buttons, not the new
                # consultation menu. Refresh it instead of reinterpreting them.
                return await self.show(record, "i8", certificate_paused=True)
            if screen in SCREENS and not (screen == "i8" and data.get("certificate_paused")):
                # Retain original indices for already-delivered navigation buttons.
                # Navigation is not a survey answer or consultation confirmation.
                navigation = {
                    f"sc:{screen}:{index}:{record.navigation.get('revision', 0)}"
                    for index in button_indices(screen, data.get("variant", 0))
                    if SCREENS[screen]["buttons"][index]["label"].startswith("Вернуться")
                }
                if callback in navigation:
                    return await self.home(record)
            if not screen or callback not in {c.id for c in self.current(record).choices}:
                return await self.service._state_turn(record)
            index = int(callback.split(":")[2])
            if screen == "i8" and data.get("certificate_paused"):
                target = CERTIFICATE_PAUSED_CONSULTATIONS[index][1]
                return await self.show(record, target, draft_key=request_key, job_key=None)
            button = SCREENS[screen]["buttons"][index]
            target, label = button["target"], button["label"]
            if screen == "s39":
                if target == "s39b":
                    return await self.show(record, target)
                await self.event(record, "referral_source", "referral:source",
                                 source=REFERRAL_SOURCES[index], job_key=data.get("job_key"))
                return await self.show(record, "s39c")
            if screen == "s39b" and label == "Пропустить":
                await self.event(record, "referral_source", "referral:source",
                                 source="skipped", job_key=data.get("job_key"))
                return await self.show(record, "s39c")
            if screen == "i10":
                if target == "i10a":
                    return await self.show(record, target)
                return await self._certificate_review_handoff(record, request_key)
            if screen in {"s39c", "i10a"} and target == screen:
                return await self.show(record, screen, variant=1)
            if screen == "i8" and target == "i8":
                aid = data.get("aid_id")
                if aid in CERTIFICATES and not data.get("submitted"):
                    await self.event(record, "certificate_requested", request_key,
                                     aid_id=aid, reason="out_of_stock")
                return await self.show(record, "i8", variant=1, submitted=True)
            if data.get("job_key") and screen not in {"s39b", "s39c"}:
                await self.event(record, "survey_answer", request_key, job_key=data["job_key"],
                                 screen=screen, answer=index, label=label,
                                 **({"text": answer_text, "aid_id": data.get("aid_id"),
                                     "request_id": data.get("request_key")}
                                    if answer_text is not None else {}))
            if screen in CONSULTATIONS:
                aid = AIDS[screen]
                key = await self.event(record, "consultation_requested",
                                       data.get("draft_key", request_key), aid_id=aid)
                return await self.show(record, target, aid_id=aid, request_key=key)
            if screen == "s35b" and target == "s35c":
                await self.event(record, "legal_topic", request_key,
                                 request_id=data.get("request_key"), answer=label)
                return await self.show(record, target, variant=int(label == "Пропустить"))
            if screen in TEXT_TARGETS and label.startswith("Написать"):
                await self.store.update(record, scenario={**data, "awaiting_text": True})
                return self.current(record)
            if target == "s561":
                await self.event(record, "consultation_retry", request_key,
                                 request_id=data.get("request_key"), aid_id=data.get("aid_id"))
            if target == "s721":
                await self.event(record, "negative_feedback", request_key,
                                 request_id=data.get("request_key"), job_key=data.get("job_key"))
            if screen == "s35d" and label == "Пропустить":
                return await self.show(record, "s35c", variant=1)
            if target == "s6" and data.get("consultation_reviewed"):
                target = "i2"
            if target == "i2":
                await self.event(record, "survey_closed", request_key, job_key=data.get("job_key"))
                return await self.show(record, target, variant=int(not data.get("aid_id")))
            if target in AIDS:
                return await self._select_aid(record, target, request_key)
            return await self.show(record, target)
        if callback == "restart":
            return await self.home(record)
        if callback == "continue" and record.state == ConversationState.GREETING.value:
            return await self.show(record, "s2")
        if callback == "pause" and record.state == ConversationState.GREETING.value:
            return await self.show(record, "s1a")
        if callback.startswith("need:") and record.state in {
            "greeting", "discovering_need", "open_conversation", "choosing_aid",
        }:
            target = next((k for k, v in NEEDS.items() if v.value == callback[5:]), None)
            return await self.show(record, target) if target else None
        if callback.startswith("aid:") and record.state == "choosing_aid":
            target = AID_SCREENS.get(callback[4:])
            # No invented service from a stale/unrelated category button.
            if not screen:
                screen = next((k for k, v in NEEDS.items() if v.value == record.need), "s2")
            allowed = {b["target"] for b in SCREENS.get(screen, {}).get("buttons", [])}
            if screen in NEEDS:
                # Previously sent certificate buttons still reach the stock check.
                allowed.update(
                    AID_SCREENS[item.id] for item in available_aid_for_need(NEEDS[screen])
                    if item.id in CERTIFICATES
                )
            return (await self._select_aid(record, target, request_key)
                    if target in allowed else await self.show(record, screen))
        if callback.startswith("extra:"):
            # Migrate already-rendered buttons without creating an immediate request.
            target = {"extra:legal": "s35", "extra:psychologist": "s34"}.get(callback)
            if target:
                return await self.show(record, target, draft_key=request_key, job_key=None)
        if callback == "support:psychologist" and record.pending_offer == "psychologist":
            return await self.show(record, "s34", draft_key=request_key, job_key=None)
        if callback == "certificate:request" and (
            screen == "i8" or record.state == ConversationState.CERTIFICATE_UNAVAILABLE.value
        ):
            # Legacy waitlist callbacks refresh the current offer instead of
            # silently creating a request with an unknown selected aid.
            return await self.show(record, "i8", variant=0, certificate_paused=True)
        if callback == "human":
            if screen in {"i10", "i10a"}:
                return await self._certificate_review_handoff(record, request_key)
            await self.service._human_turn(record, "button", request_key=request_key)
            return await self.show(record, "i1")
        return None

    async def _certificate_review_handoff(self, record, request_key: str) -> AgentTurn:
        await self.service._human_turn(record, "certificate_recipient_review", request_key=request_key)
        return await self.show(record, "i1", variant=1)

    async def _consultation_text(self, record, value: str, request_key: str) -> AgentTurn | None:
        """Called after policy checks; preserve literal answers, never infer a score."""
        data = record.scenario
        screen = data.get("screen")
        if data.get("aid_id") not in CONSULTATION_IDS or screen not in {
            *CONSULTATION_TEXT_TARGETS, "s74",
        }:
            return None

        def normalize(text):
            return " ".join(text.casefold().strip().strip(" .!?,;:…").removeprefix("💬").split())

        normalized = normalize(value)
        if normalized == "вернуться в начало":
            return await self.home(record)
        if screen == "s7":
            normalized = {"да": "ответить", "нет": "не сейчас"}.get(normalized, normalized)
        # Reuse the button path for exact labels, including discomfort, opting out
        # and Human. Original written input is retained alongside the selected label.
        for choice in self.current(record).choices:
            if normalize(choice.label) == normalized:
                return await self.callback(record, choice.id, request_key, answer_text=value)
        target = CONSULTATION_TEXT_TARGETS.get(screen)
        if target is None:
            return None  # The existing s74 optional-feedback field handles its text.
        await self.event(record, "survey_answer", request_key, screen=screen, text=value,
                         aid_id=data["aid_id"], request_id=data.get("request_key"),
                         job_key=data.get("job_key"))
        return await self.show(record, target)

    async def text(self, record, value: str, request_key: str) -> AgentTurn | None:
        data = record.scenario
        screen = data.get("screen")
        # The caller has already checked safety and human-handoff policy.
        if screen == "i10":
            answer = " ".join(value.casefold().strip().rstrip(".!").split()).removeprefix("я ")
            if answer in {"помогаю знакомой", "помогаю подруге", "хочу помочь знакомой",
                          "хочу помочь знакомой женщине", "хочу помочь подруге",
                          "для знакомой", "для подруги", "для другой женщины"}:
                return await self.show(record, "i10a")
            return await self._certificate_review_handoff(record, request_key)
        consultation_turn = await self._consultation_text(record, value, request_key)
        if consultation_turn is not None:
            return consultation_turn
        # Accept a written certificate reply without guessing a button answer.
        certificate_reply = (screen in {"s5", "s51", "s59"}
                             and data.get("aid_id") in CERTIFICATES)
        # Explicit fields accept text directly too; clicking 'write' only opens the field.
        if (not certificate_reply and screen not in TEXT_TARGETS
                or screen == "i1" and data.get("variant") == 1):
            return None
        if screen == "s57" and data.get("variant") == 1:
            return None
        if screen == "s39b":
            await self.event(record, "referral_source", "referral:source", source="other",
                             text=value, job_key=data.get("job_key"))
            return await self.show(record, "s39c")
        kinds = {"s35d": "legal_topic", "s36": "other_request", "s511": "certificate_usage",
                 "s57": "certificate_problem", "s6": "general_feedback",
                 "s74": "consultation_feedback", "i1": "human_message"}
        kind = "certificate_usage" if certificate_reply else kinds[screen]
        target = "s52" if certificate_reply else TEXT_TARGETS[screen]
        await self.event(record, kind, request_key, text=value,
                         request_id=data.get("request_key"), job_key=data.get("job_key"),
                         aid_id=data.get("aid_id"))
        return await self.show(record, target,
                               variant=1 if screen in {"s57", "i1"} else 0)


def certificate_context(certificate) -> dict:
    expiry = certificate.expires_at
    return {"aid_id": certificate.aid_id, "code": certificate.activation_code,
            "nominal_rubles": certificate.nominal_rubles,
            "expires_at": expiry.isoformat(),
            "expiry_date": expiry.astimezone(ZoneInfo("Europe/Moscow")).strftime("%d.%m.%Y")}
