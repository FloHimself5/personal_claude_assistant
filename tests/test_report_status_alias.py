from personal_claude_assistant.delegation.report import STATUS_ALIASES, STATUSES


def test_aliases_map_to_known_statuses_and_parse_report_uses_them():
    from personal_claude_assistant.delegation.report import parse_report

    assert set(STATUS_ALIASES.values()) <= set(STATUSES)

    def st(s):
        return parse_report(f"text\nREPORT\nstatus: {s}\nheadline: h\n").status

    assert st("error") == "failed"
    assert st("needs_user") == "partial"
    assert st("ok") == "done"
    assert st("weird") == "partial"
    assert st("done|partial|failed") == "done"
