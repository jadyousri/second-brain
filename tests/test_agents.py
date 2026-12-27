from datetime import date

import pytest
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from brain import agents, index
from brain.capture import capture
from brain.daily import ensure_daily
from brain.setup import init_vault


@pytest.fixture
def vault(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    v.mkdir()
    init_vault(v)
    ensure_daily(v, date.today())
    (v / "Notes" / "secret.md").write_text("---\nprivate: strict\n---\nTrès privé\n")
    index.update(v)
    monkeypatch.setattr(agents, "PROJECTS_DIR", tmp_path / "Projects")
    return v


def _last_tool_return(messages):
    for m in reversed(messages):
        for p in getattr(m, "parts", []):
            if isinstance(p, ToolReturnPart):
                return p
    return None


def scripted(messages, info: AgentInfo):
    """Orchestrator delegates to the secretary; the secretary reads `today`, then answers."""
    tools = {t.name for t in info.function_tools}
    ret = _last_tool_return(messages[-1:])
    if "delegate" in tools:
        if ret is None:
            return ModelResponse(parts=[ToolCallPart("delegate", {"agent": "secretary", "task": "plan my day"})])
        return ModelResponse(parts=[TextPart(f"Orchestrator: {ret.content}")])
    if ret is None:
        return ModelResponse(parts=[ToolCallPart("today", {})])
    return ModelResponse(parts=[TextPart("Secretary: daily note read" if "type: daily" in str(ret.content) else "??")])


def test_orchestrator_delegates_and_specialist_uses_its_tools(vault):
    o = agents.Orchestrator(vault, confirm=lambda m: False, model=FunctionModel(scripted), embed=None)
    out, trace = o.ask("Organise ma journée")
    assert out == "Secretary: daily note read"  # the specialist's own words, not a paraphrase
    assert trace == ["→ secretary", "today"]
    out2, _ = o.ask("et demain ?")  # history kept between turns
    assert len(o.history) > 4


def test_default_agents_are_written_once_and_editable(vault):
    # created by `brain init`
    assert {p.stem for p in (vault / "System/Agents").glob("*.md")} == {
        "orchestrator", "secretary", "course", "business", "coding", "writer"}
    p = vault / "System/Agents/business.md"
    p.write_text(p.read_text().replace("business partner", "associé exigeant").replace("propose_note", "rm_rf"))
    assert agents.ensure_default_agents(vault) == []
    spec = agents.load_agents(vault)["business"]
    assert "associé exigeant" in spec.instructions
    assert "rm_rf" not in spec.tools  # unknown tools are ignored


def test_agents_only_create_inbox_notes(vault):
    refused = agents.t_propose_note(agents.Deps(vault, None, request="Des idées pour Plantly ?"), "Plan", "x")
    assert refused.startswith("Not saved") and not list((vault / "Inbox").glob("*.md"))
    deps = agents.Deps(vault, None, request="Garde ce plan dans mes notes")
    msg = agents.t_propose_note(deps, "Plan Plantly", "1. MVP", ["Plantly"])
    (p,) = [x for x in (vault / "Inbox").glob("*.md")]
    assert p.stem in msg and "[[Plantly]]" in p.read_text() and "source: agent" in p.read_text()


def test_cloud_agents_never_see_private_notes(vault):
    assert "Très privé" in agents.t_read_note(agents.Deps(vault, None), "secret")
    assert "Très privé" not in agents.t_read_note(agents.Deps(vault, None, cloud=True), "secret")
    assert agents.t_search_notes(agents.Deps(vault, None, cloud=True), "privé") == []


def test_coding_needs_confirmation(vault, monkeypatch):
    called = []
    monkeypatch.setattr("brain.claude.claude_code", lambda *a, **k: called.append(a) or "ok")
    out = agents.t_start_coding(agents.Deps(vault, None, confirm=lambda m: False), "Plantly", "POC")
    assert "Cancelled" in out and not called and not (agents.PROJECTS_DIR / "Plantly").exists()
    out = agents.t_start_coding(agents.Deps(vault, None, confirm=lambda m: True), "Plantly", "POC")
    assert called and (agents.PROJECTS_DIR / "Plantly").is_dir()


def test_capture_tool_refuses_unless_asked(vault):
    assert agents.t_capture(agents.Deps(vault, None, request="planifie ma semaine"), "x").startswith("Not saved")
    assert "Saved" in agents.t_capture(agents.Deps(vault, None, request="note: appeler le proprio"), "appeler")


def test_specialist_sees_previous_exchange_on_follow_up(vault):
    seen = []

    def model(messages, info):
        tools = {t.name for t in info.function_tools}
        ret = _last_tool_return(messages[-1:])
        if "delegate" in tools:
            if ret is None:
                return ModelResponse(parts=[ToolCallPart("delegate", {"agent": "course", "task": "quiz"})])
            return ModelResponse(parts=[TextPart("ok")])
        seen.append(str(messages[0].parts[-1].content))
        return ModelResponse(parts=[TextPart("Question: what is gamma?")])

    o = agents.Orchestrator(vault, confirm=lambda m: False, model=FunctionModel(model), embed=None)
    o.ask("Quiz me on RL")
    o.ask("the discount factor")
    assert "Question: what is gamma?" in seen[-1] and "the discount factor" in seen[-1]


def test_reply_to_a_specialist_question_goes_straight_back_to_it(vault):
    calls = {"orchestrator": 0, "course": 0}

    def model(messages, info):
        tools = {t.name for t in info.function_tools}
        ret = _last_tool_return(messages[-1:])
        if "delegate" in tools:
            calls["orchestrator"] += 1
            if ret is None:
                return ModelResponse(parts=[ToolCallPart("delegate", {"agent": "course", "task": "quiz"})])
            return ModelResponse(parts=[TextPart("ok")])
        calls["course"] += 1
        return ModelResponse(parts=[TextPart("What is gamma?" if calls["course"] == 1 else "Correct!")])

    o = agents.Orchestrator(vault, confirm=lambda m: False, model=FunctionModel(model), embed=None)
    assert o.ask("Quiz me")[0] == "What is gamma?"
    before = calls["orchestrator"]
    out, trace = o.ask("the discount factor")
    assert out == "Correct!" and calls["orchestrator"] == before and trace == ["→ course (follow-up)"]


def test_after_a_no_coding_is_not_asked_again(vault, monkeypatch):
    asked = []
    monkeypatch.setattr("brain.claude.claude_code", lambda *a, **k: "ran")
    deps = agents.Deps(vault, None, confirm=lambda m: asked.append(m) or False)
    agents.t_start_coding(deps, "Plantly", "POC v1")
    out = agents.t_start_coding(deps, "Plantly", "POC v2")
    assert len(asked) == 1 and "Do not retry" in out
