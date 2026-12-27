import pytest

from brain import batch
from brain.claude import ClaudeError
from brain.llm import Ollama


@pytest.fixture(autouse=True)
def no_real_models(monkeypatch):
    """Tests never call the real local models: routing is off unless a test passes a fake."""
    monkeypatch.setattr(Ollama, "available", lambda self: False)


@pytest.fixture(autouse=True)
def no_real_claude(monkeypatch):
    """Tests never spend the Claude quota: the real CLI call always fails here."""
    def refuse(*a, **k):
        raise ClaudeError("disabled in tests")
    monkeypatch.setattr(batch, "claude_json", refuse)
