# Architecture

A design document for **Second Brain**, a local-first personal knowledge system with an AI layer.
It explains what the system does, how it is built, and why each important choice was made
(including the alternatives that were rejected).

**Contents.** 1 Goals and constraints · 2 System overview · 3 Data model · 4 The pipeline ·
5 AI architecture · 6 Safety and reliability · 7 Evaluation · 8 Decision log · 9 Limitations and next steps

---

## 1. Goals and constraints

**Problem.** Thoughts arrive everywhere (phone, laptop, Apple Notes, Claude Code) and in two
languages (French and English). They end up scattered, duplicated, never linked to the subject
they belong to, and impossible to query later.

**Goals**
- Capture in under 5 seconds from any device, with no decision required at capture time.
- Every thought lands on the right **subject** automatically, without duplicates.
- Ask questions of your own notes and get answers **with sources**.
- Give AI commands **from inside a note** (rewrite, develop, extract tasks, build a prototype).

**Constraints (non-negotiable)**

| # | Constraint | Consequence in the design |
|---|---|---|
| C1 | Plain Markdown is the source of truth and must survive without any app | All state is rebuildable from `.md` files; indexes and ledgers are caches |
| C2 | Nothing the human writes is ever deleted or overwritten by automation | Auto blocks, "delete = move to Archive", write-if-unchanged, git around every run |
| C3 | Private stays local | Local models by default; a privacy tier decides what may reach the cloud model |
| C4 | No new paid service | Ollama locally; Claude through the existing subscription (headless CLI), no API billing |
| C5 | Human in the loop, switchable to automatic | Confidence threshold + a tick-box form in the daily note |
| C6 | Runs on a 16 GB laptop that is often asleep | One 8B model at a time, catch-up on wake, heavy jobs optionally on AC power only |

---

## 2. System overview

Two repositories with different visibility:

| | What | Visibility |
|---|---|---|
| **This repo** | The machinery: Python package `brain`, Claude Code skills, tests, synthetic demo vault | Public |
| **The vault** | The notes: an Obsidian vault of Markdown files, versioned with a local git repo | Private (Obsidian Sync between Mac and phone) |

```mermaid
flowchart TB
  subgraph Devices
    PH[📱 Phone<br/>Obsidian · Apple Notes]
    MAC[💻 Mac<br/>Obsidian · Claude Code]
  end
  PH <-- Obsidian Sync / iCloud --> VAULT
  MAC --> VAULT
  VAULT[(Vault<br/>Markdown + git)]

  subgraph Engine["brain run (launchd, every 5 min)"]
    direction TB
    ING[Ingest<br/>Inbox · Apple Notes · ticks] --> RT[Route<br/>embeddings + local LLM judge]
    RT --> FILE[File or propose]
    FILE --> ORG[Organise<br/>tasks · empty · useless]
    ORG --> IDX[Index<br/>FTS5 + vectors]
    IDX --> HUB[Rebuild subject pages]
    HUB --> QA["Answer ? questions"]
    QA --> CMD["Run @ai commands"]
  end
  VAULT --> Engine --> VAULT

  subgraph Models
    OL[Ollama local<br/>Qwen3-8B · EmbeddingGemma]
    CL[Claude<br/>headless CLI, subscription]
  end
  RT --> OL
  QA --> OL
  CMD --> OL
  CMD -. plan only, allowed notes .-> CL
  FILE -. daily review, allowed notes .-> CL

  IDX --> MCP[MCP server] --> CC[Claude Code<br/>/capture /file /ask /build]
```

**Main components** (package `src/brain/`)

| Layer | Modules | Responsibility |
|---|---|---|
| Storage | `vault.py`, `frontmatter.py`, `gitops.py`, `names.py` | Markdown I/O, auto blocks, git transactions, readable file names |
| Ingest | `capture.py`, `applenotes.py`, `daily.py` | Inbox writes, Apple Notes connector (JXA), daily notes |
| Organisation | `hubs.py`, `subjects.py`, `route.py`, `filing.py`, `organise.py`, `batch.py`, `clean.py`, `hublog.py` | Subject tree, routing, filing form, auto-organising, cloud review, re-sorting, subject pages |
| Retrieval | `index.py`, `mcp_server.py` | Hybrid search, MCP tools for Claude Code |
| AI features | `agents.py`, `ask.py`, `notecmd.py`, `applecmd.py`, `build.py`, `repos.py` | Agents, questions in notes, `@ai` commands, code generation from a project |
| Ops | `run.py`, `launchd.py`, `config.py`, `cli.py`, `graph.py`, `obsidian.py` | Scheduled job, status page, configuration, CLI, visualisation |

---

## 3. Data model

Everything is a Markdown file with YAML frontmatter.

```
Inbox/       new notes, before they have a subject
Notes/       filed notes, named after their title
Subjects/    one page ("hub") per subject, in a tree: School/Current studies/…, Personal/Culture/…
Daily/       one note per day: the human writes at the top, automation fills blocks below
Archive/     where automation "deletes" to; restorable
System/      config.toml, Status.md, Commands.md, Agents/*.md (agent prompts as data)
.brain/      machine state: queue, ledgers, search index, logs (not synced, rebuildable)
```

**A note**
```yaml
---
created: 2026-12-18T10:45:12+01:00
source: phone            # phone | apple-notes | claude-code | agent | ai
kind: thought            # thought | task | voice | web | mail | …  (decides the privacy tier)
status: filed
subjects: ["[[Plantly]]"]
category: Pricing        # subdivision shown as a section on the subject page
private: strict          # optional: never sent to the cloud, hidden from cloud-facing tools
---
Free text, in French or English.
```

**A subject (hub)** has `type` (course, business, project, area, topic), `aliases` (FR+EN),
`keywords`, `description`, and optionally `parent` + `group` to place it in the tree, or
`group_only: true` for containers (School, Personal) that list children but never receive notes.
The page has a human "About" section and an auto block that the engine rebuilds from the notes.

**Auto blocks** are the contract between human and machine:
```markdown
Anything here is yours and is never touched.

<!-- auto:start tofile -->
…rebuilt by the engine on every run…
<!-- auto:end tofile -->
```

**Ledgers** (`.brain/*.json`) make every step idempotent: the filing queue, answered questions,
executed `@ai` commands, archived notes, Apple Notes ids and content hashes.

---

## 4. The pipeline

One scheduled job, `brain run`, executed by launchd every 5 minutes (and on wake). Each run is a
**transaction**: snapshot commit of the human's edits → all automated changes → one `auto:` commit.

Order of a run, and why it is in that order:

1. **Read inputs first.** `?` questions and `@ai` commands are read before the run writes anything,
   because the run's own writes change file modification times (used to detect "still typing").
2. **Catch up.** Create missing daily notes for days that had captures while the laptop slept.
3. **Ingest.** Copy new or edited Apple Notes; apply the human's ticks (filing form, task done,
   restore an archived note, link a GitHub repo).
4. **Route** each new Inbox note (§5.2) and **auto-file** those above the threshold.
5. **Organise.** Archive empty notes, classify tasks and "useless" notes (proposed, never applied).
6. **Render** the daily note's blocks: Tasks, To file (grouped by subject), Archived, Captured.
7. **Index** changed notes, then **rebuild subject pages** from the notes' `subjects:`.
8. **Answer** `?` questions and **execute** `@ai` commands (§5.4, §5.5).
9. **Report** to `System/Status.md`, readable from the phone.

The filing form in the daily note looks like this; ticking on the phone is the approval:
```markdown
## 📥 To file (2)
### [[Plantly]]
- [ ] [[idee-meteo|Idée : bot météo + arrosage…]] · Features
- [ ] [[scratch-pitch|Pitch Plantly en 3 phrases]] · Business model → [[Entrepreneurship]]
```
A line can be corrected by appending `→ [[Other subject]]` before ticking; every accept or
correction is logged to `.brain/feedback.jsonl`, the dataset for calibrating the router (§9).

---

## 5. AI architecture

### 5.1 Model placement: what runs where

| Task | Model | Why there |
|---|---|---|
| Embeddings (routing shortlist, semantic search) | EmbeddingGemma-300M, local | Multilingual, small (0.6 GB), runs on every note |
| Routing judge, classification, agents, writing | Qwen3-8B, local (Ollama) | Private by default, free, good enough with constrained outputs |
| Daily review of proposals, `brain clean`, planning `@ai` commands | Claude Sonnet, headless CLI | Better judgement where it matters most, batched to save quota |
| Code (`@ai poc`, `/build`) | Claude Code | Only a strong coding agent is useful here |

The rule: **local does the volume, the cloud model does the judgement, and only on allowed data.**

### 5.2 Routing: retrieve, then judge

```mermaid
flowchart LR
  N[New note] --> E[Embed]
  E --> S[Shortlist top-5 subjects<br/>cosine vs subject profiles<br/>+ literal alias hits]
  S --> J[Local LLM judge<br/>JSON schema with enum of names]
  J --> M{New subject proposed?}
  M -- "cosine ≥ 0.42 to an existing one" --> X[Merge into existing]
  M -- no --> C{confidence ≥ threshold<br/>and existing subjects only?}
  X --> C
  C -- yes --> F[File]
  C -- no --> Q[To file form]
```

- **Retrieval first** keeps the prompt small and the judge's choice bounded.
- **Constrained decoding**: the judge's output schema uses an `enum` of real subject names, so
  it cannot invent one. It must first answer "does this fit an existing subject?", then pick at
  most two, reason first and confidence last.
- **Merge guard**: a "new subject" that is semantically close to an existing one is merged
  (threshold calibrated on real proposals: true duplicates scored 0.47 to 0.55, truly new ones ≤ 0.33).
- **Calibration problem found in practice**: the 8B model's self-reported confidence was nearly
  constant (0.90 to 0.95). Mitigation: new subjects always need a human tick, and a Claude review pass
  re-checks the local proposals once a day.

### 5.3 Agents (PydanticAI)

```mermaid
flowchart LR
  U[User message] --> O[Orchestrator]
  O -->|delegate| SEC[Secretary<br/>planning, tasks]
  O -->|delegate| CO[Course coach<br/>explain, quiz, flashcards]
  O -->|delegate| BU[Business partner<br/>ideas, strategy]
  O -->|delegate, asks first| CD[Coding<br/>Claude Code]
  SEC & CO & BU --> T[(Tools: search_notes, read_note,<br/>list_subjects, capture, propose_note)]
```

- Agents are **defined as data**: `System/Agents/*.md` in the vault (role, model, tools, prompt),
  so they can be edited in Obsidian without touching code. The code only ships defaults.
- **Lessons from live testing**, each now enforced in code:
  - Small models loop when they must search by themselves, so relevant passages are **prefetched**
    and passed with the task. Step limits apply: 6 for a specialist, 8 for the orchestrator.
  - The orchestrator paraphrased its specialists badly, so specialist answers are **returned verbatim**.
  - Agents saved notes nobody asked for, so the save tools **refuse** unless the request contains
    an explicit save intent (regex guard, not a prompt instruction).
  - Follow-ups ("yes", a quiz answer) went to the wrong agent, so they are **sticky routed**
    back to the specialist that asked the question.
  - The quiz agent gave away its own answers, so a QUIZ RULE asks one question and then stops.
  - Running code needs an explicit yes, and a "no" is remembered for the rest of the request.

### 5.4 Questions in notes (`? …`)

A line starting with `?` in the daily note is answered by the agents into the note's Answers
block at the next run. Questions are skipped while the note was modified less than 2 minutes ago
(the user may still be typing), and each question is answered once (ledger).

### 5.5 Commands in notes (`@ai …`): cloud plans, local writes

```mermaid
sequenceDiagram
  participant N as Note (phone)
  participant R as brain run
  participant C as Claude (planner)
  participant L as Local writer (Qwen3-8B)
  N->>R: "@ai improve" (quiet for 2 min)
  R->>C: command + note (only if the note's kind is allowed)
  C-->>R: {agent: "writer", instructions: "…precise, structured…"}
  R->>L: instructions + note
  L-->>R: new Markdown
  R->>N: rewrite in place if unchanged since read,<br/>original kept folded below
```

- The **orchestrator-worker split** uses each model where it is strongest. The cloud model writes
  precise instructions (a short call that uses little quota), and the local model does the long
  generation (free, private).
- Private notes never reach Claude: a local fallback planner picks the specialist and uses fixed
  instruction templates.
- `@ai tasks` extracts tasks into separate task notes. `@ai poc` starts Claude Code in a detached
  process that builds a small prototype in a new local folder, and the note is updated when it finishes.
- **Apple Notes**: the same commands work in the dedicated Apple Notes folder. The answer is
  **appended** to the Apple note between marker lines, so a phone user never has to leave Apple
  Notes. This is append-only, only if the note is unchanged since it was read, and the note's HTML
  is backed up first. Notes with attachments get a separate reply note instead, because rewriting
  their body could drop the attachments.

### 5.6 Search and Claude Code integration

- **Hybrid retrieval**: SQLite FTS5 (accent-insensitive keyword search) plus EmbeddingGemma
  vectors, merged with **Reciprocal Rank Fusion**. Vectors are compared in Python; a vector
  extension (sqlite-vec) is deferred until the corpus reaches ~10k passages.
- An **MCP server** (`brain mcp`) exposes `search_notes`, `read_note`, `list_subjects` and
  `waiting_to_file` to Claude Code. `private: strict` notes are never returned.
- **Claude Code skills** ship in `src/brain/assets/skills/`: `/capture`, `/file`, `/ask`, `/build`.
  `/build` turns a project subject into code: it writes a spec from the notes, waits for approval,
  works on a new branch of the project's existing repo (found from the subject's `repos:` or a
  local clone), and opens a pull request only after the user says yes.

### 5.7 Cost control

The subscription CLI is called with tools, skills, MCP and settings disabled, using a JSON schema
and batches of 25 items. That brings the fixed overhead of a call from ~100k tokens (default
agent context) down to **~1k tokens**. The daily review runs once, at the first run after 18:00,
retries hourly on failure, and falls back to local proposals if the quota is exhausted.

---

## 6. Safety and reliability

| Risk | Mechanism |
|---|---|
| Automation destroys the user's writing | Auto blocks only; "delete" = move to `Archive/`; in-place rewrites only where the user wrote `@ai`, with the original folded below |
| Writing over an edit made a second ago (phone sync) | 2-minute quiet window before acting; **write-if-unchanged**: re-read and compare just before writing, otherwise skip and retry next run |
| A bad run corrupts the vault | `gitops.transaction`: snapshot commit before, one `auto:` commit after; any change can be reverted in one step |
| The same work is done twice | Ledgers keyed by content hash or command line; every step is idempotent |
| Two runs at once | Non-blocking `flock` on a lock file: a second run exits immediately |
| Laptop asleep for days | Catch-up of missed daily notes on the next run; launchd fires missed intervals on wake |
| Private data leaves the machine | Privacy tier by `kind` in config; `private: strict` filtered in the index, MCP, agents (when cloud), `/build` context, `brain clean` |
| Sensitive notes nobody marked private | A **local** model (rules first for passwords, IBANs, card numbers) reads each note once and lists sensitive ones in `System/Privacy review.md`; a tick sets `private: strict`. Until the owner decides, a flagged note is treated as private by the single `cloud_ok` check every cloud call goes through (matched by name and by content hash, so renaming doesn't lift it) |
| A private note named on another page | Generated lists (subject pages, daily Captured/Tasks/To file/Answers) are never indexed and are stripped from what MCP `read_note` returns; private notes are left off subject pages and the MCP queue. Tested end to end (`test_private_note_never_leaks_through_generated_pages`) |
| Work or bank data imported | Work-term and secret filters (password, IBAN, card numbers…) on the Apple Notes import; work terms live in the private config, not in code |
| Secrets in git | Keys in `~/.config/second-brain/.env` (outside every repo, `chmod 600`); `.env*` gitignored |
| Silent failure | `System/Status.md` (one line per step, readable on the phone); rotating logs |
| Slowness or routing drift going unnoticed | Every run records its phase timings (`.brain/metrics.jsonl`); Status shows the slowest phase and the 7-day median / p95. Routing accuracy is measured on notes the owner reviewed, plus auto-filed notes the owner later re-filed |

**Testing.** About 100 pytest tests, all with fakes: a fake LLM that answers by keyword, a fake
Claude, a fake Apple Notes (JXA) layer, temporary vaults. No test calls a real model, so the
suite runs offline in ~12 s. Behaviours that touch the outside world (Apple Notes append, the
interactive graph's JavaScript) were also checked once against the real system on throwaway data.

---

## 7. Evaluation

| What | Result |
|---|---|
| Embedding shortlist, 30 FR/EN thoughts vs 30 subjects | top-1 87%, **top-5 100%** (so the judge always sees the right answer) |
| Router (shortlist + judge), 30 synthetic thoughts | **29/30** correct |
| Router on deliberately messy notes (typos, mixed languages) | 8/9 |
| New-subject merge threshold | duplicates 0.47 to 0.55 vs new ≤ 0.33, threshold set at 0.42 |
| Claude call overhead | ~100k → ~1k tokens per call |
| Live metrics | `System/Status.md`: run duration (median, p95, slowest phase) and routing accuracy over 30 days, refreshed every run |
| Real use (first weeks) | ~100 notes sorted into a 3-level subject tree; Inbox at zero after `brain clean` |

---

## 8. Decision log

| # | Decision | Chosen | Alternatives rejected, and why |
|---|---|---|---|
| D1 | Organisation | Folders by *kind* of note; subjects via frontmatter links | Folder per subject: a thought can belong to two subjects, and a folder gives it only one home |
| D2 | Subject representation | A hub note with aliases, keywords, description + an auto-rebuilt list | Tags only: nothing rich enough to route against |
| D3 | Routing | Embedding shortlist → LLM judge with enum output → threshold | Pure embeddings: poor at "this is new". Pure LLM over all subjects: slow and invents names |
| D4 | Approval UX | Tick-boxes in the daily note | A separate app or web UI: more to build, worse on the phone than the notes app |
| D5 | Models | Hybrid: local by default, Claude for judgement on allowed kinds | All-cloud breaks the privacy constraint; all-local has weaker judgement for the review |
| D6 | Cloud access | Headless Claude CLI on the existing subscription | Paid API: violates "no new paid service" |
| D7 | Scheduling | launchd user agent every 5 min + catch-up | cron: doesn't run missed jobs after sleep; a daemon: more moving parts |
| D8 | Search | FTS5 + vectors with RRF in one SQLite file | A vector DB service: overkill for ~10k passages and one more thing to run |
| D9 | Agents | PydanticAI, typed tools, agents defined as Markdown | LangChain: heavier abstraction; hard-coded prompts: not editable by the user |
| D10 | `@ai` commands | Claude plans, local model writes | Cloud writes everything: quota and privacy; local plans: vaguer instructions, worse output |
| D11 | Editing user text | In place, original folded below | Writing the result to a new note: clutters the vault and the user must find it |
| D12 | Subject tree | `parent` + `group` fields; containers never routable | A flat list of 21 subjects became unreadable; deep folders alone lose multi-parent links |
| D13 | File names | Named after the title, date in `created:` | Timestamps: unreadable in the graph, tabs and search |
| D14 | Repos | Public code + synthetic demo; private vault, not on GitHub | One repo: impossible to show the code without exposing notes |

---

## 9. Limitations and next steps

- **Only runs while the Mac is awake.** A small always-on box would remove this, at the cost of
  moving models off the laptop.
- **Confidence calibration and learning from corrections.** Combine the embedding margin and
  agreement with the Claude review into a calibrated score, and feed the logged corrections
  (`feedback.jsonl`) back to the router as few-shot examples.
- **Near-duplicates.** `brain clean` finds exact duplicates; semantic near-duplicate merging is next.
- **Weekly review** (`/review`): what was captured, what is stuck, ideas not touched in a month.
- **More inputs**: voice memos (local Whisper), a mail label, calendar (read-only), all through
  the same privacy tiers.
