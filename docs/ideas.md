# Ideas inbox

Tell Jarvis an idea for Jarvis or the app ("idea: smart plugs for the lamps", "I'd like Jarvis to ...") and it is saved to
`<instance workspace>/ideas.md`, one file per instance (admin and partner each have their own):

    - 2026-12-11 14:03 — smart plugs for the lamps (tags: app; from: chat)

- Chat: `idea: ...` / `Idee: ...` (fast path, no model turn), `/idea <text>`, `/ideas [words]`, tools `idea_add`, `ideas_list`.
- Writes go only to that one file (exclusive lock on the file, created with a header if missing). PLAN.md and other plan files
  are never touched; the developer session reads `ideas.md` later.
- Switches: `ideas.enabled`, `fastpath.intents.ideas`.
- Admin console Overview shows the count and latest three lines per instance, read-only: these are ideas you send to the admin.
- API: `/api/v1/ideas` (see `docs/app-api.md`). The Android app has no Ideas tab yet.

## Shared file, authors and annoyances

- Every new note records who wrote it: `- 2026-12-11 14:03 — text (tags: app; from: chat; by: Alex)`. `by` is the instance's
  display name (`instance.person`, else the capitalised instance name). Old lines without `by` still parse (author unknown, ids
  unchanged). `ideas_list` and `/ideas` show `[Alex]` after the date. The API adds `by` to each idea (additive).
- With `shared: ideas: [admin, partner]` in `instances.yaml` both write to one file, so the admin sees the partner's notes
  in the same list (`/ideas Sam` filters by author). Without sharing nothing changes except that `by` is stamped as well.
- Annoyances: `annoying:` / `annoys me:` / `nervt:` / `ärgert mich:` / `stört mich:` (case-insensitive, at the start of the
  message, fast path) save a note with the tag `annoyance`; the model does the same when the user says something annoys
  them, is confusing, broken or slow. `/ideas annoyance` lists only those (a tag or any word filters).
- Weekly review (admin instance only, `ideas.weekly_line: true`): `New notes this week: Sam 3 (1 annoyance), you 2` counts
  notes of the last 7 days written by other people; nothing when there are none.
