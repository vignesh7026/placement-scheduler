# Placement Week Scheduler

Assignment A — Mirai Labs Software Developer Intern technical assessment.

**Live demo:** [placement-scheduler.streamlit.app](https://placement-scheduler.streamlit.app/)

## Problem

35 companies, 800 students, 4 days, 20 rooms. Build the system that
replaces the placement coordinator's whiteboard: generate a realistic
dataset, produce a feasible interview schedule, and — the core of the
assignment — replan cleanly when things go wrong on the day (late
company, dropped panel, withdrawn student, unavailable room).

## Architecture

```
placement-scheduler/
├── src/
│   ├── models.py       # Company, Student, Room, Interview, Schedule,
│   │                   # ReplanDiff, SchedulingContext (id-indexed lookups
│   │                   # + derived panel ids, shared by scheduler/replanner)
│   ├── generator.py    # realistic synthetic dataset generation
│   ├── scheduler.py    # greedy schedule construction + shared slot-grid/
│   │                   # conflict-tracking primitives (BusyTracker etc.)
│   │                   # that replanner.py reuses
│   ├── replanner.py    # disruption handling, disturbance budget, diffs
│   ├── metrics.py      # schedule quality metrics
│   ├── notifications.py    # replan diff -> copy-pasteable student/company messages
│   └── cpsat_benchmark.py  # optional: greedy vs. OR-Tools CP-SAT comparison
├── app.py               # Streamlit dashboard (coordinator's view)
├── data/generated/      # generated datasets land here (json)
├── tests/               # unit tests: generator, scheduler, replanner, metrics, ...
└── requirements.txt
```

## Design decisions

- **Scheduling approach: greedy construction, ordered by scarcity.**
  Companies are processed priority-tier first (Day-1 mass recruiters,
  then core, then niche), then by `shortlisted_count / num_panels`
  descending within a tier — the most contended companies claim slots
  while the grid is emptiest. Within a company, students are ordered by
  how many companies shortlisted them, descending: a most-constrained-
  variable heuristic, since a student in demand everywhere has the
  least flexibility left over. For each (company, student) pair, the
  first slot where the student, some panel, and some room are all free
  wins.

  A CP-SAT (OR-Tools) formulation was considered and rejected — not on
  faith, `src/cpsat_benchmark.py` builds the same problem as a CP-SAT
  model and measures it against the greedy scheduler on the actual
  dataset. Real results, seed 42 (see that file's docstring for the exact
  model):

  | Solver | Scheduled | Runtime |
  |---|---|---|
  | Greedy (`build_schedule`) | 933 / 1269 (73.5%) | 0.18s |
  | CP-SAT, 30s time limit | 898 / 1269 (70.8%) | 39.4s |
  | CP-SAT, 90s time limit | 962 / 1269 (75.8%) | 228.3s (not proven optimal) |

  Two things this actually shows: CP-SAT's advantage is not free —
  under-budgeted (30s), it does *worse* than the instant greedy heuristic,
  because it hasn't yet found a good feasible solution. Generously
  budgeted (90s asked, 228s taken — the time limit is best-effort and
  overshoots substantially in practice), it beats greedy by +29
  interviews (+2.3 points) at ~1,250x the runtime, and *still* isn't
  proven optimal. That's a real but modest ceiling for ~1000x the cost —
  and CP-SAT offers no notion of minimal disturbance on a re-solve: a
  single late company can reshuffle the entire schedule to reach a new
  optimum, exactly what the disturbance budget below exists to prevent.
  Greedy+repair trades a few points of optimality for an algorithm whose
  every decision has a one-sentence explanation and whose replans are
  small, local, and diffable — worth it for a live coordinator tool.

  Reproduce: `pip install ortools && python -m src.cpsat_benchmark --seed 42 --time-limit 90`.

- **Quality metrics** (`src/metrics.py`):
  - `pct_scheduled` — active (non-cancelled) interviews / (active + unscheduled).
  - `student_clash_count` — students with 2+ *active* interviews
    overlapping in time. This should always be 0; it's surfaced on the
    dashboard as a correctness alarm, not a number to optimize.
  - `room_utilisation` — booked-minutes / available-minutes, per room
    and overall (`"OVERALL"` key).
  - `avg_student_wait_minutes` — mean gap between a student's
    consecutive same-day interviews (idle time on campus).
  - `replan_churn_pct` — `ReplanDiff.churn_count` as a fraction of active
    interviews, since "40 moved" reads very differently against 200
    total vs. 2000 total.

- **Constraint-bending order on infeasibility: capacity gives, never
  correctness.** CGPA cutoffs and double-bookings (student/panel/room)
  are never violated — those are hard constraints throughout the
  codebase, enforced structurally (cutoffs upstream in `shortlisted_by`,
  double-booking by construction in `BusyTracker`). What gives under
  scarcity is *who gets a slot*: the scarcity+demand ordering above
  means niche/low-tier companies' shortlisted students are the ones most
  likely to land in `schedule.unscheduled` when a day is oversubscribed,
  because mass recruiters and in-demand students are seated first. This
  was made the scheduler's call, not the coordinator's, because it has
  to be decided consistently for thousands of candidates before the day
  even starts — the coordinator's real lever is the *replan* budget
  below, exercised live on specific, individual disruptions.

- **Replan disturbance budget: dry-run, then gate on churn.** Every
  handler in `src/replanner.py` tries the cheapest fix first — same
  room/panel with the time shifted, same time in a different room, same
  company on a different panel — before falling back to a full grid
  search (`find_replacement_slot`, shared with the initial build so
  "feasible" means the same thing everywhere). Handlers run against a
  *copy* of the interview list; nothing is written back to the real
  `Schedule` until the total churn is known. If `churn_count` is within
  `DEFAULT_CHURN_BUDGET` (20), it commits automatically. If not,
  `ReplanBudgetExceeded` is raised carrying the proposed diff — the
  dashboard shows the coordinator exactly what it would cost ("this
  would touch 73 interviews") and lets them explicitly force it, rather
  than a 2-hour delay silently cascading through the whole day.

  `churn_count = len(moved) + len(cancelled) + len(newly_unscheduled)`,
  deliberately including `newly_unscheduled` even though the `ReplanDiff`
  field comment (an artifact of the original scaffold) only mentions
  moved+cancelled — excluding it would let a replan silently orphan
  dozens of already-scheduled interviews without ever tripping the
  budget, which defeats the point of having one.

  One disruption is exempt from ever needing force: `student_withdrew`
  only *frees* capacity, so it also opportunistically backfills each
  freed slot from the unscheduled waitlist (same company, free at that
  exact slot) — tracked in `ReplanDiff.backfilled`, not counted against
  the budget since it never touches an already-committed interview.

  There's no wall-clock in this model — "remaining interviews" for
  `company_late` means *all* of that company's currently-active
  interviews, since the system has no notion of which have already
  happened. That's a deliberate scope cut, not an oversight.

## Dashboard features

- **Grid / Table timetable views.** Table is the flat sortable list;
  Grid is a room x time Gantt chart for one day (Altair), color-coded by
  company priority tier — reads at a glance instead of scanning rows.
  Both share the same day/company/student filters, and the filtered rows
  export to CSV from either view.
- **Draft notifications** (`src/notifications.py`). Every replan result
  includes a "📨 Draft notifications" panel: one ready-to-send message per
  affected student (moved/cancelled/newly-unscheduled/backfilled) plus a
  per-company summary line, rendered in a copy-button-equipped code block
  — this is the "who needs to be informed" half of the replan diff turned
  into something the coordinator can actually send, not just a table of
  ids to transcribe by hand.
- **Undo last replan.** Every commit snapshots the schedule first (capped
  at the last 10), so a replan applied in error — or just to show the
  panel what "before" looked like — reverts in one click from the Replan
  Log tab.
- **CSV export** on the Timetable and Unscheduled tabs, respecting
  whatever filters are active — a company's or a student's personal
  timetable is just "filter, then download."

## Known data-generation fix

The original generator sampled each tier's day-of-week *once* and
multiplied the resulting tuple across the whole tier
(`[(CORE, rng.choice(...))] * 15`), which evaluates `rng.choice` a
single time and repeats that same day for all 15 core companies (and
likewise for niche) instead of spreading them across days 1-3 as
intended. Fixed by sampling per-company inside the loop
(`src/generator.py`). Also retuned the shortlist-size ranges: the
original ranges (150-300 per mass recruiter) demanded ~3.4x more
room-minutes than Day 1's 20 rooms x 8h can supply — that's not a
"hard but solvable" stress test, it's mathematically unplaceable
regardless of scheduler quality. The tuned ranges keep real,
demonstrable contention (the run below still leaves ~26% unscheduled)
without most of the dataset being infeasible before the algorithm even
runs.

## Running it

```bash
pip install -r requirements.txt
python -m src.generator          # writes data/generated/dataset.json
python -m src.scheduler           # writes data/generated/schedule.json
streamlit run app.py              # coordinator dashboard
pytest                            # unit tests: scheduler, replanner, metrics, notifications, generator
```

A typical run (seed 42): ~930/1269 interviews placed (~73%), 0 student
clashes, ~56% overall room utilisation.

Optional — the greedy-vs-CP-SAT comparison (`ortools` is not in the base
`requirements.txt` since it's a large, optional dependency only this
script needs):

```bash
pip install ortools
python -m src.cpsat_benchmark --seed 42 --time-limit 90
```
