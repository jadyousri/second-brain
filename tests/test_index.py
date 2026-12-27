import pytest

from brain import index
from brain.setup import init_vault


class Emb:
    """Toy embeddings: 3 'meaning' axes driven by keywords."""
    AXES = [("sport", "squat", "musculation"), ("plantly", "app", "parrainage"), ("voyage", "lisbonne", "travel")]

    def __init__(self):
        self.calls = 0

    def embed(self, texts, kind):
        self.calls += len(texts)
        return [[1.0 if any(w in t.lower() for w in ax) else 0.01 for ax in self.AXES] for t in texts]


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    v.mkdir()
    init_vault(v)
    (v / "Notes" / "jambes.md").write_text("---\nsubjects: ['[[Sport]]']\n---\nSéance de squat lourde, 5x5.\n")
    (v / "Notes" / "referral.md").write_text("Idée: système de parrainage pour Plantly.\n")
    (v / "Notes" / "secret.md").write_text("---\nprivate: strict\n---\nMon journal intime sur Plantly.\n")
    (v / "System" / "Status.md").write_text("Plantly status")  # never indexed
    return v


def test_keyword_search_ignores_accents_and_system_folder(vault):
    index.update(vault)
    hits = index.search(vault, "seance squat")
    assert hits[0].note == "jambes"
    assert all(not h.path.startswith("System") for h in index.search(vault, "plantly"))


def test_private_strict_hidden_unless_asked(vault):
    index.update(vault)
    assert "secret" not in [h.note for h in index.search(vault, "plantly")]
    assert "secret" in [h.note for h in index.search(vault, "plantly", include_private=True)]


def test_vector_search_finds_meaning_without_shared_words(vault):
    emb = Emb()
    index.update(vault, emb)
    hits = index.search(vault, "musculation", llm=emb)  # word absent from the note
    assert hits and hits[0].note == "jambes"


def test_incremental_update_only_touches_changed_files(vault):
    emb = Emb()
    index.update(vault, emb)
    first = emb.calls
    assert index.update(vault, emb)["indexed"] == 0 and emb.calls == first
    (vault / "Notes" / "jambes.md").write_text("Voyage à Lisbonne.\n")
    s = index.update(vault, emb)
    assert s["indexed"] == 1 and s["embedded"] >= 1
    assert index.search(vault, "squat") == []
    (vault / "Notes" / "jambes.md").unlink()
    assert index.update(vault, emb)["removed"] == 1


def test_auto_markers_are_not_indexed_and_long_notes_are_chunked():
    body = "# A\n<!-- auto:start apple-note -->\n" + ("mot " * 900) + "\n<!-- auto:end apple-note -->\n"
    parts = index.chunk(body)  # a copied note's own text is indexed, without the markers
    assert len(parts) >= 2 and all("auto:" not in t for _, t in parts)


def test_generated_lists_are_not_indexed():
    body = "# Plantly\nabout\n<!-- auto:start log -->\n- [[journal-secret|Titre secret]]\n<!-- auto:end log -->\n"
    assert "secret" not in str(index.chunk(body)).lower()


def test_resolve_stays_inside_the_vault(vault):
    assert index.resolve(vault, "[[jambes]]").name == "jambes.md"
    assert index.resolve(vault, "../../etc/passwd") is None
    assert index.resolve(vault, "System/Status") is None
