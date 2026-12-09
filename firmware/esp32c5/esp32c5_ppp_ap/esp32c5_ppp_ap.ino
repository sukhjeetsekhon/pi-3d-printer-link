/*
 * esp32c5_ppp_ap.ino - 2.4GHz Wi-Fi SoftAP + PPPoS USB-Serial Bridge for XIAO ESP32-C5
 *
 * Allows a Raspberry Pi (running pppd over /dev/ttyACM0) to use the XIAO ESP32-C5
 * as a dedicated 2.4GHz Access Point for a Bambu Lab P1S without needing USB-OTG.
 *
 * Network topology:
 *   Pi (Tailscale Subnet Router: 192.168.4.0/24 via ppp0)
 *     <-- USB-Serial PPP (10.64.64.1 <-> 10.64.64.2) -->
 *   XIAO ESP32-C5 (LwIP IPv4 Forwarding: 192.168.4.1/24 SoftAP)
 *     <-- 2.4GHz Wi-Fi (Ch 6, WPA2-PSK) -->
 *   Bambu Lab P1S (192.168.4.x)
 */

#include <WiFi.h>
#include "esp_log.h"
#include "esp_wifi.h"
#include "lwip/ip_addr.h"
#include "lwip/netif.h"
#include "netif/ppp/pppapi.h"
#include "netif/ppp/pppos.h"

// Default 2.4GHz AP credentials (matching pi-link defaults)
static const char *AP_SSID = "Bambu-Pi-Link";
static const char *AP_PASS = "bambulab123";
static const uint8_t AP_CHANNEL = 6; // 2.4GHz channel 6

static ppp_pcb *ppp = nullptr;
static struct netif ppp_netif;
static volatile bool ppp_connected = false;
static volatile bool ppp_need_reconnect = false;

static u32_t ppp_output_cb(ppp_pcb *pcb, const void *data, u32_t len, void *ctx) {
  (void)pcb;
  (void)ctx;
  if (len == 0) {
    return 0;
  }
  const uint8_t *bytes = static_cast<const uint8_t *>(data);
  size_t sent = 0;
  while (sent < len) {
    size_t chunk = Serial.write(bytes + sent, len - sent);
    if (chunk == 0) {
      delay(1);
      continue;
    }
    sent += chunk;
  }
  return static_cast<u32_t>(sent);
}

static void ppp_status_cb(ppp_pcb *pcb, int err_code, void *ctx) {
  (void)pcb;
  (void)ctx;
  if (err_code == PPPERR_NONE) {
    ppp_connected = true;
    ppp_need_reconnect = false;
  } else {
    ppp_connected = false;
    if (err_code != PPPERR_USER) {
      ppp_need_reconnect = true;
    }
  }
}

void setup() {
  // Silence ESP-IDF logs on Serial so they never corrupt the PPP stream
  esp_log_level_set("*", ESP_LOG_NONE);

  Serial.begin(921600);
  Serial.setTxBufferSize(2048);
  Serial.setRxBufferSize(2048);

  // Configure 2.4GHz SoftAP for Bambu P1S
  WiFi.mode(WIFI_AP);
  WiFi.softAPConfig(
    IPAddress(192, 168, 4, 1),
    IPAddress(192, 168, 4, 1),
    IPAddress(255, 255, 255, 0)
  );
  WiFi.softAP(AP_SSID, AP_PASS, AP_CHANNEL, 0, 4);

  // Keep Wi-Fi responsive (disable power-save on AP)
  esp_wifi_set_ps(WIFI_PS_NONE);

  // Initialize PPPoS client over USB-Serial
  ppp = pppapi_pppos_create(&ppp_netif, ppp_output_cb, ppp_status_cb, nullptr);
  if (ppp != nullptr) {
    pppapi_set_default(ppp);
    ppp_set_auth(ppp, PPPAUTHTYPE_NONE, "", "");
    pppapi_connect(ppp, 0);
  }
}

void loop() {
  static uint8_t rx_buf[512];

  int avail = Serial.available();
  if (avail > 0) {
    int to_read = avail > static_cast<int>(sizeof(rx_buf)) ? static_cast<int>(sizeof(rx_buf)) : avail;
    int n = Serial.readBytes(rx_buf, to_read);
    if (n > 0 && ppp != nullptr) {
      pppos_input_tcpip(ppp, rx_buf, n);
    }
  } else {
    delay(1);
  }

  if (ppp_need_reconnect && ppp != nullptr) {
    ppp_need_reconnect = false;
    delay(500);
    pppapi_connect(ppp, 0);
  }
}
