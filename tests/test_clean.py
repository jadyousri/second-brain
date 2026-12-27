from datetime import date, datetime

from brain import clean, frontmatter
from brain.capture import capture
from brain.setup import init_vault
from brain.subjects import Subject, create_subject


def test_clean_resorts_archives_dedups_and_reports(tmp_path):
    v = tmp_path / "v"; v.mkdir(); init_vault(v)
    for n in ("Culture", "Plantly"):
        create_subject(v, Subject(n, "topic", n), date(2026, 12, 1))
    a = capture(v, "Film à voir absolument: Dune 2 de Villeneuve", now=datetime(2026, 12, 20, 9))
    b = capture(v, "ok", now=datetime(2026, 12, 20, 10))
    (v / "Notes" / "old.md").write_text("---\nsubjects: ['[[Plantly]]']\n---\nIdée: classement hebdo des joueurs\n")
    (v / "Notes" / "copy.md").write_text("---\nsubjects: ['[[Plantly]]']\n---\nIdée : classement hebdo des joueurs\n")
    (v / "Notes" / "secret.md").write_text("---\nprivate: strict\nsubjects: ['[[Plantly]]']\n---\nsecret\n")
    sent = []

    def call(system, prompt, schema):
        sent.append(prompt)
        items = []
        for chunk in prompt.split('<note id="')[1:]:
            nid, body = chunk.split('"', 1)
            if "Dune" in body:
                items.append({"id": nid, "action": "keep", "subjects": ["Culture"], "category": "Movies", "reason": "film"})
            elif "\nok\n" in body:
                items.append({"id": nid, "action": "archive", "subjects": [], "category": "", "reason": "test"})
            else:
                items.append({"id": nid, "action": "keep", "subjects": ["Plantly"], "category": "Gameplay", "reason": "idée"})
        return {"items": items}

    changes, report = clean.run_clean(v, datetime(2026, 12, 25, 10), call=call)
    assert "secret" not in "".join(sent)  # private notes never sent
    filed = next((v / "Notes").glob("*Dune*.md"))
    assert frontmatter.read(filed)[0]["subjects"] == ["[[Culture]]"] and frontmatter.read(filed)[0]["category"] == "Movies"
    assert (v / "Archive" / "Inbox" / b.name).exists() and not b.exists()
    dup = [c for c in changes if c.action == "duplicate"]
    assert len(dup) == 1 and (v / "Archive" / "Notes").exists()
    kept = next(p for p in (v / "Notes").glob("*.md") if p.stem in ("old", "copy"))
    assert frontmatter.read(kept)[0]["category"] == "Gameplay"
    text = report.read_text()
    assert "2 archived" in text and "Culture" in text and "same text as" in text
