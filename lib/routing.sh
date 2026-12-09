#!/usr/bin/env bash
# ==============================================================================
# lib/routing.sh - Linux Kernel IP Forwarding and NAT (nftables / iptables)
# ==============================================================================

ROUTING_SOURCE_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
ROUTING_SCRIPT_DIR="$(cd "$(dirname "$ROUTING_SOURCE_PATH")/.." && pwd)"
SYSCTL_CONF="/etc/sysctl.d/99-pi-link.conf"
ROUTE_SERVICE_DST="/etc/systemd/system/pi-link-route.service"
NM_DISPATCHER_DST="/etc/NetworkManager/dispatcher.d/99-pi-link-tailscale"

enable_ip_forwarding() {
    log_info "Enabling Linux kernel IPv4 forwarding..."
    echo "net.ipv4.ip_forward=1" > "$SYSCTL_CONF"
    sysctl -p "$SYSCTL_CONF" >/dev/null 2>&1 || sysctl -w net.ipv4.ip_forward=1 >/dev/null
    log_success "IPv4 forwarding enabled."
}

allow_nm_shared_tailscale() {
    if ! command -v nft &>/dev/null; then
        return
    fi
    for tbl in $(nft list tables ip 2>/dev/null | awk '/nm-shared-/{print $3}'); do
        local iface="${tbl#nm-shared-}"
        if ! nft list chain ip "$tbl" filter_forward 2>/dev/null | grep -q 'iifname "tailscale0"'; then
            nft insert rule ip "$tbl" filter_forward iifname "tailscale0" oifname "$iface" accept 2>/dev/null || true
            log_success "Allowed tailscale0 -> $iface in nftables table $tbl."
        fi
    done
}

configure_nat() {
    local uplink_iface="$1"
    local hotspot_subnet="${2:-192.168.4.0/24}"

    log_info "Configuring NAT & Forwarding for $hotspot_subnet via $uplink_iface..."

    if command -v iptables &>/dev/null; then
        # Masquerade printer subnet out to campus uplink
        iptables -t nat -C POSTROUTING -s "$hotspot_subnet" -o "$uplink_iface" -j MASQUERADE 2>/dev/null || \
            iptables -t nat -A POSTROUTING -s "$hotspot_subnet" -o "$uplink_iface" -j MASQUERADE

        # Forward between uplink / tailscale0 and wlan+ / ppp+
        for printer_if in "wlan+" "ppp+"; do
            iptables -C FORWARD -i "$uplink_iface" -o "$printer_if" -m state --state RELATED,ESTABLISHED -j ACCEPT 2>/dev/null || \
                iptables -A FORWARD -i "$uplink_iface" -o "$printer_if" -m state --state RELATED,ESTABLISHED -j ACCEPT

            iptables -C FORWARD -i "$printer_if" -o "$uplink_iface" -j ACCEPT 2>/dev/null || \
                iptables -A FORWARD -i "$printer_if" -o "$uplink_iface" -j ACCEPT

            iptables -C FORWARD -i "tailscale0" -o "$printer_if" -j ACCEPT 2>/dev/null || \
                iptables -A FORWARD -i "tailscale0" -o "$printer_if" -j ACCEPT

            iptables -C FORWARD -i "$printer_if" -o "tailscale0" -j ACCEPT 2>/dev/null || \
                iptables -A FORWARD -i "$printer_if" -o "tailscale0" -j ACCEPT
        done

        # Clamp TCP MSS to PMTU so large FTPS/camera packets fit cleanly through Tailscale (MTU 1280) + PPP
        iptables -t mangle -C FORWARD -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu 2>/dev/null || \
            iptables -t mangle -A FORWARD -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu

        log_success "Forwarding, MSS clamping, and NAT rules configured via iptables."
    else
        log_warn "iptables not found; NetworkManager 'shared' mode will handle basic NAT automatically."
    fi

    # Allow Tailscale -> NetworkManager shared hotspot in nftables (nm-shared-* rejects new inbound connections by default)
    allow_nm_shared_tailscale

    # Persist across hotspot restarts via NetworkManager dispatcher
    mkdir -p /etc/NetworkManager/dispatcher.d
    cat > "$NM_DISPATCHER_DST" << 'EOF'
#!/bin/sh
IFACE="$1"
ACTION="$2"
if [ "$ACTION" = "up" ] && nft list table ip "nm-shared-$IFACE" >/dev/null 2>&1; then
    if ! nft list chain ip "nm-shared-$IFACE" filter_forward 2>/dev/null | grep -q 'iifname "tailscale0"'; then
        nft insert rule ip "nm-shared-$IFACE" filter_forward iifname "tailscale0" oifname "$IFACE" accept
    fi
fi
EOF
    chmod +x "$NM_DISPATCHER_DST"

    # Persist across reboots via systemd
    if [[ -f "$ROUTING_SCRIPT_DIR/systemd/pi-link-route.service" ]]; then
        cp "$ROUTING_SCRIPT_DIR/systemd/pi-link-route.service" "$ROUTE_SERVICE_DST"
        systemctl daemon-reload
        systemctl enable --now pi-link-route.service
        log_success "Enabled pi-link-route.service for reboot persistence."
    fi
}

teardown_routing() {
    log_info "Restoring sysctl and removing custom NAT rules..."
    if systemctl list-unit-files | grep -q "pi-link-route.service"; then
        systemctl disable --now pi-link-route.service 2>/dev/null || true
    fi
    rm -f "$SYSCTL_CONF" "$NM_DISPATCHER_DST" "$ROUTE_SERVICE_DST"
    systemctl daemon-reload 2>/dev/null || true
}
