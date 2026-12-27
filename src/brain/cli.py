"""`brain` command-line interface."""

from __future__ import annotations

import argparse
import sys

from . import launchd
from .capture import capture
from .run import load_state, tick
from .setup import init_vault
from .vault import vault_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="brain", description="Second Brain CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="create the vault (safe to re-run)")
    c = sub.add_parser("capture", help="save a thought to Inbox/ (text arg or stdin)")
    c.add_argument("text", nargs="*")
    c.add_argument("--source", default="mac")
    c.add_argument("--kind", default="thought")
    sub.add_parser("run", help="run the periodic job now (catches up)")
    f = sub.add_parser("file", help="ask Claude now for the waiting items, then list them")
    f.add_argument("--local", action="store_true", help="just list, don't call Claude")
    ac = sub.add_parser("accept", help="accept item N (or a note name), optionally correcting it")
    ac.add_argument("item")
    ac.add_argument("--to", action="append", help="subject (repeatable) instead of the proposal")
    ac.add_argument("--new", help="create this new subject and file there")
    ac.add_argument("--type", default="topic", help="type of --new subject")
    s = sub.add_parser("search", help="hybrid search over your notes")
    s.add_argument("query", nargs="+")
    s.add_argument("-k", type=int, default=8)
    sub.add_parser("mcp", help="run the MCP server (stdio) for Claude Code")
    sub.add_parser("reindex", help="rebuild the search index from scratch")
    ch = sub.add_parser("chat", help="talk to your agents (orchestrator → specialists)")
    ch.add_argument("message", nargs="*", help="one-shot question; omit for a conversation")
    sub.add_parser("reroute", help="apply ticks, then recompute all waiting proposals")
    sub.add_parser("status", help="show scheduler and last-run status")
    a = sub.add_parser("applenotes", help="Apple Notes: setup | triage")
    a.add_argument("action", choices=["setup", "triage"])
    a.add_argument("--force", action="store_true", help="redo triage even if a review exists")
    sub.add_parser("repos", help="propose links between your GitHub repos and project subjects")
    sub.add_parser("style", help="Obsidian look: graph colours per group + CSS theme")
    sub.add_parser("graph", help="open an interactive map of your subjects and notes (local file)")
    sub.add_parser("clean", help="re-sort every note into the subject tree with Claude; archive useless ones")
    sub.add_parser("_poc", help=argparse.SUPPRESS).add_argument("key")  # internal: @ai poc worker
    b = sub.add_parser("build", help="/build helpers: where | context | prepare | link")
    bs = b.add_subparsers(dest="action", required=True)
    bs.add_parser("where", help="which repo/folder a project's code is in (JSON)").add_argument("project")
    bs.add_parser("context", help="the project's subject page + linked notes (privacy-filtered)").add_argument("project")
    bp = bs.add_parser("prepare", help="clone/update the repo and create a new branch")
    bp.add_argument("--repo", help="owner/name of an existing repo")
    bp.add_argument("--local", help="local clone to use")
    bp.add_argument("--new", help="new project folder name (no GitHub repo yet)")
    bp.add_argument("--task", default="build", help="short task description (branch name)")
    bl = bs.add_parser("link", help="record the build on the project's subject page")
    bl.add_argument("project")
    bl.add_argument("--title", required=True)
    bl.add_argument("--repo")
    bl.add_argument("--pr")
    bl.add_argument("--folder")
    sub.add_parser("install", help="install schedule (launchd) and Claude Code skills")
    sub.add_parser("pause", help="stop automatic runs")
    sub.add_parser("resume", help="restart automatic runs")

    args = ap.parse_args(argv)
    from .config import load_env
    load_env()  # API keys, if any, from ~/.config/second-brain/.env
    vault = vault_path()

    if args.cmd == "init":
        created = init_vault(vault)
        print(f"Vault: {vault}")
        print("Created: " + (", ".join(created) if created else "nothing (already set up)"))
    elif args.cmd == "capture":
        text = " ".join(args.text) if args.text else sys.stdin.read()
        path = capture(vault, text, source=args.source, kind=args.kind)
        print(path)
    elif args.cmd == "run":
        return 0 if tick(vault) else 1
    elif args.cmd == "file":
        if not args.local:
            tick(vault, claude_now=True)
        return print_proposals(vault)
    elif args.cmd == "accept":
        return accept_cmd(vault, args)
    elif args.cmd == "search":
        from . import index
        from .config import load_config
        from .llm import Ollama
        m = load_config(vault)["models"]
        llm = Ollama(m["chat"], m["embed"], m["host"])
        hits = index.search(vault, " ".join(args.query), k=args.k,
                            llm=llm if llm.available() else None, include_private=True)
        for h in hits:
            print(f"[[{h.note}]]  ({h.path})  {h.score}\n    {h.snippet[:160].replace(chr(10), ' ')}")
        if not hits:
            print("No results.")
    elif args.cmd == "mcp":
        from .mcp_server import main as mcp_main
        mcp_main()
    elif args.cmd == "reindex":
        from . import index
        from .config import load_config
        from .llm import Ollama
        index.db_path(vault).unlink(missing_ok=True)
        m = load_config(vault)["models"]
        llm = Ollama(m["chat"], m["embed"], m["host"])
        print(index.update(vault, llm if llm.available() else None))
    elif args.cmd == "chat":
        return chat_cmd(vault, args)
    elif args.cmd == "reroute":
        return 0 if tick(vault, reroute=True) else 1
    elif args.cmd == "status":
        state = load_state(vault)
        print(f"Vault:      {vault}")
        print(f"Scheduler:  {'active' if launchd.is_loaded() else 'paused / not installed'}")
        print(f"Last ok:    {state.get('last_success', 'never')}")
        errs = state.get("recent_errors", [])
        print(f"Errors:     {errs[-1] if errs else 'none'}")
    elif args.cmd == "applenotes":
        return applenotes_cmd(vault, args)
    elif args.cmd == "repos":
        return repos_cmd(vault)
    elif args.cmd == "style":
        from .obsidian import write as write_style
        for p in write_style(vault):
            print("wrote", p.relative_to(vault))
    elif args.cmd == "graph":
        import subprocess as _sp
        from .graph import write
        path = write(vault)
        _sp.run(["open", str(path)], check=False)
        print(f"Opened {path}")
    elif args.cmd == "clean":
        from .clean import run_clean
        changes, path = run_clean(vault)
        count = lambda *kinds: sum(c.action in kinds for c in changes)
        moved = sum(c.action == "keep" and c.before != c.after for c in changes)
        print(f"{count('archive', 'duplicate')} archived, {moved} moved, "
              f"{count('keep') - moved} given a subdivision, {count('skipped')} left as is.")
        print(f"Report: {path.relative_to(vault)}")
    elif args.cmd == "_poc":
        from .notecmd import poc_worker
        poc_worker(vault, args.key)
    elif args.cmd == "build":
        return build_cmd(vault, args)
    elif args.cmd == "install":
        print("Schedule:", launchd.install_schedule(vault))
        for p in launchd.install_skills():
            print("Skill:   ", p)
    elif args.cmd == "pause":
        launchd.unload()
        print("Paused. `brain resume` to restart.")
    elif args.cmd == "resume":
        launchd.load()
        print("Resumed.")
    return 0


def build_cmd(vault, args) -> int:
    import json as _json

    from . import build

    if args.action == "where":
        print(_json.dumps(build.resolve(vault, args.project), indent=2, ensure_ascii=False))
    elif args.action == "context":
        print(build.context(vault, args.project))
    elif args.action == "prepare":
        if not (args.repo or args.new):
            print("give --repo owner/name or --new NAME")
            return 2
        print(_json.dumps(build.prepare(args.repo, args.task, args.local, args.new), indent=2))
    elif args.action == "link":
        build.link(vault, args.project, args.repo, args.title, args.pr, args.folder)
        print("Linked on the subject page.")
    return 0


def repos_cmd(vault) -> int:
    from . import repos as rp
    from .config import load_config
    from .hubs import load_hubs
    from .llm import Ollama

    applied = rp.harvest(vault)  # keep ticks made since the last run
    m = load_config(vault)["models"]
    llm = Ollama(m["chat"], m["embed"], m["host"])
    llm = llm if llm.available() else None
    repos = rp.list_repos()
    done = rp.linked(vault)
    todo = [r for r in repos if r.full_name not in done]
    props = rp.propose(todo, load_hubs(vault, include_archived=True), llm, m["embed"], vault)
    path = rp.write_review(vault, rp.render(repos, props, done))
    guessed = sum(1 for h, _ in props.values() if h != "?")
    print(f"{len(repos)} repos: {len(done)} already linked, {guessed} with a proposed subject, "
          f"{len(todo) - guessed} to fill in. {len(applied)} tick(s) applied.")
    print(f"Review and tick in Obsidian: {path.relative_to(vault)}")
    return 0


def chat_cmd(vault, args) -> int:
    from .agents import Orchestrator

    def confirm(question: str) -> bool:
        try:
            return input(f"\n⚠️  {question} [y/N] ").strip().lower() in ("y", "yes", "o", "oui")
        except EOFError:  # no one to answer: that's a no
            return False

    o = Orchestrator(vault, confirm=confirm)
    one_shot = " ".join(args.message).strip()
    if not one_shot:
        print("Second Brain chat. Agents:", ", ".join(o.agent_names))
        print("Answers take 1-3 minutes (local model). Type 'quit' or Ctrl-D to leave.")
    while True:
        text = one_shot or _read("\nyou › ")
        if text is None or text.lower() in ("quit", "exit", "q"):
            return 0
        if not text:
            continue  # empty Enter no longer closes the chat
        try:
            answer, trace = _with_spinner(o.ask, text)
        except Exception as e:  # keep the session alive
            print(f"(error: {e})")
            if one_shot:
                return 1
            continue
        if trace:
            print(f"  [{' · '.join(trace)}]")
        print(f"\nbrain › {answer}")
        if one_shot:
            return 0


def _with_spinner(fn, *args):
    """Show 'thinking… 42s' while the local model works (answers take 1-3 min)."""
    import sys
    import threading
    import time

    done = threading.Event()
    start = time.monotonic()

    def spin():
        while not done.wait(1):
            sys.stderr.write(f"\r  thinking… {int(time.monotonic() - start)}s (local model, 1-3 min) ")
            sys.stderr.flush()
        sys.stderr.write("\r" + " " * 60 + "\r")

    th = threading.Thread(target=spin, daemon=True)
    th.start()
    try:
        return fn(*args)
    finally:
        done.set()
        th.join()


def _read(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        return None


def print_proposals(vault) -> int:
    from . import filing
    from .run import load_state

    items = filing.numbered(filing.load_queue(vault))
    print(f"Claude daily pass: {load_state(vault).get('claude_batch', 'n/a')}")
    if not items:
        print("Nothing to file.")
        return 0
    for i, stem, e in items:
        p = e["proposal"]
        targets = list(p["subjects"]) + ([f"NEW {p['new_subject']['name']} ({p['new_subject']['type']})"]
                                         if p.get("new_subject") else [])
        via = "Claude" if e.get("by") == "claude" else "local"
        print(f"{i:>3}. {stem}\n     → {', '.join(targets) or '?'}  [{p['confidence']:.0%}, {via}]"
              f"  {e.get('summary') or p.get('reason', '')}")
    return 0


def accept_cmd(vault, args) -> int:
    from datetime import date

    from . import filing

    items = filing.numbered(filing.load_queue(vault))
    stem = next((s for i, s, _ in items if args.item in (str(i), s)), None)
    if not stem:
        print(f"No waiting item {args.item!r}. Run `brain file --local` to list them.")
        return 1
    subjects = args.to if (args.to or args.new) else None
    new = (args.new, args.type) if args.new else None
    if not filing.mark_accepted(vault, date.today(), stem, subjects, new):
        print("Couldn't find its line in today's daily note; run `brain run` first.")
        return 1
    ok = tick(vault, llm=None)
    print(("Filed: " if ok else "Failed: ") + stem)
    return 0 if ok else 1


def applenotes_cmd(vault, args) -> int:
    """Prints counts only: note titles/contents stay out of terminal logs."""
    import re

    from . import applenotes as an
    from .config import load_config
    from .llm import Ollama

    cfg = load_config(vault)
    folder = cfg["apple_notes"]["folder"]
    if args.action == "setup":
        print(f"Apple Notes folder '{folder}':", an.ensure_folder(folder))
        p = vault / "System" / "config.toml"
        text = p.read_text(encoding="utf-8")
        if "[apple_notes]" in text:
            new = re.sub(r"(\[apple_notes\][^\[]*?)enabled = false", r"\1enabled = true", text, count=1)
        else:
            new = text + f'\n[apple_notes]\nenabled = true\nfolder = "{folder}"\nimport_per_day = 20\ncheck_every_minutes = 30\n'
        p.write_text(new, encoding="utf-8")
        print("Enabled in System/config.toml")
        return 0
    review = vault / an.REVIEW_NOTE
    if review.exists() and not args.force:
        print(f"{review} already exists (use --force to redo; your ticks would be lost).")
        return 1
    m = cfg["models"]
    llm = Ollama(m["chat"], m["embed"], m["host"])
    if not llm.available():
        print("Ollama/models not available.")
        return 1
    notes = [n for n in an.read_notes("") if n.folder != folder]
    print(f"Triage of {len(notes)} notes with the local model (nothing leaves this Mac)...")
    terms = cfg["privacy"].get("work_terms", [])
    print(f"Excluding notes that mention any of {len(terms)} employer term(s) from System/config.toml.")
    results = an.triage(notes, llm, progress=lambda i, n: print(f"  {i}/{n}", end="\r", flush=True),
                        work_terms=terms)
    review.write_text(an.render_review(results), encoding="utf-8")
    counts = {}
    for r in results.values():
        counts[r["decision"]] = counts.get(r["decision"], 0) + 1
    print(f"\nDone: {counts}. Review: {review}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
