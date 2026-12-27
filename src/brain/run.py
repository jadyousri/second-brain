"""The periodic job (`brain run`): safe to call any time, catches up on missed days."""

from __future__ import annotations

import fcntl
import subprocess
import json
import logging
import logging.handlers
import traceback
from datetime import date, datetime
from pathlib import Path

from . import ask, filing, gitops, hublog, notecmd, organise
from .config import load_config
from .llm import Ollama
from .daily import clear_placeholders, days_with_captures, ensure_daily, refresh_captured, tidy_empty_dailies
from .vault import auto_block, update_auto_block, write_new

log = logging.getLogger("brain")


def setup_logging(vault: Path) -> None:
    logs = vault / ".brain" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    if not log.handlers:
        h = logging.handlers.RotatingFileHandler(
            logs / "brain.log", maxBytes=1_000_000, backupCount=3
        )
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(h)
        log.setLevel(logging.INFO)


def _state_path(vault: Path) -> Path:
    return vault / ".brain" / "state.json"


def load_state(vault: Path) -> dict:
    p = _state_path(vault)
    return json.loads(p.read_text()) if p.exists() else {}


def save_state(vault: Path, state: dict) -> None:
    _state_path(vault).write_text(json.dumps(state, indent=2))


def write_status(vault: Path, now: datetime, ok: bool, detail: str, state: dict) -> None:
    inbox = len(list((vault / "Inbox").glob("*.md")))
    lines = [
        f"- **Last run:** {now:%Y-%m-%d %H:%M}",
        f"- **Result:** {'✅ ok' if ok else '❌ error'}{' — ' + detail if detail else ''}",
        f"- **Inbox:** {inbox} item(s) · **To file:** {state.get('to_file', 0)} proposal(s) waiting",
        f"- **Router:** {state.get('router', 'not run yet')}",
        f"- **Apple Notes:** {state.get('apple_notes', 'off')}",
        f"- **Search index:** {state.get('index', 'not built yet')}",
        f"- **Organising:** {state.get('organise', 'not run yet')}",
        f"- **Note commands (`@ai`):** {state.get('notecmd', 'none yet')}",
        f"- **Apple Notes commands (`@ai`):** {state.get('applecmd', 'none yet')}",
        f"- **Questions (`?` lines):** {state.get('ask', 'none yet')}",
        f"- **Privacy review:** {state.get('privacy', 'not run yet')}",
        f"- **Performance:** {state.get('performance', 'no data yet')}",
        f"- **Routing accuracy:** {state.get('accuracy', 'no data yet')}",
        f"- **GitHub (notes):** {state.get('backup', 'not set up')}",
        f"- **Claude daily pass:** {state.get('claude_batch', 'not run yet')}",
        f"- **Last success:** {state.get('last_success', 'never')}",
    ]
    errors = state.get("recent_errors", [])
    if errors:
        lines.append("- **Recent errors:**")
        lines += [f"  - {e}" for e in errors[-5:]]
    p = vault / "System" / "Status.md"
    if not p.exists():
        write_new(p, "# System status\n\n" + auto_block("status", "") + "\n")
    update_auto_block(p, "status", "\n".join(lines))


def on_ac_power() -> bool:
    try:
        out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True).stdout
    except OSError:
        return True
    return "AC Power" in out


def _router(vault: Path, cfg: dict, llm, on_ac: bool | None):
    """Return (llm or None, human-readable reason)."""
    if cfg["schedule"].get("heavy_jobs_on_ac_only") and not (on_ac_power() if on_ac is None else on_ac):
        return None, "paused: on battery (heavy_jobs_on_ac_only)"
    if llm == "auto":
        m = cfg["models"]
        llm = Ollama(m["chat"], m["embed"], m["host"])
        if not llm.available():
            return None, "skipped: Ollama or models not available"
    if llm is None:
        return None, "disabled"
    return llm, "ok"


def _recent_blocks(vault: Path, today) -> list[str]:
    """Automatic blocks of recent daily notes where the user may have ticked tasks or restores."""
    from datetime import timedelta

    from .daily import daily_path
    from .vault import get_auto_block

    out = []
    for i in range(filing.HARVEST_DAYS):
        p = daily_path(vault, today - timedelta(days=i))
        if p.exists():
            text = p.read_text(encoding="utf-8")
            out += [b for b in (get_auto_block(text, n) for n in ("tasks", "archived", "tofile")) if b]
    return out


def ask_step(vault: Path, router, asks: list, now: datetime) -> str:
    """Answer `?` lines from daily notes with the local agents (no confirmations possible)."""
    if router is None:
        return f"waiting for the local model ({len(asks)} question(s)) · {now:%H:%M}"
    from .agents import Orchestrator

    o = Orchestrator(vault, confirm=lambda q: False)
    n = ask.answer(vault, asks, o.ask)
    return f"{n} answered, {max(0, len(asks) - n)} waiting · {now:%H:%M}"


def apple_notes_step(vault: Path, cfg: dict, state: dict, now: datetime, seen: list | None = None) -> str:
    """Sync the dedicated Apple Notes folder and import a batch of reviewed old notes."""
    from . import applenotes as an

    ac = cfg["apple_notes"]
    if not ac.get("enabled"):
        return "off"
    running = an.notes_running()
    last = state.get("apple_last_check")
    if not running and last:
        elapsed = (now - datetime.fromisoformat(last)).total_seconds() / 60
        if elapsed < float(ac.get("check_every_minutes", 30)):
            return state.get("apple_notes", "ok")
    try:
        if not running:  # give Notes a moment to receive edits made on the phone (iCloud)
            subprocess.run(["open", "-gja", "Notes"], capture_output=True)
            import time as _t
            _t.sleep(float(ac.get("icloud_wait_seconds", 15)))
        ledger = an.load_ledger(vault)
        folder_notes = an.read_notes(ac["folder"])
        if seen is not None:
            seen.extend(folder_notes)
        new, upd = an.sync_folder(vault, folder_notes, ledger)
        msg = f"ok · folder: {new} new, {upd} updated"
        if an.ticked_keys(vault):
            today = now.date().isoformat()
            counter = state.get("apple_import", {})
            used = counter.get("count", 0) if counter.get("date") == today else 0
            by_key = {n.key: n for n in an.read_notes("")}
            left = int(ac.get("import_per_day", 20)) - used
            done = an.import_batch(vault, by_key, ledger, left, now.date()) if left > 0 else 0
            state["apple_import"] = {"date": today, "count": used + done}
            msg += f" · import: {done} today, {an.pending_import(vault, ledger, by_key)} waiting"
        an.save_ledger(vault, ledger)
        state["apple_last_check"] = now.isoformat(timespec="seconds")
    except an.NotesAccessError as e:
        msg = f"error: {e}"
        log.error("apple notes: %s", e)
    finally:
        if not running and an.notes_running():  # we launched Notes: close it again
            subprocess.run(["osascript", "-e", 'tell application "Notes" to quit'], capture_output=True)
    return msg


def index_step(vault: Path, cfg: dict, llm) -> str:
    """Keep the search index current. Embeddings need the local model; keywords don't."""
    from . import index

    try:
        s = index.update(vault, llm)
    except Exception as e:  # the index is derived data: never fail the run for it
        log.exception("index update failed")
        return f"error: {e}"
    note = "" if llm is not None else " (keywords only until the local model is available)"
    return f"ok · {s['indexed']} updated, {s['removed']} removed, {s['embedded']} embedded{note}"


def claude_step(vault: Path, cfg: dict, state: dict, queue: dict, now: datetime,
                force: bool, call) -> str:
    from . import batch

    if not (force or batch.due(state, cfg, now)):
        return state.get("claude_batch", "waiting")
    try:
        kwargs = {"call": call} if call else {}
        sent, changed = batch.run_batch(vault, queue, cfg, **kwargs)
        state["claude_batch_date"] = now.date().isoformat()
        state.pop("claude_batch_failed_at", None)
        return f"ok · {sent} item(s) reviewed, {changed} proposal(s) changed · {now:%Y-%m-%d %H:%M}"
    except batch.ClaudeError as e:
        state["claude_batch_failed_at"] = now.isoformat(timespec="seconds")
        log.error("claude batch failed: %s", e)
        return f"failed ({e}) · local proposals kept · retry in 1h"


def tick(vault: Path, now: datetime | None = None, llm="auto", on_ac: bool | None = None,
         reroute: bool = False, claude_now: bool = False, claude_call=None) -> bool:
    """One run. `llm`: "auto" (local Ollama), None (no routing), or any LLM object (tests)."""
    now = now or datetime.now().astimezone()
    setup_logging(vault)
    lock_file = (vault / ".brain" / "lock").open("w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.info("another run in progress; skipping")
        return True

    state = load_state(vault)
    today = now.date()
    try:
        with gitops.transaction(vault, f"run {now:%Y-%m-%d %H:%M}"):
            from . import metrics, privacy
            timer = metrics.Timer()
            asks = ask.pending(vault, today, ask.load(vault))  # before this run writes anything
            cmds = notecmd.scan(vault)  # `@ai` commands in notes, read at the same moment
            last = state.get("last_success")
            start = date.fromisoformat(last[:10]) if last else today
            # Catch-up: past days we missed that had captures, then today.
            days = days_with_captures(vault, start, today) + [today]
            for day in days:
                ensure_daily(vault, day)
                clear_placeholders(vault, day)
            # Filing: apply ticked lines, then route what is new.
            cfg = load_config(vault)
            apple_seen: list = []
            state["apple_notes"] = apple_notes_step(vault, cfg, state, now, apple_seen)
            timer.mark("Apple Notes")
            from . import repos
            for repo, hub in repos.harvest(vault):
                log.info("linked repo %s to %s", repo, hub)
            queue = filing.load_queue(vault)
            filed = filing.harvest(vault, today, queue)
            done, restored = organise.harvest(vault, _recent_blocks(vault, today), today)
            archived = organise.archive_empty(vault, queue, today)
            made_private, kept_public = privacy.harvest(vault)
            timer.mark("ticks")
            if reroute:  # ticks were applied above; recompute everything still waiting
                queue.clear()
            router, why = _router(vault, cfg, llm, on_ac)
            if router is not None:
                n, auto = filing.propose(vault, router, cfg, queue, today)
                filed += auto
                why = f"ok ({n} new proposal(s), {len(auto)} auto-filed)" if n else "ok"
            timer.mark("routing")
            # Sensitive notes are flagged by the LOCAL model before any cloud call of this run.
            flagged = privacy.scan(vault, router) if router is not None else 0
            privacy.render(vault)
            waiting = sum(e.get("status") == "proposed" for e in privacy.load(vault).values())
            state["privacy"] = (f"{waiting} note(s) to review in System/Privacy review.md"
                                f"{f' ({flagged} new)' if flagged else ''}"
                                f"{f' · {made_private} made private, {kept_public} kept public' if made_private or kept_public else ''}")
            timer.mark("privacy scan")
            state["claude_batch"] = claude_step(vault, cfg, state, queue, now, claude_now, claude_call)
            timer.mark("Claude review")
            if router is not None:
                organise.classify(vault, queue, router)
            auto = organise.auto_file(vault, queue, cfg, today)
            state["organise"] = (f"{len(auto)} auto-filed, {archived} empty archived, {done} task(s) done, "
                                 f"{restored} restored · {now:%H:%M}")
            filing.save_queue(vault, queue)
            state["router"] = f"{why} · {now:%H:%M}"
            state["to_file"] = len(queue)
            for day in days:
                if not refresh_captured(vault, day):
                    log.warning("captured block missing in %s; left untouched", day)
            timer.mark("organising")
            filing.render(vault, today, queue, {"tasks": organise.render_tasks(vault),
                                                "archived": organise.render_archived(vault, today)})
            timer.mark("daily note")
            state["index"] = index_step(vault, cfg, router)
            timer.mark("index")
            state["hubs"] = f"{hublog.refresh(vault)} page(s) updated"
            timer.mark("subject pages")
            if asks:
                state["ask"] = ask_step(vault, router, asks, now)
            timer.mark("questions")
            if router is not None:
                status = notecmd.step(vault, cmds, router, now)
                if status:
                    state["notecmd"] = status
                if apple_seen:
                    from . import applecmd
                    from .applenotes import notes_running
                    was_running = notes_running()
                    astatus = applecmd.step(vault, apple_seen, router, now)
                    if astatus:
                        state["applecmd"] = astatus
                    if not was_running and notes_running():
                        subprocess.run(["osascript", "-e", 'tell application "Notes" to quit'], capture_output=True)
            timer.mark("@ai commands")
            ask.render(vault, today)
            for day in tidy_empty_dailies(vault, today):
                log.info("tidied empty daily note %s", day)
            state["last_success"] = now.isoformat(timespec="seconds")
            timer.mark("tidy")
            metrics.record(vault, now, timer)
            state["performance"] = metrics.performance(vault, now, timer)
            state["accuracy"] = metrics.routing(vault, now)
            write_status(vault, now, True, "", state)
        # Off-site backup at most hourly (after the commit, outside the transaction).
        last_push = state.get("backup_at", "")
        if not last_push or (now - datetime.fromisoformat(last_push)).total_seconds() >= 3600:
            result = gitops.push_backup(vault)
            if result == "no remote":
                state["backup"] = "off: notes stay on this Mac (local git) and in Obsidian Sync"
            else:
                state["backup"] = f"{result} · {now:%H:%M}"
                if result == "ok":
                    state["backup_at"] = now.isoformat(timespec="seconds")
                else:
                    log.warning("backup push %s", result)
                write_status(vault, now, True, "", state)  # Status.md is gitignored: no new commit
        save_state(vault, state)
        log.info("run ok")
        return True
    except Exception as e:  # report, never crash silently
        log.error("run failed: %s\n%s", e, traceback.format_exc())
        state.setdefault("recent_errors", []).append(f"{now:%Y-%m-%d %H:%M} {e}")
        state["recent_errors"] = state["recent_errors"][-20:]
        save_state(vault, state)
        try:
            write_status(vault, now, False, str(e), state)
            gitops.commit_all(vault, "auto: status after failed run")
        except Exception:
            log.exception("could not write status")
        return False
    finally:
        lock_file.close()
