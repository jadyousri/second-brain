import subprocess
from datetime import date

import pytest

from brain import build, frontmatter
from brain.setup import init_vault
from brain.subjects import Subject, create_subject, find_hub


def git(*a, cwd=None):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def env(tmp_path, monkeypatch):
    v = tmp_path / "vault"; v.mkdir(); init_vault(v)
    create_subject(v, Subject("Plantly", "business", "app"), date(2026, 11, 1))
    projects = tmp_path / "Projects"; projects.mkdir()
    monkeypatch.setattr(build, "PROJECTS_DIR", projects)
    # a "GitHub" remote with one commit on main, and a local clone of it one level deep
    remote = tmp_path / "remote.git"
    git("init", "-q", "--bare", "-b", "main", str(remote))
    seed = tmp_path / "seed"; git("clone", "-q", str(remote), str(seed))
    (seed / "README.md").write_text("hi"); git("add", ".", cwd=seed)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init", cwd=seed); git("push", "-q", "origin", "main", cwd=seed)
    clone = projects / "Plantly" / "plantly-app"; clone.parent.mkdir()
    git("clone", "-q", str(remote), str(clone))
    git("remote", "set-url", "origin", "https://github.com/alex/plantly-app.git", cwd=clone)
    return v, clone, remote


def test_where_finds_linked_repo_and_its_local_clone(env):
    v, clone, _ = env
    frontmatter.set_keys(find_hub(v, "Plantly"), repos=["alex/plantly-app"])
    out = build.resolve(v, "plantly")
    assert out["hub"] == "Plantly" and out["linked_repos"] == [{"repo": "alex/plantly-app", "local": [str(clone)]}]


def test_context_leaves_private_and_disallowed_notes_out(env):
    v, *_ = env
    (v / "Notes/a.md").write_text("---\nsubjects: ['[[Plantly]]']\nfiled: 2026-12-01\n---\nIdée classement\n")
    (v / "Notes/b.md").write_text("---\nsubjects: ['[[Plantly]]']\nprivate: strict\n---\nsecret\n")
    (v / "Notes/c.md").write_text("---\nsubjects: ['[[Plantly]]']\nkind: mail\n---\nmail perso\n")
    text = build.context(v, "Plantly")
    assert "Idée classement" in text and "secret" not in text and "mail perso" not in text
    assert "2 private or non-shareable note(s) left out" in text


def test_prepare_updates_clone_on_a_new_branch_and_refuses_dirty_trees(env):
    v, clone, remote = env
    git("remote", "set-url", "origin", str(remote), cwd=clone)  # offline stand-in for GitHub
    out = build.prepare("alex/plantly-app", "Classement hebdo", local=str(clone))
    assert out["branch"].startswith("brain/") and out["branch"].endswith("-classement-hebdo") and out["base"] == "main"
    assert git("branch", "--show-current", cwd=clone) == out["branch"]
    (clone / "README.md").write_text("changed by the user")
    with pytest.raises(SystemExit, match="uncommitted"):
        build.prepare("alex/plantly-app", "other", local=str(clone))


def test_new_project_is_local_only_and_link_shows_on_hub(env):
    v, *_ = env
    out = build.prepare(None, "poc", new="Plantly POC")
    assert out["new"] and (build.PROJECTS_DIR / "Plantly POC/.git").exists()
    build.link(v, "Plantly", "alex/plantly-app", "Classement hebdo", pr="https://github.com/alex/plantly-app/pull/3")
    text = find_hub(v, "Plantly").read_text()
    assert "💻 Code: [plantly-app]" in text and "🔨" in text and "pull/3" in text
    assert frontmatter.read(find_hub(v, "Plantly"))[0]["repos"] == ["alex/plantly-app"]
