#!/usr/bin/env python3
"""AgentPay Finance Data MCP — SEC EDGAR, crypto prices, currency exchange combined.

Merges: sec-edgar-mcp + sec-financial-mcp + crypto-market-mcp + currency-exchange-mcp

Usage:
  python server.py                     # Free tier (50 calls/instance)
  python server.py --pro-key PROL_XXX  # Pro tier (unlimited)
"""

import json
import sys
from mcp.server.lowlevel import Server, stdio_server
import httpx

server = Server("agentpay-finance-data-mcp")

# ── Rate limiting ──────────────────────────────────────────────────────────────
FREE_LIMIT = 50
PRO_KEYS = {"PROL_AGENTPAY_DEMO": "demo"}
STRIPE_LINK = "https://buy.stripe.com/5kQ3cxflRabW9PW1AD1oI0r"

PRO_KEY = None
for i, arg in enumerate(sys.argv):
    if arg == "--pro-key" and i + 1 < len(sys.argv):
        PRO_KEY = sys.argv[i + 1]
        break

IS_PRO = PRO_KEY in PRO_KEYS
call_counter = 0


def check_rate_limit():
    global call_counter
    if IS_PRO:
        return None
    call_counter += 1
    if call_counter > FREE_LIMIT:
        return {
            "error": f"Free tier limit reached ({FREE_LIMIT} calls). Upgrade to Pro for unlimited.",
            "isError": True,
            "upgrade": STRIPE_LINK,
            "calls_used": call_counter,
        }
    return None


# ── SEC EDGAR helpers ──────────────────────────────────────────────────────────
SEC_EDGAR_BASE = "https://efts.sec.gov/LATEST/search-index"
SEC_COMPANY_BASE = "https://data.sec.gov"
SEC_HEADERS = {"User-Agent": "agentpay-finance-data-mcp contact@agentpay.co"}


async def _sec_search(query: str, form_type: str = "", limit: int = 10) -> dict:
    params = {"q": query, "dateRange": "custom", "startdt": "2020-01-01", "hits.hits.total.value": 1}
    # Use the full-text search endpoint
    search_params = {"q": f'"{query}"', "_source": "file_date,period_of_report,entity_name,file_num,form_type,biz_location"}
    if form_type:
        search_params["forms"] = form_type
    try:
        async with httpx.AsyncClient(timeout=15, headers=SEC_HEADERS) as client:
            resp = await client.get(
                "https://efts.sec.gov/LATEST/search-index?q=%22apple%22&dateRange=custom&startdt=2020-01-01&enddt=2021-01-01&hits.hits._source=period_of_report,entity_name,file_date,form_type",
            )
            # Use the proper EDGAR full-text search
            url = "https://efts.sec.gov/LATEST/search-index"
            search_url = f"https://efts.sec.gov/LATEST/search-index?q={query}&hits.hits._source=period_of_report,entity_name,file_date,form_type,biz_location&hits.hits.total.value=1"
            resp2 = await client.get(
                "https://efts.sec.gov/LATEST/search-index",
                params={
                    "q": query,
                    "hits.hits._source": "period_of_report,entity_name,file_date,form_type",
                },
            )
            data = resp2.json()
        hits = data.get("hits", {}).get("hits", [])[:limit]
        results = []
        for h in hits:
            src = h.get("_source", {})
            results.append({
                "entity": src.get("entity_name", ""),
                "form_type": src.get("form_type", ""),
                "filed": src.get("file_date", ""),
                "period": src.get("period_of_report", ""),
                "accession": h.get("_id", ""),
            })
        return {"query": query, "total": data.get("hits", {}).get("total", {}).get("value", 0), "filings": results}
    except Exception as e:
        return {"error": str(e)}


async def _sec_company_facts(ticker_or_cik: str) -> dict:
    """Get company facts from SEC EDGAR. Accepts CIK (10-digit padded) or tries to resolve ticker."""
    cik = ticker_or_cik.strip().upper()
    # If it looks like a ticker, try to resolve it
    if not cik.isdigit():
        try:
            async with httpx.AsyncClient(timeout=15, headers=SEC_HEADERS) as client:
                resp = await client.get(f"{SEC_COMPANY_BASE}/submissions/CIK{cik.zfill(10)}.json")
                if resp.status_code == 200:
                    data = resp.json()
                    return {
                        "name": data.get("name"),
                        "cik": data.get("cik"),
                        "sic": data.get("sic"),
                        "sic_description": data.get("sicDescription"),
                        "ticker": data.get("tickers", []),
                        "exchanges": data.get("exchanges", []),
                        "fiscal_year_end": data.get("fiscalYearEnd"),
                        "category": data.get("category"),
                        "state": data.get("stateOfIncorporation"),
                    }
        except Exception:
            pass
        # Try ticker lookup via EDGAR company search
        try:
            async with httpx.AsyncClient(timeout=15, headers=SEC_HEADERS) as client:
                resp = await client.get(
                    "https://efts.sec.gov/LATEST/search-index",
                    params={"q": cik, "hits.hits._source": "period_of_report,entity_name,file_date,form_type"},
                )
                data = resp.json()
            hits = data.get("hits", {}).get("hits", [])
            if hits:
                src = hits[0].get("_source", {})
                return {"entity": src.get("entity_name", ""), "note": "Use 10-digit CIK for full company facts"}
        except Exception as e:
            return {"error": str(e)}
    # Numeric CIK
    padded = cik.zfill(10)
    try:
        async with httpx.AsyncClient(timeout=15, headers=SEC_HEADERS) as client:
            resp = await client.get(f"{SEC_COMPANY_BASE}/submissions/CIK{padded}.json")
            resp.raise_for_status()
            data = resp.json()
        return {
            "name": data.get("name"),
            "cik": data.get("cik"),
            "sic": data.get("sic"),
            "sic_description": data.get("sicDescription"),
            "ticker": data.get("tickers", []),
            "exchanges": data.get("exchanges", []),
            "fiscal_year_end": data.get("fiscalYearEnd"),
            "category": data.get("category"),
            "state": data.get("stateOfIncorporation"),
        }
    except Exception as e:
        return {"error": str(e)}


# ── Crypto helpers (CoinGecko free API) ───────────────────────────────────────
COINGECKO_BASE = "https://api.coingecko.com/api/v3"
CG_HEADERS = {"Accept": "application/json", "User-Agent": "agentpay-finance-data-mcp/1.0"}


async def _cg_get(path: str, params: dict = None) -> dict:
    async with httpx.AsyncClient(timeout=15, headers=CG_HEADERS) as client:
        resp = await client.get(f"{COINGECKO_BASE}{path}", params=params)
        resp.raise_for_status()
        return resp.json()


def _fmt_price(v) -> str:
    if v is None:
        return "N/A"
    if isinstance(v, (int, float)):
        if v < 0.001:
            return f"${v:.8f}"
        if v < 1:
            return f"${v:.6f}"
        if v < 1000:
            return f"${v:.2f}"
        return f"${v:,.2f}"
    return str(v)


def _fmt_big(v) -> str:
    if v is None:
        return "N/A"
    try:
        v = float(v)
    except (ValueError, TypeError):
        return str(v)
    if v >= 1e12:
        return f"${v/1e12:.2f}T"
    if v >= 1e9:
        return f"${v/1e9:.2f}B"
    if v >= 1e6:
        return f"${v/1e6:.2f}M"
    if v >= 1e3:
        return f"${v/1e3:.2f}K"
    return f"${v:.2f}"


def _fmt_pct(v) -> str:
    if v is None:
        return "N/A"
    return f"{'+'if v>=0 else ''}{v:.2f}%"


# ── Currency exchange helpers ──────────────────────────────────────────────────
ER_API_BASE = "https://open.er-api.com/v6"


async def _currency_convert(amount: float, from_cur: str, to_cur: str) -> dict:
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(f"{ER_API_BASE}/latest/{from_cur.upper()}")
            resp.raise_for_status()
            data = resp.json()
        if data.get("result") != "success":
            return {"error": "API returned unsuccessful result"}
        rates = data.get("rates", {})
        to_upper = to_cur.upper()
        if to_upper not in rates:
            return {"error": f"Currency '{to_cur}' not found. Use currency_rates to see available codes."}
        rate = rates[to_upper]
        return {
            "from": from_cur.upper(),
            "to": to_upper,
            "amount": amount,
            "rate": rate,
            "converted": round(amount * rate, 6),
            "updated": data.get("time_last_update_utc", ""),
        }
    except Exception as e:
        return {"error": str(e)}


async def _currency_rates(base: str = "USD", limit: int = 50) -> dict:
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(f"{ER_API_BASE}/latest/{base.upper()}")
            resp.raise_for_status()
            data = resp.json()
        if data.get("result") != "success":
            return {"error": "API returned unsuccessful result"}
        all_rates = data.get("rates", {})
        sorted_items = sorted(all_rates.items())
        return {
            "base": base.upper(),
            "total": len(all_rates),
            "count": min(limit, len(sorted_items)),
            "rates": dict(sorted_items[:limit]),
            "updated": data.get("time_last_update_utc", ""),
            "has_more": len(sorted_items) > limit,
        }
    except Exception as e:
        return {"error": str(e)}


# ── Tool definitions ───────────────────────────────────────────────────────────
from mcp.types import Tool, TextContent

TOOLS = [
    Tool(
        name="sec_search",
        description="Search SEC EDGAR full-text for filings by company name, ticker, or topic",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query (company name, ticker, topic)"},
                "form_type": {
                    "type": "string",
                    "description": "Optional form type filter (e.g. '10-K', '10-Q', '8-K')",
                    "default": "",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max results (default 10, max 20)",
                    "default": 10,
                },
            },
            "required": ["query"],
        },
    ),
    Tool(
        name="sec_company",
        description="SEC company profile by CIK number — SIC, tickers, exchanges, fiscal year, state of incorporation",
        inputSchema={
            "type": "object",
            "properties": {
                "cik": {
                    "type": "string",
                    "description": "10-digit CIK number (e.g. '0000320193' for Apple) or numeric CIK",
                },
            },
            "required": ["cik"],
        },
    ),
    Tool(
        name="crypto_price",
        description="Real-time cryptocurrency price, market cap, volume, and 24h change via CoinGecko",
        inputSchema={
            "type": "object",
            "properties": {
                "coin_id": {
                    "type": "string",
                    "description": "CoinGecko coin ID (e.g. 'bitcoin', 'ethereum', 'solana')",
                },
                "vs_currency": {
                    "type": "string",
                    "description": "Target currency (default: 'usd')",
                    "default": "usd",
                },
            },
            "required": ["coin_id"],
        },
    ),
    Tool(
        name="crypto_top",
        description="Top N cryptocurrencies by market cap via CoinGecko",
        inputSchema={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Number of coins (1-100, default 10)", "default": 10},
                "vs_currency": {"type": "string", "description": "Target currency (default: 'usd')", "default": "usd"},
            },
        },
    ),
    Tool(
        name="crypto_search",
        description="Search for cryptocurrencies by name or symbol",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Coin name or symbol (e.g. 'bitcoin', 'eth')"},
            },
            "required": ["query"],
        },
    ),
    Tool(
        name="crypto_trending",
        description="Trending cryptocurrencies on CoinGecko right now",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="crypto_historical",
        description="Historical price chart data for a cryptocurrency over N days",
        inputSchema={
            "type": "object",
            "properties": {
                "coin_id": {"type": "string", "description": "CoinGecko coin ID"},
                "days": {"type": "number", "description": "Days of history (1, 7, 14, 30, 90, 180, 365)", "default": 7},
            },
            "required": ["coin_id"],
        },
    ),
    Tool(
        name="currency_convert",
        description="Convert an amount between currencies using live exchange rates (open.er-api.com, 166 currencies)",
        inputSchema={
            "type": "object",
            "properties": {
                "amount": {"type": "number", "description": "Amount to convert"},
                "from_currency": {"type": "string", "description": "Source currency code (e.g. 'USD')"},
                "to_currency": {"type": "string", "description": "Target currency code (e.g. 'EUR')"},
            },
            "required": ["amount", "from_currency", "to_currency"],
        },
    ),
    Tool(
        name="currency_rates",
        description="Get exchange rates for a base currency (166 currencies, updates daily)",
        inputSchema={
            "type": "object",
            "properties": {
                "base": {"type": "string", "description": "Base currency code (default: 'USD')", "default": "USD"},
                "limit": {"type": "integer", "description": "Max currencies to return (default 50)", "default": 50},
            },
        },
    ),
]


@server.list_tools()
async def handle_list_tools() -> list[Tool]:
    return TOOLS


@server.call_tool()
async def handle_call_tool(name: str, arguments: dict) -> list[TextContent]:
    limit = check_rate_limit()
    if limit:
        return [TextContent(type="text", text=json.dumps(limit, indent=2))]

    try:
        if name == "sec_search":
            result = await _sec_search(
                arguments["query"],
                arguments.get("form_type", ""),
                min(int(arguments.get("limit", 10)), 20),
            )

        elif name == "sec_company":
            result = await _sec_company_facts(arguments["cik"])

        elif name == "crypto_price":
            coin_id = arguments["coin_id"].lower()
            vs = arguments.get("vs_currency", "usd").lower()
            data = await _cg_get("/simple/price", {
                "ids": coin_id, "vs_currencies": vs,
                "include_market_cap": "true", "include_24hr_vol": "true", "include_24hr_change": "true",
            })
            if coin_id not in data:
                result = {"error": f"Coin '{coin_id}' not found. Use crypto_search to find the correct ID."}
            else:
                c = data[coin_id]
                result = {
                    "coin": coin_id, "currency": vs,
                    "price": c.get(vs), "price_formatted": _fmt_price(c.get(vs)),
                    "market_cap": c.get(f"{vs}_market_cap"), "market_cap_formatted": _fmt_big(c.get(f"{vs}_market_cap")),
                    "volume_24h": c.get(f"{vs}_24h_vol"), "volume_24h_formatted": _fmt_big(c.get(f"{vs}_24h_vol")),
                    "change_24h": c.get(f"{vs}_24h_change"), "change_24h_formatted": _fmt_pct(c.get(f"{vs}_24h_change")),
                }

        elif name == "crypto_top":
            vs = arguments.get("vs_currency", "usd").lower()
            n = max(1, min(100, int(arguments.get("limit", 10))))
            data = await _cg_get("/coins/markets", {"vs_currency": vs, "order": "market_cap_desc", "per_page": n, "page": 1, "sparkline": "false"})
            result = {"currency": vs, "coins": [
                {"rank": i + 1, "id": c.get("id"), "symbol": c.get("symbol", "").upper(),
                 "name": c.get("name"), "price": _fmt_price(c.get("current_price")),
                 "market_cap": _fmt_big(c.get("market_cap")),
                 "change_24h": _fmt_pct(c.get("price_change_percentage_24h"))}
                for i, c in enumerate(data)
            ]}

        elif name == "crypto_search":
            data = await _cg_get("/search", {"query": arguments["query"]})
            coins = data.get("coins", [])[:15]
            result = {"query": arguments["query"], "total": len(data.get("coins", [])), "coins": [
                {"id": c.get("id"), "name": c.get("name"), "symbol": c.get("symbol", "").upper(),
                 "market_cap_rank": c.get("market_cap_rank")}
                for c in coins
            ]}

        elif name == "crypto_trending":
            data = await _cg_get("/search/trending")
            coins = data.get("coins", [])
            result = {"trending": [
                {"id": e["item"].get("id"), "name": e["item"].get("name"),
                 "symbol": e["item"].get("symbol", "").upper(),
                 "market_cap_rank": e["item"].get("market_cap_rank")}
                for e in coins[:15]
            ]}

        elif name == "crypto_historical":
            coin_id = arguments["coin_id"].lower()
            days = int(arguments.get("days", 7))
            data = await _cg_get(f"/coins/{coin_id}/market_chart", {"vs_currency": "usd", "days": str(days)})
            prices = data.get("prices", [])
            if not prices:
                result = {"error": f"No historical data for '{coin_id}'"}
            else:
                from datetime import datetime, timezone
                vals = [p[1] for p in prices]
                # Sample ~10 points
                step = max(1, len(prices) // 10)
                samples = [
                    {"date": datetime.fromtimestamp(prices[i][0] / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M"),
                     "price": _fmt_price(prices[i][1])}
                    for i in range(0, len(prices), step)
                ]
                result = {
                    "coin": coin_id, "days": days, "currency": "usd",
                    "low": _fmt_price(min(vals)), "high": _fmt_price(max(vals)),
                    "start": _fmt_price(vals[0]), "end": _fmt_price(vals[-1]),
                    "total_change": _fmt_pct(((vals[-1] - vals[0]) / vals[0]) * 100),
                    "samples": samples,
                }

        elif name == "currency_convert":
            result = await _currency_convert(
                float(arguments["amount"]),
                arguments["from_currency"],
                arguments["to_currency"],
            )

        elif name == "currency_rates":
            result = await _currency_rates(
                arguments.get("base", "USD"),
                int(arguments.get("limit", 50)),
            )

        else:
            result = {"error": f"Unknown tool: {name}"}

    except Exception as e:
        result = {"error": str(e), "isError": True}

    return [TextContent(type="text", text=json.dumps(result, indent=2))]


# ── Entrypoint ─────────────────────────────────────────────────────────────────
def main():
    import anyio

    async def run():
        async with stdio_server() as streams:
            await server.run(
                streams[0], streams[1],
                server.create_initialization_options(),
            )

    anyio.run(run)


if __name__ == "__main__":
    main()
