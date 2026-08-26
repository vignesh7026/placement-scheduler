"""
Domain model for the Placement Week Scheduler.

Kept deliberately simple (plain dataclasses, no ORM) — the assignment is
graded on scheduling/replanning logic, not persistence layer design.
Swap in a DB later if the dashboard needs to survive restarts.

Panels have no separate dataclass: they carry no attributes beyond which
company they belong to, so they're represented as plain id strings
(f"{company.id}-P{i:02d}") minted from Company.num_panels. See
SchedulingContext.company_panels / panel_to_company below.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


class PriorityTier(str, Enum):
    """Mass recruiters get first claim on Day-1 slots."""
    DAY1_MASS_RECRUITER = "day1_mass_recruiter"
    CORE = "core"
    NICHE = "niche"


class InterviewStatus(str, Enum):
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"       # e.g. student withdrew
    UNSCHEDULABLE = "unschedulable"  # could not be placed — never fail silently


@dataclass
class Room:
    id: str
    capacity: int = 1  # concurrent panels the room can host (usually 1)


@dataclass
class Company:
    id: str
    name: str
    priority_tier: PriorityTier
    cgpa_cutoff: float
    interview_duration_minutes: int
    num_panels: int
    preferred_day: int  # 1..4 — Day-1 companies are mass recruiters
    arrival_delay_minutes: int = 0  # set >0 to simulate a late start


@dataclass
class Student:
    id: str
    name: str
    branch: str
    cgpa: float
    shortlisted_by: list[str] = field(default_factory=list)  # company ids
    withdrawn: bool = False  # e.g. accepted an offer mid-day


@dataclass
class Interview:
    id: str
    company_id: str
    panel_id: str
    student_id: str
    room_id: str
    day: int
    start_time: datetime
    end_time: datetime
    status: InterviewStatus = InterviewStatus.SCHEDULED
    unschedulable_reason: Optional[str] = None


@dataclass
class Schedule:
    """A full assignment of interviews, plus anything that couldn't be placed."""
    interviews: list[Interview] = field(default_factory=list)
    unscheduled: list[Interview] = field(default_factory=list)  # reason set on each
    version: int = 1
    generated_at: datetime = field(default_factory=datetime.now)


@dataclass
class ReplanEvent:
    """One disruption to react to. Extend this as you add disruption types."""
    kind: str  # "company_late" | "panel_dropped" | "student_withdrew" | "room_unavailable"
    payload: dict


@dataclass
class ReplanDiff:
    """What changed between schedule versions — the coordinator reads this, not raw JSON."""
    moved: list[tuple[Interview, Interview]] = field(default_factory=list)  # (before, after)
    cancelled: list[Interview] = field(default_factory=list)
    newly_unscheduled: list[Interview] = field(default_factory=list)
    backfilled: list[Interview] = field(default_factory=list)  # promoted from unscheduled into a freed slot
    affected_students: set[str] = field(default_factory=set)
    affected_companies: set[str] = field(default_factory=set)
    # len(moved) + len(cancelled) + len(newly_unscheduled) — deliberately includes
    # newly_unscheduled (a scheduled interview getting orphaned by a replan IS churn;
    # excluding it would let a replan silently unschedule dozens of interviews without
    # ever tripping the disturbance budget). See README "Replan disturbance budget".
    churn_count: int = 0


@dataclass
class SchedulingContext:
    """
    Bundles the full dataset (companies/students/rooms) plus fast id lookups.

    The Schedule alone isn't enough for replanning — e.g. reassigning a
    dropped panel's interviews needs to know the company's *other* panel
    ids, and that's derived from Company.num_panels, not from the Schedule.
    Built once after loading a dataset and threaded through both the
    initial build and every replan call.
    """
    companies: list[Company]
    students: list[Student]
    rooms: list[Room]
    num_days: int

    company_by_id: dict[str, Company] = field(default_factory=dict, repr=False)
    student_by_id: dict[str, Student] = field(default_factory=dict, repr=False)
    room_by_id: dict[str, Room] = field(default_factory=dict, repr=False)
    company_panels: dict[str, list[str]] = field(default_factory=dict, repr=False)
    panel_to_company: dict[str, str] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self.company_by_id = {c.id: c for c in self.companies}
        self.student_by_id = {s.id: s for s in self.students}
        self.room_by_id = {r.id: r for r in self.rooms}
        for company in self.companies:
            panel_ids = [f"{company.id}-P{i:02d}" for i in range(1, company.num_panels + 1)]
            self.company_panels[company.id] = panel_ids
            for panel_id in panel_ids:
                self.panel_to_company[panel_id] = company.id
