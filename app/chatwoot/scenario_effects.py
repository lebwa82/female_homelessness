"""Scenario requests and follow-ups, durably stored in Chatwoot attributes/notes.

One Agent Bot process serializes updates per conversation. No second database,
message history copy, external scheduler, or timer lost at a process restart.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.catalog import get_aid_item
from app.scenario import CERTIFICATES, CONSULTATION_IDS, NEEDS

MSK = ZoneInfo("Europe/Moscow")
SUCCESS_CONSULTATIONS = frozenset(CONSULTATION_IDS)
REFERRAL_JOB = "referral:source"
REFERRAL_IDLE = timedelta(minutes=5)
HUMAN_REMINDER_JOB = "human:reminder"
HUMAN_REMINDER_TEXT = "Вы можете просто написать сюда пару слов — человек ответит"
IDLE_PROMPT_IDS = {"i4": "menu_message_id", "i1": "prompt_message_id"}
REFERRAL_SOURCES = {
    "website": "Сайт", "friend": "Знакомые", "organization": "Организация",
    "leaflet": "Листовка", "other": "Другое", "skipped": "Пропущено",
}
NOTIFY = {"consultation_requested", "consultation_retry", "other_request",
          "certificate_waitlist", "certificate_problem", "negative_feedback", "human_message"}
EVENT_TITLES = {
    "consultation_requested": "Создана заявка на консультацию",
    "consultation_retry": "Повторный запрос по консультации",
    "legal_topic": "Уточнена тема вопроса юристу",
    "other_request": "Новый запрос на помощь",
    "certificate_waitlist": "Запрос на сертификат: лист ожидания",
    "certificate_problem": "Сообщение о проблеме с сертификатом",
    "negative_feedback": "Отрицательная оценка консультации",
    "human_message": "Сообщение для специалиста",
    "survey_answer": "Получен ответ на опрос",
    "survey_closed": "Опрос завершён",
    "certificate_usage": "Уточнено использование сертификата",
    "general_feedback": "Получен отзыв",
    "consultation_feedback": "Получен отзыв о консультации",
    "referral_source": "Уточнено, откуда узнали о нас",
}


def scenario_note(payload: dict) -> str:
    """Staff-facing summary; routing and deduplication keep their original IDs."""
    lines = [EVENT_TITLES.get(payload["kind"], "Служебное событие бота")]
    if payload.get("aid_id"):
        item = get_aid_item(payload["aid_id"])
        lines.append(f"Вид помощи: {item.label if item else 'неизвестный вид помощи'}")
    answer = payload.get("label") or payload.get("answer")
    if payload["kind"] == "referral_source":
        answer = REFERRAL_SOURCES.get(payload.get("source"), "Источник не указан")
    if isinstance(answer, str) and answer:
        lines.append(f"Ответ: {answer}")
    if payload.get("text"):
        lines.append(f"Текст сообщения: {payload['text']}")
    request_id = payload.get("request_id")
    if payload["kind"] == "consultation_requested":
        request_id = payload["key"]
    lines.append(f"ID заявки: {request_id}" if request_id else f"ID события: {payload['key']}")
    return "\n".join(lines)


def daytime(value: datetime) -> datetime:
    local = value.astimezone(MSK)
    if local.hour >= 20:
        local = (local + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
    elif local.hour < 10:
        local = local.replace(hour=10, minute=0, second=0, microsecond=0)
    return local.astimezone(UTC)


def schedule(jobs: dict, key: str, screen: str, due: datetime, context: dict) -> dict:
    if key in jobs:
        return jobs
    return {**jobs, key: {"screen": screen, "due_at": daytime(due).isoformat(),
                         "state": "pending", "context": context}}


def attrs(conversation: dict) -> dict:
    return conversation.get("custom_attributes") or {}


def schedule_referral(jobs: dict, current: dict, now: datetime) -> dict:
    if current.get("scenario_referral_source"):
        return jobs
    return schedule(jobs, REFERRAL_JOB, "s39", now + REFERRAL_IDLE, {})


def referral_ready(current: dict) -> bool:
    scenario = current.get("scenario") or {}
    if (scenario.get("awaiting_text") or current.get("scenario_pending_input")
            or any(current.get(name) for name in (
                "pending_aid_id", "pending_contact_method", "pending_city",
                "pending_district", "pending_offer",
            ))):
        return False
    if current.get("workflow_state") not in {
        None, "scenario", "open_conversation", "discovering_need", "choosing_aid",
        "aid_requested", "closed",
    }:
        return False
    screen = scenario.get("screen")
    # Category menus are safe to leave. The free-text request screen is a form.
    if screen in NEEDS and screen != "s36":
        return True
    return screen in {
        "s2", "s31b", "s32b", "s33c", "s37b", "s34b", "s35c", "s38b", "i2", "i9", "s1a",
    } or screen == "s39" and scenario.get("job_key") == REFERRAL_JOB


def review_job(jobs: dict, key: str, request: dict, end: datetime,
               *, delay: timedelta = timedelta(hours=2)) -> dict:
    """Shared review scheduler; never repeat a review already sent.

    The two-hour default is DEPRECATED compatibility for legacy entrypoints.
    All typed success macros pass an explicit one-hour delay.
    """
    job_key = f"review:{key}"
    if jobs.get(job_key, {}).get("state") in {"sent", "answered"}:
        return jobs
    return {**jobs, job_key: {
        "screen": "s7", "due_at": daytime(end + delay).isoformat(),
        "state": "pending", "context": {"aid_id": request["aid_id"], "request_key": key},
    }}


def latest_public_message_at(
    messages: tuple[dict, ...], *, before_id: int | None = None,
) -> datetime | None:
    timestamps = []
    for message in messages:
        if ((before_id is not None and message.get("id", 0) >= before_id) or message.get("private")
                or message.get("message_type") not in {0, 1, "incoming", "outgoing"}):
            continue
        value = message.get("created_at")
        try:
            stamp = (datetime.fromtimestamp(value, UTC) if isinstance(value, (int, float))
                     else datetime.fromisoformat(value))
            if stamp.tzinfo is not None:
                timestamps.append(stamp)
        except (TypeError, ValueError, OverflowError):
            continue
    return max(timestamps, default=None)


def returning_after_day(messages: tuple[dict, ...], message_id: int, now: datetime) -> bool:
    latest = latest_public_message_at(messages, before_id=message_id)
    return latest is not None and now - latest >= timedelta(days=1)


class ScenarioEffects:
    def __init__(self, api, queues, *, clock=None, can_route=lambda _: True,
                 human_reminders=None, handoff_sla=None):
        self.api, self.queues = api, queues
        self.clock = clock or (lambda: datetime.now(UTC))
        self.can_route = can_route
        self.human_reminders = human_reminders
        self.handoff_sla = handoff_sla

    async def apply(self, conversation_id: int, message_id: int, actions: list) -> None:
        for _, kind, _, payload in actions:
            if kind != "scenario_event":
                continue
            current = attrs(await self.api.get_conversation(conversation_id))
            receipts = dict(current.get("scenario_event_receipts") or {})
            key = payload["key"]
            if key in receipts:
                continue
            event_kind = payload["kind"]
            requests = dict(current.get("scenario_requests") or {})
            jobs = dict(current.get("scenario_followups") or {})
            now = self.clock()
            if event_kind == "consultation_requested":
                new_request = key not in requests
                request = requests.setdefault(key, {
                    "aid_id": payload["aid_id"], "state": "requested",
                    "requested_at": now.isoformat(),
                })
                # DEPRECATED fallback: none of the supported CONSULTATION_IDS enter
                # this branch. All three require a typed staff-success confirmation.
                # Keep legacy check jobs/answer handling compatible with stored history.
                if payload["aid_id"] not in SUCCESS_CONSULTATIONS:
                    jobs = schedule(jobs, f"check:{key}", "s5",
                                    datetime.fromisoformat(request["requested_at"]) + timedelta(days=4),
                                    {"aid_id": payload["aid_id"], "request_key": key})
                    if current.get("scenario_certificate"):
                        jobs[f"check:{key}"] = {**jobs[f"check:{key}"], "state": "cancelled"}
                if new_request:
                    jobs = schedule_referral(jobs, current, now)
            job_key = payload.get("job_key")
            if job_key and job_key in jobs:
                jobs[job_key] = {**jobs[job_key], "state": "answered"}
                reminder = f"reminder:{job_key}"
                if reminder in jobs:
                    jobs[reminder] = {**jobs[reminder], "state": "cancelled"}
            # Save business facts before acknowledgement. They are not part of
            # the navigable workflow and cannot be undone by Back or /clear.
            changes = {
                "scenario_requests": requests, "scenario_followups": jobs,
            }
            if event_kind == "referral_source":
                changes["scenario_referral_source"] = current.get("scenario_referral_source") or {
                    "source": payload["source"], "answered_at": now.isoformat(),
                    **({"text": payload["text"]} if payload.get("text") else {}),
                }
            await self.api.set_custom_attributes(conversation_id, changes)
            await self.api.add_private_note(
                conversation_id, scenario_note(payload), event_key=f"scenario:{key}",
            )
            if event_kind in NOTIFY:
                if self.queues.default_id is None:
                    raise RuntimeError("scenario_notification_queue_missing")
                item = get_aid_item(payload.get("aid_id", ""))
                # Route from the actual service/request, never opaque button IDs.
                history = (("user", item.label if item else payload.get("text") or event_kind),)
                if event_kind in {"negative_feedback", "certificate_problem", "consultation_retry"}:
                    specialist = requests.get(payload.get("request_id"), {}).get("specialist_id")
                    mention = f"[Специалист](mention://user/{specialist}/staff) " if specialist else ""
                    await self.api.add_private_note(
                        conversation_id,
                        f"[Дежурные](mention://team/{self.queues.default_id}/queue) "
                        + (mention if event_kind == "consultation_retry" else "")
                        + "Требует внимания: " + scenario_note(payload),
                        event_key=f"scenario-alert:{key}",
                    )
                else:
                    selected = await self.queues.route(
                        await self.api.get_conversation(conversation_id), history, message_id,
                        can_route=self.can_route,
                    )
                    if event_kind == "human_message" and selected and self.handoff_sla:
                        await self.handoff_sla.start(conversation_id, now, message_id)
            receipts[key] = event_kind
            changes = {"scenario_event_receipts": receipts}
            if payload.get("screen") == "s7":
                changes["consultation_reviewed"] = True
            await self.api.set_custom_attributes(conversation_id, changes)

    async def certificate_delivered(self, conversation_id: int, key: str, context: dict) -> None:
        current = attrs(await self.api.get_conversation(conversation_id))
        jobs = dict(current.get("scenario_followups") or {})
        if f"certificate:{key}" not in jobs:
            jobs = schedule_referral(jobs, current, self.clock())
        jobs = schedule(jobs, f"certificate:{key}",
                        "s5", self.clock() + timedelta(days=4), context)
        # When both kinds exist, block 5 asks about the certificate. Block 7
        # remains a separate review after an explicitly completed consultation.
        for job_key, job in jobs.items():
            if (job["screen"] in {"s5", "s59"} and job["state"] == "pending"
                    and job["context"].get("aid_id") not in CERTIFICATES):
                jobs[job_key] = {**job, "state": "cancelled"}
        await self.api.set_custom_attributes(conversation_id, {
            "scenario_followups": jobs, "scenario_certificate": context,
        })

    async def complete(self, event) -> bool:
        if event.consultation_aid_id is not None:
            return await self._complete_success(event)
        return await self._complete_legacy(event)

    async def _complete_legacy(self, event) -> bool:
        """DEPRECATED generic completion; retained for old private/queued commands.

        Reachable for compatibility, not used by any typed success macro.
        Unlike those macros, its caller also releases the human assignment.
        """
        current = attrs(await self.api.get_conversation(event.conversation_id))
        requests = dict(current.get("scenario_requests") or {})
        selected = [key for key, value in requests.items()
                    if value["state"] == "requested" and (not event.request_id or key == event.request_id)]
        # A retried completion must reuse its original business event.
        selected += [key for key, value in requests.items()
                     if value.get("completed_message_id") == event.message_id and key not in selected]
        if len(selected) > 1 or event.request_id and not selected:
            await self.api.add_private_note(
                event.conversation_id,
                "Уточните завершённый запрос приватной командой "
                "[women-help:consultation-completed:ID]. Доступные ID: " + ", ".join(selected),
                event_key=f"completion-ambiguous:{event.message_id}",
            )
            return False
        jobs = dict(current.get("scenario_followups") or {})
        if selected:
            key = selected[0]
            request = requests[key]
            completed_at = request.get("completed_at", self.clock().isoformat())
            requests[key] = {**request, "state": "completed", "completed_at": completed_at,
                             "completed_message_id": event.message_id}
            jobs = review_job(jobs, key, request, datetime.fromisoformat(completed_at))
            check = f"check:{key}"
            if check in jobs:
                jobs[check] = {**jobs[check], "context": {**jobs[check]["context"], "completed": True}}
        await self.api.set_custom_attributes(event.conversation_id, {
            "scenario_requests": requests, "scenario_followups": jobs,
            "reopen_with_bot": True, "scenario": {}, "workflow_state": "open_conversation",
        })
        return True

    async def _complete_success(self, event) -> bool:
        """One staff confirmation schedules independent +1h and +4d surveys."""
        aid = event.consultation_aid_id
        if aid not in SUCCESS_CONSULTATIONS:
            return False
        current = attrs(await self.api.get_conversation(event.conversation_id))
        requests = dict(current.get("scenario_requests") or {})
        chosen = event.request_id or str(current.get("consultation_request_id") or "").strip()
        matching = {k: r for k, r in requests.items() if r.get("aid_id") == aid}
        selected = [k for k, r in matching.items()
                    if (k == chosen if chosen else r.get("state") == "requested")]
        retry = [k for k, r in matching.items()
                 if r.get("success_message_id") == event.message_id]
        if retry:
            selected = retry
        if len(selected) > 1 or chosen and not selected:
            await self.api.add_private_note(event.conversation_id,
                "Опросы не назначены: укажите ID нужной заявки в поле «ID консультации» "
                "и повторите макрос выбранного вида консультации.",
                event_key=f"success-ambiguous:{event.message_id}")
            return False
        if not selected:
            if any(r.get("state") == "completed" for r in matching.values()):
                await self.api.add_private_note(event.conversation_id,
                    "Эта консультация уже отмечена завершённой. Повторные опросы не созданы. "
                    "Для следующей консультации нужна новая заявка.",
                    event_key=f"success-already-completed:{event.message_id}")
                return False
            # Manual consultations need no invented client request or new table.
            key = hashlib.sha256(f"staff-success:{event.conversation_id}:{aid}".encode()).hexdigest()[:24]
            selected = [key]
            requests[key] = {"aid_id": aid, "source": "staff_confirmation"}
        key = selected[0]
        request = requests[key]
        if request.get("state") == "completed" and not retry:
            await self.api.add_private_note(event.conversation_id,
                "Консультация уже завершена; расписание опросов сохранено.",
                event_key=f"success-already-completed:{event.message_id}")
            return False
        marked_at = request.get("success_marked_at") or event.occurred_at or self.clock().isoformat()
        stamp = datetime.fromisoformat(marked_at)
        requests[key] = {**request, "state": "completed", "completed_at": marked_at,
                         "completed_message_id": event.message_id, "success_marked_at": marked_at,
                         "success_message_id": event.message_id, "confirmed_by": event.sender_id}
        jobs = dict(current.get("scenario_followups") or {})
        jobs = review_job(jobs, key, request, stamp, delay=timedelta(hours=1))
        jobs = schedule(jobs, f"wellbeing:{key}", "s52", stamp + timedelta(days=4),
                        {"aid_id": aid, "request_key": key})
        # The old request-based contact check must not replace the new wellbeing survey.
        for obsolete in (f"check:{key}", f"reminder:check:{key}"):
            if jobs.get(obsolete, {}).get("state") == "pending":
                jobs[obsolete] = {**jobs[obsolete], "state": "cancelled"}
        await self.api.set_custom_attributes(event.conversation_id, {
            "scenario_requests": requests, "scenario_followups": jobs,
        })
        review = datetime.fromisoformat(jobs[f"review:{key}"]["due_at"]).astimezone(MSK)
        wellbeing = datetime.fromisoformat(jobs[f"wellbeing:{key}"]["due_at"]).astimezone(MSK)
        await self.api.add_private_note(event.conversation_id,
            f"Консультация отмечена завершённой. ID: {key}. "
            f"Оценка консультации: {review:%d.%m.%Y %H:%M} МСК. "
            f"Вопрос о самочувствии: {wellbeing:%d.%m.%Y %H:%M} МСК. "
            "Сроки считаются от первого нажатия макроса, не от фактической даты встречи.",
            event_key=f"consultation-success:{key}")
        return True

    async def plan_consultation(self, event) -> None:
        """DEPRECATED planning by sidebar end time; legacy private commands only.

        Still reachable for compatibility; typed success macros never call it.
        """
        current = attrs(await self.api.get_conversation(event.conversation_id))
        last_message = current.get("consultation_schedule_last_message_id", 0)
        if event.message_id <= last_message:
            if event.message_id == last_message and current.get("consultation_schedule_note"):
                await self.api.add_private_note(event.conversation_id, current["consultation_schedule_note"],
                                                event_key=f"consultation-schedule:{event.message_id}")
            return
        requests = dict(current.get("scenario_requests") or {})
        selected_id = str(current.get("consultation_request_id") or "").strip()
        selected = [key for key, value in requests.items()
                    if value["state"] in {"requested", "completed"}
                    and (key == selected_id if selected_id else value["state"] == "requested")]
        changes = {}
        if len(selected) != 1:
            note = ("Опрос не изменён. Укажите ID заявки в поле «ID консультации» и повторите макрос. "
                    "Доступные ID: " + ", ".join(requests))
        else:
            key = selected[0]
            request = requests[key]
            jobs = dict(current.get("scenario_followups") or {})
            job_key = f"review:{key}"
            job = jobs.get(job_key, {})
            # Reconcile a successful send whose HTTP acknowledgement was lost.
            delivered = job.get("state") in {"sent", "answered"} or await self.api.has_reply_for_turn(
                event.conversation_id, f"scenario-followup:{job_key}",
            )
            if delivered:
                note = f"Опрос по заявке {key} уже отправлен; повторной отправки не будет."
            elif event.consultation_schedule == "cancel":
                if job:
                    jobs[job_key] = {**job, "state": "cancelled"}
                requests[key] = {**request, "appointment_state": "cancelled"}
                changes = {"scenario_followups": jobs, "scenario_requests": requests}
                note = f"Опрос по заявке {key} отменён. Заявка и переписка сохранены."
            else:
                value = str(current.get("consultation_ends_at") or "").strip()
                try:
                    end = datetime.strptime(value, "%d.%m.%Y %H:%M").replace(tzinfo=MSK)
                except ValueError:
                    note = ("Опрос не изменён. Укажите окончание встречи в формате "
                            "ДД.ММ.ГГГГ ЧЧ:ММ (МСК) и повторите макрос.")
                else:
                    jobs = review_job(jobs, key, request, end)
                    requests[key] = {**request, "appointment_ends_at": end.astimezone(UTC).isoformat(),
                                     "appointment_state": "scheduled"}
                    changes = {"scenario_followups": jobs, "scenario_requests": requests}
                    due = datetime.fromisoformat(jobs[job_key]["due_at"]).astimezone(MSK)
                    note = (f"Опрос по заявке {key} запланирован на {due:%d.%m.%Y %H:%M} МСК. "
                            "Встреча ещё не отмечена состоявшейся. При переносе измените время "
                            "и повторите макрос; при отмене используйте «Отменить опрос консультации».")
        # Commit the result with the business change. A lost note acknowledgement
        # must not reread edited sidebar fields and silently reschedule the meeting.
        await self.api.set_custom_attributes(event.conversation_id, {
            **changes, "consultation_schedule_last_message_id": event.message_id,
            "consultation_schedule_note": note,
        })
        await self.api.add_private_note(event.conversation_id, note,
                                        event_key=f"consultation-schedule:{event.message_id}")

    async def menu_delivered(self, conversation_id: int, message_id: int,
                             *, human_prompt: bool = False) -> None:
        current = attrs(await self.api.get_conversation(conversation_id))
        scenario = current.get("scenario") or {}
        jobs = dict(current.get("scenario_followups") or {})
        if human_prompt and scenario.get("screen") == "i1" and scenario.get("variant") == 0:
            previous = jobs.get(HUMAN_REMINDER_JOB) or {}
            previous_id = previous.get("context", {}).get("prompt_message_id", 0)
            if message_id > previous_id:
                previous = jobs[HUMAN_REMINDER_JOB] = {
                    "screen": "i1", "due_at": (self.clock() + timedelta(minutes=10)).isoformat(),
                    "state": "pending", "context": {"prompt_message_id": message_id},
                }
                await self.api.set_custom_attributes(conversation_id, {"scenario_followups": jobs})
            # Reconcile a lost index write using the original due time on callback retry.
            if (self.human_reminders is not None and message_id >= previous_id
                    and previous.get("state") == "pending"):
                due = datetime.fromisoformat(previous["due_at"])
                await self.human_reminders.add(conversation_id, due)
            return
        if scenario.get("screen") != "s2":
            return
        key = f"idle:{current.get('context_epoch', 0)}"
        updated = schedule(jobs, key, "i4", self.clock() + timedelta(hours=1),
                           {"menu_message_id": message_id})
        if updated != jobs:
            await self.api.set_custom_attributes(conversation_id, {"scenario_followups": updated})

    async def cancel_idle(self, conversation: dict, *, before_message: int | None = None) -> dict:
        current = attrs(conversation)
        jobs = dict(current.get("scenario_followups") or {})
        changed = False
        for key, job in jobs.items():
            prompt_id = IDLE_PROMPT_IDS.get(job.get("screen"))
            if (prompt_id and job["state"] == "pending"
                    and (before_message is None or job["context"][prompt_id] < before_message)):
                jobs[key] = {**job, "state": "cancelled"}
                changed = True
        if changed:
            await self.api.set_custom_attributes(conversation["id"], {"scenario_followups": jobs})
            return {**conversation, "custom_attributes": {**current, "scenario_followups": jobs}}
        return conversation

    async def due(self, conversation: dict, *, human_only: bool = False) -> tuple[str, dict] | None:
        current = attrs(conversation)
        jobs = dict(current.get("scenario_followups") or {})
        now = self.clock()
        during_day = daytime(now) <= now
        # A due post-meeting review takes precedence over an older contact check.
        for key, job in sorted(jobs.items(), key=lambda p: (
            p[0] != HUMAN_REMINDER_JOB, p[1]["screen"] != "s7", p[1]["due_at"],
        )):
            if key != HUMAN_REMINDER_JOB and (human_only or not during_day):
                continue
            if job["state"] != "pending" or datetime.fromisoformat(job["due_at"]) > now:
                continue
            if job["screen"] == "s39":
                if not referral_ready(current):
                    continue
                conversation_id = conversation["id"]
                # Stored messages can arrive before their webhooks are processed.
                messages = await self.api.get_messages(conversation_id)
                latest = latest_public_message_at(messages)
                # A previously delivered survey must still reach send deduplication.
                if (latest is not None and latest + REFERRAL_IDLE > now
                        and not await self.api.has_reply_for_turn(
                            conversation_id, f"scenario-followup:{key}", messages=messages,
                        )):
                    jobs[key] = {**job, "due_at": daytime(latest + REFERRAL_IDLE).isoformat()}
                    await self.api.set_custom_attributes(conversation_id, {"scenario_followups": jobs})
                    continue
            prompt_id = IDLE_PROMPT_IDS.get(job["screen"])
            if prompt_id:
                # Also check stored messages: an incoming webhook may still be
                # queued. Never nudge a user who has already answered.
                anchor = job["context"][prompt_id]
                messages = await self.api.get_messages(conversation["id"], after_id=anchor)
                scenario = current.get("scenario") or {}
                waiting = (scenario.get("screen") == "s2" or scenario.get("job_key") == key
                           and scenario.get("screen") == "i4")
                if key == HUMAN_REMINDER_JOB:
                    waiting = scenario.get("screen") == "i1" and scenario.get("variant") == 0
                activity = any(m.get("id", 0) > anchor and not m.get("private")
                               and (m.get("message_type") in {0, "incoming"}
                                    or (m.get("sender") or {}).get("type") == "user"
                                    or m.get("sender_type") == "User")
                               for m in messages)
                if not waiting or activity:
                    jobs[key] = {**job, "state": "cancelled"}
                    await self.api.set_custom_attributes(conversation["id"], {"scenario_followups": jobs})
                    continue
            expiry = job["context"].get("expires_at")
            if expiry and datetime.fromisoformat(expiry) <= now:
                jobs[key] = {**job, "state": "expired"}
                await self.api.set_custom_attributes(conversation["id"], {"scenario_followups": jobs})
                continue
            return key, job
        return None

    async def sent(self, conversation_id: int, key: str) -> None:
        current = attrs(await self.api.get_conversation(conversation_id))
        jobs = dict(current.get("scenario_followups") or {})
        job = jobs[key]
        if job["state"] != "pending":
            return
        jobs[key] = {**job, "state": "sent", "sent_at": self.clock().isoformat()}
        if job["screen"] == "s7":
            check = f"check:{job['context'].get('request_key')}"
            for obsolete in (check, f"reminder:{check}"):
                if jobs.get(obsolete, {}).get("state") == "pending":
                    jobs[obsolete] = {**jobs[obsolete], "state": "cancelled"}
        # Exactly one reminder for block 5; no idle or consultation-review nudges.
        if job["screen"] == "s5":
            context = job["context"]
            due = daytime(self.clock() + timedelta(days=2))
            expiry = context.get("expires_at")
            if not expiry or due < datetime.fromisoformat(expiry):
                jobs = schedule(jobs, f"reminder:{key}", "s59", due, context)
        await self.api.set_custom_attributes(conversation_id, {"scenario_followups": jobs})

    async def answer_current(self, conversation: dict) -> None:
        """Any reply to a survey, even free text or Human, stops its reminder."""
        current = attrs(conversation)
        job_key = (current.get("scenario") or {}).get("job_key")
        if not job_key:
            return
        jobs = dict(current.get("scenario_followups") or {})
        for key in (job_key, f"reminder:{job_key}"):
            if key in jobs:
                jobs[key] = {**jobs[key], "state": "answered"}
        changes = {"scenario_followups": jobs}
        if job_key.startswith("review:"):
            changes["consultation_reviewed"] = True
        await self.api.set_custom_attributes(conversation["id"], changes)

    @staticmethod
    def context(conversation: dict, job_key: str, job: dict) -> dict:
        current = attrs(conversation)
        context = {**job["context"], "job_key": job_key,
                   "consultation_reviewed": current.get("consultation_reviewed", False)}
        if context.get("aid_id") not in CERTIFICATES:
            request = (current.get("scenario_requests") or {}).get(context.get("request_key"), {})
            context["completed"] = request.get("state") == "completed"
        return context
