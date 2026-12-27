import os
from datetime import date, datetime

from brain import frontmatter, notecmd
from brain.daily import ensure_daily
from brain.setup import init_vault

NOW = datetime(2026, 12, 24, 14, 0)
LATER = __import__("time").time() + 3600


def _vault(tmp_path):
    v = tmp_path / "v"; v.mkdir(); init_vault(v)
    return v


def _old(p):
    t = __import__("time").time() - 600
    os.utime(p, (t, t))


def test_parse_commands():
    assert notecmd.parse("@ai improve") == ("improve", "")
    assert notecmd.parse("@ai mets en forme stp") == ("format", "stp")
    assert notecmd.parse("- @AI développe côté marketing") == ("develop", "côté marketing")
    assert notecmd.parse("@ai fais-en un post LinkedIn") == ("free", "fais-en un post LinkedIn")
    assert notecmd.parse("@ai") == ("improve", "")
    assert notecmd.parse("mail: alex@ai.com") is None


def test_improve_rewrites_in_place_and_keeps_original_folded(tmp_path):
    v = _vault(tmp_path)
    p = v / "Inbox" / "idee.md"
    p.write_text("---\nsource: phone\n---\nidée app: points quand on invite un ami\n@ai improve\n")
    _old(p)
    seen = {}

    def claude(system, prompt, schema):
        seen["prompt"] = prompt
        return {"agent": "business", "instructions": "Structure it with headings"}

    def writer(vault, agent, instructions, note, llm):
        seen.update(agent=agent, instructions=instructions, note=note)
        return "```markdown\n# Parrainage\n- Points par ami invité\n```"

    cmds = notecmd.scan(v, now=LATER)
    assert [c.kind for c in cmds] == ["improve"]
    notecmd.step(v, cmds, llm=None, now=NOW, claude_call=claude, writer=writer)
    text = p.read_text()
    meta, body = frontmatter.split(text)
    assert meta["source"] == "phone"
    assert body.startswith("# Parrainage\n\n- Points par ami invité\n\n> [!quote]- Original (2026-12-24 14:00)")
    assert "> idée app: points quand on invite un ami\n> @ai improve" in body
    assert seen["agent"] == "business" and "@ai" not in seen["note"]
    assert notecmd.scan(v, now=LATER) == []  # the command is now inside the folded original


def test_private_note_is_planned_locally_never_sent_to_claude(tmp_path):
    v = _vault(tmp_path)
    p = v / "Notes" / "secret.md"
    p.write_text("---\nprivate: strict\n---\ntexte privé\n@ai format\n")
    _old(p)

    def claude(*a):
        raise AssertionError("private note sent to Claude")

    notecmd.step(v, notecmd.scan(v, now=LATER), None, NOW, claude_call=claude,
                 writer=lambda *a: "# Texte privé")
    assert p.read_text().split("---\n", 2)[2].startswith("# Texte privé")


def test_note_edited_while_ai_works_is_not_overwritten(tmp_path):
    v = _vault(tmp_path)
    p = v / "Inbox" / "n.md"
    p.write_text("brouillon\n@ai improve\n")
    _old(p)

    def writer(*a):
        p.write_text("brouillon modifié par l'utilisateur\n@ai improve\n")  # the user types meanwhile
        return "# Propre"

    notecmd.step(v, notecmd.scan(v, now=LATER), None, NOW, claude_call=lambda *a: {"agent": "writer", "instructions": "x"},
                 writer=writer)
    assert p.read_text() == "brouillon modifié par l'utilisateur\n@ai improve\n"
    assert notecmd.load(v) == {}  # will be retried at the next run


def test_daily_note_command_rewrites_only_the_notes_section(tmp_path):
    v = _vault(tmp_path)
    p = ensure_daily(v, date(2026, 12, 24))
    p.write_text(p.read_text().replace("## Notes\n", "## Notes\nidée en vrac\n@ai improve\n"))
    _old(p)
    blocks_before = p.read_text()[p.read_text().index("<!-- auto:start"):]
    notecmd.step(v, notecmd.scan(v, now=LATER), None, NOW, claude_call=lambda *a: {"agent": "writer", "instructions": "x"},
                 writer=lambda *a: "Idée propre.")
    text = p.read_text()
    assert "## Notes\nIdée propre.\n\n> [!quote]- Original" in text
    assert text.endswith(blocks_before)  # automatic blocks untouched


class FakeLLM:
    def chat_json(self, system, user, schema):
        return {"tasks": ["Appeler le proprio", "Renouveler le passeport"]}


def test_tasks_command_creates_open_task_notes(tmp_path):
    v = _vault(tmp_path)
    p = v / "Notes" / "semaine.md"
    p.write_text("---\nsubjects: ['[[Admin]]']\n---\nCette semaine: proprio, passeport\n@ai tasks\n")
    _old(p)
    notecmd.step(v, notecmd.scan(v, now=LATER), FakeLLM(), NOW)
    tasks = sorted(p for p in (v / "Notes").glob("*.md") if p.name != "semaine.md")
    assert [p.name for p in tasks] == ["Appeler le proprio.md", "Renouveler le passeport.md"]
    meta = frontmatter.read(tasks[0])[0]
    assert meta["task"] == "open" and meta["subjects"] == ["[[Admin]]"] and meta["from"] == "[[semaine]]"
    assert "> [!check] 2 task(s) added to ✅ Tasks" in p.read_text() and "@ai tasks" not in p.read_text()
