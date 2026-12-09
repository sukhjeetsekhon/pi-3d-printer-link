#!/usr/bin/env bash
# ==============================================================================
# lib/monitor.sh - Bed-Clear, Spaghetti Detection & Automation Hub Manager
# ==============================================================================

MONITOR_SOURCE_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
MONITOR_SCRIPT_DIR="$(cd "$(dirname "$MONITOR_SOURCE_PATH")/.." && pwd)"
MONITOR_VENV="/opt/pi-link-monitor"
MONITOR_CONF="/etc/pi-link/monitor.json"
MONITOR_DATA="/var/lib/pi-link-monitor"
MONITOR_SERVICE_DST="/etc/systemd/system/pi-link-monitor.service"

install_monitor_service() {
    require_root "monitor install"
    print_banner
    echo -e "${COLOR_CYAN}${COLOR_BOLD}=== pi-link Monitor & Automation Hub Setup ===${COLOR_RESET}"

    local default_ip=$(find_printer_ip)
    read -p "Bambu P1S IP address [default: $default_ip]: " p_ip
    p_ip="${p_ip:-$default_ip}"

    read -p "Bambu P1S Serial Number (e.g. 01P00A...): " p_serial
    read -p "Bambu P1S 8-digit LAN Access Code: " p_code
    read -p "Discord Webhook URL (optional, press Enter to skip): " discord_url
    read -p "ntfy.sh Topic URL (optional, press Enter to skip): " ntfy_url

    log_info "Installing Mosquitto MQTT broker and Python venv dependencies..."
    apt-get update && apt-get install -y mosquitto mosquitto-clients python3-venv python3-pip
    systemctl enable --now mosquitto

    if [[ ! -d "$MONITOR_VENV" ]]; then
        python3 -m venv "$MONITOR_VENV"
    fi
    "$MONITOR_VENV/bin/pip" install --upgrade pip
    "$MONITOR_VENV/bin/pip" install -r "$MONITOR_SCRIPT_DIR/monitor/requirements.txt"

    mkdir -p /etc/pi-link "$MONITOR_DATA/models"
    python3 - << EOF
import json
cfg = {
    "printer_ip": "$p_ip",
    "printer_serial": "$p_serial",
    "access_code": "$p_code",
    "discord_webhook_url": "$discord_url" or None,
    "ntfy_url": "$ntfy_url" or None,
}
with open("$MONITOR_CONF", "w", encoding="utf-8") as f:
    json.dump(cfg, f, indent=2)
EOF

    sed "s|__REPO_DIR__|$MONITOR_SCRIPT_DIR|g" "$MONITOR_SCRIPT_DIR/systemd/pi-link-monitor.service" > "$MONITOR_SERVICE_DST"
    systemctl daemon-reload
    systemctl enable --now pi-link-monitor.service

    local ts_ip=$(tailscale ip -4 2>/dev/null || echo "<pi-tailscale-ip>")
    log_success "pi-link-monitor.service is running!"
    echo -e "Dashboard: ${COLOR_WHITE}http://${ts_ip}:8080${COLOR_RESET}"
    echo -e "MQTT Bus:  ${COLOR_WHITE}${ts_ip}:1883${COLOR_RESET} (topics: lab/p1s/#)"
    echo -e "Next step: Clear the print bed and run ${COLOR_WHITE}sudo pi-link monitor calibrate${COLOR_RESET}"
}

calibrate_monitor_bed() {
    local url="http://127.0.0.1:8080/api/calibrate"
    log_info "Triggering empty-bed calibration..."
    if command -v curl &>/dev/null; then
        local resp=$(curl -sS -w "\n%{http_code}" -X POST "$url" 2>/dev/null || true)
        local code=$(echo "$resp" | tail -n 1)
        local body=$(echo "$resp" | sed '$d')
        if [[ "$code" == "200" ]]; then
            log_success "Empty-bed reference saved: $body"
            return 0
        fi
    fi
    log_error "Could not reach pi-link-monitor on 127.0.0.1:8080. Is pi-link-monitor.service running?"
    return 1
}

show_monitor_status() {
    if command -v curl &>/dev/null && curl -sf "http://127.0.0.1:8080/api/status" 2>/dev/null; then
        echo ""
    else
        systemctl status pi-link-monitor.service --no-pager || true
    fi
}

run_monitor_command() {
    local subcmd="${1:-status}"
    case "$subcmd" in
        install)
            install_monitor_service
            ;;
        calibrate)
            calibrate_monitor_bed
            ;;
        status)
            show_monitor_status
            ;;
        *)
            echo "Usage: pi-link monitor <install|calibrate|status>"
            exit 1
            ;;
    esac
}
