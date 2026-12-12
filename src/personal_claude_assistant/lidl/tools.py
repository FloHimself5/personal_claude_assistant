"""MCP server "lidl": sync the Lidl Plus receipts on request ("sync my Lidl receipts") and show the status.
Counts only: no receipt contents, no tokens. Same lock and 60 s cooldown as the app's "Sync now"."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

NAMES = ["mcp__lidl__lidl"]
PROMPT = (
    "Lidl receipts: when the user asks to sync or refresh their Lidl receipts, call lidl(action='sync'); "
    "lidl(action='status') shows the last sync and the counts. Report the counts only."
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_lidl_server(feature: Any) -> tuple[McpSdkServerConfig, list[str]]:
    from .parse import LidlError
    from .token import load_token

    def status() -> str:
        sync = feature.sync
        ok, detail = sync.health(load_token(feature.data_dir) is not None)
        review = len(sync.store.review_groups())
        head = f"Lidl sync: {'ok' if ok else 'not ok'} ({detail})"
        return f"{head}; {sync.store.count()} receipts, {review} to review."

    async def do_sync() -> str:
        wait = feature.cooldown_left()
        if wait > 0:
            return f"Just synced; try again in {int(wait) + 1} s."
        if feature.sync_lock.locked():
            return "A Lidl sync is already running."
        feature.synced_at = feature.clock()
        try:
            async with feature.sync_lock:
                await feature.sync.run_once()
        except LidlError as e:
            return f"Error: {e}"
        if err := feature.sync.store.meta("last_error"):
            return f"Error: {err}"
        r = feature.sync.last
        return (
            f"Synced: {r.get('new_receipts', 0)} new receipts, {r.get('proposed', 0)} expense cards to "
            f"confirm, {r.get('to_stock', 0)} lines into stock, {r.get('to_review', 0)} to review."
        )

    async def run(a: dict[str, Any]) -> dict[str, Any]:
        action = str(a.get("action", "status")).lower()
        if action not in ("sync", "status"):
            return _text("Error: action must be 'sync' or 'status'.")
        if load_token(feature.data_dir) is None:
            return _text("Lidl is not connected (the user connects it in the app under Connections).")
        return _text(await do_sync() if action == "sync" else status())

    schema = {"type": "object", "properties": {"action": {"type": "string", "enum": ["sync", "status"]}}}
    tools = [
        tool("lidl", "Sync the Lidl Plus receipts now (action=sync) or show the sync status.", schema)(run)
    ]
    return create_sdk_mcp_server(name="lidl", tools=tools), list(NAMES)
