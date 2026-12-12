# Upstox Market Data Feed V3 — Setup, Architecture & Token Rotation Guide

> **HARD SAFETY INVARIANT**
> - `TRADING_MODE=PAPER`
> - `LIVE_ORDERS_ENABLED=false`
> - `LIVE_TRADING_ENABLED=False`
> - `READ_ONLY_MODE=True`
> - **No real-money order placement.** Order endpoints (`api-hft.upstox.com`, `/order`, `/gtt`) are explicitly blocked at the URL allowlist layer in `trader/data/upstox/safety.py`.

---

## 1. Architecture Diagram

```mermaid
flowchart TD
    ENV["Environment / GitHub Secrets<br/>UPSTOX_API_KEY, UPSTOX_API_SECRET, UPSTOX_ACCESS_TOKEN"] --> AUTH["UpstoxAuthClient<br/>GET /v2/user/profile<br/>GET /v3/feed/market-data-feed/authorize"]
    MASTER["Official Upstox NSE Master<br/>assets.upstox.com/.../NSE.json.gz"] --> RES["UpstoxInstrumentMaster<br/>Dynamic NSE_EQ + EQ Resolver<br/>(RELIANCE, TCS, ITC, TATAELXSI, BIRLACABLE)"]

    AUTH -->|"Single-use wss:// URI"| COL["UpstoxMarketDataCollector<br/>WebSocket V3 (Binary JSON sub, mode=full)<br/>Backoff Reconnect + Heartbeat + Stale Detection"]
    RES -->|"Validated instrument_keys"| COL

    COL -->|"Binary protobuf frames"| DEC["Proto Decoder<br/>MarketDataFeedV3.proto<br/>(Isolated DescriptorPool)"]
    DEC -->|"Decoded FeedResponse"| NORM["NormalizedUpstoxTick<br/>LTP, LTQ, LTT, VTT, 5-Level Depth,<br/>Exchange & Collector Timestamps"]

    NORM --> AGG["UpstoxCandleAggregator<br/>1m / 5m / 15m IST (09:15-15:30)<br/>Monotonic Vol Delta, Dedup, OOO,<br/>Incomplete Candle Tagging"]
    NORM -->|"TickEvent"| TA["UpstoxReadOnlyTickAdapter<br/>(ReadOnlyTickAdapter)"]

    AGG --> ARCH["TickParquetArchive<br/>data/ticks/SYMBOL/DATE/<br/>+ SHA-256 provenance.json"]
    ARCH --> FEED["UpstoxReadOnlyMarketFeed<br/>(BaseMarketFeed)"]

    TA --> LPR["LivePaperTradingRunner<br/>5-Tier Governed Paper Engine<br/>(MandatoryExecutionGate + RiskEngine + Portfolio)"]
    FEED --> AGENTS["BharatAlpha Agents<br/>Research Agent, CentralDirectionalAgent,<br/>CandleTimingAgent, ML Setup Scorer"]
```

---

## 2. GitHub Actions Repository Secrets Setup

Configure the following **Repository Secrets** in GitHub (`Settings → Secrets and variables → Actions → New repository secret`):

| Secret Name | Purpose | Rotation Frequency |
| :--- | :--- | :--- |
| `UPSTOX_API_KEY` | Upstox Developer App API Key | Static per app |
| `UPSTOX_API_SECRET` | Upstox Developer App API Secret | Static per app |
| `UPSTOX_ACCESS_TOKEN` | Daily OAuth2 Bearer Access Token | **Manual daily rotation** (expires daily) |

### Security Rules
- Never hardcode credentials in code, workflows, or documentation.
- Never commit `.env` files or live market ticks (`data/ticks/` is gitignored).
- Never print or log access tokens; `trader/data/upstox/safety.py` automatically redacts `Bearer ...` tokens, query `code=`/`token=` parameters, and known secret values from structured JSON logs.
- Never attempt to read secret values back via GitHub APIs.

---

## 3. Manual Access Token Rotation Procedure

Upstox standard OAuth2 access tokens are valid for **one trading day** and **do not support silent `refresh_token` grants** without an interactive Upstox login/OAuth authorization flow.

### Daily Rotation Steps (Before `08:45 IST`)
1. Complete the Upstox OAuth2 login flow in your browser via your registered Upstox Developer App (or generate a daily token in the Upstox Developer Console).
2. Copy the newly issued `access_token`.
3. **For GitHub Actions Smoke Tests**:
   - Navigate to `GitHub Repo → Settings → Secrets and variables → Actions`.
   - Update `UPSTOX_ACCESS_TOKEN` with the new token.
   - Trigger **Actions → Upstox Live Feed V3 Smoke Test (Paper-Only) → Run workflow** to verify authentication, instrument resolution, WebSocket V3 connectivity, and protobuf decoding.
4. **For Local Lenovo Yoga 7i Collector**:
   - Update your Windows DPAPI encrypted secrets file (`%LOCALAPPDATA%\BharatAlpha\secrets.xml`) using `Read-Host -AsSecureString` (see `docs/UPSTOX_LENOVO_RUNNER_RUNBOOK.md`).
   - Run `python scripts/run_upstox_live_collector.py --validate-auth-only` to confirm HTTP 200 on `/v2/user/profile`.

### Expired / Invalid Token Handling
If `UPSTOX_ACCESS_TOKEN` is expired or revoked (HTTP `401`/`403`):
- `UpstoxAuthClient` raises `UpstoxTokenExpiredError` with a clear non-sensitive rotation message.
- `scripts/run_upstox_live_collector.py` exits cleanly with status code `2` and `{"status": "TOKEN_EXPIRED", ...}` (never leaking the token).
- The collector does **not** enter an infinite retry loop on `401`/`403` token expiration.

---

## 4. Exact CLI Commands

### 4.1 Validate Official NSE Instrument Master (No Auth Required)
```bash
python scripts/run_upstox_live_collector.py \
  --symbols RELIANCE,TCS,ITC,TATAELXSI,BIRLACABLE \
  --validate-instruments-only
```

### 4.2 Validate Authentication Token Only
```bash
TRADING_MODE=PAPER LIVE_ORDERS_ENABLED=false \
python scripts/run_upstox_live_collector.py --validate-auth-only
```

### 4.3 Short-Duration Smoke Test (Full Mode, 5 Stocks)
```bash
TRADING_MODE=PAPER LIVE_ORDERS_ENABLED=false \
python scripts/run_upstox_live_collector.py \
  --smoke-test \
  --symbols RELIANCE,TCS,ITC,TATAELXSI,BIRLACABLE \
  --mode full \
  --duration-seconds 20 \
  --max-messages 25
```

### 4.4 Continuous Market-Session Tick & Candle Collector (Local Parquet Archive)
```bash
TRADING_MODE=PAPER LIVE_ORDERS_ENABLED=false \
python scripts/run_upstox_live_collector.py \
  --symbols RELIANCE,TCS,ITC,TATAELXSI,BIRLACABLE \
  --mode full \
  --archive-dir data/ticks
```

### 4.5 Governed Automated Paper Trading with Live Upstox Feed
```bash
TRADING_MODE=PAPER LIVE_ORDERS_ENABLED=false \
python scripts/run_live_paper_session.py \
  --provider upstox \
  --symbols RELIANCE TCS ITC TATAELXSI BIRLACABLE \
  --profile ORB_BREAKOUT \
  --capital 50000 \
  --output-dir data/live_paper/upstox_session \
  --autonomous-long-only
```
