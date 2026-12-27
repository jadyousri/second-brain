import json
from datetime import datetime, timedelta, timezone

from brain import applecmd, notecmd
from brain.applenotes import AppleNote
from brain.setup import init_vault

NOW = datetime(2026, 12, 25, 13, 30, tzinfo=timezone.utc)


def note(text, minutes_ago=5, nid="x-coredata://n1"):
    return AppleNote(nid, "Idée", "Second Brain", NOW - timedelta(days=1), NOW - timedelta(minutes=minutes_ago), False, text)


class FakeNotes:
    def __init__(self, n, attachments=0):
        self.body, self.mod, self.att, self.calls, self.new = "<div>orig</div>", n.modified, attachments, [], []

    def __call__(self, script, *args):
        self.calls.append(script)
        if script == applecmd._BODY:
            return json.dumps({"body": self.body, "modified": self.mod.isoformat(), "attachments": self.att, "name": "Idée"})
        if script == applecmd._APPEND:
            assert args[1] == self.mod.isoformat()
            self.body += args[2]
            return "ok\n"
        if script == applecmd._NEW_NOTE:
            self.new.append(args[1])
            return "ok"


def writer(vault, agent, instructions, text, llm):
    assert "@ai" not in text and "ancienne réponse" not in text
    return "# Version propre\n\nTexte **amélioré**"


def test_apple_command_appends_result_once(tmp_path):
    v = tmp_path / "v"; v.mkdir(); init_vault(v)
    n = note("Idée\nmon brouillon\n@ai improve\n── 🤖 AI · old ──\nancienne réponse\n── fin AI ──")
    fake = FakeNotes(n)
    status = applecmd.step(v, [n], None, NOW, claude_call=lambda *a: {"agent": "writer", "instructions": "x"},
                           writer=writer, jxa=fake)
    assert status.startswith("1 done")
    assert fake.body.startswith("<div>orig</div>")  # user's text untouched, result appended
    assert "🤖 AI" in fake.body and "<b>amélioré</b>" in fake.body and "fin AI" in fake.body
    assert list((v / ".brain" / "apple-backups").glob("*.html"))  # backup before writing
    # second run: same command line is not run again
    assert applecmd.step(v, [n], None, NOW, writer=writer, jxa=fake) == ""


def test_apple_command_waits_while_typing_and_skips_changed_note(tmp_path):
    v = tmp_path / "v"; v.mkdir(); init_vault(v)
    assert applecmd.step(v, [note("x\n@ai improve", minutes_ago=0)], None, NOW, writer=writer, jxa=FakeNotes(note(""))) == ""
    n = note("x\n@ai improve")
    fake = FakeNotes(n)
    fake.mod = n.modified + timedelta(minutes=1)  # edited on the phone after we read it
    applecmd.step(v, [n], None, NOW, claude_call=lambda *a: {"agent": "writer", "instructions": "x"}, writer=writer, jxa=fake)
    assert fake.body == "<div>orig</div>" and not notecmd.load(v)  # untouched, retried next run


def test_note_with_attachments_gets_a_reply_note_instead(tmp_path):
    v = tmp_path / "v"; v.mkdir(); init_vault(v)
    n = note("photo\n@ai décris")
    fake = FakeNotes(n, attachments=1)
    applecmd.step(v, [n], None, NOW, claude_call=lambda *a: {"agent": "writer", "instructions": "x"}, writer=writer, jxa=fake)
    assert fake.body == "<div>orig</div>" and len(fake.new) == 1 and "🤖 Idée" in fake.new[0]
