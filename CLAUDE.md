# CLAUDE.md: rules for AI coding agents working on this repo

This project is developed with Claude Code. These are the rules the agent must follow, and they
are also the system's design invariants (see [ARCHITECTURE.md](ARCHITECTURE.md) §6).

This repo is the **code**. The **vault** (the owner's notes) lives elsewhere (`$BRAIN_VAULT`,
default `~/SecondBrain`) and is private. Examples and tests use the synthetic [`demo-vault/`](demo-vault/).

## Hard rules
1. **Never delete or overwrite human writing.** Automation only creates files or edits inside
   `<!-- auto:start NAME -->…<!-- auto:end NAME -->` blocks. "Delete" = move to `Archive/`.
   Documented exceptions: filing moves a note Inbox/ → Notes/ and sets known frontmatter keys
   (`subjects`, `status`, `filed`, `summary`, `task`, `task_done`, `keep`, `category`; `private` only
   when the owner ticks it in the privacy review) without
   touching the body; empty Inbox notes go to `Archive/Inbox/` (restorable); an `@ai` command
   rewrites its note in place with the original folded below (`> [!quote]- Original`); an `@ai`
   command in Apple Notes appends its answer to that note (HTML backed up first). Each of these
   writes only if the file is unchanged since it was read. Every automated run is bracketed by
   git commits of the vault.
2. **No bank or work data**, ever. Sources matching the configured work terms are rejected.
3. **Privacy tiers:** background jobs send to Claude only the kinds allowed in `System/config.toml`,
   and never a note marked `private: strict`. Mail, messages and calendar stay local by default.
4. **Never commit vault content** to this repo: no real names or personal notes in code, prompts or tests.
5. **No new paid service** without the owner's explicit OK.
6. **Human in the loop:** filing follows `auto_file`; even in auto mode, new subjects and
   "useless" verdicts wait for the owner's tick.
7. **Secrets** live in `~/.config/second-brain/.env` (outside every repo, `chmod 600`), never in git.

## Working style
- Deterministic work in scripts; LLMs only for judgement and synthesis, always with JSON-schema outputs.
- Build incrementally: one piece, tested, shown, then the next. Explain trade-offs, don't decide silently.
- Every behaviour has a test that uses fakes (no real model or Claude call in tests).
- Notes are FR+EN: keep each note in its language; subjects carry FR+EN aliases.
- When testing on a real vault: print counts only, never note contents.

## Stack
macOS, Python 3.12 + `uv`, SQLite (FTS5), Ollama (Qwen3-8B, EmbeddingGemma), PydanticAI, MCP,
launchd, Obsidian + Obsidian Sync, `gh`, Claude Code headless (`claude -p`) on a subscription.
