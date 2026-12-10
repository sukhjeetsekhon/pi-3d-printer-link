"""FastAPI dashboard, REST API, print queue UI, and WebSocket server for pi-link-monitor."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

if TYPE_CHECKING:
    from .app import MonitorService


class MoveJobRequest(BaseModel):
    direction: str


DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>pi-link Monitor &amp; Queue | Bambu P1S</title>
  <style>
    :root { --bg: #0f172a; --card: #1e293b; --text: #f8fafc; --muted: #94a3b8; --ok: #22c55e; --warn: #f59e0b; --bad: #ef4444; --accent: #38bdf8; }
    body { margin: 0; font-family: system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--text); padding: 20px; }
    .container { max-width: 1050px; margin: 0 auto; display: grid; gap: 16px; }
    .wrap { display: grid; gap: 16px; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); }
    .card { background: var(--card); border-radius: 12px; padding: 16px; box-shadow: 0 4px 20px rgba(0,0,0,0.25); }
    h1 { margin: 0; font-size: 1.4rem; }
    h2 { margin: 0 0 12px; font-size: 1.05rem; color: var(--accent); }
    .row { display: flex; justify-content: space-between; align-items: center; padding: 6px 0; border-bottom: 1px solid rgba(255,255,255,0.06); }
    .badge { padding: 2px 10px; border-radius: 999px; font-weight: 600; font-size: 0.85rem; background: #334155; }
    .ok { background: rgba(34,197,94,0.2); color: var(--ok); }
    .warn { background: rgba(245,158,11,0.2); color: var(--warn); }
    .bad { background: rgba(239,68,68,0.2); color: var(--bad); }
    img { width: 100%; display: block; border-radius: 8px; background: #020617; min-height: 180px; object-fit: cover; }
    .btns { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 12px; }
    button { border: 0; border-radius: 8px; padding: 9px 13px; font-weight: 600; cursor: pointer; background: var(--accent); color: #0f172a; }
    button.ok-btn { background: var(--ok); color: #052e16; }
    button.danger { background: var(--bad); color: white; }
    button.secondary { background: #334155; color: var(--text); padding: 5px 9px; font-size: 0.8rem; }
    button:disabled { opacity: 0.45; cursor: not-allowed; }
    .muted { color: var(--muted); font-size: 0.85rem; margin-top: 8px; }
    .dropzone { border: 2px dashed #475569; border-radius: 10px; padding: 14px; text-align: center; cursor: pointer; margin: 10px 0; }
    .dropzone.drag { border-color: var(--accent); background: rgba(56,189,248,0.08); }
    input[type=text], input[type=number] { background: #0f172a; color: var(--text); border: 1px solid #334155; border-radius: 8px; padding: 9px 12px; width: 220px; }
    input[type=number] { width: 65px; }
    .opts { display: flex; gap: 14px; flex-wrap: wrap; align-items: center; margin-top: 10px; font-size: 0.9rem; color: var(--muted); }
    .opts label { display: inline-flex; align-items: center; gap: 6px; cursor: pointer; }
    table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 0.9rem; }
    th, td { text-align: left; padding: 8px 6px; border-bottom: 1px solid rgba(255,255,255,0.07); }
    th { color: var(--muted); font-weight: 600; }
  </style>
</head>
<body>
  <div class="container">
    <h1>pi-link Monitor &amp; Print Queue &mdash; Bambu P1S</h1>
    <div class="wrap">
      <div class="card">
        <h2>Chamber Camera</h2>
        <img id="cam" src="/api/snapshot.jpg" alt="P1S Camera Snapshot" />
        <div class="btns">
          <button id="confirm-clear-btn" class="ok-btn" onclick="confirmClear()">Bed Cleared &mdash; Start Next</button>
          <button class="danger" onclick="postAction('/api/pause')">Pause Print</button>
        </div>
        <div id="action-msg" class="muted"></div>
      </div>
      <div class="card">
        <h2>Automation Status</h2>
        <div class="row"><span>Printer State</span><span id="state" class="badge">...</span></div>
        <div class="row"><span>Progress</span><span id="progress">0%</span></div>
        <div class="row"><span>Nozzle / Bed / Chamber</span><span id="temps">-</span></div>
        <div class="row"><span>Ready to Remove</span><span id="ready" class="badge">...</span></div>
        <div class="row"><span>Spaghetti Detector</span><span id="spaghetti" class="badge">...</span></div>
      </div>
    </div>

    <div class="card">
      <h2>Print Queue</h2>
      <form id="upload-form" onsubmit="uploadJob(event)">
        <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;">
          <input id="user-name" type="text" placeholder="Your name (e.g. Sukhjeet)" required />
          <input id="file-input" type="file" accept=".3mf,.gcode,.gcode.3mf" required />
          <button type="submit">Add to Queue</button>
        </div>
        <div class="opts">
          <label><input id="opt-ams" type="checkbox" checked /> Use AMS</label>
          <label><input id="opt-abl" type="checkbox" checked /> Bed Leveling</label>
          <label><input id="opt-tl" type="checkbox" /> Timelapse</label>
          <label><input id="opt-flow" type="checkbox" /> Flow Calibration</label>
          <label><input id="opt-vib" type="checkbox" /> Vibration Calibration</label>
          <label>Plate <input id="opt-plate" type="number" min="1" max="20" value="1" /></label>
        </div>
        <div id="dropzone" class="dropzone">Drag &amp; drop a <code>.gcode.3mf</code> file here, or choose above</div>
      </form>
      <table>
        <thead>
          <tr><th>#</th><th>User</th><th>File</th><th>Options</th><th>Status</th><th>Actions</th></tr>
        </thead>
        <tbody id="queue-body"></tbody>
      </table>
    </div>
  </div>
  <script>
    const dz = document.getElementById('dropzone');
    const fi = document.getElementById('file-input');
    dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('drag'); });
    dz.addEventListener('dragleave', () => dz.classList.remove('drag'));
    dz.addEventListener('drop', (e) => {
      e.preventDefault();
      dz.classList.remove('drag');
      if (e.dataTransfer.files.length) {
        fi.files = e.dataTransfer.files;
        dz.textContent = 'Selected: ' + e.dataTransfer.files[0].name;
      }
    });

    async function uploadJob(ev) {
      ev.preventDefault();
      const fd = new FormData();
      fd.append('submitted_by', document.getElementById('user-name').value);
      fd.append('use_ams', document.getElementById('opt-ams').checked);
      fd.append('bed_leveling', document.getElementById('opt-abl').checked);
      fd.append('timelapse', document.getElementById('opt-tl').checked);
      fd.append('flow_cali', document.getElementById('opt-flow').checked);
      fd.append('vibration_cali', document.getElementById('opt-vib').checked);
      fd.append('plate', document.getElementById('opt-plate').value || '1');
      fd.append('file', fi.files[0]);
      document.getElementById('action-msg').textContent = 'Uploading to queue...';
      const r = await fetch('/api/queue/upload', { method: 'POST', body: fd });
      const d = await r.json();
      document.getElementById('action-msg').textContent = r.ok ? `Queued: ${d.job.filename}` : (d.detail || 'Upload failed');
      fi.value = '';
      dz.textContent = 'Drag & drop a .gcode.3mf file here, or choose above';
      refresh();
    }

    async function confirmClear() {
      document.getElementById('action-msg').textContent = 'Uploading next job to P1S and starting print...';
      const r = await fetch('/api/queue/confirm-clear', { method: 'POST' });
      const d = await r.json();
      document.getElementById('action-msg').textContent = d.message || d.detail || JSON.stringify(d);
      refresh();
    }

    async function moveJob(id, direction) {
      await fetch(`/api/queue/${id}/move`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ direction }),
      });
      refresh();
    }

    async function deleteJob(id, force=false) {
      await fetch(`/api/queue/${id}?force=${force ? 'true' : 'false'}`, { method: 'DELETE' });
      refresh();
    }

    async function refresh() {
      const r = await fetch('/api/status');
      const d = await r.json();
      document.getElementById('state').textContent = d.telemetry.gcode_state;
      document.getElementById('progress').textContent = d.telemetry.mc_percent + '%';
      document.getElementById('temps').textContent =
        `${d.telemetry.nozzle_temper.toFixed(1)}°C / ${d.telemetry.bed_temper.toFixed(1)}°C / ${d.telemetry.chamber_temper.toFixed(1)}°C`;

      const readyEl = document.getElementById('ready');
      readyEl.textContent = d.ready_to_remove ? 'YES' : 'NO';
      readyEl.className = d.ready_to_remove ? 'badge ok' : 'badge';

      const spEl = document.getElementById('spaghetti');
      spEl.textContent = `${d.spaghetti.stage.toUpperCase()} (${(d.spaghetti.rolling_avg * 100).toFixed(0)}%)`;
      spEl.className = 'badge ' + (d.spaghetti.stage === 'pause' ? 'bad' : d.spaghetti.stage === 'warn' ? 'warn' : 'ok');

      document.getElementById('confirm-clear-btn').disabled = !d.can_start_next;

      const tbody = document.getElementById('queue-body');
      tbody.innerHTML = (d.queue || []).map((j, idx) => {
        const cls = j.status === 'printing' ? 'ok' : j.status === 'failed' ? 'bad' : j.status === 'queued' ? 'warn' : '';
        const controls = j.status === 'queued'
          ? `<button class="secondary" onclick="moveJob(${j.id},'up')">▲</button>
             <button class="secondary" onclick="moveJob(${j.id},'down')">▼</button>
             <button class="secondary" onclick="deleteJob(${j.id})">✕</button>`
          : `<button class="secondary" onclick="deleteJob(${j.id}, true)">✕</button>`;
        const optsList = [`P${j.plate || 1}`];
        if (j.use_ams) optsList.push('AMS');
        if (j.bed_leveling) optsList.push('ABL');
        if (j.timelapse) optsList.push('Timelapse');
        if (j.flow_cali) optsList.push('Flow');
        if (j.vibration_cali) optsList.push('Vib');
        return `<tr><td>${idx + 1}</td><td>${j.submitted_by}</td><td>${j.filename}</td><td class="muted">${optsList.join(' · ')}</td><td><span class="badge ${cls}">${j.status}</span></td><td>${controls}</td></tr>`;
      }).join('') || '<tr><td colspan="6" class="muted">Queue is empty</td></tr>';

      document.getElementById('cam').src = '/api/snapshot.jpg?t=' + Date.now();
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

    @app.post("/api/pause")
    def pause_print() -> dict:
        service.p1s.pause_print()
        return {"ok": True, "message": "Pause command sent to P1S"}

    @app.post("/api/queue/upload")
    async def upload_queue_job(
        submitted_by: str = Form(...),
        use_ams: bool = Form(True),
        bed_leveling: bool = Form(True),
        flow_cali: bool = Form(False),
        vibration_cali: bool = Form(False),
        timelapse: bool = Form(False),
        plate: int = Form(1),
        file: UploadFile = File(...),
    ) -> dict:
        if not file.filename:
            raise HTTPException(status_code=400, detail="Missing filename")
        content = await file.read()
        if not content:
            raise HTTPException(status_code=400, detail="Uploaded file is empty")
        job = service.queue.enqueue(
            submitted_by,
            file.filename,
            content,
            use_ams=use_ams,
            bed_leveling=bed_leveling,
            flow_cali=flow_cali,
            vibration_cali=vibration_cali,
            timelapse=timelapse,
            plate=plate,
        )
        service._publish_queue_status()
        return {"ok": True, "job": job}

    @app.post("/api/queue/confirm-clear")
    def confirm_bed_clear() -> dict:
        ok, msg = service.confirm_bed_clear_and_start_next()
        if not ok:
            raise HTTPException(status_code=409, detail=msg)
        return {"ok": True, "message": msg}

    @app.post("/api/queue/{job_id}/move")
    def move_queue_job(job_id: int, req: MoveJobRequest) -> dict:
        ok = service.queue.move_job(job_id, req.direction)
        if not ok:
            raise HTTPException(status_code=400, detail="Cannot move job")
        service._publish_queue_status()
        return {"ok": True}

    @app.delete("/api/queue/{job_id}")
    def delete_queue_job(job_id: int, force: bool = False) -> dict:
        ok = service.queue.delete_job(job_id, force=force)
        if not ok:
            raise HTTPException(status_code=400, detail="Cannot delete job")
        service._publish_queue_status()
        return {"ok": True}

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
