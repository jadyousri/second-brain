from datetime import date, datetime, timedelta, timezone

import pytest

from brain import gitops
from brain.capture import capture, slugify
from brain.daily import daily_path, ensure_daily
from brain.run import tick
from brain.setup import init_vault
from brain.vault import auto_block, replace_auto_block, write_new

TZ = timezone(timedelta(hours=1))


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    v.mkdir()
    init_vault(v)
    return v


def test_auto_block_replaced_and_human_text_kept():
    text = "my words\n" + auto_block("x", "old") + "\nmore of my words"
    new = replace_auto_block(text, "x", "new")
    assert "my words\n" in new and "more of my words" in new
    assert "new" in new and "old" not in new


def test_auto_block_missing_markers_means_hands_off():
    assert replace_auto_block("human deleted the markers", "x", "new") is None


def test_write_new_never_overwrites(tmp_path):
    a = write_new(tmp_path / "n.md", "first")
    b = write_new(tmp_path / "n.md", "second")
    assert a.read_text() == "first" and b.read_text() == "second" and a != b


def test_slugify_handles_french():
    assert slugify("Idée: créer une appli budget à Paris") == "idee-creer-une-appli-budget-a"


def test_capture_writes_inbox_note(vault):
    now = datetime(2026, 12, 6, 9, 30, 0, tzinfo=TZ)
    p = capture(vault, "  Réunion asso jeudi  ", now=now)
    assert p.parent == vault / "Inbox"
    assert p.name == "2026-12-06-093000-reunion-asso-jeudi.md"
    text = p.read_text()
    assert "status: inbox" in text and text.rstrip().endswith("Réunion asso jeudi")


def test_capture_rejects_empty(vault):
    with pytest.raises(ValueError):
        capture(vault, "   ")


def test_init_is_idempotent_and_keeps_edits(vault):
    cfg = vault / "System/config.toml"
    cfg.write_text("# my edit\n")
    assert init_vault(vault) == []
    assert cfg.read_text() == "# my edit\n"


def test_tick_creates_daily_lists_captures_and_keeps_human_notes(vault):
    now = datetime(2026, 12, 6, 10, 0, tzinfo=TZ)
    capture(vault, "first thought", now=now)
    assert tick(vault, now)
    d = daily_path(vault, now.date())
    d.write_text(d.read_text().replace("## Notes\n", "## Notes\nMy own line\n"))
    capture(vault, "second thought", now=now + timedelta(minutes=5))
    assert tick(vault, now + timedelta(minutes=15))
    text = d.read_text()
    assert "My own line" in text
    assert "first thought" in text and "second thought" in text


def test_tick_catches_up_missed_days(vault):
    d1 = datetime(2026, 12, 1, 9, 0, tzinfo=TZ)
    assert tick(vault, d1)
    capture(vault, "phone note while mac was off", now=d1 + timedelta(days=2))
    assert tick(vault, d1 + timedelta(days=5))
    assert daily_path(vault, date(2026, 12, 3)).exists()  # had a capture
    assert not daily_path(vault, date(2026, 12, 4)).exists()  # empty day: no clutter
    assert daily_path(vault, date(2026, 12, 6)).exists()  # today


def test_human_edits_are_committed_separately_from_automation(vault):
    now = datetime(2026, 12, 6, 10, 0, tzinfo=TZ)
    ensure_daily(vault, now.date())
    gitops.commit_all(vault, "setup")
    (vault / "Notes" / "mine.md").write_text("handwritten")
    capture(vault, "gives the run something to list", now=now)
    assert tick(vault, now)
    log = gitops.git(vault, "log", "--format=%s")
    assert "snapshot: human edits before run" in log
    assert "auto: run" in log


def test_idle_runs_do_not_create_commits(vault):
    now = datetime(2026, 12, 6, 10, 0, tzinfo=TZ)
    assert tick(vault, now)
    before = gitops.git(vault, "rev-list", "--count", "HEAD")
    assert tick(vault, now + timedelta(minutes=15))
    assert tick(vault, now + timedelta(minutes=30))
    assert gitops.git(vault, "rev-list", "--count", "HEAD") == before


def test_empty_past_daily_notes_are_tidied_but_touched_ones_kept(vault):
    d1 = datetime(2026, 12, 1, 9, 0, tzinfo=TZ)
    assert tick(vault, d1)  # Dec 1: nothing happens
    assert tick(vault, d1 + timedelta(days=1))  # Dec 2: I write in the daily note
    touched = daily_path(vault, date(2026, 12, 2))
    touched.write_text(touched.read_text().replace("## Notes\n", "## Notes\nà garder\n"))
    assert tick(vault, d1 + timedelta(days=2))  # Dec 3: nothing happens
    assert tick(vault, d1 + timedelta(days=3))
    assert not daily_path(vault, date(2026, 12, 1)).exists()  # empty, untouched: tidied
    assert touched.exists() and "à garder" in touched.read_text()  # human text: kept
    assert not daily_path(vault, date(2026, 12, 3)).exists()
    assert daily_path(vault, date(2026, 12, 4)).exists()  # today always exists


def test_daily_note_with_captures_is_never_tidied(vault):
    d1 = datetime(2026, 12, 1, 9, 0, tzinfo=TZ)
    capture(vault, "kept", now=d1)
    assert tick(vault, d1)
    assert tick(vault, d1 + timedelta(days=1))
    assert daily_path(vault, date(2026, 12, 1)).exists()


def test_hand_made_phone_note_without_date_in_name_is_listed(vault):
    now = datetime.now().astimezone()
    (vault / "Inbox" / "Test.md").write_text("Is phone notes working?")
    assert tick(vault, now)
    assert "[[Test|Is phone notes working?]]" in daily_path(vault, now.date()).read_text()


def test_created_field_wins_over_file_date(vault):
    assert tick(vault, datetime(2026, 12, 2, 9, 0, tzinfo=TZ))  # system already running
    (vault / "Inbox" / "Idée.md").write_text("---\ncreated: 2026-12-03T08:00:00+01:00\n---\n\nidée du 3\n")
    assert tick(vault, datetime(2026, 12, 4, 9, 0, tzinfo=TZ))
    assert "[[Idée|idée du 3]]" in daily_path(vault, date(2026, 12, 3)).read_text()


def test_backup_push_to_remote(tmp_path):
    import subprocess
    from brain import gitops
    from brain.setup import init_vault
    v = tmp_path / "v"; v.mkdir(); init_vault(v)
    assert gitops.push_backup(v) == "no remote"
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    gitops.git(v, "remote", "add", "origin", str(bare))
    assert gitops.push_backup(v) == "ok"
    assert subprocess.run(["git", "-C", str(bare), "log", "--all", "--oneline"], capture_output=True, text=True).stdout
