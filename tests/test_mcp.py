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
