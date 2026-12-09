# pi-3d-printer-link

> A flexible, high-speed bridge linking a **Bambu Lab P1S** 3D printer to a **Raspberry Pi 5** (or any Pi SBC) over campus enterprise Wi-Fi (**UCSD-PROTECTED**) using **Tailscale** and LAN-only mode.

---

## The Problem

1. **2.4 GHz Only**: The Bambu Lab P1S only supports 2.4 GHz Wi-Fi and standard WPA2-PSK; it cannot connect to 5 GHz-only or 802.1X Enterprise networks (like `UCSD-PROTECTED`).
2. **Client Isolation**: Campus Wi-Fi blocks inter-client communication (AP isolation), preventing laptops from sending prints or streaming camera feeds directly to local devices.
3. **Guest Wi-Fi Limitations**: Guest networks are throttled, unstable, and require periodic captive-portal logins.

---

## The Solution: Architecture

```
                 [UCSD-PROTECTED] (5GHz WPA-Enterprise 802.1X)
                         │
                         ▼
        ┌────────────────────────────────────────────────────────┐
        │             Raspberry Pi 5 (Raspberry Pi OS)           │
        │                                                        │
        │  [wlan0] Onboard Wi-Fi (Client to UCSD-PROTECTED)      │
        │                                                        │
        │  [Tailscale Daemon]                                    │
        │     - Subnet Router advertising 192.168.4.0/24         │
        │     - IP Forwarding enabled (sysctl + NAT)             │
        │                                                        │
        │  [USB] Seeed Studio XIAO ESP32-C5 (or USB Wi-Fi)       │
        │     - 2.4GHz Wi-Fi Access Point (SSID: Bambu-Pi-Link)  │
        │     - DHCP Gateway: 192.168.4.1                        │
        └────────────────────────┬───────────────────────────────┘
                                 │ 2.4GHz WPA2-PSK
                                 ▼
                     ┌───────────────────────┐
                     │ Bambu Lab P1S Printer │
                     │ IP: 192.168.4.10      │
                     │ LAN-Only Mode         │
                     │ Ports: 8883, 990, 6000│
                     └───────────────────────┘
                                 ▲
                                 │ Tailscale WireGuard Tunnel
                                 │ (Virtual L3 Subnet Routing)
                                 ▼
                     ┌───────────────────────┐
                     │ User Laptop           │
                     │ (Any network/campus)  │
                     │ Tailscale Client      │
                     │ Bambu Studio (LAN)    │
                     └───────────────────────┘
```

---

## Quick Start on Raspberry Pi

### 1. Clone & Install

Log into your Raspberry Pi (via SSH, monitor, or USB tether):

```bash
git clone https://github.com/bjsek/pi-3d-printer-link.git
cd pi-3d-printer-link
sudo ./install.sh
```

### 2. Run Guided Setup

```bash
sudo pi-link setup
```

The setup wizard will:
1. Detect available interfaces (e.g. onboard `wlan0` and USB `wlan1`).
2. Prompt for your **UCSD-PROTECTED** credentials (Active Directory username & password) and connect `wlan0`.
3. Create a dedicated 2.4 GHz Access Point (`Bambu-Pi-Link`, password `bambulab123`) on `wlan1`.
4. Enable kernel IPv4 packet forwarding and NAT masquerade.
5. Install and launch **Tailscale**, advertising the printer subnet (`192.168.4.0/24`).

### 3. Approve Subnet Route in Tailscale

1. Visit [login.tailscale.com/admin/machines](https://login.tailscale.com/admin/machines).
2. Locate your Raspberry Pi in the machine list.
3. Click the **...** menu -> **Edit route settings...**.
4. Check and approve **`192.168.4.0/24`**.

---

## Bambu Lab P1S Configuration

1. On the P1S screen, go to **Settings** -> **WLAN**.
2. Connect to the Pi's Wi-Fi network:
   - **SSID**: `Bambu-Pi-Link`
   - **Password**: `bambulab123` (or your chosen password).
3. Switch to **LAN Only Mode**:
   - Navigate to **Settings** -> **LAN Only Mode**.
   - Enable LAN Only Mode.
   - Note down the **IP Address** (e.g. `192.168.4.10`) and the **Access Code** (8-digit PIN).

---

## Bambu Studio Setup (on your Laptop)

1. Make sure **Tailscale** is running and connected on your laptop.
2. Open **Bambu Studio**.
3. Under the **Device** tab:
   - Click the **+** (Add Device) icon or manually connect via IP.
   - Enter the printer's IP address: `192.168.4.10`
   - Enter the 8-digit **Access Code**.
4. You can now send print jobs (FTPS port 990), monitor telemetry and send G-code commands (MQTT port 8883), and view the live chamber camera (port 6000) directly over your encrypted Tailscale link!

---

## Command Reference

| Command | Description |
| :--- | :--- |
| `sudo pi-link setup` | Interactive wizard to configure network, hotspot, and Tailscale |
| `sudo pi-link status` | Live status dashboard (Uplink, Hotspot, Tailscale, P1S ports) |
| `sudo pi-link test-printer` | Probe P1S ports (8883 MQTT, 990 FTPS, 6000 Camera) |
| `sudo pi-link flash-esp` | Flash / probe Seeed Studio XIAO ESP32-C5 over USB with SoftAP+PPP firmware |
| `sudo pi-link set-ap` | Change ESP32-C5 printer Wi-Fi SSID/password/channel (with optional reflash) |
| `sudo pi-link uninstall` | Teardown and delete `pi-link` network profiles and firewall rules |

---

## Troubleshooting Guide

### 1. `Reply from <Pi-Tailscale-IP>: Destination port unreachable` when pinging the printer from Windows
* **Cause:** NetworkManager's `ipv4.method shared` hotspot creates an `nftables` table (`ip nm-shared-wlan1`) that rejects new inbound connections entering `wlan1` from `tailscale0`. NetworkManager also recreates this table on reboot or Wi-Fi restart.
* **Fix (immediate + persistent across reboots):**
  ```bash
  sudo nft insert rule ip nm-shared-wlan1 filter_forward iifname "tailscale0" oifname "wlan1" accept

  sudo tee /etc/NetworkManager/dispatcher.d/99-pi-link-tailscale << 'EOF' > /dev/null
  #!/bin/sh
  IFACE="$1"
  ACTION="$2"
  if [ "$ACTION" = "up" ] && nft list table ip "nm-shared-$IFACE" >/dev/null 2>&1; then
      if ! nft list chain ip "nm-shared-$IFACE" filter_forward 2>/dev/null | grep -q 'iifname "tailscale0"'; then
          nft insert rule ip "nm-shared-$IFACE" filter_forward iifname "tailscale0" oifname "$IFACE" accept
      fi
  fi
  EOF
  sudo chmod +x /etc/NetworkManager/dispatcher.d/99-pi-link-tailscale
  ```
  *(Re-running `sudo pi-link setup` from the latest repo also installs this automatically.)*

### 2. Bambu Studio connects (chamber light / camera work), uploads the `.3mf` to the SD card, then says `"failed to start printing job"`
* **Cause:** Bambu Studio's *Print plate* dialog can hold a stale LAN/MQTT binding if the printer's IP changed or a firewall rule was updated mid-session.
* **Fix:**
  1. **Close and reopen Bambu Studio** (or remove the printer in the **Device** tab and re-add it manually using the current IP shown by `sudo pi-link status` and your 8-digit Access Code).
  2. Verify the P1S **microSD card** is inserted, formatted, and has free space (**Settings → SD Card** on the printer).
  3. As a quick sanity check, go to **Device → MicroSD Card** in Bambu Studio and start the uploaded `.3mf` directly from there.

### 3. Bambu Studio gets stuck on `"Preparing to send print"`, camera won't load, or AMS info won't sync
* **Cause:** Usually an **MTU mismatch** between `tailscale0` (`1280`) and `ppp0` (`1500`) causing large FTPS/camera/AMS packets to be dropped.
* **Diagnosis:** From Windows PowerShell, test `ping -f -l 1200 <PRINTER_IP>` vs `ping -f -l 1450 <PRINTER_IP>`. If `1200` succeeds and `1450` fails with `Packet needs to be fragmented but DF set`:
* **Fix:** Ensure `ppp0` MTU is `1280` and TCP MSS clamping is enabled (included in `lib/ppp_bridge.sh` and `lib/routing.sh`):
  ```bash
  sudo ip link set dev ppp0 mtu 1280
  sudo iptables -t mangle -A FORWARD -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu
  ```

### 4. Windows `tailscale status` shows `unexpected state: NoState` and SSH times out
* **Cause:** The Windows `Tailscale` background service is running, but the GUI client (`tailscale-ipn.exe`) hasn't been started in your user session.
* **Fix:** Launch the Tailscale desktop app from the Start menu or Command Prompt, then check the system tray icon is **Connected**:
  ```cmd
  start "" "C:\Program Files\Tailscale\tailscale-ipn.exe"
  tailscale status
  tailscale ping <PI_TAILSCALE_IP>
  ```

### 5. `sudo ./install.sh: command not found`
* **Cause:** Execute permissions (`+x`) were not set on `install.sh`.
* **Fix:**
  ```bash
  chmod +x install.sh && sudo ./install.sh
  ```

### 6. `git clone` rejects your GitHub password
* **Cause:** GitHub no longer accepts account passwords for HTTPS Git operations.
* **Fix:** Use a GitHub **Personal Access Token (PAT)** instead of your password, or install GitHub CLI (`sudo apt install -y gh && gh auth login`).

### 7. Choosing between a USB Wi-Fi Adapter (`wlan1`) vs. XIAO ESP32-C5 (`ppp0`)
* **USB Wi-Fi Adapter (Recommended):** Any Linux-compatible 2.4 GHz or dual-band USB Wi-Fi dongle (especially MediaTek `MT7612U`/`MT7610U`/`MT7601U` chipsets) appears natively as `wlan1` with full USB speed and zero flashing.
* **XIAO ESP32-C5:** Because the ESP32-C5 has a fixed-function USB-Serial/JTAG controller (no USB-OTG), it cannot expose a native USB network interface via `esp-hosted`. Instead, `pi-link` includes a custom SoftAP + USB-Serial PPP bridge (`ppp0`), which works for basic connectivity but has lower throughput than a native USB Wi-Fi adapter.

---

## Hardware Flexibility

`pi-link` is designed to be hardware-agnostic across Pi SBCs:
- **Raspberry Pi 5 / 4 / 3B+ / Zero 2W**
- **Uplink Options**: Built-in Wi-Fi, Ethernet port, or USB Wi-Fi.
- **Printer AP Options**: Any Linux-compatible USB Wi-Fi dongle (MediaTek, Realtek, Atheros) as `wlan1`, onboard `wlan0` when using wired Ethernet for uplink, or a Seeed Studio XIAO ESP32-C5 via the bundled SoftAP + USB-Serial PPP bridge (`ppp0`).

---

## License

MIT
