"""
Greedy vs. CP-SAT: real numbers for the README's "why greedy over
CP-SAT" design decision, instead of an assertion.

MODEL (OR-Tools CP-SAT) — simplified from the full problem in one
well-justified way: panels within a company are fungible (nothing
distinguishes a company's panel #1 from #2 to a student), so instead of a
`(company, student, panel, slot)` boolean per candidate — which would blow
up into the hundreds of thousands of variables once crossed with panels
*and* rooms — this models `x[company, student, slot]` with panel capacity
enforced as a per-slot count constraint instead of an extra dimension:

  - per (company, student): sum over slots <= 1 (placed at most once)
  - per (company, slot): sum over students <= company.num_panels
  - per student, globally: no two of their placed slots overlap in time
    (AddNoOverlap over optional intervals — this is the real cross-company
    clash constraint)
  - globally: at most len(rooms) interviews running at any instant
    (AddCumulative, capacity=len(rooms)) — rooms are interchangeable, so
    this is exactly equivalent to per-room bin-packing for feasibility
    purposes, without the combinatorial blowup of also choosing *which*
    room. One global constraint suffices (not bucketed per day) because
    slots on different days never overlap in absolute time anyway.
  - objective: maximize sum(x) — the same thing the greedy scheduler
    implicitly optimizes for, so the comparison is apples-to-apples.

This keeps the full-dataset model to ~45k boolean variables (students x
slots, no panel/room multiplier), which CP-SAT solves well within a
bounded time limit — reuses `scheduler.slot_grid`/`day_window`, no
duplicated grid logic.

Run: python -m src.cpsat_benchmark [--seed 42] [--time-limit 60]
"""
from __future__ import annotations

import argparse
import time
from collections import defaultdict
from datetime import datetime

from src.generator import generate
from src.models import Company, InterviewStatus, Room, Student
from src.scheduler import ACTIVE_STATUSES, BASE_DATE, build_schedule, slot_grid

_EPOCH = datetime(BASE_DATE.year, BASE_DATE.month, BASE_DATE.day)


def _minutes(dt: datetime) -> int:
    return int((dt - _EPOCH).total_seconds() // 60)


def solve_cpsat(
    companies: list[Company], students: list[Student], rooms: list[Room], time_limit_seconds: float = 60.0
) -> dict:
    """Build and solve the CP-SAT model described in the module docstring.

    Returns a dict with scheduled/total counts, wall-clock seconds, and the
    solver's status name (OPTIMAL means proven best; FEASIBLE means the
    time limit was hit with a valid-but-unproven-optimal solution).
    """
    from ortools.sat.python import cp_model  # imported lazily: ortools is an optional dependency

    build_start = time.perf_counter()

    shortlisted_by_company: dict[str, list[Student]] = defaultdict(list)
    for student in students:
        for company_id in student.shortlisted_by:
            shortlisted_by_company[company_id].append(student)

    model = cp_model.CpModel()
    x_vars: dict[tuple[str, str, int], object] = {}
    intervals_by_student: dict[str, list] = defaultdict(list)
    all_intervals: list = []

    for company in companies:
        grid = slot_grid(company.preferred_day, company.interview_duration_minutes)
        candidates = shortlisted_by_company.get(company.id, [])
        if not candidates or not grid:
            continue

        for k, (start, end) in enumerate(grid):
            s_min, e_min = _minutes(start), _minutes(end)
            for student in candidates:
                var = model.NewBoolVar(f"x_{company.id}_{student.id}_{k}")
                x_vars[(company.id, student.id, k)] = var
                interval = model.NewOptionalIntervalVar(
                    s_min, e_min - s_min, e_min, var, f"iv_{company.id}_{student.id}_{k}"
                )
                intervals_by_student[student.id].append(interval)
                all_intervals.append(interval)

            slot_vars = [x_vars[(company.id, s.id, k)] for s in candidates]
            model.Add(sum(slot_vars) <= company.num_panels)

        for student in candidates:
            pair_vars = [x_vars[(company.id, student.id, k)] for k in range(len(grid))]
            model.Add(sum(pair_vars) <= 1)

    for ivs in intervals_by_student.values():
        if len(ivs) > 1:
            model.AddNoOverlap(ivs)

    if all_intervals:
        model.AddCumulative(all_intervals, [1] * len(all_intervals), len(rooms))

    model.Maximize(sum(x_vars.values()))
    build_seconds = time.perf_counter() - build_start

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit_seconds

    solve_start = time.perf_counter()
    status = solver.Solve(model)
    solve_seconds = time.perf_counter() - solve_start

    total_demand = sum(len(v) for v in shortlisted_by_company.values())
    scheduled = int(solver.ObjectiveValue()) if status in (cp_model.OPTIMAL, cp_model.FEASIBLE) else 0

    return {
        "scheduled": scheduled,
        "total_demand": total_demand,
        "build_seconds": build_seconds,
        "solve_seconds": solve_seconds,
        "elapsed_seconds": build_seconds + solve_seconds,
        "status": solver.StatusName(status),
        "num_vars": len(x_vars),
    }


def run_greedy(companies: list[Company], students: list[Student], rooms: list[Room]) -> dict:
    start = time.perf_counter()
    schedule = build_schedule(companies, students, rooms)
    elapsed = time.perf_counter() - start
    scheduled = len([i for i in schedule.interviews if i.status in ACTIVE_STATUSES])
    total_demand = scheduled + len(schedule.unscheduled)
    return {"scheduled": scheduled, "total_demand": total_demand, "elapsed_seconds": elapsed}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--time-limit", type=float, default=60.0, help="CP-SAT time budget, seconds")
    args = parser.parse_args()

    dataset = generate(seed=args.seed)
    companies = [Company(**c) for c in dataset["companies"]]
    students = [Student(**s) for s in dataset["students"]]
    rooms = [Room(**r) for r in dataset["rooms"]]

    print(f"=== Scheduler comparison (seed={args.seed}) ===\n")

    greedy = run_greedy(companies, students, rooms)
    print("Greedy (src.scheduler.build_schedule):")
    print(f"  Scheduled: {greedy['scheduled']} / {greedy['total_demand']} "
          f"({greedy['scheduled'] / greedy['total_demand'] * 100:.1f}%)")
    print(f"  Runtime:   {greedy['elapsed_seconds']:.2f}s\n")

    try:
        cpsat = solve_cpsat(companies, students, rooms, time_limit_seconds=args.time_limit)
    except ImportError:
        print("CP-SAT (OR-Tools): not installed — run `pip install ortools` to include this comparison.")
        return

    print(f"CP-SAT (OR-Tools, solver time limit {args.time_limit:.0f}s):")
    print(f"  Scheduled: {cpsat['scheduled']} / {cpsat['total_demand']} "
          f"({cpsat['scheduled'] / cpsat['total_demand'] * 100:.1f}%)")
    print(f"  Model:     {cpsat['num_vars']:,} boolean variables, built in {cpsat['build_seconds']:.2f}s")
    print(f"  Solve:     {cpsat['solve_seconds']:.2f}s "
          f"(total incl. model build: {cpsat['elapsed_seconds']:.2f}s)")
    print(f"  Status:    {cpsat['status']} "
          f"({'proven optimal' if cpsat['status'] == 'OPTIMAL' else 'time limit reached, not proven optimal'})\n")

    diff = cpsat["scheduled"] - greedy["scheduled"]
    pct_diff = diff / greedy["total_demand"] * 100
    speedup = cpsat["elapsed_seconds"] / max(greedy["elapsed_seconds"], 1e-6)
    print(
        f"CP-SAT placed {diff:+d} more interviews ({pct_diff:+.1f} points) than greedy, "
        f"at ~{speedup:.0f}x the runtime — and offers no notion of minimal disturbance on "
        f"a re-solve: a single late company can reshuffle the whole solution. See README."
    )


if __name__ == "__main__":
    main()
