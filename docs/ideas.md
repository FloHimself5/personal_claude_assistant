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
