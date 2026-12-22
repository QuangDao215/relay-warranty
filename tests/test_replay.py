from dataclasses import replace
from datetime import date

import pytest

from relay.domain.policy import BULLETIN
from relay.review.replay import ANSWER_KEY, compare


def test_exact_replay_outcomes():
    broad = compare(replace(BULLETIN, registration_days=None))
    revised = compare(BULLETIN)
    expected_ids = [f"C{i}" for i in range(101, 113)]
    for report in (broad, revised):
        assert [row.claim_id for row in report.rows] == expected_ids
        assert report.baseline_correct == 9
        assert report.affected("corrected") == ("C101", "C102", "C103")
    assert broad.proposed_correct == 10
    assert broad.affected("regression") == ("C104", "C105")
    assert broad.affected("deadline_only") == ("C107", "C109", "C111")
    assert broad.issues
    assert revised.proposed_correct == 12
    assert revised.affected("regression") == ()
    assert revised.affected("deadline_only") == ("C107", "C111")
    assert len(revised.affected("unchanged")) == 7
    assert revised.issues == ()


def test_perfect_decisions_can_hide_three_wrong_deadlines():
    draft = replace(BULLETIN, start_from="registration")
    report = compare(draft, baseline=BULLETIN)
    assert report.baseline_correct == report.proposed_correct == 12
    assert report.affected("deadline_only") == ("C101", "C102", "C111")
    assert report.rows[0].proposed.deadline == date(2027, 4, 22)
    assert report.issues == ("Count the term from purchase.",)


def test_holdout_answers_are_never_interpreted(tmp_path):
    key = tmp_path / "expected.csv"
    text = ANSWER_KEY.read_text()
    key.write_text(text.replace("C201,holdout,within_term", "C201,holdout,invalid"))
    assert compare(BULLETIN, answer_key=key) == compare(BULLETIN)


@pytest.mark.parametrize(
    "bad_key",
    [
        lambda text: text.replace("C101,replay", "C101,holdout"),
        lambda text: text.replace("C102,replay", "C101,replay"),
        lambda text: text.replace("C201,holdout", "C201,replay"),
        lambda text: text.replace("C101,replay,within_term", "C101,replay,unknown"),
    ],
)
def test_invalid_scoring_data_cannot_produce_a_partial_score(tmp_path, bad_key):
    key = tmp_path / "expected.csv"
    key.write_text(bad_key(ANSWER_KEY.read_text()))
    with pytest.raises(ValueError):
        compare(BULLETIN, answer_key=key)
