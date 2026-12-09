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
from .vision.bed_clear import BedClearDetector, BedClearResult
from .vision.spaghetti import SpaghettiDetector, SpaghettiResult
from .web import create_app

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("pi_link_monitor")


class MonitorService:
    """Coordinates P1S telemetry, periodic vision checks, MQTT publishing, and alerts."""

    def __init__(self, config: MonitorConfig) -> None:
        self.config = config
        self.events = EventBus(config)
        self.p1s = P1SMqttClient(
            printer_ip=config.printer_ip,
            serial=config.printer_serial,
            access_code=config.access_code,
            on_update=self._on_telemetry_update,
        )
        self.bed_detector = BedClearDetector(
            reference_path=config.reference_image_path,
            back_wall_path=config.back_wall_image_path,
            roi=config.bed_roi,
            polygon=config.bed_polygon,
            diff_threshold=config.bed_diff_threshold,
        )
        self.spaghetti_detector = SpaghettiDetector(
            model_path=config.onnx_model_path,
            window_size=config.spaghetti_window_size,
            warn_threshold=config.spaghetti_warn_threshold,
            pause_threshold=config.spaghetti_pause_threshold,
        )

        self.latest_snapshot_jpeg: Optional[bytes] = None
        self.last_bed_result = BedClearResult(
            is_clear=None,
            bed_visible=None,
            changed_ratio=0.0,
            calibrated=self.bed_detector.calibrated,
            back_wall_calibrated=self.bed_detector.back_wall_calibrated,
            message="Pending first check",
        )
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

    def _capture_frame(self, ensure_light: bool = False) -> Optional[np.ndarray]:
        toggled_light = False
        if ensure_light and self.config.pulse_light_for_bed_check and not self.p1s.telemetry.chamber_light_on:
            self.p1s.set_chamber_light(True)
            toggled_light = True
            time.sleep(2.0)

        try:
            frame = grab_frame(self.config.camera_source, self.config.printer_ip, self.config.access_code)
            if frame is not None:
                h, w = frame.shape[:2]
                poly = self.bed_detector.get_active_polygon()
                pts = np.array([[int(p[0] * w), int(p[1] * h)] for p in poly], dtype=np.int32)
                overlay = frame.copy()
                cv2.polylines(overlay, [pts], isClosed=True, color=(56, 189, 248), thickness=2)
                ok, buf = cv2.imencode(".jpg", overlay)
                if ok:
                    self.latest_snapshot_jpeg = buf.tobytes()
            return frame
        finally:
            if toggled_light:
                self.p1s.set_chamber_light(False)

    def calibrate_empty_bed(self) -> tuple[bool, str]:
        frame = self._capture_frame(ensure_light=True)
        if frame is None:
            return False, "Could not capture camera frame for calibration"
        self.bed_detector.calibrate(frame)
        self.last_bed_result = self.bed_detector.check(frame)
        self.events.publish_state("bed_visible", True)
        self.events.publish_state("bed_clear", bool(self.last_bed_result.is_clear))
        return True, f"Saved empty-bed reference to {self.config.reference_image_path}"

    def calibrate_back_wall(self) -> tuple[bool, str]:
        frame = self._capture_frame(ensure_light=True)
        if frame is None:
            return False, "Could not capture camera frame for back-wall calibration"
        self.bed_detector.calibrate_back_wall(frame)
        self.last_bed_result = self.bed_detector.check(frame)
        self.events.publish_state("bed_visible", False)
        self.events.publish_state("bed_clear", "unknown")
        return True, f"Saved back-wall reference to {self.config.back_wall_image_path}"

    def run_bed_clear_check(self, force: bool = False) -> BedClearResult:
        frame = self._capture_frame(ensure_light=force or self.p1s.telemetry.gcode_state in ("IDLE", "FINISH", "UNKNOWN"))
        if frame is None:
            return self.last_bed_result
        res = self.bed_detector.check(frame)
        self.last_bed_result = res
        if res.bed_visible is not None:
            self.events.publish_state("bed_visible", res.bed_visible)
        self.events.publish_state("bed_clear", "unknown" if res.is_clear is None else res.is_clear)
        return res

    def _loop(self) -> None:
        last_bed_ts = 0.0
        last_spaghetti_ts = 0.0
        while not self._stop_event.is_set():
            now = time.time()
            state = self.p1s.telemetry.gcode_state

            if state == "RUNNING" and now - last_spaghetti_ts >= self.config.spaghetti_check_interval_s:
                last_spaghetti_ts = now
                frame = self._capture_frame(ensure_light=False)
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

            elif state != "RUNNING" and now - last_bed_ts >= self.config.bed_check_interval_s:
                last_bed_ts = now
                self.run_bed_clear_check(force=False)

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

    def update_bed_polygon(self, points: list[tuple[float, float]]) -> None:
        self.bed_detector.set_polygon(points)
        self.config.bed_polygon = self.bed_detector.get_active_polygon()
        self.config.save(DEFAULT_CONFIG_PATH)

    def update_bed_threshold(self, threshold: float) -> None:
        clamped = max(0.002, min(0.50, float(threshold)))
        self.bed_detector.diff_threshold = clamped
        self.config.bed_diff_threshold = clamped
        self.config.save(DEFAULT_CONFIG_PATH)

    def get_status_dict(self) -> dict:
        t = self.p1s.telemetry
        return {
            "mqtt_connected": self.p1s.connected,
            "telemetry": t.__dict__,
            "ready_to_remove": t.is_ready_to_remove(self.config.bed_cool_temp_c),
            "bed_clear": self.last_bed_result.__dict__,
            "bed_polygon": self.bed_detector.get_active_polygon(),
            "bed_diff_threshold": self.bed_detector.diff_threshold,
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
