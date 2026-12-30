# Lidl Plus receipt sync

Imports your Lidl Plus digital receipts every night: the bought items go into kitchen stock, and each receipt
becomes a proposed household expense (category groceries, payee "Lidl") that you confirm on a card.

## Risks (read first)

- **Unofficial.** Lidl has no public API. Jarvis talks to the Lidl Plus app's own API with the app's OAuth
  client and sends the app's version header (`lidl.app_version`), i.e. it pretends to be the app.
- **It will break sometimes** (new app version, changed JSON, login changes). Jarvis then stops the sync for
  that night and posts one card to the admin: "Lidl sync stopped: <reason>. Until fixed, share the receipt
  screenshot as 'Lidl receipt'". The doctor shows "Lidl sync: last ok".
- **Likely against Lidl's terms of use.** Your account could be limited. Use it only if you accept that.
- Off by default (`lidl.enabled: false`).

## Privacy

Receipts stay on this machine in `<data_dir>/lidl.db` (0600). The import never calls the model. Only the
confirm card text (amount, date, store) reaches the chat. The refresh token sits in the OS keyring
(`uv sync --extra secrets`) or, without one, in a 0600 file `<data_dir>/lidl_token`; it is never logged.
Disconnecting (app, or `DELETE /api/v1/connections/lidl`) deletes the token and every stored receipt.

## Setup

1. `config.yaml`: `lidl: {enabled: true, country: DE, language: de}`; restart.
2. Log in once:
   - **In the app (main path):** Connections -> Lidl -> log in in the built-in browser. The app passes the
     login redirect back to Jarvis (`docs/app-api.md`, "Lidl Plus").
   - **Fallback on the server:** `uv run lidl-login`. A browser opens the Lidl login. Before logging in,
     open the developer tools (Network tab, "Preserve log"). After the login the browser tries to open
     `com.lidlplus.app://callback?code=...`, which it cannot. Copy that URL from the Network tab, paste it
     into the terminal within 10 minutes.
3. `/lidl sync` runs it now; otherwise it runs nightly at `lidl.time` (02:00).

## Day to day

- Expense cards (Save / Discard) wait until quiet hours are over. `lidl.auto_confirm_expenses: true` saves
  without asking. A receipt is never imported or booked twice.
- **Name matching is local** (no model by default). Receipt names are normalized (abbreviations, pack sizes,
  brands, origin) and matched in this order: your `/lidl map`, then existing kitchen products (exact, token set,
  similarity >= 0.85), then food and drinks become new stock items (kg for weighed goods). Non-food is ignored
  (`lidl.stock_nonfood: true` stocks it). Only names without a category go to the review list.
  `lidl.model_normalize: true` sends just those bare names to the model, one call per sync.
- `/lidl review`, then `/lidl map <receipt name> = <product>` (learned for next time) or
  `/lidl ignore <receipt name>`; `/lidl reprocess` runs the matching over the review list again. Deposit, bags and
  discounts are skipped (`lidl.skip_words`).
- **Review in the app:** `GET /api/v1/lidl/review` lists the unmatched receipt names (grouped, with similar stock
  products as suggestions); `POST /api/v1/lidl/review` with `{name, action: map|new|ignore, product?}` maps a name to an
  existing product, creates a new one, or ignores it. Every choice is remembered (receipt name -> product) so the
  same line is matched automatically next time. The Lidl card in Connections shows the open count and a Review button.
- `/lidl status`, `/lidl pending` (post unanswered expense cards again, e.g. after a restart). The `/lidl`
  commands also work on user instances.
- **Sync now:** the Lidl Plus card in the app has a button (`POST /api/v1/connections/lidl/sync`, 60 s cooldown).
- `lidl.first_days` (14): the first sync imports receipts of the last 14 days. `lidl.first_sync_days` (default 0): on a fresh connection older receipts get no expense card. A discarded
  receipt is not saved again from an old card.

## When it breaks

- "login rejected": log in again (step 2).
- "API answered HTTP 4xx (maybe lidl.app_version is outdated)": set `lidl.app_version` to the current Lidl Plus
  app version (Play Store) and restart; no code change needed.
- "... changed shape" / "without 'tickets'": the API changed; until the parser is updated, share the receipt
  screenshot as "Lidl receipt".

Client choice: the maintained Python clients need a browser at runtime (`lidl-plus`: Selenium/Chrome, last
release 2024; `lidlplus-api`: Playwright/Chromium) or read your browser's cookie store and only cover the UK
website (`ilidl`). Jarvis therefore uses a small httpx client (`lidl/client.py`) over the same endpoints; no
extra dependency.
