# BharatAlpha Local Runner Telemetry (`telemetry/yoga7i-status`)

This orphan branch receives automated, strictly redacted status heartbeats from the local
Lenovo Yoga 7i unattended paper-trading job (`TRADING_MODE=PAPER`, `LIVE_ORDERS_ENABLED=false`).

## Files for AI Tools & Operators
- **`status/latest_status.json`** — Machine-readable latest job snapshot (phase, IST & local timestamps, preflight checks, live session metrics, post-session evaluation summary, and redacted log tail).
- **`status/LATEST_STATUS.md`** — Human- and LLM-friendly dashboard of the latest run.
- **`status/history/YYYY-MM-DD.jsonl`** — Append-only daily timeline of start, 30-minute heartbeats, and completion events.
