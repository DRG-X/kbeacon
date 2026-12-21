import json
import subprocess
import sys
from pathlib import Path

import pytest
from lens_bags import BagError, BagQuery, answer_bag_question, bag_query, index_bag

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "bags"
LABELS = json.loads((FIXTURES / "questions.json").read_text())
SECOND = 1_000_000_000
ORIGIN = 1_700_000_000 * SECOND


@pytest.fixture(scope="module")
def recordings(tmp_path_factory):
    directory = tmp_path_factory.mktemp("bag-questions")
    subprocess.run(
        [sys.executable, str(FIXTURES / "generate.py"), str(directory)], check=True
    )
    return directory


@pytest.mark.parametrize("filename", ["sample.mcap", "sqlite"])
def test_hand_labelled_bag_questions(recordings, tmp_path, filename):
    bag = index_bag(recordings / filename, tmp_path)
    assert len({label["question"] for label in LABELS}) >= 20
    checked = []
    for label in LABELS:
        question = label["question"]
        result = answer_bag_question(bag, question)
        expected_value = (
            ORIGIN + label["timestamp_s"] * SECOND
            if "timestamp_s" in label
            else label["value"]
        )
        assert result.status == "answered", (question, result.model_dump())
        assert result.tool_calls == ["bag_query"] and not result.unknowns
        assert len(result.evidence) == 1
        evidence = result.evidence[0]
        assert evidence.id and evidence.bag_id == bag.bag_id
        assert evidence.query.aggregation == label["aggregation"], question
        if isinstance(expected_value, int):
            assert evidence.value == expected_value, question
        else:
            assert evidence.value == pytest.approx(expected_value), question
        expected = tuple(ORIGIN + int(value * SECOND) for value in label["range_s"])
        checked.append(
            max(
                abs(evidence.start_ns - expected[0]), abs(evidence.end_ns - expected[1])
            )
        )
        assert (evidence.start_ns, evidence.end_ns) == expected, question
    assert max(checked) <= SECOND
    print(
        f"{filename}: {len(checked)}/{len(LABELS)} answers, maximum cited range error {max(checked)} ns"
    )


def test_abstains_on_unknown_windows_fields_and_predicates(recordings, tmp_path):
    bag = index_bag(recordings / "sample.mcap", tmp_path)
    for question in (
        "How many /reading messages were above 3?",
        "How many messages were logged on /reading between 0 and 5 minutes?",
        "What was the average of /reading:samples[1].broken[*]?",
        "Compare the number of messages on /reading and /status.",
        "Why is the rover late?",
    ):
        result = answer_bag_question(bag, question)
        assert result.status == "unsupported", question
        assert not result.evidence and not result.tool_calls and result.unknowns
    for question in (
        "How many messages did /invalid record?",
        "What is the mean of /reading:no_such_field?",
        "What is the rate of /status?",
        "When was the first /reading message between 2 and 4 seconds?",
        "How many messages arrived on /reading from 4 to 2 seconds?",
    ):
        result = answer_bag_question(bag, question)
        assert result.status == "unavailable", question
        assert result.unknowns and not any(
            item.value is not None for item in result.evidence
        )
    with pytest.raises(BagError, match="numeric field"):
        bag_query(bag, BagQuery(aggregation="max", topic="/reading"))


def test_cli_returns_query_and_half_open_window(recordings, tmp_path):
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "lens_cli.main",
            "bag",
            "ask",
            str(recordings / "sample.mcap"),
            "How many messages were recorded on /reading after 1 second?",
            "--cache",
            str(tmp_path),
        ],
        capture_output=True,
        check=True,
        text=True,
    )
    payload = json.loads(completed.stdout)
    assert payload["status"] == "answered"
    assert payload["answer"] == "/reading had 1 recorded message in that interval."
    assert payload["evidence"][0]["query_start_ns"] == ORIGIN + SECOND + 1
    assert payload["evidence"][0]["start_ns"] == ORIGIN + 5 * SECOND
