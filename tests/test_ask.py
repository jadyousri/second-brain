import os
from datetime import date, datetime

from brain import ask
from brain.daily import daily_path, ensure_daily
from brain.setup import init_vault

DAY = date(2026, 12, 18)


def _vault(tmp_path, notes_line):
    v = tmp_path / "v"; v.mkdir(); init_vault(v)
    p = ensure_daily(v, DAY)
    p.write_text(p.read_text().replace("## Notes\n", f"## Notes\n{notes_line}\n"))
    old = datetime(2026, 12, 18, 8).timestamp()
    os.utime(p, (old, old))  # not being typed
    return v, p


def test_question_lines_are_answered_into_the_answers_block(tmp_path):
    v, p = _vault(tmp_path, "? prochaines étapes Plantly\nune note normale\n- ? et le sport")
    items = ask.pending(v, DAY, {}, now=datetime(2026, 12, 18, 9).timestamp())
    assert [q for _, q in items] == ["prochaines étapes Plantly", "et le sport"]
    asked = []
    n = ask.answer(v, items, lambda q: (asked.append(q) or f"Réponse à {q} [[Plantly]]", ["→ business"]), limit=1)
    assert n == 1 and asked == ["prochaines étapes Plantly"]
    human_before = p.read_text().split("<!-- auto:start agenda")[0]
    ask.render(v, DAY)
    text = p.read_text()
    assert text.split("<!-- auto:start agenda")[0] == human_before  # the user's part untouched
    assert "**prochaines étapes Plantly**\nRéponse à prochaines étapes Plantly [[Plantly]]\n_business ·" in text
    assert "**et le sport**\n_⏳ Waiting" in text
    # answered questions are not asked again
    later = __import__("time").time() + 900  # next run, 15 min after this run's own write
    assert [q for _, q in ask.pending(v, DAY, ask.load(v), now=later)] == ["et le sport"]


def test_note_being_typed_is_left_alone(tmp_path):
    v, p = _vault(tmp_path, "? une question en cours")
    os.utime(p, None)  # just modified
    assert ask.pending(v, DAY, {}) == []


def test_old_daily_without_answers_block_shows_answers_in_tofile_block(tmp_path):
    v, p = _vault(tmp_path, "? question une")
    p.write_text(p.read_text().replace("<!-- auto:start answers -->\n\n<!-- auto:end answers -->\n\n", ""))
    ask.answer(v, [(DAY, "question une")], lambda q: ("r1", []))
    ask.render(v, DAY)
    ask.render(v, DAY)  # idempotent: not shown twice
    text = p.read_text()
    assert text.count("## 💬 Answers") == 1 and "**question une**\nr1" in text


def test_echoed_question_is_removed():
    assert ask._strip_echo("? Next steps Plantly ?  \n**Réponse :**\n1. MVP", "Next steps Plantly ?") == "1. MVP"
