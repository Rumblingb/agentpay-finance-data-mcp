# AgentPay Finance Data MCP

Finance data for AI agents — SEC EDGAR filings, real-time crypto prices, and currency exchange in a single MCP server.

Consolidates: `sec-edgar-mcp` + `sec-financial-mcp` + `crypto-market-mcp` + `currency-exchange-mcp`

## Tools

| Tool | Description | Source |
|------|-------------|--------|
| `sec_search` | Search SEC EDGAR filings by company, ticker, or topic | SEC EDGAR full-text search (free) |
| `sec_company` | Company profile by CIK — SIC, tickers, exchanges, fiscal year | SEC EDGAR submissions API (free) |
| `crypto_price` | Real-time price, market cap, volume, 24h change | CoinGecko free API |
| `crypto_top` | Top N coins by market cap | CoinGecko free API |
| `crypto_search` | Search coins by name or symbol | CoinGecko free API |
| `crypto_trending` | Trending coins on CoinGecko right now | CoinGecko free API |
| `crypto_historical` | Historical price chart over N days | CoinGecko free API |
| `currency_convert` | Convert between 166 currencies, live rates | open.er-api.com (free) |
| `currency_rates` | All exchange rates for a base currency | open.er-api.com (free) |

## Pricing

- **Free**: 50 calls per server instance (restart to reset)
- **Pro**: $19/month — unlimited calls — [Upgrade](https://buy.stripe.com/5kQ3cxflRabW9PW1AD1oI0r)

## Installation

### Claude Desktop

```json
{
  "mcpServers": {
    "agentpay-finance-data-mcp": {
      "command": "python",
      "args": ["/path/to/agentpay-finance-data-mcp/server.py"]
    }
  }
}
```

Pro tier:
```json
{
  "mcpServers": {
    "agentpay-finance-data-mcp": {
      "command": "python",
      "args": ["/path/to/agentpay-finance-data-mcp/server.py", "--pro-key", "PROL_YOUR_KEY"]
    }
  }
}
```

### Cursor

Add to `.cursor/mcp.json`:
```json
{
  "mcpServers": {
    "agentpay-finance-data-mcp": {
      "command": "python",
      "args": ["/path/to/agentpay-finance-data-mcp/server.py"]
    }
  }
}
```

### Setup

```bash
git clone https://github.com/Rumblingb/agentpay-finance-data-mcp
cd agentpay-finance-data-mcp
pip install -r requirements.txt
python server.py
```

## Notes

- SEC EDGAR API: No key required, but requests include a `User-Agent` header per SEC guidelines.
- CoinGecko free tier: 50 req/min, no API key required.
- Currency exchange: 166 currencies, rates update daily, no API key required.
