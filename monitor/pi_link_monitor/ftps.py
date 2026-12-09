"""Implicit FTPS (port 990) uploader for Bambu Lab P1S SD card."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def upload_3mf_to_printer(
    printer_ip: str,
    access_code: str,
    local_path: str | Path,
    remote_filename: str,
    timeout_s: float = 120.0,
) -> None:
    """Uploads a .gcode.3mf file to the P1S root SD card directory via implicit FTPS (990)."""
    remote = remote_filename.lstrip("/")
    curl_bin = shutil.which("curl")
    if not curl_bin:
        raise RuntimeError("curl is required for FTPS upload to the P1S (install with: sudo apt install -y curl)")

    cmd = [
        curl_bin,
        "-sS",
        "-k",
        "--ssl-reqd",
        "--connect-timeout",
        "10",
        "--max-time",
        str(int(timeout_s)),
        "--user",
        f"bblp:{access_code}",
        "-T",
        str(local_path),
        f"ftps://{printer_ip}:990/{remote}",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s + 5)
    if res.returncode != 0:
        err = (res.stderr or res.stdout or f"curl exited with code {res.returncode}").strip()
        raise RuntimeError(f"FTPS upload failed: {err}")
