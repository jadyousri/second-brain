from datetime import date

import pytest

from brain.setup import init_vault
from brain.subjects import Subject, create_subject, find_hub


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    v.mkdir()
    init_vault(v)
    return v


def test_hub_has_router_fields_human_section_and_auto_log(vault):
    s = Subject(
        "Graph Analytics", "course", 'Cours "graphes"', aliases=["Analyse de graphes"],
        keywords=["networkx"], parent="Data Science Master",
    )
    p, created = create_subject(vault, s, date(2026, 12, 17))
    assert created and p == vault / "Subjects/Courses/Graph Analytics.md"
    t = p.read_text()
    assert 'description: "Cours \\"graphes\\""' in t
    assert 'aliases: ["Analyse de graphes"]' in t
    assert 'parent: "[[Data Science Master]]"' in t
    assert "## About" in t and "<!-- auto:start log -->" in t


def test_archived_hub_goes_to_archive(vault):
    p, _ = create_subject(vault, Subject("Olist", "project", "done", status="archived"))
    assert p == vault / "Archive/Subjects/Projects/Olist.md"


def test_existing_hub_is_never_touched(vault):
    p, _ = create_subject(vault, Subject("Sport", "area", "v1"))
    p.write_text("my own version")
    p2, created = create_subject(vault, Subject("Sport", "area", "v2"))
    assert p2 == p and not created and p.read_text() == "my own version"


def test_bad_type_rejected(vault):
    with pytest.raises(ValueError):
        create_subject(vault, Subject("X", "hobby", "?"))


def test_find_hub_searches_archive_too(vault):
    create_subject(vault, Subject("Old", "project", "", status="archived"))
    assert find_hub(vault, "Old") is not None
