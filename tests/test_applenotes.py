from datetime import date, datetime, timedelta, timezone

import pytest

from brain import applenotes as an
from brain import frontmatter
from brain.setup import init_vault

TZ = timezone(timedelta(hours=1))


def note(i, text, name=None, locked=False, folder="Second Brain"):
    return an.AppleNote(f"x-coredata://ICNote/p{i}", name or f"Note {i}", folder,
                        datetime(2026, 12, 1, 10, i, tzinfo=TZ), datetime(2026, 12, 1, 11, tzinfo=TZ),
                        locked, text)


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    v.mkdir()
    init_vault(v)
    return v


def test_html_to_text_keeps_structure_and_drops_markup():
    body = ("<div><h1>Idées</h1></div><div>Ligne&nbsp;1<br></div><ul><li>a</li><li>b &amp; c</li></ul>"
            "<div><img src='data:...'></div><style>x{}</style>")
    assert an.html_to_text(body) == "# Idées\n\nLigne 1\n\n- a\n- b & c\n\n[image]"


def test_new_folder_note_becomes_inbox_capture(vault):
    ledger = {}
    assert an.sync_folder(vault, [note(1, "Idée pour Plantly")], ledger) == (1, 0)
    (p,) = (vault / "Inbox").glob("*.md")
    meta, body = frontmatter.read(p)
    assert meta["source"] == "apple-notes" and meta["apple_id"].endswith("p1")
    assert meta["created"].startswith("2026-12-01T10:01")
    assert "Idée pour Plantly" in body


def test_edit_in_apple_notes_updates_copy_but_keeps_my_obsidian_additions(vault):
    ledger = {}
    an.sync_folder(vault, [note(1, "v1")], ledger)
    (p,) = (vault / "Inbox").glob("*.md")
    p.write_text(p.read_text() + "\nMon ajout dans Obsidian\n")
    assert an.sync_folder(vault, [note(1, "v2")], ledger) == (0, 1)
    t = p.read_text()
    assert "v2" in t and "v1" not in t and "Mon ajout dans Obsidian" in t


def test_copy_is_still_updated_after_being_filed(vault):
    ledger = {}
    an.sync_folder(vault, [note(1, "v1")], ledger)
    (p,) = (vault / "Inbox").glob("*.md")
    (vault / "Notes").mkdir(exist_ok=True)
    moved = p.rename(vault / "Notes" / p.name)
    an.sync_folder(vault, [note(1, "v2")], ledger)
    assert "v2" in moved.read_text()


def test_unchanged_locked_and_empty_notes_are_not_copied(vault):
    ledger = {}
    an.sync_folder(vault, [note(1, "x")], ledger)
    assert an.sync_folder(vault, [note(1, "x"), note(2, "secret", locked=True), note(3, "  ")], ledger) == (0, 0)


class FakeTriage:
    def __init__(self):
        self.seen = []

    def chat_json(self, system, user, schema):
        self.seen.append(user)
        if "courses" in user:
            return {"reason": "liste", "category": "list", "keep": False}
        return {"reason": "idée", "category": "idea", "keep": True}


def test_triage_rules_catch_secrets_before_the_model_sees_them():
    llm = FakeTriage()
    notes = [note(1, "Idée: appli de quiz pour mes cours"), note(2, "liste de courses: lait, oeufs"),
             note(3, "Wifi mot de passe: hunter2"), note(4, "Carte 4970 1234 5678 9012"),
             note(5, "présentation chez acme bank lundi"), note(6, "x"), note(7, "?", locked=True)]
    r = {v["name"]: v for v in an.triage(notes, llm, work_terms=["Acme Bank"]).values()}
    assert r["Note 1"]["decision"] == "keep"
    assert r["Note 2"]["decision"] == "skip"
    assert r["Note 3"]["decision"] == "never" and r["Note 4"]["decision"] == "never"
    assert r["Note 5"]["decision"] == "never"  # employer term: excluded by rule, model never sees it
    assert r["Note 6"]["decision"] == "skip" and r["Note 7"]["decision"] == "never"
    assert not any("hunter2" in u or "4970" in u or "acme" in u for u in llm.seen)


def test_review_ticks_drive_import_with_daily_limit(vault):
    notes = [note(i, f"idée numéro {i} assez longue") for i in range(1, 6)]
    results = an.triage(notes, FakeTriage())
    (vault / an.REVIEW_NOTE).write_text(an.render_review(results))
    by_key = {n.key: n for n in notes}
    assert an.ticked_keys(vault) == []  # nothing imported before I confirm the review
    p = vault / an.REVIEW_NOTE
    p.write_text(p.read_text().replace(an.READY_LINE.replace("[x]", "[ ]"), an.READY_LINE))
    assert len(an.ticked_keys(vault)) == 5
    # untick one
    p = vault / an.REVIEW_NOTE
    p.write_text(p.read_text().replace(f"- [x] Note 3", "- [ ] Note 3"))
    ledger = {}
    assert an.import_batch(vault, by_key, ledger, limit=2, today=date(2026, 12, 17)) == 2
    assert an.pending_import(vault, ledger, by_key) == 2
    an.import_batch(vault, by_key, ledger, limit=10, today=date(2026, 12, 18))
    imported = {frontmatter.read(p)[0]["apple_id"] for p in (vault / "Inbox").glob("*.md")}
    assert len(imported) == 4 and not any(i.endswith("p3") for i in imported)


def test_review_never_section_has_no_checkboxes():
    r = an.triage([note(1, "mdp banque: 1234")], FakeTriage())
    text = an.render_review(r)
    never = text.split("## Never imported")[1]
    assert "[ ]" not in never and "[x]" not in never and "Note 1" in never

