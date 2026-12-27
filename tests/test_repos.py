from datetime import date

from brain import frontmatter, repos
from brain.hubs import load_hubs
from brain.setup import init_vault
from brain.subjects import Subject, create_subject


def _vault(tmp_path):
    v = tmp_path / "v"; v.mkdir(); init_vault(v)
    create_subject(v, Subject("Plantly App", "project", "Web app for plant care", aliases=["PA"]), date(2026, 1, 1))
    create_subject(v, Subject("NBA Predictions", "project", "Predict NBA game outcomes"), date(2026, 1, 1))
    return v


R = [repos.Repo("alex/plantly-app", "", True, "2026-11-06", "TypeScript"),
     repos.Repo("alex/NBA-2026-2027", "", True, "2026-10-30", ""),
     repos.Repo("alex/desktop-tutorial", "GitHub Desktop tutorial", True, "2023-04-05", "")]


def test_literal_match_and_unknown_without_model(tmp_path):
    v = _vault(tmp_path)
    props = repos.propose(R, load_hubs(v), None, "m", v)
    assert props["alex/plantly-app"][0] == "Plantly App"
    assert props["alex/desktop-tutorial"][0] == "?"


def test_tick_links_repo_in_hub_frontmatter_only(tmp_path):
    v = _vault(tmp_path)
    hub = v / "Subjects/Projects/NBA Predictions.md"
    body_before = frontmatter.read(hub)[1]
    props = repos.propose(R, load_hubs(v), None, "m", v)
    p = repos.write_review(v, repos.render(R, props, {}))
    text = p.read_text()
    text = text.replace("- [ ] `alex/plantly-app`", "- [x] `alex/plantly-app`")
    text = text.replace("- [ ] `alex/NBA-2026-2027` → ?", "- [x] `alex/NBA-2026-2027` → [[nba predictions]]")
    text = text.replace("- [ ] `alex/desktop-tutorial` → ?", "- [x] `alex/desktop-tutorial` → [[Nope]]")
    p.write_text(text)
    applied = repos.harvest(v)
    assert sorted(applied) == [("alex/NBA-2026-2027", "NBA Predictions"), ("alex/plantly-app", "Plantly App")]
    assert frontmatter.read(hub)[0]["repos"] == ["alex/NBA-2026-2027"]
    assert frontmatter.read(hub)[1] == body_before
    out = p.read_text()
    assert "- ✓ `alex/NBA-2026-2027` → [[NBA Predictions]]" in out
    assert "- [ ] `alex/desktop-tutorial` → [[Nope]]" in out and "subject not found" in out
    assert repos.harvest(v) == []  # idempotent
    assert repos.linked(v) == {"alex/plantly-app": "Plantly App", "alex/NBA-2026-2027": "NBA Predictions"}
