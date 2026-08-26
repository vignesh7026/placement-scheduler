from src.generator import generate
from src.models import Company, InterviewStatus, ReplanEvent, Room, SchedulingContext, Student
from src.notifications import draft_notifications
from src.replanner import apply_disruption
from src.scheduler import ACTIVE_STATUSES, build_schedule


def _setup(seed: int = 1):
    dataset = generate(seed=seed)
    companies = [Company(**c) for c in dataset["companies"]]
    students = [Student(**s) for s in dataset["students"]]
    rooms = [Room(**r) for r in dataset["rooms"]]
    schedule = build_schedule(companies, students, rooms)
    context = SchedulingContext(companies=companies, students=students, rooms=rooms, num_days=dataset["num_days"])
    return schedule, context


def test_empty_diff_gives_explanatory_text_not_blank():
    schedule, context = _setup()
    event = ReplanEvent(kind="student_withdrew", payload={"student_ids": []})
    diff = apply_disruption(schedule, event, context)
    text = draft_notifications(diff, context, event)
    assert text
    assert "No interviews were affected" in text


def test_cancelled_interview_produces_a_student_message():
    schedule, context = _setup()
    student_id = next(iv.student_id for iv in schedule.interviews if iv.status in ACTIVE_STATUSES)
    student_name = context.student_by_id[student_id].name

    event = ReplanEvent(kind="student_withdrew", payload={"student_id": student_id})
    diff = apply_disruption(schedule, event, context)
    text = draft_notifications(diff, context, event)

    assert student_name in text
    assert "cancelled" in text.lower()


def test_company_summary_line_present_when_companies_affected():
    schedule, context = _setup()
    student_id = next(iv.student_id for iv in schedule.interviews if iv.status in ACTIVE_STATUSES)
    event = ReplanEvent(kind="student_withdrew", payload={"student_id": student_id})
    diff = apply_disruption(schedule, event, context)
    text = draft_notifications(diff, context, event)

    assert "Company summary:" in text
    assert "coordinator" in text
