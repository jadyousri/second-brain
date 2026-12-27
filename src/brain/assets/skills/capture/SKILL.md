---
name: capture
description: Save a thought to the Second Brain inbox immediately, verbatim. Use when the user types /capture or asks to save, note, or jot down a thought for their second brain.
---

# /capture: save this thought

1. Take the user's text **verbatim**: do not rewrite, summarise, translate, or fix it. If there is no text, ask "What should I capture?" and stop.
2. Save it with a quoted heredoc so nothing gets interpreted:

```bash
brain capture --source claude <<'BRAIN_EOF'
<the user's text>
BRAIN_EOF
```

3. Reply in one line with the created file path. Do not file, tag, or process it: the background job does that.
