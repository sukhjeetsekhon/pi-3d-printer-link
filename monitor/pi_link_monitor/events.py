"""Automation event bus: local Mosquitto MQTT publisher + Discord/ntfy/webhook alerts."""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable, Optional

import paho.mqtt.client as mqtt
import requests

from .config import MonitorConfig

logger = logging.getLogger(__name__)


class EventBus:
    """Publishes retained states to local Mosquitto and dispatches push notifications."""

    def __init__(self, config: MonitorConfig, on_confirm_clear: Optional[Callable[[], None]] = None) -> None:
        self.config = config
        self.on_confirm_clear = on_confirm_clear
        self._last_alert_ts: dict[str, float] = {}
        self._mqtt = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self._mqtt_connected = False

        self._mqtt.on_connect = self._on_connect
        self._mqtt.on_disconnect = self._on_disconnect
        self._mqtt.on_message = self._on_message

    def start(self) -> None:
        try:
            self._mqtt.connect_async(self.config.local_mqtt_host, self.config.local_mqtt_port, keepalive=30)
            self._mqtt.loop_start()
        except Exception as exc:
            logger.warning("Could not start local MQTT publisher: %s", exc)

    def stop(self) -> None:
        try:
            self._mqtt.loop_stop()
            self._mqtt.disconnect()
        except Exception:
            pass

    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        self._mqtt_connected = reason_code == 0
        if self._mqtt_connected:
            logger.info("Connected to local MQTT broker (%s:%s)", self.config.local_mqtt_host, self.config.local_mqtt_port)
            confirm_topic = f"{self.config.local_mqtt_prefix.rstrip('/')}/queue/confirm_clear"
            client.subscribe(confirm_topic)

    def _on_message(self, client, userdata, msg) -> None:
        payload = msg.payload.decode("utf-8", errors="ignore").strip().lower()
        if payload in ("1", "true", "yes", "confirm", "start") and self.on_confirm_clear:
            logger.info("Received MQTT confirm_clear trigger on %s", msg.topic)
            self.on_confirm_clear()

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties=None) -> None:
        self._mqtt_connected = False

    def publish_state(self, subtopic: str, payload: Any, retain: bool = True) -> None:
        if not self._mqtt_connected:
            return
        topic = f"{self.config.local_mqtt_prefix.rstrip('/')}/{subtopic.lstrip('/')}"
        if isinstance(payload, (dict, list)):
            body = json.dumps(payload)
        elif isinstance(payload, bool):
            body = "true" if payload else "false"
        else:
            body = str(payload)
        self._mqtt.publish(topic, body, retain=retain)

    def notify(
        self,
        event_key: str,
        title: str,
        message: str,
        snapshot_jpeg: Optional[bytes] = None,
        extra: Optional[dict[str, Any]] = None,
    ) -> None:
        now = time.time()
        last = self._last_alert_ts.get(event_key, 0.0)
        if now - last < self.config.alert_cooldown_s:
            return
        self._last_alert_ts[event_key] = now

        if self.config.discord_webhook_url:
            self._send_discord(title, message, snapshot_jpeg)
        if self.config.ntfy_url:
            self._send_ntfy(title, message, snapshot_jpeg)
        if self.config.generic_webhook_url:
            self._send_webhook(event_key, title, message, extra or {})

    def _send_discord(self, title: str, message: str, snapshot_jpeg: Optional[bytes]) -> None:
        try:
            payload = {"content": f"**{title}**\n{message}"}
            if snapshot_jpeg:
                requests.post(
                    self.config.discord_webhook_url,
                    data={"payload_json": json.dumps(payload)},
                    files={"file": ("snapshot.jpg", snapshot_jpeg, "image/jpeg")},
                    timeout=10,
                )
            else:
                requests.post(self.config.discord_webhook_url, json=payload, timeout=10)
        except Exception as exc:
            logger.warning("Discord webhook failed: %s", exc)

    def _send_ntfy(self, title: str, message: str, snapshot_jpeg: Optional[bytes]) -> None:
        try:
            headers = {"Title": title}
            if snapshot_jpeg:
                headers["Filename"] = "snapshot.jpg"
                requests.put(self.config.ntfy_url, data=snapshot_jpeg, headers=headers, timeout=10)
            else:
                requests.post(self.config.ntfy_url, data=message.encode("utf-8"), headers=headers, timeout=10)
        except Exception as exc:
            logger.warning("ntfy push failed: %s", exc)

    def _send_webhook(self, event_key: str, title: str, message: str, extra: dict[str, Any]) -> None:
        try:
            requests.post(
                self.config.generic_webhook_url,
                json={"event": event_key, "title": title, "message": message, "data": extra},
                timeout=10,
            )
        except Exception as exc:
            logger.warning("Generic webhook failed: %s", exc)
