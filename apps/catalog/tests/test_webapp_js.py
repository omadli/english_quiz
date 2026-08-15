"""The Mini App's exam-picking rule lives in the template's inline JS, and it IS
the fix for "yesterday's prompt opened today's exam". Python can't run it, so pull
the function out of the template and drive it with node — the only pure-logic bit
of the frontend worth pinning down."""

import json
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[3] / "templates" / "webapp" / "index.html"
_FN_RE = re.compile(r"\n    function pickExam\(list, sessionId\) \{.*?\n    \}\n", re.S)


def _pick(exams: list[dict], session_id=None):
    node = shutil.which("node")
    if node is None:  # node isn't a project dependency — CSS is built in Docker
        pytest.skip("node not installed")
    match = _FN_RE.search(TEMPLATE.read_text(encoding="utf-8"))
    assert match, "pickExam() is gone from the template — the deep-link rule moved"
    script = textwrap.dedent(match.group(0)) + (
        f"\nconst r = pickExam({json.dumps(exams)}, {json.dumps(session_id)});"
        "\nconsole.log(JSON.stringify(r === undefined ? null : r));"
    )
    out = subprocess.run(
        [node, "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    return json.loads(out.stdout)


TODAY = {"session_id": 7, "kind": "today"}
MAKEUP = {"session_id": 6, "kind": "makeup"}


def test_deep_link_opens_its_own_session_not_todays():
    assert _pick([TODAY, MAKEUP], 6) == MAKEUP
    assert _pick([TODAY, MAKEUP], "6") == MAKEUP  # the id arrives as a query string
    assert _pick([TODAY, MAKEUP], 7) == TODAY


def test_without_a_session_the_expiring_makeup_wins():
    assert _pick([TODAY, MAKEUP]) == MAKEUP  # NOT exams[0], which is today's
    assert _pick([TODAY]) == TODAY


def test_unknown_session_opens_nothing():
    assert _pick([TODAY], 999) is None  # caller lands on the Bugun tab instead
    assert _pick([]) is None
