"""Configuration management for pi-link-monitor."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional
from pydantic import BaseModel, Field


DEFAULT_CONFIG_PATH = Path(os.environ.get("PI_LINK_MONITOR_CONFIG", "/etc/pi-link/monitor.json"))
DEFAULT_DATA_DIR = Path(os.environ.get("PI_LINK_MONITOR_DATA", "/var/lib/pi-link-monitor"))


class MonitorConfig(BaseModel):
    # Bambu Lab P1S connection
    printer_ip: str = "192.168.4.130"
    printer_serial: str = ""
    access_code: str = ""
    camera_source: str = "bambu"  # "bambu" (port 6000) or "usb:0" / RTSP URL

    # Local Mosquitto MQTT broker for lab automations
    local_mqtt_host: str = "127.0.0.1"
    local_mqtt_port: int = 1883
    local_mqtt_prefix: str = "lab/p1s"

    # Web dashboard & API
    web_host: str = "0.0.0.0"
    web_port: int = 8080

    # Ready-to-remove & bed-clear detection
    bed_cool_temp_c: float = 32.0
    bed_check_interval_s: float = 30.0
    bed_roi: tuple[float, float, float, float] = (0.15, 0.32, 0.85, 0.90)
    # 4 normalized [x, y] corners (TL, TR, BR, BL) for angled P1S camera perspective warp
    bed_polygon: Optional[list[tuple[float, float]]] = None
    bed_diff_threshold: float = 0.015
    pulse_light_for_bed_check: bool = True

    # Spaghetti / failure detection (local ONNX)
    onnx_model_path: str = str(DEFAULT_DATA_DIR / "models" / "spaghetti.onnx")
    spaghetti_check_interval_s: float = 8.0
    spaghetti_window_size: int = 5
    spaghetti_warn_threshold: float = 0.55
    spaghetti_pause_threshold: float = 0.80
    alert_cooldown_s: float = 180.0

    # Storage & notifications
    reference_image_path: str = str(DEFAULT_DATA_DIR / "empty_bed.jpg")
    back_wall_image_path: str = str(DEFAULT_DATA_DIR / "back_wall.jpg")
    discord_webhook_url: Optional[str] = None
    ntfy_url: Optional[str] = None
    generic_webhook_url: Optional[str] = None

    @classmethod
    def load(cls, path: Path = DEFAULT_CONFIG_PATH) -> "MonitorConfig":
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls(**data)
        return cls()

    def save(self, path: Path = DEFAULT_CONFIG_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2), encoding="utf-8")
