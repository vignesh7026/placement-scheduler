from src.generator import generate
from src.models import Company, InterviewStatus, Room, Student
from src.scheduler import ACTIVE_STATUSES, build_schedule


def _build(seed: int = 1):
    dataset = generate(seed=seed)
    companies = [Company(**c) for c in dataset["companies"]]
    students = [Student(**s) for s in dataset["students"]]
    rooms = [Room(**r) for r in dataset["rooms"]]
    return companies, students, rooms, build_schedule(companies, students, rooms)


def test_places_a_majority_of_interviews():
    *_, schedule = _build()
    total = len(schedule.interviews) + len(schedule.unscheduled)
    assert total > 0
    assert len(schedule.interviews) / total > 0.5


def test_no_student_double_booked():
    *_, schedule = _build()
    by_student: dict[str, list] = {}
    for iv in schedule.interviews:
        if iv.status not in ACTIVE_STATUSES:
            continue
        by_student.setdefault(iv.student_id, []).append(iv)
    for interviews in by_student.values():
        ordered = sorted(interviews, key=lambda i: i.start_time)
        for a, b in zip(ordered, ordered[1:]):
            assert a.end_time <= b.start_time, f"student clash: {a} vs {b}"


def test_no_panel_double_booked():
    *_, schedule = _build()
    by_panel: dict[str, list] = {}
    for iv in schedule.interviews:
        if iv.status not in ACTIVE_STATUSES:
            continue
        by_panel.setdefault(iv.panel_id, []).append(iv)
    for interviews in by_panel.values():
        ordered = sorted(interviews, key=lambda i: i.start_time)
        for a, b in zip(ordered, ordered[1:]):
            assert a.end_time <= b.start_time, f"panel clash: {a} vs {b}"


def test_no_room_double_booked():
    *_, schedule = _build()
    by_room: dict[str, list] = {}
    for iv in schedule.interviews:
        if iv.status not in ACTIVE_STATUSES:
            continue
        by_room.setdefault((iv.room_id, iv.day), []).append(iv)
    for interviews in by_room.values():
        ordered = sorted(interviews, key=lambda i: i.start_time)
        for a, b in zip(ordered, ordered[1:]):
            assert a.end_time <= b.start_time, f"room clash: {a} vs {b}"


def test_every_unscheduled_interview_has_a_reason():
    *_, schedule = _build()
    assert schedule.unscheduled
    for iv in schedule.unscheduled:
        assert iv.status == InterviewStatus.UNSCHEDULABLE
        assert iv.unschedulable_reason


def test_deterministic_with_fixed_seed():
    *_, schedule_a = _build(seed=7)
    *_, schedule_b = _build(seed=7)
    ids_a = sorted((i.student_id, i.company_id, i.start_time) for i in schedule_a.interviews)
    ids_b = sorted((i.student_id, i.company_id, i.start_time) for i in schedule_b.interviews)
    assert ids_a == ids_b
