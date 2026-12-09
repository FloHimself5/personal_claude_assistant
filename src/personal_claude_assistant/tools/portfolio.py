"""In-process MCP server "portfolio": read holdings with P/L, record buys/sells."""

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..portfolio.format import compact
from ..portfolio.service import ACTIONS, PortfolioService


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


async def portfolio_update(svc: PortfolioService, args: dict[str, Any]) -> str:
    return await svc.apply(
        str(args.get("action", "")), str(args.get("symbol", "")), args.get("quantity"), args.get("price")
    )


def create_portfolio_server(svc: PortfolioService) -> tuple[McpSdkServerConfig, list[str]]:
    @tool("portfolio_get", "Holdings with price, P/L, day change.", {"type": "object", "properties": {}})
    async def get(args: dict[str, Any]) -> dict[str, Any]:
        return _text(compact(await svc.snapshot()))

    @tool(
        "portfolio_update",
        "Record a trade. buy: adds at price (avg cost). sell: realizes P/L. set: qty + avg cost. "
        "symbol: Yahoo ticker or ISIN.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": list(ACTIONS)},
                "symbol": {"type": "string"},
                "quantity": {"type": "number"},
                "price": {"type": "number", "description": "per unit; avg cost for set"},
            },
            "required": ["action", "symbol"],
        },
    )
    async def upd(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await portfolio_update(svc, args))

    server = create_sdk_mcp_server(name="portfolio", tools=[get, upd])
    return server, ["mcp__portfolio__portfolio_get", "mcp__portfolio__portfolio_update"]
