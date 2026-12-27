# Commands you can write in notes

Write one of these on its own line, in any note (phone or Mac). It runs at the next update
(every 15 min while the Mac is awake). Your original text is kept, folded, at the bottom.

| Write | What happens |
|---|---|
| `@ai improve` | Cleans up a scratch: fixes, clarifies, structures. Keeps your ideas and language. |
| `@ai format` | Puts it in form only (title, headings, bullets). Keeps your words. |
| `@ai develop` | Develops the idea: links to your other notes, risks, next steps. |
| `@ai tasks` | Pulls the to-dos out into ✅ Tasks in the daily note. |
| `@ai poc` | Claude Code builds a small proof of concept in a new local folder. |
| `@ai <anything>` | Free request, e.g. `@ai fais-en un post LinkedIn`, `@ai translate to English`. |
| `? question` | (daily note) Asks your second brain; the answer appears under 💬 Answers. |

**In Apple Notes** (notes in the "Second Brain" folder, e.g. on your phone): write the same
`@ai …` line. The answer is added at the end of that Apple note, between "── 🤖 AI" and
"── fin AI ──"; your text is never changed (a backup is kept on the Mac). Notes with photos or
attachments get the answer as a new note "🤖 <title>" instead. `@ai poc` works only in Obsidian.

Add details after the command: `@ai improve plus court`, `@ai develop côté marketing`.
Claude plans the work and local models write it; notes marked `private: strict` never go to Claude.
To undo: copy the text back from the folded original (or restore from git).
