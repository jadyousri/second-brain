---
name: ask
description: Second Brain "/ask" — answer "what do I know about…?" only from the user's own notes, with sources; also "develop this idea" (connect it to existing notes and suggest next steps). Use when the user types /ask or asks what their notes/second brain say about something.
---

# /ask: what do I know about…?

Use the `second-brain` MCP tools. Answer **only from the notes**, never from general knowledge presented as if it were in them.

1. Search with `search_notes`. Try 2–3 phrasings, in French **and** English (notes are mixed), plus key names. Use `list_subjects` when the question is about a project, course or area as a whole.
2. Open the most relevant notes with `read_note` (hub notes list their linked thoughts: follow them).
3. Answer concisely, in the user's language. Cite every claim with the note it came from as `[[note name]]`.
4. Say clearly what the notes **don't** cover. If nothing relevant is found, say so: don't fill the gap with outside knowledge unless the user asks, and then label it as such.

**"Develop this idea" mode** (the user gives an idea rather than a question):
- find related notes and subjects, show how the idea connects to them (with `[[citations]]`),
- point out tensions or duplicates with what already exists,
- suggest 2–4 concrete next steps,
- offer to save the developed idea with `/capture` (don't save without asking).

Never write to the vault from this skill.
