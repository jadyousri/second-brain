from datetime import date

from brain import frontmatter, hublog
from brain.setup import init_vault
from brain.subjects import Subject, create_subject, find_hub


def test_hub_page_lists_filed_notes_by_month_with_titles_and_repo(tmp_path):
    v = tmp_path / "v"; v.mkdir(); init_vault(v)
    create_subject(v, Subject("Plantly", "business", "app"), date(2026, 11, 1))
    hub = find_hub(v, "Plantly")
    frontmatter.set_keys(hub, repos=["alex/plantly-app"])
    about_before = hub.read_text().split("<!-- auto:start log")[0]
    (v / "Notes" / "2026-12-02-x.md").write_text("---\nsubjects: ['[[Plantly]]']\nfiled: 2026-12-02\n---\n# Parrainage\ntexte\n")
    (v / "Notes" / "2026-11-20-y.md").write_text("---\nsubjects: ['[[Plantly]]', '[[Sport]]']\nfiled: 2026-11-20\n---\nIdée classement\n")
    (v / "Notes" / "other.md").write_text("---\nsubjects: ['[[Sport]]']\n---\nrien\n")
    assert hublog.refresh(v) >= 1
    text = hub.read_text()
    assert text.split("<!-- auto:start log")[0] == about_before
    assert "💻 Code: [plantly-app](https://github.com/alex/plantly-app)" in text
    assert "## Linked thoughts (2)\n\n### December 2026\n- 02 · [[2026-12-02-x|Parrainage]]\n\n### November 2026\n- 20 · [[2026-11-20-y|Idée classement]]" in text
    assert hublog.refresh(v) == 0  # nothing changed: no rewrite


def test_hub_page_groups_by_category_when_notes_have_one(tmp_path):
    v = tmp_path / "v"; v.mkdir(); init_vault(v)
    create_subject(v, Subject("Culture", "topic", "films, livres"), date(2026, 11, 1))
    (v / "Notes" / "a.md").write_text("---\nsubjects: ['[[Culture]]']\ncategory: Movies\nfiled: 2026-12-02\n---\nDune 2\n")
    (v / "Notes" / "b.md").write_text("---\nsubjects: ['[[Culture]]']\ncategory: Books\nfiled: 2026-12-01\n---\nSapiens\n")
    (v / "Notes" / "c.md").write_text("---\nsubjects: ['[[Culture]]']\nfiled: 2026-11-30\n---\nExpo photo\n")
    hublog.refresh(v)
    text = find_hub(v, "Culture").read_text()
    assert ("### Books (1)\n- 2026-12-01 · [[b|Sapiens]]\n\n### Movies (1)\n- 2026-12-02 · [[a|Dune 2]]"
            "\n\n### Other (1)\n- 2026-11-30 · [[c|Expo photo]]") in text


def test_hierarchy_parent_lists_children_and_new_courses_go_under_school(tmp_path):
    from brain.hubs import load_hubs
    v = tmp_path / "v"; v.mkdir(); init_vault(v)
    school = v / "Subjects/School/School.md"
    school.parent.mkdir(parents=True)
    school.write_text("---\ntype: area\nstatus: active\ndescription: studies\ngroup_only: true\n---\n# School\n\n"
                      "<!-- auto:start log -->\n<!-- auto:end log -->\n")
    p, _ = create_subject(v, Subject("Reinforcement Learning", "course", "RL"), date(2026, 12, 1))
    assert p == v / "Subjects/School/Current studies/Reinforcement Learning.md"
    meta = frontmatter.read(p)[0]
    assert meta["parent"] == "[[School]]" and meta["group"] == "Current studies"
    (v / "Notes/n.md").write_text("---\nsubjects: ['[[Reinforcement Learning]]']\nfiled: 2026-12-02\n---\nQ-learning\n")
    hublog.refresh(v)
    assert "## Sub-subjects (1)\n\n### Current studies\n- [[Reinforcement Learning]] (1)" in school.read_text()
    assert "↑ Part of [[School]] › Current studies" in p.read_text()
    assert "School" not in [h.name for h in load_hubs(v, routable_only=True)]  # containers are never routed to
    assert "School" in [h.name for h in load_hubs(v)]


def test_private_notes_are_never_named_on_a_subject_page(tmp_path):
    v = tmp_path / "v"; v.mkdir(); init_vault(v)
    create_subject(v, Subject("Plantly", "business", "app"), date(2026, 11, 1))
    (v / "Notes" / "ok.md").write_text("---\nsubjects: ['[[Plantly]]']\nfiled: 2026-12-02\n---\n# Parrainage\ntexte\n")
    (v / "Notes" / "journal-secret.md").write_text(
        "---\nprivate: strict\nsubjects: ['[[Plantly]]']\nfiled: 2026-12-03\n---\n# Mon titre secret\nextrait secret\n")
    hublog.refresh(v)
    text = find_hub(v, "Plantly").read_text()
    assert "Parrainage" in text and "## Linked thoughts (1)" in text
    assert "journal-secret" not in text and "secret" not in text.lower()
