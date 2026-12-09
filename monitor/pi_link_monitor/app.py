"""Main orchestrator service tying P1S MQTTS, camera vision, and automation bus together."""

from __future__ import annotations

import logging
import threading
import time
from typing import Optional

import cv2
import numpy as np
import uvicorn

from .camera import grab_frame
from .config import DEFAULT_CONFIG_PATH, MonitorConfig
from .events import EventBus
from .p1s_client import P1SMqttClient, PrinterTelemetry
from .vision.spaghetti import SpaghettiDetector, SpaghettiResult
from .web import create_app

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("pi_link_monitor")


class MonitorService:
    """Coordinates P1S telemetry, spaghetti detection, MQTT publishing, and alerts."""

    def __init__(self, config: MonitorConfig) -> None:
        self.config = config
        self.events = EventBus(config)
        self.p1s = P1SMqttClient(
            printer_ip=config.printer_ip,
            serial=config.printer_serial,
            access_code=config.access_code,
            on_update=self._on_telemetry_update,
        )
        self.spaghetti_detector = SpaghettiDetector(
            model_path=config.onnx_model_path,
            window_size=config.spaghetti_window_size,
            warn_threshold=config.spaghetti_warn_threshold,
            pause_threshold=config.spaghetti_pause_threshold,
        )

        self.latest_snapshot_jpeg: Optional[bytes] = None
        self.last_spaghetti_result = SpaghettiResult(
            score=0.0,
            rolling_avg=0.0,
            stage="ok",
            model_loaded=self.spaghetti_detector.model_loaded,
        )
        self._prev_ready_to_remove = False
        self._prev_state = "UNKNOWN"
        self._stop_event = threading.Event()
        self._worker: Optional[threading.Thread] = None

    def _on_telemetry_update(self, t: PrinterTelemetry) -> None:
        ready = t.is_ready_to_remove(self.config.bed_cool_temp_c)
        self.events.publish_state("state", t.gcode_state)
        self.events.publish_state("ready_to_remove", ready)
        self.events.publish_state(
            "temps",
            {
                "nozzle": t.nozzle_temper,
                "bed": t.bed_temper,
                "chamber": t.chamber_temper,
                "progress": t.mc_percent,
            },
        )

        if t.gcode_state == "RUNNING" and self._prev_state != "RUNNING":
            self.spaghetti_detector.reset()
        self._prev_state = t.gcode_state

        if ready and not self._prev_ready_to_remove:
            self.events.notify(
                "ready_to_remove",
                "Print Ready to Remove",
                f"{t.subtask_name or 'Print'} finished and bed cooled to {t.bed_temper:.1f}°C.",
                self.latest_snapshot_jpeg,
                {"bed_temper": t.bed_temper},
            )
        self._prev_ready_to_remove = ready

    def _capture_frame(self) -> Optional[np.ndarray]:
        frame = grab_frame(self.config.camera_source, self.config.printer_ip, self.config.access_code)
        if frame is not None:
            ok, buf = cv2.imencode(".jpg", frame)
            if ok:
                self.latest_snapshot_jpeg = buf.tobytes()
        return frame

    def _loop(self) -> None:
        last_spaghetti_ts = 0.0
        last_snapshot_ts = 0.0
        while not self._stop_event.is_set():
            now = time.time()
            state = self.p1s.telemetry.gcode_state

            if state == "RUNNING" and now - last_spaghetti_ts >= self.config.spaghetti_check_interval_s:
                last_spaghetti_ts = now
                last_snapshot_ts = now
                frame = self._capture_frame()
                if frame is not None:
                    res = self.spaghetti_detector.check(frame)
                    self.last_spaghetti_result = res
                    self.events.publish_state("spaghetti", res.__dict__)
                    if res.stage == "warn":
                        self.events.notify(
                            "spaghetti_warn",
                            "Possible Print Failure (Warning)",
                            f"Spaghetti confidence reached {res.rolling_avg:.0%}. Inspect stream.",
                            self.latest_snapshot_jpeg,
                            res.__dict__,
                        )
                    elif res.stage == "pause":
                        self.p1s.pause_print()
                        self.events.notify(
                            "spaghetti_pause",
                            "Print Auto-Paused (Spaghetti Detected)",
                            f"Spaghetti confidence reached {res.rolling_avg:.0%}. Sent PAUSE to P1S.",
                            self.latest_snapshot_jpeg,
                            res.__dict__,
                        )
            elif now - last_snapshot_ts >= 10.0:
                last_snapshot_ts = now
                self._capture_frame()

            self._stop_event.wait(1.0)

    def start(self) -> None:
        self.events.start()
        self.p1s.start()
        self._worker = threading.Thread(target=self._loop, daemon=True)
        self._worker.start()

    def stop(self) -> None:
        self._stop_event.set()
        self.p1s.stop()
        self.events.stop()

    def get_status_dict(self) -> dict:
        t = self.p1s.telemetry
        return {
            "mqtt_connected": self.p1s.connected,
            "telemetry": t.__dict__,
            "ready_to_remove": t.is_ready_to_remove(self.config.bed_cool_temp_c),
            "spaghetti": self.last_spaghetti_result.__dict__,
        }


def main() -> None:
    cfg = MonitorConfig.load(DEFAULT_CONFIG_PATH)
    service = MonitorService(cfg)
    app = create_app(service)
    service.start()
    try:
        uvicorn.run(app, host=cfg.web_host, port=cfg.web_port, log_level="info")
    finally:
        service.stop()


if __name__ == "__main__":
    main()
