from src.generator import generate


def test_generate_counts():
    dataset = generate(seed=1)
    assert len(dataset["companies"]) == 35
    assert len(dataset["students"]) == 800
    assert len(dataset["rooms"]) == 20


def test_shortlisting_respects_cutoff():
    dataset = generate(seed=1)
    cutoffs = {c["id"]: c["cgpa_cutoff"] for c in dataset["companies"]}
    cgpas = {s["id"]: s["cgpa"] for s in dataset["students"]}
    for student in dataset["students"]:
        for company_id in student["shortlisted_by"]:
            assert cgpas[student["id"]] >= cutoffs[company_id]


# TODO: once scheduler.build_schedule() is implemented, add tests for:
#   - no student double-booked at the same time
#   - no room/panel double-booked
#   - every unscheduled interview has a non-empty reason
