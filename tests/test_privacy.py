from datetime import datetime

from brain import clean, frontmatter, privacy
from brain.setup import init_vault


class FakeLocal:
    """Local model: 'diagnostic' means health data."""
    def __init__(self):
        self.calls = 0

    def chat_json(self, system, user, schema):
        assert "sensitive" in schema["properties"]
        self.calls += 1
        s = "diagnostic" in user.lower()
        return {"reason": "santé" if s else "", "category": "health" if s else "none", "sensitive": s}


def _vault(tmp_path):
    v = tmp_path / "v"; v.mkdir(); init_vault(v)
    (v / "Notes" / "idee.md").write_text("---\nkind: thought\n---\nIdée : appli de recettes\n")
    (v / "Notes" / "medecin.md").write_text("---\nkind: thought\n---\nRDV médecin, diagnostic : asthme léger\n")
    (v / "Inbox" / "codes.md").write_text("---\nkind: thought\n---\nwifi mot de passe : hunter2\n")
    return v


def test_scan_flags_sensitive_notes_and_keeps_them_from_claude(tmp_path):
    v = _vault(tmp_path)
    assert privacy.scan(v, None) == 1  # no local model: the secret pattern is still caught by rule
    llm = FakeLocal()
    assert privacy.scan(v, llm) == 1 and llm.calls == 2  # the 2 other notes, each read once
    assert privacy.scan(v, llm) == 0 and llm.calls == 2  # unchanged notes are not re-read
    privacy.render(v)
    review = (v / "System" / "Privacy review.md").read_text()
    assert "[[medecin" in review and "[[codes" in review and "[[idee" not in review
    assert not privacy.cloud_ok(v, v / "Notes" / "medecin.md")  # waiting for a tick = private
    assert privacy.cloud_ok(v, v / "Notes" / "idee.md")
    # renamed meanwhile (filed with a readable name): still recognised by its content
    (v / "Notes" / "medecin.md").rename(v / "Notes" / "Rendez-vous.md")
    assert not privacy.cloud_ok(v, v / "Notes" / "Rendez-vous.md")


def test_ticks_make_private_or_keep_public_without_touching_the_text(tmp_path):
    v = _vault(tmp_path)
    privacy.scan(v, FakeLocal()); privacy.render(v)
    p = v / "System" / "Privacy review.md"
    text = p.read_text()
    text = text.replace("- [ ] [[medecin", "- [x] [[medecin")
    lines = [l + " → public" if l.startswith("- [ ] [[codes") else l for l in text.splitlines()]
    p.write_text("\n".join(l.replace("- [ ] [[codes", "- [x] [[codes") for l in lines) + "\n")
    assert privacy.harvest(v) == (1, 1)
    meta, body = frontmatter.read(v / "Notes" / "medecin.md")
    assert meta["private"] == "strict" and "diagnostic : asthme léger" in body
    assert "private" not in frontmatter.read(v / "Inbox" / "codes.md")[0]
    assert privacy.cloud_ok(v, v / "Inbox" / "codes.md")  # the owner decided: public
    privacy.render(v)
    assert "[[medecin" not in p.read_text() and "[[codes" not in p.read_text()


def test_clean_never_sends_a_note_waiting_for_privacy_review(tmp_path):
    v = _vault(tmp_path)
    privacy.scan(v, FakeLocal())
    sent = []
    clean.review(v, clean.candidates(v), call=lambda s, prompt, schema: sent.append(prompt) or {"items": []})
    assert "recettes" in "".join(sent)
    assert "asthme" not in "".join(sent) and "hunter2" not in "".join(sent)
