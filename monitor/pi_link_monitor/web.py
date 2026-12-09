"""FastAPI dashboard, REST API, and WebSocket server for pi-link-monitor."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

if TYPE_CHECKING:
    from .app import MonitorService


class BedPolygonRequest(BaseModel):
    points: list[tuple[float, float]]


class BedThresholdRequest(BaseModel):
    threshold: float


DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>pi-link Monitor | Bambu P1S</title>
  <style>
    :root { --bg: #0f172a; --card: #1e293b; --text: #f8fafc; --muted: #94a3b8; --ok: #22c55e; --warn: #f59e0b; --bad: #ef4444; --accent: #38bdf8; }
    body { margin: 0; font-family: system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--text); padding: 20px; }
    .wrap { max-width: 1000px; margin: 0 auto; display: grid; gap: 16px; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); }
    .card { background: var(--card); border-radius: 12px; padding: 16px; box-shadow: 0 4px 20px rgba(0,0,0,0.25); }
    h1 { margin: 0 0 16px; font-size: 1.4rem; }
    h2 { margin: 0 0 12px; font-size: 1.05rem; color: var(--accent); }
    .row { display: flex; justify-content: space-between; align-items: center; padding: 6px 0; border-bottom: 1px solid rgba(255,255,255,0.06); }
    .badge { padding: 2px 10px; border-radius: 999px; font-weight: 600; font-size: 0.85rem; background: #334155; }
    .ok { background: rgba(34,197,94,0.2); color: var(--ok); }
    .warn { background: rgba(245,158,11,0.2); color: var(--warn); }
    .bad { background: rgba(239,68,68,0.2); color: var(--bad); }
    .cam-wrap { position: relative; width: 100%; }
    img { width: 100%; display: block; border-radius: 8px; background: #020617; min-height: 180px; object-fit: cover; }
    svg.overlay { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
    .cam-wrap.picking { cursor: crosshair; outline: 2px solid var(--warn); border-radius: 8px; }
    .btns { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 12px; }
    button { border: 0; border-radius: 8px; padding: 9px 13px; font-weight: 600; cursor: pointer; background: var(--accent); color: #0f172a; }
    button.danger { background: var(--bad); color: white; }
    button.secondary { background: #334155; color: var(--text); }
    .muted { color: var(--muted); font-size: 0.85rem; margin-top: 8px; }
    input[type=range] { width: 140px; accent-color: var(--accent); }
  </style>
</head>
<body>
  <div style="max-width:1000px;margin:0 auto;">
    <h1>pi-link Monitor &mdash; Bambu P1S</h1>
    <div class="wrap">
      <div class="card">
        <h2>Chamber Camera</h2>
        <div id="cam-wrap" class="cam-wrap">
          <img id="cam" src="/api/snapshot.jpg" alt="P1S Camera Snapshot" />
          <svg id="poly-svg" class="overlay" viewBox="0 0 100 100" preserveAspectRatio="none"></svg>
        </div>
        <div class="btns">
          <button onclick="startPickCorners()">Select 4 Bed Corners</button>
          <button onclick="postAction('/api/calibrate')">Calibrate Empty Bed</button>
          <button class="secondary" onclick="postAction('/api/calibrate-back-wall')">Calibrate Back Wall (Bed Low)</button>
          <button class="secondary" onclick="postAction('/api/check-bed')">Check Bed Now</button>
          <button class="danger" onclick="postAction('/api/pause')">Pause Print</button>
        </div>
        <div id="action-msg" class="muted"></div>
      </div>
      <div class="card">
        <h2>Automation Status</h2>
        <div class="row"><span>Printer State</span><span id="state" class="badge">...</span></div>
        <div class="row"><span>Progress</span><span id="progress">0%</span></div>
        <div class="row"><span>Nozzle / Bed / Chamber</span><span id="temps">-</span></div>
        <div class="row"><span>Bed Visible</span><span id="bed_visible" class="badge">...</span></div>
        <div class="row"><span>Bed Clear</span><span id="bed_clear" class="badge">...</span></div>
        <div class="row">
          <span>Bed Diff Threshold (<span id="thresh-val">1.5%</span>)</span>
          <input id="thresh-slider" type="range" min="0.5" max="10" step="0.5" value="1.5" onchange="updateThreshold(this.value)" oninput="document.getElementById('thresh-val').textContent=this.value+'%'" />
        </div>
        <div class="row"><span>Ready to Remove</span><span id="ready" class="badge">...</span></div>
        <div class="row"><span>Spaghetti Detector</span><span id="spaghetti" class="badge">...</span></div>
      </div>
    </div>
  </div>
  <script>
    let picking = false;
    let pickedPoints = [];

    function startPickCorners() {
      picking = true;
      pickedPoints = [];
      document.getElementById('cam-wrap').classList.add('picking');
      document.getElementById('poly-svg').innerHTML = '';
      document.getElementById('action-msg').textContent = 'Click 4 corners of the build plate: Top-Left, Top-Right, Bottom-Right, Bottom-Left.';
    }

    document.getElementById('cam-wrap').addEventListener('click', async (ev) => {
      if (!picking) return;
      const rect = ev.currentTarget.getBoundingClientRect();
      const x = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
      const y = Math.max(0, Math.min(1, (ev.clientY - rect.top) / rect.height));
      pickedPoints.push([Number(x.toFixed(4)), Number(y.toFixed(4))]);

      const svg = document.getElementById('poly-svg');
      const dots = pickedPoints.map(p => `<circle cx="${p[0]*100}" cy="${p[1]*100}" r="1.6" fill="#f59e0b" />`).join('');
      const poly = pickedPoints.length >= 2
        ? `<polygon points="${pickedPoints.map(p => `${p[0]*100},${p[1]*100}`).join(' ')}" fill="rgba(56,189,248,0.18)" stroke="#f59e0b" stroke-width="0.7" />`
        : '';
      svg.innerHTML = poly + dots;

      if (pickedPoints.length === 4) {
        picking = false;
        document.getElementById('cam-wrap').classList.remove('picking');
        const r = await fetch('/api/bed-polygon', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ points: pickedPoints }),
        });
        const d = await r.json();
        document.getElementById('action-msg').textContent = d.message || 'Saved 4 bed corners. Click Calibrate Empty Bed next!';
        svg.innerHTML = '';
        refresh();
      } else {
        document.getElementById('action-msg').textContent = `Corner ${pickedPoints.length}/4 selected...`;
      }
    });

    async function updateThreshold(pctVal) {
      const r = await fetch('/api/bed-threshold', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ threshold: Number(pctVal) / 100.0 }),
      });
      const d = await r.json();
      document.getElementById('action-msg').textContent = `Updated threshold to ${(d.threshold * 100).toFixed(1)}%`;
      refresh();
    }

    async function refresh() {
      const r = await fetch('/api/status');
      const d = await r.json();
      document.getElementById('state').textContent = d.telemetry.gcode_state;
      document.getElementById('progress').textContent = d.telemetry.mc_percent + '%';
      document.getElementById('temps').textContent =
        `${d.telemetry.nozzle_temper.toFixed(1)}°C / ${d.telemetry.bed_temper.toFixed(1)}°C / ${d.telemetry.chamber_temper.toFixed(1)}°C`;

      const visEl = document.getElementById('bed_visible');
      if (d.bed_clear.bed_visible === true) { visEl.textContent = 'IN VIEW'; visEl.className = 'badge ok'; }
      else if (d.bed_clear.bed_visible === false) { visEl.textContent = 'OUT OF VIEW (TOO LOW)'; visEl.className = 'badge warn'; }
      else { visEl.textContent = 'UNKNOWN'; visEl.className = 'badge'; }

      const bedEl = document.getElementById('bed_clear');
      const pct = ((d.bed_clear.changed_ratio || 0) * 100).toFixed(1);
      if (d.bed_clear.bed_visible === false) { bedEl.textContent = `UNKNOWN (BACK WALL ${pct}%)`; bedEl.className = 'badge warn'; }
      else if (d.bed_clear.is_clear === true) { bedEl.textContent = `CLEAR (${pct}%)`; bedEl.className = 'badge ok'; }
      else if (d.bed_clear.is_clear === false) { bedEl.textContent = `OCCUPIED (${pct}%)`; bedEl.className = 'badge warn'; }
      else { bedEl.textContent = 'UNCALIBRATED'; bedEl.className = 'badge'; }

      if (d.bed_diff_threshold !== undefined) {
        const tp = (d.bed_diff_threshold * 100).toFixed(1);
        document.getElementById('thresh-val').textContent = tp + '%';
        document.getElementById('thresh-slider').value = tp;
      }

      const readyEl = document.getElementById('ready');
      readyEl.textContent = d.ready_to_remove ? 'YES' : 'NO';
      readyEl.className = d.ready_to_remove ? 'badge ok' : 'badge';

      const spEl = document.getElementById('spaghetti');
      spEl.textContent = `${d.spaghetti.stage.toUpperCase()} (${(d.spaghetti.rolling_avg * 100).toFixed(0)}%)`;
      spEl.className = 'badge ' + (d.spaghetti.stage === 'pause' ? 'bad' : d.spaghetti.stage === 'warn' ? 'warn' : 'ok');

      if (!picking) {
        document.getElementById('cam').src = '/api/snapshot.jpg?t=' + Date.now();
      }
    }
    async function postAction(url) {
      const r = await fetch(url, { method: 'POST' });
      const d = await r.json();
      document.getElementById('action-msg').textContent = JSON.stringify(d);
      refresh();
    }
    refresh();
    setInterval(refresh, 4000);
  </script>
</body>
</html>
"""


def create_app(service: "MonitorService") -> FastAPI:
    app = FastAPI(title="pi-link Monitor", version="0.1.0")

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return DASHBOARD_HTML

    @app.get("/api/status")
    def get_status() -> dict:
        return service.get_status_dict()

    @app.get("/api/snapshot.jpg")
    def get_snapshot() -> Response:
        jpeg = service.latest_snapshot_jpeg
        if not jpeg:
            raise HTTPException(status_code=404, detail="No camera snapshot available yet")
        return Response(content=jpeg, media_type="image/jpeg")

    @app.post("/api/bed-polygon")
    def set_bed_polygon(req: BedPolygonRequest) -> dict:
        try:
            service.update_bed_polygon(req.points)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"ok": True, "message": "Saved 4-corner bed polygon", "points": req.points}

    @app.post("/api/bed-threshold")
    def set_bed_threshold(req: BedThresholdRequest) -> dict:
        service.update_bed_threshold(req.threshold)
        return {"ok": True, "threshold": service.bed_detector.diff_threshold}

    @app.post("/api/calibrate")
    def calibrate_bed() -> dict:
        ok, msg = service.calibrate_empty_bed()
        if not ok:
            raise HTTPException(status_code=503, detail=msg)
        return {"ok": True, "message": msg}

    @app.post("/api/calibrate-back-wall")
    def calibrate_back_wall() -> dict:
        ok, msg = service.calibrate_back_wall()
        if not ok:
            raise HTTPException(status_code=503, detail=msg)
        return {"ok": True, "message": msg}

    @app.post("/api/check-bed")
    def check_bed_now() -> dict:
        res = service.run_bed_clear_check(force=True)
        return res.__dict__

    @app.post("/api/pause")
    def pause_print() -> dict:
        service.p1s.pause_print()
        return {"ok": True, "message": "Pause command sent to P1S"}

    @app.websocket("/ws")
    async def websocket_status(ws: WebSocket) -> None:
        await ws.accept()
        try:
            while True:
                await ws.send_json(service.get_status_dict())
                await asyncio.sleep(2.0)
        except WebSocketDisconnect:
            return

    return app
