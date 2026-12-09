#!/usr/bin/env bash
# ==============================================================================
# lib/ppp_bridge.sh - Raspberry Pi PPPoS Bridge for XIAO ESP32-C5 over USB
# ==============================================================================

PPP_PEER_FILE="/etc/ppp/peers/pi-link-esp"
PPP_IP_UP_SCRIPT="/etc/ppp/ip-up.d/99-pi-link"
PPP_SERVICE_FILE="/etc/systemd/system/pi-link-ppp.service"

ensure_ppp_installed() {
    if ! command -v pppd &>/dev/null; then
        log_info "Installing ppp daemon (pppd)..."
        apt-get update && apt-get install -y ppp
        log_success "pppd installed."
    fi
}

configure_esp_ppp_bridge() {
    local serial_port="${1:-/dev/ttyACM0}"

    ensure_ppp_installed

    if [[ ! -e "$serial_port" ]]; then
        log_warn "Serial device $serial_port not currently detected. Configuration will still be saved."
    fi

    log_info "Configuring PPPoS bridge on ${COLOR_WHITE}$serial_port${COLOR_RESET} (10.64.64.1 <-> 10.64.64.2)..."

    mkdir -p /etc/ppp/peers /etc/ppp/ip-up.d

    cat > "$PPP_PEER_FILE" << EOF
# pi-link PPPoS bridge to XIAO ESP32-C5
$serial_port
921600
10.64.64.1:10.64.64.2
local
noauth
nocrtscts
nolock
persist
maxfail 0
holdoff 2
lcp-echo-interval 10
lcp-echo-failure 3
noipdefault
mtu 1280
mru 1280
EOF

    cat > "$PPP_IP_UP_SCRIPT" << 'EOF'
#!/bin/sh
# Route Bambu P1S subnet (192.168.4.0/24) over the ESP32-C5 PPP interface
if [ -n "$PPP_IFACE" ] && [ "$PPP_REMOTE" = "10.64.64.2" ]; then
    ip link set dev "$PPP_IFACE" mtu 1280
    ip route replace 192.168.4.0/24 dev "$PPP_IFACE"
fi
EOF
    chmod +x "$PPP_IP_UP_SCRIPT"

    cat > "$PPP_SERVICE_FILE" << 'EOF'
[Unit]
Description=pi-link ESP32-C5 USB-Serial PPP Bridge
After=network.target

[Service]
Type=simple
ExecStart=/usr/sbin/pppd call pi-link-esp nodetach
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

    systemctl daemon-reload
    systemctl enable --now pi-link-ppp.service
    log_success "ESP32-C5 PPP bridge service enabled and started (pi-link-ppp.service)."
}

teardown_ppp_bridge() {
    if systemctl list-unit-files | grep -q "pi-link-ppp.service"; then
        systemctl disable --now pi-link-ppp.service 2>/dev/null || true
    fi
    rm -f "$PPP_SERVICE_FILE" "$PPP_PEER_FILE" "$PPP_IP_UP_SCRIPT"
    systemctl daemon-reload 2>/dev/null || true
}
