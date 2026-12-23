---
trigger: always_on
description: Upstox authentication uses the 1-year read-only Analytics Token (no daily rotation required).
---

# Upstox Token Configuration (BharatAlpha)

- This project uses the **Upstox Read-Only Analytics Token** (`UPSTOX_ANALYTICS_ACCESS_TOKEN`), which has **1-year validity**.
- **Do NOT tell the user to perform daily Upstox OAuth2 token rotation** before market open.
- `trader/data/upstox/auth.py` prefers `UPSTOX_ANALYTICS_ACCESS_TOKEN` over `UPSTOX_ACCESS_TOKEN` and handles its market-data-only scope automatically.
- Only mention token renewal if an explicit auth failure (`401` / expired token) is observed or the 1-year validity window is actually approaching.
