import pytest

from src import ai_assistant
from src.acceptance import run_all
from src.rules import detect

RESULTS = run_all()


@pytest.mark.parametrize("row", RESULTS, ids=[r["test"] for r in RESULTS])
def test_acceptance(row):
    assert row["result"] == "PASS", row["evidence"]


def test_six_incidents():
    assert {f"INC-0{n}" for n in range(1, 7)} <= {i["incident_id"] for i in detect()}


@pytest.mark.parametrize("bad", ["not json", "[1]", '{"incident_id": "INC-01"}'])
def test_malformed_ai_output_rejected(bad):
    with pytest.raises(ValueError):
        ai_assistant.validate(bad, detect()[0])
