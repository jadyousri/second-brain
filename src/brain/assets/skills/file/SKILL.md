---
name: file
description: Second Brain "/file" — put thoughts with the subject they belong to, now, using Claude instead of waiting for the evening pass. Use when the user types /file, or asks to file/sort/route their inbox or a thought in their second brain.
---

# /file: put this with the rest

1. **If the user gave text with the command**, capture it first (verbatim):
   ```bash
   brain capture --source claude <<'BRAIN_EOF'
   <the user's text>
   BRAIN_EOF
   ```
2. Ask Claude for proposals now and list everything waiting:
   ```bash
   brain file
   ```
   (`brain file --local` only lists, without calling Claude.)
3. Show the user the numbered list compactly: number, short title, proposed subject(s), and the one-line summary. Then ask which to accept and what to correct. Don't decide for them.
4. Apply their answer, one command per item:
   - accept as proposed: `brain accept 3`
   - correct: `brain accept 3 --to "Plantly" --to "Entrepreneurship"` (exact subject names from the list)
   - new subject: `brain accept 3 --new "Travel" --type area` (types: project, business, area, course, topic)
5. Confirm in one line what was filed where. Never edit vault files directly: the `brain` commands keep the history and safety rules.

Items the user doesn't mention stay waiting in today's daily note checklist.
