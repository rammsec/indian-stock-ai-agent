# Operational Runbook: Continuous Upstox Live Market Data on Lenovo Yoga 7i (Self-Hosted Runner & Cloud Portability)

> **HARD SAFETY INVARIANT**
> - `TRADING_MODE=PAPER`
> - `LIVE_ORDERS_ENABLED=false`
> - **Zero live broker orders.** This runbook covers strictly read-only market data ingestion and automated paper trading.

---

## 1. Why GitHub-Hosted Runners Are Not Used for Continuous Collection

GitHub-hosted runners (`ubuntu-latest`) are used strictly for:
- Unit & integration test suites (`pytest`)
- Manual `workflow_dispatch` Upstox auth, instrument master, and short-duration WebSocket V3 smoke tests (`.github/workflows/upstox-live-feed-smoke-test.yml`)
- Daily data-quality and paper-trading validation checks

They are **not** suitable for continuous NSE session collection (`09:15–15:30 IST`, 6.25 hours) because:
1. GitHub-hosted jobs have hard execution limits and unpredictable queue/cron start jitter.
2. Scheduled `cron` triggers can slip by 10–45 minutes during peak UTC hours.
3. Ephemeral runner disks lose in-session Parquet checkpoints on job cancellation.

---

## 2. Evaluation: Self-Hosted GitHub Actions Runner vs Windows Task Scheduler on Lenovo Yoga 7i Gen 10

| Dimension | Self-Hosted GitHub Actions Runner (Lenovo Yoga 7i) | Windows Task Scheduler (`run_bharatalpha_soak.ps1`) | Always-On Cloud VM (Future Target) |
| :--- | :--- | :--- | :--- |
| **Triggering** | Manual `workflow_dispatch` or scheduled workflow targeting `runs-on: [self-hosted, windows, lenovo-yoga7i]` | Local dual-trigger DST-safe Windows Task Scheduler (`08:50 IST`) | `systemd` timer (`Asia/Kolkata` native) |
| **Secret Storage** | GitHub Repo Secrets injected at runtime (never stored in Git) | Windows DPAPI `%LOCALAPPDATA%\BharatAlpha\secrets.xml` | Cloud Secret Manager / env file (`chmod 600`) |
| **Session Persistence** | Persistent local `data/ticks/` and `data/live_paper/` on SSD | Persistent local `data/ticks/` and `data/live_paper/` on SSD | Persistent volume / object storage sync |
| **Sleep/Lid Risk** | Requires AC power + sleep guard (`SetThreadExecutionState`) | Handled automatically by `run_bharatalpha_soak.ps1` | Zero sleep risk (24/7 datacenter) |
| **Recommendation** | **Ideal for operator-triggered remote runs & smoke/soak orchestration** | **Ideal for unattended daily `08:45–15:40 IST` collection on Lenovo Yoga 7i** | **Drop-in production target with zero code changes** |

---

## 3. Lenovo Yoga 7i Gen 10 Setup (Self-Hosted Runner + Local Collector)

### 3.1 Prerequisites
- Python 3.11+ with `tzdata` installed (`pip install -r requirements.txt tzdata`)
- USB-C AC power connected during NSE market hours (`08:45–15:40 IST`)
- Windows Power Settings: Lid close action (plugged in) set to **Do nothing**

### 3.2 Store Upstox Credentials Securely via Windows DPAPI
Run once (and repeat `UPSTOX_ACCESS_TOKEN` each trading morning before `08:45 IST`):
```powershell
$secretsDir = Join-Path $env:LOCALAPPDATA "BharatAlpha"
New-Item -ItemType Directory -Path $secretsDir -Force | Out-Null

$secrets = @{
    UPSTOX_API_KEY      = Read-Host "Enter UPSTOX_API_KEY" -AsSecureString
    UPSTOX_API_SECRET   = Read-Host "Enter UPSTOX_API_SECRET" -AsSecureString
    UPSTOX_ACCESS_TOKEN = Read-Host "Enter UPSTOX_ACCESS_TOKEN" -AsSecureString
}
$secrets | Export-Clixml -Path (Join-Path $secretsDir "secrets.xml")
Write-Host "Encrypted Upstox credentials saved to $secretsDir\secrets.xml"
```

### 3.3 Registering a Self-Hosted GitHub Actions Runner (Optional)
1. In GitHub: `Settings → Actions → Runners → New self-hosted runner → Windows (x64)`.
2. Install under `C:\actions-runner` (outside the git repo) and configure as a Windows Service with labels: `self-hosted,windows,lenovo-yoga7i`.
3. **Security Hardening**: Keep the repository **private** when using a self-hosted runner, and restrict workflow triggers to `workflow_dispatch` or protected branches so untrusted PR code never executes on your laptop.

### 3.4 Running Continuous Session Collection & Paper Trading on Lenovo Yoga 7i

#### Option A: Standalone Upstox Collector + Parquet Archiver
```powershell
$env:TRADING_MODE = "PAPER"
$env:LIVE_ORDERS_ENABLED = "false"
python scripts\run_upstox_live_collector.py `
  --symbols RELIANCE,TCS,ITC,TATAELXSI,BIRLACABLE `
  --mode full `
  --archive-dir data\ticks
```

#### Option B: Full Governed Autonomous Long-Only Paper Session (Windows Wrapper)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\run_bharatalpha_soak.ps1 `
  -Provider upstox `
  -Symbols RELIANCE,TCS,ITC,TATAELXSI,BIRLACABLE `
  -Profile ORB_BREAKOUT `
  -Capital 50000 `
  -SoakRoot .\data\forward_soak `
  -ObservationOnly
```
*(Remove `-ObservationOnly` only after confirming a clean Stage 3 observation soak.)*

---

## 4. Reconnect, Resume & Interruption Handling

| Event | Collector Behavior | Data Integrity Guarantee |
| :--- | :--- | :--- |
| **Transient Wi-Fi / WebSocket Drop** | Re-authorizes a **fresh single-use WSS URI** via `/v3/feed/market-data-feed/authorize`, reconnects with bounded exponential backoff + jitter (`1s → 2s → 4s … max 60s`), and re-subscribes in `full` mode. | Currently open 1m/5m/15m buckets are flagged `is_complete=False`, `incomplete_reason="RECONNECT_GAP"`, `had_reconnect_gap=True`. Missing ticks are never fabricated. |
| **Feed Silence / Stale Stream** | If no messages arrive within `stale_data_timeout_seconds` (default `30s`), connection status transitions to `STALE` and emits a structured warning log. | No artificial candles are generated from silence or heartbeat/ping-pong frames. |
| **Expired Token (`401`/`403`)** | Aborts immediately with `UpstoxTokenExpiredError` (exit code `2`) instead of looping. | Operator rotates `UPSTOX_ACCESS_TOKEN` and restarts cleanly. |
| **Graceful Shutdown (`SIGINT`/`SIGTERM`)** | Closes WebSocket, flushes remaining open buckets (marking any mid-bucket candle `is_complete=False`, `incomplete_reason="PARTIAL_SHUTDOWN"`), writes Parquet + SHA-256 `provenance.json`. | Zero duplicate candles; clean restart without double-counting cumulative volume. |

---

## 5. Portability to an Always-On Cloud Host (Linux VM / Container)

The collector has zero Windows-specific code in Python and migrates directly to any Linux VPS (e.g., AWS EC2 / GCP Compute Engine / DigitalOcean in Mumbai `ap-south-1`):

```ini
# /etc/systemd/system/bharatalpha-upstox.service
[Unit]
Description=BharatAlpha Upstox V3 Paper-Only Live Collector
After=network-online.target

[Service]
Type=simple
User=bharatalpha
WorkingDirectory=/opt/indian-stock-ai-agent
EnvironmentFile=/etc/bharatalpha/upstox.env
Environment=TRADING_MODE=PAPER
Environment=LIVE_ORDERS_ENABLED=false
ExecStart=/opt/indian-stock-ai-agent/.venv/bin/python scripts/run_upstox_live_collector.py \
  --symbols RELIANCE,TCS,ITC,TATAELXSI,BIRLACABLE \
  --mode full \
  --archive-dir data/ticks
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```
