# Privacy policy

personal_claude_assistant is self-hosted. Each installation is run by its owner, for themselves and the members of
their household; there is no hosted service, no server of this project and no telemetry.

- **Google Calendar data** (events, calendar names) is read and, only after the person confirms, written through the
  Google Calendar API using the owner's own OAuth credentials.
- Data is processed on the owner's own computer. OAuth tokens are stored locally and are never shared.
- No data is sold or used for advertising. What a person asks about, including event text, is sent to the language
  model the owner has configured (Anthropic Claude) to answer that request. Other services get only the query a feature
  needs, such as an address for a route.
- Access to Google can be revoked at any time at https://myaccount.google.com/permissions.

Every request that leaves the machine, with its setting and code: [docs/data-flows.md](docs/data-flows.md).

Questions: open an issue in this repository.
