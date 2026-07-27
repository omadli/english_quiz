import pytest

from apps.accounts.models import User
from apps.catalog.models import Book, Unit, Word
from apps.learning.models import LearningProfile, WordProgress
from apps.learning.services.testout import (
    build_testout,
    submit_testout,
    upcoming_units,
)

pytestmark = pytest.mark.django_db


def _course(units=3, per_unit=5):
    book = Book.objects.create(number=1, title="B1", slug="b1")
    made = {}
    for un in range(1, units + 1):
        unit = Unit.objects.create(book=book, number=un, title=f"Unit {un}", word_count=per_unit)
        made[un] = (unit, [
            Word.objects.create(unit=unit, en=f"u{un}w{i}", uz=f"tr{un}{i}", order=i)
            for i in range(1, per_unit + 1)
        ])
    return book, made


def _profile_at(book, unit, order=0):
    user = User.objects.create(first_name="L")
    return LearningProfile.objects.create(
        user=user, onboarded=True, current_book=book, current_unit=unit,
        current_word_order=order,
    )


def _answers_for(build_result, correct_units):
    """Build a submit payload; answer correctly only for units in `correct_units`."""
    out = []
    for u in build_result["units"]:
        for q in u["questions"]:
            w = Word.objects.get(id=q["word_id"])
            answer = w.uz if u["unit"] in correct_units else "WRONG"
            out.append({"word_id": w.id, "answer": answer})
    return out


def test_upcoming_units_from_current():
    book, made = _course()
    profile = _profile_at(book, made[2][0])
    nums = [u.number for u in upcoming_units(profile)]
    assert nums == [2, 3]  # current and ahead, not unit 1


def test_build_testout_range_inclusive():
    book, made = _course()
    profile = _profile_at(book, made[1][0])
    res = build_testout(profile, made[3][0].id)
    assert [u["unit"] for u in res["units"]] == [1, 2, 3]
    assert all(u["questions"] for u in res["units"])


def test_build_testout_rejects_target_behind_current():
    book, made = _course()
    profile = _profile_at(book, made[3][0])
    assert build_testout(profile, made[1][0].id)["units"] == []


def test_submit_advances_across_passed_prefix():
    book, made = _course()
    profile = _profile_at(book, made[1][0])
    res = build_testout(profile, made[3][0].id)
    answers = _answers_for(res, correct_units={1, 2})  # pass 1,2; fail 3
    out = submit_testout(profile, answers)
    assert out["passed_units"] == [made[1][0].id, made[2][0].id]
    assert out["advanced_to"] == {"book": 1, "unit": 2}
    profile.refresh_from_db()
    assert profile.current_unit_id == made[2][0].id
    assert profile.current_word_order == made[2][1][-1].order  # end of unit 2
    known = set(WordProgress.objects.filter(
        user=profile.user, status=WordProgress.Status.KNOWN
    ).values_list("word_id", flat=True))
    assert made[1][1][0].id in known and made[2][1][0].id in known
    assert made[3][1][0].id not in known


def test_build_testout_rejects_target_beyond_bound():
    from apps.learning.services.testout import MAX_TARGET_UNITS
    book, made = _course(units=MAX_TARGET_UNITS + 2)
    profile = _profile_at(book, made[1][0])
    beyond = made[MAX_TARGET_UNITS + 1][0]  # one past the cap
    assert build_testout(profile, beyond.id)["units"] == []
    within = made[MAX_TARGET_UNITS][0]  # last selectable
    assert build_testout(profile, within.id)["units"]


def test_submit_first_unit_fail_no_advance():
    book, made = _course()
    profile = _profile_at(book, made[1][0])
    res = build_testout(profile, made[2][0].id)
    out = submit_testout(profile, _answers_for(res, correct_units=set()))
    assert out["passed_units"] == []
    assert out["advanced_to"] is None
    profile.refresh_from_db()
    assert profile.current_unit_id == made[1][0].id  # unchanged
