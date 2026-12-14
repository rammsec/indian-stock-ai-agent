"""Lightweight local web UI for monitoring BharatAlpha forward paper-trading sessions.

Usage:
    .venv\\Scripts\\python.exe scripts\\soak_monitor_ui.py [--port 8765]

Read-only: only reads files under data/forward_soak/.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parent.parent
SOAK_ROOT = REPO_ROOT / "data" / "forward_soak"
IST_TZ = ZoneInfo("Asia/Kolkata")


def _read_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _read_log_tail(path: Path, max_lines: int = 60) -> list[str]:
    if not path.exists():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return lines[-max_lines:]
    except Exception:
        return []


def _list_dates() -> list[str]:
    if not SOAK_ROOT.exists():
        return []
    dates = [
        p.name
        for p in SOAK_ROOT.iterdir()
        if p.is_dir() and len(p.name) == 10 and p.name[4] == "-" and p.name[7] == "-"
    ]
    return sorted(dates, reverse=True)


def build_snapshot(requested_date: str | None = None) -> dict:
    now_ist = datetime.now(IST_TZ)
    available_dates = _list_dates()
    today_ist = now_ist.date().isoformat()
    if requested_date and requested_date in available_dates:
        session_date = requested_date
    elif today_ist in available_dates:
        session_date = today_ist
    elif available_dates:
        session_date = available_dates[0]
    else:
        session_date = today_ist

    session_dir = SOAK_ROOT / session_date
    checkpoint = _read_json(session_dir / "session_checkpoint.json")
    latest_status = _read_json(session_dir / "status" / "LATEST_STATUS.json")
    preflight = _read_json(session_dir / "preflight_latest.json")
    log_tail = _read_log_tail(SOAK_ROOT / "logs" / f"soak_{session_date}.log", max_lines=60)
    lock_active = (SOAK_ROOT / "bharatalpha_soak.lock").exists()

    return {
        "ist_now": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
        "session_date": session_date,
        "available_dates": available_dates,
        "lock_active": lock_active,
        "checkpoint": checkpoint,
        "latest_status": latest_status,
        "preflight": preflight,
        "log_tail": log_tail,
    }


HTML_PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>BharatAlpha Live Session Monitor</title>
  <style>
    :root {
      --bg: #0b0f17;
      --card: #131a26;
      --border: #222d40;
      --text: #e6edf7;
      --muted: #8b9bb4;
      --green: #22c55e;
      --amber: #f59e0b;
      --red: #ef4444;
      --blue: #38bdf8;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      padding: 20px;
    }
    .wrap { max-width: 1280px; margin: 0 auto; }
    header {
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
      gap: 12px; margin-bottom: 18px; padding-bottom: 14px; border-bottom: 1px solid var(--border);
    }
    h1 { margin: 0; font-size: 20px; display: flex; align-items: center; gap: 10px; }
    .badge {
      font-size: 12px; font-weight: 600; padding: 3px 9px; border-radius: 999px;
      background: #1e293b; color: var(--muted);
    }
    .badge.live { background: rgba(34,197,94,0.16); color: var(--green); }
    .badge.paper { background: rgba(56,189,248,0.16); color: var(--blue); }
    .controls { display: flex; align-items: center; gap: 10px; font-size: 13px; color: var(--muted); }
    select, button {
      background: var(--card); color: var(--text); border: 1px solid var(--border);
      border-radius: 6px; padding: 6px 10px; font-size: 13px; cursor: pointer;
    }
    button:hover { border-color: var(--blue); }
    .kpis {
      display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
      gap: 12px; margin-bottom: 18px;
    }
    .card {
      background: var(--card); border: 1px solid var(--border);
      border-radius: 10px; padding: 14px 16px;
    }
    .kpi-label { font-size: 12px; color: var(--muted); margin-bottom: 6px; text-transform: uppercase; letter-spacing: .04em; }
    .kpi-val { font-size: 22px; font-weight: 700; }
    .kpi-sub { font-size: 12px; color: var(--muted); margin-top: 4px; }
    .grid2 { display: grid; grid-template-columns: 1fr 1.4fr; gap: 14px; }
    @media (max-width: 900px) { .grid2 { grid-template-columns: 1fr; } }
    h2 { margin: 0 0 12px 0; font-size: 14px; color: var(--muted); text-transform: uppercase; letter-spacing: .05em; }
    .checks { display: flex; flex-wrap: wrap; gap: 6px; }
    .pill {
      font-size: 12px; padding: 4px 8px; border-radius: 6px; border: 1px solid var(--border);
      background: #0f1520;
    }
    .pill.ok { border-color: rgba(34,197,94,0.4); color: var(--green); }
    .pill.fail { border-color: rgba(239,68,68,0.4); color: var(--red); }
    table { width: 100%; border-collapse: collapse; font-size: 13px; }
    th, td { text-align: left; padding: 7px 8px; border-bottom: 1px solid var(--border); }
    th { color: var(--muted); font-weight: 600; }
    pre.log {
      margin: 0; background: #080c12; border: 1px solid var(--border); border-radius: 8px;
      padding: 12px; height: 420px; overflow: auto; font-size: 12px; line-height: 1.45;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      white-space: pre-wrap; word-break: break-word;
    }
    .muted { color: var(--muted); font-size: 13px; }
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <h1>
        BharatAlpha Monitor
        <span id="liveBadge" class="badge">CHECKING</span>
        <span class="badge paper">PAPER / READ-ONLY</span>
      </h1>
      <div class="controls">
        <span id="istClock">--</span>
        <select id="dateSelect"></select>
        <button onclick="refresh()">Refresh</button>
      </div>
    </header>

    <div class="kpis">
      <div class="card">
        <div class="kpi-label">Stage</div>
        <div id="kpiStage" class="kpi-val" style="font-size:16px">--</div>
        <div id="kpiSaved" class="kpi-sub">Updated: --</div>
      </div>
      <div class="card">
        <div class="kpi-label">Ticks Observed</div>
        <div id="kpiTicks" class="kpi-val">0</div>
        <div id="kpiProvider" class="kpi-sub">Provider: --</div>
      </div>
      <div class="card">
        <div class="kpi-label">1m Bars Completed</div>
        <div id="kpiBars" class="kpi-val">0</div>
        <div class="kpi-sub">5 symbols tracked</div>
      </div>
      <div class="card">
        <div class="kpi-label">Paper Cash (INR)</div>
        <div id="kpiCash" class="kpi-val">--</div>
        <div id="kpiTrades" class="kpi-sub">Trades: 0</div>
      </div>
      <div class="card">
        <div class="kpi-label">Open Positions</div>
        <div id="kpiPos" class="kpi-val">0</div>
        <div id="kpiInterrupted" class="kpi-sub">Interrupted: --</div>
      </div>
    </div>

    <div class="grid2">
      <div style="display:flex; flex-direction:column; gap:14px;">
        <div class="card">
          <h2>Open Positions</h2>
          <div id="positionsBox" class="muted">No open positions.</div>
        </div>
        <div class="card">
          <h2>Stage A Preflight Checks</h2>
          <div id="preflightBox" class="checks"></div>
        </div>
      </div>

      <div class="card">
        <h2>Live Session Log (Last 60 Lines)</h2>
        <pre id="logBox" class="log">Loading...</pre>
      </div>
    </div>
  </div>

  <script>
    let selectedDate = "";

    async function refresh() {
      const q = selectedDate ? "?date=" + encodeURIComponent(selectedDate) : "";
      const res = await fetch("/api/status" + q);
      const data = await res.json();

      document.getElementById("istClock").textContent = data.ist_now;

      const sel = document.getElementById("dateSelect");
      if (sel.options.length !== data.available_dates.length) {
        sel.innerHTML = "";
        data.available_dates.forEach(d => {
          const opt = document.createElement("option");
          opt.value = d; opt.textContent = d;
          if (d === data.session_date) opt.selected = true;
          sel.appendChild(opt);
        });
      }
      selectedDate = data.session_date;

      const badge = document.getElementById("liveBadge");
      if (data.lock_active) {
        badge.textContent = "LIVE RUNNING";
        badge.className = "badge live";
      } else {
        badge.textContent = "IDLE";
        badge.className = "badge";
      }

      const cp = data.checkpoint || {};
      document.getElementById("kpiStage").textContent = cp.stage || "--";
      document.getElementById("kpiSaved").textContent = "Checkpoint: " + (cp.saved_at_ist ? cp.saved_at_ist.slice(11, 19) + " IST" : "--");
      document.getElementById("kpiTicks").textContent = (cp.ticks_observed ?? 0).toLocaleString();
      document.getElementById("kpiProvider").textContent = "Provider: " + (cp.provider || "--");
      document.getElementById("kpiBars").textContent = (cp.completed_1m_bars ?? 0).toLocaleString();
      document.getElementById("kpiCash").textContent = cp.cash_inr != null ? "₹" + Number(cp.cash_inr).toLocaleString("en-IN", {minimumFractionDigits: 2}) : "--";
      document.getElementById("kpiTrades").textContent = "Trades: " + (cp.trade_count ?? 0);
      const posEntries = Object.entries(cp.open_positions || {});
      document.getElementById("kpiPos").textContent = posEntries.length;
      document.getElementById("kpiInterrupted").textContent = "Interrupted: " + (cp.interrupted === false ? "No" : cp.interrupted === true ? "Yes" : "--");

      const posBox = document.getElementById("positionsBox");
      if (posEntries.length === 0) {
        posBox.innerHTML = '<div class="muted">No open positions.</div>';
      } else {
        let html = "<table><thead><tr><th>Symbol</th><th>Details</th></tr></thead><tbody>";
        for (const [sym, info] of posEntries) {
          html += `<tr><td><strong>${sym}</strong></td><td><code>${JSON.stringify(info)}</code></td></tr>`;
        }
        html += "</tbody></table>";
        posBox.innerHTML = html;
      }

      const pfBox = document.getElementById("preflightBox");
      const checks = (data.preflight && data.preflight.checks) || {};
      pfBox.innerHTML = "";
      for (const [k, v] of Object.entries(checks)) {
        const span = document.createElement("span");
        span.className = "pill " + (v ? "ok" : "fail");
        span.textContent = (v ? "✓ " : "✗ ") + k;
        pfBox.appendChild(span);
      }

      const logBox = document.getElementById("logBox");
      const atBottom = logBox.scrollTop + logBox.clientHeight >= logBox.scrollHeight - 20;
      logBox.textContent = (data.log_tail || []).join("\\n") || "(no log lines yet)";
      if (atBottom) logBox.scrollTop = logBox.scrollHeight;
    }

    document.getElementById("dateSelect").addEventListener("change", (e) => {
      selectedDate = e.target.value;
      refresh();
    });

    refresh();
    setInterval(refresh, 5000);
  </script>
</body>
</html>
"""


class MonitorHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/status":
            qs = parse_qs(parsed.query)
            req_date = qs.get("date", [None])[0]
            payload = json.dumps(build_snapshot(req_date)).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)
            return

        if parsed.path in ("/", "/index.html"):
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)
            return

        self.send_response(404)
        self.end_headers()

    def log_message(self, format: str, *args) -> None:
        return


def main() -> None:
    parser = argparse.ArgumentParser(description="BharatAlpha local live session monitor UI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), MonitorHandler)
    print(f"BharatAlpha Monitor UI running at http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
