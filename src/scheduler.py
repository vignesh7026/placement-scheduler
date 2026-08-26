"""
Builds an initial feasible schedule from a dataset.

APPROACH (decided — see README "Design decisions" for the full defense):
  Greedy construction ordered by scarcity:
    1. Sort companies by priority_tier (Day-1 mass recruiters first, then
       core, then niche), then by (num_students_shortlisted / num_panels)
       descending — the most contended companies claim slots first.
    2. Within a company, order students by how many companies shortlisted
       them (descending) — a most-constrained-variable heuristic: students
       who are in demand everywhere get first claim on slots, since they
       have the least schedule flexibility overall.
    3. For each (company, student) pair, walk that company's time grid
       (interview_duration_minutes blocks, 9:00-17:00, on preferred_day)
       and take the first slot where the student is free, some panel is
       free, and some room is free. Anything that can't be placed goes to
       `schedule.unscheduled` with a specific reason — never fail silently.

  Alternative considered: model as a CP-SAT constraint-satisfaction problem
  (OR-Tools) for better global optimality. Rejected for this assignment —
  greedy+repair is far easier to explain live and, critically, produces
  clean, explainable diffs on replan (a CP-SAT re-solve can reshuffle the
  entire schedule for one late company, which is exactly what the
  disturbance budget in replanner.py exists to prevent).

The slot-grid and conflict-tracking primitives here (`BusyTracker`,
`slot_grid`, `find_replacement_slot`) are the single source of truth for
"how do we find a free slot" — replanner.py imports and reuses them rather
than re-implementing the same logic, so the initial build and every replan
handler agree on what "feasible" means.
"""
from __future__ import annotations

import itertools
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from src.models import (
    Company,
    Interview,
    InterviewStatus,
    PriorityTier,
    Room,
    Schedule,
    SchedulingContext,
    Student,
)

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "generated"
DATASET_PATH = DATA_DIR / "dataset.json"
SCHEDULE_PATH = DATA_DIR / "schedule.json"

DAY_START_HOUR = 9
DAY_END_HOUR = 17

# Arbitrary Monday anchor purely so (day, hour) can become a real datetime —
# only the day *offset* is meaningful, the actual calendar date is not.
BASE_DATE = date(2026, 3, 2)

ACTIVE_STATUSES = {InterviewStatus.SCHEDULED, InterviewStatus.IN_PROGRESS, InterviewStatus.COMPLETED}

_TIER_RANK = {
    PriorityTier.DAY1_MASS_RECRUITER: 0,
    PriorityTier.CORE: 1,
    PriorityTier.NICHE: 2,
}


def day_window(day: int) -> tuple[datetime, datetime]:
    """Start/end datetime of the working day for a given day number (1-indexed)."""
    d = BASE_DATE + timedelta(days=day - 1)
    start = datetime(d.year, d.month, d.day, DAY_START_HOUR)
    end = datetime(d.year, d.month, d.day, DAY_END_HOUR)
    return start, end


def slot_grid(day: int, duration_minutes: int) -> list[tuple[datetime, datetime]]:
    """Back-to-back duration_minutes blocks covering the working day."""
    start, end = day_window(day)
    step = timedelta(minutes=duration_minutes)
    slots = []
    t = start
    while t + step <= end:
        slots.append((t, t + step))
        t += step
    return slots


def _overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


@dataclass
class BusyTracker:
    """
    Tracks who/what is booked when. Rebuildable from a Schedule's current
    interviews (`from_interviews`) so the replanner can see exactly what's
    committed right now, mutate it as it explores a fix, and discard the
    exploration if it turns out too disruptive.
    """

    student_busy: dict[tuple[str, int], list[tuple[datetime, datetime]]]
    room_busy: dict[tuple[str, int], list[tuple[datetime, datetime]]]
    panel_slots_used: dict[str, set[tuple[datetime, datetime]]]

    def __init__(self) -> None:
        self.student_busy = defaultdict(list)
        self.room_busy = defaultdict(list)
        self.panel_slots_used = defaultdict(set)

    @classmethod
    def from_interviews(cls, interviews: list[Interview]) -> "BusyTracker":
        tracker = cls()
        for interview in interviews:
            if interview.status in ACTIVE_STATUSES:
                tracker.book(interview)
        return tracker

    def book(self, interview: Interview) -> None:
        self.student_busy[(interview.student_id, interview.day)].append(
            (interview.start_time, interview.end_time)
        )
        self.room_busy[(interview.room_id, interview.day)].append(
            (interview.start_time, interview.end_time)
        )
        self.panel_slots_used[interview.panel_id].add((interview.start_time, interview.end_time))

    def unbook(self, interview: Interview) -> None:
        key_s = (interview.student_id, interview.day)
        key_r = (interview.room_id, interview.day)
        pair = (interview.start_time, interview.end_time)
        if pair in self.student_busy[key_s]:
            self.student_busy[key_s].remove(pair)
        if pair in self.room_busy[key_r]:
            self.room_busy[key_r].remove(pair)
        self.panel_slots_used[interview.panel_id].discard(pair)

    def student_free(self, student_id: str, day: int, start: datetime, end: datetime) -> bool:
        return all(not _overlaps(start, end, s, e) for s, e in self.student_busy[(student_id, day)])

    def room_free(self, room_id: str, day: int, start: datetime, end: datetime) -> bool:
        return all(not _overlaps(start, end, s, e) for s, e in self.room_busy[(room_id, day)])

    def panel_free(self, panel_id: str, start: datetime, end: datetime) -> bool:
        return (start, end) not in self.panel_slots_used[panel_id]

    def find_free_room(
        self,
        rooms: list[Room],
        day: int,
        start: datetime,
        end: datetime,
        exclude: frozenset[str] = frozenset(),
        offset: int = 0,
    ) -> str | None:
        n = len(rooms)
        for i in range(n):
            room = rooms[(offset + i) % n]
            if room.id in exclude:
                continue
            if self.room_free(room.id, day, start, end):
                return room.id
        return None


def find_replacement_slot(
    context: SchedulingContext,
    tracker: BusyTracker,
    company: Company,
    student_id: str,
    day: int,
    *,
    exclude_panels: frozenset[str] = frozenset(),
    exclude_rooms: frozenset[str] = frozenset(),
    earliest_start: datetime | None = None,
    room_offset: int = 0,
) -> tuple[str, str, datetime, datetime] | None:
    """
    Search company's grid for the next (panel, room, time) that's free for
    everyone involved. Shared by the initial builder's fallback path and
    every replan handler, so "feasible" means the same thing everywhere.
    """
    panel_ids = [p for p in context.company_panels[company.id] if p not in exclude_panels]
    if not panel_ids:
        return None
    for start, end in slot_grid(day, company.interview_duration_minutes):
        if earliest_start is not None and start < earliest_start:
            continue
        if not tracker.student_free(student_id, day, start, end):
            continue
        panel_id = next((p for p in panel_ids if tracker.panel_free(p, start, end)), None)
        if panel_id is None:
            continue
        room_id = tracker.find_free_room(
            context.rooms, day, start, end, exclude=exclude_rooms, offset=room_offset
        )
        if room_id is None:
            continue
        return panel_id, room_id, start, end
    return None


def load_dataset(path: Path = DATASET_PATH) -> tuple[list[Company], list[Student], list[Room], int]:
    raw = json.loads(path.read_text())
    companies = [Company(**c) for c in raw["companies"]]
    students = [Student(**s) for s in raw["students"]]
    rooms = [Room(**r) for r in raw["rooms"]]
    return companies, students, rooms, raw["num_days"]


def build_schedule(companies: list[Company], students: list[Student], rooms: list[Room]) -> Schedule:
    """Greedy construction — see module docstring for the ordering rationale."""
    num_days = max((c.preferred_day for c in companies), default=1)
    context = SchedulingContext(companies=companies, students=students, rooms=rooms, num_days=num_days)

    shortlisted_by_company: dict[str, list[Student]] = defaultdict(list)
    for student in students:
        for company_id in student.shortlisted_by:
            shortlisted_by_company[company_id].append(student)

    def scarcity_key(company: Company) -> tuple[int, float]:
        ratio = len(shortlisted_by_company[company.id]) / company.num_panels
        return (_TIER_RANK[company.priority_tier], -ratio)

    ordered_companies = sorted(companies, key=scarcity_key)

    schedule = Schedule()
    tracker = BusyTracker()
    counter = itertools.count(1)

    for room_offset, company in enumerate(ordered_companies):
        candidates = sorted(
            shortlisted_by_company[company.id], key=lambda s: (-len(s.shortlisted_by), s.id)
        )
        grid = slot_grid(company.preferred_day, company.interview_duration_minutes)
        panel_ids = context.company_panels[company.id]

        for student in candidates:
            placed_slot = None
            for start, end in grid:
                if not tracker.student_free(student.id, company.preferred_day, start, end):
                    continue
                panel_id = next((p for p in panel_ids if tracker.panel_free(p, start, end)), None)
                if panel_id is None:
                    continue
                room_id = tracker.find_free_room(
                    rooms, company.preferred_day, start, end, offset=room_offset
                )
                if room_id is None:
                    continue
                placed_slot = (panel_id, room_id, start, end)
                break

            if placed_slot is not None:
                panel_id, room_id, start, end = placed_slot
                interview = Interview(
                    id=f"I{next(counter):05d}",
                    company_id=company.id,
                    panel_id=panel_id,
                    student_id=student.id,
                    room_id=room_id,
                    day=company.preferred_day,
                    start_time=start,
                    end_time=end,
                    status=InterviewStatus.SCHEDULED,
                )
                tracker.book(interview)
                schedule.interviews.append(interview)
            else:
                day_start, day_end = day_window(company.preferred_day)
                schedule.unscheduled.append(
                    Interview(
                        id=f"I{next(counter):05d}",
                        company_id=company.id,
                        panel_id="UNASSIGNED",
                        student_id=student.id,
                        room_id="UNASSIGNED",
                        day=company.preferred_day,
                        start_time=day_start,
                        end_time=day_end,
                        status=InterviewStatus.UNSCHEDULABLE,
                        unschedulable_reason=(
                            f"No common free slot with an available panel and room on day "
                            f"{company.preferred_day} within {DAY_START_HOUR}:00-{DAY_END_HOUR}:00 "
                            f"(checked {len(grid)} slots x {len(panel_ids)} panels)."
                        ),
                    )
                )

    return schedule


def main() -> None:
    companies, students, rooms, _num_days = load_dataset()
    schedule = build_schedule(companies, students, rooms)
    SCHEDULE_PATH.write_text(
        json.dumps(
            {
                "interviews": [i.__dict__ for i in schedule.interviews],
                "unscheduled": [i.__dict__ for i in schedule.unscheduled],
                "version": schedule.version,
            },
            indent=2,
            default=str,
        )
    )
    total = len(schedule.interviews) + len(schedule.unscheduled)
    pct = (len(schedule.interviews) / total * 100) if total else 0.0
    print(
        f"Scheduled {len(schedule.interviews)} interviews, "
        f"{len(schedule.unscheduled)} unschedulable "
        f"({pct:.1f}% placed) -> {SCHEDULE_PATH}"
    )


if __name__ == "__main__":
    main()
