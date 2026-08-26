"""
Quality metrics for a Schedule. Definitions (also documented in the README):

  - pct_scheduled: active (non-cancelled) interviews / (active + unscheduled)
  - student_clash_count: students with 2+ *active* interviews overlapping in
      time. Should always be 0 if the scheduler/replanner are correct —
      surfaced on the dashboard as a correctness sanity check, not a
      "quality" number to optimize.
  - room_utilisation: booked-minutes / available-minutes, per room and
      overall. Available minutes = num_days x (DAY_END_HOUR-DAY_START_HOUR)
      x 60, i.e. every room is assumed available the whole working week.
  - avg_student_wait_minutes: mean gap between a student's consecutive
      same-day interviews (idle time waiting around campus). Students with
      fewer than 2 interviews on a day don't contribute a gap.
  - replan_churn_pct: ReplanDiff.churn_count as a fraction of the schedule's
      active interview count, since "40 interviews moved" reads very
      differently against 200 total vs 2000 total.
"""
from __future__ import annotations

from collections import defaultdict

from src.models import InterviewStatus, ReplanDiff, Schedule, SchedulingContext
from src.scheduler import ACTIVE_STATUSES, DAY_END_HOUR, DAY_START_HOUR


def _active_interviews(schedule: Schedule) -> list:
    return [i for i in schedule.interviews if i.status in ACTIVE_STATUSES]


def pct_scheduled(schedule: Schedule) -> float:
    active = _active_interviews(schedule)
    total = len(active) + len(schedule.unscheduled)
    if total == 0:
        return 0.0
    return len(active) / total


def student_clash_count(schedule: Schedule) -> int:
    by_student: dict[str, list] = defaultdict(list)
    for interview in _active_interviews(schedule):
        by_student[interview.student_id].append(interview)

    clashed = 0
    for interviews in by_student.values():
        if len(interviews) < 2:
            continue
        ordered = sorted(interviews, key=lambda i: i.start_time)
        for a, b in zip(ordered, ordered[1:]):
            if a.start_time < b.end_time and b.start_time < a.end_time:
                clashed += 1
                break
    return clashed


def room_utilisation(schedule: Schedule, context: SchedulingContext) -> dict[str, float]:
    available_minutes = context.num_days * (DAY_END_HOUR - DAY_START_HOUR) * 60
    booked: dict[str, float] = defaultdict(float)
    for interview in _active_interviews(schedule):
        minutes = (interview.end_time - interview.start_time).total_seconds() / 60
        booked[interview.room_id] += minutes

    result = {}
    for room in context.rooms:
        result[room.id] = (booked[room.id] / available_minutes) if available_minutes else 0.0

    total_available = available_minutes * len(context.rooms)
    total_booked = sum(booked.values())
    result["OVERALL"] = (total_booked / total_available) if total_available else 0.0
    return result


def avg_student_wait_minutes(schedule: Schedule) -> float:
    by_student_day: dict[tuple[str, int], list] = defaultdict(list)
    for interview in _active_interviews(schedule):
        by_student_day[(interview.student_id, interview.day)].append(interview)

    gaps: list[float] = []
    for interviews in by_student_day.values():
        if len(interviews) < 2:
            continue
        ordered = sorted(interviews, key=lambda i: i.start_time)
        for a, b in zip(ordered, ordered[1:]):
            gap = (b.start_time - a.end_time).total_seconds() / 60
            if gap > 0:
                gaps.append(gap)

    return sum(gaps) / len(gaps) if gaps else 0.0


def replan_churn_pct(diff: ReplanDiff, schedule: Schedule) -> float:
    total = len(_active_interviews(schedule)) or 1
    return diff.churn_count / total


def tight_turnarounds(schedule: Schedule, threshold_minutes: float = 15.0) -> list[dict]:
    """
    Students whose gap between consecutive same-day interviews is under
    `threshold_minutes` — not a clash (never allowed), but a real risk: one
    company running a few minutes over makes the student late to the next.
    Surfaced on the dashboard as a proactive "flag before it happens" list,
    distinct from student_clash_count (which is a correctness alarm for
    something that should never occur at all).
    """
    by_student_day: dict[tuple[str, int], list] = defaultdict(list)
    for interview in _active_interviews(schedule):
        by_student_day[(interview.student_id, interview.day)].append(interview)

    flags = []
    for (student_id, day), interviews in by_student_day.items():
        if len(interviews) < 2:
            continue
        ordered = sorted(interviews, key=lambda i: i.start_time)
        for a, b in zip(ordered, ordered[1:]):
            gap = (b.start_time - a.end_time).total_seconds() / 60
            if 0 <= gap < threshold_minutes:
                flags.append(
                    {
                        "student_id": student_id,
                        "day": day,
                        "gap_minutes": gap,
                        "first_company_id": a.company_id,
                        "first_end": a.end_time,
                        "second_company_id": b.company_id,
                        "second_start": b.start_time,
                    }
                )
    return sorted(flags, key=lambda f: f["gap_minutes"])


def schedule_summary(schedule: Schedule, context: SchedulingContext) -> dict:
    """Convenience bundle for the dashboard's top metrics row."""
    utilisation = room_utilisation(schedule, context)
    return {
        "scheduled": len(_active_interviews(schedule)),
        "unscheduled": len(schedule.unscheduled),
        "cancelled": len([i for i in schedule.interviews if i.status == InterviewStatus.CANCELLED]),
        "pct_scheduled": pct_scheduled(schedule),
        "student_clash_count": student_clash_count(schedule),
        "room_utilisation": utilisation,
        "overall_room_utilisation": utilisation["OVERALL"],
        "avg_student_wait_minutes": avg_student_wait_minutes(schedule),
        "tight_turnarounds": tight_turnarounds(schedule),
    }
