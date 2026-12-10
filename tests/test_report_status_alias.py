from personal_claude_assistant.delegation.report import STATUS_ALIASES, STATUSES


def test_aliases_map_to_known_statuses():
    assert set(STATUS_ALIASES.values()) <= set(STATUSES)
    assert STATUS_ALIASES["error"] == "failed" and STATUS_ALIASES["ok"] == "done"


def test_parse_report_maps_synonyms_and_unknown():
    from personal_claude_assistant.delegation.report import parse_report

    def st(s):
        return parse_report(f"text\nREPORT\nstatus: {s}\nheadline: h\n").status

    assert st("error") == "failed"
    assert st("needs_user") == "partial"
    assert st("ok") == "done"
    assert st("weird") == "partial"
    assert st("done|partial|failed") == "done"
