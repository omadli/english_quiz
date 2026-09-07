from pathlib import Path
from unittest.mock import patch

import pytest

from apps.adminpanel import tasks
from apps.adminpanel.services.backup import split_file

MB = 1024 * 1024


def _dump(tmp_path: Path, size: int) -> Path:
    path = tmp_path / "english_quiz-2026-09-07.dump"
    path.write_bytes(bytes(range(256)) * (size // 256) + b"x" * (size % 256))
    return path


def test_a_small_file_is_not_split(tmp_path):
    dump = _dump(tmp_path, 1000)
    assert split_file(dump, 20 * MB) == [dump]


def test_parts_concatenate_back_to_the_original(tmp_path):
    dump = _dump(tmp_path, 10_000)
    parts = split_file(dump, 3_000)
    assert [p.name for p in parts] == [f"{dump.name}.part0{i}" for i in range(1, 5)]
    assert b"".join(p.read_bytes() for p in parts) == dump.read_bytes()


def test_an_exact_multiple_leaves_no_empty_part(tmp_path):
    parts = split_file(_dump(tmp_path, 6_000), 3_000)
    assert len(parts) == 2


@pytest.fixture
def _sent(settings, tmp_path):
    """dump_database writes a fake dump; the two senders record what went out."""
    settings.ADMIN_IDS = [111]
    settings.BACKUP_PART_MB = 1
    docs, texts = [], []
    with (
        patch.object(tasks.backup, "dump_database", lambda d: _dump(Path(d), 3 * MB)),
        patch.object(tasks, "send_document", lambda chat, data, name: docs.append((chat, name))),
        patch.object(tasks, "send_text", lambda chat, text: texts.append((chat, text))),
    ):
        yield docs, texts


def test_an_oversized_dump_goes_out_in_parts(_sent):
    docs, texts = _sent
    tasks.send_db_backup()
    assert [name for _chat, name in docs] == [
        "english_quiz-2026-09-07.dump.part01",
        "english_quiz-2026-09-07.dump.part02",
        "english_quiz-2026-09-07.dump.part03",
    ]
    assert {chat for chat, _name in docs} == {111}  # the super admin, in a DM
    assert "cat english_quiz-2026-09-07.dump.part*" in texts[0][1]


def test_a_failed_dump_reports_itself_to_the_admin(settings):
    settings.ADMIN_IDS = [111]
    texts = []
    with (
        patch.object(tasks.backup, "dump_database", side_effect=OSError("pg_dump: boom")),
        patch.object(tasks, "send_text", lambda chat, text: texts.append((chat, text))),
        pytest.raises(OSError),
    ):
        tasks.send_db_backup()
    assert texts and "pg_dump: boom" in texts[0][1]


def test_without_admins_it_does_nothing(settings):
    settings.ADMIN_IDS = []
    with patch.object(tasks.backup, "dump_database") as dump:
        assert tasks.send_db_backup() == "no admins"
    dump.assert_not_called()
