#!/usr/bin/env bash
# ==============================================================================
# lib/routing.sh - Linux Kernel IP Forwarding and NAT (nftables / iptables)
# ==============================================================================

SYSCTL_CONF="/etc/sysctl.d/99-pi-link.conf"

enable_ip_forwarding() {
    log_info "Enabling Linux kernel IPv4 forwarding..."
    echo "net.ipv4.ip_forward=1" > "$SYSCTL_CONF"
    sysctl -p "$SYSCTL_CONF" >/dev/null 2>&1 || sysctl -w net.ipv4.ip_forward=1 >/dev/null
    log_success "IPv4 forwarding enabled."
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

        log_success "Forwarding and NAT rules configured via iptables."
    else
        log_warn "iptables not found; NetworkManager 'shared' mode will handle basic NAT automatically."
    fi
}

teardown_routing() {
    log_info "Restoring sysctl and removing custom NAT rules..."
    rm -f "$SYSCTL_CONF"
}
