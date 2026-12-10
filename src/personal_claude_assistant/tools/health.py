"""In-process MCP server "health": compact daily summaries and long-term trends from the archive."""

from datetime import date, timedelta
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..health.format import compact
from ..health.query import AGGS, METRICS, parse_date, query_text

MAX_SUMMARY_DAYS = 14
MAX_DAY_AGG_DAYS = 30


async def health_summary(svc: Any, args: dict[str, Any]) -> str:
    try:
        n = max(1, min(int(args.get("days") or 1), MAX_SUMMARY_DAYS))
    except (TypeError, ValueError):
        n = 1
    try:
        return compact(await svc.days(n), svc.tz)
    except Exception as e:  # auth, network: tell the model, don't raise
        return f"Health data unavailable ({type(e).__name__})."


async def health_query(svc: Any, args: dict[str, Any]) -> str:
    archive = getattr(svc, "archive", None)
    if archive is None:
        return "The long-term health archive is not available."
    today = svc.today() if hasattr(svc, "today") else date.today()
    try:
        end = parse_date(args.get("to"), today)
        start = parse_date(args.get("from"), end - timedelta(days=89))
    except ValueError:
        return "from/to must be YYYY-MM-DD."
    metric = str(args.get("metric") or "sleep")
    agg = str(args.get("agg") or "week")
    if agg == "day" and (end - start).days + 1 > MAX_DAY_AGG_DAYS:
        return (
            f"agg=day is limited to {MAX_DAY_AGG_DAYS} days; use agg=week or agg=month for longer ranges "
            f"or narrow from/to."
        )
    return query_text(archive, metric, start, end, agg)


def create_health_server(svc: Any) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "health_summary",
        "Sleep, resting HR, steps, workouts per day (watch data).",
        {
            "type": "object",
            "properties": {
                "days": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_SUMMARY_DAYS,
                    "description": "1 = today",
                }
            },
        },
    )
    async def summary(args: dict[str, Any]) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": await health_summary(svc, args)}]}

    @tool(
        "health_query",
        "Long-term health trends from the archive (all history): one metric aggregated per day/week/month "
        "with avg, min–max, totals and the change. Use for questions like 'how did my sleep change since "
        "September'.",
        {
            "type": "object",
            "properties": {
                "metric": {"type": "string", "enum": list(METRICS)},
                "from": {"type": "string", "description": "YYYY-MM-DD (default: 90 days before `to`)"},
                "to": {"type": "string", "description": "YYYY-MM-DD (default: today)"},
                "agg": {
                    "type": "string",
                    "enum": list(AGGS),
                    "description": "default week; day only for ranges up to 30 days",
                },
            },
            "required": ["metric"],
        },
    )
    async def query(args: dict[str, Any]) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": await health_query(svc, args)}]}

    server = create_sdk_mcp_server(name="health", tools=[summary, query])
    return server, ["mcp__health__health_summary", "mcp__health__health_query"]
