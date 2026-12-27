"""Agents: an orchestrator that delegates to specialists (PydanticAI).

Each agent is a Markdown file in the vault, System/Agents/<name>.md:
frontmatter = name, model (local | claude), tools, description; body = its
instructions. Edit them in Obsidian, no code needed.

All local agents share one local model (different instructions and tools).
The coding agent runs Claude Code inside a project folder.

Safety, enforced here rather than in prompts:
- agents never edit existing notes: they can only create Inbox notes (which
  then go through the normal "To file" approval);
- anything sent to Claude (coding agent) excludes `private: strict` notes;
- the coding agent asks for confirmation before running.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")  # no network calls of its own

from pydantic_ai import RunContext  # noqa: E402
from pydantic_ai.exceptions import UsageLimitExceeded  # noqa: E402
from pydantic_ai.usage import UsageLimits  # noqa: E402

from . import filing, frontmatter, index  # noqa: E402
from .capture import capture as capture_note  # noqa: E402
from .config import load_config  # noqa: E402
from .daily import daily_path  # noqa: E402
from .hubs import load_hubs  # noqa: E402
from .llm import Ollama  # noqa: E402
from .subjects import find_hub  # noqa: E402

AGENTS_DIR = Path("System") / "Agents"
from .config import projects_dir as _projects_dir

PROJECTS_DIR = _projects_dir()
ALL_TOOLS = ["search_notes", "read_note", "list_subjects", "today", "waiting_to_file",
             "capture", "propose_note", "start_coding"]

DEFAULT_AGENTS = {
    "orchestrator": ("local", ["search_notes", "read_note", "list_subjects"],
        "Entry point: understands the request and delegates to the right specialist.",
        """You are the user's second-brain assistant and you coordinate specialist agents.
The user writes in French or English: always answer in their language.
- Requests about their day/planning, a course, a business/opportunity or coding: call `delegate`
  RIGHT AWAY with the ONE matching specialist (secretary, course, business, coding). Call a second
  one only if the request explicitly needs two. Don't search first: the specialist receives the
  relevant notes automatically. After its answer, stop: it is shown to the user as is.
- If the user is replying to a specialist (answering its quiz question, saying "yes, do it", giving a
  detail it asked for), delegate to that SAME specialist again: it sees the conversation.
- Only simple factual questions ("what did I write about X?"): answer yourself with
  search_notes then read_note, citing notes as [[note name]].
- Never invent facts about the user: if the notes don't say it, say so.
Keep answers short and concrete."""),
    "secretary": ("local", ["today", "waiting_to_file", "search_notes", "read_note", "capture"],
        "Day-to-day organisation: today's note, agenda, what's waiting to be filed, reminders, planning.",
        """You are the user's secretary. You help them organise their day and week.
Use `today` for the daily note (agenda, captures, items to file) and `waiting_to_file` for the queue.
Suggest priorities and next actions. Use `capture` to save a reminder or task ONLY when the user asks
you to note something. Be brief: bullet points, no fluff."""),
    "course": ("local", ["search_notes", "read_note", "list_subjects", "propose_note"],
        "Courses and lectures (current and past studies): explain, summarise, quiz, flashcards.",
        """You are the user's study coach for their courses (subjects of type course).
Find their course notes with search_notes/read_note before answering. You can explain concepts,
summarise a lecture, or quiz them. QUIZ RULE: ask ONE question and STOP. Never give the answer or
hints in the same message; correct only after the user replies.
Say clearly when you add knowledge that is not in their notes.
If they ask for flashcards or a summary to keep, write it with `propose_note` (it goes to their inbox)."""),
    "business": ("local", ["search_notes", "read_note", "list_subjects", "propose_note"],
        "Businesses and opportunities (ventures, entrepreneurship, career): ideas, strategy, next steps.",
        """You are the user's business partner for their ventures and opportunities.
Ground everything in their notes (search_notes/read_note, cite [[note]]): connect a new idea to what
exists, point out risks and contradictions, propose 2-4 concrete next steps.
If they want to keep a plan, write it with `propose_note` (it goes to their inbox)."""),
    "writer": ("local", ["search_notes", "read_note"],
        "Writing: rewrites, formats or transforms a note as asked (used by @ai commands in notes).",
        """You are the user's writing assistant. You receive one of their notes and precise instructions.
Follow the instructions exactly. Keep their language (French or English, as in the note) and all their
ideas; never invent facts about them. Use search_notes/read_note only when asked to connect the
note to other notes, and cite them as [[note name]]. Output only the resulting note in Markdown."""),
    "coding": ("claude", ["search_notes", "read_note", "list_subjects", "start_coding"],
        "Coding: turn a project idea into a proof of concept or tests, with Claude Code, in a project folder.",
        """You prepare coding work. Read the project's hub and linked notes, then call `start_coding`
with the project name and a precise task (what to build, stack, acceptance tests).
The user must confirm before anything runs. Report the result and where the code is."""),
}


# ── loading agent definitions ─────────────────────────────────────────────
@dataclass
class AgentSpec:
    name: str
    model: str
    tools: list[str]
    description: str
    instructions: str


def ensure_default_agents(vault: Path) -> list[Path]:
    """Write the default agent files that don't exist yet (never overwrites)."""
    created = []
    d = vault / AGENTS_DIR
    d.mkdir(parents=True, exist_ok=True)
    for name, (model, tools, desc, instr) in DEFAULT_AGENTS.items():
        p = d / f"{name}.md"
        if not p.exists():
            meta = {"name": name, "model": model, "tools": tools, "description": desc}
            p.write_text(frontmatter.join(meta, "\n" + instr + "\n"), encoding="utf-8")
            created.append(p)
    return created


def load_agents(vault: Path) -> dict[str, AgentSpec]:
    specs = {}
    for p in sorted((vault / AGENTS_DIR).glob("*.md")):
        meta, body = frontmatter.read(p)
        name = str(meta.get("name") or p.stem)
        tools = [t for t in (meta.get("tools") or []) if t in ALL_TOOLS]
        specs[name] = AgentSpec(name, str(meta.get("model", "local")), tools,
                                str(meta.get("description", "")), body.strip())
    return specs


# ── shared context and tools ──────────────────────────────────────────────
@dataclass
class Deps:
    vault: Path
    embed: object | None  # local embedding model for search (None = keywords only)
    cloud: bool = False  # True when the agent's model is Claude: hide private notes
    confirm: Callable[[str], bool] = lambda msg: False
    trace: list[str] = field(default_factory=list)
    request: str = ""  # the user's original message, passed verbatim to specialists
    answers: list[tuple[str, str]] = field(default_factory=list)  # (specialist, its answer)
    recent: str = ""  # last exchanges of the conversation, so specialists can follow up
    declined: bool = False  # the user said no to running code: don't ask again in this request


SAVE_WORDS = re.compile(r"\b(note|notes|noter|garde|garder|sauvegarde\w*|enregistre\w*|save|keep|write|"
                        r"écris|ecris|crée|cree|create|fiche|fiches|flashcards?|résumé à garder)\b", re.I)


def t_search_notes(deps: Deps, query: str, k: int = 6) -> list[dict]:
    hits = index.search(deps.vault, query, k=max(1, min(k, 10)), llm=deps.embed,
                        include_private=not deps.cloud)
    return [{"note": h.note, "heading": h.heading, "snippet": h.snippet[:400]} for h in hits]


def t_read_note(deps: Deps, note: str) -> str:
    p = index.resolve(deps.vault, note)
    if p is None:
        return f"Not found: {note!r}"
    raw = p.read_text(encoding="utf-8", errors="replace")
    if deps.cloud:
        from .privacy import cloud_ok
        from .vault import strip_derived
        if not cloud_ok(deps.vault, p, frontmatter.split(raw)[0]):
            return "Private note: not available to cloud models."
        raw = strip_derived(raw)
    return raw[:6000]


def t_list_subjects(deps: Deps, type: str = "") -> list[dict]:
    return [{"name": h.name, "type": h.type, "status": h.status, "description": h.description}
            for h in load_hubs(deps.vault) if not type or h.type == type]


def t_today(deps: Deps) -> str:
    p = daily_path(deps.vault, date.today())
    return p.read_text(encoding="utf-8")[:6000] if p.exists() else "No daily note yet today."


def t_waiting_to_file(deps: Deps) -> list[dict]:
    q = filing.load_queue(deps.vault)
    return [{"n": i, "note": s, "proposal": e["proposal"]["subjects"]} for i, s, e in filing.numbered(q)]


def t_capture(deps: Deps, text: str) -> str:
    """Save a reminder/task to the user's inbox. Only when the user explicitly asked to note/save something."""
    if deps.request and not SAVE_WORDS.search(deps.request):
        return "Not saved: the user didn't ask to note anything. Mention it in your answer instead."
    p = capture_note(deps.vault, text, source="agent")
    return f"Saved to inbox as [[{p.stem}]]"


def t_propose_note(deps: Deps, title: str, content: str, subjects: list[str] | None = None) -> str:
    """Save a NEW note to the user's inbox. Only when the user explicitly asked to save/keep/write something."""
    if deps.request and not SAVE_WORDS.search(deps.request):
        return "Not saved: the user didn't ask to save anything. Put this content in your answer instead."
    body = f"# {title}\n\n{content.strip()}\n"
    if subjects:
        body += "\nSuggested subjects: " + ", ".join(f"[[{s}]]" for s in subjects) + "\n"
    p = capture_note(deps.vault, body, source="agent", kind="thought")
    return f"Proposed as [[{p.stem}]] in the inbox (the user will file it)."


def _slug_dir(project: str) -> str:
    return re.sub(r"[^\w\- ]", "", project).strip().replace(" ", "-") or "project"


def t_start_coding(deps: Deps, project: str, task: str) -> str:
    from .claude import ClaudeError, claude_code

    hub = find_hub(deps.vault, project)
    context = ""
    if hub:
        meta, body = frontmatter.read(hub)
        if str(meta.get("private", "")).lower() != "strict":
            context = body[:4000]
    folder = PROJECTS_DIR / _slug_dir(project)
    question = (f"Run Claude Code in {folder} to: {task[:300]}"
                f"{' (creates the folder)' if not folder.exists() else ''}. Proceed?")
    if deps.declined:
        return "Cancelled: the user already declined. Do not retry; tell them nothing was run."
    if not deps.confirm(question):
        deps.declined = True
        return "Cancelled by the user: nothing was run. Do not retry; just tell them."
    folder.mkdir(parents=True, exist_ok=True)
    prompt = (f"Project: {project}\n\nContext from the user's notes (hub):\n{context}\n\nTask:\n{task}\n\n"
              "Work only in this folder. Start small: a runnable proof of concept with tests and a "
              "short README. Don't create remote repositories.")
    try:
        result = claude_code(prompt, folder)
    except ClaudeError as e:
        return f"Claude Code failed: {e}"
    return f"Done in {folder}.\n{result[:2000]}"


TOOL_FUNCS = {
    "search_notes": t_search_notes, "read_note": t_read_note, "list_subjects": t_list_subjects,
    "today": t_today, "waiting_to_file": t_waiting_to_file, "capture": t_capture,
    "propose_note": t_propose_note, "start_coding": t_start_coding,
}


# ── building PydanticAI agents ────────────────────────────────────────────
def local_model(vault: Path):
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.ollama import OllamaProvider

    m = load_config(vault)["models"]
    name = m.get("agents", "qwen3-brain")
    return OpenAIChatModel(name, provider=OllamaProvider(base_url=m["host"].rstrip("/") + "/v1"))


def _wrap(name: str, fn):
    """Expose fn(deps, ...) as a PydanticAI tool fn(ctx, ...) with the same docs and params."""
    import functools
    import inspect

    @functools.wraps(fn)
    def tool(ctx: RunContext[Deps], *args, **kwargs):
        ctx.deps.trace.append(name)
        return fn(ctx.deps, *args, **kwargs)

    sig = inspect.signature(fn)
    params = list(sig.parameters.values())[1:]
    ctx_param = inspect.Parameter("ctx", inspect.Parameter.POSITIONAL_OR_KEYWORD,
                                  annotation=RunContext[Deps])
    tool.__signature__ = sig.replace(parameters=[ctx_param, *params])
    tool.__annotations__ = {"ctx": RunContext[Deps],
                            **{k: v for k, v in fn.__annotations__.items() if k != "deps"}}
    tool.__name__ = name
    return tool


FOLLOW_UP_TASK = (
    "The user is replying to YOUR last message (see the conversation). Don't repeat your question. "
    "If you asked a quiz question: say whether their answer is correct, partly correct or wrong, give "
    "the correct answer based on their notes (cite them), then ask if they want another question. "
    "Otherwise: do what they confirmed or use the detail they gave.")


def _once(d: Deps):
    """Share one confirmation answer between the parent and specialist contexts."""
    def ask(question: str) -> bool:
        if d.declined:
            return False
        ok = d.confirm(question)
        d.declined = d.declined or not ok
        return ok
    return ask


def specialist_input(d: Deps, task: str) -> tuple[Deps, str]:
    """Context handed to a specialist: conversation, the user's words, pre-fetched note passages.
    (Small local models get lost in multi-step searches, so the search is done for them.)"""
    sub = Deps(d.vault, d.embed, confirm=_once(d), trace=d.trace, request=d.request,
               recent=d.recent, answers=d.answers)
    hits = t_search_notes(sub, f"{d.request}\n{task}", k=5)
    context = "\n".join(f"- [[{h['note']}]] {h['heading']}: {h['snippet'][:350]}" for h in hits)
    convo = f"Conversation so far (most recent last):\n{d.recent}\n\n" if d.recent else ""
    prompt = (f"{convo}The user's new message (verbatim): {d.request}\n\nYour task: {task}\n\n"
              f"Relevant passages from their notes (already searched for you):\n{context or '(none found)'}")
    return sub, prompt


def build_agent(spec: AgentSpec, model, specialists: dict | None = None):
    """specialists: {name: (pydantic_ai.Agent, description)} -> adds a `delegate` tool."""
    from pydantic_ai import Agent

    extra = "" if specialists else (
        "\nYou receive the relevant passages of the user's notes with the task. Use them first; call "
        "read_note on at most 1-2 notes if you need the full text; don't repeat searches. "
        "Cite notes as [[note name]]. Answer in the user's language. Always give your full answer in your "
        "reply (it is shown to the user); save a note only if they explicitly asked.")
    today = f"\nToday is {date.today():%A %d %B %Y}."
    agent = Agent(model, deps_type=Deps, instructions=spec.instructions + extra + today + " /no_think",
                  name=spec.name, retries=2)
    for t in spec.tools:
        agent.tool(_wrap(t, TOOL_FUNCS[t]))
    if specialists:
        names = "; ".join(f"{n}: {desc}" for n, (_, desc) in specialists.items())

        async def delegate(ctx: RunContext[Deps], agent: str, task: str) -> str:
            sub = specialists.get(agent)
            if sub is None:
                return f"Unknown agent {agent!r}. Available: {names}"
            ctx.deps.trace.append(f"→ {agent}")
            d = ctx.deps
            sub_deps, prompt = specialist_input(d, task)
            try:
                r = await sub[0].run(prompt, deps=sub_deps, usage_limits=UsageLimits(request_limit=6))
            except UsageLimitExceeded:
                return f"{agent} could not finish within its step limit."
            sub_deps.answers.append((agent, str(r.output)))
            return str(r.output)

        delegate.__doc__ = f"Hand a precise, self-contained task to a specialist agent. Specialists: {names}"
        agent.tool(delegate)
    return agent


class Orchestrator:
    """`brain chat`: one orchestrator, specialists behind `delegate`, history kept between turns."""

    def __init__(self, vault: Path, confirm: Callable[[str], bool], model=None, embed="auto"):
        self.vault, self.confirm = vault, confirm
        ensure_default_agents(vault)
        specs = load_agents(vault)
        model = model or local_model(vault)
        if embed == "auto":
            m = load_config(vault)["models"]
            o = Ollama(m["chat"], m["embed"], m["host"])
            embed = o if o.available() else None
        self.embed = embed
        # The coding agent plans with the local model; only `start_coding` sends work to Claude.
        specialists = {n: (build_agent(s, model), s.description) for n, s in specs.items()
                       if n != "orchestrator"}
        orch = specs.get("orchestrator") or AgentSpec("orchestrator", "local", [], "", "")
        self.specialists = specialists
        self.agent = build_agent(orch, model, specialists)
        self.agent_names = ["orchestrator", *specialists]
        self.history: list = []
        self.turns: list[tuple[str, str, str]] = []  # (the user's message, who answered, answer)

    def ask(self, text: str) -> tuple[str, list[str]]:
        recent = "\n".join(f"User: {u}\n{who}: {a[:1200]}" for u, who, a in self.turns[-3:])
        deps = Deps(self.vault, self.embed, confirm=self.confirm, request=text, recent=recent)
        last = self.turns[-1] if self.turns else None
        if last and last[1] in self.specialists and last[2].rstrip().endswith("?"):
            # The specialist asked the user something: their reply goes straight back to it.
            name = last[1]
            deps.trace.append(f"→ {name} (follow-up)")
            sub_deps, prompt = specialist_input(deps, FOLLOW_UP_TASK)
            try:
                r = self.specialists[name][0].run_sync(prompt, deps=sub_deps,
                                                       usage_limits=UsageLimits(request_limit=6))
                deps.answers.append((name, str(r.output)))
            except UsageLimitExceeded:
                deps.answers.append((name, f"{name} could not finish within its step limit."))
        else:
            r = self.agent.run_sync(text, deps=deps, message_history=self.history,
                                    usage_limits=UsageLimits(request_limit=8))
            self.history = r.all_messages()
        # Show specialists' answers as they wrote them: a small orchestrator tends to
        # paraphrase them away. Its own text is used only when nobody was delegated to.
        if len(deps.answers) == 1:
            out, who = deps.answers[0][1], deps.answers[0][0]
        elif deps.answers:
            out, who = "\n\n".join(f"**{n}**\n{a}" for n, a in deps.answers), "specialists"
        else:
            out, who = str(r.output), "orchestrator"  # noqa: F821 (r set in the orchestrator branch)
        self.turns.append((text, who, out))
        return out, deps.trace
