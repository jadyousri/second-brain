import json
from datetime import datetime, timedelta, timezone

import pytest

from brain import frontmatter
from brain.capture import capture
from brain.daily import daily_path
from brain.filing import load_queue, parse_ticked
from brain.run import load_state, tick
from brain.setup import init_vault
from brain.subjects import Subject, create_subject, find_hub

TZ = timezone(timedelta(hours=1))
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=TZ)


class FakeLLM:
    """Routes by keyword; records calls. Same interface as brain.llm.Ollama."""

    def __init__(self, answers):
        self.answers = answers  # {keyword in note: raw judge JSON}
        self.calls = 0

    def embed(self, texts, kind):
        # hubs [1,0]; notes and proposed new subjects [0,1]: dissimilar, so nothing gets merged
        return [[1.0, 0.0] if kind == "doc" else [0.0, 1.0] for _ in texts]

    def chat_json(self, system, user, schema):
        if "sensitive" in schema["properties"]:  # privacy scan: not a routing call
            s = "diagnostic" in user.lower()
            return {"reason": "santé" if s else "", "category": "health" if s else "none", "sensitive": s}
        if "useless" in schema["properties"]:  # organise.classify: not a routing call
            return {"useless": user.strip() in ("ok", "test"), "task": user.lower().startswith("appeler")}
        self.calls += 1
        note = user.split('"""')[1]
        for kw, ans in self.answers.items():
            if kw in note:
                return {"reason": "r", "fits_existing": bool(ans.get("subjects")),
                        "new_subject_name": "", "new_subject_type": "",
                        "new_subject_description": "", "confidence": 0.9, **ans}
        return {"reason": "?", "fits_existing": False, "subjects": [], "new_subject_name": "",
                "new_subject_type": "", "new_subject_description": "", "confidence": 0.1}


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    v.mkdir()
    init_vault(v)
    for name, typ in [("Plantly", "business"), ("Sport", "area"), ("Entrepreneurship", "area")]:
        create_subject(v, Subject(name, typ, f"{name} hub"))
    return v


LLM = FakeLLM({
    "parrainage": {"subjects": ["Plantly"]},
    "squat": {"subjects": ["Sport"]},
    "espagnol": {"subjects": [], "new_subject_name": "Languages", "new_subject_type": "topic",
                 "new_subject_description": "Learning languages"},
})


def run(vault, when=NOW, llm=LLM, **kw):
    assert tick(vault, when, llm=llm, on_ac=True, **kw)
    return daily_path(vault, when.date()).read_text()


def tick_line(vault, when, old, new):
    p = daily_path(vault, when.date())
    p.write_text(p.read_text().replace(old, new, 1))


def test_new_capture_gets_a_proposal_in_todays_note(vault):
    capture(vault, "Système de parrainage", now=NOW)
    text = run(vault)
    assert "### [[Plantly]]\n- [ ] [[2026-12-17-090000-systeme-de-parrainage|Système de parrainage]]\n" in text


def test_ticking_files_the_note_without_touching_its_text(vault):
    p = capture(vault, "Système de parrainage", now=NOW)
    body_before = frontmatter.read(p)[1]
    run(vault)
    tick_line(vault, NOW, "- [ ] [[2026", "- [x] [[2026")
    text = run(vault, NOW + timedelta(minutes=15))
    filed = vault / "Notes" / "Système de parrainage.md"  # named after its title
    assert not p.exists() and filed.exists()
    meta, body = frontmatter.read(filed)
    assert body == body_before
    assert meta["subjects"] == ["[[Plantly]]"] and meta["status"] == "filed"
    assert meta["created"].startswith("2026-12-17T09:00:00")  # date format preserved
    assert f"[[{filed.stem}|Système de parrainage]]" in find_hub(vault, "Plantly").read_text()
    assert "_Nothing to file._" in text and load_queue(vault) == {}


def test_editing_the_link_before_ticking_corrects_the_route(vault):
    capture(vault, "Système de parrainage", now=NOW)
    run(vault)
    tick_line(vault, NOW, "- [ ] [[2026", "- [x] [[2026")
    tick_line(vault, NOW, "|Système de parrainage]]", "|Système de parrainage]] → [[Entrepreneurship]], [[Plantly]]")
    run(vault, NOW + timedelta(minutes=15))
    note = next((vault / "Notes").glob("*parrainage*.md"))
    assert frontmatter.read(note)[0]["subjects"] == ["[[Entrepreneurship]]", "[[Plantly]]"]
    fb = [json.loads(l) for l in (vault / ".brain/feedback.jsonl").read_text().splitlines()]
    assert fb[-1]["corrected"] is True and fb[-1]["proposed"] == ["Plantly"]


def test_ticking_a_new_subject_creates_its_hub(vault):
    capture(vault, "Apprendre l'espagnol", now=NOW)
    text = run(vault)
    assert "🆕 [[Languages]] (topic)" in text
    tick_line(vault, NOW, "- [ ] [[2026", "- [x] [[2026")
    run(vault, NOW + timedelta(minutes=15))
    hub = vault / "Subjects/Topics/Languages.md"
    assert hub.exists() and "Learning languages" in hub.read_text()
    assert "espagnol" in hub.read_text()


def test_unticked_proposals_wait_and_move_to_the_next_days_note(vault):
    capture(vault, "Séance squat", now=NOW)
    run(vault)
    nxt = NOW + timedelta(days=1)
    text = run(vault, nxt)
    assert "[[Sport]]" in text
    old = daily_path(vault, NOW.date()).read_text()
    assert "_Nothing to file._" in old  # shown in one place only
    assert LLM.calls  # routed once, not re-routed every run


def test_tick_made_yesterday_on_the_phone_is_still_applied(vault):
    capture(vault, "Séance squat", now=NOW)
    run(vault)
    tick_line(vault, NOW, "- [ ] [[2026", "- [x] [[2026")
    run(vault, NOW + timedelta(days=1))
    assert list((vault / "Notes").glob("*squat*.md"))


def test_each_item_is_routed_only_once(vault):
    llm = FakeLLM({"squat": {"subjects": ["Sport"]}})
    capture(vault, "Séance squat", now=NOW)
    run(vault, llm=llm)
    run(vault, NOW + timedelta(minutes=15), llm=llm)
    assert llm.calls == 1


def test_unknown_link_without_new_marker_keeps_item_waiting(vault):
    capture(vault, "Séance squat", now=NOW)
    run(vault)
    tick_line(vault, NOW, "- [ ] [[2026", "- [x] [[2026")
    tick_line(vault, NOW, "|Séance squat]]", "|Séance squat]] → [[Muscu]]")
    run(vault, NOW + timedelta(minutes=15))
    assert list((vault / "Inbox").glob("*squat*.md"))
    assert not list((vault / "Notes").glob("*squat*.md"))


def test_auto_mode_files_confident_items_directly(vault):
    cfg = vault / "System/config.toml"
    cfg.write_text(cfg.read_text().replace("auto_file = false", "auto_file = true"))
    capture(vault, "Séance squat", now=NOW)
    text = run(vault)
    assert list((vault / "Notes").glob("*squat*.md"))
    assert "_Nothing to file._" in text


def test_auto_mode_never_creates_subjects_by_itself(vault):
    cfg = vault / "System/config.toml"
    cfg.write_text(cfg.read_text().replace("auto_file = false", "auto_file = true"))
    capture(vault, "Apprendre l'espagnol", now=NOW)
    text = run(vault)
    assert "🆕 [[Languages]]" in text and not (vault / "Subjects/Topics/Languages.md").exists()


def test_no_routing_on_battery_but_ticks_still_apply(vault):
    capture(vault, "Séance squat", now=NOW)
    run(vault)
    tick_line(vault, NOW, "- [ ] [[2026", "- [x] [[2026")
    capture(vault, "Système de parrainage", now=NOW + timedelta(minutes=5))
    assert tick(vault, NOW + timedelta(minutes=15), llm=LLM, on_ac=False)
    assert list((vault / "Notes").glob("*squat*.md"))  # tick applied
    assert "parrainage" not in json.dumps(load_queue(vault))  # not routed on battery
    assert "battery" in load_state(vault)["router"]


def test_parse_ticked_reads_links_new_marker_and_ignores_reason():
    block = ("- [x] [[a]] → [[Plantly]], 🆕 [[Travel]] (area) · 80% · _voir [[Sport]]_\n"
             "- [ ] [[b]] → [[Sport]]\n")
    (d,) = parse_ticked(block)
    assert d.item == "a" and d.subjects == ["Plantly"] and d.new == [("Travel", "area")]


def test_reroute_applies_ticks_first_then_recomputes_the_rest(vault):
    capture(vault, "Séance squat", now=NOW)
    capture(vault, "Système de parrainage", now=NOW + timedelta(minutes=1))
    run(vault)
    tick_line(vault, NOW, "- [ ] [[2026-12-17-090000", "- [x] [[2026-12-17-090000")
    llm = FakeLLM({"parrainage": {"subjects": ["Entrepreneurship"]}})
    assert tick(vault, NOW + timedelta(minutes=15), llm=llm, on_ac=True, reroute=True)
    assert list((vault / "Notes").glob("*squat*.md"))  # ticked: filed, not rerouted
    assert "### [[Entrepreneurship]]" in daily_path(vault, NOW.date()).read_text()
    assert llm.calls == 1


def fake_claude(answers):
    def call(system, prompt, schema, model="sonnet"):
        items = []
        for stem in [l.split('"')[1] for l in prompt.splitlines() if l.startswith("<note id=")]:
            items.append({"id": stem, "reason": "c", "subjects": answers.get("subjects", []),
                          "new_subject_name": "", "new_subject_type": "", "new_subject_description": "",
                          "confidence": 0.97, "summary": "Résumé court"})
        call.prompts.append(prompt)
        return {"items": items}
    call.prompts = []
    return call


def test_claude_pass_after_18h_overrides_local_proposal_and_adds_summary(vault):
    capture(vault, "Système de parrainage", now=NOW)
    run(vault)
    call = fake_claude({"subjects": ["Plantly", "Entrepreneurship"]})
    evening = NOW.replace(hour=18, minute=30)
    assert tick(vault, evening, llm=LLM, on_ac=True, claude_call=call)
    text = daily_path(vault, NOW.date()).read_text()
    assert "### [[Plantly]] + [[Entrepreneurship]]\n- [ ] [[2026-12-17-090000-systeme-de-parrainage|Système de parrainage]] ☁︎" in text
    assert tick(vault, evening + timedelta(minutes=15), llm=LLM, on_ac=True, claude_call=call)
    assert len(call.prompts) == 1  # once a day
    tick_line(vault, NOW, "- [ ] [[2026", "- [x] [[2026")
    run(vault, evening + timedelta(minutes=30))
    note = next((vault / "Notes").glob("*parrainage*.md"))
    assert frontmatter.read(note)[0]["summary"] == "Résumé court"


def test_claude_pass_waits_until_evening(vault):
    capture(vault, "Système de parrainage", now=NOW)
    call = fake_claude({"subjects": ["Plantly"]})
    assert tick(vault, NOW, llm=LLM, on_ac=True, claude_call=call)
    assert call.prompts == []


def test_private_strict_and_disallowed_kinds_never_reach_claude(vault):
    (vault / "Inbox" / "secret.md").write_text("---\nprivate: strict\n---\nparrainage secret\n")
    (vault / "Inbox" / "mail.md").write_text("---\nkind: mail\n---\nparrainage par mail\n")
    capture(vault, "Séance squat", now=NOW)
    call = fake_claude({"subjects": ["Sport"]})
    assert tick(vault, NOW, llm=LLM, on_ac=True, claude_now=True, claude_call=call)
    sent = "\n".join(call.prompts)
    assert "squat" in sent and "secret" not in sent and "par mail" not in sent


def test_claude_failure_keeps_local_proposals(vault):
    capture(vault, "Séance squat", now=NOW)
    assert tick(vault, NOW, llm=LLM, on_ac=True, claude_now=True)  # conftest makes Claude fail
    assert "### [[Sport]]" in daily_path(vault, NOW.date()).read_text()
    assert "failed" in load_state(vault)["claude_batch"]


def test_grouped_checklist_uses_heading_unless_line_overrides():
    from brain.filing import parse_ticked
    block = ("## 📥 To file (4)\n\n### [[Plantly]] + [[Sport]]\n- [x] [[a|A]] ☁︎\n- [x] [[b|B]] → [[Travel]]\n"
             "\n### 🆕 [[Languages]] (topic) · new subject\n- [x] [[c|C]]\n"
             "\n### ❓ Not sure: replace `?` with a subject, then tick\n- [x] [[d|D]] → [[?]]\n- [x] [[e|E]] → [[Sport]]\n")
    got = {d.item: (d.subjects, d.new) for d in parse_ticked(block)}
    assert got["a"] == (["Plantly", "Sport"], []) and got["b"] == (["Travel"], [])
    assert got["c"] == ([], [("Languages", "topic")])
    assert got["d"] == ([], []) and got["e"] == (["Sport"], [])


def test_empty_notes_are_archived_and_can_be_restored(vault):
    (vault / "Inbox" / "vide.md").write_text("---\nsource: phone\n---\n\n")
    (vault / "Inbox" / "titre.md").write_text("# Nouvelle note\n")
    text = run(vault)
    assert not (vault / "Inbox/vide.md").exists() and (vault / "Archive/Inbox/vide.md").exists()
    assert (vault / "Archive/Inbox/titre.md").exists()
    assert "## 🗑 Archived (2)" in text and "- [ ] [[vide|" in text
    tick_line(vault, NOW, "- [ ] [[vide|", "- [x] [[vide|")
    run(vault, NOW + timedelta(minutes=15))
    assert (vault / "Inbox/vide.md").exists()  # restored, and kept from now on
    run(vault, NOW + timedelta(minutes=30))
    assert (vault / "Inbox/vide.md").exists()


def test_useless_notes_wait_in_archive_group_until_ticked(vault):
    capture(vault, "ok", now=NOW)
    text = run(vault)
    assert "### 🗑 Archive?" in text
    tick_line(vault, NOW, "- [ ] [[2026-12-17-090000-ok|", "- [x] [[2026-12-17-090000-ok|")
    run(vault, NOW + timedelta(minutes=15))
    assert (vault / "Archive/Inbox/2026-12-17-090000-ok.md").exists()


def test_tasks_are_filed_and_listed_until_done(vault):
    cfg = vault / "System/config.toml"
    cfg.write_text(cfg.read_text().replace("auto_file = false", "auto_file = true"))
    llm = FakeLLM({"proprio": {"subjects": ["Plantly"]}})
    capture(vault, "appeler le proprio", now=NOW)
    text = run(vault, llm=llm)
    note = next((vault / "Notes").glob("*proprio*.md"))  # auto-filed (existing subject)
    assert frontmatter.read(note)[0]["task"] == "open"
    assert "## ✅ Tasks (1): tick when done\n- [ ] [[" in text
    tick_line(vault, NOW, f"- [ ] [[{note.stem}|", f"- [x] [[{note.stem}|")
    text = run(vault, NOW + timedelta(minutes=15), llm=llm)
    assert frontmatter.read(note)[0]["task"] == "done" and "✅ Tasks" not in text


def test_auto_mode_never_creates_subjects(vault):
    cfg = vault / "System/config.toml"
    cfg.write_text(cfg.read_text().replace("auto_file = false", "auto_file = true"))
    capture(vault, "Apprendre l'espagnol", now=NOW)
    run(vault)
    assert list((vault / "Inbox").glob("*espagnol*.md"))


def test_rename_all_gives_readable_names_and_rewrites_links(vault):
    from brain import names
    n = vault / "Notes" / "2026-12-18-104512-idee-plantly.md"
    n.write_text("---\nsubjects: ['[[Plantly]]']\n---\n# Idée : classement hebdo\ntexte\n")
    other = vault / "Notes" / "2026-12-19-task-appeler.md"
    other.write_text("---\ncreated: 2026-12-19\nfrom: '[[2026-12-18-104512-idee-plantly]]'\n---\nAppeler\n")
    mine = vault / "Notes" / "Mon texte.md"
    mine.write_text("Voir [[2026-12-18-104512-idee-plantly|cette idée]] et [[2026-12-18-104512-idee-plantly]].\n")
    mapping = names.rename_all(vault)
    assert mapping == {"2026-12-18-104512-idee-plantly": "Idée - classement hebdo", "2026-12-19-task-appeler": "Appeler"}
    new = vault / "Notes" / "Idée - classement hebdo.md"
    assert new.exists() and frontmatter.read(new)[0]["created"] == "2026-12-18"
    assert mine.read_text() == "Voir [[Idée - classement hebdo|cette idée]] et [[Idée - classement hebdo]].\n"
    assert "[[Idée - classement hebdo]]" in (vault / "Notes" / "Appeler.md").read_text()
