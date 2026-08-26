from src.generator import generate
from src.metrics import (
    avg_student_wait_minutes,
    pct_scheduled,
    room_utilisation,
    schedule_summary,
    student_clash_count,
)
from src.models import Company, ReplanEvent, Room, SchedulingContext, Student
from src.replanner import apply_disruption
from src.scheduler import build_schedule


def _setup(seed: int = 1):
    dataset = generate(seed=seed)
    companies = [Company(**c) for c in dataset["companies"]]
    students = [Student(**s) for s in dataset["students"]]
    rooms = [Room(**r) for r in dataset["rooms"]]
    schedule = build_schedule(companies, students, rooms)
    context = SchedulingContext(companies=companies, students=students, rooms=rooms, num_days=dataset["num_days"])
    return schedule, context


def test_pct_scheduled_in_range():
    schedule, _ = _setup()
    assert 0.0 <= pct_scheduled(schedule) <= 1.0


def test_fresh_build_has_no_clashes():
    schedule, _ = _setup()
    assert student_clash_count(schedule) == 0


def test_room_utilisation_bounds():
    schedule, context = _setup()
    utilisation = room_utilisation(schedule, context)
    assert set(utilisation) == {r.id for r in context.rooms} | {"OVERALL"}
    for value in utilisation.values():
        assert 0.0 <= value <= 1.0


def test_avg_wait_non_negative():
    schedule, _ = _setup()
    assert avg_student_wait_minutes(schedule) >= 0.0


def test_cancelled_interviews_excluded_from_pct_scheduled():
    # A withdrawal can backfill freed slots from the unscheduled waitlist, so
    # pct_scheduled isn't guaranteed to drop — what must hold is that the
    # withdrawn student's own interviews never count as "scheduled" again,
    # and the metric stays in bounds either way.
    schedule, context = _setup()
    student_id = next(iv.student_id for iv in schedule.interviews)
    assert 0.0 <= pct_scheduled(schedule) <= 1.0
    apply_disruption(
        schedule,
        ReplanEvent(kind="student_withdrew", payload={"student_id": student_id}),
        context,
    )
    assert 0.0 <= pct_scheduled(schedule) <= 1.0
    assert all(
        iv.status.value != "scheduled" for iv in schedule.interviews if iv.student_id == student_id
    )


def test_schedule_summary_bundles_everything():
    schedule, context = _setup()
    summary = schedule_summary(schedule, context)
    assert set(summary) == {
        "scheduled",
        "unscheduled",
        "cancelled",
        "pct_scheduled",
        "student_clash_count",
        "room_utilisation",
        "overall_room_utilisation",
        "avg_student_wait_minutes",
        "tight_turnarounds",
    }
