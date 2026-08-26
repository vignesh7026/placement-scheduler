"""
Generates a realistic placement-week dataset.

Realism is graded, so the skew matters — this isn't uniform random data:

  - Day-1 companies are mass recruiters: high panel count, lower CGPA
    cutoff, shortlist hundreds of students.
  - Later-day / niche companies shortlist far fewer students, but with
    tighter CGPA cutoffs.
  - Top students (~top 15% by CGPA) get shortlisted by many companies —
    that's where the scheduling conflicts actually come from. A dataset
    where every student has ~1 interview is not a stress test.

TODO: tune NUM_COMPANIES / NUM_STUDENTS / distributions to taste, and
decide whether to seed the RNG for reproducible grading runs.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from faker import Faker

from src.models import Company, PriorityTier, Room, Student

RNG_SEED = 42
NUM_COMPANIES = 35
NUM_STUDENTS = 800
NUM_ROOMS = 20
NUM_DAYS = 4

BRANCHES = ["CSE", "ISE", "ECE", "MECH", "CIVIL", "AI&DS"]

OUT_PATH = Path(__file__).resolve().parent.parent / "data" / "generated" / "dataset.json"


def _make_companies(rng: random.Random, fake: Faker) -> list[Company]:
    companies: list[Company] = []
    # Roughly: 8 mass recruiters on Day 1, 15 core companies spread over
    # Day 1-3, 12 niche companies clustered Day 3-4.
    #
    # NOTE: each company's day must be sampled individually inside the loop.
    # An earlier version called rng.choice(...) once per tier and multiplied
    # the resulting tuple (e.g. `[(CORE, rng.choice(...))] * 15`), which
    # evaluates rng.choice a single time and repeats that SAME day for all
    # 15 companies — collapsing "spread over Day 1-3" into "all on one day"
    # and creating massive artificial room contention on that day.
    tier_plan = (
        [(PriorityTier.DAY1_MASS_RECRUITER, 1) for _ in range(8)]
        + [(PriorityTier.CORE, rng.choice([1, 2, 3])) for _ in range(15)]
        + [(PriorityTier.NICHE, rng.choice([3, 4])) for _ in range(12)]
    )
    for i, (tier, day) in enumerate(tier_plan, start=1):
        if tier == PriorityTier.DAY1_MASS_RECRUITER:
            cutoff = rng.uniform(6.0, 7.0)
            panels = rng.randint(4, 8)
            duration = rng.choice([15, 20])
        elif tier == PriorityTier.CORE:
            cutoff = rng.uniform(6.5, 7.5)
            panels = rng.randint(2, 4)
            duration = rng.choice([20, 30])
        else:
            cutoff = rng.uniform(7.5, 8.5)
            panels = rng.randint(1, 2)
            duration = rng.choice([30, 45])

        companies.append(
            Company(
                id=f"C{i:03d}",
                name=fake.unique.company(),
                priority_tier=tier,
                cgpa_cutoff=round(cutoff, 2),
                interview_duration_minutes=duration,
                num_panels=panels,
                preferred_day=day,
            )
        )
    return companies


def _make_students(rng: random.Random, fake: Faker) -> list[Student]:
    students = []
    for i in range(1, NUM_STUDENTS + 1):
        # Skew CGPA so a meaningful top tail exists to create overlap conflicts.
        cgpa = min(10.0, round(rng.gauss(mu=7.0, sigma=0.9), 2))
        cgpa = max(4.0, cgpa)
        students.append(
            Student(
                id=f"S{i:04d}",
                name=fake.unique.name(),
                branch=rng.choice(BRANCHES),
                cgpa=cgpa,
            )
        )
    return students


def _shortlist(companies: list[Company], students: list[Student], rng: random.Random) -> None:
    """
    Populate student.shortlisted_by based on CGPA cutoff + tier-based reach.

    Shortlist sizes are capped well below "however many are CGPA-eligible" —
    a company shortlists (resume-screens) far more students than 20 rooms x
    4 days can ever interview, same as a real drive. The ranges below are
    tuned so day-level room demand runs ~80-100% of day-level room capacity
    (20 rooms x 8h): enough real contention to be a genuine stress test and
    exercise `schedule.unscheduled`, without being so oversubscribed that
    most of the dataset is mathematically unplaceable regardless of
    algorithm quality (which earlier, much larger ranges were: mass
    recruiters alone wanted ~3.4x day-1's total room-minutes).
    """
    for company in companies:
        eligible = [s for s in students if s.cgpa >= company.cgpa_cutoff]
        if company.priority_tier == PriorityTier.DAY1_MASS_RECRUITER:
            k = min(len(eligible), rng.randint(45, 75))
        elif company.priority_tier == PriorityTier.CORE:
            k = min(len(eligible), rng.randint(25, 55))
        else:
            k = min(len(eligible), rng.randint(10, 30))
        for student in rng.sample(eligible, k) if eligible else []:
            student.shortlisted_by.append(company.id)


def _make_rooms() -> list[Room]:
    return [Room(id=f"R{i:02d}") for i in range(1, NUM_ROOMS + 1)]


def generate(seed: int = RNG_SEED) -> dict:
    rng = random.Random(seed)
    fake = Faker()
    Faker.seed(seed)
    companies = _make_companies(rng, fake)
    students = _make_students(rng, fake)
    _shortlist(companies, students, rng)
    rooms = _make_rooms()

    return {
        "companies": [c.__dict__ for c in companies],
        "students": [s.__dict__ for s in students],
        "rooms": [r.__dict__ for r in rooms],
        "num_days": NUM_DAYS,
    }


def main() -> None:
    dataset = generate()
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(dataset, indent=2, default=str))
    print(f"Wrote {len(dataset['companies'])} companies, "
          f"{len(dataset['students'])} students, "
          f"{len(dataset['rooms'])} rooms -> {OUT_PATH}")


if __name__ == "__main__":
    main()
