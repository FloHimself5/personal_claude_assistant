# Workouts (gym log)

Log sets, reps and weights per exercise, see last time's numbers, PRs and progression. Each instance keeps
its own `data/workouts.db` (Alex's log stays on Alex's Jarvis, Sam's on Sam's); it is not a share point and is
backed up nightly with the other databases.

## Ways in

- **Chat / voice message:** "Bankdrücken 3×8 mit 60", "squat 5x5 @ 100 rpe 8", "pull-ups 3x10", "plank 3x60s",
  "bench +2.5" (last time's sets, 2.5 kg heavier), "squat +1 rep", "warm-up bench 5x40", "135 lb".
- **Fast path** (`fastpath.intents.workouts`): a plain phrase that is exactly one known exercise plus a clean
  set pattern is logged without a model call and answered with a card (◆ PR badge, durable **Undo**).
  Questions, unknown exercises, a second clause or an unplaceable number go to Claude unchanged. Logs record
  intent and outcome only, never weights.
- **Tools:** `workout_log`, `workout_start`, `workout_finish`, `workout_last` ("what did I bench last time?"),
  `workout_progress` (top set, est. 1RM, PRs over 4w/3m/1y/all), `workout_week`, `workout_templates`,
  `workout_exercise_add`, `workout_undo`. `/workout` shows the state; `/workout undo`, `/workout finish`.
- **App:** the Health page (More → Connections → Health) → Training: active workout with ghost values, steppers, a mic per exercise (same
  parser via `POST /workouts/{id}/log`), rest timer with notification, history and charts (API in
  `docs/app-api.md`, "Workouts").

A set logged by chat while no workout is open starts one; a workout idle for `stale_hours` closes at its last set.

## Numbers

- Weights are stored in kg; `unit` (kg|lb) only changes display and the stepper (2.5 kg / 5 lb).
- Volume = kg × reps of working sets (warm-ups and bodyweight reps left out).
- Estimated 1RM: Epley, `w × (1 + reps/30)`.
- PRs: heaviest weight, best e1RM, most reps at a weight (bodyweight: most reps; time; distance). Warm-ups never
  count, and the first session of a lift is the baseline, not a PR. No streaks, no scores.

## Exercise library

About 60 starter lifts with English and German names and aliases (`workouts/library.py`), seeded into each
instance's db; new library entries arrive with updates. Custom exercises (chat or app) are per instance and
join that instance's aliases for the fast path.

## Weekly line and sharing

- The weekly review gets "🏋 Training: 3 sessions · 52 sets · 9.8 t · PR: Squat 105 kg × 5" (`weekly_line`).
  The weekly health card counts finished workouts via `count_between(start, end)`.
- **Share workout summaries with partner** (app toggle, default off): after a finished workout the other
  members of the `messages` share point get "🏋 Alex: 3 workouts this week." Counts only: never exercises,
  weights or sets.

## Health Connect

With "Write workouts to Health Connect" switched on in Training (it asks for the write permission), a finished workout is written as one strength-training
`ExerciseSessionRecord` with a segment per exercise (rep counts). Health Connect has no weight field, so kg
stay in Jarvis. Sessions the app wrote itself are skipped when Health data is read back.

## Config

```yaml
workouts:
  enabled: true
  unit: kg            # default until the app sets one
  share_partner: false
  stale_hours: 4
  weekly_line: true
  rest_seconds: 120
```
