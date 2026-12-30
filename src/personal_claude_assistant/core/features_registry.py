"""Registry of features: built-ins (explicit list), `register()`, and third-party entry points.

Third parties publish a `Feature` subclass (or instance) under the entry-point group
`personal_claude_assistant.features`; their config lives under `plugins.<name>` in config.yaml.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from importlib import import_module
from importlib.metadata import entry_points
from typing import Any

from .feature import Feature

log = logging.getLogger("assistant")

ENTRY_POINT_GROUP = "personal_claude_assistant.features"

BUILTIN: list[str] = [
    "parking.feature:ParkingFeature",
    "learning.feature:LearningFeature",
    "tts.feature:TtsFeature",
    "kiosk.feature:KioskWakeFeature",  # kiosk.wake_word: local "Hey Jarvis" listener (Linux, extra wake)
    "kiosk.feature:KioskRoomsFeature",  # room pictures in the lights panel (data folder kiosk_rooms/)
    "device_actions.feature:DeviceActionsFeature",
    "capture.feature:CaptureFeature",
    "routines_care.feature:CareFeature",
    "checkups.feature:CheckupsFeature",  # doctor checkups / long-interval reminders (A25)
    "spotify.feature:SpotifyFeature",
    "jokes.feature:JokesFeature",
    "us.feature:UsFeature",
    "expenses.feature:ExpensesFeature",
    "nightshift.feature:NightShiftFeature",
    "security.feature:SecurityFeature",
    "feedback.feature:FeedbackFeature",
    "backup.feature:BackupFeature",
    "power.feature:PowerFeature",  # running on battery, "I was offline from X to Y" (admin)
    "notifications.feature:NotificationsFeature",
    "connections.feature:ConnectionsFeature",
    "lidl.feature:LidlFeature",  # after connections: registers itself as a connection
    "regression.feature:RegressionFeature",
    "admin_console.feature:AdminConsoleFeature",
    "party.feature:PartyFeature",  # "party party": plugs blink, Hue lamps join (before journal intercepts)
    "smarthome.feature:ColourGlideFeature",  # light mode "Colour glide" (before journal intercepts)
    "fastpath.feature:FastPathFeature",
    "memo.feature:MemoFeature",
    "learned.feature:LearnedFeature",
    "birthdays.feature:BirthdaysFeature",  # after connections: asks the phone for birthdays
    "findphone.feature:FindPhoneFeature",  # after connections: rings the phone (command channel)
    "health_weekly.feature:HealthWeeklyFeature",
    "kitchen.drafts_feature:RecipeDraftsFeature",  # recipe draft confirm card + inbox (kitchen on)
    "notes.feature:NotesFeature",
    "paperwork.feature:PaperworkFeature",  # letters: scan, confirm, file, deadline reminders (library on)
    "lists.feature:ListsFeature",
    "workouts.feature:WorkoutsFeature",
    "mealplan.feature:MealPlanFeature",  # weekly dinner plan (kitchen on)
    "mail_triage.feature:MailTriageFeature",  # Post tab: local mail sorting, redacted summaries/drafts
    "smarthome.feature:SmarthomeAutoFeature",  # lights follow you: on after dark at home, off when all left
    "smarthome.feature:SmarthomeGroupsFeature",  # light group aliases from chat (admin, Undo)
    "plugs.feature:PlugsFeature",  # Shelly smart plugs: plug_status / plug_set, /plug, GET/POST /plugs
    "mail_auto.feature:MailAutoFeature",  # mail automations: parcels, appointments, invoices, rules, drafts
    "travel_auto.feature:TravelAutoFeature",  # travel blocks, commute check, trip prep, gift prep
    "usersettings.feature:UserSettingsFeature",  # settings from chat (allow-list, Undo, deep links)
    "app_api.inbox_feature:InboxFeature",  # chat: /inbox + inbox tool (snooze, dismiss)
    "contracts.feature:ContractsFeature",  # subscriptions, contracts, notice deadlines
    "claude_login.feature:ClaudeLoginFeature",  # Claude login status + login from the app (admin)
    "interests.feature:InterestsFeature",  # interests: sources, local score, the brief's "For you"
    "devbridge.feature:DevbridgeFeature",  # dev inbox Jarvis <-> dev session (admin only)
    "todos.feature:TodosUpkeepFeature",  # archives done todos after 7 days, expires stale automation todos
    "findphone.kiosk_feature:KioskRingFeature",  # the household's display makes a phone ring (share ring)
    "todos.wall_feature:WallTodosFeature",  # everybody's due to-dos on the household's display (share wall)
    "ideas.feature:IdeasFeature",  # ideas inbox: <workspace>/ideas.md per instance
    "update_canary.feature:UpdateCanaryFeature",  # weekly dependency update test, Apply/Skip card (admin)
    "autonomy.feature:AutonomyFeature",  # autonomy policy, "Jarvis did" feed + undo, usage gate (A32)
    "overview.feature:OverviewFeature",  # /status all, overview_get, automation_set_level
    "library.vault_feature:VaultFeature",  # E2E encrypted vault: ciphertext + names only (docs/vault.md)
    "household.feature:HouseholdFeature",  # live refresh of shared lists and plans, "who sees what"
    "library.files_feature:FilesFeature",  # unified Files library API + files_* tools (docs/app-api.md)
]
"""Built-in features as "package.module:Class" (importable relative to personal_claude_assistant)."""

_REGISTERED: list[Feature] = []


class FeatureOrderError(ValueError):
    """Dependency cycle between features."""


def register(feature: Feature | type[Feature]) -> Feature:
    """Add a feature programmatically (tests, embedding)."""
    inst = feature() if isinstance(feature, type) else feature
    _REGISTERED.append(inst)
    return inst


def _instance(obj: Any) -> Feature:
    inst = obj() if isinstance(obj, type) else obj
    if not isinstance(inst, Feature) or not inst.name:
        raise TypeError("not a Feature with a name")
    return inst


def _load_builtin() -> list[Feature]:
    out: list[Feature] = []
    for spec in BUILTIN:
        module, _, attr = spec.partition(":")
        out.append(_instance(getattr(import_module(f"personal_claude_assistant.{module}"), attr)))
    return out  # built-ins are trusted: an import error is a bug and stays fatal


def _load_entry_points() -> list[Feature]:
    out: list[Feature] = []
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        try:
            out.append(_instance(ep.load()))
        except Exception:
            log.exception("plugin %r could not be loaded: skipped", ep.name)
    return out


def sort_features(features: Iterable[Feature]) -> list[Feature]:
    """Stable order honoring `after` (unknown names ignored); duplicates by name keep the first."""
    by_name: dict[str, Feature] = {}
    for f in features:
        if f.name in by_name:
            log.warning("feature %r registered twice: keeping the first", f.name)
            continue
        by_name[f.name] = f
    done: list[Feature] = []
    state: dict[str, int] = {}  # 1 = visiting, 2 = done

    def visit(f: Feature, path: tuple[str, ...]) -> None:
        if state.get(f.name) == 2:
            return
        if state.get(f.name) == 1:
            raise FeatureOrderError("feature dependency cycle: " + " -> ".join((*path, f.name)))
        state[f.name] = 1
        for dep in f.after:
            if dep in by_name:
                visit(by_name[dep], (*path, f.name))
        state[f.name] = 2
        done.append(f)

    for f in by_name.values():
        visit(f, ())
    return done


def load_features() -> list[Feature]:
    """All known features in build order: built-ins, then `register()`ed, then entry points."""
    return sort_features([*_load_builtin(), *_REGISTERED, *_load_entry_points()])


def feature_config(settings: Any, feature: Feature) -> Any:
    """The feature's config: its settings section, or `plugins.<name>` (validated by `config_model`)."""
    if feature.config_section:
        return getattr(settings, feature.config_section, None)
    raw = (getattr(settings, "plugins", None) or {}).get(feature.name, {})
    return feature.config_model.model_validate(raw) if feature.config_model is not None else dict(raw)


def share_points(features: Iterable[Feature] | None = None) -> list[str]:
    return [f.share_point for f in (features if features is not None else load_features()) if f.share_point]
