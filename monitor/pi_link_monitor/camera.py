"""Camera frame grabber supporting Bambu P1S port 6000 TLS stream and USB/RTSP."""

from __future__ import annotations

import logging
import socket
import ssl
import struct
from typing import Optional

import cv2
import numpy as np

logger = logging.getLogger(__name__)


def _recv_exact(sock: ssl.SSLSocket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("Camera socket closed mid-frame")
        buf.extend(chunk)
    return bytes(buf)


def grab_bambu_camera_frame(
    printer_ip: str,
    access_code: str,
    port: int = 6000,
    timeout_s: float = 8.0,
) -> Optional[np.ndarray]:
    """Connects to the P1S chamber camera (port 6000), grabs one JPEG frame, and decodes it."""
    if not printer_ip or not access_code:
        return None

    auth_pkt = (
        struct.pack("<IIII", 0x40, 0x3000, 0, 0)
        + b"bblp".ljust(32, b"\x00")
        + access_code.encode("utf-8")[:32].ljust(32, b"\x00")
    )

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    try:
        with socket.create_connection((printer_ip, port), timeout=timeout_s) as raw_sock:
            with ctx.wrap_socket(raw_sock) as tls_sock:
                tls_sock.settimeout(timeout_s)
                tls_sock.sendall(auth_pkt)

                for _ in range(5):
                    header = _recv_exact(tls_sock, 16)
                    payload_size = struct.unpack("<I", header[0:4])[0]
                    if payload_size == 0 or payload_size > 4_000_000:
                        continue
                    jpeg_bytes = _recv_exact(tls_sock, payload_size)
                    arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
                    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                    if frame is not None:
                        return frame
    except Exception as exc:
        logger.debug("Bambu camera grab failed: %s", exc)
    return None


def grab_opencv_camera_frame(source: str) -> Optional[np.ndarray]:
    """Grabs a frame from a USB camera ('usb:0') or RTSP/HTTP stream URL."""
    src: int | str = int(source.split(":", 1)[1]) if source.startswith("usb:") else source
    cap = cv2.VideoCapture(src)
    try:
        if not cap.isOpened():
            return None
        ok, frame = cap.read()
        return frame if ok else None
    finally:
        cap.release()


def grab_frame(camera_source: str, printer_ip: str, access_code: str) -> Optional[np.ndarray]:
    if camera_source == "bambu":
        return grab_bambu_camera_frame(printer_ip, access_code)
    return grab_opencv_camera_frame(camera_source)
