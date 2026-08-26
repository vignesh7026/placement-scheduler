import pytest

pytest.importorskip("ortools")

from src.models import Company, PriorityTier, Room, Student  # noqa: E402


def _tiny_case():
    companies = [
        Company(
            id="C1", name="Alpha", priority_tier=PriorityTier.CORE,
            cgpa_cutoff=6.0, interview_duration_minutes=30, num_panels=1, preferred_day=1,
        ),
        Company(
            id="C2", name="Beta", priority_tier=PriorityTier.CORE,
            cgpa_cutoff=6.0, interview_duration_minutes=30, num_panels=1, preferred_day=1,
        ),
    ]
    students = [
        Student(id=f"S{i}", name=f"Student {i}", branch="CSE", cgpa=8.0, shortlisted_by=["C1", "C2"])
        for i in range(1, 4)
    ]
    rooms = [Room(id="R1"), Room(id="R2")]
    return companies, students, rooms


def test_solve_cpsat_returns_sane_result_on_tiny_case():
    from src.cpsat_benchmark import solve_cpsat

    companies, students, rooms = _tiny_case()
    result = solve_cpsat(companies, students, rooms, time_limit_seconds=5.0)

    assert result["status"] in {"OPTIMAL", "FEASIBLE"}
    assert result["total_demand"] == 6  # 3 students x 2 companies
    assert 0 <= result["scheduled"] <= result["total_demand"]
    assert result["elapsed_seconds"] >= 0


def test_solve_cpsat_beats_or_matches_greedy_on_tiny_case():
    from src.cpsat_benchmark import run_greedy, solve_cpsat

    companies, students, rooms = _tiny_case()
    greedy = run_greedy(companies, students, rooms)
    cpsat = solve_cpsat(companies, students, rooms, time_limit_seconds=5.0)

    # CP-SAT maximizes placements directly; it should never do worse than
    # the greedy heuristic on the same instance.
    assert cpsat["scheduled"] >= greedy["scheduled"]
