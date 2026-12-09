#!/usr/bin/env python3
"""
flash_esp32c5.py - ESP32-C5 Flashing & Diagnostic Tool for pi-3d-printer-link
Supports Windows, Linux (Raspberry Pi), and macOS.
"""

import sys
import os
import time
import argparse
import subprocess
import serial
import serial.tools.list_ports

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PREBUILT_DIR = os.path.join(SCRIPT_DIR, "prebuilt")


def list_available_ports():
    ports = list(serial.tools.list_ports.comports())
    return [p.device for p in ports]


def find_esp_ports():
    candidates = []
    for port in serial.tools.list_ports.comports():
        desc = (port.description or "").lower()
        hwid = (port.hwid or "").lower()
        if any(
            keyword in desc or keyword in hwid
            for keyword in ["espressif", "ch340", "cp210", "usb jtag", "xiao", "seeed", "ttyacm"]
        ):
            candidates.append(port.device)
    return candidates


def check_chip(port, baud=460800):
    print(f"[*] Probing ESP32 on port {port} (baud {baud})...")
    cmd = [sys.executable, "-m", "esptool", "--port", port, "--baud", str(baud), "chip_id"]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        print(res.stdout)
        if res.returncode != 0:
            print(res.stderr, file=sys.stderr)
            return False
        return True
    except subprocess.TimeoutExpired:
        print(f"[!] Timeout connecting to {port}. Make sure device is plugged in and not busy.", file=sys.stderr)
        return False
    except Exception as e:
        print(f"[!] Error: {e}", file=sys.stderr)
        return False


def flash_firmware(port, bin_path, offset="0x0", baud=460800):
    if not os.path.isfile(bin_path):
        print(f"[!] Firmware binary not found: {bin_path}", file=sys.stderr)
        return False
    print(f"[*] Flashing {bin_path} to {port} at offset {offset}...")
    cmd = [
        sys.executable, "-m", "esptool",
        "--chip", "esp32c5",
        "--port", port,
        "--baud", str(baud),
        "write_flash",
        "--flash_mode", "dio",
        "--flash_size", "detect",
        offset, bin_path,
    ]
    res = subprocess.run(cmd)
    return res.returncode == 0


def send_ap_config(port, ssid, password, channel=6):
    if not ssid or len(ssid) > 32:
        print("[!] SSID must be 1-32 characters.", file=sys.stderr)
        return False
    if not password or len(password) < 8 or len(password) > 63:
        print("[!] WPA2 password must be 8-63 characters.", file=sys.stderr)
        return False
    if channel < 1 or channel > 13:
        channel = 6

    print(f"[*] Applying Wi-Fi AP config to ESP32-C5 on {port} (SSID: '{ssid}', Ch: {channel})...")
    cmd_line = f"\nPILINK_CFG:{ssid}\t{password}\t{channel}\n".encode("utf-8")

    # Retry opening the port to handle USB re-enumeration after flashing
    ser = None
    for _ in range(12):
        try:
            ser = serial.Serial(port, 921600, timeout=0.3)
            break
        except serial.SerialException:
            time.sleep(0.5)

    if ser is None:
        print(f"[!] Could not open {port} to send Wi-Fi config.", file=sys.stderr)
        return False

    try:
        time.sleep(0.3)
        for attempt in range(3):
            ser.reset_input_buffer()
            ser.write(cmd_line)
            ser.flush()

            deadline = time.time() + 2.0
            while time.time() < deadline:
                raw = ser.readline()
                if not raw:
                    continue
                text = raw.decode("utf-8", errors="ignore").strip()
                if "PILINK_CFG_OK" in text:
                    print(f"[+] ESP32-C5 saved Wi-Fi config! Rebooting AP as '{ssid}' (Ch {channel}).")
                    return True
                if "PILINK_CFG_ERR:" in text:
                    print(f"[!] ESP32-C5 rejected config: {text}", file=sys.stderr)
                    return False
            if attempt < 2:
                time.sleep(0.4)
    finally:
        ser.close()

    print("[!] Timed out waiting for PILINK_CFG_OK from ESP32-C5.", file=sys.stderr)
    return False


def flash_prebuilt_ppp_ap(port, baud=460800, ssid=None, password=None, channel=6):
    files = [
        ("0x2000", os.path.join(PREBUILT_DIR, "esp32c5_ppp_ap.ino.bootloader.bin")),
        ("0x8000", os.path.join(PREBUILT_DIR, "esp32c5_ppp_ap.ino.partitions.bin")),
        ("0xe000", os.path.join(PREBUILT_DIR, "boot_app0.bin")),
        ("0x10000", os.path.join(PREBUILT_DIR, "esp32c5_ppp_ap.ino.bin")),
    ]
    for _, path in files:
        if not os.path.isfile(path):
            print(f"[!] Missing prebuilt firmware file: {path}", file=sys.stderr)
            return False

    print(f"[*] Flashing bundled 2.4GHz SoftAP + USB-Serial PPP bridge to {port}...")
    cmd = [
        sys.executable, "-m", "esptool",
        "--chip", "esp32c5",
        "--port", port,
        "--baud", str(baud),
        "write-flash",
        "--flash-mode", "dio",
        "--flash-freq", "80m",
        "--flash-size", "8MB",
    ]
    for offset, path in files:
        cmd.extend([offset, path])

    res = subprocess.run(cmd)
    if res.returncode != 0:
        return False

    if ssid and password:
        time.sleep(1.5)
        return send_ap_config(port, ssid, password, channel)

    print("\n[+] Flash complete!")
    print("[+] It will broadcast 2.4GHz SSID 'Bambu-Pi-Link' (password: bambulab123)")
    print("[+] and speak PPP over USB-Serial at 921600 baud.")
    return True


def main():
    parser = argparse.ArgumentParser(description="ESP32-C5 flasher and diagnostic tool for pi-3d-printer-link")
    parser.add_argument("--port", "-p", help="Serial port (e.g., COM11, /dev/ttyACM0)", default=None)
    parser.add_argument("--baud", "-b", type=int, default=460800, help="Baud rate (default: 460800)")
    parser.add_argument("--probe", action="store_true", help="Probe chip details only")
    parser.add_argument("--flash-ppp-ap", action="store_true", help="Flash bundled 2.4GHz SoftAP + PPP bridge firmware")
    parser.add_argument("--set-ap", action="store_true", help="Update Wi-Fi SSID/password on already-flashed ESP32-C5")
    parser.add_argument("--ssid", help="Custom 2.4GHz SoftAP SSID", default=None)
    parser.add_argument("--password", help="Custom 2.4GHz SoftAP WPA2 password (min 8 chars)", default=None)
    parser.add_argument("--channel", type=int, default=6, help="2.4GHz Wi-Fi channel 1-13 (default: 6)")
    parser.add_argument("--flash", help="Path to custom firmware binary to flash")
    parser.add_argument("--offset", default="0x0", help="Flash offset for --flash (default: 0x0)")

    args = parser.parse_args()

    target_port = args.port
    if not target_port:
        candidates = find_esp_ports()
        all_ports = list_available_ports()
        if "COM11" in all_ports:
            target_port = "COM11"
        elif candidates:
            target_port = candidates[0]
        elif all_ports:
            target_port = all_ports[0]
        else:
            print("[!] No serial ports detected! Please check your USB connection.", file=sys.stderr)
            sys.exit(1)

    print(f"[*] Selected port: {target_port}")

    if args.flash_ppp_ap:
        success = flash_prebuilt_ppp_ap(target_port, args.baud, args.ssid, args.password, args.channel)
        sys.exit(0 if success else 1)
    elif args.set_ap:
        if not args.ssid or not args.password:
            print("[!] --set-ap requires --ssid and --password.", file=sys.stderr)
            sys.exit(1)
        success = send_ap_config(target_port, args.ssid, args.password, args.channel)
        sys.exit(0 if success else 1)
    elif args.flash:
        success = flash_firmware(target_port, args.flash, args.offset, args.baud)
        sys.exit(0 if success else 1)
    else:
        success = check_chip(target_port, args.baud)
        sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
