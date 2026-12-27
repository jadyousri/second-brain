import pytest

from brain import index, mcp_server
from brain.setup import init_vault
from brain.subjects import Subject, create_subject


@pytest.fixture
def vault(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    v.mkdir()
    init_vault(v)
    create_subject(v, Subject("Plantly", "business", "web app"))
    (v / "Notes" / "idee.md").write_text("Parrainage pour Plantly.\n")
    (v / "Notes" / "journal.md").write_text("---\nprivate: strict\n---\nPlantly me stresse.\n")
    index.update(v)
    monkeypatch.setenv("BRAIN_VAULT", str(v))
    return v


def test_search_tool_never_returns_private_notes(vault):
    notes = [h["note"] for h in mcp_server.tool_search("plantly")]
    assert "idee" in notes and "journal" not in notes


def test_read_tool_refuses_private_and_outside_vault(vault):
    assert "Parrainage" in mcp_server.tool_read("[[idee]]")
    assert "private" in mcp_server.tool_read("journal") and "stresse" not in mcp_server.tool_read("journal")
    assert mcp_server.tool_read("../../etc/passwd").startswith("Not found")


def test_subjects_tool_lists_hubs(vault):
    assert [s["name"] for s in mcp_server.tool_subjects()] == ["Plantly"]


def test_server_registers_four_tools(vault):
    import asyncio
    tools = asyncio.run(mcp_server.build().list_tools())
    assert {t.name for t in tools} == {"search_notes", "read_note", "list_subjects", "waiting_to_file"}


def test_private_note_never_leaks_through_generated_pages(tmp_path, monkeypatch):
    """A private note's title/excerpt must not reach MCP via subject pages, daily notes or the queue."""
    from datetime import date

    from brain import daily, filing, hublog
    v = tmp_path / "v"; v.mkdir(); init_vault(v)
    create_subject(v, Subject("Plantly", "business", "app"))
    (v / "Notes" / "2026-12-20-journal-secretword.md").write_text(
        "---\nprivate: strict\nsubjects: ['[[Plantly]]']\nfiled: 2026-12-20\n---\n# Secretword title\nsecretword body\n")
    (v / "Notes" / "public.md").write_text("---\nsubjects: ['[[Plantly]]']\nfiled: 2026-12-20\n---\n# Parrainage\ntexte\n")
    (v / "Inbox" / "2026-12-20-secretword-inbox.md").write_text("---\nprivate: strict\n---\nsecretword inbox\n")
    filing.save_queue(v, {"2026-12-20-secretword-inbox": {"proposal": {"subjects": ["Plantly"], "confidence": 0.9, "reason": "x"}}})
    hublog.refresh(v)
    daily.ensure_daily(v, date(2026, 12, 20))
    daily.refresh_captured(v, date(2026, 12, 20))
    # an answer quoting a private note, as a local agent could write it
    d = daily.daily_path(v, date(2026, 12, 20))
    d.write_text(d.read_text().replace("<!-- auto:end answers -->", "secretword quoted\n<!-- auto:end answers -->"))
    index.update(v)
    monkeypatch.setenv("BRAIN_VAULT", str(v))

    assert mcp_server.tool_search("secretword") == []
    assert "secretword" not in str(mcp_server.tool_search("Plantly")).lower()
    hub = mcp_server.tool_read("Plantly")
    assert "secretword" not in hub.lower() and "generated list omitted" in hub
    assert "secretword" not in mcp_server.tool_read("2026-12-20").lower()
    assert mcp_server.tool_waiting() == []
