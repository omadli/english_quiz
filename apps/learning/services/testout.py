import random

from django.db import transaction
from django.db.models import Q

from apps.catalog.models import Unit, Word
from apps.learning.models import WordProgress
from apps.learning.services.delivery import advance_position
from apps.learning.services.exam_app import _mcq, _norm
from apps.learning.services.progress import mark_learned

PASS_RATIO = 0.8
SAMPLE_PER_UNIT = 5
MAX_TARGET_UNITS = 12  # cap a single test-out (~60 questions max); skip further by repeating


def upcoming_units(profile) -> list[Unit]:
    """Units at or after the learner's current position, in global (book, unit) order."""
    qs = Unit.objects.select_related("book").order_by("book__number", "number")
    if profile.current_unit_id is not None:
        u = profile.current_unit
        qs = qs.filter(
            Q(book__number__gt=u.book.number)
            | (Q(book__number=u.book.number) & Q(number__gte=u.number))
        )
    return list(qs)


def selectable_targets(profile) -> list[Unit]:
    """Upcoming units offered as test-out targets, bounded so one pass stays reasonable
    (a far target would sample every unit in between into a single monster quiz)."""
    return upcoming_units(profile)[:MAX_TARGET_UNITS]


def _range_units(profile, target_unit_id: int | None) -> list[Unit]:
    """Contiguous units from the current position through `target_unit_id` (inclusive),
    or [] if the target isn't within the selectable (bounded) range ahead."""
    out = []
    for u in selectable_targets(profile):
        out.append(u)
        if u.id == target_unit_id:
            return out
    return []  # target too far ahead / behind / unknown


def build_testout(profile, target_unit_id: int | None) -> dict:
    units = _range_units(profile, target_unit_id)
    payload = []
    for u in units:
        words = list(u.words.all())
        # ponytail: MCQ self-report — a client could echo the correct option; the whole
        # exam works this way, and test-out only skips content the learner chose to skip.
        chosen = random.sample(words, min(SAMPLE_PER_UNIT, len(words)))
        payload.append({
            "unit_id": u.id,
            "book": u.book.number,
            "unit": u.number,
            "questions": [
                {"word_id": w.id, "en": w.en, "options": _mcq(w, "uz")}
                for w in chosen
            ],
        })
    return {"units": payload}


def submit_testout(profile, answers: list[dict]) -> dict:
    """Grade per unit (>=PASS_RATIO), advance across the contiguous passed prefix from
    the current position, mark those words KNOWN + learned."""
    words = {
        w.id: w
        for w in Word.objects.filter(
            id__in={a.get("word_id") for a in answers}
        ).select_related("unit")
    }
    tally: dict[int, list[int]] = {}  # unit_id -> [correct, total]
    for a in answers:
        w = words.get(a.get("word_id"))
        if w is None:
            continue
        c = tally.setdefault(w.unit_id, [0, 0])
        c[1] += 1
        if _norm(a.get("answer", "")) == _norm(w.uz):
            c[0] += 1
    passed = {uid for uid, (c, t) in tally.items() if t and c / t >= PASS_RATIO}

    prefix: list[Unit] = []
    for u in upcoming_units(profile):  # walk from current; stop at first non-passed unit
        if u.id in passed:
            prefix.append(u)
        else:
            break
    if not prefix:
        return {"passed_units": [], "advanced_to": None, "learned": 0}

    learned = 0
    last_word = None
    with transaction.atomic():
        for u in prefix:
            uwords = list(u.words.all().order_by("order"))
            for w in uwords:
                wp, _ = WordProgress.objects.get_or_create(user=profile.user, word=w)
                if wp.status != WordProgress.Status.KNOWN or wp.next_review is not None:
                    wp.status = WordProgress.Status.KNOWN
                    wp.next_review = None  # KNOWN stays out of review rotation, doesn't flood exams
                    wp.save(update_fields=["status", "next_review", "updated_at"])
            learned += mark_learned(profile.user, [w.id for w in uwords])
            if uwords:
                last_word = uwords[-1]
        if last_word is not None:
            advance_position(profile, last_word)
    return {
        "passed_units": [u.id for u in prefix],
        "advanced_to": {"book": prefix[-1].book.number, "unit": prefix[-1].number},
        "learned": learned,
    }
