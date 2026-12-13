"""Independent expectations for the result boundary."""
from copy import deepcopy

import pytest

from upc.study_results import assess_quiz, build_report


@pytest.mark.parametrize("quiz,turn,known,expected", [
    (None, 0, False, "done"),
    ({"score": 0}, 0, False, "done"),
    ({"score": 0}, 1, False, "incomplete"),
    ({"score": 0}, 0, True, "incomplete"),
    ({"submitted": ""}, 0, False, "incomplete"),
    ({"score": 0, "subjective_accepted": True}, 1, True, "submitted_subjective"),
    ({"incomplete": True, "subjective_accepted": True}, 1, True, "incomplete"),
    ({"unrecognized": True, "mark_seen": True}, 1, True, "done"),
    ({"submission_status": "unknown", "submitted": ""}, 1, True, "unknown"),
    ({"needs_upload": True, "unanswered": 1}, 0, False, "needs_upload"),
    ({"unsupported_pc": True, "unanswered": 1}, 0, False, "unsupported_pc"),
])
def test_task_outcome(quiz, turn, known, expected):
    before = deepcopy(quiz)
    result = assess_quiz(quiz, pass_index=turn, bank_answered=known)
    fields, cached = result.result(manual=False)
    assert fields["status"] == cached == expected
    assert result.failed == (expected == "incomplete")
    assert quiz == before


def test_manual_threshold_changes_both_outputs():
    result = assess_quiz({"incomplete": True}, pass_index=0, bank_answered=False)
    fields, cached = result.result(manual=True)
    assert fields == {"status": "needs_manual", "needs_manual": True}
    assert cached == "needs_manual"


def test_legacy_mixed_flags_keep_both_priorities():
    quiz = {"unsupported_pc": True, "needs_upload": True, "skip_reason": "fixture"}
    fields, status = assess_quiz(quiz, pass_index=0, bank_answered=False).result(manual=False)
    assert fields == {"status": "needs_upload", "needs_upload": True,
                      "unsupported_pc": True, "skip_reason": "fixture"}
    assert status == "unsupported_pc"


def test_report_preserves_counts_order_and_all_fields():
    statuses = ["needs_upload", "skipped_needs_upload", "needs_manual",
                "skipped_needs_manual", "submitted_subjective", "skipped_submitted_subjective",
                "skipped_cached_unsupported", "unsupported_pc", "incomplete", "unknown",
                "incomplete", "open_failed"]
    rows = [{"name": str(i), "status": s} for i, s in enumerate(statuses)]
    rows[0].update(micro="one", micro_turned=True, blue_delta=2)
    rows[4].update(quiz={"voice": True, "score": 0})
    before = deepcopy(rows)
    got = build_report(rows, elapsed_seconds=93, done=7, unconfirmed_count=1, aborted=True)
    assert rows == before
    assert got == {
        "elapsed_min": 1.6, "done": 7, "blue_gained": 2, "unconfirmed_count": 1,
        "aborted": True, "micros_turned": ["one"], "unsupported_pc": ["7"],
        "needs_manual": ["2"], "incomplete": ["8", "10"], "cached_skips": 1,
        "manual_skips": 1, "upload_skips": 2, "submitted_subjective": ["4"],
        "submitted_subjective_skips": 1,
        "voice_scores": [{"name": "4", "unit": None, "score": 0.0}], "tasks": before,
    }


def test_reports_do_not_share_mutable_collections():
    args = dict(elapsed_seconds=0, done=0, unconfirmed_count=0, aborted=False)
    first = build_report([], **args)
    first["needs_manual"].append("old")
    assert build_report([], **args)["needs_manual"] == []
