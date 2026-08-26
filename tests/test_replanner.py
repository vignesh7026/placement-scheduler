import pytest

from src.generator import generate
from src.models import Company, InterviewStatus, ReplanEvent, Room, SchedulingContext, Student
from src.metrics import student_clash_count
from src.replanner import ReplanBudgetExceeded, apply_disruption
from src.scheduler import ACTIVE_STATUSES, build_schedule


def _setup(seed: int = 1):
    dataset = generate(seed=seed)
    companies = [Company(**c) for c in dataset["companies"]]
    students = [Student(**s) for s in dataset["students"]]
    rooms = [Room(**r) for r in dataset["rooms"]]
    schedule = build_schedule(companies, students, rooms)
    context = SchedulingContext(companies=companies, students=students, rooms=rooms, num_days=dataset["num_days"])
    return schedule, context


def _active(schedule):
    return [i for i in schedule.interviews if i.status in ACTIVE_STATUSES]


def test_company_late_shifts_times_without_clashes():
    schedule, context = _setup()
    company_id = _active(schedule)[0].company_id
    before_count = len(_active(schedule))

    event = ReplanEvent(kind="company_late", payload={"company_id": company_id, "delay_minutes": 15})
    diff = apply_disruption(schedule, event, context, force=True)

    assert diff.affected_companies == {company_id}
    assert student_clash_count(schedule) == 0
    assert len(_active(schedule)) + len(schedule.unscheduled) >= before_count


def test_panel_dropped_redistributes_within_company():
    schedule, context = _setup()
    panel_id = next(iv.panel_id for iv in _active(schedule))
    company_id = context.panel_to_company[panel_id]

    event = ReplanEvent(kind="panel_dropped", payload={"panel_id": panel_id})
    diff = apply_disruption(schedule, event, context, force=True)

    assert all(iv.panel_id != panel_id for iv in _active(schedule))
    assert student_clash_count(schedule) == 0
    for _before, after in diff.moved:
        assert after.company_id == company_id


def test_student_withdrew_cancels_and_never_exceeds_budget():
    schedule, context = _setup()
    student_id = next(iv.student_id for iv in _active(schedule))
    direct_count = len([iv for iv in _active(schedule) if iv.student_id == student_id])

    event = ReplanEvent(kind="student_withdrew", payload={"student_id": student_id})
    diff = apply_disruption(schedule, event, context)  # no force — must fit default budget

    assert len(diff.cancelled) == direct_count
    assert diff.churn_count == direct_count
    assert all(iv.student_id != student_id for iv in _active(schedule))
    assert student_clash_count(schedule) == 0


def test_room_unavailable_reassigns_room_first():
    schedule, context = _setup()
    room_id = next(iv.room_id for iv in _active(schedule))
    day = next(iv.day for iv in _active(schedule) if iv.room_id == room_id)

    event = ReplanEvent(kind="room_unavailable", payload={"room_id": room_id, "day": day})
    diff = apply_disruption(schedule, event, context, force=True)

    assert all(not (iv.room_id == room_id and iv.day == day) for iv in _active(schedule))
    assert student_clash_count(schedule) == 0


def test_dropping_a_mass_recruiter_panel_can_exceed_budget():
    schedule, context = _setup()
    # find the panel with the most active interviews — a mass recruiter's
    mass_panels: dict[str, int] = {}
    for iv in _active(schedule):
        mass_panels[iv.panel_id] = mass_panels.get(iv.panel_id, 0) + 1
    busiest_panel = max(mass_panels, key=mass_panels.get)

    event = ReplanEvent(kind="panel_dropped", payload={"panel_id": busiest_panel})
    with pytest.raises(ReplanBudgetExceeded) as excinfo:
        apply_disruption(schedule, event, context)

    assert excinfo.value.diff.churn_count > excinfo.value.budget
    # nothing committed
    assert all(iv.panel_id != "" for iv in schedule.interviews)


def test_unknown_disruption_kind_raises():
    schedule, context = _setup()
    event = ReplanEvent(kind="meteor_strike", payload={})
    with pytest.raises(ValueError):
        apply_disruption(schedule, event, context)
