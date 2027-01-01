# GROK // TRADING SYSTEM v2.0

Paper and exchange-testnet crypto dashboard. Mainnet orders are refused in code.

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
TRADING_ADMIN_TOKEN=local-dev-token .venv/bin/uvicorn main:app --host 0.0.0.0 --port 8765
```

Open `http://127.0.0.1:8765`. The desk controls need the admin token.

## Modes

- **Paper** (default): simulated 10,000 USDT wallet, fills with fee and slippage.
- **Testnet**: Binance Spot Testnet via CCXT sandbox, or Bybit testnet if those keys are set and reachable. Orders, balances, and fills come from the testnet account.
- **Mainnet**: impossible. Sandbox hosts are locked and mainnet hosts are refused.

Until testnet keys are present and the sandbox answers, the system stays in paper mode.
