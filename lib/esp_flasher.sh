#!/usr/bin/env bash
# ==============================================================================
# lib/esp_flasher.sh - ESP32-C5 Flashing & Setup Utility
# ==============================================================================

ESP_SOURCE_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
ESP_SCRIPT_DIR="$(cd "$(dirname "$ESP_SOURCE_PATH")/.." && pwd)"

ensure_python_esptool() {
    if ! command -v python3 &>/dev/null; then
        log_info "Installing python3 and pip..."
        apt-get update && apt-get install -y python3 python3-pip python3-serial python3-setuptools
    fi

    if ! python3 -m esptool --help &>/dev/null || ! python3 -c "import serial" &>/dev/null; then
        log_info "Installing esptool and pyserial..."
        python3 -m pip install --break-system-packages esptool pyserial 2>/dev/null || \
            pip install esptool pyserial 2>/dev/null || \
            apt-get install -y esptool python3-serial
    fi
}

detect_esp_serial_port() {
    for port in /dev/ttyACM* /dev/ttyUSB*; do
        if [[ -e "$port" ]]; then
            echo "$port"
            return
        fi
    done
    echo ""
}

prompt_esp_port() {
    local port=$(detect_esp_serial_port)
    if [[ -z "$port" ]]; then
        log_warn "No USB serial device detected in /dev/ttyACM* or /dev/ttyUSB*." >&2
        read -p "Enter serial port manually (e.g. /dev/ttyACM0, COM11): " port
    else
        log_info "Auto-detected serial device: ${COLOR_WHITE}$port${COLOR_RESET}" >&2
        read -p "Use this port? [Y/n]: " confirm
        if [[ "$confirm" =~ ^[Nn] ]]; then
            read -p "Enter custom serial port: " port
        fi
    fi
    echo "$port"
}

prompt_ap_credentials() {
    read -p "Printer Hotspot SSID [default: Bambu-Pi-Link]: " AP_SSID_INPUT
    AP_SSID_INPUT="${AP_SSID_INPUT:-Bambu-Pi-Link}"

    while true; do
        read -p "Printer Hotspot WPA2 Password (min 8 chars) [default: bambulab123]: " AP_PASS_INPUT
        AP_PASS_INPUT="${AP_PASS_INPUT:-bambulab123}"
        if [[ ${#AP_PASS_INPUT} -ge 8 ]]; then
            break
        fi
        log_warn "WPA2 password must be at least 8 characters."
    done

    read -p "Wi-Fi 2.4GHz Channel (1-13) [default: 6]: " AP_CHAN_INPUT
    AP_CHAN_INPUT="${AP_CHAN_INPUT:-6}"
}

run_esp_flash_wizard() {
    ensure_python_esptool

    local was_ppp_running=0
    if systemctl is-active --quiet pi-link-ppp.service 2>/dev/null; then
        was_ppp_running=1
        log_info "Pausing pi-link-ppp.service to free the serial port..."
        systemctl stop pi-link-ppp.service
    fi

    echo -e "${COLOR_CYAN}${COLOR_BOLD}=== XIAO Seeed Studio ESP32-C5 Flasher ===${COLOR_RESET}"
    local port=$(prompt_esp_port)

    echo ""
    echo -e "${COLOR_WHITE}${COLOR_BOLD}Flashing Options:${COLOR_RESET}"
    echo "1) Flash bundled 2.4GHz SoftAP + USB-Serial PPP Bridge (Recommended)"
    echo "2) Update Wi-Fi SSID & password on already-flashed ESP32-C5 (no reflash)"
    echo "3) Flash custom firmware binary"
    echo "4) Probe / Read chip info only"
    read -p "Select option [1-4, default 1]: " opt
    opt="${opt:-1}"

    case "$opt" in
        1)
            echo ""
            prompt_ap_credentials
            python3 "$ESP_SCRIPT_DIR/firmware/esp32c5/flash_esp32c5.py" \
                --port "$port" \
                --flash-ppp-ap \
                --ssid "$AP_SSID_INPUT" \
                --password "$AP_PASS_INPUT" \
                --channel "$AP_CHAN_INPUT"
            ;;
        2)
            echo ""
            prompt_ap_credentials
            python3 "$ESP_SCRIPT_DIR/firmware/esp32c5/flash_esp32c5.py" \
                --port "$port" \
                --set-ap \
                --ssid "$AP_SSID_INPUT" \
                --password "$AP_PASS_INPUT" \
                --channel "$AP_CHAN_INPUT"
            ;;
        3)
            read -p "Enter full path to binary: " custom_bin
            read -p "Enter flash offset [default: 0x0]: " offset
            offset="${offset:-0x0}"
            python3 "$ESP_SCRIPT_DIR/firmware/esp32c5/flash_esp32c5.py" --port "$port" --flash "$custom_bin" --offset "$offset"
            ;;
        4)
            python3 "$ESP_SCRIPT_DIR/firmware/esp32c5/flash_esp32c5.py" --port "$port" --probe
            ;;
        *)
            log_warn "Invalid selection."
            ;;
    esac

    if [[ $was_ppp_running -eq 1 ]]; then
        log_info "Resuming pi-link-ppp.service..."
        systemctl start pi-link-ppp.service
    fi
}

run_set_ap_wizard() {
    ensure_python_esptool

    local was_ppp_running=0
    if systemctl is-active --quiet pi-link-ppp.service 2>/dev/null; then
        was_ppp_running=1
        log_info "Pausing pi-link-ppp.service to free the serial port..."
        systemctl stop pi-link-ppp.service
    fi

    echo -e "${COLOR_CYAN}${COLOR_BOLD}=== Update ESP32-C5 Printer Wi-Fi Credentials ===${COLOR_RESET}"
    local port=$(prompt_esp_port)
    echo ""
    prompt_ap_credentials

    read -p "Also reflash ESP32-C5 firmware? [y/N]: " do_reflash
    if [[ "$do_reflash" =~ ^[Yy] ]]; then
        python3 "$ESP_SCRIPT_DIR/firmware/esp32c5/flash_esp32c5.py" \
            --port "$port" \
            --flash-ppp-ap \
            --ssid "$AP_SSID_INPUT" \
            --password "$AP_PASS_INPUT" \
            --channel "$AP_CHAN_INPUT"
    else
        python3 "$ESP_SCRIPT_DIR/firmware/esp32c5/flash_esp32c5.py" \
            --port "$port" \
            --set-ap \
            --ssid "$AP_SSID_INPUT" \
            --password "$AP_PASS_INPUT" \
            --channel "$AP_CHAN_INPUT"
    fi

    if [[ $was_ppp_running -eq 1 ]]; then
        log_info "Resuming pi-link-ppp.service..."
        systemctl start pi-link-ppp.service
    fi
}
