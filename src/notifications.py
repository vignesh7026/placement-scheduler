"""
Turns a ReplanDiff into copy-pasteable, student/company-facing message
drafts. The assignment brief requires a replan's diff to show "who is
affected, and who needs to be informed" (see README) — this is the
"informed" half: instead of the coordinator reading a table of ids and
composing messages by hand under time pressure, they get ready-to-send
text for every affected party in one block.

Pure function, no Streamlit/UI concerns — the dashboard just renders the
returned string (`app.py` puts it in an `st.code` block, which gives a
free copy-to-clipboard button).
"""
from __future__ import annotations

from src.models import Interview, ReplanDiff, ReplanEvent, SchedulingContext

_KIND_LABELS = {
    "company_late": "the company running late",
    "panel_dropped": "a panel dropping out",
    "student_withdrew": "another student withdrawing",
    "room_unavailable": "the room becoming unavailable",
}


def _slot(interview: Interview) -> str:
    return f"Day {interview.day}, {interview.start_time:%H:%M}-{interview.end_time:%H:%M}"


def _company_name(context: SchedulingContext, company_id: str) -> str:
    company = context.company_by_id.get(company_id)
    return company.name if company else company_id


def _student_name(context: SchedulingContext, student_id: str) -> str:
    student = context.student_by_id.get(student_id)
    return student.name if student else student_id


def draft_notifications(diff: ReplanDiff, context: SchedulingContext, event: ReplanEvent) -> str:
    """One formatted text block: a message per affected interview, plus a
    per-company summary. Empty diffs return an explanatory one-liner rather
    than an empty string, so the UI never renders a blank code block."""
    cause = _KIND_LABELS.get(event.kind, event.kind)
    lines: list[str] = []

    for before, after in diff.moved:
        student = _student_name(context, before.student_id)
        company = _company_name(context, before.company_id)
        lines.append(
            f"To {student}: your interview with {company} has moved from "
            f"{_slot(before)} to {_slot(after)}, room {after.room_id}. "
            f"This is due to {cause}. Please arrive 10 minutes early."
        )

    for interview in diff.cancelled:
        student = _student_name(context, interview.student_id)
        company = _company_name(context, interview.company_id)
        lines.append(
            f"To {student}: your interview with {company} "
            f"({_slot(interview)}) has been cancelled. If this wasn't your "
            f"own withdrawal, we'll follow up if a new slot opens."
        )

    for interview in diff.newly_unscheduled:
        student = _student_name(context, interview.student_id)
        company = _company_name(context, interview.company_id)
        lines.append(
            f"To {student}: we could not find another slot for your "
            f"interview with {company}, originally {_slot(interview)}. "
            f"Reason: {interview.unschedulable_reason or cause}."
        )

    for interview in diff.backfilled:
        student = _student_name(context, interview.student_id)
        company = _company_name(context, interview.company_id)
        lines.append(
            f"To {student}: good news — a slot opened up for your interview "
            f"with {company} at {_slot(interview)}, room {interview.room_id}. "
            f"Please confirm you can attend."
        )

    if diff.affected_companies:
        lines.append("")
        lines.append("Company summary:")
        touched_by_company: dict[str, int] = {}
        for before, _after in diff.moved:
            touched_by_company[before.company_id] = touched_by_company.get(before.company_id, 0) + 1
        for interview in diff.cancelled + diff.newly_unscheduled:
            touched_by_company[interview.company_id] = touched_by_company.get(interview.company_id, 0) + 1
        for company_id in sorted(diff.affected_companies):
            count = touched_by_company.get(company_id, 0)
            company = _company_name(context, company_id)
            lines.append(f"To {company} coordinator: {count} of your interviews were affected by {cause}.")

    if not lines:
        return f"No interviews were affected by this replan ({cause}) — nothing to send."

    return "\n\n".join(lines)
