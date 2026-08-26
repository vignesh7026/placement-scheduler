"""
Handles the four required disruption types and produces a ReplanDiff.

This is the heart of the assignment — the defense session will inject a
live disruption and you replan in front of the panel, so this needs to be
fast, explainable, and minimally disruptive.

DISTURBANCE BUDGET (decided — see README):
  Every handler tries the cheapest fix first — same room/panel, shifted
  time; same time, different room; same company, different panel — before
  falling back to `scheduler.find_replacement_slot` (a full search of the
  company's grid). Handlers work on a *copy* of the schedule's interview
  list (via BusyTracker.from_interviews + dataclasses.replace, never
  mutating the committed Interview objects in place), so nothing is written
  back until the total churn is known.

  If a fix's `churn_count` is within `budget` (default DEFAULT_CHURN_BUDGET),
  it's committed automatically. If it would exceed the budget, nothing is
  committed and `ReplanBudgetExceeded` is raised carrying the *proposed*
  diff, so the caller (the dashboard) can show the coordinator exactly what
  it would cost and let them explicitly force it (`force=True`) rather than
  a 2-hour delay silently cascading into reshuffling half the schedule.

  `churn_count = len(moved) + len(cancelled) + len(newly_unscheduled)` —
  deliberately wider than the field comment in models.py, which only
  mentions moved+cancelled. Leaving newly_unscheduled out would let a
  replan silently orphan already-scheduled interviews without ever
  tripping the budget, which defeats the point of having one.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from src.models import (
    Interview,
    InterviewStatus,
    ReplanDiff,
    ReplanEvent,
    Schedule,
    SchedulingContext,
)
from src.scheduler import ACTIVE_STATUSES, BusyTracker, DAY_END_HOUR, day_window, find_replacement_slot

DEFAULT_CHURN_BUDGET = 20


class ReplanBudgetExceeded(Exception):
    """
    Raised instead of silently committing a replan whose churn exceeds the
    budget. `diff` is the proposed (uncommitted) ReplanDiff — the schedule
    passed to apply_disruption is left untouched. Re-call with force=True
    to commit it anyway.
    """

    def __init__(self, diff: ReplanDiff, budget: int):
        self.diff = diff
        self.budget = budget
        super().__init__(f"Replan would touch {diff.churn_count} interviews, exceeding budget of {budget}")


def apply_disruption(
    schedule: Schedule,
    event: ReplanEvent,
    context: SchedulingContext,
    *,
    force: bool = False,
    budget: int = DEFAULT_CHURN_BUDGET,
) -> ReplanDiff:
    """Dispatch to the right handler, dry-run it, and commit if within budget."""
    handlers = {
        "company_late": _handle_company_late,
        "panel_dropped": _handle_panel_dropped,
        "student_withdrew": _handle_student_withdrew,
        "room_unavailable": _handle_room_unavailable,
    }
    handler = handlers.get(event.kind)
    if handler is None:
        raise ValueError(f"Unknown disruption kind: {event.kind}")

    working: list[Interview | None] = list(schedule.interviews)
    unscheduled = list(schedule.unscheduled)
    index_by_id = {iv.id: idx for idx, iv in enumerate(working)}
    tracker = BusyTracker.from_interviews(schedule.interviews)
    diff = ReplanDiff()

    handler(working, unscheduled, tracker, context, event.payload, diff, index_by_id)

    diff.churn_count = len(diff.moved) + len(diff.cancelled) + len(diff.newly_unscheduled)

    if diff.churn_count > budget and not force:
        raise ReplanBudgetExceeded(diff, budget)

    schedule.interviews = [iv for iv in working if iv is not None]
    schedule.unscheduled = unscheduled
    schedule.version += 1
    return diff


def _mark_unschedulable(
    working: list[Interview | None],
    unscheduled: list[Interview],
    tracker: BusyTracker,
    diff: ReplanDiff,
    index_by_id: dict[str, int],
    old: Interview,
    reason: str,
) -> None:
    unsched = replace(
        old,
        status=InterviewStatus.UNSCHEDULABLE,
        unschedulable_reason=reason,
        panel_id="UNASSIGNED",
        room_id="UNASSIGNED",
    )
    working[index_by_id[old.id]] = None
    unscheduled.append(unsched)
    diff.newly_unscheduled.append(unsched)
    diff.affected_students.add(old.student_id)
    diff.affected_companies.add(old.company_id)


def _move(
    working: list[Interview | None],
    tracker: BusyTracker,
    diff: ReplanDiff,
    index_by_id: dict[str, int],
    old: Interview,
    new: Interview,
) -> None:
    working[index_by_id[old.id]] = new
    tracker.book(new)
    diff.moved.append((old, new))
    diff.affected_students.add(old.student_id)
    diff.affected_companies.add(old.company_id)


def _handle_company_late(working, unscheduled, tracker, context, payload, diff, index_by_id) -> None:
    # payload: {"company_id": str, "delay_minutes": int}
    company_id = payload["company_id"]
    company = context.company_by_id.get(company_id)
    if company is None:
        raise ValueError(f"Unknown company_id: {company_id}")
    delay = int(payload["delay_minutes"])
    delta = timedelta(minutes=delay)
    _, day_end = day_window(company.preferred_day)

    targets = sorted(
        (iv for iv in working if iv is not None and iv.company_id == company_id and iv.status in ACTIVE_STATUSES),
        key=lambda i: i.start_time,
    )

    for old in targets:
        new_start = old.start_time + delta
        new_end = old.end_time + delta

        if new_end > day_end:
            reason = (
                f"Company running {delay} min late pushed this interview past "
                f"{DAY_END_HOUR}:00 on day {company.preferred_day}."
            )
            _mark_unschedulable(working, unscheduled, tracker, diff, index_by_id, old, reason)
            continue

        tracker.unbook(old)

        if (
            tracker.room_free(old.room_id, old.day, new_start, new_end)
            and tracker.panel_free(old.panel_id, new_start, new_end)
            and tracker.student_free(old.student_id, old.day, new_start, new_end)
        ):
            new = replace(old, start_time=new_start, end_time=new_end)
            _move(working, tracker, diff, index_by_id, old, new)
            continue

        found = find_replacement_slot(context, tracker, company, old.student_id, old.day, earliest_start=new_start)
        if found is not None:
            panel_id, room_id, start, end = found
            new = replace(old, panel_id=panel_id, room_id=room_id, start_time=start, end_time=end)
            _move(working, tracker, diff, index_by_id, old, new)
            continue

        reason = (
            f"Company running {delay} min late; no free panel/room slot after "
            f"{new_start.strftime('%H:%M')} on day {company.preferred_day}."
        )
        _mark_unschedulable(working, unscheduled, tracker, diff, index_by_id, old, reason)

    company.arrival_delay_minutes += delay


def _handle_panel_dropped(working, unscheduled, tracker, context, payload, diff, index_by_id) -> None:
    # payload: {"panel_id": str}
    panel_id = payload["panel_id"]
    company_id = context.panel_to_company.get(panel_id)
    if company_id is None:
        raise ValueError(f"Unknown panel_id: {panel_id}")
    company = context.company_by_id[company_id]
    other_panels = [p for p in context.company_panels[company_id] if p != panel_id]

    targets = sorted(
        (iv for iv in working if iv is not None and iv.panel_id == panel_id and iv.status in ACTIVE_STATUSES),
        key=lambda i: i.start_time,
    )

    for old in targets:
        tracker.unbook(old)

        alt_panel = next((p for p in other_panels if tracker.panel_free(p, old.start_time, old.end_time)), None)
        if alt_panel is not None:
            new = replace(old, panel_id=alt_panel)
            _move(working, tracker, diff, index_by_id, old, new)
            continue

        found = find_replacement_slot(
            context, tracker, company, old.student_id, old.day, exclude_panels=frozenset({panel_id})
        )
        if found is not None:
            p, r, s, e = found
            new = replace(old, panel_id=p, room_id=r, start_time=s, end_time=e)
            _move(working, tracker, diff, index_by_id, old, new)
            continue

        reason = f"Panel {panel_id} dropped; no alternate panel/slot available on day {old.day}."
        _mark_unschedulable(working, unscheduled, tracker, diff, index_by_id, old, reason)


def _handle_student_withdrew(working, unscheduled, tracker, context, payload, diff, index_by_id) -> None:
    # payload: {"student_id": str} for one student, or {"student_ids": [str, ...]}
    # for a batch (e.g. "15 students just withdrew" as a single disruption, so
    # its total churn is checked against the budget as one thing rather than
    # as 15 individually-small, individually-under-budget replans).
    student_ids = payload.get("student_ids")
    if student_ids is None:
        student_ids = [payload["student_id"]]
    student_id_set = set(student_ids)

    freed: list[Interview] = []
    for old in list(working):
        if old is None or old.student_id not in student_id_set or old.status not in ACTIVE_STATUSES:
            continue
        cancelled = replace(old, status=InterviewStatus.CANCELLED)
        working[index_by_id[old.id]] = cancelled
        tracker.unbook(old)
        diff.cancelled.append(cancelled)
        diff.affected_students.add(old.student_id)
        diff.affected_companies.add(old.company_id)
        freed.append(old)

    # Bonus: backfill each freed slot from the unscheduled waitlist — a
    # withdrawal is the one disruption that can *only* free capacity, so
    # promoting a waiting student costs nothing extra against the budget.
    # Withdrawing students themselves are never eligible candidates.
    used_candidates: set[str] = set()
    for old in freed:
        candidate = next(
            (
                u
                for u in unscheduled
                if u.id not in used_candidates
                and u.student_id not in student_id_set
                and u.company_id == old.company_id
                and u.status == InterviewStatus.UNSCHEDULABLE
                and tracker.student_free(u.student_id, old.day, old.start_time, old.end_time)
            ),
            None,
        )
        if candidate is None:
            continue
        promoted = replace(
            candidate,
            panel_id=old.panel_id,
            room_id=old.room_id,
            day=old.day,
            start_time=old.start_time,
            end_time=old.end_time,
            status=InterviewStatus.SCHEDULED,
            unschedulable_reason=None,
        )
        working.append(promoted)
        tracker.book(promoted)
        unscheduled.remove(candidate)
        used_candidates.add(candidate.id)
        diff.backfilled.append(promoted)
        diff.affected_students.add(promoted.student_id)
        diff.affected_companies.add(old.company_id)


def _handle_room_unavailable(working, unscheduled, tracker, context, payload, diff, index_by_id) -> None:
    # payload: {"room_id": str, "day": int}
    room_id = payload["room_id"]
    day = int(payload["day"])

    targets = sorted(
        (
            iv
            for iv in working
            if iv is not None and iv.room_id == room_id and iv.day == day and iv.status in ACTIVE_STATUSES
        ),
        key=lambda i: i.start_time,
    )

    for old in targets:
        company = context.company_by_id.get(old.company_id)
        tracker.unbook(old)

        alt_room = tracker.find_free_room(
            context.rooms, old.day, old.start_time, old.end_time, exclude=frozenset({room_id})
        )
        if alt_room is not None:
            new = replace(old, room_id=alt_room)
            _move(working, tracker, diff, index_by_id, old, new)
            continue

        found = (
            find_replacement_slot(
                context, tracker, company, old.student_id, old.day, exclude_rooms=frozenset({room_id})
            )
            if company is not None
            else None
        )
        if found is not None:
            p, r, s, e = found
            new = replace(old, panel_id=p, room_id=r, start_time=s, end_time=e)
            _move(working, tracker, diff, index_by_id, old, new)
            continue

        reason = f"Room {room_id} unavailable on day {day}; no alternate room/slot found."
        _mark_unschedulable(working, unscheduled, tracker, diff, index_by_id, old, reason)
