import os

from brain.config import load_env


def test_env_file_loads_keys_without_overriding(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("# comment\nexport FOO_KEY='abc'\nBAR=1\n")
    monkeypatch.setenv("BAR", "kept")
    monkeypatch.delenv("FOO_KEY", raising=False)
    monkeypatch.delenv("BRAIN_ENV", raising=False)
    assert load_env(f) == ["FOO_KEY"]
    assert os.environ["FOO_KEY"] == "abc" and os.environ["BAR"] == "kept"
    monkeypatch.delenv("FOO_KEY")
