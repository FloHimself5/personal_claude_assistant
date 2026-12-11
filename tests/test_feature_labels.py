from personal_claude_assistant.core.feature_labels import (
    FEATURE_GROUPS,
    GROUP_DE,
    GROUP_ORDER,
    feature_group,
    group_label,
)
from personal_claude_assistant.core.features_registry import load_features


def test_every_registered_feature_has_one_space():
    for f in load_features():
        assert feature_group(f.name) not in ("Other", "Plugins"), f.name


def test_no_feature_in_two_spaces():
    seen: dict[str, str] = {}
    for group, names in FEATURE_GROUPS:
        for n in names:
            assert n not in seen, f"{n} in {seen[n]} and {group}"
            seen[n] = group


def test_six_spaces_plus_system_with_german_labels():
    assert [g for g, _ in FEATURE_GROUPS] == [
        "Household", "Papers", "Us & people", "Me", "On the go", "Jarvis", "System",
    ]  # fmt: skip
    for g in GROUP_ORDER:
        assert g in GROUP_DE
    assert group_label("Household", "de") == "Haushalt"
    assert group_label("Me", "en") == "Me"
