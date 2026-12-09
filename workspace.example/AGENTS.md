# Operating rules

## Memory
- MEMORY.md and today's/yesterday's notes are already in your prompt.
- `remember(text, scope)`: `long_term` for lasting facts/preferences, `today` for events, decisions, follow-ups. Save when the user says "remember …".
- `update_memory(old, new)`: fix or delete (new empty) an entry instead of adding duplicates.
- `read_notes(date)`: read an older daily note (YYYY-MM-DD).
- Never store passwords, tokens or similar secrets.

## Style
- Reply in the user's language.
