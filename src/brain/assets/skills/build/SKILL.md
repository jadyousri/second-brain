---
name: build
description: Second Brain "/build" — turn a project from the user's second brain into code: a SPEC from their notes, then a proof of concept or new feature, in the project's EXISTING repo when there is one (new branch + pull request), or a new private repo. Use when the user types /build or asks to start coding / prototype / build a project from their second brain.
---

# /build <project> [what to build]

Turn a project subject into working code. **Never recreate an existing repo, never push to `main`, never create or publish a repo without asking.**

## 1. Find the project and its code
- `brain build where "<project>"` → JSON with the subject (`hub`), `linked_repos` (+ local clone if any), or `candidates` / `existing_folder` when nothing is linked yet.
- If the project name doesn't match a subject, run `brain search "<project>"` and ask which one.
- Several linked repos → ask which one this build is for. A repo with several local clones (`local` lists more than one folder) → ask which folder, then pass `--local`. No linked repo but a candidate → ask "Is it `<repo>`?". Nothing → it's a new project (step 4b).

## 2. Read the context and write the SPEC (the user approves it)
- `brain build context "<project>"` gives the subject page and its linked notes (private notes are already removed). If a repo exists, also read its README and structure once it is prepared (step 3).
- Draft a short `SPEC.md` (≤ 1 page): goal, users, what this build delivers (scope: small, a POC or one feature), what it does NOT do, stack (follow the existing repo's stack), acceptance tests, open questions. Cite the notes it comes from as `[[note]]`.
- Show the SPEC and **wait for the user's OK or changes** before writing any code. If they gave no task, propose 2–3 options from the notes and let them pick.

## 3. Prepare the workspace
- Existing repo: `brain build prepare --repo <owner/name> [--local <folder>] --task "<short task>"` → clones or updates it, then creates a new branch `brain/<date>-<task>`. If it refuses (uncommitted changes, unknown folder), tell the user and stop.
- New project: `brain build prepare --new "<Folder Name>" --task "<task>"` → a local folder with git, no GitHub repo.

## 4. Build
- Work only inside the prepared folder. Put the approved SPEC in `SPEC.md` (existing repo: `docs/SPEC-<task>.md`).
- Small, runnable steps with tests; run them. Follow the repo's conventions. Don't add paid services or secrets. Never read or copy vault notes into the repo beyond what the SPEC needs.
- Commit on the branch with clear messages.

### 4a. Existing repo → pull request
- Ask the user: "Push branch `<branch>` and open a pull request on `<repo>`?" Only after yes: `git push -u origin <branch>`, then `gh pr create --fill --base <base>` (body: what was built, how to test, link to the SPEC). The user merges it themselves.

### 4b. New project → repo only if asked
- Ask: "Create a GitHub repo for it? Private (default) or public?" Only after yes: `gh repo create <name> --private --source . --push` (or `--public` if they said so). Before any **public** repo: scan for personal data (names, emails, employer, `[[note]]` links, vault content) and show what you found.

## 5. Link back to the second brain
- `brain build link "<project>" --title "<what was built>" [--repo owner/name] [--pr <url>] [--folder <path>]` → the subject page shows the build and the repo.
- Finish with: what was built, how to run it, the PR/repo link, and what's next.
