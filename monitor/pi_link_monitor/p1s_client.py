"""Bambu Lab P1S MQTTS (port 8883) telemetry and control client."""

from __future__ import annotations

import json
import logging
import ssl
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

import paho.mqtt.client as mqtt

logger = logging.getLogger(__name__)


@dataclass
class PrinterTelemetry:
    gcode_state: str = "UNKNOWN"  # IDLE, RUNNING, PAUSE, FINISH, FAILED
    mc_percent: int = 0
    mc_remaining_time: int = 0
    nozzle_temper: float = 0.0
    bed_temper: float = 0.0
    chamber_temper: float = 0.0
    chamber_light_on: bool = False
    subtask_name: str = ""
    last_update_ts: float = 0.0

    def is_ready_to_remove(self, cool_temp_c: float = 32.0) -> bool:
        return self.gcode_state == "FINISH" and self.bed_temper <= cool_temp_c


class P1SMqttClient:
    """Connects to the Bambu P1S local MQTTS broker on port 8883."""

    def __init__(
        self,
        printer_ip: str,
        serial: str,
        access_code: str,
        on_update: Optional[Callable[[PrinterTelemetry], None]] = None,
    ) -> None:
        self.printer_ip = printer_ip
        self.serial = serial
        self.access_code = access_code
        self.on_update = on_update
        self.telemetry = PrinterTelemetry()
        self._lock = threading.Lock()
        self._seq_id = 1
        self._connected = False

        self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self._client.username_pw_set("bblp", self.access_code)

        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        self._client.tls_set_context(ctx)

        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message

    @property
    def connected(self) -> bool:
        return self._connected

    def start(self) -> None:
        if not self.printer_ip or not self.serial or not self.access_code:
            logger.warning("P1S MQTT credentials incomplete; telemetry client not started.")
            return
        self._client.connect_async(self.printer_ip, 8883, keepalive=30)
        self._client.loop_start()

    def stop(self) -> None:
        try:
            self._client.loop_stop()
            self._client.disconnect()
        except Exception:
            pass

    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        if reason_code == 0:
            self._connected = True
            topic = f"device/{self.serial}/report"
            client.subscribe(topic)
            logger.info("Connected to P1S MQTTS (%s), subscribed to %s", self.printer_ip, topic)
            self.request_push_all()
        else:
            logger.error("Failed to connect to P1S MQTTS: %s", reason_code)

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties=None) -> None:
        self._connected = False
        logger.warning("Disconnected from P1S MQTTS (%s)", reason_code)

    def _on_message(self, client, userdata, msg) -> None:
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except Exception:
            return

        print_data = payload.get("print")
        if not isinstance(print_data, dict):
            return

        with self._lock:
            t = self.telemetry
            if "gcode_state" in print_data:
                t.gcode_state = str(print_data["gcode_state"])
            if "mc_percent" in print_data:
                t.mc_percent = int(print_data["mc_percent"])
            if "mc_remaining_time" in print_data:
                t.mc_remaining_time = int(print_data["mc_remaining_time"])
            if "nozzle_temper" in print_data:
                t.nozzle_temper = float(print_data["nozzle_temper"])
            if "bed_temper" in print_data:
                t.bed_temper = float(print_data["bed_temper"])
            if "chamber_temper" in print_data:
                t.chamber_temper = float(print_data["chamber_temper"])
            if "subtask_name" in print_data:
                t.subtask_name = str(print_data["subtask_name"])
            lights = print_data.get("lights_report")
            if isinstance(lights, list):
                for item in lights:
                    if item.get("node") == "chamber_light":
                        t.chamber_light_on = item.get("mode") == "on"
            t.last_update_ts = time.time()
            snapshot = PrinterTelemetry(**t.__dict__)

        if self.on_update:
            self.on_update(snapshot)

    def _publish_cmd(self, body: dict) -> None:
        if not self._connected:
            logger.warning("Cannot send P1S command; MQTT not connected.")
            return
        topic = f"device/{self.serial}/request"
        self._client.publish(topic, json.dumps(body))

    def request_push_all(self) -> None:
        self._seq_id += 1
        self._publish_cmd({"pushing": {"sequence_id": str(self._seq_id), "command": "pushall"}})

    def set_chamber_light(self, on: bool) -> None:
        self._seq_id += 1
        self._publish_cmd({
            "system": {
                "sequence_id": str(self._seq_id),
                "command": "ledctrl",
                "led_node": "chamber_light",
                "led_mode": "on" if on else "off",
                "led_on_time": 500,
                "led_off_time": 500,
                "loop_times": 1,
                "interval_time": 1000,
            }
        })

    def pause_print(self) -> None:
        self._seq_id += 1
        logger.warning("Sending PAUSE command to Bambu P1S!")
        self._publish_cmd({"print": {"sequence_id": str(self._seq_id), "command": "pause"}})

    def start_print(
        self,
        remote_filename: str,
        plate: int = 1,
        use_ams: bool = True,
        bed_leveling: bool = True,
        flow_cali: bool = False,
        vibration_cali: bool = False,
        timelapse: bool = False,
    ) -> None:
        """Starts a .gcode.3mf file already uploaded to the P1S SD card root (requires Developer Mode)."""
        self._seq_id += 1
        logger.info("Starting queued print on Bambu P1S: %s (plate %d)", remote_filename, plate)
        self._publish_cmd({
            "print": {
                "sequence_id": str(self._seq_id),
                "command": "project_file",
                "param": f"Metadata/plate_{plate}.gcode",
                "subtask_name": remote_filename,
                "url": f"ftp:///{remote_filename}",
                "use_ams": use_ams,
                "bed_leveling": bed_leveling,
                "flow_cali": flow_cali,
                "vibration_cali": vibration_cali,
                "layer_inspect": False,
                "timelapse": timelapse,
            }
        })
