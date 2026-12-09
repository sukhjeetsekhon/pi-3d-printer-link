"""Implicit FTPS (port 990) uploader for Bambu Lab P1S SD card."""

from __future__ import annotations

import ftplib
import socket
import ssl
from pathlib import Path


class ImplicitFTP_TLS(ftplib.FTP_TLS):
    """FTP_TLS subclass supporting implicit TLS on port 990 and TLS session reuse."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._sock = None

    @property
    def sock(self):
        return self._sock

    @sock.setter
    def sock(self, value) -> None:
        if value is not None and not isinstance(value, ssl.SSLSocket):
            value = self.context.wrap_socket(value)
        self._sock = value

    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(conn, server_hostname=self.host, session=self.sock.session)
        return conn, size


def upload_3mf_to_printer(
    printer_ip: str,
    access_code: str,
    local_path: str | Path,
    remote_filename: str,
    timeout_s: float = 60.0,
) -> None:
    """Uploads a .gcode.3mf file to the P1S root SD card directory via implicit FTPS (990)."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    ftp = ImplicitFTP_TLS(context=ctx)
    ftp.connect(printer_ip, 990, timeout=timeout_s)
    ftp.login("bblp", access_code)
    ftp.prot_p()
    ftp.set_pasv(True)
    remote = remote_filename.lstrip("/")
    try:
        with open(local_path, "rb") as fh:
            # Call FTP.storbinary directly to skip FTP_TLS's blocking conn.unwrap(),
            # since Bambu's BBL-P003 FTP server does not send TLS close_notify on data sockets.
            ftplib.FTP.storbinary(ftp, f"STOR {remote}", fh, blocksize=32768)
    finally:
        try:
            ftp.quit()
        except Exception:
            ftp.close()
