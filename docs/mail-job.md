# Job mail in the mail listener

Both parts are off by default and work on the listener's batch, before rules.md sorting. Mail that matches
neither is untouched.

**Job alerts** (`mail_listener.job_alerts`): a new mail from a configured sender suffix whose subject has one
of `subject_hints` (and none of the built-in account/security words) is written unparsed as
`<date>_<sender>_<hash>.eml` (mode 0600) into `drop_dir`. It is excluded from sorting and the agent batch.
`mark_read: true` also sets the Seen flag.

**Replies** (`mail_listener.replies`): the sender domains of the tracker CSV (company column plus
URL/careers/domain columns, read-only) and `company_aliases` identify application mail. Keyword rules (DE/EN)
classify it as interview invitation, rejection or confirmation; one card "Reply from <company>: looks like
<kind>" is posted with "Update tracker" (starts `agent` in `mode` with the kind, company, date, subject and
the first 500 characters) and "Ignore". Nothing goes to Claude unless Update is tapped. Mail it cannot
classify continues through normal sorting.
